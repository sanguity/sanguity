/* Sanguity · Body and activity tab ("health"): watch, sleep and smart-scale charts.
   Plain script, loaded in order by index.html; all files share one global scope. */
"use strict";
/* ---------------------------------------------------------------- body and activity (watch + scale, no hospital data) */
/* its period is the records bar's (#171, core.js); its option, shading hospital stays, is saved per profile. hLoad runs
   once the profile is known; the one setting saved before profiles existed goes to the first profile opened. A
   period saved here before #171 gives way to the records bar's. */
const hState = {stays: true, bmiWho: false, hrDay: false};   // bmiWho: the WHO's adult BMI categories shown (#195); hrDay: the day's average and low–high beside resting heart rate (#298)
const hKey = () => "ht-health" + (PROFILE ? ":" + PROFILE.id : "");
function hLoad() {
  try {
    let raw = localStorage.getItem(hKey());
    if (raw == null && (raw = localStorage.getItem("ht-health")) != null) localStorage.removeItem("ht-health");
    const v = JSON.parse(raw || "{}");
    hState.stays = typeof v.stays === "boolean" ? v.stays : true;
    hState.bmiWho = v.bmiWho === true;
    hState.hrDay = v.hrDay === true;
  } catch (e) {}
}
function hSave() { try { localStorage.setItem(hKey(), JSON.stringify({stays: hState.stays, bmiWho: hState.bmiWho, hrDay: hState.hrDay})); } catch (e) {} }
/* a card's Table (#460): its latest H_PAGE rows (they come newest first), then Show more for the next, as Costs' list
   does; ten years drew every day, 3,500 rows for heart rate alone. key: the card's ("#h-…"), what hShown keeps, for
   the page's life, of how many it shows. -> [the table, Show more if rows are left] */
let H_PAGE = 200;   // (the browser check shows fewer, to see Show more on the demo)
const hShown = {};
function hTable(key, heads, rows) {
  const n = Math.max(H_PAGE, hShown[key] || 0);
  return [chartTable(heads, rows.slice(0, n)), rows.length > n ? el("button", {class: "btn h-more", type: "button", text: `Show ${Math.min(H_PAGE, rows.length - n).toLocaleString("en-US")} more`,
    onclick: () => { hShown[key] = n + H_PAGE; renderHealth();
      const r = $(`${key} tbody`)?.rows[n]; if (r) { r.tabIndex = -1; r.focus(); keepSight(r, r.getBoundingClientRect().top); } }}) : null].filter(Boolean);   // the first one added, in sight once the charts are drawn (#720)
}
function openHealth(a, b) {
  if (drawerHeld(openHealth, arguments)) return;   // words not saved in the drawer: asked first (drawer.js)
  closeDrawer(); state.from = a; state.to = b; state.preset = "custom"; pickTab("health");
}
/* the unit Body says weights and lean mass in, and the factor from the pounds it stores: kg when Settings → Units says
   kg, else lb as reported (#769) */
const hWeightUnit = () => (CFG.units || {}).weight === "kg" ? ["kg", LB_KG] : ["lb", 1];
function hData() {
  const [wu, wf] = hWeightUnit(), kg = pts => wf === 1 ? pts : pts.map(p => { const q = p.slice(); q[1] *= wf; if (p.typed) q.typed = true; return q; });
  const M = Object.fromEntries(((WATCH || {}).metrics || []).map(m => [m.key, m]));
  const ser = k => (M[k] ? M[k].pts : []).map(([d, v]) => [dayTs(d), v]);
  // less the scale's weights the series leaves out (store.js weightsOut, #754), as the Overview's and the server's;
  // those typed in on Sources marked (p.typed), said as typed in, never as the scale's (#783)
  const gone = new Set((SERIES.find(s => s.key === "weight")?.out || []).map(p => p.day)), typed = new Set(M.weight?.typed || []);
  let scale = ser("weight").filter(p => !gone.has(isoDay(p[0]))), scaleDays = new Set(scale.map(p => isoDay(p[0])));
  for (const p of scale) if (typed.has(isoDay(p[0]))) p.typed = true;
  let clinic = (DATA.clinicWeights || []).map(([t, v, org]) => [dayTs(t.slice(0, 10)), v, org]).filter(p => !scaleDays.has(isoDay(p[0])));
  const byDay = k => M[k] ? Object.fromEntries(M[k].pts) : {};   // once per metric, not once per night (#201)
  const parts = ["sleep_deep_min", "sleep_rem_min", "sleep_light_min"].map(byDay);
  const sleep = ser("sleep_h").map(([t, v]) => { const d = isoDay(t); return [t, v, ...parts.map(m => (m[d] || 0) / 60)]; });
  const lo = M.hr_min ? Object.fromEntries(M.hr_min.pts) : {}, hi = M.hr_max ? Object.fromEntries(M.hr_max.pts) : {};
  const hr = ser("hr_avg").map(([t, v]) => [t, v, lo[isoDay(t)], hi[isoDay(t)]]);
  const ex = ((WATCH || {}).exercise || []).map(x => ({t: zParse(x.start), name: (x.name || "").replace(/_/g, " "), kind: x.kind, min: x.minutes || 0, hr: x.hr}));   // hr: its heart rate and zones (#197)
  // visits matching a settings rule (e.g. physical therapy) count as workouts: one per rule per day, past visits only.
  // The server matches the rules (hMatched, #1468); those it left out as too slow are named on the card (slow), as is
  // an answer that couldn't be used (note)
  const {matches, slow, note} = hMatched(), rules = CFG.visitWorkouts, days = new Map();
  const got = matches.map(([id, i]) => [byId.get(id), i]).filter(([e, i]) => e && e.k === "visit" && rules[i] && e.ts <= Date.now())
    .sort((p, q) => p[1] - q[1] || p[0].ts - q[0].ts);
  for (const [e, i] of got) {
    const rule = rules[i], name = rule.name || rule.match, d = isoDay(e.ts), seen = days.get(i) || days.set(i, new Set()).get(i);
    if (seen.has(d)) continue; seen.add(d);
    ex.push({t: e.ts, name, kind: "visit_workout", min: +rule.minutes || 30, pt: true, rule: name, who: (e.sub || "").split(" · ")[0]});
  }
  ex.sort((p, q) => p.t - q.t);
  scale = kg(scale); clinic = kg(clinic);
  const bmi = bmiSeries([...scale, ...clinic].sort((p, q) => p[0] - q[0]), wu);   // #195: each weight with the height of its day
  const out = {scale, clinic, bmi, sleep, hr, ex, wOut: kg(ser("weight").filter(p => gone.has(isoDay(p[0])))), rest: ser("hr_rest"), steps: ser("steps"), fat: ser("body_fat"), lean: kg(ser("lean_mass")), bmr: ser("bmr"),
    hrv: ser("hrv"), vit: hVitals(), fit: hFitness(), wu, wf, slow: [...new Set(slow.map(i => rules[i]).filter(Boolean).map(r => r.name || r.match))], vwNote: note};
  // All's span (hSpan): from the first reading a card draws to the last, the visits' among them (#721: a weight or the
  // vitals taken at a visit before the phone's first day were on 2 years and not on All), the CGM's and meter's, and
  // the scale's left out, which the weight card names (#783: those after the last kept were on no period)
  if (G === undefined) G = gData();
  let first = Infinity, last = -Infinity;
  const span = t => { if (t < first) first = t; if (t > last) last = t; };
  for (const k of ["scale", "clinic", "wOut", "sleep", "hr", "rest", "steps", "fat", "lean", "hrv"]) for (const p of out[k]) span(p[0]);
  const {bp, temp, spo2} = out.vit, {resp, vo2} = out.fit;
  for (const r of [ex, bp.home, bp.clinic, temp.home, temp.clinic, spo2.home, spo2.typed, spo2.clinic, resp.home, resp.clinic, vo2.home].flat()) span(r.t);
  if (G && G.first <= G.last) { span(G.first); span(G.last); }
  if (first <= last) for (const t of [first, last]) span(hMonday(t) + 3 * DAY);   // and the first and last weeks' averages, on their Thursdays (weekly)
  return Object.assign(out, first <= last ? {first, last} : {first: Date.now(), last: Date.now()});
}
let H = null;
/* the visits Settings' workout rules count (#1468): matched by the server (GET .../visit-workouts), so the page never
   runs a rule's pattern. Asked (hAsk) with the records, before they're first drawn (app.js recordsDraw), and again once
   the rules or the visits (their ids and titles: an edit, an import) have changed, not when the same records are
   loaded again; Body and activity is drawn again with an answer that came after it was drawn without one (hAgain). An
   answer for other rules than the page's (its fingerprint, rulesPrint: changed by someone else since the page read
   them) isn't used: the rules are read again, and asked for again if they've changed. hMatched -> {matches: [[event
   id, index in CFG.visitWorkouts]], slow: [the index of each rule left out as too slow], note: what to say on the card
   when there's no answer to use} */
let HV = null;   // the answer, or the question on its way (no matches yet): {rules, visits, print, got, drawn, matches, slow, note}
const H_NONE = {matches: [], slow: [], note: ""};
const hVisitsOf = data => (data?.events || []).filter(e => e.k === "visit").map(e => e.id + "\t" + e.title).join("\n");
/* data: the records (DATA, or the ones about to be) -> a promise of the answer, asked unless it's asked already */
function hAsk(data = DATA) {
  if (!CFG.visitWorkouts.length || !PROFILE) return Promise.resolve();
  const rules = JSON.stringify(CFG.visitWorkouts), visits = hVisitsOf(data);
  if (HV && HV.rules === rules && HV.visits === visits) return HV.got;
  const asked = HV = {rules, visits, print: rulesPrint(CFG.visitWorkouts), drawn: false};
  const done = (j, note = "") => {
    if (HV !== asked) return;   // the records or the rules changed meanwhile: asked again for those
    const list = v => Array.isArray(v) ? v.filter(Array.isArray) : [];
    if (j) Object.assign(asked, {matches: list(j.matches), slow: Array.isArray(j.slow) ? j.slow : []});
    asked.note = note;
    if (asked.drawn && (note || asked.matches?.length || asked.slow?.length)) hAgain();
  };
  return asked.got = api(`profiles/${PROFILE.id}/visit-workouts`).then(r => r.ok ? r.json() : null).catch(() => null).then(j => {
    if (!j) return done(null, "Visits counted as workouts couldn't be loaded, so none are shown here.");
    if (j.rules === asked.print) return done(j);
    // other rules than these: read again (settingsLoad, app.js); changed, they're asked for as the tab is drawn again
    return settingsLoad().then(() => HV !== asked ? null : JSON.stringify(CFG.visitWorkouts) !== rules ? asked.drawn && hAgain()
      : done(null, "The workout rules were changed since this page read them: reload the page to count visits as workouts."));
  });
}
function hMatched() {
  hAsk();
  if (!CFG.visitWorkouts.length || !HV) return H_NONE;
  if (HV.matches) return HV;
  HV.drawn = true;   // drawn without it: drawn again once it's here
  return {...H_NONE, note: HV.note || ""};
}
/* Body and activity drawn again with the answer, if it's shown, focus kept (keepFocus); a chart with focus keeps it too,
   though its name changes with what it now counts (the steps' finding counts the visits as workouts) */
function hAgain() {
  H = null;
  if (state.tab !== "health") return;
  const a = document.activeElement, card = a instanceof SVGElement && a.getAttribute("role") === "application" ? a.closest(".card[id]") : null;
  const at = card ? [...card.querySelectorAll("svg[role=application]")].indexOf(a) : -1, top = card ? a.getBoundingClientRect().top : 0;
  keepFocus(renderHealth);
  const s = card && document.activeElement === document.body ? document.getElementById(card.id)?.querySelectorAll("svg[role=application]")[at] : null;
  if (s) { s.focus({preventScroll: true}); keepAt(s, top); keepSight(s, top); }
}
/* (#1468) a list of workout rules' fingerprint, as the server makes it (settings.rules_print): the SHA-256 of
   [[match, regex, name, minutes], ...] as JSON, in hex. A browser's crypto.subtle is only there over HTTPS, and
   Sanguity is often reached over plain HTTP at home, so SHA-256 is worked out here (sha256Hex) */
function sha256Hex(text) {
  const K = [0x428a2f98, 0x71374491, 0xb5c0fbcf, 0xe9b5dba5, 0x3956c25b, 0x59f111f1, 0x923f82a4, 0xab1c5ed5,
    0xd807aa98, 0x12835b01, 0x243185be, 0x550c7dc3, 0x72be5d74, 0x80deb1fe, 0x9bdc06a7, 0xc19bf174, 0xe49b69c1,
    0xefbe4786, 0x0fc19dc6, 0x240ca1cc, 0x2de92c6f, 0x4a7484aa, 0x5cb0a9dc, 0x76f988da, 0x983e5152, 0xa831c66d,
    0xb00327c8, 0xbf597fc7, 0xc6e00bf3, 0xd5a79147, 0x06ca6351, 0x14292967, 0x27b70a85, 0x2e1b2138, 0x4d2c6dfc,
    0x53380d13, 0x650a7354, 0x766a0abb, 0x81c2c92e, 0x92722c85, 0xa2bfe8a1, 0xa81a664b, 0xc24b8b70, 0xc76c51a3,
    0xd192e819, 0xd6990624, 0xf40e3585, 0x106aa070, 0x19a4c116, 0x1e376c08, 0x2748774c, 0x34b0bcb5, 0x391c0cb3,
    0x4ed8aa4a, 0x5b9cca4f, 0x682e6ff3, 0x748f82ee, 0x78a5636f, 0x84c87814, 0x8cc70208, 0x90befffa, 0xa4506ceb,
    0xbef9a3f7, 0xc67178f2];
  const b = new TextEncoder().encode(text), n = (b.length + 72) >> 6 << 6, m = new Uint8Array(n), v = new DataView(m.buffer);
  m.set(b); m[b.length] = 0x80;
  v.setUint32(n - 8, Math.floor(b.length / 2 ** 29)); v.setUint32(n - 4, b.length * 8 >>> 0);
  const h = [0x6a09e667, 0xbb67ae85, 0x3c6ef372, 0xa54ff53a, 0x510e527f, 0x9b05688c, 0x1f83d9ab, 0x5be0cd19], w = new Int32Array(64), rot = (x, k) => x >>> k | x << 32 - k;
  for (let o = 0; o < n; o += 64) {
    for (let i = 0; i < 16; i++) w[i] = v.getUint32(o + i * 4);
    for (let i = 16; i < 64; i++) {
      const x = w[i - 15], y = w[i - 2];
      w[i] = (rot(x, 7) ^ rot(x, 18) ^ x >>> 3) + w[i - 16] + (rot(y, 17) ^ rot(y, 19) ^ y >>> 10) + w[i - 7] | 0;
    }
    let [a, c, d, e, f, g, k, l] = h;   // (a, b, c, d, e, f, g, h as the standard names them)
    for (let i = 0; i < 64; i++) {
      const t1 = l + (rot(f, 6) ^ rot(f, 11) ^ rot(f, 25)) + (f & g ^ ~f & k) + K[i] + w[i] | 0;
      const t2 = (rot(a, 2) ^ rot(a, 13) ^ rot(a, 22)) + (a & c ^ a & d ^ c & d) | 0;
      l = k; k = g; g = f; f = e + t1 | 0; e = d; d = c; c = a; a = t1 + t2 | 0;
    }
    [a, c, d, e, f, g, k, l].forEach((x, i) => { h[i] = h[i] + x | 0; });
  }
  return h.map(x => (x >>> 0).toString(16).padStart(8, "0")).join("");
}
function rulesPrint(rules) {
  return sha256Hex(JSON.stringify(rules.map(r => [r.match, r.regex, r.name, r.minutes])));
}
/* H, made again when Units' weight has changed since it was made */
function hCurrent() { if (H && H.wu !== hWeightUnit()[0]) H = null; return H = H || hData(); }
/* the charts' window: the records bar's period; with "All", everything Body draws (hData), the lab glucose results
   beside the CGM's when they're shown (#721) */
function hSpan() {
  hCurrent();
  const l = gOpt.labs && G ? G.lab : [];
  return l.length ? [Math.min(H.first, l[0][0]), Math.max(H.last, l.at(-1)[0])] : [H.first, H.last];
}
function hRange() { return periodWindow(hSpan()); }
const inR = (pts, a, b) => pts.filter(p => p[0] >= a && p[0] <= b);
const mean = a => a.length ? a.reduce((x, y) => x + y, 0) / a.length : null;
function rolling(pts, days = 7) {  // trailing mean over the last `days` calendar days with data
  const out = []; let j = 0, s = 0;
  for (let i = 0; i < pts.length; i++) {
    s += pts[i][1];
    while (pts[j][0] <= pts[i][0] - days * DAY) { s -= pts[j][1]; j++; }
    if (i - j + 1 >= Math.min(3, days)) out.push([pts[i][0], s / (i - j + 1)]);
  }
  return out;
}
const hMonday = t => { const d = zdate(t); d.setHours(12, 0, 0, 0); d.setDate(d.getDate() - (d.getDay() + 6) % 7); return d.getTime(); };   // t's week's Monday, noon
function weekly(pts, fn = mean) {  // [[t, v...]] -> weekly buckets (Monday), averaging each column, each at its Thursday (wk: a week's, hChart)
  const m = new Map();
  for (const p of pts) { const k = hMonday(p[0]); if (!m.has(k)) m.set(k, []); m.get(k).push(p); }
  return [...m.entries()].sort((a, b) => a[0] - b[0]).map(([k, ps]) => Object.assign([k + 3 * DAY, ...ps[0].slice(1).map((_, i) => fn(ps.map(p => p[i + 1] || 0)))], {wk: true}));
}
/* a chart of weekly averages names its weeks (#721: it said "24 readings" beside its tile's 165): "20 weeks of home
   readings (161 readings) and 4 readings at visits". n: its points in the period, the keys' steps: a week's average
   (no reading of its own, p[5]) or a reading drawn on its own, at home or at a visit; of: what the weeks average, of
   which days are in the period (in unit), as its table and tile count them */
function hWeeks(n, of, days, unit) {
  const w = n.filter(p => !p[5]).length, home = n.filter(p => p[5]?.home).length, many = (k, u) => `${k.toLocaleString("en-US")} ${u}${k === 1 ? "" : "s"}`;
  return listOf([`${many(w, "week")} of ${of} (${many(days, unit)})`, home && `${many(home, "reading")} at home`, n.length - w - home && `${many(n.length - w - home, "reading")} at visits`]);
}

/* one chart: x = time [a, b]; layers: bars (stacked), band, line, dots;
   drawn with the kit (chartkit.js): its scales, axes and grid, and its crosshair, at one date on every chart of the tab,
   with the readout pinned above it. The milestones (Settings) are a faint line in each chart, named once, over the
   tab's first (hNamed, #298), as Labs' are on its event track (#294) */
let hNamed = false;
/* a point in a chart's window [a, b]: a week's average (weekly, or a layer's of weeks: every) whose week reaches into it
   too, drawn at the end it reaches over (#1155: the first and newest weeks, on Thursdays before or after the period,
   weren't drawn, their tooltips found) */
const hIn = (p, a, b, l) => p[0] >= a && p[0] <= b || (p.wk || l?.every >= 7 * DAY) && p[0] > a - 3.5 * DAY && p[0] < b + 3.5 * DAY;
/* label, noun, nav (#60): what the chart shows ("Weight"), what each point is ("reading"), and the points the
   keyboard steps through and its name counts ([[t, …]], the ones its tip reads: its readings, never an average's,
   which leaves some out, #659); h: its height with one row of time labels; fmtY: a gridline's label, its number as
   it is (ckNum, #654) with a unit's letter; count(points, a, b): what its name counts them as, in place of the noun
   (a chart of weeks, hWeeks); find: its card's finding over [a, b] in words (#1281), said after what it counts, and
   not while it's dragged to another window (the tab is drawn again, the finding with it, once it's let go). A layer
   of type "range" ({low, high, label}, #1285) is a standard range across the plot: the reference band's wash and
   edges (ckBand), its words at the right clear of the marks (ckBandLabel), as a lab's own range is drawn; put it
   first, under the marks */
function hChart(host, a, b, {h = 190, layers, fmtY = ckNum, unit = "", zero = false, tip, label = "Chart", noun = "day", nav, count, find}) {
  // its words from a to b, its name (chartKeys): a tab stop with them as it's made (#652)
  const a0 = a, b0 = b, say = (a, b, n = nav.filter(p => hIn(p, a, b))) => { const ms = msSay(a, b), f = find && a === a0 && b === b0 ? ` ${find}.` : "";
    return `${label}: ${n.length && count ? count(n, a, b) : `${n.length} ${noun}${n.length === 1 ? "" : "s"}`}${n.length ? ` from ${fmtD(Math.max(a, n[0][0]))} to ${fmtD(Math.min(b, n.at(-1)[0]))}` : " in this period"}.${f} Left and right arrow keys step through them.${ms ? " " + ms : ""}`; };
  const svg = chartSvg(say(a, b), {class: "pz ck"}); host.append(svg);
  const named = !hNamed && (hNamed = true);
  svg._draw = (a, b, live) => {   // also called live while dragging, with the new window: at the width it had, so the
    svg._hover = null;             // charts drawn before it aren't laid out again to measure it (#292)
    if (!svg.isConnected) return;   // re-rendered before this frame came round
    let lo = Infinity, hi = -Infinity;   // the values in the window, then the value axis's ends
    for (const l of layers) for (const p of l.data || []) {
      if (!hIn(p, a, b, l)) continue;
      const vs = l.type === "bars" ? [l.keys.reduce((s, _, i) => s + (p[i + 1] || 0), 0)] : l.type === "band" || l.type === "pairs" ? [p[1], p[2]] : [p[1]];
      for (const v of vs) if (v != null && isFinite(v)) { lo = Math.min(lo, v); hi = Math.max(hi, v); }
    }
    const some = isFinite(lo);
    if (some) {
      for (const l of layers) if (l.type === "target" || l.type === "range") for (const v of [l.low, l.high]) if (v != null && isFinite(v)) { lo = Math.min(lo, v); hi = Math.max(hi, v); }   // #234: in sight
      if (zero || layers.some(l => l.type === "bars")) lo = 0;
      const pad = (hi - lo) * 0.08 || Math.abs(hi) * 0.05 || 1; hi += pad; if (!zero && lo !== 0) lo -= pad;
    }
    const ticks = some ? niceTicks(lo, hi, 4) : [];
    // the values' gutter as wide as their text (#622), and as their numbers written in full ("92.5%", #654)
    const cs = live && svg._geom ? null : getComputedStyle(host), w = cs ? Math.max(260, host.clientWidth - parseFloat(cs.paddingLeft) - parseFloat(cs.paddingRight)) : svg._geom.w;
    const L = Math.max((w < 480 ? 36 : 44) * ckK(), ...ticks.map(v => labelW(String(fmtY(v)), "") + 10)), R = w - 8, x = ckScale(a, b, L, R);
    const names = [], ms = named ? MILESTONES.map(m => [dayTs(m.date), m.label]).filter(([t]) => t >= a && t <= b) : [];
    const T = ms.length ? ckFlagNames(names, ms.map(([t, n]) => ({x: x(t), text: n, title: `${n} · ${fmtD(t)}`})), L, R, 0) : 8 * ckK();
    const tk = ckTimeTicks(a, b, x, w), AX = ckAxisH(tk.rows), hh = h - 22 + AX + Math.max(0, T - 22), B = hh - AX;   // (a second row of names taller)
    svg.setAttribute("viewBox", `0 0 ${w} ${hh}`); svg.setAttribute("height", hh); svg.style.width = "100%"; svg._geom = {L, R, T, B, w};
    const navIn = nav.filter(p => hIn(p, a, b));   // the keyboard's points (#60)
    chartKeys(svg, say(a, b, navIn), () => navIn.map(p => p[0]), () => "", () => {});   // until it's drawn (below)
    if (!some) {   // nothing in the window: its plot and time axis kept, to drag back and double-click (#382)
      const g = [el("svg:rect", {x: L, y: T, width: R - L, height: B - T, fill: "transparent"}), el("svg:text", {x: (L + R) / 2, y: (T + B) / 2, "text-anchor": "middle", text: "No data in this period"}), ...names];
      ckAxis(g, tk, L, R, B, B + 16); svg.replaceChildren(...g); return;
    }
    const y = ckScale(lo, hi, B, T), g = [];
    if (hState.stays) for (const s of STAYS) if (s.te >= a && s.ts <= b) g.push(el("svg:rect", {x: x(Math.max(a, s.ts)), y: T, width: Math.max(2, x(Math.min(b, s.te)) - x(Math.max(a, s.ts))), height: B - T, fill: "var(--stay)"}));
    ckGrid(g, y, ticks, L, R, fmtY);
    { const at = g.length; msMarks(g, x, a, b, T, B, R, null);   // a faint line at each (#298), their names in its words (say, #312)
      for (const m of g.slice(at)) m.classList.add("faint");
      g.push(...names); }
    ckAxis(g, tk, L, R, B, B + 16);
    const slot = l => (R - L) / ((b - a) / (l.every || DAY));   // a bar's room: a day's or a week's
    for (const l of layers) {
      const pts = (l.data || []).filter(p => hIn(p, a, b, l)).map(p => p[0] < a || p[0] > b ? [Math.min(b, Math.max(a, p[0])), ...p.slice(1)] : p);   // a week at an end, at that end
      if (l.type === "range") ckBand(g, [{a, b, lo: l.low, hi: l.high}], x, y, L, R, T, B);   // (its words once the marks are in, below)
      else if (l.type === "target") {   // a target of the person's own (#234): a band between its ends, or a line at its one end, labelled
        const top = y(l.high ?? l.low), bot = y(l.low ?? l.high);
        if (l.low != null && l.high != null) g.push(el("svg:rect", {class: "tgt-band", x: L, y: top, width: R - L, height: Math.max(0, bot - top)}));
        for (const v of [l.low, l.high]) if (v != null) g.push(el("svg:line", {class: "tgt-edge", x1: L, x2: R, y1: y(v), y2: y(v)}));
        g.push(el("svg:text", {class: "tgt-label", x: R - 4, y: top - 4 < T + 10 ? top + 12 : top - 4, "text-anchor": "end", text: l.label}));
      } else if (l.type === "bars") {
        // a bar a pixel at most, the tallest of each (#292); each colour's bars one path, as they'd look as rects. 2 px of
        // the surface between bars with the room, and between a stack's parts (#298); without it, bars touching, as one tint
        const sl = slot(l), bw = Math.max(1, Math.min(18, sl >= 4 ? sl - 2 : sl + .5)), tot = p => l.keys.reduce((s, _, i) => s + (p[i + 1] || 0), 0), d = l.keys.map(() => "");
        for (const p of ckDecimate(pts, p => x(p[0]), 1, {lo: null, hi: tot})) { let acc = 0; l.keys.forEach((k, i) => { const v = p[i + 1] || 0; if (v <= 0) return;
          d[i] += `M${(x(p[0]) - bw / 2).toFixed(1)},${y(acc + v).toFixed(1)}h${bw.toFixed(1)}v${Math.max(0.5, y(acc) - y(acc + v) - (acc > 0 ? 2 : 0)).toFixed(1)}h${(-bw).toFixed(1)}Z`; acc += v; }); }
        d.forEach((d, i) => d && g.push(el("svg:path", {class: l.opacity ? "tint" : null, d, fill: l.colors[i], "fill-opacity": l.opacity})));   // (a tint: full in forced colours, #984)
      } else if (l.type === "band") {
        const ok = ckDecimate(pts.filter(p => p[1] != null && p[2] != null), p => x(p[0]), 1, {lo: p => p[1], hi: p => p[2], ends: true});   // its edges at each pixel (#292)
        if (ok.length > 1) g.push(el("svg:path", {d: "M" + ok.map(p => `${x(p[0])},${y(p[2])}`).join("L") + "L" + ok.slice().reverse().map(p => `${x(p[0])},${y(p[1])}`).join("L") + "Z", fill: l.color, opacity: l.opacity || .16}));
      } else if (l.type === "line") {
        // broken where readings are further apart than its gap, each run its first, lowest, highest and last at each pixel (#292)
        let d = "";
        const lone = [];   // a run of one point (the newest week after a gap, or the only one): a dot, a line of one drawing nothing (#1155); a
        // trend's (trend: an average over the readings' own dots) none
        for (let i = 0, j; i < pts.length; i = j) {
          for (j = i + 1; j < pts.length && pts[j][0] - pts[j - 1][0] <= (l.gap || 21) * DAY;) j++;
          if (j - i === 1 && !l.trend && pts[i][1] != null && isFinite(pts[i][1])) { lone.push(pts[i]); continue; }
          d += ckDecimate(pts.slice(i, j), p => x(p[0]), 1, {ends: true}).map((p, k) => `${k ? "L" : "M"}${x(p[0]).toFixed(1)},${y(p[1]).toFixed(1)}`).join("");
        }
        if (d) g.push(el("svg:path", {d, fill: "none", stroke: l.color, "stroke-width": l.width || 2, "stroke-linejoin": "round", "stroke-linecap": "round", opacity: l.opacity || 1}));
        for (const p of lone) g.push(el("svg:circle", {cx: x(p[0]), cy: y(p[1]), r: Math.max(2.5, 1.25 * (l.width || 2)), fill: l.color, opacity: l.opacity || 1}));
      } else if (l.type === "dots") {
        const r = l.r || (pts.length > 200 ? 1.8 : 3);   // the lowest and highest in each half a dot's width, and every flagged one (#292)
        for (const p of ckDecimate(pts, p => x(p[0]), r, {keep: l.flag})) { const f = l.flag && l.flag(p);   // ▲ / ▼ for a reading above or below a target of the person's own (#234)
          g.push(f ? abnMark(x(p[0]), y(p[1]), f, 4) : el("svg:circle", {cx: x(p[0]), cy: y(p[1]), r, fill: l.hollow ? "var(--surface)" : l.color, stroke: l.hollow ? l.color : "var(--surface)", "stroke-width": l.hollow ? 1.5 : 1, opacity: l.opacity || 1})); }
      } else if (l.type === "ybands") {   // ranges of the value across the chart, each labelled (the WHO's BMI categories, #195)
        l.bands.forEach(([from, to, label], i) => {
          const top = y(Math.min(hi, to)), bot = y(Math.max(lo, from));
          if (!(bot - top > 0)) return;
          if (i % 2) g.push(el("svg:rect", {x: L, y: top, width: R - L, height: bot - top, fill: "color-mix(in srgb, var(--muted) 12%, transparent)"}));
          if (from > lo && from < hi) g.push(el("svg:line", {class: "gridline band-edge", x1: L, x2: R, y1: bot, y2: bot}));
          if (bot - top >= 14) g.push(el("svg:text", {x: R - 4, y: top + 12, "text-anchor": "end", class: "band-label", text: label}));
        });
      } else if (l.type === "pairs") {   // two values of one reading, [t, a, b, flag of a, flag of b] (#180): a line between two dots; a flagged value is ▲ / ▼ (#60)
        for (const p of ckDecimate(pts, p => x(p[0]), 2 * (l.r || 3), {lo: p => Math.min(p[1] ?? p[2], p[2] ?? p[1]), hi: p => Math.max(p[1] ?? p[2], p[2] ?? p[1]), keep: p => p[3] || p[4]})) {   // #292, as dots
          const cx = x(p[0]);
          if (p[1] != null && p[2] != null) g.push(el("svg:line", {x1: cx, x2: cx, y1: y(p[1]), y2: y(p[2]), stroke: l.color, "stroke-width": 1.5, opacity: .7}));
          for (const i of [1, 2]) if (p[i] != null) g.push(p[i + 2] ? abnMark(cx, y(p[i]), p[i + 2]) : el("svg:circle", {cx, cy: y(p[i]), r: l.r || 3,
            fill: l.hollow ? "var(--surface)" : l.color, stroke: l.hollow ? l.color : "var(--surface)", "stroke-width": l.hollow ? 1.5 : 1}));
        }
      }
    }
    // a standard range's words, clear of every mark (each layer's values, both of a band's or a pair's, and a band's
    // fill between them, a point every 8 px down it, so the words fall on the empty wash and not over a day's low–high)
    const fill = (lo, hi) => { const out = []; for (let v = y(hi) + 8; v < y(lo); v += 8) out.push(v); return out; };
    for (const l of layers) if (l.type === "range" && l.label) ckBandLabel(g, l.label, {lo: l.low, hi: l.high}, y, R, T, B,
      layers.flatMap(m => m.type === "bars" || !m.data ? [] : m.data.filter(p => hIn(p, a, b, m)).flatMap(p => {
        const px = x(Math.min(b, Math.max(a, p[0]))), vs = [p[1], p[2]].filter(v => v != null && isFinite(v));
        return [...vs.map(v => y(v)), ...(m.type === "band" && vs.length === 2 ? fill(Math.min(...vs), Math.max(...vs)) : [])].map(py => [px, py]);
      })), L);
    // the crosshair at the tip's point nearest t, on every chart of the tab at once (ckSync); the tooltip this one's
    const cross = ckCross(T, B), hit = el("svg:rect", {x: L, y: T, width: R - L, height: B - T, fill: "transparent"});
    svg._hover = t => { const n = t == null ? null : tip?.(t); if (n) n.t = Math.min(b, Math.max(a, n.t)); ckCrossAt(cross, n ? x(n.t) : null); return n; };   // (a week at an end, at that end)
    const show = t => { const n = ckSync(svg, t); n ? ckTip(svg, x(n.t), n.rows) : hideTip(); return n ? tipWords(n.rows) : ""; };
    hit.addEventListener("pointermove", ev => { const r = svg.getBoundingClientRect(); show(x.inv((ev.clientX - r.left) * (w / r.width))); });
    hit.addEventListener("pointerleave", () => { ckSync(svg, null); hideTip(); });
    g.push(cross, hit);
    svg.replaceChildren(...g);
    // the keyboard (#60): the same crosshairs and tooltip as hovering
    chartKeys(svg, svg.getAttribute("aria-label"), () => navIn.map(p => p[0]), show, () => { ckSync(svg, null); hideTip(); });
  };
  requestAnimationFrame(() => svg._draw(a, b));
  return svg;
}
const nearest = (pts, t, maxDays = 3) => { let best = null; for (const p of pts) if (Math.abs(p[0] - t) <= maxDays * DAY && (!best || Math.abs(p[0] - t) < Math.abs(best[0] - t))) best = p; return best; };
const tipRow = (color, text) => el("div", {class: "s"}, color ? el("span", {class: "k", style: {background: color}}) : null, text);

/* Four sections (#276), each a heading and then its cards: Body (weight, body composition, BMI, growth), Vitals (heart
   rate and HRV, blood pressure, glucose, temperature, oxygen, breathing rate), Sleep, and Activity and fitness (steps,
   workouts, heart rate zones, VO2 max). Their tiles are one strip above them all (#1282, renderHealth). A section
   without a card is left out; with two sections or more, a bar of them above jumps to each, its heading taking focus. */
const H_SECS = [["body", "Body"], ["vitals", "Vitals"], ["sleep", "Sleep"], ["activity", "Activity and fitness"]];
function hSections(box) {
  const S = {}, bar = el("nav", {class: "chips h-secbar", "aria-label": "Sections"});
  box.append(bar);
  for (const [k, t] of H_SECS) box.append(S[k] = el("section", {class: "h-sec", id: "hs-" + k, "aria-labelledby": `hs-${k}-h`},
    el("h2", {id: `hs-${k}-h`, tabindex: -1, text: t})));
  S.done = () => {   // once the cards are in: what's empty goes, and the bar names what's left
    for (const s of box.querySelectorAll(".h-sec")) if (!s.querySelector(".card")) s.remove();
    const left = [...box.querySelectorAll(".h-sec")];
    if (left.length < 2) return bar.remove();
    bar.append(...left.map(s => el("button", {type: "button", class: "chip", text: s.firstChild.textContent, onclick: () => {
      s.scrollIntoView({behavior: smoothly(), block: "start"}); s.firstChild.focus({preventScroll: true}); }})));
  };
  return S;
}
/* the charts' header, Labs' own (#442, index.html; the period is in the records bar): what the charts can also show,
   then a Legend of the marks every chart shares (each card keys its own lines) and an ⓘ (#280; moving them is the overview strip's, #295).
   Where the phone's data come from (#444) is the page header's second line, under the headline (#1281). Made once and kept while
   the rest is drawn again (#450): a popover taken out of the page closes, and its window listeners stayed behind. */
let H_BAR = null;
function hBar() {
  if (H_BAR) return H_BAR;
  const lgBtn = el("button", {class: "btn", id: "hLegendBtn", type: "button", "aria-expanded": false, "aria-controls": "hLegendList"}, "Legend", icon("chevron-down"));
  const lgList = el("div", {class: "menu-list legend", id: "hLegendList", role: "group", "aria-labelledby": "hLegendBtn"},
    el("span", {class: "h-stay-key"}, el("i", {class: "stay-key"}), "Hospital stay"),
    el("span", {}, el("svg:svg", {viewBox: "0 0 14 12", width: 14, height: 12, "aria-hidden": "true"}, el("svg:line", {class: "msflag", x1: 7, x2: 7, y1: 0, y2: 12})), "A milestone, named over the first chart"));
  const stays = el("input", {type: "checkbox", onchange: e => { hState.stays = e.target.checked; hSave(); keepFocus(renderHealth); }});
  // on a phone (#615, core.js): all but the period behind Show, opened under the row, as Labs' are
  const nodes = [el("div", {class: "toolbar chart-bar"},
    el("button", {class: "btn show-btn", id: "hShowBtn", type: "button", "aria-expanded": false, "aria-controls": "hShowBox"}, "Show", icon("chevron-down")),
    el("div", {class: "show-box", id: "hShowBox"},
      el("div", {class: "overlays", role: "group", "aria-labelledby": "hOverlaysLbl"},
        el("span", {class: "lbl", id: "hOverlaysLbl", text: "Show on charts:"}),
        el("label", {class: "toggle"}, stays, "Hospital stays")),
      el("div", {class: "chart-aids"}, el("span", {class: "lbl lg-hd", "aria-hidden": "true", text: "Legend"}), el("div", {class: "menu pop"}, lgBtn, lgList),
        aboutWords({title: "the charts", id: "hChartsInfo"}, "Hover a chart, or step through it with the arrow keys, to see the same date on every chart. " +
          "Each tile's sparkline is the period's readings, faint (a CGM's glucose: each day's average; workouts: the minutes each week; " +
          "over more than 150 days, each week's average), and their running average, bold."))))];   // the tiles' sparklines (#1282)
  menuWire({btn: lgBtn, list: lgList, text: true});
  return H_BAR = {nodes, stays};
}
/* ---- the period's findings in words (#1281): the page header's headline, each card's line between its h3 and its
   hint, and each chart's name (hChart's find). What the readings show over the period, from what the tiles work out:
   a change, an average, a count, never a judgement of it or advice. The period as a sentence says it: "over the last
   2 years", "since diagnosis", "in 2025" */
function hPeriodSay() {
  const p = state.preset, m = msOf(p);
  if (m) return `since ${lcLabel(m.label)}`;
  if (isYearKey(p)) return `in ${p}`;
  if (p === "custom") return `from ${fmtD(state.from)} to ${isoDay(state.to) >= zToday() ? "today" : fmtD(state.to)}`;
  return p === "all" ? "over everything on file" : `over ${PRESET_TEXT[p] || "this period"}`;
}
/* a change d as words, at the size f writes it, with its unit u (" lb"): "up 4.1 lb", "down 2 bpm", or "" where it
   rounds to none (chgWords, util.js; its arrows said as words in a sentence) */
const hUpDown = (d, f, u = "") => { const w = chgWords(d, f(Math.abs(d)), u); return w === "no change" ? "" : `${w[0] === "↑" ? "up" : "down"} ${w.slice(2)}`; };
/* a measure's change over the period, its first reading in it to its latest: "Weight down 4.1 lb over the last 2
   years, from 182.0 to 177.9 lb"; its one reading; or null with none. pts [[t, v]] in the period, oldest first; du
   the change's unit where it isn't the value's (body fat's points) */
function hChgSay(name, pts, f, u, per, du = u) {
  if (!pts.length) return null;
  const v0 = pts[0][1], v1 = pts.at(-1)[1], w = hUpDown(v1 - v0, f, du);
  return pts.length === 1 ? `${name} ${f(v1)}${u} on ${fmtD(pts[0][0])}, the one reading ${per}`
    : w ? `${name} ${w} ${per}, from ${f(v0)} to ${f(v1)}${u}` : `${name} unchanged ${per}, at ${f(v1)}${u}`;
}
/* a measure's average over the period, and how it differs from the period before's (the tiles' "vs previous period")
   when that had readings: "Resting heart rate averaged 62 bpm over the last 2 years, down 2 bpm from the period
   before". per: the period's words; each: after the average (" a night"); verb: "was" for a measure that is itself
   an average (the daily average heart rate), not "averaged" twice. null with no readings in the period */
function hAvgSay(name, cur, prev, f, u, per, each = "", verb = "averaged") {
  const c = mean(cur.map(p => p[1])), b = mean(prev.map(p => p[1]));
  if (c == null) return null;
  const w = b == null ? null : hUpDown(c - b, f, u);
  return `${name} ${verb} ${f(c)}${u}${each} ${per}` + (w == null ? "" : w ? `, ${w} from the period before` : ", the same as the period before");
}
/* none in the period: "No resting heart rate readings over the last 30 days; the latest, 61 bpm, on Nov 3, 2026" */
const hNoneSay = (what, per, last, val) => `No ${what} ${per}` + (last ? `; the latest${val ? `, ${val},` : ""} on ${fmtD(last)}` : "");
/* readings one by one (temperature, oxygen typed in or at visits): how many, their lowest to highest as a range (not
   "from … to …", which says a change, hChgSay's), the latest. all [{t, v: [v]}]; val(r) a reading with its unit */
function hReadsSay(what, all, val, per) {
  const last = all.at(-1);
  if (all.length === 1) return `1 ${what} reading ${per}, ${val(last)} on ${fmtD(last.t)}`;
  const vs = all.map(r => r.v[0]), lo = val({v: [Math.min(...vs)]}), hi = val({v: [Math.max(...vs)]});
  // the unit both ends share said once ("36.8–37.1 °C"): their common end, past any figure (#874: no number read here)
  let k = 0;
  while (k < lo.length && k < hi.length && lo[lo.length - 1 - k] === hi[hi.length - 1 - k]) k++;
  while (k && "0123456789.,".includes(lo[lo.length - k])) k--;
  const unit = lo.slice(lo.length - k);
  const span = lo === hi ? `all ${lo}` : `ranging ${k && unit.trim() ? `${lo.slice(0, -k)}–${hi}` : `${lo} to ${hi}`}`;
  return `${all.length} ${what} readings ${per}, ${span}, the latest ${val(last)} on ${fmtD(last.t)}`;
}
/* the readings at visits in the period a clinic's report flagged, as words to add, or "": those flagged high or low
   against the report's own range, those against a range from Settings (p.rs, ranges.js applyRangeOverrides), and
   those flagged without saying which way (flagOut, ranges.js) each said as what they are */
function hFlagSay(rs) {
  const vis = rs.filter(r => !r.home && r.f.some(Boolean)), out = (r, own) => r.f.some((f, i) => flagOut(f) && (r.rs?.[i] === "settings") === own);
  const rep = vis.filter(r => out(r, false)).length, set = vis.filter(r => !out(r, false) && out(r, true)).length, nei = vis.filter(r => !r.f.some(flagOut)).length;
  const parts = [rep && `${rep} flagged high or low on ${rep === 1 ? "its report" : "their reports"}`,
    set && `${set} high or low against a ${RANGE_FROM_SETTINGS}`, nei && `${nei} flagged on ${nei === 1 ? "its report" : "their reports"} without saying which way`];
  return parts.some(Boolean) ? `; at visits, ${listOf(parts)}` : "";
}
/* a tile's sparkline (#1282), as the Overview's Readings have them: the points pts [[t, v]] it's given faint (the
   period's readings for most tiles, each day's average for a CGM's glucose, the minutes each week for workouts; over
   more than 150 days, their weekly averages: a day's each would be a smudge at a tile's width), their average over the
   last `days` (rolling) as the trend in --measure, the latest's dot on it (chartkit.js ckSpark) */
const hSpark = (pts, days = 7) => { pts = pts.filter(p => Number.isFinite(p[1]));
  const faint = pts.length > 1 && pts.at(-1)[0] - pts[0][0] > 150 * DAY ? weekly(pts.map(p => [p[0], p[1]])) : pts;
  return ckSpark(faint.map(p => ckPt(p[0], p[1])), {band: false, color: "var(--measure)", trend: rolling(pts, days)}); };
/* the card's line: the finding as the Overview's featured trend says its own (.ov-feat-find), dates kept whole */
const hFind = s => el("p", {class: "ov-feat-find h-find"}, ...keepDates(s + "."));
function renderHealth() {
  const box = $("#view-health");
  hNamed = false;   // the milestones named over the first chart drawn (hChart)
  tabHead();   // the tab's name until there are readings to say (#1281)
  for (const n of [...box.childNodes]) if (!WATCH || !H_BAR?.nodes.includes(n)) n.remove();   // all but the header (hBar)
  // a card's heading row, under its section's: its title (its tile focuses it, #455) and Chart | Table (#60)
  const head = (title, key) => el("div", {class: "list-hd"}, el("h3", {tabindex: -1, text: title}), el("span", {class: "spacer"}), viewSeg(key, title, renderHealth));
  if (!WATCH) {   // #199: what would be here, and where it comes from (its owners and editors set the phone up)
    box.append(emptyState("Steps, sleep, heart rate and weight from a phone, watch or smart scale appear here once a phone sends them.",
      canEdit() ? {href: `sources.html?profile=${PROFILE.id}#phone`, text: "Connect a phone"} : null));
    const S = hSections(box);
    growthCard(S.body, head);   // a child's growth from the records (#196)
    return S.done();
  }
  hCurrent();
  const [a, b] = hRange(), len = b - a, long = len > 150 * DAY;
  // the charts' header (hBar, above), kept: a Legend or ⓘ open stays open while the rest is drawn again (#450)
  const bar = hBar();
  bar.stays.checked = hState.stays;
  const noStays = !STAYS.length;   // nothing to shade: no toggle, no Legend entry (#479)
  bar.stays.closest(".overlays").hidden = noStays; bar.nodes[0].querySelector(".h-stay-key").hidden = noStays;
  if (bar.nodes[0].parentNode !== box) box.prepend(...bar.nodes);
  if (b < H.first || a > H.last) box.append(wayBack("readings from the phone, watch or scale"));   // #382
  /* the tiles (#1282): one strip under the charts' header, six a row at most (.h-tiles, app.css), each with its
     sparkline and jumping to its card. A tile is made only with its card's readings, so each has its card; with
     nothing to compare with, its change line says so or gives the latest reading's date, never left empty */
  const strip = el("div", {class: "tiles ov-read h-tiles", role: "group", "aria-label": "Readings"});
  bar.nodes.at(-1).after(strip);   // under the period (on a phone, the toolbar's) it's for
  const S = hSections(box);
  const prev = pts => inR(pts, a - len, a), tDays = long ? 30 : 7;
  const wAll = [...H.scale, ...H.clinic].sort((p, q) => p[0] - q[0]), wIn = inR(wAll, a, b);
  const tile = (label, val, unit, delta, href, spark = null, orig = null) => strip.append(el("button", {class: "tile", "data-card": href,
    onclick: () => { const c = $(href); if (!c) return;   // to its card, its heading focused, as the bar's section's is (#455)
      c.scrollIntoView({behavior: smoothly(), block: "start"}); c.querySelector("h3")?.focus({preventScroll: true}); }},
    el("span", {class: "lbl", text: label}), el("span", {class: "val"}, val, el("small", {text: unit})), el("span", {class: "delta"}, keepDates(delta)), orig, spark));
  const none = (pts, what = "readings") => `no ${what} this period\u00a0· latest ${fmtD(pts.at(-1)[0])}`;   // a tile's change line with none in the period
  const NO_EARLIER = "no earlier readings to compare";
  // the change as ↑ or ↓ and its size, or "no change" where it rounds to none: never ▲ / ▼, which mark a result's own
  // flags (#301, #615, #298)
  const chg = (cur, base, f, u = "") => cur == null || base == null ? "" : chgWords(cur - base, f(Math.abs(cur - base)), u);   // (util.js)
  // a measure with one reading or none in the period (#736): that one and its date, or the latest before it
  const oneOf = (pIn, all, f, u, what) => pIn.length > 1 ? `${chg(pIn.at(-1)[1], pIn[0][1], f, u)} this period` : pIn.length ? `one reading this period\u00a0· ${fmtD(pIn[0][0])}` : none(all, what);
  const latestW = wIn.length ? wIn[wIn.length - 1] : wAll[wAll.length - 1];
  if (wAll.length) tile("Weight", latestW[1].toFixed(1), H.wu, oneOf(wIn, wAll, v => v.toFixed(1), " " + H.wu, "weights"), "#h-body", hSpark(wIn, 14),
    H.wu === "lb" ? null : el("span", {class: "orig", text: `Reported ${(latestW[1] / H.wf).toFixed(1)} lb`}));   // #769: as the Overview's tile, the reported beside the converted
  bmiTile(tile, a, b);   // BMI (#195, below)
  const fIn = inR(H.fat, a, b);
  if (H.fat.length) tile("Body fat", (fIn.at(-1) || H.fat.at(-1))[1].toFixed(1), "%", oneOf(fIn, H.fat, v => v.toFixed(1), " pts"), "#h-body", hSpark(fIn, 14));
  const rIn = mean(inR(H.rest, a, b).map(p => p[1])), rPrev = mean(prev(H.rest).map(p => p[1]));
  if (H.rest.length) tile("Resting heart rate", rIn != null ? Math.round(rIn) : "–", "bpm avg", rIn == null ? none(H.rest) : rPrev != null ? `${chg(rIn, rPrev, v => Math.round(v), " bpm")} vs previous period` : NO_EARLIER,
    "#h-heart", hSpark(inR(H.rest, a, b), tDays));
  vitalTiles(tile, a, b);   // the latest blood pressure (#180)
  gTile(tile, a, b);   // blood glucose (#181, below)
  const sIn = inR(H.sleep, a, b), sAvg = mean(sIn.map(p => p[1])), sPrev = mean(prev(H.sleep).map(p => p[1]));
  // the stage averages are hours (H.sleep's p[2], p[3]); shown in minutes, as the chart's tooltip and table give them (#216)
  if (H.sleep.length) tile("Sleep", sAvg != null ? sAvg.toFixed(1) : "–", "h / night", sIn.some(p => p[2] + p[3] + p[4] > 0) ? (st => `${Math.round(mean(st.map(p => p[2])) * 60)} min deep\u00a0· ${Math.round(mean(st.map(p => p[3])) * 60)} min REM`)(sIn.filter(p => p[2] + p[3] + p[4] > 0))
    : sIn.length ? `${sIn.length} night${sIn.length === 1 ? "" : "s"}\u00a0· no stage data` : none(H.sleep, "nights of sleep"), "#h-sleep", hSpark(sIn, tDays));
  const stIn = mean(inR(H.steps, a, b).map(p => p[1])), stPrev = mean(prev(H.steps).map(p => p[1]));
  if (H.steps.length) tile("Steps", stIn != null ? Math.round(stIn).toLocaleString("en-US") : "–", "/ day", stIn == null ? none(H.steps, "step counts") : stPrev != null ? `${chg(stIn, stPrev, v => Math.round(v).toLocaleString("en-US"))} vs previous period` : NO_EARLIER,
    "#h-activity", hSpark(inR(H.steps, a, b), tDays));
  // workouts: the minutes each week of the period, Monday's (hMonday), their weeks without any as none. The sparkline
  // starts at the period's first whole week where there are two more after it: a part week's few days would draw as a
  // week with fewer minutes and pull the trend down (#1282)
  const exIn = H.ex.filter(x => x.t >= a && x.t <= b), exWk = new Map();
  let wk0 = hMonday(a);
  if (isoDay(wk0) < isoDay(a) && hMonday(wk0 + 7 * DAY) + 14 * DAY <= b) wk0 = hMonday(wk0 + 7 * DAY);
  for (let t = wk0; t <= b; t += 7 * DAY) exWk.set(hMonday(t), 0);
  for (const x of exIn) if (hMonday(x.t) >= wk0) exWk.set(hMonday(x.t), (exWk.get(hMonday(x.t)) || 0) + x.min);
  if (H.ex.length) tile("Workouts", exIn.length, exIn.length === 1 ? "session" : "sessions", exIn.length ? `${Math.round(exIn.reduce((s, x) => s + x.min, 0) / 60 * 10) / 10} hours total`
    : `none this period\u00a0· latest ${fmtD(H.ex.at(-1).t)}`, "#h-activity", hSpark([...exWk].sort((p, q) => p[0] - q[0]), 28));
  if (!strip.childNodes.length) strip.remove();

  /* the findings (#1281, hChgSay and the rest above): each card's, from what the tiles above work out, and the
     headline's, the first two of weight's change, resting heart rate's, sleep's and steps' averages, in the page header
     with where the readings come from under it */
  const per = hPeriodSay(), f1v = v => v.toFixed(1), r0 = v => Math.round(v), n0 = v => Math.round(v).toLocaleString("en-US");
  const lastOf = pts => pts.at(-1)?.[0];
  const F = {};
  F.weight = wAll.length ? hChgSay("Weight", wIn, f1v, " " + H.wu, per) || hNoneSay("weights", per, lastOf(wAll), wAll.at(-1)[1].toFixed(1) + " " + H.wu) : null;
  F.fat = hChgSay("Body fat", fIn, f1v, "%", per, " points") || (H.fat.length ? hNoneSay("body fat readings", per, lastOf(H.fat)) : null);
  F.lean = hChgSay("Lean mass", inR(H.lean, a, b), f1v, " " + H.wu, per) || (H.lean.length ? hNoneSay("lean mass readings", per, lastOf(H.lean)) : null);
  F.body = F.weight || F.fat || F.lean;
  F.rest = hAvgSay("Resting heart rate", inR(H.rest, a, b), prev(H.rest), r0, " bpm", per);
  F.heart = F.rest || hAvgSay("Daily average heart rate", inR(H.hr, a, b), prev(H.hr), r0, " bpm", per, "", "was")
    || hNoneSay("heart rate readings", per, lastOf([...H.rest, ...H.hr].sort((p, q) => p[0] - q[0])));
  F.hrv = hAvgSay("Heart rate variability", inR(H.hrv, a, b), prev(H.hrv), r0, " ms", per) || hNoneSay("heart rate variability readings", per, lastOf(H.hrv));
  F.sleep = hAvgSay("Sleep", sIn, prev(H.sleep), f1v, " h", per, " a night") || hNoneSay("nights of sleep", per, lastOf(H.sleep));
  const exW = exIn.length ? `${exIn.length} workout${exIn.length === 1 ? "" : "s"}` : "no workouts";
  F.steps = hAvgSay("Steps", inR(H.steps, a, b), prev(H.steps), n0, "", per, " a day") || (H.steps.length ? hNoneSay("steps", per, lastOf(H.steps)) : null);
  F.activity = stIn == null && !exIn.length ? hNoneSay(H.steps.length ? "steps or workouts" : "workouts", per, Math.max(lastOf(H.steps) || 0, H.ex.at(-1)?.t || 0) || null)
    : F.steps ? `${F.steps}; ${exW}` : `${exW[0].toUpperCase() + exW.slice(1)} ${per}`;
  const heads = [wIn.length > 1 ? `weight ${hUpDown(wIn.at(-1)[1] - wIn[0][1], f1v, " " + H.wu) || "unchanged"}` : null,
    rIn != null ? `resting heart rate averaging ${r0(rIn)} bpm` : null, sAvg != null ? `sleep averaging ${f1v(sAvg)} h a night` : null,
    stIn != null ? `steps averaging ${n0(stIn)} a day` : null].filter(Boolean).slice(0, 2);
  const headline = heads.length ? `${heads[0][0].toUpperCase() + heads[0].slice(1)} ${per}${heads[1] ? "; " + heads[1] : ""}.`
    : b < H.first || a > H.last ? `No readings from the phone, watch or scale ${per}.` : null;   // (blood pressure or glucose alone: the tab's name, each card its own)
  tabHead(headline, ...keepDates(`Watch and smart scale via Health Connect${WATCH.last_payload ? " · last sync " + fmtDT(WATCH.last_payload) : ""}`));

  // a measure in --measure, a second beside it in --series-2 (#1265: not ink), a visit's hollow: never a kind of record's colour (#301); the
  // steps' average in --measure over their pale tint, as a sparkline's trend over its readings, not --ink (#1264)
  const C = {w: "var(--measure)", clinic: "var(--series-2)", fat: "var(--measure)", lean: "var(--measure)", deep: "var(--seq1)", rem: "var(--seq2)", light: "var(--seq3)", steps: "var(--measure)", hr: "var(--series-2)", rest: "var(--measure)", avg: "var(--measure)"};
  const legend = items => { const k = ckLegend(items); k.classList.add("mb-2"); return k; };   // the kit's (chartkit.js): [colour, words, "line" / 1 a dot / "ring"]

  /* Chart | Table on each card (#60, head above): its charts, or one table of what they show, a row per day (or week)
     in the period, newest first, the weeks the charts draw at its ends among them (hIn, #1155). byDay([pts, …]) ->
     [{t, v: [the point from each on that day, or undefined]}] */
  const byDay = (...sets) => { const m = new Map();
    sets.forEach((pts, i) => { for (const p of pts) { if (!hIn(p, a, b)) continue; const k = isoDay(p[0]); if (!m.has(k)) m.set(k, {t: p[0], v: []}); m.get(k).v[i] = p; } });
    return [...m.values()].sort((p, q) => q.t - p.t); };
  const f1 = p => p ? p[1].toFixed(1) : "", f0 = p => p ? Math.round(p[1]).toLocaleString("en-US") : "";
  const weekOf = t => "Week of " + fmtD(t - 3 * DAY);
  const vx = {a, b, long, legend, head, byDay, per, len};   // for the readings' cards (#180); per, len: the period's words and length (#1281)
  // Body: weight and body composition, with BMI; then a child's growth
  if (wAll.length || H.fat.length || H.lean.length) {
    const tw = H.scale.some(p => p.typed), sw = H.scale.some(p => !p.typed);   // weights typed in, the scale's (#783)
    const body = el("div", {class: "card", id: "h-body"}, head("Weight & body composition", "#h-body"), hFind(F.body),
      el("p", {class: "hint", text: `${tw ? sw ? "Scale readings and weights typed in" : "Weights typed in" : "Scale readings"}, with weights taken at clinic visits filling the gaps. Each line is a 14-day average.`}), wOutWords(a, b));
    S.body.append(body);
    const wT = tgtIn("weight", H.wu), wSide = p => wT && !p[2] ? tgtSide(p[1], ...wT, 1) : "";   // a target of the person's own (#234): the scale's weights
    tgtLine(body, "weight", H.wu, wT ? inR(H.scale, a, b).map(wSide) : null);
    if (state.tables.has("#h-body")) {
      const comp = H.fat.length || H.lean.length;
      const bm = H.bmi.length > 0, who = bm && hState.bmiWho && H.bmi.some(r => !r.child);   // BMI (#195)
      body.append(...hTable("#h-body", ["Date", `Weight (${H.wu})`, "From", ...(bm ? ["BMI (kg/m²)"] : []), ...(who ? ["WHO adult category"] : []), ...(comp ? ["Body fat (%)", `Lean mass (${H.wu})`] : [])],
        byDay(wAll, H.fat, H.lean, H.bmi.map(r => [r.t, r.v, r])).map(({t, v: [w, fat, lean, bp]}) => [fmtD(t), w && wSide(w) ? [f1(w), wSide(w), TGT_WORDS[wSide(w)]] : f1(w), w ? wFrom(w, true) : "",
          ...(bm ? [bp ? bmiWords(bp[2]) : ""] : []), ...(who ? [bp && !bp[2].child ? whoWords(bp[2].v) : ""] : []), ...(comp ? [f1(fat), f1(lean)] : [])])));
    } else { body.append(legend([[C.w, tw ? sw ? "Smart scale or typed in" : "Typed in" : "Smart scale", 1], [C.clinic, "Clinic visit", "ring"], [C.w, "14-day average", "line"]])); if (wT) body.lastChild.append(tgtKey()); }
    const wTrend = rolling(wAll, 14);
    if (!state.tables.has("#h-body")) hChart(body, a, b, {h: 220, label: "Weight", noun: "reading", nav: wAll, find: F.weight, layers: [
      ...(wT ? [tgtLayer(wT)] : []),
      {type: "line", data: wTrend, color: C.w, width: 2, gap: 45, trend: true},
      {type: "dots", data: H.clinic, color: C.clinic, hollow: true, r: 3},
      {type: "dots", data: H.scale, color: C.w, opacity: .55, flag: wSide}],
      tip: t => { const p = nearest(wAll, t, len > 200 * DAY ? 10 : 4); if (!p) return null; const fat = nearest(H.fat, p[0], .6), lean = nearest(H.lean, p[0], .6);
        const bp = H.bmi.find(r => r.w === p);   // its BMI (#195)
        return {t: p[0], rows: [el("div", {class: "v", text: `${p[1].toFixed(1)} ${H.wu}`}), el("div", {class: "s", text: fmtD(p[0]) + " · " + wFrom(p)}),
          wSide(p) ? el("div", {class: "s", text: tgtWord(wSide(p))}) : null,
          bp ? el("div", {class: "s", text: `BMI ${bmiWords(bp)}`}) : null,
          fat ? tipRow(C.fat, `Body fat ${fat[1].toFixed(1)}%`) : null, lean ? tipRow(C.lean, `Lean mass ${lean[1].toFixed(1)} ${H.wu}`) : null]}; }});
    bmiChart(body, a, b, vx);   // BMI over time (#195, below)
    if ((H.fat.length || H.lean.length) && !state.tables.has("#h-body")) {
      const two = el("div", {class: "ov-cols mt-3", style: {gridTemplateColumns: "1fr 1fr"}});
      const c1 = el("div", {}, el("h4", {class: "sub", text: "Body fat (%)"})), c2 = el("div", {}, el("h4", {class: "sub", text: `Lean mass (${H.wu})`}));
      two.append(c1, c2); body.append(two);
      // each reading a dot under its 14-day average, as weight's: not joined into a sawtooth (#298). Its name and the
      // keyboard take the readings, every one: the average leaves out the first and two after a gap (#659)
      hChart(c1, a, b, {h: 150, label: "Body fat", noun: "reading", nav: H.fat, find: F.fat, layers: [{type: "line", data: rolling(H.fat, 14), color: C.fat, width: 2, gap: 45, trend: true}, {type: "dots", data: H.fat, color: C.fat, opacity: .55}],
        tip: t => { const p = nearest(H.fat, t, 10); return p && {t: p[0], rows: [el("div", {class: "v", text: `${p[1].toFixed(1)}%`}), el("div", {class: "s", text: fmtD(p[0])})]}; }});
      hChart(c2, a, b, {h: 150, label: "Lean mass", noun: "reading", nav: H.lean, find: F.lean, layers: [{type: "line", data: rolling(H.lean, 14), color: C.lean, width: 2, gap: 45, trend: true}, {type: "dots", data: H.lean, color: C.lean, opacity: .55}],
        tip: t => { const p = nearest(H.lean, t, 10); return p && {t: p[0], rows: [el("div", {class: "v", text: `${p[1].toFixed(1)} ${H.wu}`}), el("div", {class: "s", text: fmtD(p[0])})]}; }});
    }
  }
  growthCard(S.body, head);   // a child's growth charts (#196, below)

  // Vitals: heart rate and HRV, then the readings' cards (#180): blood pressure, glucose, temperature, oxygen, breathing rate
  if (H.rest.length || H.hr.length || H.hrv.length) {
    const ht = el("div", {class: "card", id: "h-heart"}, head("Heart rate", "#h-heart"), hFind(F.heart),
      el("p", {class: "hint", text: hState.hrDay ? "Resting heart rate, and the daily average heart rate inside the day's low–high range." : "Resting heart rate, each day's and its average."}));
    S.vitals.append(ht);
    const rest = H.rest, restT = rolling(rest, long ? 14 : 5);
    if (state.tables.has("#h-heart")) {
      ht.append(...hTable("#h-heart", ["Date", "Resting (bpm)", "Average (bpm)", "Low–high (bpm)", ...(H.hrv.length ? ["Heart rate variability (ms)"] : [])],
        byDay(rest, H.hr, H.hrv).map(({t, v: [r, h, hv]}) => [fmtD(t), f0(r), f0(h), h && h[2] != null ? `${Math.round(h[2])}–${Math.round(h[3])}` : "", ...(H.hrv.length ? [f0(hv)] : [])])));
    } else {
      // resting heart rate on its own scale (#298): the day's low–high, 50 to 150, left it a few pixels; that and the
      // day's average are a toggle away, remembered
      const day = hState.hrDay && H.hr.length > 0;
      if (H.hr.length) ht.append(el("div", {class: "toolbar"}, el("label", {class: "toggle"},
        el("input", {type: "checkbox", id: "hrDay", checked: day || null, onchange: e => { hState.hrDay = e.target.checked; hSave(); keepFocus(renderHealth); }}),
        "Show the day's average and low–high")));
      ht.append(legend([[C.rest, "Resting", 1], [C.rest, long ? "14-day average" : "5-day average", "line"],
        ...(day ? [[C.hr, "Daily average", "line"], ["color-mix(in srgb, " + C.hr + " 10%, transparent)", "Daily low–high"]] : [])]));
      hChart(ht, a, b, {h: 210, label: "Heart rate", noun: "day", nav: day ? H.hr : rest, find: F.heart, layers: [
        ...(day ? [{type: "band", data: H.hr.map(p => [p[0], p[2], p[3]]), color: C.hr, opacity: .1},
          {type: "line", data: H.hr, color: C.hr, width: 1.4, opacity: .8, gap: 4}] : []),
        {type: "line", data: restT, color: C.rest, width: 2, gap: 10, trend: true},
        {type: "dots", data: rest, color: C.rest, opacity: .55}],
        tip: t => { const p = (day && nearest(H.hr, t, .6)) || nearest(rest, t, long ? 4 : .6); if (!p) return null; const r = nearest(rest, p[0], .6), h = nearest(H.hr, p[0], .6);
          return {t: p[0], rows: [el("div", {class: "v", text: fmtD(p[0])}), r ? tipRow(C.rest, `Resting ${Math.round(r[1])} bpm`) : null,
            h ? tipRow(C.hr, `Average ${Math.round(h[1])} bpm${h[2] != null ? ` · range ${Math.round(h[2])}–${Math.round(h[3])}` : ""}`) : null]}; }});
      if (H.hrv.length) {
        const hv = el("div", {class: "mt-3"}, el("h4", {class: "sub", text: "Heart rate variability (ms)"})); ht.append(hv);
        hChart(hv, a, b, {h: 140, label: "Heart rate variability", noun: "day", nav: H.hrv, find: F.hrv, layers: [{type: "line", data: rolling(H.hrv, 7), color: C.rest, gap: 10, trend: true}, {type: "dots", data: H.hrv, color: C.rest, opacity: .4}],
          tip: t => { const p = nearest(H.hrv, t, .6); return p && {t: p[0], rows: [el("div", {class: "v", text: `${Math.round(p[1])} ms`}), el("div", {class: "s", text: fmtD(p[0])})]}; }});
      }
    }
  }
  renderVitals(S.vitals, vx);

  // Sleep
  if (H.sleep.length) {
    const sl = el("div", {class: "card", id: "h-sleep"}, head("Sleep by stage", "#h-sleep"), hFind(F.sleep),
      el("p", {class: "hint", text: long ? "Each bar is one week: a night's average, split by stage. Nights without stage data show as total sleep." : "Each bar is one night, split by stage. Nights without stage data show as total sleep."}));
    S.sleep.append(sl);
    const nights = H.sleep.map(p => { const st = p[2] + p[3] + p[4]; return [p[0], p[2], p[3], p[4], st > 0 ? 0 : p[1]]; });
    const sBars = long ? weekly(nights) : nights;
    const mins = v => v ? String(Math.round(v * 60)) : "";
    if (state.tables.has("#h-sleep")) sl.append(...hTable("#h-sleep", [long ? "Week" : "Night", long ? "Asleep (h, average a night)" : "Asleep (h)", "Deep (min)", "REM (min)", "Light (min)"],
      byDay(sBars).map(({t, v: [p]}) => [long ? weekOf(t) : fmtD(t), (p[1] + p[2] + p[3] + p[4]).toFixed(1), mins(p[1]), mins(p[2]), mins(p[3])])));
    else sl.append(legend([[C.deep, "Deep"], [C.rem, "REM"], [C.light, "Light"],   // the key of nights without stages only with one in the period, not a dragged window (#1284)
      sBars.some(p => p[4] > 0 && hIn(p, a, b)) && ["var(--other)", "Asleep, no stages"]].filter(Boolean)));
    if (!state.tables.has("#h-sleep")) hChart(sl, a, b, {h: 200, zero: true, fmtY: v => ckNum(v) + "h", label: long ? "Sleep, weekly averages" : "Sleep", noun: long ? "week" : "night", nav: sBars, find: F.sleep, layers: [   // over 150 days the same stacks, a week's each (#1284: a line with the stages a strip under it hid them)
      {type: "bars", data: sBars, keys: ["deep", "rem", "light", "other"], colors: [C.deep, C.rem, C.light, "var(--other)"], every: long ? 7 * DAY : DAY}],
      tip: t => { const p = nearest(sBars, t, long ? 4 : .6); if (!p) return null; const tot = p[1] + p[2] + p[3] + p[4];
        return {t: p[0], rows: [el("div", {class: "v", text: `${tot.toFixed(1)} h${long ? " avg / night" : ""}`}), el("div", {class: "s", text: long ? "Week of " + fmtD(p[0] - 3 * DAY) : fmtD(p[0])}),
          p[1] ? tipRow(C.deep, `Deep ${Math.round(p[1] * 60)} min`) : null, p[2] ? tipRow(C.rem, `REM ${Math.round(p[2] * 60)} min`) : null, p[3] ? tipRow(C.light, `Light ${Math.round(p[3] * 60)} min`) : null]}; }});
  }

  // Activity and fitness: steps and workouts, then heart rate zones on workouts (#197) and VO2 max (#226), below
  if (H.steps.length || H.ex.length) {
    const act = el("div", {class: "card", id: "h-activity"}, head("Steps and workouts", "#h-activity"), hFind(F.activity),
      el("p", {class: "hint", text: long ? "Average steps per day, by week, with a 30-day average line." : "Steps per day, with a 7-day average line."}),
      H.slow.length ? el("p", {class: "hint", text: (H.slow.length > 3 ? `${H.slow.length} workout rules` : listOf(H.slow.map(n => `“${n}”`)))
        + ` took too long to match the visit titles, so ${H.slow.length === 1 ? "its visits aren't" : "their visits aren't"} counted here. A simpler rule is matched in time.`}) : null,
      H.vwNote ? el("p", {class: "hint", text: H.vwNote}) : null);
    S.activity.append(act);
    const stBars = long ? weekly(H.steps) : H.steps;
    const sT = tgtIn("steps", "steps"), sSide = p => sT && !long ? tgtSide(p[1], ...sT, 0) : "";   // a target of the person's own (#234, #298): each day's steps
    tgtLine(act, "steps", "steps", sT ? inR(H.steps, a, b).map(p => tgtSide(p[1], ...sT, 0)) : null);
    if (state.tables.has("#h-activity")) {   // steps and workouts, by day or by week (the weeks as weekly() makes them)
      const wk = t => { const d = zdate(t); d.setHours(12, 0, 0, 0); d.setDate(d.getDate() - (d.getDay() + 6) % 7); return d.getTime() + 3 * DAY; };
      const exBy = new Map(); for (const x of exIn) { const t = long ? wk(x.t) : dayTs(isoDay(x.t)); exBy.set(t, [...(exBy.get(t) || []), x]); }
      const exPts = [...exBy.keys()].map(t => Object.assign([t], {wk: long}));   // (a week's: its row with the steps' week, hIn)
      act.append(...hTable("#h-activity", [long ? "Week" : "Date", long ? "Steps (average a day)" : "Steps", "Workouts"],
        byDay(stBars, exPts).map(({t, v: [p, e]}) => [long ? weekOf(t) : fmtD(t), p && sSide(p) ? [f0(p), sSide(p), TGT_WORDS[sSide(p)]] : f0(p),
          (exBy.get(e ? e[0] : NaN) || []).map(x => x.pt ? `${x.rule} appointment, counted as ${x.min} min` : `${capFirst(x.name || "Workout")} ${x.min} min`).join("; ")])));
    } else {   // a pale tint under the line of its average (#298), the loudest thing on the page before
      act.append(legend([[C.steps, long ? "Steps / day (weekly avg)" : "Steps", "tint"], [C.avg, long ? "30-day average" : "7-day average", "line"]]));
      if (sT) act.lastChild.append(tgtKey());
    }
    if (!state.tables.has("#h-activity")) hChart(act, a, b, {h: 190, fmtY: v => v >= 1000 ? ckNum(v / 1000) + "k" : ckNum(v), label: long ? "Steps, weekly averages" : "Steps", noun: long ? "week" : "day", nav: stBars, find: F.activity, layers: [
      ...(sT ? [tgtLayer(sT)] : []),
      {type: "bars", data: stBars.map(p => [p[0], p[1]]), keys: ["steps"], colors: [C.steps], opacity: .22,   /* light enough for the average line in --measure over it to keep 3:1 */ every: long ? 7 * DAY : DAY},
      {type: "line", data: rolling(H.steps, long ? 30 : 7), color: C.avg, width: 2, gap: 10, trend: true}],
      tip: t => { const p = nearest(stBars, t, long ? 4 : .6); return p && {t: p[0], rows: [el("div", {class: "v", text: `${Math.round(p[1]).toLocaleString("en-US")} steps${long ? " / day avg" : ""}`}), el("div", {class: "s", text: long ? "Week of " + fmtD(p[0] - 3 * DAY) : fmtD(p[0])}),
        sSide(p) ? el("div", {class: "s", text: tgtWord(sSide(p))}) : null]}; }});
    // the workouts as a calendar and their kinds (#1283, hWorkouts below; in the table instead, with Table, #60)
    if (!state.tables.has("#h-activity")) act.append(...hWorkouts(exIn, a, b, per));
  }
  hZones(S.activity, a, b, vx);
  vo2Card(S.activity, vx);
  // a period with blood pressure, glucose or other vitals but none of the four above: the first card's finding that
  // says what there is, as the headline (#1281)
  if (!headline) { const f = [...box.querySelectorAll(".h-find")].map(p => p.textContent).find(t => !/^No /.test(t)); if (f) tabHead(f, ...$("#tabLead").childNodes); }
  S.done();
}

/* ---------------------------------------------------------------- readings at home and at visits (#180, #184) */
/* Blood pressure taken at home, as the phone apps send it (watch/receiver.py's bp_readings: [time, systolic,
   diastolic, pulse, source, app]), beside the readings taken at visits: the records' systolic and diastolic series
   (C-CDA, FHIR, typed-in vitals), paired by the minute they were taken. What the records and devices say only: no
   categories or targets of Sanguity's own; a reading's own flag from a clinic's report shows, ▲ or ▼ (#60). The same
   visit's reading from two imports, or a home reading also in the records (typed in as vitals), is shown once.
   Body temperature and blood oxygen likewise (#184): a thermometer's readings (temp_readings: [time, °C, source, app])
   in the person's temperature unit (#41), and the watch's daily blood oxygen, each beside the visits' readings. */
const vitalCode = s => String(s.loinc || (/^loinc:([\w-]+)/.exec(s.key || "") || [])[1] || "");
const VITALS = {   // which of the records' series hold a vital, by LOINC code or name
  sys: s => !s.watch && (vitalCode(s) === "8480-6" || /systolic/i.test(s.name || "")),
  dia: s => !s.watch && (vitalCode(s) === "8462-4" || /diastolic/i.test(s.name || "")),
  temp: s => !s.watch && !!tempScale(s.unit) && (["8310-5", "8331-1", "8332-9", "8333-7", "8328-7", "8329-5", "8334-5"].includes(vitalCode(s))
    || (/temp/i.test(s.name || "") && !/skin|room|change/i.test(s.name || ""))),
  spo2: s => !s.watch && /%/.test(s.unit || "") && (["59408-5", "2708-6", "59417-6", "20564-1"].includes(vitalCode(s))
    || /spo2|sp o2|oxygen sat|o2 sat|pulse ox/i.test(s.name || "")),
};
/* a temperature unit as "F" or "C" (°F, [degF], Cel...), or null; a value from one to the other */
const tempScale = u => { const k = String(u || "").trim().toLowerCase().replace(/^\[|\]$/g, "").replace(/^(°|deg)\s*/, "");
  return k === "f" ? "F" : k === "c" || k === "cel" ? "C" : null; };
const toScale = (v, from, to) => from === to ? v : to === "F" ? v * 9 / 5 + 32 : (v - 32) * 5 / 9;
const minuteOf = t => Math.round(t / 6e4);
const vitalSource = (s, p) => (p[6] && p[6] !== "Clinic" ? srcName(p[6]) : "") || importName(p.imp ?? s.imp) || "the records";
/* the records' readings of a vital kept as one series or two (tests: one per value), paired by the minute:
   [{t, v: [value of each], f: [its flag], src}], oldest first; conv(series, value) puts a value in the unit shown */
function clinicReadings(tests, conv = (s, v) => v) {
  const by = new Map();
  tests.forEach((test, i) => { for (const s of SERIES.filter(test)) for (const p of s.pts) {
    if (typeof p[1] !== "number" || !isFinite(p[1]) || !isFinite(p.ts)) continue;
    const k = minuteOf(p.ts); let r = by.get(k);
    if (!r) by.set(k, r = {t: p.ts, v: [], f: [], src: ""});
    if (r.v[i] == null) { r.v[i] = conv(s, p[1]); r.f[i] = p[4] || ""; (r.rs = r.rs || [])[i] = p.rs; r.src = r.src || vitalSource(s, p); }   // rs: its range's source, for hFlagSay (#1281)
  } });
  return [...by.values()].sort((p, q) => p.t - q.t);
}
/* a clinic reading that is a home one (the same values within a minute) is left out, the home one saying so */
function notHome(home, clinic) {
  const at = new Map(home.map(h => [minuteOf(h.t), h]));
  return clinic.filter(c => { for (const d of [0, -1, 1]) { const h = at.get(minuteOf(c.t) + d);
    if (h && h.v.every((v, i) => Math.abs(v - c.v[i]) < .05)) { h.also = c.src; return false; } } return true; });
}
/* readings typed in at home (#224, server/manual_items.py) are in the phone's lists with the app "Typed in": one the
   phone sent too (the same values within a minute) is shown once, the phone's, saying so */
const TYPED = "Typed in";
function onceTyped(rows) {
  const at = new Map(rows.filter(r => !r.typed).map(r => [minuteOf(r.t), r]));
  return rows.filter(r => { if (!r.typed) return true; for (const d of [0, -1, 1]) { const p = at.get(minuteOf(r.t) + d);
    if (p && p.v.every((v, i) => Math.abs(v - r.v[i]) < .05)) { p.typedToo = true; return false; } } return true; });
}
function hVitals() {
  const ok = r => Array.isArray(r) && isFinite(zParse(r[0]));
  const home = onceTyped(((WATCH || {}).bp_readings || []).filter(r => ok(r) && isFinite(r[1]) && isFinite(r[2]))
    .map(r => ({t: zParse(r[0]), v: [+r[1], +r[2]], f: [], pulse: r[3] == null ? null : +r[3], src: r[4] ? `${r[4]} (${r[5] || "phone"})` : r[5] || "phone", home: true, typed: r[5] === TYPED}))
    .sort((p, q) => p.t - q.t));
  // body temperature (#184): in °F or °C as chosen in Settings → Units (#41), else as the visits' records give it
  const tSeries = SERIES.filter(VITALS.temp), pref = (CFG.units || {}).temperature;
  const unit = pref === "F" || pref === "C" ? pref : tSeries.map(s => tempScale(s.unit)).find(Boolean) || "C";
  const temps = onceTyped(((WATCH || {}).temp_readings || []).filter(r => ok(r) && isFinite(r[1]))
    .map(r => ({t: zParse(r[0]), v: [toScale(+r[1], "C", unit)], f: [], src: r[2] ? `${r[2]} (${r[3] || "phone"})` : r[3] || "phone", home: true, typed: r[3] === TYPED}))
    .sort((p, q) => p.t - q.t));
  // blood oxygen (#184): the phone's daily average and low; the visits' readings one by one; readings typed in at home (#224) one by one
  const M = Object.fromEntries(((WATCH || {}).metrics || []).map(m => [m.key, m])), low = Object.fromEntries(M.spo2_min ? M.spo2_min.pts : []);
  const days = (M.spo2_avg ? M.spo2_avg.pts : []).map(([d, v]) => ({t: dayTs(d), v: [v, low[d] ?? null], f: [], src: "Phone, the day's readings", home: true, day: true}));
  const typedO2 = ((WATCH || {}).spo2_readings || []).filter(r => ok(r) && isFinite(r[1]))
    .map(r => ({t: zParse(r[0]), v: [+r[1]], f: [], src: r[2] ? `${r[2]} (${r[3] || "phone"})` : r[3] || "phone", home: true, typed: r[3] === TYPED})).sort((p, q) => p.t - q.t);
  return tgtMark({bp: {home, clinic: notHome(home, clinicReadings([VITALS.sys, VITALS.dia]))},   // tgtMark: against targets of the person's own (#234)
    temp: {unit: "°" + unit, chosen: pref === unit, home: temps, clinic: notHome(temps, clinicReadings([VITALS.temp], (s, v) => toScale(v, tempScale(s.unit), unit)))},
    spo2: {home: days, typed: typedO2, clinic: notHome(typedO2, clinicReadings([VITALS.spo2]))}});
}
const bpText = r => `${r.v[0] != null ? fmtNum(r.v[0]) : "–"}/${r.v[1] != null ? fmtNum(r.v[1]) : "–"}`;
const homeAlso = r => `${r.typedToo ? " · also typed in" : ""}${r.also ? ` · also in the records (${r.also})` : ""}`;   // #224
const bpWhere = r => r.home ? `at home · ${r.src}${homeAlso(r)}` : `at a visit · ${r.src}`;
const flagsOf = (r, names = ["Systolic", "Diastolic"]) => r.f.concat(r.tf || []).slice(0, Math.max(r.f.length, (r.tf || []).length))
  .map((_, i) => r.f[i] ? `${names[i]} ${flagWord(r.f[i])}` : r.tf && r.tf[i] ? `${names[i]} ${tgtWord(r.tf[i])}` : "").filter(Boolean).join(", ");   // a clinic's flag, or above or below your target (#234)
/* the tile: the latest reading in the period, at home or at a visit; its sparkline the systolic pressures' (#1282) */
function vitalTiles(tile, a, b) {
  H.vit = H.vit || hVitals();
  const {home, clinic} = H.vit.bp, all = [...home, ...clinic].filter(r => r.t >= a && r.t <= b).sort((p, q) => p.t - q.t);
  if (!home.length && !clinic.length) return;
  const last = all.at(-1);
  tile("Blood pressure", last ? bpText(last) : "–", "mmHg", last ? `${all.length} reading${all.length === 1 ? "" : "s"}\u00a0· latest ${last.home ? "at home" : "at a visit"}, ${fmtD(last.t)}`
    : `no readings this period\u00a0· latest ${fmtD(Math.max(home.at(-1)?.t || 0, clinic.at(-1)?.t || 0))}`, "#h-bp", hSpark(all.map(r => [r.t, r.v[0]]), 14));
}
/* Vitals' cards after the heart rate's (#276): blood pressure, glucose, temperature, oxygen and breathing rate */
function renderVitals(box, vx) {
  const {a, b, long, legend, head, per} = vx;
  H.vit = H.vit || hVitals();
  const {home, clinic} = H.vit.bp;
  if (home.length || clinic.length) bpCard(box, a, b, long, legend, head, home, clinic, per);
  hGlucose(box, a, b, vx);   // blood glucose (#181, below)
  if (H.vit.temp.home.length || H.vit.temp.clinic.length) tempCard(box, a, b, legend, head, H.vit.temp, per);
  if (H.vit.spo2.home.length || H.vit.spo2.typed.length || H.vit.spo2.clinic.length) oxygenCard(box, a, b, long, legend, head, H.vit.spo2, per);
  respCard(box, vx);   // respiratory rate (#226), below
}
function bpCard(box, a, b, long, legend, head, home, clinic, per) {
  const C = {home: "var(--measure)", clinic: "var(--series-2)"}, inP = r => r.t >= a && r.t <= b;
  // the finding (#1281): the home readings' average, else the visits' latest; how many a report flagged
  const hm = home.filter(inP), cl = clinic.filter(inP), avg = i => { const m = mean(hm.map(r => r.v[i]).filter(v => v != null)); return m == null ? "–" : fmtNum(Math.round(m)); };
  const latest = [...home, ...clinic].sort((p, q) => p.t - q.t).at(-1);
  const find = (hm.length ? `Home readings averaged ${avg(0)}/${avg(1)} mmHg ${per} (${hm.length} reading${hm.length === 1 ? "" : "s"})${cl.length ? `, with ${cl.length} more at visits` : ""}`
    : cl.length ? `${cl.length} reading${cl.length === 1 ? "" : "s"} at visits ${per}, the latest ${bpText(cl.at(-1))} mmHg on ${fmtD(cl.at(-1).t)}`
    : hNoneSay("blood pressure readings", per, latest?.t, latest && bpText(latest) + " mmHg")) + hFlagSay(cl);
  const card = el("div", {class: "card", id: "h-bp", tabindex: -1}, head("Blood pressure", "#h-bp"), hFind(find),
    el("p", {class: "hint", text: long ? "Home readings as weekly averages, the band from diastolic up to systolic; readings at visits one by one, systolic above diastolic."
      : "Each reading's two pressures, systolic above diastolic, joined by a line: taken at home, and at visits."}));   // (one line with ▲▼'s words, #280)
  box.append(card);
  const all = [...home, ...clinic].filter(inP).sort((p, q) => p.t - q.t);
  const bT = [tgtIn("bp", "mmHg", "sys"), tgtIn("bp", "mmHg", "dia")];   // targets of the person's own (#234)
  tgtLine(card, "bp", "mmHg", bT.some(Boolean) ? home.filter(inP).map(r => (r.tf || []).find(Boolean) || "") : null, " Readings taken at visits keep their own report's flags.");
  if (state.tables.has("#h-bp")) {   // the list of readings: when, both pressures, pulse, where and from what
    card.append(...hTable("#h-bp", ["Date and time", "Systolic (mmHg)", "Diastolic (mmHg)", "Pulse (bpm)", "Where", "Source"],
      [...all].reverse().map(r => [fmtDT(r.t), tgtCell(r.v[0] != null ? fmtNum(r.v[0]) : "", r, 0), tgtCell(r.v[1] != null ? fmtNum(r.v[1]) : "", r, 1),
        r.pulse != null ? fmtNum(r.pulse) : "", r.home ? "Home" : "Clinic visit", r.src + homeAlso(r).replace(/ · /g, "; ")])));
    return;
  }
  card.append(legend([[C.home, long ? "At home, weekly average" : "At home", 1], [C.clinic, "At a visit", "ring"]]));
  if (bT.some(Boolean)) card.lastChild.append(tgtKey());
  if (clinic.some(r => r.f.some(Boolean))) card.querySelector(".hint").append(" ▲ or ▼ marks a value the clinic's report flagged as high or low.");
  const wk = long ? weekly(home.map(r => [r.t, r.v[0], r.v[1]])) : [];
  const homePts = home.map(r => [r.t, r.v[0], r.v[1], (r.tf || [])[0] || "", (r.tf || [])[1] || "", r]), clinicPts = clinic.map(r => [r.t, r.v[0], r.v[1], r.f[0], r.f[1], r]);
  const nav = [...(long ? wk : homePts), ...clinicPts].sort((p, q) => p[0] - q[0]);
  const bL = [tgtLayer(bT[0], "Your systolic target"), tgtLayer(bT[1], "Your diastolic target")].filter(Boolean);
  hChart(card, a, b, {h: 220, label: long ? "Blood pressure, home readings by week" : "Blood pressure", noun: "reading", nav, find,
    count: long && ((n, a, b) => hWeeks(n, "home readings", home.filter(r => r.t >= a && r.t <= b).length, "reading")), layers: long ? [...bL,
    {type: "band", data: wk, color: C.home},
    {type: "line", data: wk.map(p => [p[0], p[1]]), color: C.home, width: 1.6, every: 7 * DAY},
    {type: "line", data: wk.map(p => [p[0], p[2]]), color: C.home, width: 1.6, every: 7 * DAY},
    {type: "pairs", data: clinicPts, color: C.clinic, hollow: true, r: 3.5}] : [...bL,
    {type: "pairs", data: homePts, color: C.home, r: homePts.length > 200 ? 2 : 3},
    {type: "pairs", data: clinicPts, color: C.clinic, hollow: true, r: 3.5}],
    tip: t => { const p = nearest(nav, t, long ? 4 : 2); if (!p) return null; const r = p[5];
      if (!r) return {t: p[0], rows: [el("div", {class: "v", text: `${Math.round(p[1])}/${Math.round(p[2])} mmHg`}), el("div", {class: "s", text: `Week of ${fmtD(p[0] - 3 * DAY)} · average of the readings at home`})]};
      return {t: p[0], rows: [el("div", {class: "v", text: `${bpText(r)} mmHg`}), el("div", {class: "s", text: `${fmtDT(r.t)} · ${bpWhere(r)}`}),
        r.pulse != null ? el("div", {class: "s", text: `Pulse ${fmtNum(r.pulse)} bpm`}) : null, flagsOf(r) ? el("div", {class: "s", text: flagsOf(r)}) : null]}; }});
  // the latest readings, listed (all of them with Table)
  const recent = all.slice(-5).reverse();
  if (recent.length) card.append(el("h4", {class: "sub next", text: all.length > 5 ? `Latest 5 of ${all.length} readings in this period (Table lists them all)` : "Readings in this period"}),
    el("div", {class: "h-reads"}, ...recent.map(r => hRead(r, `${bpText(r)} mmHg`, flagsOf(r), r.pulse != null ? `pulse ${fmtNum(r.pulse)}` : ""))));
}
/* a reading as a row of the ledger (#1285), as the Overview's: where it was taken (or the phone, for a day's figures),
   the date, the value; under them what flagged it, in --crit (a clinic's report's flag, or above or below a target of
   the person's own), then more (the pulse) and its source */
function hRead(r, value, flags, more = "") {
  const rest = [more, r.day ? capFirst(r.src.replace(/^phone,?\s*/i, "")) : r.src + homeAlso(r)].filter(Boolean).join(" · ");   // (a day's: "Phone", then "The day's average")
  return el("div", {class: "ov-row still"},
    el("span", {class: "n plain", text: r.day ? "Phone" : r.home ? "At home" : "At a visit"}), el("span", {class: "r", text: r.day ? fmtD(r.t) : fmtDT(r.t)}),
    el("span", {class: "v", text: value}),
    flags || rest ? el("span", {class: "s"}, flags ? el("span", {class: "abn", text: flags}) : null, flags && rest ? " · " : "", rest) : null);
}
/* on Labs, under a vital's chart: the same vital at home, on Body and activity */
function vitalLink(s) {
  const k = !WATCH ? null : VITALS.sys(s) || VITALS.dia(s) ? "bp" : VITALS.temp(s) ? "temp" : VITALS.spo2(s) ? "spo2" : null;
  if (!k) return null;
  hCurrent(); H.vit = H.vit || hVitals();
  if (!H.vit[k].home.length && !(H.vit[k].typed || []).length) return null;   // #224: or typed in at home
  const [id, name] = {bp: ["#h-bp", "Blood pressure"], temp: ["#h-temp", "Body temperature"], spo2: ["#h-oxygen", "Blood oxygen"]}[k];
  return el("p", {class: "hint vital-link"}, k === "spo2" && H.vit.spo2.home.length ? "The phone's daily blood oxygen is beside these on " : "Readings taken at home are beside these on ",
    el("a", {href: "#health", text: `Body and activity → ${name}`, onclick: ev => { ev.preventDefault(); openVital(id); }}), ".");
}
function openVital(id) {
  if (drawerHeld(openVital, arguments)) return;   // words not saved in the drawer: asked first (drawer.js)
  closeDrawer(); pickTab("health");
  // the card gets focus once drawn; if Body and activity draws again while its data finish loading, the card is
  // replaced and focus would fall to the page, so it's given again until it stays (about a second at most)
  let frames = 0, scrolled = false;
  const give = () => {
    const c = $(id);
    if (c && document.activeElement !== c && (document.activeElement === document.body || !document.activeElement || !document.activeElement.isConnected || frames === 0)) {
      if (!scrolled) { c.scrollIntoView({behavior: smoothly(), block: "start"}); scrolled = true; }
      c.focus({preventScroll: true});
    }
    if (++frames < 60 && (!c || document.activeElement === c || document.activeElement === document.body)) requestAnimationFrame(give);
  };
  requestAnimationFrame(give);
}

/* ---------------------------------------------------------------- blood glucose (#181) */
/* A meter's readings (finger-stick) as points, and each day a continuous glucose monitor (CGM) was worn as that day's
   lowest to highest reading with its average, from the receiver's summary (server/glucose.py; no five-minute reading
   reaches the page). Time in ranges is the share of a day's CGM readings below 54, below 70 (those below 54
   included), 70–180 and above 180 mg/dL: the standard published ranges, labelled so, never advice or anyone's own
   targets. Values are in this person's lab units (#41: mg/dL, or mmol/L with the SI choice) by the metrics' conv.
   Lab glucose stays a Labs series; it is drawn here too only when asked (gOpt.labs, remembered per profile). */
const G_STD = {mg: ["54", "70", "180"], mmol: ["3.0", "3.9", "10.0"]};   // the standard ranges, as each unit writes them
// the CGM in --measure, a meter's readings and the time above range in --series-2 (#1265), a lab's results in the Labs colour (they are lab results, #301)
const G_C = {cgm: "var(--measure)", meter: "var(--series-2)", lab: "var(--c-lab)", lt54: "var(--seq1)", lt70: "var(--seq3)", in: "var(--measure)", gt180: "var(--series-2)"};
const gOpt = {labs: false};
const G_MEAL = {before: "before a meal", after: "after a meal", other: "other"};   // a typed reading's note, when chosen (#224)
const gMeter = (m, fmt, u) => `${m[2] || "Meter"}, ${fmtTime(m[0])}: ${fmt(m[1])} ${u}${m[3] ? " · " + m[3] : ""}${m[4] ? " · " + tgtWord(m[4]) : ""}`;
const gKey = () => "ht-glucose" + (PROFILE ? ":" + PROFILE.id : "");
let G;   // undefined until made, null when there is no glucose
function gData() {
  const M = Object.fromEntries(((WATCH || {}).metrics || []).filter(m => m.key.startsWith("glucose_")).map(m => [m.key, m]));
  const typed = ((WATCH || {}).glucose_readings || []).filter(r => Array.isArray(r) && isFinite(zParse(r[0])) && isFinite(r[1]));   // #224: [time, mg/dL, source, app, meal]
  const base = M.glucose_avg || M.glucose_meter;
  if (!base && !typed.length) return null;
  try { gOpt.labs = JSON.parse(localStorage.getItem(gKey()) || "{}").labs === true; } catch (e) {}
  const uc = ucChoose(base ? base.conv : WATCH.glucose_conv), mmol = !!uc && /mmol/i.test(uc.to), cv = v => v == null ? null : uc ? v * uc.a + uc.b : v;
  const col = k => M[k] ? Object.fromEntries(M[k].pts) : {};
  const [lo, hi, n, hours, lt54, lt70, inr, gt180, olt, oin, ogt, byHr] = ["min", "max", "n", "hours", "lt54", "lt70", "in", "gt180", "own_lt", "own_in", "own_gt", "hourly"].map(k => col("glucose_" + k));
  const days = (M.glucose_avg ? M.glucose_avg.pts : []).map(([d, v]) => ({t: dayTs(d), d, avg: cv(v), lo: cv(lo[d]), hi: cv(hi[d]), n: n[d] || 0,
    hours: hours[d], lt54: lt54[d], lt70: lt70[d], in: inr[d], gt180: gt180[d], olt: olt[d], oin: oin[d], ogt: ogt[d], hrs: gHrs(byHr[d], cv)}));   // own: time in the person's own range (#234); hrs: its hours (#303)
  const phone = (M.glucose_meter ? M.glucose_meter.pts : []).map(([w, v]) => [zParse(w), cv(v)]).filter(p => isFinite(p[0]));
  // readings typed in at home (#224), [t, value, source, meal note]: one the phone sent too (within a minute) once
  const near = (p, q) => Math.abs(p[0] - q[0]) <= 6e4 && Math.abs(p[1] - q[1]) < (mmol ? .05 : .5);
  const meter = [...phone, ...typed.map(r => [zParse(r[0]), cv(+r[1]), r[3] || TYPED, G_MEAL[r[4]] || ""]).filter(p => !phone.some(q => near(p, q)))]
    .sort((p, q) => p[0] - q[0]);
  // lab glucose in this chart's unit, by the server's exact factor (mg/dL to mmol/L) when the units differ
  const F = ((base ? base.conv : WATCH.glucose_conv) || {}).si?.[1], want = mmol ? "mmol/l" : "mg/dl";   // typed in only: no base (#232)
  const inUnit = (v, u) => { const k = String(u || "").toLowerCase().replace(/\s/g, "");
    return k === want ? v : !F ? null : k === "mg/dl" ? v * F : k === "mmol/l" ? v / F : null; };
  const lab = [];
  for (const s of SERIES) {
    if (s.watch || !/glucose/i.test(s.name) || /a1c|urine|\bur\b|csf|fluid|tolerance|gtt|challenge/i.test(s.name)) continue;
    for (const p of s.pts) { const v = typeof p[1] === "number" ? inUnit(p[1], s.unit) : null; if (v != null && isFinite(p.ts)) lab.push([p.ts, v, p[4], s.name]); }
  }
  lab.sort((p, q) => p[0] - q[0]);
  const all = [...days.map(d => d.t), ...meter.map(p => p[0])];
  const mT = tgtIn("glucose", uc ? uc.to : "mg/dL");   // a target of the person's own for meter readings (#234): each one's flag, p[4]
  for (const p of meter) p[4] = mT ? tgtSide(p[1], ...mT, mmol ? 1 : 0) : "";
  return {unit: uc ? uc.to : "mg/dL", mT, cT: tgtIn("cgm", uc ? uc.to : "mg/dL"), std: mmol ? G_STD.mmol : G_STD.mg, inStd: mmol ? [3.9, 10] : [70, 180], days, meter, lab,
    first: Math.min(...all), last: Math.max(...all), fmt: v => v == null ? "" : mmol ? v.toFixed(1) : String(Math.round(v))};
}
/* the CGM days and meter readings in [a, b], with the period's time in ranges (each day's weighed by its readings) */
function gPeriod(a, b) {
  const ds = G.days.filter(d => d.t >= a && d.t <= b), n = ds.reduce((s, d) => s + d.n, 0);
  const share = k => n ? ds.reduce((s, d) => s + (d[k] || 0) * d.n, 0) / n : null;
  const od = ds.filter(d => d.oin != null), on = od.reduce((s, d) => s + d.n, 0), own = k => on ? od.reduce((s, d) => s + (d[k] || 0) * d.n, 0) / on : null;   // (#234)
  return {ds, n, avg: share("avg"), lt54: share("lt54"), lt70: share("lt70"), in: share("in"), gt180: share("gt180"), od, olt: own("olt"), oin: own("oin"), ogt: own("ogt"),
    hours: ds.reduce((s, d) => s + (d.hours || 0), 0), meter: G.meter.filter(p => p[0] >= a && p[0] <= b)};
}
const gPct = v => v == null ? "–" : v > 0 && v < 0.05 ? "under 0.1%" : (v > 0 && v < 9.95 ? v.toFixed(1) : String(Math.round(v))) + "%";
const gHours = h => h == null ? "" : `${Number.isInteger(h) ? h : h.toFixed(1)} h`;
/* ---- the 24-hour profile (#303): where the period's CGM readings were at each hour of the day (their local time),
   from each day's hours as the receiver keeps them (server/glucose.py glucose_hourly), no reading itself */
/* a day's hours: its flat list, each hour its count of readings and, with any, their 5th, 25th, 50th, 75th and 95th
   percentiles -> 24 hours, each [n, p5, p25, p50, p75, p95] in the chart's unit (cv) or null; null for a day without
   them (summarised before Sanguity kept them) */
function gHrs(v, cv) {
  if (!Array.isArray(v)) return null;
  const out = [];
  for (let i = 0; i < v.length && out.length < 24;) { const n = v[i++]; out.push(n > 0 ? [n, ...v.slice(i, i += 5).map(cv)] : null); }
  return out.length === 24 ? out : null;
}
/* the period's: each hour, the percentiles of all its days' readings in it together, worked out from the days' own.
   A day's readings in an hour are taken as spread evenly between its percentiles (and past its 5th and 95th as far as
   a quarter of the way to its 25th and 75th); the period's 25th percentile, say, is where a quarter of all of them are
   below, each day weighed by its readings. One day's are its own. -> 24 × {h, n readings, d days, p: [5]} or null */
const G_Q = [.05, .25, .5, .75, .95], G_F = [0, ...G_Q, 1];
function gProfile(ds) {
  const out = [];
  for (let h = 0; h < 24; h++) {
    const hs = ds.map(d => d.hrs[h]).filter(Boolean), N = hs.reduce((s, x) => s + x[0], 0);
    if (!hs.length) { out.push(null); continue; }
    let p = hs[0].slice(1);
    if (hs.length > 1) {   // each day's knots, at G_F, seven a day; the share below x of them all
      const K = new Float64Array(hs.length * 7);
      hs.forEach(([, a, b, c, d, e], j) => K.set([a - (b - a) / 4, a, b, c, d, e, e + (e - d) / 4], j * 7));
      const below = x => { let s = 0;
        for (let j = 0, o = 0; j < hs.length; j++, o += 7) {
          if (x >= K[o + 6]) s += hs[j][0];
          else if (x >= K[o]) { let i = o; while (x >= K[i + 1]) i++; const f = i - o; s += hs[j][0] * (G_F[f] + (G_F[f + 1] - G_F[f]) * (x - K[i]) / (K[i + 1] - K[i])); }
        }
        return s / N; };
      let lo = Infinity, top = -Infinity;
      for (let o = 0; o < K.length; o += 7) { lo = Math.min(lo, K[o]); top = Math.max(top, K[o + 6]); }
      p = G_Q.map(q => { let hi = top; for (let j = 0; j < 18; j++) { const m = (lo + hi) / 2; if (below(m) >= q) hi = m; else lo = m; } return hi; });   // (the next is above this one)
    }
    out.push({h, n: N, d: hs.length, p});
  }
  return out;
}
/* on the card, under time in ranges: the profile as a chart (gDayChart) or, with Table, an hour a row; a period whose
   CGM days came before Sanguity kept their hours says so. The days are worked out once a period */
function gDay(card, P, table, legend) {
  const ds = P.ds.filter(d => d.hrs), u = G.unit, fmt = G.fmt, [, s1, s2] = G.std, lack = P.ds.length - ds.length, s = ds.length === 1 ? "" : "s";
  const box = el("div", {class: "glu-day"});
  card.append(box);
  box.append(el("h4", {class: "sub", text: `By time of day · ${ds.length && lack ? `${ds.length} of ${P.ds.length}` : P.ds.length} CGM day${P.ds.length === 1 ? "" : "s"}`}));
  if (!ds.length) return box.append(el("p", {class: "muted", text: "Not known for these CGM days: they came before Sanguity kept what this needs."}));
  box.append(aboutWords(`Each hour of the day, these days' CGM readings in it together, by their own local time: the line is their median, half of them are inside the darker band (the 25th to 75th percentile) and nine in ten inside the lighter one (the 5th to 95th). ` +
    `Each day's hours are kept as their percentiles; over more days the period's are worked out from those, each day weighed by its readings. The neutral band is the standard published range, ${s1}–${s2} ${u}: not advice, and not anyone's own target.`),
    ...present(lack ? el("p", {class: "hint", text: `The other ${lack} came before Sanguity kept each day's hours.`}) : null));
  const key = `${P.ds[0].d} ${P.ds.at(-1).d} ${P.ds.length} ${u}`, rows = G.prof?.key === key ? G.prof.rows : (G.prof = {key, rows: gProfile(ds)}).rows;
  if (table) return box.append(chartTable(["Hour", "Readings", `Median (${u})`, `25th–75th percentile (${u})`, `5th–95th percentile (${u})`],
    rows.map((r, h) => [`${ckHour(h)}–${ckHour(h + 1)}`, r ? `${r.n.toLocaleString("en-US")} on ${r.d} day${r.d === 1 ? "" : "s"}` : "No readings",
      r ? fmt(r.p[2]) : "", r ? `${fmt(r.p[1])}–${fmt(r.p[3])}` : "", r ? `${fmt(r.p[0])}–${fmt(r.p[4])}` : ""])));
  box.append(legend([[G_C.cgm, "Median", "line"], [`color-mix(in srgb, ${G_C.cgm} 45%, transparent)`, "25th–75th percentile"],
    [`color-mix(in srgb, ${G_C.cgm} 15%, transparent)`, "5th–95th percentile"], [null, `${s1}–${s2} ${u}, the standard range`, "refband"]]));
  const have = rows.filter(Boolean), n = have.reduce((t, r) => t + r.n, 0);
  gDayChart(box, rows, `Blood glucose by time of day: ${n.toLocaleString("en-US")} CGM readings on ${ds.length} day${s}, ${have.length === 24 ? "in every hour of the day"
    : `in ${have.length} hour${have.length === 1 ? "" : "s"} of the day, from ${ckHour(have[0].h)} to ${ckHour(have.at(-1).h + 1)}`}. Left and right arrow keys step through the hours.`);
}
/* the chart, at its box's width: x the day's hours (ckHourTicks), y the unit; the standard range as the neutral band
   (ckBand), its numbers at the right; the median in its 25th–75th and 5th–95th percentile bands (ckSpread), each hour's
   at its middle, apart where hours have no readings. Hovered or stepped through from the keyboard, an hour's readout:
   its median, the two bands' ends and how many readings on how many days. Not dragged: its x is no period */
function gDayChart(box, rows, label) {
  const svg = chartSvg(label, {class: "glu-prof", width: "100%"});   // a tab stop as it's made (#652)
  box.append(svg);
  const have = rows.filter(Boolean), u = G.unit, fmt = G.fmt, [, s1, s2] = G.std;
  requestAnimationFrame(() => {
    if (!svg.isConnected) return;
    let lo = Math.min(G.inStd[0], ...have.map(r => r.p[0])), hi = Math.max(G.inStd[1], ...have.map(r => r.p[4]));
    // (its foot lower with larger text, as its labels grow: room under the band for its numbers, #1074: over the curve at 200%)
    const k = ckK(), pad = (hi - lo) * .08; lo = Math.max(0, lo - pad * k); hi += pad;
    const ticks = niceTicks(lo, hi, 5), w = Math.max(260, box.clientWidth), L = Math.max((w < 480 ? 36 : 44) * k, ...ticks.map(v => labelW(ckNum(v), "") + 10));   // (as wide as its numbers, #654)
    const R = w - 8, T = 8 * k, B = T + 180, x = ckScale(0, 24, L, R);
    const y = ckScale(lo, hi, B, T), g = [], tk = ckHourTicks(x, w), st = {a: 0, b: 24, lo: G.inStd[0], hi: G.inStd[1]};
    svg.setAttribute("viewBox", `0 0 ${w} ${B + ckAxisH(tk.rows)}`); svg.setAttribute("height", B + ckAxisH(tk.rows)); svg._geom = {L, R, T, B, w};
    ckGrid(g, y, ticks, L, R);
    ckBand(g, [st], x, y, L, R, T, B);
    const runs = [];   // the hours with readings, in runs of neighbours
    rows.forEach((r, h) => { if (!r) return; const p = [h + .5, ...r.p]; if (rows[h - 1]) runs.at(-1).push(p); else runs.push([p]); });
    ckSpread(g, runs, x, y, G_C.cgm);
    ckBandLabel(g, `${s1}–${s2} standard range`, st, y, R, T, B, have.flatMap(r => r.p.map(v => [x(r.h + .5), y(v)])), L);
    ckAxis(g, tk, L, R, B, B + 16);
    const cross = ckCross(T, B), hit = el("svg:rect", {x: L, y: T, width: R - L, height: B - T, fill: "transparent"});
    const show = h => {
      const r = rows[h]; if (!r) return "";
      ckCrossAt(cross, x(h + .5));
      const nodes = [el("div", {class: "v", text: `${ckHour(h)}–${ckHour(h + 1)}`}), tipRow(G_C.cgm, `Median ${fmt(r.p[2])} ${u}`),
        el("div", {class: "s", text: `25th–75th percentile ${fmt(r.p[1])}–${fmt(r.p[3])} · 5th–95th ${fmt(r.p[0])}–${fmt(r.p[4])}`}),
        el("div", {class: "s", text: `${r.n.toLocaleString("en-US")} reading${r.n === 1 ? "" : "s"} on ${r.d} day${r.d === 1 ? "" : "s"}`})];
      ckTip(svg, x(h + .5), nodes);
      return tipWords(nodes);
    };
    const clear = () => { ckCrossAt(cross, null); hideTip(); };
    hit.addEventListener("pointermove", ev => { const b = svg.getBoundingClientRect(), at = x.inv((ev.clientX - b.left) * (w / b.width)) - .5;
      const r = have.reduce((m, r) => !m || Math.abs(r.h - at) < Math.abs(m.h - at) ? r : m, null);
      if (r && Math.abs(r.h - at) <= 1.5) show(r.h); else clear(); });
    hit.addEventListener("pointerleave", clear);
    g.push(cross, hit);
    svg.replaceChildren(...g);
    chartKeys(svg, label, () => have.map(r => r.h), show, clear);
  });
}
/* the tile, among Body and activity's; its sparkline the CGM days' averages, else the meter's readings (#1282) */
function gTile(tile, a, b) {
  if (G === undefined) G = gData();
  if (!G) return;
  const P = gPeriod(a, b), [, l, h] = G.std;
  if (P.n) tile("Glucose", G.fmt(P.avg), `${G.unit} avg`, `${gPct(P.in)} of CGM readings in ${l}–${h}`, "#h-glucose", hSpark(P.ds.map(d => [d.t, d.avg])));
  else if (P.meter.length) { const k = P.meter.filter(p => p[2]).length;   // typed in among them (#232)
    tile("Glucose", G.fmt(mean(P.meter.map(p => p[1]))), `${G.unit} avg`, `${P.meter.length} meter reading${P.meter.length === 1 ? "" : "s"}` +
      (!k ? "" : k === P.meter.length ? " typed in" : `, ${k} typed in`), "#h-glucose", hSpark(P.meter, 14)); }
  else tile("Glucose", "–", G.unit, `no readings this period\u00a0· latest ${fmtD(G.last)}`, "#h-glucose", hSpark([]));
}
/* the card: time in ranges for the period's CGM days, then the chart or its table (#60). head, legend and byDay are
   renderHealth's */
function hGlucose(box, a, b, {head, legend, byDay, per}) {
  if (G === undefined) G = gData();
  if (!G) return;
  const u = G.unit, [s0, s1, s2] = G.std, fmt = G.fmt, P = gPeriod(a, b), labs = gOpt.labs && G.lab.length > 0, table = state.tables.has("#h-glucose");
  // the finding (#1281): the CGM days' average and their share in the standard range, as the tile has them; else the
  // meter's readings; the share is the published range's, labelled so, as time in ranges below says
  const nm = P.meter.length, find = P.n ? `CGM readings averaged ${fmt(P.avg)} ${u} ${per} (${P.ds.length} day${P.ds.length === 1 ? "" : "s"}), ${gPct(P.in)} of them in the standard ${s1}–${s2} range`
      + (nm ? `; ${nm} meter reading${nm === 1 ? "" : "s"}` : "")
    : nm === 1 ? `1 meter reading ${per}, ${fmt(P.meter[0][1])} ${u} on ${fmtD(P.meter[0][0])}`
    : nm ? `${nm} meter readings ${per}, averaging ${fmt(mean(P.meter.map(p => p[1])))} ${u}` : hNoneSay("glucose readings", per, G.last);
  const card = el("div", {class: "card", id: "h-glucose"}, head("Blood glucose", "#h-glucose"), hFind(find),
    el("p", {class: "hint", text: !G.days.length && G.meter.every(m => m[2]) ? "Meter (finger-stick) readings typed in at home, as points."   // #224
      : "From a phone: each day a continuous glucose monitor (CGM) was worn, its lowest to highest reading and its average; meter (finger-stick) readings as points" + (G.meter.some(m => m[2]) ? ", those typed in at home among them, said so." : ".")}));
  box.append(card);
  tgtLine(card, "glucose", u, G.mT ? P.meter.map(p => p[4]) : null);   // targets of the person's own (#234)
  if (G.lab.length) card.append(el("div", {class: "toolbar"}, el("label", {class: "toggle"},   // on or off: a toggle chip (#353)
    el("input", {type: "checkbox", checked: gOpt.labs || null, onchange: e => { gOpt.labs = e.target.checked; try { localStorage.setItem(gKey(), JSON.stringify({labs: gOpt.labs})); } catch (x) {} keepFocus(renderHealth); }}),   // focus kept on it (#655)
    "Show lab glucose results alongside")));
  if (P.n) {   // time in ranges, the period's CGM days together: a row of the ledger a range (#1285), its share and a
    // bar of it out of the whole, below 70's with its part below 54 in that one's colour (each range's colour, G_C)
    const cover = P.ds.length ? Math.min(100, P.hours / (P.ds.length * 24) * 100) : 0;
    const bar = (...parts) => el("span", {class: "g-bar", "aria-hidden": "true"}, ...parts.filter(([, v]) => v > 0).map(([k, v]) => el("i", {class: "g-" + k, style: {width: v + "%", backgroundColor: G_C[k]}})));
    card.append(el("div", {class: "glu-tir"},
      el("h4", {class: "sub", text: `Time in ranges · ${P.ds.length} CGM day${P.ds.length === 1 ? "" : "s"} in this period, ${gPct(cover)} of the time with readings`}),
      ...[[`Below ${s0} ${u}`, P.lt54, [["lt54", P.lt54]]], [`Below ${s1} (with below ${s0})`, P.lt70, [["lt54", P.lt54], ["lt70", Math.max(0, P.lt70 - P.lt54)]]],
        [`${s1}–${s2}`, P.in, [["in", P.in]]], [`Above ${s2}`, P.gt180, [["gt180", P.gt180]]]]
        .map(([t, v, parts]) => el("div", {class: "ov-row still"}, el("span", {class: "n plain", text: t}), bar(...parts), el("span", {class: "v", text: gPct(v)}))),
      el("p", {class: "hint", text: `The standard published ranges for CGM readings (${s1}–${s2} ${u}, with below ${s1} and below ${s0} counted separately): not advice, and not anyone's own targets.`})));
    if (G.cT) {   // beside it, time in the person's own range (#234), labelled as theirs
      const t = targetOf("cgm"), who = tgtWho(t), range = tgtText("cgm", u), part = P.od.length < P.ds.length ? P.ds.length - P.od.length : 0;
      card.append(el("div", {class: "glu-tir glu-own"},
        el("h4", {class: "sub", text: `Time in your own range · ${range}, your target as your care team gave it${who ? ` (${who})` : ""}`}),
        ...(P.od.length ? [["Below it", P.olt, "lt70"], ["In it", P.oin, "in"], ["Above it", P.ogt, "gt180"]].map(([w, v, k]) =>   // each in the standard one's colour on its side
          el("div", {class: "ov-row still"}, el("span", {class: "n plain", text: w}), bar([k, v]), el("span", {class: "v", text: gPct(v)})))
          : [el("p", {class: "muted", text: "Not known for these CGM days: they came before Sanguity kept what this needs."})]),
        el("p", {class: "hint", text: `${P.od.length ? `Over ${P.od.length} CGM day${P.od.length === 1 ? "" : "s"} in this period` : ""}${part && P.od.length ? ` (${part} came before Sanguity kept what this needs)` : ""}${P.od.length ? "; t" : "T"}he standard published ranges are above, labelled as the publisher's.`})));
    }
    gDay(card, P, table, legend);   // the 24-hour profile (#303), then the days
    card.append(el("h4", {class: "sub", text: "Day by day"}));
  }
  // the days in the period, each with its meter readings and (when shown) lab results
  const meterBy = new Map(), labBy = new Map(), dayBy = new Map(G.days.map(d => [d.d, d]));
  for (const p of G.meter) { const k = isoDay(p[0]); meterBy.set(k, [...(meterBy.get(k) || []), p]); }
  if (labs) for (const p of G.lab) { const k = isoDay(p[0]); labBy.set(k, [...(labBy.get(k) || []), p]); }
  const dayPts = [...new Set([...G.days.map(d => d.d), ...meterBy.keys(), ...labBy.keys()])].sort().map(d => [dayTs(d)]);
  if (!dayPts.some(p => p[0] >= a && p[0] <= b)) return;   // none in the period: the finding says so, and the latest's date (#1281)
  if (table) {
    card.append(...hTable("#h-glucose", ["Date", `Average (${u})`, `Low–high (${u})`, `${s1}–${s2} (%)`, `Below ${s1} (%)`, `Below ${s0} (%)`, `Above ${s2} (%)`, "Hours with readings", `Meter readings (${u})`, ...(labs ? [`Lab results (${u})`] : [])],
      byDay(dayPts).map(({t}) => { const k = isoDay(t), d = dayBy.get(k), ls = labBy.get(k) || [];
        return [fmtD(t), d ? fmt(d.avg) : "", d ? `${fmt(d.lo)}–${fmt(d.hi)}` : "", d ? gPct(d.in) : "", d ? gPct(d.lt70) : "", d ? gPct(d.lt54) : "", d ? gPct(d.gt180) : "",
          d ? `${gHours(d.hours)} (${d.n} readings)` : "", (meterBy.get(k) || []).map(m => `${fmtTime(m[0])} ${fmt(m[1])}${m[2] || m[4] ? ` (${[m[2] && m[2].toLowerCase(), m[3], tgtWord(m[4])].filter(Boolean).join(", ")})` : ""}`).join("; "),
          ...(labs ? [ls.length ? [ls.map(l => `${fmt(l[1])} (${nice(l[3])})`).join("; "), ls.find(l => l[2])?.[2] || ""] : ""] : [])]; })));
    return;
  }
  card.append(legend([[G_C.cgm, "CGM daily average", "line"], ["color-mix(in srgb, " + G_C.cgm + " 30%, transparent)", "CGM daily low–high"], [G_C.meter, G.meter.some(m => m[2]) ? "Meter reading, from the phone or typed in" : "Meter reading", 1],
    ...(labs ? [[G_C.lab, "Lab result", "ring"]] : []), [null, `${s1}–${s2} ${u}, the standard range`, "refband"]]));   // the profile's wash (#1285)
  if (G.mT) card.lastChild.append(tgtKey("Your target for meter readings, as your care team gave it"));
  const runs = [];   // the CGM's days in runs, so a band never bridges the weeks between two sensors
  for (const d of G.days) { const r = runs[runs.length - 1]; if (r && d.t - r[r.length - 1].t <= 1.5 * DAY) r.push(d); else runs.push([d]); }
  const long = b - a > 200 * DAY;
  hChart(card, a, b, {h: 220, label: "Blood glucose", noun: "day", nav: dayPts, find, layers: [
    {type: "range", low: G.inStd[0], high: G.inStd[1], label: `${s1}–${s2} standard range`}, ...(G.mT ? [tgtLayer(G.mT, "Your target, meter readings")] : []),
    ...runs.flatMap(r => r.length > 1 ? [{type: "band", data: r.map(d => [d.t, d.lo, d.hi]), color: G_C.cgm}, {type: "line", data: r.map(d => [d.t, d.avg]), color: G_C.cgm, width: 1.8, gap: 2}]
      : [{type: "dots", data: [[r[0].t, r[0].avg]], color: G_C.cgm}]),
    {type: "dots", data: G.meter, color: G_C.meter, flag: p => p[4]},
    ...(labs ? [{type: "dots", data: G.lab, color: G_C.lab, hollow: true, r: 4}] : [])],
    tip: t => { const p = nearest(dayPts, t, long ? 6 : .6); if (!p) return null;
      const k = isoDay(p[0]), d = dayBy.get(k), ms = meterBy.get(k) || [], ls = labBy.get(k) || [];
      return {t: p[0], rows: [el("div", {class: "v", text: fmtD(p[0])}),
        d ? tipRow(G_C.cgm, `CGM average ${fmt(d.avg)} ${u}, ${fmt(d.lo)}–${fmt(d.hi)}`) : null,
        d ? el("div", {class: "s", text: `${s1}–${s2}: ${gPct(d.in)} · below ${s1}: ${gPct(d.lt70)} (below ${s0}: ${gPct(d.lt54)}) · above ${s2}: ${gPct(d.gt180)}`}) : null,
        d ? el("div", {class: "s", text: `${gHours(d.hours)} of readings (${d.n})`}) : null,
        ...ms.slice(0, 6).map(m => tipRow(G_C.meter, gMeter(m, fmt, u))), ms.length > 6 ? el("div", {class: "s", text: `and ${ms.length - 6} more meter readings`}) : null,
        ...ls.map(l => tipRow(G_C.lab, `${nice(l[3])}, lab: ${fmt(l[1])} ${u}${l[2] ? " · " + flagWord(l[2]) : ""}`))]}; }});
}

/* the latest few readings of a card, as rows of the ledger (hRead, #1285): text(r) -> what was measured */
function latestList(card, all, n, text, flags) {
  const recent = all.slice(-n).reverse();
  if (!recent.length) return;
  card.append(el("h4", {class: "sub next", text: all.length > n ? `Latest ${n} of ${all.length} in this period (Table lists them all)` : "In this period"}),
    el("div", {class: "h-reads"}, ...recent.map(r => hRead(r, text(r), flags(r)))));
}
/* body temperature (#184): each reading at home and at a visit, in the unit chosen */
function tempCard(box, a, b, legend, head, {unit, chosen, home, clinic}, per) {
  const C = {home: "var(--measure)", clinic: "var(--series-2)"};
  const val = r => `${r.v[0].toFixed(1)} ${unit}`, where = r => `${fmtDT(r.t)} · ${r.home ? "at home" : "at a visit"} · ${r.src}${homeAlso(r)}`;
  const flags = r => flagsOf(r, ["Temperature"]);
  const inP = [...home, ...clinic].filter(r => r.t >= a && r.t <= b).sort((p, q) => p.t - q.t), latest = [...home, ...clinic].sort((p, q) => p.t - q.t).at(-1);
  const find = (inP.length ? hReadsSay("temperature", inP, val, per) : hNoneSay("temperature readings", per, latest?.t, latest && val(latest))) + hFlagSay(inP);   // (#1281)
  const card = el("div", {class: "card", id: "h-temp", tabindex: -1}, head("Body temperature", "#h-temp"), hFind(find),
    el("p", {class: "hint", text: `Each reading of a thermometer at home, and the readings taken at visits, in ${unit}${chosen ? " (Settings → Display → Units)" : ""}.`
      + (clinic.some(r => r.f[0]) ? " ▲ or ▼ marks a reading the clinic's report flagged as high or low." : "")}));
  box.append(card);
  const all = [...home, ...clinic].filter(r => r.t >= a && r.t <= b).sort((p, q) => p.t - q.t);
  const tT = tgtIn("temp", unit);   // a target of the person's own (#234)
  tgtLine(card, "temp", unit, tT ? home.filter(r => r.t >= a && r.t <= b).map(r => (r.tf || [])[0] || "") : null);
  if (state.tables.has("#h-temp")) {
    card.append(...hTable("#h-temp", ["Date and time", `Temperature (${unit})`, "Where", "Source"],
      [...all].reverse().map(r => [fmtDT(r.t), tgtCell(r.v[0].toFixed(1), r, 0), r.home ? "Home" : "Clinic visit", r.src + homeAlso(r).replace(/ · /g, "; ")])));
    return;
  }
  card.append(legend([[C.home, "At home", 1], [C.clinic, "At a visit", "ring"]]));
  if (tT) card.lastChild.append(tgtKey());
  const homePts = home.map(r => [r.t, r.v[0], null, (r.tf || [])[0] || "", "", r]), clinicPts = clinic.map(r => [r.t, r.v[0], null, r.f[0], "", r]);
  const nav = [...homePts, ...clinicPts].sort((p, q) => p[0] - q[0]);
  hChart(card, a, b, {h: 160, label: "Body temperature", noun: "reading", nav, find, layers: [...(tT ? [tgtLayer(tT)] : []),
    {type: "pairs", data: homePts, color: C.home}, {type: "pairs", data: clinicPts, color: C.clinic, hollow: true, r: 3.5}],
    tip: t => { const p = nearest(nav, t, 2); if (!p) return null; const r = p[5];
      return {t: p[0], rows: [el("div", {class: "v", text: val(r)}), el("div", {class: "s", text: where(r)}), flags(r) ? el("div", {class: "s", text: flags(r)}) : null]}; }});
  latestList(card, all, 3, val, flags);
}
/* blood oxygen (#184): the phone's daily average above the day's low, and each reading at a visit; a reading typed in
   at home (#224) one by one, filled, as a visit's is hollow */
function oxygenCard(box, a, b, long, legend, head, {home, typed = [], clinic}, per) {
  const C = {home: "var(--measure)", typed: "var(--measure)", clinic: "var(--series-2)"};
  const val = r => r.day ? `${fmtNum(r.v[0])}% average${r.v[1] != null ? `, low ${fmtNum(r.v[1])}%` : ""}` : `${fmtNum(r.v[0])}%`;
  const where = r => r.day ? `${fmtD(r.t)} · ${r.src}` : `${fmtDT(r.t)} · ${r.home ? "at home" : "at a visit"} · ${r.src}${homeAlso(r)}`, flags = r => flagsOf(r, ["SpO2"]);
  // the finding (#1281): the phone's daily averages' span, and the readings one by one beside them; else those alone
  const hd = home.filter(r => r.t >= a && r.t <= b), ones = [...typed, ...clinic].filter(r => r.t >= a && r.t <= b).sort((p, q) => p.t - q.t);
  const latest = [...home, ...typed, ...clinic].sort((p, q) => p.t - q.t).at(-1), vs = hd.map(r => r.v[0]);
  const find = (hd.length ? `The phone's daily average ${hd.length === 1 ? `was ${fmtNum(vs[0])}% on ${fmtD(hd[0].t)}, the one day ${per}` : `ranged ${fmtNum(Math.min(...vs))}–${fmtNum(Math.max(...vs))}% ${per} (${hd.length} days)`}`
      + (ones.length ? `, and ${(nt => listOf([nt && `${nt} reading${nt === 1 ? "" : "s"} typed in`, (nc => nc && `${nc}${nt ? "" : ` reading${nc === 1 ? "" : "s"}`} at ${nc === 1 ? "a visit" : "visits"}`)(ones.length - nt)]))(ones.filter(r => r.home).length)}` : "")
    : ones.length ? hReadsSay("blood oxygen", ones, val, per) : hNoneSay("blood oxygen readings", per, latest?.t, latest && val(latest))) + hFlagSay(ones);
  const card = el("div", {class: "card", id: "h-oxygen", tabindex: -1}, head("Blood oxygen (SpO2)", "#h-oxygen"), hFind(find),
    el("p", {class: "hint", text: (home.length ? (long ? "The phone's daily average by week, the band reaching down to the week's average low" : "The phone's daily average, the band reaching down to the day's low") + "; " : "")
      + (typed.length ? "readings taken at home one by one, and " : "") + (home.length || typed.length ? "readings taken at visits one by one." : "Readings taken at visits one by one.")
      + (clinic.some(r => r.f[0]) ? " ▲ or ▼ marks a reading the clinic's report flagged as high or low." : "")}));
  box.append(card);
  const all = [...home, ...typed, ...clinic].filter(r => r.t >= a && r.t <= b).sort((p, q) => p.t - q.t);
  const oT = tgtIn("spo2", "%");   // a target of the person's own (#234): each day's average, and each reading typed in
  tgtLine(card, "spo2", "%", oT ? all.filter(r => r.home).map(r => (r.tf || [])[0] || "") : null, oT && home.length ? " At home: each day's average from the phone, and each reading typed in." : "");
  if (state.tables.has("#h-oxygen")) {
    card.append(...hTable("#h-oxygen", ["Date", "SpO2 (%)", "Day's low (%)", "Where", "Source"],
      [...all].reverse().map(r => [r.day ? fmtD(r.t) : fmtDT(r.t), tgtCell(fmtNum(r.v[0]), r, 0), r.v[1] != null ? fmtNum(r.v[1]) : "",
        r.day ? "Home, daily average" : r.home ? "Home, one reading" : "Clinic visit", r.src + homeAlso(r).replace(/ · /g, "; ")])));
    return;
  }
  card.append(legend([...(home.length ? [[C.home, long ? "Phone, weekly" : "Phone, daily average", 1]] : []), ...(typed.length ? [[C.typed, "At home, one reading", 1]] : []),
    [C.clinic, "At a visit", "ring"]]));
  if (oT) card.lastChild.append(tgtKey());
  const dayPts = home.map(r => [r.t, r.v[0], r.v[1] ?? r.v[0], r]), pts = long ? weekly(dayPts.map(p => p.slice(0, 3))) : dayPts;
  const clinicPts = clinic.map(r => [r.t, r.v[0], null, r.f[0], "", r]), typedPts = typed.map(r => [r.t, r.v[0], null, (r.tf || [])[0] || "", "", r]);
  const nav = [...(long ? pts : home.map(r => [r.t, r.v[0], r.v[1], "", "", r])), ...typedPts, ...clinicPts].sort((p, q) => p[0] - q[0]);
  hChart(card, a, b, {h: 160, fmtY: v => ckNum(v) + "%", label: long ? "Blood oxygen, weekly" : "Blood oxygen", noun: long ? "week or reading" : "day or reading", nav, find,
    count: long ? (n, a, b) => hWeeks(n, "the phone's daily averages", home.filter(r => r.t >= a && r.t <= b).length, "day")
      : n => `${n.length} ${n.length === 1 ? "day or reading" : "days and readings"}`, layers: [
    ...(oT ? [tgtLayer(oT)] : []),
    {type: "band", data: pts, color: C.home}, {type: "line", data: pts, color: C.home, width: 1.6, gap: long ? 21 : 3},
    ...(long ? [] : [{type: "dots", data: pts, color: C.home, r: pts.length > 200 ? 1.5 : 2.4, flag: p => p[3] && p[3].tf ? p[3].tf[0] : ""}]),
    {type: "pairs", data: typedPts, color: C.typed, r: 3.5},
    {type: "pairs", data: clinicPts, color: C.clinic, hollow: true, r: 3.5}],
    tip: t => { const p = nearest(nav, t, long ? 4 : .6); if (!p) return null; const r = p[5];
      if (!r) return {t: p[0], rows: [el("div", {class: "v", text: `${fmtNum(p[1])}% average, low ${fmtNum(p[2])}%`}), el("div", {class: "s", text: `Week of ${fmtD(p[0] - 3 * DAY)} · phone, daily figures`})]};
      return {t: p[0], rows: [el("div", {class: "v", text: val(r)}), el("div", {class: "s", text: where(r)}), flags(r) ? el("div", {class: "s", text: flags(r)}) : null]}; }});
  latestList(card, all, 3, val, flags);
}

/* ---------------------------------------------------------------- respiratory rate and cardio fitness (#226) */
/* The phone's daily figures from watch/receiver.py (resp and vo2max: from Health Connect, Health Auto Export or an
   uploaded Apple Health export, made the same way), a small card each. Respiratory rate is the day's average of what
   a watch measured (most measure it during sleep), beside the rates taken at visits (the records' vitals, LOINC 9279-1
   or by name, per minute), told apart. VO2 max is the watch's own estimate of cardio fitness, in mL/kg/min, shown as it
   gives it: no fitness levels or categories of Sanguity's own. */
const RESP_TEST = s => !s.watch && /min/i.test(s.unit || "") && (vitalCode(s) === "9279-1" || /respirat|\bresp\b|breathing rate/i.test(s.name || ""));
function hFitness() {
  const M = Object.fromEntries(((WATCH || {}).metrics || []).map(m => [m.key, m]));
  const days = (k, src) => (M[k] ? M[k].pts : []).map(([d, v]) => ({t: dayTs(d), v: [v], f: [], src, home: true, day: true}));
  return {resp: {home: days("resp", "phone, the day's average"), clinic: clinicReadings([RESP_TEST]), unit: (M.resp || {}).unit || "breaths/min"},
    vo2: {home: days("vo2max", "phone, the watch's estimate"), clinic: [], unit: (M.vo2max || {}).unit || "mL/kg/min"}};
}
/* respiratory rate in Vitals, VO2 max in Activity and fitness (#276) */
function respCard(box, vx) {
  const {resp} = H.fit = H.fit || hFitness();
  if (resp.home.length || resp.clinic.length) phoneDayCard(box, vx, {...resp, id: "h-resp", title: "Respiratory rate", name: "Respiratory rate", of: "the phone's daily averages", color: "var(--measure)", near: .6,
    hint: long => `${long ? "The phone's daily average by week" : "The phone's daily average"} of breaths a minute (most watches measure it asleep); visits' rates one by one.`});
}
function vo2Card(box, vx) {
  const {vo2} = H.fit = H.fit || hFitness();
  if (vo2.home.length) phoneDayCard(box, vx, {...vo2, id: "h-vo2", title: "Cardio fitness (VO2 max)", name: "VO2 max", of: "the watch's daily estimates", color: "var(--measure)", near: 4,
    hint: long => `The watch's estimate of VO2 max, the most oxygen the body uses in hard exercise, in ${vo2.unit}${long ? ", by week" : ""}: as the device gives it, without fitness levels.`});
}
/* one card: the phone's days (weekly averages over a long period) as a line with dots, the visits' readings hollow */
function phoneDayCard(box, {a, b, long, legend, head, per, len}, o) {
  const C = {home: o.color, clinic: "var(--series-2)"}, key = "#" + o.id, visits = o.clinic.length > 0, fmt = v => fmtNum(Math.round(v * 10) / 10);
  const val = r => `${fmt(r.v[0])} ${o.unit}`, flags = r => flagsOf(r, [o.name]);
  const where = r => r.day ? `${fmtD(r.t)} · ${r.src}` : `${fmtDT(r.t)} · at a visit · ${r.src}`;
  // the finding (#1281): the phone's days' average against the period before's, the visits' readings beside it
  const days = (from, to) => o.home.filter(r => r.t >= from && r.t <= to).map(r => [r.t, r.v[0]]), cl = o.clinic.filter(r => r.t >= a && r.t <= b);
  const latest = [...o.home, ...o.clinic].sort((p, q) => p.t - q.t).at(-1);
  const find = (hAvgSay(o.name, days(a, b), days(a - len, a), fmt, " " + o.unit, per)
    || (cl.length ? hReadsSay(lcLabel(o.name), cl, val, per) : hNoneSay(`${lcLabel(o.name)} readings`, per, latest?.t, latest && val(latest))))
    + (cl.length && days(a, b).length ? `; ${cl.length} at visits` : "") + hFlagSay(cl);
  const card = el("div", {class: "card", id: o.id, tabindex: -1}, head(o.title, key), hFind(find),
    el("p", {class: "hint", text: o.hint(long) + (o.clinic.some(r => r.f[0]) ? " ▲ or ▼ marks a reading the clinic's report flagged as high or low." : "")}));
  box.append(card);
  const all = [...o.home, ...o.clinic].filter(r => r.t >= a && r.t <= b).sort((p, q) => p.t - q.t);
  if (state.tables.has(key)) {
    card.append(...hTable(key, ["Date", `${o.name} (${o.unit})`, ...(visits ? ["Where"] : []), "Source"],
      [...all].reverse().map(r => [r.day ? fmtD(r.t) : fmtDT(r.t), [fmt(r.v[0]), r.f[0]], ...(visits ? [r.day ? "Phone" : "Clinic visit"] : []),
        r.day ? r.src[0].toUpperCase() + r.src.slice(1) : r.src])));
    return;
  }
  card.append(legend([[C.home, long ? "Phone, weekly average" : "Phone, by day", 1], ...(visits ? [[C.clinic, "At a visit", "ring"]] : [])]));
  const dayPts = o.home.map(r => [r.t, r.v[0], null, "", "", r]), pts = long ? weekly(o.home.map(r => [r.t, r.v[0]])) : dayPts;
  const clinicPts = o.clinic.map(r => [r.t, r.v[0], null, r.f[0], "", r]);
  const nav = [...pts, ...clinicPts].sort((p, q) => p[0] - q[0]);
  hChart(card, a, b, {h: 150, label: long ? `${o.title}, weekly` : o.title, find,
    noun: visits ? "reading" : long ? "week" : "day", nav, count: long && ((n, a, b) => hWeeks(n, o.of, o.home.filter(r => r.t >= a && r.t <= b).length, "day")), layers: [   // "readings": the phone's days and the visits'
    {type: "line", data: pts, color: C.home, width: 1.6, gap: long ? 21 : 10},
    {type: "dots", data: pts, color: C.home, r: pts.length > 200 ? 1.5 : 2.6},
    {type: "pairs", data: clinicPts, color: C.clinic, hollow: true, r: 3.5}],
    tip: t => { const p = nearest(nav, t, long ? 4 : o.near); if (!p) return null; const r = p[5];
      if (!r) return {t: p[0], rows: [el("div", {class: "v", text: `${fmt(p[1])} ${o.unit} average`}), el("div", {class: "s", text: `Week of ${fmtD(p[0] - 3 * DAY)} · phone, daily figures`})]};
      return {t: p[0], rows: [el("div", {class: "v", text: val(r)}), el("div", {class: "s", text: where(r)}), flags(r) ? el("div", {class: "s", text: flags(r)}) : null]}; }});
  latestList(card, all, 3, val, flags);
}

/* ---------------------------------------------------------------- the workouts' calendar (#1283) */
/* the period's workouts on Steps and workouts, as the Overview's steps (ovSteps): what they come to as a heading, then
   a calendar from the chart kit (ckCalendar), a week a column and a day a row, each day darker for more minutes (under
   30, 30 to 60, 60 or more), its tip the day's workouts, with the Overview's key. Its cells 6 px wide at least: where
   the period's weeks don't fit at that (a phone, or years: #735), it draws the latest weeks that do and says from when,
   the Table listing every workout; its days without one are a single path (#763). Under it the kinds as ledger rows,
   most time first, each a kind whatever its letter case (#619): its name in sentence case, how many (appointments, for
   a kind of appointments counted as workouts), the hours. Over a year or more its months have their year (#561) */
function hWorkouts(exIn, a, b, per) {
  if (!exIn.length) return [];   // (the card's finding says there were none)
  const days = new Map();
  for (const x of exIn) { const k = isoDay(x.t), v = days.get(k) || {min: 0, list: []}; v.min += x.min; v.list.push(x); days.set(k, v); }
  const n = exIn.length, words = `${n} workout${n === 1 ? "" : "s"} on ${days.size} day${days.size === 1 ? "" : "s"} ${per}`;
  const rules = [...new Set(exIn.filter(x => x.pt).map(x => x.rule))].map(r => { const xs = exIn.filter(x => x.pt && x.rule === r);
    return `${xs.length} ${r.toLowerCase()} appointment${xs.length === 1 ? "" : "s"}, counted as ${xs[0].min} min each`; });
  const span = el("p", {class: "hint h-cal-span", hidden: true});
  const cal = ckCalendar(days, a, b, {level: v => v.min < 30 ? 1 : v.min < 60 ? 2 : 3, label: words + ".", minCell: 6, sparse: true, years: true,
    tip: (t, v) => [el("div", {class: "v", text: fmtD(t)}), ...v.list.map(x => el("div", {class: "s",
      text: x.pt ? `${x.rule} appointment${x.who ? " with " + x.who : ""} · counted as ${x.min} min` : `${capFirst(x.name || "Workout")} · ${x.min} min`}))],
    onSpan: t0 => { const part = t0 > a + DAY / 2;   // the latest weeks only: from when, in words over it and in its label
      span.hidden = !part; span.textContent = part ? `The calendar shows ${fmtD(t0)} on, as much as fits here; Table lists every workout.` : "";
      return part ? `${words}; the calendar shows ${fmtD(t0)} on.` : words + "."; }});
  const kinds = new Map();
  for (const x of exIn) { const nm = x.name || "Workout", k = nm.toLowerCase(), v = kinds.get(k) || {name: capFirst(nm), n: 0, min: 0, pt: true}; v.n++; v.pt = v.pt && !!x.pt; v.min += x.min; kinds.set(k, v); }
  return [el("h4", {class: "sub next", text: words}), rules.length ? el("p", {class: "hint", text: capFirst(listOf(rules)) + "."}) : null, span, cal,
    el("div", {class: "ov-cal-key", "aria-hidden": "true"}, el("i", {class: "l0"}), "No workout", " · Less", ...[1, 2, 3].map(i => el("i", {class: "l" + i})), "More",
      el("span", {class: "hint", text: "under 30 min · 30–60 min · 60 min or more a day"})),
    el("h4", {class: "sub next", text: "By kind, the most time first"}),
    ...[...kinds.values()].sort((p, q) => q.min - p.min).map(v => el("div", {class: "ov-row still h-kind"}, el("span", {class: "n plain", text: v.name}),
      el("span", {class: "r", text: `${v.n} ${v.pt ? "appointment" : "workout"}${v.n === 1 ? "" : "s"}`}), el("span", {class: "r", text: `${Math.round(v.min / 6) / 10} h`})))];
}

/* ---------------------------------------------------------------- heart rate zones on workouts (#197) */
/* The commonly published five zones (50–60%, 60–70%, 70–80%, 80–90% and 90% and above of a maximum heart rate), from
   the maximum entered in About this person or else estimated as 220 minus the age on each workout's day, the common
   formula, said so wherever zones show. server/hrzones.py works out each workout's seconds in each zone from the
   phone's readings (WATCH.exercise[i].hr: avg, max, zmax, basis, age, zones: [below zone 1, zone 1 … 5]); without
   readings only its average and highest are shown against the zones. Without a birth date or a maximum, no zones:
   it says how to add one. A convention, never a judgement of the workout. */
const Z_PCT = [50, 60, 70, 80, 90];
const Z_C = ["var(--zone1)", "var(--zone2)", "var(--zone3)", "var(--zone4)", "var(--zone5)"];
const zoneBounds = zmax => Z_PCT.map(p => Math.floor((zmax * p + 50) / 100));   // each zone's lower limit, as hrzones.bounds
const zoneOf = (bpm, zmax) => zoneBounds(zmax).filter(x => Math.round(bpm) >= x).length;   // 0: below zone 1
const zoneRange = (k, zmax) => { const lo = zoneBounds(zmax); return k === 5 ? `${lo[4]} bpm and above` : `${lo[k - 1]}–${lo[k] - 1} bpm`; };
const zoneName = k => k ? `zone ${k}` : "below zone 1";
const zMin = s => Math.round(s / 60);
const aboutLink = () => el("a", {href: `sharing.html?profile=${PROFILE.id}#about`, text: "About this person"});
/* where a workout's zones come from, in words */
const zoneBasis = hr => hr.basis === "measured" ? `the maximum heart rate entered in About this person, ${hr.zmax} bpm`
  : `an estimated maximum heart rate of ${hr.zmax} bpm: 220 minus age ${hr.age}, the common formula`;
/* how to get zones, when there's no birth date or maximum */
const zonesNeed = () => el("p", {class: "howto zones-need"}, "Heart rate zones need a birth date or a measured maximum heart rate: ",
  canEdit() ? "add one in " : "an owner or editor can add one in ", aboutLink(), ".");
/* one workout's heart rate and zones: for the drawer (workout details) and the zones card */
function workoutZones(hr) {
  if (!hr || (hr.avg == null && hr.max == null)) return null;
  const k = v => hr.zmax ? ` (${zoneName(zoneOf(v, hr.zmax))})` : "";
  const parts = [el("p", {class: "zone-line"}, [hr.avg != null ? `Average ${Math.round(hr.avg)} bpm${k(hr.avg)}` : "", hr.max != null ? `highest ${Math.round(hr.max)} bpm${k(hr.max)}` : ""].filter(Boolean).join(" · "))];
  if (!hr.zmax) return el("div", {class: "zones-one"}, ...parts, zonesNeed());
  if (hr.zones) {
    const total = hr.zones.reduce((s, x) => s + x, 0) || 1;
    parts.push(el("table", {class: "tbl zones-tbl"}, el("caption", {class: "vh", text: "Time in each heart rate zone"}),
      el("thead", {}, el("tr", {}, ...["Zone", "Heart rate", "Time"].map(h => el("th", {scope: "col", text: h})))),
      el("tbody", {}, ...[5, 4, 3, 2, 1, 0].map(z => el("tr", {}, el("th", {scope: "row"}, z ? el("i", {class: "zone-key", style: {background: Z_C[z - 1]}}) : null, z ? `Zone ${z}` : "Below zone 1"),
        el("td", {text: z ? zoneRange(z, hr.zmax) : `under ${zoneBounds(hr.zmax)[0]} bpm`}),
        el("td", {text: `${zMin(hr.zones[z])} min${hr.zones[z] ? ` (${Math.round(hr.zones[z] / total * 100)}%)` : ""}`}))))));
  } else parts.push(el("p", {class: "muted", text: "The phone sent no readings during it, only its average and highest, so the time in each zone isn't known."}));
  parts.push(el("p", {class: "muted", text: `Zones from ${zoneBasis(hr)}. A common convention, not advice.`}));
  return el("div", {class: "zones-one"}, ...parts);
}
/* the card on Body and activity: minutes in each zone a week, from the workouts with readings; the period's workouts
   with heart rate listed, each opening its details. head, legend and byDay are renderHealth's */
function hZones(box, a, b, {long, legend, head, byDay, per}) {
  const info = (WATCH || {}).hrZones || {}, withHr = H.ex.filter(x => x.hr && (x.hr.avg != null || x.hr.max != null));
  if (!withHr.length) return;
  const inP = withHr.filter(x => x.t >= a && x.t <= b), key = "#h-zones";
  // the finding (#1281): the period's workouts with heart rate, their minutes in the zones and the zone (or zones,
  // tied) with the most; without a basis for zones, how many workouts only
  const zs = inP.filter(x => x.hr.zones), mins = [1, 2, 3, 4, 5].map(k => zMin(zs.reduce((t, x) => t + (x.hr.zones[k] || 0), 0))), most = Math.max(...mins);
  const nW = `${inP.length} workout${inP.length === 1 ? "" : "s"} with heart rate ${per}`;
  const find = !inP.length ? hNoneSay("workouts with heart rate", per, withHr.at(-1).t)
    : !info.basis || !zs.length || !most ? nW + (info.basis && !zs.length ? ", none with the readings the time in each zone needs" : "")
    : `${nW}, ${mins.reduce((t, m) => t + m, 0).toLocaleString("en-US")} min in zones 1 to 5, the most in zone${mins.filter(m => m === most).length > 1 ? "s" : ""} ${listOf([1, 2, 3, 4, 5].filter(k => mins[k - 1] === most).map(String))}`;
  const card = el("div", {class: "card", id: "h-zones", tabindex: -1});
  box.append(card);
  if (!info.basis) {   // nothing to show zones against: say how to add one
    card.append(el("div", {class: "list-hd"}, el("h3", {text: "Heart rate zones"})), hFind(find),
      el("p", {class: "hint", text: `${withHr.length} workout${withHr.length === 1 ? " has" : "s have"} heart rate from the phone.`}), zonesNeed());
    return;
  }
  const last = [...inP].reverse().find(x => x.hr.zmax) || [...withHr].reverse().find(x => x.hr.zmax);
  card.append(head("Heart rate zones", key), hFind(find), el("p", {class: "hint", text: "Minutes a week in each of the five common zones, from workouts with heart rate. A common convention, not advice."}),
    aboutWords(info.basis === "measured" ? `Zones from the maximum heart rate entered in About this person, ${info.maxHr} bpm.`   // what they're from: its ⓘ (#280)
      : `Zones from an estimated maximum heart rate, 220 minus age (the common formula), so it follows the age on each workout's day${last ? `: ${last.hr.zmax} bpm at ${last.hr.age} on the latest here` : ""}.`));
  const wk = t => { const d = zdate(t); d.setHours(12, 0, 0, 0); d.setDate(d.getDate() - (d.getDay() + 6) % 7); return d.getTime() + 3 * DAY; };
  const weeks = new Map();
  for (const x of withHr) { if (!x.hr.zones) continue; const k = wk(x.t), w = weeks.get(k) || {z: [0, 0, 0, 0, 0, 0], n: 0}; x.hr.zones.forEach((s, i) => { w.z[i] += s; }); w.n++; weeks.set(k, w); }
  const pts = [...weeks.entries()].sort((p, q) => p[0] - q[0]).map(([t, w]) => Object.assign([t, ...w.z.slice(1).map(s => s / 60), w], {wk: true}));   // weeks (hIn)
  if (state.tables.has(key)) {
    card.append(...hTable(key, ["Week", ...[1, 2, 3, 4, 5].map(k => `Zone ${k} (min)`), "Below zone 1 (min)", "Workouts with readings"],
      byDay(pts).map(({t, v: [p]}) => ["Week of " + fmtD(t - 3 * DAY), ...p.slice(1, 6).map(m => String(Math.round(m))), String(zMin(p[6].z[0])), String(p[6].n)])));
  } else {
    card.append(legend(Z_PCT.map((p, i) => [Z_C[i], `Zone ${i + 1} · ${p}${i < 4 ? `–${Z_PCT[i + 1]}` : "% and above"}${i < 4 ? "%" : ""}`])));
    hChart(card, a, b, {h: 180, fmtY: v => ckNum(v) + "m", label: "Heart rate zones, minutes a week", noun: "week", nav: pts, find, layers: [
      {type: "bars", data: pts, keys: ["z1", "z2", "z3", "z4", "z5"], colors: Z_C, every: 7 * DAY}],
      tip: t => { const p = nearest(pts, t, 4); if (!p) return null;
        return {t: p[0], rows: [el("div", {class: "v", text: `Week of ${fmtD(p[0] - 3 * DAY)}`}), el("div", {class: "s", text: `${p[6].n} workout${p[6].n === 1 ? "" : "s"} with readings`}),
          ...[5, 4, 3, 2, 1].map(k => p[k] >= 0.5 ? tipRow(Z_C[k - 1], `Zone ${k}: ${Math.round(p[k])} min`) : null),
          p[6].z[0] >= 30 ? el("div", {class: "s", text: `Below zone 1: ${zMin(p[6].z[0])} min`}) : null]}; }});
  }
  // the period's workouts with heart rate, the latest first, as rows of the ledger (#1285): its name, date and minutes,
  // its heart rate under them; each opens its details (the drawer)
  const recent = inP.slice(-5).reverse();
  if (!recent.length) return;   // none in the period: the finding says so (#1281)
  card.append(el("h4", {class: "sub next", text: inP.length > 5 ? `Latest 5 of ${inP.length} workouts with heart rate in this period` : "Workouts with heart rate in this period"}),
    el("div", {class: "h-reads"}, ...recent.map(x => {
      const ev = EV.find(e => e.k === "exercise" && e.ts === x.t), z = x.hr.zones, most = z ? Math.max(...z.slice(1)) : 0;
      const top = most > 0 ? [1, 2, 3, 4, 5].filter(k => z[k] === most) : [];   // the zone (or zones, tied) with the most time
      const what = [x.hr.avg != null ? `average ${Math.round(x.hr.avg)} bpm` : "", x.hr.max != null ? `highest ${Math.round(x.hr.max)}` : "",
        top.length ? `most time in zone${top.length > 1 ? "s" : ""} ${listOf(top.map(String))}` : z ? "" : "average and highest only"].filter(Boolean).join(", ");
      return el("div", {class: ev ? "ov-row" : "ov-row still", ...(ev ? pressable(e => openFrom(e.currentTarget, () => openEvent(ev))) : {})},
        el("span", {class: "n", text: capFirst(x.name || "Workout")}), el("span", {class: "r", text: fmtDT(x.t)}), el("span", {class: "v", text: `${x.min} min`}),
        what ? el("span", {class: "s", text: capFirst(what)}) : null);
    })));
}


/* ---------------------------------------------------------------- BMI over time (#195; growth.js) */
/* Each weight's BMI with the height in effect on its day (About this person's history): a line under the weight's,
   the latest in a tile, and a column in the card's table. The number only; the WHO's categories for adults when the
   person turns them on (hState.bmiWho, remembered per profile), always named as the WHO's, never for a weight taken
   under 20. */
const bmiNum = r => bmiRound(r.v).toFixed(1);
const bmiWords = r => { const p = r.child ? bmiChildPct(r) : null; return bmiNum(r) + (p == null ? "" : ` (${pctText(p)} percentile for age)`); };   // #196
const whoWords = v => { const c = whoBmi(v); return c ? `${c.range} (“${c.name}”)` : ""; };
const bmiHeight = h => heightText(h.cm, heightUnit((CFG.units || {}).height, h.unit));
/* the scale's readings in the period left out (store.js weightsOut, #754): how many and why, three of them named, in
   Chart and Table alike, as neither draws or lists them. Or nothing */
function wOutWords(a, b) {
  const o = inR(H.wOut, a, b), n = o.length, w = o.slice(0, 3).map(p => `${p[1] > 0 ? p[1].toFixed(1) + " " + H.wu : "no weight"} on ${fmtD(p[0])}`);
  return n ? el("p", {class: "hint h-wout"}, ...keepDates(n === 1 ? `1 scale reading left out: ${w[0]}, ${W_OUT.why}.`
    : `${n} scale readings left out, each ${W_OUT.why}: ${listOf([...w, n > 3 && `${n - 3} more`])}.`)) : null;
}
/* where a weight came from: a clinic visit, typed in on Sources (#783), or the smart scale; up: with a capital */
const wFrom = (p, up) => { const s = p[2] ? `clinic visit (${p[2]})` : p.typed ? "typed in" : "smart scale"; return up ? s[0].toUpperCase() + s.slice(1) : s; };
function bmiTile(tile, a, b) {
  if (!H.bmi.length) return;
  if (H.bmi.some(r => r.child)) growthLoad();   // a child's percentile for age (#196)
  const inP = H.bmi.filter(r => r.t >= a && r.t <= b), last = inP.at(-1) || H.bmi.at(-1);
  const who = hState.bmiWho && !last.child && whoBmi(last.v), pct = last.child ? bmiChildPct(last) : null;
  tile("BMI", bmiNum(last), "kg/m²", who ? `WHO: ${who.range}` : pct != null ? `${pctText(pct)} percentile for age` : `${inP.length ? "latest" : "last"} ${fmtD(last.t)}`, "#h-body",
    hSpark(inP.map(r => [r.t, r.v]), 14));   // its sparkline (#1282)
}
function bmiChart(card, a, b, {long, per}) {
  if (state.tables.has("#h-body")) return;   // the table has a BMI column instead
  const all = H.bmi, box = el("div", {class: "bmi"});
  if (!all.length) {   // weights, but none with a height known by its day: a line of how, no heading over nothing (#298)
    if (!H.scale.length && !H.clinic.length) return;
    const none = !personOf().heights.length;
    box.append(el("p", {class: "hint"}, none ? "BMI: with a height under " : "BMI: no weight here has a height from its day or before in ",
      canEdit() ? el("a", {href: `sharing.html?profile=${PROFILE.id}#about`, text: "About this person"}) : "About this person",
      none ? ", each weight's BMI is shown here." : `, so none has one${personOf().birthDate ? " (under 20, the height must be from the 3 months before the weight)" : ""}.`));
    card.append(box);
    return;
  }
  const adult = all.some(r => !r.child), who = hState.bmiWho && adult;
  box.append(el("h4", {class: "sub", text: "BMI (kg/m²)"}), el("p", {class: "hint", text: "Body mass index: the weight in kilograms divided by the square of the height in metres, each weight with the height in effect on its day (About this person)."
    + (all.some(r => r.child) ? " Under 20, it's shown without the adult categories" + (SEX_CODE[personOf().sex] ? ", with its percentile for age and sex on the CDC's chart (Growth charts, below)." : ".") : "")}));
  if (adult) box.append(el("div", {class: "toolbar"}, el("label", {class: "toggle"},   // on or off: a toggle chip (#353)
    el("input", {type: "checkbox", id: "bmiWho", checked: hState.bmiWho || null, onchange: e => { hState.bmiWho = e.target.checked; hSave(); keepFocus(renderHealth); }}),   // (#655)
    "Show the WHO's categories for adults")));
  if (who) box.append(el("p", {class: "hint", text: "The World Health Organization's categories of BMI for adults (20 and over): under 18.5, 18.5–24.9, 25–29.9, and 30 and over. "
    + "Shown because they were turned on; they're the WHO's, not advice."}));
  card.append(box);
  const C = {bmi: "var(--measure)", clinic: "var(--series-2)"};
  const pts = all.map(r => [r.t, r.v, r]), clinic = pts.filter(p => p[2].w[2]), scale = pts.filter(p => !p[2].w[2]);
  const inP = all.filter(r => r.t >= a && r.t <= b).map(r => [r.t, bmiRound(r.v)]);   // its finding in its name (#1281)
  hChart(box, a, b, {h: 150, label: "BMI", noun: "weight", nav: pts, find: hChgSay("BMI", inP, v => v.toFixed(1), "", per) || hNoneSay("BMI", per, all.at(-1).t), layers: [
    ...(who ? [{type: "ybands", data: [], bands: WHO_BMI.map(([lo, hi, range]) => [lo, hi, "WHO " + range])}] : []),
    {type: "line", data: rolling(pts, 14), color: C.bmi, width: 2, gap: 45, trend: true},
    {type: "dots", data: clinic, color: C.clinic, hollow: true, r: 3},
    {type: "dots", data: long && scale.length > 400 ? [] : scale, color: C.bmi, opacity: .55}],
    tip: t => { const p = nearest(pts, t, b - a > 200 * DAY ? 10 : 4); if (!p) return null; const r = p[2];
      return {t: p[0], rows: [el("div", {class: "v", text: `BMI ${bmiWords(r)}`}),
        el("div", {class: "s", text: `${fmtD(r.t)} · ${r.w[1].toFixed(1)} ${H.wu}${r.w[2] ? ` at a clinic visit (${r.w[2]})` : r.w.typed ? ", typed in" : " on the smart scale"}`}),
        el("div", {class: "s", text: `Height ${bmiHeight(r.h)}, from ${fmtD(dayTs(r.h.date))}`}),
        who && !r.child ? el("div", {class: "s", text: `The WHO's category for adults: ${whoWords(r.v)}`}) : null,
        r.child ? el("div", {class: "s", text: `Aged ${r.age}: ${bmiChildPct(r) != null ? "the percentile is the CDC's, for age and sex" : "under 20, no adult categories"}`}) : null]}; }});
}

/* ---------------------------------------------------------------- children's growth (#196; growth.js) */
/* For a profile with a birth date and a sex used for reference ranges, the measurements taken before 20 over the
   published growth charts' percentile curves for age and sex, each measurement's percentile in its readout, the table
   and the latest list: weight (the smart scale's, those typed in and the clinic visits'), height (About this person's
   history, and the heights in the records), BMI from 2 years (#195's, each weight with the height of its day) and head
   circumference under 2 when the records have it. The WHO's charts to 2 years, the CDC's from 2 to 20, picked as a
   pair; ages before 2 corrected for a baby born early (About this person's due date). Where measurements fall,
   sourced and labelled; never what that means. Weights in kg and lengths in cm, or lb and inches as chosen under
   Settings → Units. */
const grState = {set: null};   // the chart set picked on this page: "who" or "cdc"
let GT;   // the growth tables once fetched (null if they couldn't be)
const LEN_CM = {cm: 1, in: 2.54, "[in_i]": 2.54, inch: 2.54, inches: 2.54, m: 100};
const isHeightSeries = s => !s.watch && (/^(body )?height\b|^height$|^stature$/i.test(s.name || "") || ["8302-2", "8306-3", "3137-7", "8308-9"].includes(vitalCode(s)));
const isHeadSeries = s => !s.watch && (/head circ|occipital|\bofc\b/i.test(s.name || "") || ["9843-4", "8287-5"].includes(vitalCode(s)));
const G_NAME = {weight: "Weight", height: "Height", head: "Head circumference", bmi: "BMI"};
const gName = (key, set) => key === "height" && set === "who" ? "Length" : G_NAME[key];
const gUnit = key => { const u = CFG.units || {};
  return key === "bmi" ? ["kg/m²", 1] : key === "weight" ? (u.weight === "lb" ? ["lb", 1 / LB_KG] : ["kg", 1]) : u.height === "ftin" ? ["in", 1 / 2.54] : ["cm", 1]; };
const gVal = m => { const [u, f] = gUnit(m.key); return `${(m.x * f).toFixed(1)} ${u}`; };
const G_SET = {who: ["Birth to 2 years (WHO)", "the WHO Child Growth Standards"], cdc: ["2 to 20 years (CDC)", "the CDC growth charts"]};
/* a measurement's age (growthAge's) on its day: days to 30, then completed calendar months from the birth date (#1525:
   ageMonthsOn, 12 months on the first birthday), from the due date when corrected */
function gAgeText(age, day) {
  const P = personOf();
  const t = (d, from) => { const m = ageMonthsOn(from, day);
    return d < 31 ? `${d} day${d === 1 ? "" : "s"}` : m < 24 ? `${m} month${m === 1 ? "" : "s"}` : `${Math.floor(m / 12)} years${m % 12 ? ` ${m % 12} month${m % 12 === 1 ? "" : "s"}` : ""}`; };
  return age.corrected ? `${t(age.chrono, P.birthDate)} (corrected: ${t(age.days, P.dueDate)})` : t(age.chrono, P.birthDate);
}
/* the measurements taken before 20, each {t, day, key, x (kg, cm or kg/m²), src, age, set, p}; null without a birth
   date and sex, or with none */
function growthData() {
  const P = personOf();
  if (!P.birthDate || !SEX_CODE[P.sex]) return null;
  hCurrent();
  const out = [], seen = new Set(), hist = new Set(P.heights.map(h => h.date));
  const add = (t, key, x, src) => {
    const day = isoDay(t), age = growthAge(day);
    if (!age || !(x > 0) || seen.has(key + day + x.toFixed(1))) return;
    const set = growthSet(age.days);
    if ((key === "head" && set !== "who") || (key === "bmi" && set !== "cdc")) return;   // the charts there are
    seen.add(key + day + x.toFixed(1));
    out.push({t, day, key, x, src, age, set, p: GT ? growthPct(GT, key, P.sex, age.days, x) : null});
  };
  for (const p of [...H.scale, ...H.clinic]) add(p[0], "weight", p[1] * (H.wu === "kg" ? 1 : LB_KG), wFrom(p));
  for (const h of P.heights) add(dayTs(h.date), "height", h.cm, "About this person");
  for (const [test, key] of [[isHeightSeries, "height"], [isHeadSeries, "head"]]) for (const s of SERIES.filter(test)) {
    const f = LEN_CM[String(s.unit || "").trim().toLowerCase()];
    if (f) for (const p of s.pts) if (typeof p[1] === "number" && isFinite(p.ts) && !(key === "height" && hist.has(isoDay(p.ts)))) add(p.ts, key, p[1] * f, `the records (${vitalSource(s, p)})`);
  }
  for (const r of H.bmi) if (r.child) add(r.t, "bmi", r.v, `the weight, with the height of ${fmtD(dayTs(r.h.date))}`);
  out.sort((p, q) => p.t - q.t || p.key.localeCompare(q.key));
  return out.length ? {sex: P.sex, meas: out} : null;
}
/* a child's BMI on the BMI chart (#195): its percentile for age and sex, once the tables are here */
function bmiChildPct(r) {
  const P = personOf(), age = GT && SEX_CODE[P.sex] ? growthAge(isoDay(r.t)) : null;
  return age && growthSet(age.days) === "cdc" ? growthPct(GT, "bmi", P.sex, age.days, r.v) : null;
}
function growthLoad() {   // fetch the tables once, and draw Body and activity again when they're here
  if (GT !== undefined || GROWTH_T) return;
  growthTables().then(t => { GT = t || null; if (state.tab === "health") renderHealth(); });
}
function growthCard(box, head) {
  const P = personOf();
  if (!P.birthDate || !SEX_CODE[P.sex]) return;
  if (GT === undefined) { if (growthData()) growthLoad(); return; }   // drawn again once the tables are here
  const D = growthData();
  if (!D) return;
  const last = D.meas.at(-1);   // the finding (#1281): how many measurements, the latest's date and age (every one is drawn, not the period's)
  const card = el("div", {class: "card", id: "h-growth", tabindex: -1}, head("Growth charts", "#h-growth"),
    hFind(`${D.meas.length} measurement${D.meas.length === 1 ? "" : "s"} on file, the latest on ${fmtD(last.t)}, aged ${gAgeText(last.age, last.day)}`),
    el("p", {class: "hint", text: "Where each measurement falls on the published growth charts for age and sex: the WHO's from birth to 2 years, the CDC's from 2 to 20, as the CDC recommends. "
      + "They show where measurements fall, not what that means."}));
  box.append(card);
  if (!GT) { card.append(el("p", {class: "hint", text: "The growth charts' tables couldn't be loaded. Reload the page to try again."})); return; }
  const corrected = D.meas.some(m => m.age.corrected);
  const note = el("p", {class: "hint growth-src", text: "Charts: the WHO Child Growth Standards (2006), birth to 2 years; the CDC growth charts (2000, with BMI for age from the 2022 extended charts), 2 to 20 years. "
    + "Curves as each publishes them: the WHO's 3rd, 15th, 50th, 85th and 97th percentiles, the CDC's 5th to 95th."
    + (corrected ? " Before 2 years, ages are corrected for being born early (the due date in About this person)." : "")});
  if (state.tables.has("#h-growth")) {   // every measurement, newest first, with both charts' sets
    card.append(...hTable("#h-growth", ["Date", "Age", "Measurement", "Value", "Percentile", "Chart", "From"],
      [...D.meas].reverse().map(m => [fmtD(m.t), gAgeText(m.age, m.day), gName(m.key, m.set), gVal(m), m.p == null ? "" : pctText(m.p), m.set.toUpperCase(), m.src])), note);
    return;
  }
  const sets = ["who", "cdc"].filter(s => D.meas.some(m => m.set === s));
  if (!sets.includes(grState.set)) grState.set = D.meas.at(-1).set;
  const set = grState.set;
  if (sets.length > 1) card.append(el("div", {class: "seg wrap growth-set", role: "group", "aria-label": "Growth charts for"},
    ...sets.map(s => el("button", {type: "button", "aria-pressed": s === set, text: G_SET[s][0], onclick: ev => {
      if (grState.set === s) return; const top = ev.currentTarget.getBoundingClientRect().top; grState.set = s; hideTip(); renderHealth();
      const b = $("#h-growth .growth-set [aria-pressed=true]"); if (b) { b.focus(); keepSight(b, top); } }}))));   // in sight once the charts are drawn (#720)
  else card.append(el("p", {class: "growth-one", text: `${G_SET[set][0].replace(/ \(.*/, "")}: ${G_SET[set][1]}`}));
  const keys = set === "who" ? ["weight", "height", "head"] : ["weight", "height", "bmi"];
  const grid = el("div", {class: "growth-grid"});
  card.append(grid);
  for (const key of keys) {
    const pts = D.meas.filter(m => m.set === set && m.key === key);
    if (!pts.length) continue;
    const [u] = gUnit(key), cell = el("div", {class: "growth-cell"}, el("h4", {class: "sub", text: `${gName(key, set)} for age (${u})`}));
    grid.append(cell);
    growthChart(cell, D.sex, set, key, pts);
  }
  const latest = keys.map(k => D.meas.filter(m => m.set === set && m.key === k).at(-1)).filter(Boolean);
  card.append(el("h4", {class: "sub", text: "Latest on these charts"}), el("ul", {class: "vital-list"}, ...latest.map(m => el("li", {},
    el("b", {text: `${gName(m.key, m.set)} ${gVal(m)}`}), m.p == null ? "" : ` · ${pctText(m.p)} percentile`,
    el("span", {class: "muted", text: ` · ${fmtD(m.t)} · aged ${gAgeText(m.age, m.day)} · ${m.src === "typed in" ? m.src : "from " + m.src}`})))), note);
}
/* one chart: x the age in days, the publisher's percentile curves, and the measurements */
function growthChart(host, sex, set, key, pts) {
  const [unit, f] = gUnit(key), Y = 365.25;
  const curves = set === "who" ? GT.who.curves : key === "bmi" ? GT.cdc.bmiCurves : GT.cdc.curves;
  const from = set === "who" ? 0 : 24 * MONTH_DAYS, last = Math.max(...pts.map(m => m.age.days));
  const to = set === "who" ? WHO_TO : Math.min(CDC_TO, Math.max(6 * Y, (Math.ceil(last / Y) + 2) * Y));
  const lines = curves.map(c => [c, growthCurve(GT, key, sex, c, from, to).map(([d, x]) => [d, x * f])]);
  const name = `${gName(key, set)} for age`, said = `${name}, ${set === "who" ? "the WHO's chart, birth to 2 years" : "the CDC's chart, 2 to 20 years"}: ${pts.length} measurement${pts.length === 1 ? "" : "s"}, the latest ${gVal(pts.at(-1))}`
    + `${pts.at(-1).p == null ? "" : `, ${pctText(pts.at(-1).p)} percentile`}. Left and right arrow keys step through them.`;
  const svg = chartSvg(said, {class: "growth-chart"});   // a tab stop with its words as it's made (#652)
  host.append(svg);
  const at = d => pts.find(m => m.age.days === d);
  const rows = m => [el("div", {class: "v", text: `${gVal(m)} · ${m.p == null ? "no percentile" : pctText(m.p) + " percentile"}`}),
    el("div", {class: "s", text: `${fmtD(m.t)} · aged ${gAgeText(m.age, m.day)}`}), el("div", {class: "s", text: `From ${m.src} · ${set === "who" ? "WHO" : "CDC"} chart`})];
  const draw = () => {
    if (!svg.isConnected) return;
    // its fixed sizes grow with the labels (chartkit.js ckK, #709: at 200% text its names fell outside it and over each
    // other): the gutters as wide as the values and the curves' names they hold (40 px at least), the rows under it, and
    // the names as far apart as they're tall (gap), the plot as tall as all of them at least
    const k = ckK(), gap = 14 * k, w = Math.max(260, host.clientWidth), T = 10 * k, B = T + Math.max(184, lines.filter(([, ln]) => ln.length > 1).length * gap), h = B + 36 * k;
    let lo = Infinity, hi = -Infinity;
    for (const [, ln] of lines) for (const p of ln) { lo = Math.min(lo, p[1]); hi = Math.max(hi, p[1]); }
    for (const m of pts) { lo = Math.min(lo, m.x * f); hi = Math.max(hi, m.x * f); }
    const pad = (hi - lo) * 0.05 || 1; lo -= pad; hi += pad;
    const vals = niceTicks(lo, hi, 5), wide = (ts, cls) => Math.ceil(Math.max(0, ...ts.map(t => labelW(t, cls))));
    const L = Math.max(40, wide(vals.map(v => ckNum(v)), "") + 10), R = w - Math.max(40, wide(curves.map(pctText), "growth-pct") + 8);
    svg.setAttribute("viewBox", `0 0 ${w} ${h}`); svg.setAttribute("height", h); svg.style.width = "100%"; svg._geom = {L, R, w};
    const x = ckScale(from, to, L, R), y = ckScale(lo, hi, B, T);
    const g = [];
    ckGrid(g, y, vals, L, R);
    g.push(el("svg:line", {x1: L, x2: R, y1: B, y2: B, stroke: "var(--axis)"}));
    const yrs = (to - from) / Y, step = set === "who" ? (w < 420 ? 6 : 3) * MONTH_DAYS : (yrs > 9 || w < 420 ? 2 : 1) * Y;
    for (let d = from; d <= to + 1; d += step) {   // (the first clear of the values' gutter, its numbers' ends 6 px left of L)
      const t = String(Math.round(set === "who" ? d / MONTH_DAYS : d / Y));
      g.push(el("svg:text", {x: Math.max(x(d), L - 4 + labelW(t, "") / 2), y: B + 15 * k, "text-anchor": "middle", text: t}));
    }
    g.push(el("svg:text", {x: (L + R) / 2, y: B + 33 * k, "text-anchor": "middle", text: set === "who" ? "Age (months)" : "Age (years)"}));
    const labels = [], foot = B + 4 * k;   // each curve named at its end, moved apart where the curves end close together
    for (const [c, ln] of lines) {
      if (ln.length < 2) continue;
      g.push(el("svg:path", {class: "growth-curve" + (c === 50 ? " mid" : ""), d: "M" + ln.map(p => `${x(p[0]).toFixed(1)},${y(p[1]).toFixed(1)}`).join("L")}));
      labels.push([y(ln[ln.length - 1][1]) + 4 * k, pctText(c)]);
    }
    labels.sort((p, q) => p[0] - q[0]);
    for (let i = 1; i < labels.length; i++) labels[i][0] = Math.max(labels[i][0], labels[i - 1][0] + gap);
    const over = labels.length ? labels[labels.length - 1][0] - foot : 0;
    if (over > 0) for (let i = labels.length - 1; i >= 0; i--) labels[i][0] = Math.min(labels[i][0], (i === labels.length - 1 ? foot : labels[i + 1][0] - gap));
    for (const [ly, text] of labels) g.push(el("svg:text", {class: "growth-pct", x: R + 4, y: ly, text}));
    if (pts.length > 1) g.push(el("svg:path", {d: "M" + pts.map(m => `${x(m.age.days).toFixed(1)},${y(m.x * f).toFixed(1)}`).join("L"), fill: "none", stroke: "var(--measure)", "stroke-width": 1.4, opacity: .7}));
    for (const m of pts) g.push(el("svg:circle", {cx: x(m.age.days), cy: y(m.x * f), r: pts.length > 60 ? 2.4 : 3.6, fill: "var(--measure)", stroke: "var(--surface)", "stroke-width": 1}));
    const cross = el("svg:line", {class: "cross", y1: T, y2: B, visibility: "hidden"});
    const hit = el("svg:rect", {x: L, y: T, width: R - L, height: B - T, fill: "transparent"});
    const near = cx => { let best = null; for (const m of pts) { const dx = Math.abs(x(m.age.days) - cx); if (dx <= 14 && (!best || dx < best[0])) best = [dx, m]; } return best && best[1]; };
    const show = (m, ev) => { cross.setAttribute("x1", x(m.age.days)); cross.setAttribute("x2", x(m.age.days)); cross.setAttribute("visibility", "visible"); showTip(rows(m), ev); };
    hit.addEventListener("pointermove", ev => { const r = svg.getBoundingClientRect(), m = near((ev.clientX - r.left) * (w / r.width));
      if (m) show(m, ev); else { hideTip(); cross.setAttribute("visibility", "hidden"); } });
    hit.addEventListener("pointerleave", () => { hideTip(); cross.setAttribute("visibility", "hidden"); });
    g.push(cross, hit);
    svg.replaceChildren(...g);
    chartKeys(svg, said, () => [...new Set(pts.map(m => m.age.days))], d => { const m = at(d); if (!m) return ""; const r = rows(m); show(m, svgPoint(svg, x(d), T)); return tipWords(r); },
      () => { hideTip(); cross.setAttribute("visibility", "hidden"); });
  };
  requestAnimationFrame(draw);
}
