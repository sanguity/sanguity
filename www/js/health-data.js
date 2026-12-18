/* Sanguity · Body and activity's data (#1321, cold-load 2): what the records page uses before Body and activity is
   first opened (the readings for the Overview's tiles, the workout rules' visits, a workout's heart rate zones in the
   drawer, the boot's hLoad and hAsk), moved word for word from health.js, which draws the tab and loads with it.
   Plain script; all files share one global scope. */
"use strict";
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
/* Body and activity drawn again with the answer, if it's shown, focus kept (keepFocus); a chart with focus keeps it too,
   though its name changes with what it now counts (the steps' finding counts the visits as workouts) */
function hAgain() {
  H = null;
  if (state.tab !== "health" || !tabIn("health")) return;   // (#1321) drawn by Body's own scripts, once they're in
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
function rolling(pts, days = 7) {  // trailing mean over the last `days` calendar days with data
  const out = []; let j = 0, s = 0;
  for (let i = 0; i < pts.length; i++) {
    s += pts[i][1];
    while (pts[j][0] <= pts[i][0] - days * DAY) { s -= pts[j][1]; j++; }
    if (i - j + 1 >= Math.min(3, days)) out.push([pts[i][0], s / (i - j + 1)]);
  }
  return out;
}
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
/* A meter's readings (finger-stick) as points, and each day a continuous glucose monitor (CGM) was worn as that day's
   lowest to highest reading with its average, from the receiver's summary (server/glucose.py; no five-minute reading
   reaches the page). Time in ranges is the share of a day's CGM readings below 54, below 70 (those below 54
   included), 70–180 and above 180 mg/dL: the standard published ranges, labelled so, never advice or anyone's own
   targets. Values are in this person's lab units (#41: mg/dL, or mmol/L with the SI choice) by the metrics' conv.
   Lab glucose stays a Labs series; it is drawn here too only when asked (gOpt.labs, remembered per profile). */
const G_STD = {mg: ["54", "70", "180"], mmol: ["3.0", "3.9", "10.0"]};   // the standard ranges, as each unit writes them
const gOpt = {labs: false};
const G_MEAL = {before: "before a meal", after: "after a meal", other: "other"};   // a typed reading's note, when chosen (#224)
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
const gPct = v => v == null ? "–" : v > 0 && v < 0.05 ? "under 0.1%" : (v > 0 && v < 9.95 ? v.toFixed(1) : String(Math.round(v))) + "%";
/* a day's hours: its flat list, each hour its count of readings and, with any, their 5th, 25th, 50th, 75th and 95th
   percentiles -> 24 hours, each [n, p5, p25, p50, p75, p95] in the chart's unit (cv) or null; null for a day without
   them (summarised before Sanguity kept them) */
function gHrs(v, cv) {
  if (!Array.isArray(v)) return null;
  const out = [];
  for (let i = 0; i < v.length && out.length < 24;) { const n = v[i++]; out.push(n > 0 ? [n, ...v.slice(i, i += 5).map(cv)] : null); }
  return out.length === 24 ? out : null;
}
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
