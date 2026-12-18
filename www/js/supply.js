/* Sanguity · refill running low on the records page (#1667, refill 5): each current medication's supply as the server
   counts it (GET …/medications/supply, server/supply.py), said in counts and dates only, never what to do with it: the
   Medications tab's Supply card (medications.js), a word on each Current row, the Overview's line in Today's doses when
   one is running low (overview.js), and a medication's Supply section in its drawer (meds.js), where owners and editors
   set its usual supply and days before, note what's left and turn its count off (PUT, POST and DELETE
   …/medications/supply, refill 4). Read when one of those is drawn, and again after a change to the medications (a dose
   logged, a schedule, the records again: store.js) or on another day; offline, never: the server counts. Plain script,
   loaded after medlog.js; all files share one global scope. */
"use strict";

/* ---- words: counts and dates only (tests/test_supply.py PageWords runs every one against the deny list) */
const SUPPLY_HINT = "Counted from fills and schedules. Not a prescription.";
const SUPPLY_AWAY = "The count needs the server: you're offline.";
const SUPPLY_NONE = "No count running now: each one ended over 30 days ago, with no fill in the records since.";
const SUPPLY_FOOT = "A count from the records and what you log, nothing more. This isn't medical advice.";
const SUPPLY_ABOUT = lead => ["Each current medication's supply, counted two ways from what the records hold: a pharmacy fill's days' supply, and a fill's quantity against the schedule set on it and the doses logged. The earlier end of the two is shown here; its details show both.",
  `It's said to be running low from ${supplyN(lead, "day", "days")} before the count ends (Profile → Dashboard → Medications), or a medication's own number of days. A count that ended over 30 days ago, with no fill in the records since, leaves this card.`,
  SUPPLY_FOOT];
// the server's words for a number it refuses (server/med_supply.py SAYS; tests/test_supply.py keeps them the same):
// said here before sending, since a field the page can't read as a number would go as null, which clears it
const SUPPLY_SAYS = {usual_days: "Give the usual days' supply as a whole number from 1 to 400.",
  usual_qty: "Give the usual quantity as a number above 0, at most 100,000.",
  unit: "Give the unit in words, at most 40 characters: tablets, ml.",
  lead: "Give the days before a supply ends as a whole number from 1 to 60.",
  amount: "Give the amount left as a number from 0 to 100,000."};
// the count's units (supply.py norm_unit) as said, one and more; "each": the number alone; any other as given
const SUPPLY_UNITS = {tablet: ["tablet", "tablets"], capsule: ["capsule", "capsules"], puff: ["puff", "puffs"], ml: ["ml", "ml"], each: ["", ""]};
const supplyN = (n, one, many) => `${n} ${n === 1 ? one : many}`;
const supplyDay = t => fmtD(dayTs(String(t).slice(0, 10)));   // (a fill's t and a note's may carry a time)
const supplyLc = t => t.charAt(0).toLowerCase() + t.slice(1);
const supplyUp = t => t.charAt(0).toUpperCase() + t.slice(1);
/* an amount the count gives, whole, rounded down (it errs early), with its unit: "18 tablets", "1 puff" */
function supplyAmount(n, unit) {
  const k = Math.max(0, Math.floor(+n || 0)), u = SUPPLY_UNITS[unit] || [unit || "", unit || ""];
  return `${k}${u[0] ? " " + (k === 1 ? u[0] : u[1]) : ""}`;
}
/* a count someone noted, as typed: "12 tablets left on Dec 10, 2026" */
const supplyCountSays = c => `${c.amount} ${c.unit} left on ${supplyDay(c.day)}`;
/* how long the count runs from today, from its end (the first day not covered): "about 5 days left · to Dec 16, 2026";
   ended today or before (not 30 days yet: then it "ended", WORDS'), "counted to Dec 7, 2026" */
const supplyLeft = e => e.days_left >= 1 ? `about ${supplyN(e.days_left, "day", "days")} left · to ${supplyDay(e.end)}` : `counted to ${supplyDay(e.end)}`;
/* a card row's words, after its name */
function supplyRowSays(e) {
  if (e.off) return "";   // (the card's footer lists it: "2 not counted (turned off)")
  if (e.basis === "none") return "not counted: " + supplyLc(e.why_none || "");
  return e.end ? supplyLeft(e) : `about ${supplyAmount(e.left, e.unit)} left, by the doses logged`;
}
/* a Current row's words after its last fill: " · about 5 days left"; nothing with no end, turned off or ended */
const supplyCurrentSays = e => !e || e.off || e.ended || !e.end ? "" : " · " + (e.days_left >= 1 ? `about ${supplyN(e.days_left, "day", "days")} left` : `counted to ${supplyDay(e.end)}`);
/* where a count comes from (row: the medication's own numbers, DATA.supply's): its fill and its days' supply, or the
   usual one set; a fill's quantity, or the usual one, by the schedule and the doses logged; the latest count noted */
function supplyFrom(e, row) {
  const f = e.fill, by = ", by the schedule and the doses logged";
  if (e.basis === "days" && f) return f.supply ? `from the ${supplyDay(f.t)} fill's ${f.supply}-day supply`
    : `from the ${supplyDay(f.t)} fill` + (row?.usual_days ? ` and the usual ${row.usual_days}-day supply set for it` : "");
  if (e.basis === "units" && f) return (f.quantity ? `from ${f.quantity} filled on ${supplyDay(f.t)}` : `from the ${supplyDay(f.t)} fill and the usual quantity set for it`) + by;
  const c = e.basis === "count" ? (row?.counts || []).at(-1) : null;
  return c ? `from the count of ${c.amount} ${c.unit} noted on ${supplyDay(c.day)}` + by : "";
}
/* the Overview's line: those running low, the soonest end first, three named at most */
function supplyLineSays(lows) {
  const said = lows.slice(0, 3).map(([m, e]) => `${m.name} (${e.days_left >= 1 ? "about " + supplyN(e.days_left, "day", "days") : "counted to " + supplyDay(e.end)})`);
  const more = lows.length - said.length;
  return "Running low by the count: " + (more ? `${said.join(", ")} and ${more} more` : said.length < 2 ? said.join("") : `${said.slice(0, -1).join(", ")} and ${said.at(-1)}`);
}
/* the drawer's lines (words: the server's WORDS, as the GET gives them): what the count says, where it comes from, the
   other count, its notes */
function supplyDrawerSays(e, row, words) {
  if (e.off) return ["Not counted: you chose not to count this one."];
  if (e.basis === "none") return [`Not counted: ${supplyLc(e.why_none || "")}.`];
  const ago = n => `${supplyN(n, "day", "days")} ago`;
  const out = [e.ended ? words.ended.replace("{day}", supplyDay(e.end)) + "."
    : !e.end ? `About ${supplyAmount(e.left, e.unit)} left, by the doses logged.`
    : `Counted to ${supplyDay(e.end)}, ${e.days_left > 1 ? `about ${e.days_left} days from today` : e.days_left === 1 ? "1 day from today" : e.days_left === 0 ? "today" : ago(-e.days_left)}.`];
  const from = supplyFrom(e, row);
  if (from) out.push(supplyUp(from) + ".");
  const o = e.other;
  if (o && o.basis === "days" && o.end) out.push(`By the fills' days' supply: to ${supplyDay(o.end)}.`);
  else if (o && o.basis !== "days" && o.left != null) out.push(`By the schedule and the doses logged: about ${supplyAmount(o.left, o.unit)} left${o.end ? `, to ${supplyDay(o.end)}` : ""}.`);
  for (const n of e.notes || []) {
    if (n.code === "dose_changed") out.push(`${words.dose_changed.replace("{day}", supplyDay(n.t))} (${n.by === "schedule" ? "the schedule" : "the records"}).`);
    else if (n.code === "units_other") out.push(words.units_other + ".");
  }
  return out;
}
/* (a viewer's) what owners and editors set for it */
function supplyOwnSays(row) {
  if (!row) return [];
  return [row.usual_days ? `Usual days' supply: ${row.usual_days} days.` : "", row.usual_qty ? `Usual quantity: ${row.usual_qty.amount} ${row.usual_qty.unit}.` : "",
    row.lead ? `Said to be running low from ${supplyN(row.lead, "day", "days")} before it ends.` : ""].filter(Boolean);
}
/* a form's fields as typed, checked for their kind as the server checks it (its bounds stay its own, refused in its
   words) -> {body} or {bad: the field's name, said} */
const SUPPLY_WHOLE = /^\d{1,6}$/, SUPPLY_NUM = /^\d{1,6}(?:\.\d{1,4})?$/;
function supplyCheck(kind, v) {
  const t = k => String(v[k] ?? "").trim(), n = k => t(k) ? Number(t(k)) : null;
  if (kind === "count") {
    if (!SUPPLY_NUM.test(t("amount"))) return {bad: "amount", said: SUPPLY_SAYS.amount};
    if (!t("unit")) return {bad: "unit", said: SUPPLY_SAYS.unit};
    return {body: {amount: n("amount"), unit: t("unit")}};
  }
  if (t("usual_days") && !SUPPLY_WHOLE.test(t("usual_days"))) return {bad: "usual_days", said: SUPPLY_SAYS.usual_days};
  if (t("qty_amount") ? !SUPPLY_NUM.test(t("qty_amount")) : !!t("qty_unit")) return {bad: "qty_amount", said: SUPPLY_SAYS.usual_qty};
  if (t("qty_amount") && !t("qty_unit")) return {bad: "qty_unit", said: SUPPLY_SAYS.unit};
  if (t("lead") && !SUPPLY_WHOLE.test(t("lead"))) return {bad: "lead", said: SUPPLY_SAYS.lead};
  return {body: {usual_days: n("usual_days"), usual_qty: t("qty_amount") ? {amount: n("qty_amount"), unit: t("qty_unit")} : null, lead: n("lead")}};
}
/* the card's rows (est: {key: estimate}; cur: the current medications, MEDS' order): those counted, low first, then by
   end, those with no end after (a count with no end, then none), by name; apart, those turned off and those ended */
function supplyRows(est, cur) {
  const all = cur.map(m => [m, est[m.key]]).filter(([, e]) => e), end = e => e.end || "9999-12-31";
  return {off: all.filter(([, e]) => e.off).map(([m]) => m), ended: all.filter(([, e]) => !e.off && e.ended).map(([m]) => m),
    rows: all.filter(([, e]) => !e.off && !e.ended).sort(([a, x], [b, y]) => (y.low - x.low) || (end(x) < end(y) ? -1 : end(x) > end(y) ? 1 : 0)
      || (x.basis === "none") - (y.basis === "none") || a.name.localeCompare(b.name))};
}
