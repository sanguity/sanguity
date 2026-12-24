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
const SUPPLY_REMIND = "Remind me in my calendar";
const SUPPLY_REMIND_SAID = ["Remind me on: in the calendar feed.", "Remind me off: not in the calendar feed."];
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
/* a Current row's words after its last fill: " · about 5 days left"; nothing with no end, turned off or ended.
   One counted from a fill's quantity says so, as the row's "last fill for 30 days" may give another day */
const supplyCurrentSays = e => !e || e.off || e.ended || !e.end ? "" : " · " + (e.days_left >= 1 ? `about ${supplyN(e.days_left, "day", "days")} left${e.basis === "units" ? ", by the schedule and the doses logged" : ""}` : `counted to ${supplyDay(e.end)}`);
/* where a count comes from (row: the medication's own numbers, DATA.supply's): its fill and its days' supply, or the
   usual one set; a fill's quantity, or the usual one, by the schedule and the doses logged; the latest count noted */
function supplyFrom(e, row) {
  const f = e.fill, by = ", by the schedule and the doses logged";
  if (e.basis === "days" && f) {
    const carried = e.carried > 0 ? ` plus ${supplyN(e.carried, "day", "days")} left from the fill before` : "";
    return (f.supply ? `from the ${supplyDay(f.t)} fill's ${f.supply}-day supply`
      : `from the ${supplyDay(f.t)} fill` + (row?.usual_days ? ` and the usual ${row.usual_days}-day supply set for it` : "")) + carried;
  }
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
/* Remind me on, as said: in the feed, or, while it waits (server/supply.py _waits), that it's on and why nothing is there */
const supplyRemindOn = e => e?.waits ? "Remind me on. " + supplyRemindSays(e) : SUPPLY_REMIND_SAID[0];
/* (a viewer's) what owners and editors set for it; e: its count */
function supplyOwnSays(row, e) {
  if (!row) return [];
  return [row.usual_days ? `Usual days' supply: ${supplyN(row.usual_days, "day", "days")}.` : "", row.usual_qty ? `Usual quantity: ${row.usual_qty.amount} ${row.usual_qty.unit}.` : "",
    row.lead ? `Said to be running low from ${supplyN(row.lead, "day", "days")} before it ends.` : "",
    row.remind && !row.off ? supplyRemindOn(e) : ""].filter(Boolean);   // (not counted: nothing in the feed)
}
/* (refill 6, 7) what Remind me puts in the feed (server/supply.py remind_day, FEED) and the notifications' day
   (notify.due_refills): nothing once the count has ended (an end before today), its days before the end, or nothing with no end counted or while it waits (server/supply.py _waits) */
const supplyRemindSays = e => e.end && e.days_left < 0 ? "The count has ended, so nothing is in the feed." : e.waits && e.unsure ? "The records say that the strength last filled has stopped, but not whether that was before or after the fill or count this goes by, so nothing is in the feed until they do, or until its schedule is set or turned on." : e.waits ? "One listing of this medication has stopped since the fill or count this goes by, so nothing is in the feed until a later fill or count, or until its schedule is set or turned on." : e.end ? `An all-day event ${supplyN(e.lead, "day", "days")} before the count ends, in each calendar feed of this profile that shows medication reminders: “Sanguity refill”, or the medication's name in a feed set to Full. On that day, from 9 in the morning, a notification too, to each person who turned on Running low for this profile (Settings → You → Notifications).` : "There's no end day counted, so nothing is in the feed.";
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

/* ---- the count read for the profile shown (Ruling 1) */
let SUPPLY = null;       // {pid, day: zToday() as it was asked, today, lead, words, est: {key: estimate}}
let supplyFail = null;   // {pid, day, said}: the last read refused or not reached, said where the count would be
let supplyOld = true, supplyAsking = null, supplyAsked = 0, supplyHeld = 0, supplyWant = null;
// a change to the medications (a dose logged, a schedule saved, the records again, a new day): read again where it's
// drawn next. Registered before app.js's, so the tab drawn again reads it anew; a drawer showing its Supply section over
// a tab that doesn't show the count (the Timeline) asks now, as nothing else would
storeOn("medications", () => { supplyOld = true; if (document.querySelector("#dbody section.sup")) supplyLoad(); });
const supplyAway = () => typeof OFFLINE !== "undefined" && OFFLINE.on;
const supplyHave = () => !supplyAway() && SUPPLY && SUPPLY.pid === PROFILE?.id ? SUPPLY : null;
const supplyEst = key => supplyHave()?.est[key] || null;
const supplyRow = m => (Array.isArray(DATA?.supply) ? DATA.supply : []).find(r => r && r.med === m.key) || null;
/* asked when something showing it is drawn: once for the profile shown and the day, again after a change to its
   medications; never two at a time, never offline, and a refusal not again until a change or another day (no loop) */
function supplyLoad() {
  if (!PROFILE || supplyAway() || supplyAsking) return;
  const pid = PROFILE.id, day = zToday();
  if (!supplyOld && [SUPPLY, supplyFail].some(x => x && x.pid === pid && x.day === day)) return;
  supplyOld = false;
  const n = ++supplyAsked;
  supplyAsking = supplyRead(pid, day, n).finally(() => { supplyAsking = null; if (supplyOld) supplyShown(); });   // (changed meanwhile: asked again where it's shown)
}
async function supplyRead(pid, day, n) {
  let r, j;
  try { r = await api(`profiles/${pid}/medications/supply`); j = await r.json().catch(() => ({})); }
  catch (err) { return supplyRefused(pid, day, n, noServer()); }
  if (!r.ok) return supplyRefused(pid, day, n, typeof j?.detail === "string" ? j.detail : `Couldn't count the supply (${r.status}).`);
  if (pid !== PROFILE?.id) return;
  if (n <= supplyHeld) { supplyOld = true; return; }   // (a write answered after it was asked: its count is newer; read again)
  supplyHeld = n;
  SUPPLY = {pid, day, today: j.today, lead: j.lead, words: j.words || {}, est: Object.fromEntries((Array.isArray(j.estimates) ? j.estimates : []).map(e => [e.key, e]))};
  supplyFail = null;
  supplyShown();
}
/* refused or not reached: said where the count would be, the count read before dropped (an older day's, or one a
   change since has made old: never shown as if it were now's) */
function supplyRefused(pid, day, n, said) {
  if (pid !== PROFILE?.id || n <= supplyHeld) return;
  supplyFail = {pid, day, said};
  if (SUPPLY?.pid === pid) SUPPLY = null;
  supplyShown();
}
/* a write's reply (refill 4: {supply: [its row] or [], estimate}) put in: the row in DATA.supply as store.js puts rows
   (the offline copy takes the same reply, offline.js), the count replaced, any read asked before it dropped; with no
   count kept (the last read refused), read again where it's drawn next: the server answered */
function supplyPut(pid, key, j) {
  if (pid !== PROFILE?.id) return;
  DATA.supply = putRows(DATA.supply, "supply", {supply: Array.isArray(j.supply) ? j.supply : []});
  supplyHeld = ++supplyAsked;
  if (SUPPLY?.pid === pid) { if (j.estimate) SUPPLY.est[key] = j.estimate; else delete SUPPLY.est[key]; }
  else supplyOld = true;
  supplyShown(false);
}
/* every place showing the count drawn again from it, in place, focus kept: the card, each Current row's words, the
   Overview's line; and (inDrawer) the drawer's section: replaced while it waits, else drawn again with the drawer
   (meds.js medAgain: drawer.js drawerKeep, which leaves it be while words typed there hold it) */
function supplyShown(inDrawer = true) {
  keepFocus(() => {
    document.getElementById("medSupply")?.replaceWith(supplyCard());
    for (const s of document.querySelectorAll("#medCurrent li.med-row[data-med-key] .sup-cur")) s.replaceChildren(...keepDates(supplyCurrentSays(supplyEst(s.closest("li").dataset.medKey))));
    supplyMark();
  });
  const m = inDrawer && medShown(), sect = m && document.querySelector("#dbody section.sup");
  if (!sect || sect.dataset.med !== m.key) return;
  if (sect.dataset.state !== "ready") sect.replaceWith(...supplyPart(m));
  else medAgain(m);
}

/* ---- the Overview's line in Today's doses (#ovDoses), under its heading, only when one is running low: a link to the
   Supply card while the Medications tab is shown, the same words alone when it's hidden */
const supplyLows = () => { const have = supplyHave();
  return !have ? [] : MEDS.filter(mrCurrent).map(m => [m, have.est[m.key]]).filter(([, e]) => e && e.low && !e.off && e.end)
    .sort(([, a], [, b]) => a.end < b.end ? -1 : a.end > b.end ? 1 : 0); };
function supplyLine() {
  const lows = supplyLows();
  if (!lows.length) return null;
  const text = supplyLineSays(lows);
  return el("p", {class: "ov-supply", id: "ovSupply"}, ...(shownTabs().includes("medications") ? [el("a", {href: "#medications", onclick: ev => {
    if (ev.ctrlKey || ev.metaKey || ev.shiftKey || ev.altKey || ev.button) return;   // (a new tab or window: the browser's, as ovGo's)
    ev.preventDefault(); pickTab("medications"); if (state.tab === "medications") supplyHead(); }}, ...keepDates(text))] : keepDates(text)));
}
/* the line put in, or taken out, under the heading of Today's doses (card: as overview.js draws it; else the one on the
   page, supplyShown: as the count comes), its heading in a row with its ⓘ once that's wired (util.js aboutWire) */
function supplyMark(card = document.getElementById("ovDoses")) {
  if (!card) return;
  card.querySelector(":scope > .ov-supply")?.remove();
  const line = supplyLine();
  if (line) card.querySelector(":scope > .set-hd, :scope > h2")?.after(line);
}
/* the card's heading focused (the Overview's link): it says how each is counted */
function supplyHead() {
  document.querySelector("#medSupply h2")?.focus();
}

/* ---- the Medications tab's card (#medSupply), beside Today: a row a medication counted, its name opening its drawer
   at Supply; the pill in words; Set a usual supply for owners and editors where the fills give no count */
function supplyCard() {
  supplyLoad();
  const have = supplyHave(), pid = PROFILE?.id;
  const card = el("div", {class: "card ov-card", id: "medSupply"}, medCardHd("Supply", aboutWords({title: "the supply count"}, ...SUPPLY_ABOUT(have?.lead ?? 7))),
    el("p", {class: "hint", text: SUPPLY_HINT}));
  card.querySelector("h2").tabIndex = -1;   // (the Overview's link focuses it, supplyHead: found again if the card's drawn anew, store.js keepFocus)
  if (!have) {
    const failed = supplyFail?.pid === pid ? supplyFail.said : "";
    card.append(el("p", {class: "sup-state", role: "status", text: supplyAway() ? SUPPLY_AWAY : failed || "Counting…"}));   // (the card's content, not a second hint under its heading, #280)
    return card;
  }
  const {rows, off, ended} = supplyRows(have.est, MEDS.filter(mrCurrent)), write = canEdit();
  const named = m => ({type: "button", text: m.name, "aria-label": `${m.name}: its supply`, onclick: () => supplyOpen(m)});
  if (rows.length) card.append(el("ul", {class: "sup-rows", "aria-label": "Supply"}, rows.map(([m, e]) => {
    const from = supplyFrom(e, supplyRow(m));
    return el("li", {class: "ov-row still sup-row", "data-sup-key": m.key}, el("button", {class: "cell-btn n", ...named(m)}),
      el("span", {class: "r"}, ...keepDates(supplyRowSays(e)), ...(e.low ? [" ", el("span", {class: "badge sup-low", text: have.words.running_low || "Running low"})] : [])),
      from ? el("span", {class: "s"}, ...keepDates(from)) : null,
      e.basis === "none" && e.why_none === have.words.no_amount && write ? el("button", {class: "btn small needs-server", type: "button", text: "Set a usual supply",
        "aria-label": `Set a usual supply: ${m.name}`, onclick: () => supplyOpen(m, "usual")}) : null);
  })));
  else if (ended.length) card.append(el("p", {class: "sup-none", text: SUPPLY_NONE}));
  if (off.length) card.append(el("details", {class: "sup-off"}, el("summary", {text: `${off.length} not counted (turned off)`}),
    el("ul", {class: "sup-off-list"}, off.map(m => el("li", {}, el("button", {class: "cell-btn", ...named(m)}))))));
  return card;
}
/* its drawer opened at Supply: the section's heading focused, or (what: "usual") its usual days' field, once drawn */
function supplyOpen(m, what = null) {
  const go = () => { supplyWant = {key: m.key, what}; openMedication(m); };
  if (!drawerHeld(go, [])) go();   // asked first where words are typed in the drawer: wanted only once it opens (review M1)
}
function supplyFocusIn(sect, what) {
  const x = what === "usual" ? sect.querySelector("input[name=usual_days]") : sect.querySelector(".sect");
  if (!x || !sect.isConnected) return;
  if (!what) x.tabIndex = -1;
  x.scrollIntoView({block: "nearest"});
  x.focus({preventScroll: true});
}

/* ---- a medication's Supply section in its drawer (meds.js openMedication, after Schedule): what the count says and
   where it's from; owners and editors set its numbers, note what's left today and turn its count off; viewers read */
const supplyOwn = row => ({usual_days: row?.usual_days ?? null, usual_qty: row?.usual_qty ?? null, lead: row?.lead ?? null,
  remind: !!row?.remind, off: !!row?.off});   // (every PUT sends the rest as they are)
function supplyPart(m) {
  if (!mrCurrent(m)) return [];
  supplyLoad();
  const have = supplyHave(), pid = PROFILE?.id, e = have?.est[m.key];
  if (have && !e) return [];   // (not counted: hidden, or not current by the records)
  const sect = el("section", {class: "sup", "data-med": m.key, "data-state": e ? "ready" : "loading"}, drawerSect("Supply"));
  if (!e) {
    const failed = supplyFail?.pid === pid ? supplyFail.said : "";
    sect.append(el("p", {class: "hint", role: "status", text: supplyAway() ? SUPPLY_AWAY : failed || "Counting…"}));
    return [sect];
  }
  const row = supplyRow(m), write = canEdit(), msg = el("p", {class: "hint edit-msg", role: "status"});
  const held = {row, off: !!e.off};   // what this section sends from: as drawn, moved on by its own saves (drawerKeep leaves a section alone while another form holds words)
  sect.append(...supplyDrawerSays(e, row, have.words).map((t, i) => el("p", {class: i ? "hint" : "sup-now"}, ...keepDates(t),
    ...(!i && e.low ? [" ", el("span", {class: "badge sup-low", text: have.words.running_low || "Running low"})] : []))));
  if (!write) sect.append(...supplyOwnSays(row, e).map(t => el("p", {class: "hint", text: t})));
  const counts = (row?.counts || []).map((c, i) => [c, i]).reverse();   // (i: its place, oldest first, as the DELETE names it)
  if (counts.length) sect.append(el("ul", {class: "sup-counts", "aria-label": "Counts noted"}, counts.map(([c, i]) => el("li", {"data-count": i},
    el("span", {}, ...keepDates(supplyCountSays(c))),
    write ? el("button", {class: "btn small needs-server", type: "button", text: "Remove", "aria-label": `Remove the count of ${supplyCountSays(c)}`,
      onclick: () => supplyRemove(m, row, c, i, msg, held)}) : null))));
  if (write && !e.off) sect.append(...supplyRemindPart(m, e, held, msg));
  if (write) sect.append(supplyUsualForm(m, held, have.lead), supplyCountForm(m, e, held),
    el("div", {class: "btns"}, el("button", {class: "toggle sup-off needs-server", type: "button", text: "Don't count this medication", "aria-pressed": !!e.off,
      onclick: ev => { const b = ev.currentTarget;
        supplySend(m, {method: "PUT"}, {...supplyOwn(held.row), off: !held.off, was: held.row ? held.row.rev : ""}, msg, held.off ? "Counted again." : "Not counted now.", held)
          .then(j => { if (j) b.setAttribute("aria-pressed", String(held.off)); }); }})));
  sect.append(el("p", {class: "hint", text: SUPPLY_FOOT}), msg);
  if (supplyWant?.key === m.key) { const what = supplyWant.what; supplyWant = null; requestAnimationFrame(() => supplyFocusIn(sect, what)); }
  return [sect];
}
/* (refill 6) Remind me: the row's own flag, every member's feed that lists medication reminders, named only in a Full
   one (server/supply.py FEED); outside every form (a form's [aria-pressed] counts as a field, drawer.js) */
function supplyRemindPart(m, e, held, msg) {
  const hint = el("p", {class: "hint", id: "sup-remind-" + uidNext(), text: supplyRemindSays(e)});
  const b = el("button", {class: "toggle sup-remind needs-server", type: "button", text: SUPPLY_REMIND, "aria-pressed": !!held.row?.remind,
    "aria-describedby": hint.id, onclick: () => { const on = !held.row?.remind;
      supplySend(m, {method: "PUT"}, {...supplyOwn(held.row), remind: on, was: held.row ? held.row.rev : ""}, msg, on ? supplyRemindOn(e) : SUPPLY_REMIND_SAID[1], held)
        .then(j => { if (j) b.setAttribute("aria-pressed", String(!!held.row?.remind)); }); }});
  const feeds = ME?.calendar_feeds || 0;
  return [el("div", {class: "btns"}, b), hint, ...(feeds ? [] : [el("p", {class: "hint"}, "Reminders reach your calendar app only through a calendar feed, and you have none yet: make one under ",
    el("a", {href: `sharing.html?profile=${PROFILE.id}#calendar`, text: "Profile → Sharing → Calendar feed"}), ".")])];
}
/* a number field, labelled, its form's message line its description; v: as kept */
function supplyField(name, label, v, msg, more = {}) {
  const i = el("input", {type: "text", name, inputmode: "decimal", size: 5, maxlength: 12, autocomplete: "off", "aria-describedby": msg.id, ...more});
  i.value = v == null ? "" : String(v);
  return [el("label", {class: "jfield"}, label, i), i];
}
/* a form's fields checked (supplyCheck): the one refused marked and focused, said in its message line; else sent */
function supplySubmit(form, kind, fields, msg, send) {
  form.onsubmit = ev => {
    ev.preventDefault();
    const got = supplyCheck(kind, Object.fromEntries(Object.entries(fields).map(([k, i]) => [k, i.value])));
    for (const i of Object.values(fields)) i.removeAttribute("aria-invalid");
    if (got.bad) { fields[got.bad].setAttribute("aria-invalid", "true"); fields[got.bad].focus(); sayIn(msg, got.said, true); return; }
    send(got.body);
  };
  return form;
}
function supplyUsualForm(m, held, lead) {
  const row = held.row, msg = el("p", {class: "hint edit-msg", role: "status", id: "sup-usual-msg-" + uidNext()}), f = {};
  const [days, d] = supplyField("usual_days", "Usual days' supply, when a fill doesn't say", row?.usual_days, msg, {inputmode: "numeric"});
  const [amt, a] = supplyField("qty_amount", "Or a usual quantity", row?.usual_qty?.amount, msg);
  const [unit, u] = supplyField("qty_unit", "Unit", row?.usual_qty?.unit, msg, {inputmode: "text", size: 9, maxlength: 40});
  const [own, l] = supplyField("lead", "Days before it ends to say it's running low", row?.lead, msg, {inputmode: "numeric"});
  Object.assign(f, {usual_days: d, qty_amount: a, qty_unit: u, lead: l});
  return supplySubmit(el("form", {class: "jform sup-usual", novalidate: true}, days, el("div", {class: "sup-qty"}, amt, unit), own,
    el("p", {class: "hint", text: `Empty: the profile's ${supplyN(lead, "day", "days")} (Profile → Dashboard → Medications).`}),
    el("div", {class: "btns"}, el("button", {class: "btn primary needs-server", type: "submit", text: "Save"})), msg), "usual", f, msg,
    body => supplySend(m, {method: "PUT"}, {...supplyOwn(held.row), ...body, was: held.row ? held.row.rev : ""}, msg, "Supply settings saved.", held));
}
function supplyCountForm(m, e, held) {
  const row = held.row, msg = el("p", {class: "hint edit-msg", role: "status", id: "sup-count-msg-" + uidNext()});
  const [amt, a] = supplyField("amount", "Left today, as counted", null, msg);
  // its unit as the last count said it, else the count's own (the schedule's and the fills'), else the usual quantity's
  const [unit, u] = supplyField("unit", "Unit", row?.counts?.at(-1)?.unit || (e.unit ? SUPPLY_UNITS[e.unit]?.[1] || e.unit : row?.usual_qty?.unit), msg,
    {inputmode: "text", size: 9, maxlength: 40});
  return supplySubmit(el("form", {class: "jform sup-count", novalidate: true}, el("div", {class: "sup-qty"}, amt, unit),
    el("div", {class: "btns"}, el("button", {class: "btn needs-server", type: "submit", text: "Save count"})), msg), "count", {amount: a, unit: u}, msg,
    body => supplySend(m, {method: "POST", path: "/counts"}, {...body, day: zToday()}, msg, "Count saved.", held));
}
/* one change at a time from where it's sent: a form (drawer.js drawerBusy), or the section's own line (the toggle, a
   Remove) marked the same way. -> a function that frees it, or null with one on its way */
function supplyBusy(msg) {
  if (msg.closest(DRAWER_FORMS)) return drawerBusy(msg);
  if (msg.dataset.saving) return null;
  msg.dataset.saving = "1";
  return () => { delete msg.dataset.saving; };
}
/* a change sent from the section (msg: its form's message line, or the section's): answered, the reply put in
   (supplyPut), what was done said in msg, and the drawer drawn again in place if it still shows this medication
   (drawerSaved: that form forgotten, no other; drawerKeep leaves it be while another form holds words); refused, the
   server's words in msg and nothing typed lost (the form isn't drawn again); a 409 offers Load it again (followups.js
   staleSaid). held: the section's own {row, off}, moved on by the reply, so the next save from a form still holding
   words sends the row's revision as it is now (review I1) */
async function supplySend(m, how, body, msg, said, held = null) {
  const free = supplyBusy(msg), at = drawerNow(), pid = PROFILE.id;
  if (!free) return null;
  sayIn(msg, "Saving…");
  let r, j;
  try { r = await api(`profiles/${pid}/medications/supply${how.path || ""}`, {method: how.method, body: JSON.stringify({med: m.key, ...body})}); j = await r.json().catch(() => ({})); }
  catch (err) { free(); sayIn(msg, noServer(msg), true); return null; }
  free();
  if (!r.ok) {
    const s = typeof j?.detail === "string" ? j.detail : `Couldn't save the supply (${r.status}).`;
    if (r.status === 409) staleSaid(msg, s, () => { const now = MEDS.find(x => x.key === m.key); if (now) openMedication(now); else closeDrawer(); });
    else {
      sayIn(msg, s, true);
      // (review M4) the server's words for one field: that field marked and focused, as the page's own check does
      const k = Object.keys(SUPPLY_SAYS).find(x => SUPPLY_SAYS[x] === s), f = msg.closest("form");
      const i = f && k && f.querySelector(k === "usual_qty" ? "[name=qty_amount]" : k === "unit" ? "[name=unit], [name=qty_unit]" : `[name=${k}]`);
      if (i) { i.setAttribute("aria-invalid", "true"); i.focus(); }
    }
    return null;
  }
  supplyPut(pid, m.key, j);
  if (held) { held.row = (Array.isArray(j.supply) ? j.supply : []).find(r => r.med === m.key) || held.row; held.off = !!j.estimate?.off; }
  sayIn(msg, said || "");
  if (drawerSaved(msg, at)) medAgain(MEDS.find(x => x.key === m.key));
  return j;
}
/* a count removed: said in a toast with Undo; focus on the Remove now in its place in the list (the next older count),
   else the last one's, else on the amount left */
async function supplyRemove(m, row, c, i, msg, held = null) {
  const place = (row.counts || []).length - 1 - i;   // (newest first on the page)
  const j = await supplySend(m, {method: "DELETE", path: `/counts/${i}`}, {was: row.rev}, msg, null, held);   // (the DELETE names the row as drawn; held moved on for the forms' next save)
  if (!j) return;
  const pid = PROFILE.id, sect = document.querySelector(`#dbody section.sup[data-med="${CSS.escape(m.key)}"]`);
  const rest = [...(sect?.querySelectorAll(".sup-counts button") || [])];
  (rest[Math.min(place, rest.length - 1)] || sect?.querySelector("input[name=amount]"))?.focus();
  toast(`Count removed: ${supplyCountSays(c)}.`, {action: "Undo", onAction: () => supplyUndo(pid, m.key, j.removed || c)});
}
/* (Undo) the count noted again as it was, wherever the page is by then; refused or not reached, said in a toast, its
   Undo left to press again */
async function supplyUndo(pid, key, c) {
  let r, j;
  try { r = await api(`profiles/${pid}/medications/supply/counts`, {method: "POST", body: JSON.stringify({med: key, day: c.day, amount: c.amount, unit: c.unit})}); j = await r.json().catch(() => ({})); }
  catch (err) { toast(noServer()); return false; }
  if (!r.ok) { toast(typeof j?.detail === "string" ? j.detail : `Couldn't note the count again (${r.status}).`); return false; }
  supplyPut(pid, key, j);
  const m = medShown();
  if (m && m.key === key) medAgain(m);
  announce("Count noted again.");
}
