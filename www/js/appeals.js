/* Sanguity · appeals of claims (#1673; server/appeals.py, routes_appeals.py): the claim's drawer's Appeal section, an
   appeal's own drawer and its form, Next level…, and Link to an appeal… The dates are the server's (appeals.py due):
   this file words them, never works one out.

   DATA.appeals lists the profile's appeals (records.py, appeals.annotate), each one level of an appeal of a claim: its
   claim (the claim's event id, or null while no claim in the records has its key), the rule picked for its dates
   (rule), level, status, care, the person's own days (rule "other"), outcome, the denial notice's, sent and decided
   dates, the level before (prev), the amount in question, the plan's reference and a note; and as the server works
   them out, due ({what, day, lead, why}: the one date its status looks to, and the rule that gave it) and next_level
   (a decided one upheld or partly, where its rule has a level after). Facts only: "First appeal · Sent Apr 2, 2026",
   "Decision due by Jun 1, 2026 (60 days from when you sent it: the US plan rule you picked)"; never whether to appeal,
   what to say, or what the outcome may be. Costs' Claims chip, Which claims menu and Appeals card, the Summary's line
   (costs.js), Show its words for one's own calendar feed (#1194) and Draft a letter (claim appeals 2). (claim appeals 3)
   Or a dispute of a provider's bill (of "bill"): its bill's id (DATA.oop.bills; null once the bill is removed, with
   billGone), its levels the billing office's and an independent dispute process, its dates none or the person's own
   days; the Bills card's chip, Open the dispute and Dispute this bill…, and the Bill disputes card (costs.js). Plain
   script, loaded by index.html after requests.js. */
"use strict";
// the rules an appeal's dates are counted by (appeals.RULES' keys, in its order), and each one's levels and care
const APL_RULES = {aca: "US plan (Affordable Care Act)", medicare: "Original Medicare (Parts A and B)", ma: "Medicare Advantage (Part C)",
  partd: "Medicare drug plan (Part D)", other: "Your own days"};
const APL_LEVELS = {
  aca: {internal: "First appeal", internal2: "Second appeal", external: "External review"},
  medicare: {redetermination: "Redetermination", reconsideration: "Reconsideration (QIC)", alj: "Hearing (ALJ)", council: "Appeals Council", court: "Federal court"},
  ma: {plan: "Plan reconsideration", ire: "Independent review", alj: "Hearing (ALJ)", council: "Appeals Council", court: "Federal court"},
  partd: {redetermination: "Redetermination", ire: "Independent review", alj: "Hearing (ALJ)", council: "Appeals Council", court: "Federal court"},
  other: {internal: "First appeal", internal2: "Second appeal", external: "External review"}};
// (in the page's order: Already given first, where the rule has it, the form's first choice)
const APL_CARE = {aca: {after: "Already given", before: "Not yet given", urgent: "Urgent"}, medicare: {},
  ma: {after: "Already given", before: "Not yet given", drug: "A Part B drug", urgent: "Urgent"},
  partd: {before: "A drug not yet covered", after: "Paying back for a drug bought", urgent: "Urgent"}, other: {}};
const APL_STATUS = {drafting: "Drafting", sent: "Sent", decided: "Decided", withdrawn: "Withdrawn"};
const APL_OUTCOME = {approved: "Approved", partly: "Partly approved", upheld: "Upheld (the denial stands)"};
// under the form's rule menu, once: where the rule's dates come from
const APL_NOTE = {
  aca: "These are the usual US rules for plans under the Affordable Care Act. Your plan's letter gives your own dates: if they differ, pick Your own days.",
  medicare: "These are Medicare's rules for Original Medicare. The date on your notice is what counts: if it differs, pick Your own days.",
  ma: "These are Medicare's rules for Medicare Advantage. The date on your notice is what counts: if it differs, pick Your own days.",
  partd: "These are Medicare's rules for drug plans. The date on your notice is what counts: if it differs, pick Your own days.",
  other: ""};
const APL_AMOUNT_NOTE = "A hearing and a court review need a minimum amount in question, set each year; your decision letter gives it.";
const APL_LONGER = "Your plan's letter says if it takes longer.";   // (a Medicare Advantage plan's decision, care before or after)
const APL_PAST = "Past the date the rule you picked gives";
const APL_PAST_OWN = "Past the date your own days give";
// (claim appeals 2) a claim's chip on Costs' Claims: its latest appeal's status, or once decided its outcome
const APL_CHIP = {drafting: "Appeal: drafting", sent: "Appeal: sent", withdrawn: "Appeal: withdrawn", approved: "Appeal: approved",
  partly: "Appeal: partly approved", upheld: "Appeal: upheld"};
// the calendar feed's words, the server's (appeals.GENERIC, FEED_SAID): its words only in the chooser's own full feed
const APL_FEED_GENERIC = "Sanguity appeal";
const APL_FEED_SAID = {file: "Appeal file-by date", decide: "Appeal decision due", next: "Appeal next-level date"};
const APL_NOT_IN_FEED = {none: "Not listed: it has no date", withdrawn: "Not listed: it's withdrawn", decided: "Not listed: it's decided",
  next: "Not listed: its next level has its own date"};
const APL_SHOW_LABEL = "Show its words in my own calendar feed, if set to Full";   // (follow-ups' label)
const APL_SHOW_SAID = {on: "Its words now show in your own calendar feed, if it's set to Full.",
  off: "Your own calendar feed now says only “Sanguity appeal” for it.", others: "Its words no longer show in other people's feeds."};
const APL_GONE = "A claim not in the records now";
const APL_CARD_HINT = "Your own records of appealing a claim. Each date comes only from the rule you picked for it.";
const APL_LETTER_HINT = "Made from this appeal, its claim and your insurance cards; nothing of it is kept. Copy it into your own letter or your " +
  "plan's message form, or download or print it. The blanks (________) and [Your reasons] are yours to fill in.";
const APL_BLANK = "________";
// (claim appeals 3) a dispute of a provider's bill: its rules (appeals.BILL_RULES' keys), levels, outcomes, chip and words
const APL_BILL_RULES = {none: "No dates", other: "Your own days"};
const APL_BILL_LEVELS = {provider: "With the provider's billing office", independent: "Independent dispute process"};
const APL_BILL_OUTCOME = {approved: "Approved", partly: "Partly approved", upheld: "Upheld (the bill stands)"};
const APL_BILL_CHIP = {drafting: "Dispute: drafting", sent: "Dispute: sent", withdrawn: "Dispute: withdrawn", approved: "Dispute: approved",
  partly: "Dispute: partly approved", upheld: "Dispute: upheld"};
const APL_BILL_NOTE = {none: "There's no general rule for a bill's dates. To have dates counted, pick Your own days and type the days from the provider's letter.",
  other: ""};
const APL_FEED_SAID_BILL = {file: "Bill dispute file-by date", decide: "Bill dispute decision due", next: "Bill dispute next-level date"};
const APL_BILL_GONE = "A bill that was removed";
const APL_BILL_CARD_HINT = "Your own records of disputing a provider's bill. Any date comes only from the days you gave.";

const aplById = id => (DATA?.appeals || []).find(a => a.id === id) || null;
const aplOf = claimId => (DATA?.appeals || []).filter(a => a.claim === claimId);   // oldest first (ids in order)
/* (claim appeals 3) a dispute of a provider's bill (of "bill"): its levels, words and bill (DATA.oop.bills), or null once removed */
const aplIsBill = a => a?.of === "bill";
const aplLevels = a => aplIsBill(a) ? APL_BILL_LEVELS : APL_LEVELS[a?.rule] || {};
const aplOutcome = a => (aplIsBill(a) ? APL_BILL_OUTCOME : APL_OUTCOME)[a.outcome] || "";
const aplBill = a => aplIsBill(a) && a.bill != null ? (DATA?.oop?.bills || []).find(b => b.id === a.bill) || null : null;
/* each bill's latest dispute (the highest id): bill id -> dispute */
const aplBills = (list = DATA?.appeals) => new Map((list || []).filter(a => aplIsBill(a) && a.bill != null).map(a => [a.bill, a]));
const aplBillChip = a => APL_BILL_CHIP[a.status === "decided" ? a.outcome : a.status] || "Dispute";
const aplLevel = a => aplLevels(a)[a.level] || "Appeal";
/* "Sent Apr 2, 2026", "Decided Jun 20, 2026 · Upheld (the denial stands)", "Drafting" */
function aplStatusWords(a) {
  const at = {sent: a.filed, decided: a.decided}[a.status];
  return [(APL_STATUS[a.status] || "") + (at ? " " + fmtD(dayTs(at)) : ""), a.status === "decided" ? aplOutcome(a) : ""].filter(Boolean).join(" · ");
}
/* "First appeal · Sent Apr 2, 2026" */
const aplStatusLine = a => [aplLevel(a), aplStatusWords(a)].filter(Boolean).join(" · ");
/* the server's date as the page says it: {text: its lead and day, why: the rule that gave it in brackets, past:
   APL_PAST (APL_PAST_OWN) once the day has gone by}, or null with none */
function aplDueLine(a, today = zToday()) {
  if (!a?.due) return null;
  const d = a.due;
  return {text: d.day ? `${d.lead} ${fmtD(dayTs(d.day))}` : d.lead, why: d.why ? `(${d.why})` : "", past: d.day && d.day < today ? (a.rule === "other" ? APL_PAST_OWN : APL_PAST) : ""};
}
/* what a drafting one with no date to file by yet needs for it, or "" (its rule gives none at this level, or your own days
   aren't typed: a date wouldn't help) */
function aplNeedsDate(a) {
  if (a?.status !== "drafting" || a.due || a.denied || (a.rule === "other" ? !a.days?.file : a.level === "internal2")) return "";
  const label = aplNoticeLabel(a.rule, a.level, aplIsBill(a) ? "bill" : "claim");
  return `Add ${{"Denial notice": "the denial notice's date", "Bill dated": "the bill's date"}[label]
    || `the date of the decision you're ${aplIsBill(a) ? "disputing" : "appealing"}`} to see the file-by date.`;
}
/* "In question: $260.00 · Plan's reference: AP-1" (core.js usd2: with its cents, as typed); on Costs' cards, what tells
   apart those whose claim or bill isn't here */
const aplMoneyLine = a => [a.amount != null ? `In question: ${usd2(a.amount)}` : "", a.ref ? `${aplIsBill(a) ? "Provider's" : "Plan's"} reference: ${a.ref}` : ""].filter(Boolean).join(" · ");
/* a dispute decided for the person: its bill's amount is theirs to change, as what Costs counts is the bill as typed; "" else */
const aplBillStill = (a, bl) => !bl || a.status !== "decided" || !["approved", "partly"].includes(a.outcome) ? ""
  : `Costs still has its bill as you typed it in, ${usd2(bl.amount)}. If the provider changed it, change its amount under Bills.`;
/* the date an appeal starts from: the denial notice at a rule's first level, the decision appealed after it; (claim
   appeals 3) a dispute's: the bill's date at the billing office, the decision disputed after it */
const aplNoticeLabel = (rule, level, of) => of === "bill" ? (level === "provider" ? "Bill dated" : "Decision you're disputing, dated")
  : Object.keys(APL_LEVELS[rule] || {})[0] === level ? "Denial notice" : "Decision you're appealing, dated";
/* Next level…'s new appeal, from the decided one before it: the same claim (or bill), rule, care and days, drafting */
const aplNextBody = a => aplIsBill(a) ? {of: "bill", bill: a.bill, rule: a.rule, level: a.next_level, care: null, days: a.days, status: "drafting",
  denied: a.decided, prev: a.id, amount: a.amount} : {claim: a.claim, rule: a.rule, level: a.next_level, care: a.care, days: a.days, status: "drafting",
  denied: a.decided, prev: a.id, amount: a.amount};
/* a new appeal's rule: the Appeal rules of the insurance card whose claims' insurer (its payers) is the claim's, else
   of the one medical card when there's only one; else US plan. -> {rule, card: the card's name, or null} */
function aplRuleFrom(plans, d) {
  const set = (plans || []).filter(p => APL_RULES[p.appeals] && p.appeals !== "other"), ins = String(d?.insurer || "").trim().toLowerCase();
  const by = set.find(p => ins && (p.payers || []).some(x => String(x).toLowerCase() === ins))
    || (set.filter(p => p.kind === "medical").length === 1 && (plans || []).filter(p => p.kind === "medical").length === 1 ? set.find(p => p.kind === "medical") : null);
  return by ? {rule: by.appeals, card: by.name} : {rule: "aca", card: null};
}

/* ---------------------------------------------------------------- (claim appeals 2) Costs, the feed and the letter: words */
/* open: drafting or sent */
const aplOpen = a => a.status === "drafting" || a.status === "sent";
/* each claim's latest appeal (the highest id: DATA.appeals lists them oldest first): claim event id -> appeal */
const aplClaims = (list = DATA?.appeals) => new Map((list || []).filter(a => a.claim != null).map(a => [a.claim, a]));
/* a claim's chip on Costs' Claims: its latest appeal's status, or once decided its outcome */
const aplChip = a => APL_CHIP[a.status === "decided" ? a.outcome : a.status] || "Appeal";
/* why the calendar feed doesn't list it, as appeals.feed_events leaves it out, or "" (listed) */
function aplNotInFeed(a, list = []) {
  if (a.status === "withdrawn") return APL_NOT_IN_FEED.withdrawn;
  if (a.status === "decided" && (list || []).some(x => x.prev === a.id)) return APL_NOT_IN_FEED.next;
  return a.due?.day ? "" : APL_NOT_IN_FEED[a.status === "decided" ? "decided" : "none"];
}
/* its words in the chooser's own feed, as the server's (appeals.FEED_SAID, a dispute's FEED_SAID_BILL, and who the claim
   or the bill was from) */
function aplFeedWords(a, prov) {
  const said = aplIsBill(a) ? APL_FEED_SAID_BILL : APL_FEED_SAID;
  return said[a.due?.what] ? said[a.due.what] + (prov ? `: ${prov}` : "") : APL_FEED_GENERIC;
}
/* the Appeals card's line: c, its claim {prov, ts} (a dispute's: its bill's), or null when it isn't here now -> {text, past} */
function aplCardLine(a, c, today = zToday()) {
  const d = aplDueLine(a, today), first = Object.keys(aplLevels(a))[0] === a.level, low = s => s ? s[0].toLowerCase() + s.slice(1) : "";
  return {text: [c ? `${c.prov || "A claim"}, ${fmtD(c.ts)}` : aplIsBill(a) ? APL_BILL_GONE : APL_GONE, first ? "" : aplLevel(a), APL_STATUS[a.status] || "",
    a.status === "decided" ? aplOutcome(a) : "", d ? low(d.text) : ""].filter(Boolean).join(" · "), past: d?.past || ""};
}
/* the Summary's line: the open appeals of the claims whose Costs day is in y ({start, end}), (claim appeals 3) and the
   open disputes of the bills (bills: DATA.oop.bills) whose service day is, and their amounts in question added up
   (arithmetic only), or "" with none */
function aplSumLine(list, costs, y, bills) {
  const day = new Map((costs || []).map(c => [c.id, c.d])), bday = new Map((bills || []).map(b => [b.id, b.service]));
  const open = (list || []).filter(a => aplOpen(a) && (d => !!d && d >= y.start && d <= y.end)(aplIsBill(a) ? bday.get(a.bill) : day.get(a.claim)));
  if (!open.length) return "";
  const said = open.filter(a => a.amount != null);
  return `${open.some(aplIsBill) ? "Open appeals and disputes" : "Open appeals"}: ${open.length}` +
    (said.length ? ` · ${usd(said.reduce((s, a) => s + a.amount, 0))} in question` : "");
}
/* the insurance card a letter names: the one whose payers hold the claim's insurer, else the only medical card */
function aplCardOf(plans, insurer) {
  const ins = String(insurer || "").trim().toLowerCase(), med = (plans || []).filter(p => p.kind === "medical");
  return (plans || []).find(p => ins && (p.payers || []).some(x => String(x).toLowerCase() === ins)) || (med.length === 1 ? med[0] : null);
}
/* the design's letter (§5.4), facts and blanks only: x {name, member, day, insurer, claimId, service, provider,
   denied, titles, level}, days as YYYY-MM-DD. Past the plan's own review (APL_OWN_REVIEW), it goes to someone else than who
   decided: "the decision", and who it's to left blank */
const APL_OWN_REVIEW = ["internal", "internal2", "plan", "redetermination"];
function aplLetter(x) {
  const own = !x.level || APL_OWN_REVIEW.includes(x.level);
  const f = v => v || APL_BLANK, on = d => d ? fmtD(dayTs(d)) : APL_BLANK;
  return [`${x.name}${x.member ? `, member ID ${x.member}` : ""}`, on(x.day), `To: ${f(own && x.insurer)}`,
    `Re: Appeal of claim ${f(x.claimId)} for services on ${on(x.service)} by ${f(x.provider)}`, "",
    `I am asking for a review of ${own ? "your" : "the"} decision on the claim above, dated ${on(x.denied)}.`, "[Your reasons]",
    ...((x.titles || []).length ? [`Enclosed: ${x.titles.join("; ")}`] : []), ""].join("\n");
}

/* (#1673, claim appeals 2) Costs' Claims: the Appeals card, first beside the claims, while any appeal is open or one's
   claim isn't in the records now (still reached here): whatever the period, the newest claim first, each a line that
   opens its claim's drawer (or, with none, its own); the decided and withdrawn folded, the fold kept open as drawn again.
   (claim appeals 3) of "bill": the Bill disputes card (#aplBillCard), Payments and bills' beside the bills, while any
   dispute is open or its bill is gone: the newest bill first, each line opening the dispute's own drawer, its own fold */
let aplFoldOpen = false, aplBillFoldOpen = false;
function aplCostsCard(of = "claim") {
  const bill = of === "bill", all = (DATA?.appeals || []).filter(a => aplIsBill(a) === bill);   // (claim appeals 3) each card its own kind
  // (a dispute's bill: by the bills here, one Map, as a removal's reply leaves them; gone when it isn't among them)
  const bills = bill ? new Map((DATA?.oop?.bills || []).map(b => [b.id, b])) : null, billOf = a => a.bill != null ? bills.get(a.bill) || null : null;
  const gone = a => bill ? !billOf(a) : a.claim == null;
  if (!all.some(a => aplOpen(a) || gone(a))) return null;
  const today = zToday(), ev = a => !bill && a.claim != null ? byId.get(a.claim) || null : null;
  const whose = a => bill ? (b => b ? {prov: b.provider, ts: dayTs(b.service)} : null)(billOf(a))
    : (e => e ? {prov: aplProvider(a.claim), ts: e.ts} : null)(ev(a));
  const line = a => {
    const e = ev(a), l = aplCardLine(a, whose(a), today), needs = canEdit() ? aplNeedsDate(a) : "", facts = gone(a) ? aplMoneyLine(a) : "";
    return el("li", {}, el("button", {class: "cell-btn apl-line", type: "button", "data-apl": a.id,
      onclick: () => drawerGuard(() => e ? openEvent(e) : openAppeal(a.id))}, l.text, l.past ? [" · ", el("span", {class: "abn", text: l.past})] : null),
      facts ? el("p", {class: "hint", text: facts}) : null, needs ? el("p", {class: "hint", text: needs}) : null);
  };
  const at = a => whose(a)?.ts ?? -Infinity, sorted = [...all].sort((x, y) => at(y) - at(x) || y.id - x.id);
  const open = sorted.filter(aplOpen), rest = sorted.filter(a => !aplOpen(a));
  const fold = rest.length ? el("details", {class: "apl-fold", open: (bill ? aplBillFoldOpen : aplFoldOpen) || null,
    ontoggle: e => { if (bill) aplBillFoldOpen = e.target.open; else aplFoldOpen = e.target.open; }},
    el("summary", {text: `${rest.some(a => a.status === "withdrawn") ? "Decided or withdrawn" : "Decided"} (${rest.length})`}),
    el("ul", {class: "apl-lines"}, ...rest.map(line))) : null;
  return el("div", {class: "card ov-card", id: bill ? "aplBillCard" : "aplCard"}, costHead(bill ? "Bill disputes" : "Appeals"),
    el("p", {class: "hint", text: bill ? APL_BILL_CARD_HINT : APL_CARD_HINT}),
    open.length ? el("ul", {class: "apl-lines"}, ...open.map(line)) : el("p", {class: "hint", text: bill ? "No open disputes." : "No open appeals."}), fold);
}

/* ---------------------------------------------------------------- a claim's appeals, and an appeal's own drawer */
/* the Costs row of claim event e (DATA.costs: its insurer, provider and share), or null: a claim the server takes an
   appeal of (appeals.claim_key: an event with a cost row) */
const aplCost = e => e ? (DATA?.costs || []).find(c => c.id === e.id) || null : null;
/* who the claim was from: its Costs row's provider (always in the records), else its details', else "" */
const aplProvider = claimId => {
  const e = claimId != null ? byId.get(claimId) : null;
  return String(aplCost(e)?.prov || DATA?.details?.[claimId]?.provider || "").trim();
};
/* (claim appeals 3) who the record is from: its claim's provider, or a dispute's bill's ("" once the bill is removed) */
const aplWho = a => aplIsBill(a) ? String(aplBill(a)?.provider || "").trim() : aplProvider(a.claim);
/* "First appeal of Lakeside Clinic", or "… of a claim" when its claim isn't in the records; (claim appeals 3) "Dispute of
   the bill from Lakeside Clinic", or "Dispute of a bill" once its bill is removed */
const aplTitle = a => aplIsBill(a) ? (aplWho(a) ? `Dispute of the bill from ${aplWho(a)}` : "Dispute of a bill")
  : `${aplLevel(a)} of ${aplProvider(a.claim) || "a claim"}`;
/* the date line and the rule that gave it: [p.apl-due, p.hint.apl-why], without a date what's missing
   for one (aplNeedsDate), for owners and editors, or none */
function aplDueParts(a) {
  const d = aplDueLine(a), needs = canEdit() ? aplNeedsDate(a) : "";
  if (!d) return needs ? [el("p", {class: "hint apl-needs", text: needs})] : [];
  return [el("p", {class: "apl-due"}, d.text, d.past ? [" · ", el("span", {class: "abn", text: d.past})] : null),
    d.why ? el("p", {class: "hint apl-why", text: d.why}) : null];
}
/* (drawer.js, a claim's drawer) its appeals, each a few lines and Open the appeal, under "Appeal" ("Appeals" for more
   than one), and for owners and editors Appeal this claim… among its ways elsewhere. Nothing for a viewer with none.
   -> {part: [nodes], go: a button or null}, or null */
function aplClaimPart(e, d) {
  const list = aplOf(e.id), edit = canEdit() && !!aplCost(e);
  if (!list.length && !edit) return null;
  const item = a => {
    const open = goBtn("Open the appeal", () => drawerGuard(() => openAppeal(a.id)));
    open.setAttribute("aria-label", `Open the appeal: ${aplLevel(a)}`);
    const money = aplMoneyLine(a);
    return el("div", {class: "apl-item", "data-apl": a.id}, el("p", {class: "apl-status", text: aplStatusLine(a)}), ...aplDueParts(a),
      money ? el("p", {text: money}) : null, a.note ? el("p", {class: "apl-note", text: `Note: ${a.note}`}) : null,
      a.followed ? el("p", {class: "hint", text: "Made for the claim this one replaced."}) : a.replaced ? el("p", {class: "hint", text: "This claim was replaced by a later one."}) : null,
      el("div", {class: "btns"}, open));
  };
  return {part: list.length ? [drawerSect(list.length > 1 ? "Appeals" : "Appeal"), ...list.map(item)] : [],
    go: edit ? goBtn("Appeal this claim…", () => aplForm(null, {claim: e.id})) : null};
}
/* an appeal's own drawer: its date and the rule's why, its facts, Open the claim (while it's in the records), for owners
   and editors Change… and Next level… (a decided one with a level after it, its claim here), the documents linked to
   it with Attach a document (doc-links.js recDocsPart), and what the dates are. (claim appeals 3) A dispute's: its bill
   (while it's here), the provider's reference, Next level… while its bill is here, no Draft a letter (Ruling 8) */
function openAppeal(id) {
  if (drawerHeld(openAppeal, arguments)) return;   // words not saved in the drawer: asked first (drawer.js)
  const a = aplById(id);
  if (!a) return closeDrawer();
  state.selEv = null;
  const bill = aplIsBill(a), bl = aplBill(a), c = !bill && a.claim != null ? byId.get(a.claim) || null : null, edit = canEdit();
  const body = drawerHead("claim", aplTitle(a), bill ? "Dispute of a bill" + (bl ? " · " + fmtD(dayTs(bl.service)) : "")
    : "Appeal of a claim" + (c ? " · " + fmtD(c.ts) : ""), null, c ? [c.ts] : []);
  drawerStill = () => !!aplById(id);
  const feed = !ME?.demo;   // (claim appeals 2: the demo serves no calendar feed, calendar.ics is HIDDEN there)
  const due = a.due, longer = due?.what === "decide" && a.rule === "ma" && (a.level === "plan" || a.level === "ire") && (a.care === "before" || a.care === "after");
  const hearing = ["alj", "court"].includes(a.level) || due?.what === "next" && ["alj", "court"].includes(a.next_level);
  body.append(...present(...aplDueParts(a), longer ? el("p", {class: "hint", text: APL_LONGER}) : null,
    drawerFacts([["Status", aplStatusWords(a)], ["Deadlines by", (bill ? APL_BILL_RULES : APL_RULES)[a.rule]], ["The care", bill ? "" : APL_CARE[a.rule]?.[a.care] || ""],
      bill && bl ? ["The bill", `${bl.provider}, ${fmtD(dayTs(bl.service))} · ${usd2(bl.amount)}`] : null,
      feed ? ["In the calendar feed", aplNotInFeed(a, DATA.appeals) || wordsFeed(a, aplFeedWords(a, aplWho(a)), APL_FEED_GENERIC)] : null], "facts"),
    drawerFacts([["In question", a.amount != null ? usd2(a.amount) : ""], [bill ? "Provider's reference" : "Plan's reference", a.ref], ["Note", a.note],
      ["Added by", a.by || ""]]),
    ...(feed ? aplShowPart(a) : []),   // (#1194, claim appeals 2) Show its words, each person's own
    bill && edit && aplBillStill(a, bl) ? el("p", {class: "hint", text: aplBillStill(a, bl)}) : null,
    hearing ? el("p", {class: "hint", text: APL_AMOUNT_NOTE}) : null,
    bill ? (bl ? null : el("p", {class: "hint", text: "Its bill was removed."})) : c ? null : el("p", {class: "hint", text: "Its claim isn't in the records now."}),
    drawerActs(c ? goBtn("Open the claim", () => drawerGuard(() => openEvent(byId.get(a.claim)))) : null,
      edit ? goBtn("Change…", () => aplForm(aplById(id))) : null,
      edit && (bill ? bl : c) && a.next_level ? goBtn("Next level…", () => aplForm(null, {next: aplById(id)})) : null,
      bill ? null : goBtn("Draft a letter", () => aplLetterView(id))),   // (claim appeals 2) every member's: it writes nothing; (claim appeals 3) a claim's alone
    // (documents 3b, #1766) the documents linked to it, with Attach a document (doc-links.js)
    ...(recDocsPart({type: "appeal", id}, {day: a.filed || a.denied || "", again: () => aplById(id) && openAppeal(id)})?.part || []),
    el("p", {class: "hint apl-hint", text: bill ? "Your own record of this dispute. Any dates come only from the days you gave."
      : "Your own record of this appeal. The dates come only from the rule you picked."})));
  showDrawer();
}

/* (#1194, claim appeals 2) Show its words: the person's own choice for their own calendar feed (and an owner's box
   for the others'), sent as it's ticked (PUT …/show, any member); the drawer drawn again, focus kept on the box;
   refused, the box as it was and why said. Not a form: ticking it asks nothing of the drawer's guard */
function aplShowPart(a) {
  const [shows, row, hint, keep] = wordsBox(a, "aplShow", APL_SHOW_LABEL, APL_FEED_GENERIC);
  const send = async ev => {
    const x = ev.target, was = !x.checked, at = drawerNow();
    const j = await ownSend("PUT", `appeals/${a.id}/show`, shows(), null, null, "Couldn't save the choice");
    if (!j) { if (x.isConnected) x.checked = was; return; }
    if (at === drawerNow() && aplById(a.id)) {
      keepFocus(() => openAppeal(a.id));
      if (!document.getElementById(x.id)) document.getElementById("aplShow")?.focus();   // (the owner's box for the others' goes with them: focus on their own)
    }
    const now = aplById(a.id), off = now ? aplNotInFeed(now, DATA.appeals) : "";   // (ticked on one the feed doesn't list: why, not that it shows)
    announce(x.id !== "aplShow" ? APL_SHOW_SAID.others : x.checked && off ? off : APL_SHOW_SAID[x.checked ? "on" : "off"]);
  };
  for (const x of [row, keep].filter(Boolean).map(r => r.querySelector("input"))) { x.classList.add("needs-server"); x.onchange = send; }
  return [el("div", {class: "apl-show"}, row, hint, keep || null)];
}
/* (claim appeals 2) Draft a letter (§5.4): aplLetter made here from the appeal, its claim (its details, read once as its
   drawer reads them), the insurance card of its insurer (GET …/insurance, once) and the titles of the documents linked
   to it; nothing of it is kept. Read only, as a records request's letter: copied, downloaded or printed (letterActs) */
async function aplLetterView(id) {
  if (drawerHeld(aplLetterView, arguments)) return;   // words not saved in the drawer: asked first (drawer.js)
  const a = aplById(id);
  if (!a) return;
  const at = drawerNow(), pid = PROFILE.id, e = a.claim != null ? byId.get(a.claim) || null : null;
  let plans = [];   // (each read on its own: one failing leaves the others' facts in the letter)
  const [r, , got] = await Promise.allSettled([api(`profiles/${pid}/insurance`), e ? loadDetails([e.id]) : null, docListNow()]);
  const docs = got.status === "fulfilled" ? got.value : null;
  if (r.status === "fulfilled" && r.value.ok) plans = (await r.value.json().catch(() => null))?.plans || [];
  if (at !== drawerNow() || PROFILE?.id !== pid || drawerHolds() || !aplById(id)) return;   // (another drawn meanwhile: left as it is)
  const cost = aplCost(e), d = (e && DATA.details?.[e.id]) || {}, insurer = cost?.ins || d.insurer || "", prov = aplProvider(a.claim);
  const titles = recDocsNow([{type: "appeal", id}], docs || []).map(x => x.title).filter(Boolean);
  const text = aplLetter({name: PROFILE.name, member: aplCardOf(plans, insurer)?.member || "", day: zToday(), insurer, claimId: d.claimId || "",
    service: cost?.d || (e ? isoDay(e.ts) : ""), provider: prov, denied: a.denied || "", titles, level: a.level});
  const body = drawerHead("letter", "Letter draft", e ? `Appeal of ${prov || "a claim"} · ${fmtD(e.ts)}` : aplTitle(a));
  drawerStill = () => !!aplById(id);
  const msg = el("p", {class: "hint edit-msg", role: "status"});
  body.append(el("p", {class: "hint", text: APL_LETTER_HINT}),
    el("div", {class: "jfield"}, el("textarea", {readonly: true, rows: Math.min(24, text.split("\n").length + 1), "aria-label": "The letter draft", text})),
    letterActs(text, `appeal-letter-${zToday()}.txt`, msg, () => {
      openAppeal(id);
      [...document.querySelectorAll("#dbody .dgo button")].find(b => b.textContent.trim() === "Draft a letter")?.focus();
    }), msg);
  showDrawer();
}

/* ---------------------------------------------------------------- the form: Appeal this claim…, Change…, Next level… */
// a refusal's field (code appeal_field, appeals.py AppealError) -> its control, focused: an id, or a radio group's name
const APL_FIELD_ID = {status: "#aplStatus", decided: "#aplDecided", filed: "#aplFiled", denied: "#aplDenied", outcome: "#aplOutcome",
  amount: "#aplAmount", ref: "#aplRef", note: "#aplNote", days_file: "#aplDaysFile", level: "aplLevel", care: "aplCare", rule: "#aplRule"};
/* the form, in the drawer. a: the appeal changed (Change…); else a new one, o: {claim: its claim's event id} (Appeal
   this claim…), {next: the decided appeal before it} (Next level…), and with either {doc: a document linked to it as
   it's saved, back: the event id of the drawer it came from} (Link to an appeal…). A new one's rule is the card's of
   the claim's insurer (aplRuleFrom: GET …/insurance, once, as it opens); Next level…'s from the one before
   (aplNextBody). A refusal says the server's words, under the field it names (APL_FIELD_ID), which is
   marked and has focus (util-app.js fieldBad); a rule switched draws the levels and care again, keeping those the new
   rule has, says so, and leaves focus on the menu. (claim appeals 3)
   A dispute of a bill: {bill: its id} (Dispute this bill…, costs.js), a dispute's Change… and Next level…; its rules
   APL_BILL_RULES (No dates first, read from no card), its levels the billing office's then an independent process, no
   care, the bill's amount in question; saved, its own drawer (a bill has none), Cancel on a new one closing the drawer */
async function aplForm(a, o = {}) {
  if (drawerHeld(aplForm, arguments)) return;   // words not saved in the drawer: asked first (drawer.js)
  const next = o.next || null, bill = a ? aplIsBill(a) : next ? aplIsBill(next) : o.bill != null;
  const billId = bill ? (a || next)?.bill ?? o.bill : null, claimId = bill ? null : a ? a.claim : next ? next.claim : o.claim;
  const e = claimId != null ? byId.get(claimId) || null : null;
  const bl = bill ? (DATA.oop?.bills || []).find(x => x.id === billId) || null : null;
  if (!a && !(bill ? bl : e)) return;   // (a new one: of a claim the records have, or a bill here)
  let f, from = null;
  if (a) f = a;
  else if (next) f = aplNextBody(next);
  else if (bill) f = {of: "bill", bill: billId, rule: "none", status: "drafting", amount: bl.amount};
  else {
    const at = drawerNow(), pid = PROFILE.id;
    let plans = [];
    try { const r = await api(`profiles/${pid}/insurance`); if (r.ok) plans = (await r.json()).plans || []; } catch (err) { plans = []; }
    if (at !== drawerNow() || PROFILE?.id !== pid || drawerHolds()) return;   // (another drawn meanwhile, or words typed: left as it is)
    const cost = aplCost(e);
    from = aplRuleFrom(plans, {insurer: cost?.ins || DATA.details?.[claimId]?.insurer});
    f = {claim: claimId, rule: from.rule, status: "drafting", amount: cost?.owe > 0 ? cost.owe : null};
  }
  const cost = aplCost(e), share = typeof cost?.owe === "number" ? ` · ${usd2(cost.owe)} your share` : "";
  const body = drawerHead("claim", a ? (bill ? "Change the dispute" : "Change the appeal") : next ? "Next level" : bill ? "Dispute this bill" : "Appeal this claim",
    bill ? (bl ? `Dispute of the bill from ${bl.provider} · ${fmtD(dayTs(bl.service))} · ${usd2(bl.amount)} billed` : aplTitle(a))
      : e ? `Appeal of ${aplProvider(claimId) || "a claim"} · ${fmtD(e.ts)}${share}` : aplTitle(a), null, e ? [e.ts] : []);
  drawerStill = a ? () => !!aplById(a.id) : bill ? () => (DATA.oop?.bills || []).some(x => x.id === billId) : () => !!byId.get(claimId);
  // (claim appeals 3) the rules, levels, care and notes of what it's of
  const rules = bill ? APL_BILL_RULES : APL_RULES, levelsOf = r => bill ? APL_BILL_LEVELS : APL_LEVELS[r], careOf = r => bill ? {} : APL_CARE[r];
  const noteOf = r => (bill ? APL_BILL_NOTE : APL_NOTE)[r] || "";
  const msg = el("p", {class: "hint edit-msg", id: "aplMsg", role: "status"});
  const field = (input, label) => el("div", {class: "jfield"}, el("label", {for: input.id}, ...[].concat(label)), input);
  const pick = (id, opts, v) => { const s = el("select", {id}, ...Object.entries(opts).map(([k, t]) => el("option", {value: k, text: t}))); s.value = v; return s; };
  const date = (id, v) => el("input", {type: "date", id, value: v || ""});
  const own = (id, v) => el("input", {type: "number", id, min: 1, max: 365, step: 1, inputmode: "numeric", value: v ?? ""});
  const text = (id, v, max) => el("input", {type: "text", id, maxlength: max, autocomplete: "off", value: v ?? ""});
  const fromHint = from?.card ? el("span", {class: "hint apl-from", text: `(from the ${from.card} card)`}) : null;
  const rule = pick("aplRule", rules, rules[f.rule] ? f.rule : bill ? "none" : "aca");
  const note = el("p", {class: "hint apl-rule-note"});
  const fileIn = own("aplDaysFile", f.days?.file), decideIn = own("aplDaysDecide", f.days?.decide);
  const days = el("div", {class: "apl-days"}, field(fileIn, "File within (days)"), field(decideIn, "Decide within (days)"));
  const levelSet = el("fieldset", {id: "aplLevelSet"}), careSet = el("fieldset", {id: "aplCareSet"});
  const status = pick("aplStatus", APL_STATUS, APL_STATUS[f.status] ? f.status : "drafting");
  const outcome = pick("aplOutcome", {"": "", ...(bill ? APL_BILL_OUTCOME : APL_OUTCOME)}, f.outcome || "");   // (claim appeals 3) a dispute's: the bill stands
  const denied = date("aplDenied", f.denied), filed = date("aplFiled", f.filed), decided = date("aplDecided", f.decided);
  const deniedLabel = el("label", {for: "aplDenied"});
  const outcomeRow = field(outcome, "Outcome"), decidedRow = field(decided, "Decided");
  const amount = el("input", {type: "text", id: "aplAmount", inputmode: "decimal", maxlength: 40, autocomplete: "off",
    value: f.amount != null && isFinite(f.amount) ? Number(f.amount).toFixed(2) : ""});
  const amountNote = el("p", {class: "hint", text: APL_AMOUNT_NOTE});
  const ref = text("aplRef", f.ref, 100), words = el("textarea", {id: "aplNote", rows: 3, maxlength: 2000, text: f.note || ""});
  const picked = set => set.querySelector("input:checked")?.value || null;
  // a rule's choices as radios, in its order: the one wanted where the rule has it, else its first; none, hidden
  const radios = (set, name, legend, opts, v) => {
    const keys = Object.keys(opts), on = keys.includes(v) ? v : keys[0];
    set.replaceChildren(el("legend", {text: legend}),
      ...keys.map(k => el("label", {}, el("input", {type: "radio", name, value: k, checked: k === on ? "" : null}), opts[k])));
    set.hidden = !keys.length;
  };
  const level = () => {   // the date the appeal starts from, and the minimum amount at a hearing or a court
    const lv = picked(levelSet);
    deniedLabel.textContent = aplNoticeLabel(rule.value, lv, bill ? "bill" : "claim");
    amountNote.hidden = bill || !["alj", "court"].includes(lv);
  };
  const ruled = keep => {   // the rule's levels, care, own days and note
    const r = rule.value;
    radios(levelSet, "aplLevel", "Level", levelsOf(r), keep.level);
    radios(careSet, "aplCare", "The care", careOf(r), keep.care);
    days.hidden = r !== "other";
    note.textContent = noteOf(r);
    note.hidden = !noteOf(r);
    if (fromHint) fromHint.hidden = r !== from.rule;
    level();
  };
  const decidedNow = () => { outcomeRow.hidden = decidedRow.hidden = status.value !== "decided"; };
  ruled({level: f.level, care: f.care});
  decidedNow();
  levelSet.onchange = level;
  status.onchange = decidedNow;
  rule.onchange = () => {
    ruled({level: picked(levelSet), care: picked(careSet)});
    announce(bill ? `The level choices now follow ${APL_BILL_RULES[rule.value]}.` : `The level and care choices now follow ${APL_RULES[rule.value]}.`);   // (focus stays on the menu)
  };
  const back = () => {   // where it came from
    if (a || next) return openAppeal((a || next).id);
    if (bill) return closeDrawer();   // (a new dispute: its bill has no drawer)
    const x = byId.get(o.back ?? claimId);
    return x ? openEvent(x) : closeDrawer();
  };
  const form = el("form", {class: "jform apl-form", novalidate: true},
    field(rule, ["Deadlines by", fromHint ? " " : null, fromHint]), note, days, levelSet,
    el("div", {class: "jwhen"}, field(status, "Status"), outcomeRow),
    el("div", {class: "jwhen"}, el("div", {class: "jfield"}, deniedLabel, denied), field(filed, "Sent"), decidedRow),
    careSet, field(amount, "In question"), amountNote, field(ref, bill ? "Provider's reference" : "Plan's reference"), field(words, "Note"),
    el("div", {class: "btns"}, el("button", {class: "btn primary needs-server", type: "submit", text: "Save"}),
      el("button", {class: "btn", type: "button", text: "Cancel", onclick: ev => { drawerForget(ev.target); back(); }}),   // (Cancel: what's typed is given up, drawer.js)
      a ? el("button", {class: "btn needs-server", type: "button", text: bill ? "Remove this dispute" : "Remove this appeal", onclick: () => aplRemove(a, msg)}) : null), msg);
  const box = fieldBad(msg);
  form.onsubmit = async ev => {
    ev.preventDefault();
    box.clear();
    const r = rule.value, st = status.value;
    const bad = r === "other" ? [fileIn, decideIn].find(x => x.validity.badInput || x.value.trim() !== "" && !(Number.isInteger(Number(x.value)) && x.value >= 1 && x.value <= 365)) : null;   // (appeals.py _days, which names no box)
    if (bad) return box.at("Give your own days as whole numbers from 1 to 365.", bad);
    const n = x => x.value.trim() === "" ? null : Number(x.value);
    const out = {rule: r, level: picked(levelSet), status: st, care: Object.keys(careOf(r)).length ? picked(careSet) : null,
      days: r === "other" ? {file: n(fileIn), decide: n(decideIn)} : null, outcome: st === "decided" ? outcome.value || null : null,
      denied: denied.value || null, filed: filed.value || null, decided: st === "decided" ? decided.value || null : null,
      prev: a ? a.prev ?? null : next ? next.id : null, amount: amount.value.trim() || null, ref: ref.value.trim() || null,
      note: words.value.trim() || null,
      ...(a ? {was: a.rev} : bill ? {of: "bill", bill: billId} : {claim: claimId, ...(o.doc ? {links: [{doc: o.doc}]} : {})})};   // (#1563) a change refused when someone saved it since
    let refused = null;
    const at = drawerNow(), j = await ownSend(a ? "PUT" : "POST", a ? `appeals/${a.id}` : "appeals", out, msg,
      a && (() => aplById(a.id) ? aplForm(aplById(a.id)) : closeDrawer()), bill ? "Couldn't save the dispute" : "Couldn't save the appeal",
      answer => { refused = answer; });
    if (!j) {
      const to = refused?.code === "appeal_field" ? APL_FIELD_ID[refused.field] : null;
      const x = !to ? null : to.startsWith("#") ? form.querySelector(to) : form.querySelector(`input[name=${to}]:checked`) || form.querySelector(`input[name=${to}]`);
      if (x && x.isConnected && x.checkVisibility()) {
        const words = msg.textContent;
        announce.unsay(words);   // (said again where it's put: heard once)
        box.at(words, x, x.type === "radio" ? x.closest("fieldset") : null);
      } else msg.scrollIntoView({block: "nearest"});
      return;
    }
    if (drawerSaved(form, at)) {   // saved: drawn again only if the drawer still shows it (drawer.js drawerSaved)
      if (a) openAppeal(a.id);
      else if (bill) openAppeal(j.id);   // (claim appeals 3) a new dispute: its own drawer
      else { const x = byId.get(o.back ?? claimId) || byId.get(claimId); if (x) openEvent(x); else closeDrawer(); }
    }
    announce(a ? "Saved." : bill ? "Dispute added." : "Appeal added.");
  };
  body.append(form);
  showDrawer();
  rule.focus({preventScroll: true});
}
/* Remove this appeal (Change…'s): its letters' links go with it, the documents stay; Undo, while its claim is in the
   records (a dispute's: while its bill is here), adds it again with them (a new id, which the
   level after it then names as the one before: again) */
async function aplRemove(a, msg = null) {
  const j = await ownSend("DELETE", `appeals/${a.id}`, null, msg);
  if (!j) return;
  if (msg) drawerForget(msg);   // (removed: what's typed in its form goes with it)
  closeDrawer();
  const bill = aplIsBill(a), claim = a.claim, was = j.removed || {};   // (claim appeals 3: a dispute's removed carries its of and bill)
  const here = bill ? !!aplBill(a) : claim != null && !!byId.get(claim);
  const t = toast(bill ? "Removed the dispute." : "Removed the appeal.", here ? {action: "Undo", onAction: async () => {
    const back = await ownSend("POST", "appeals", {...was, prev: was.prev != null && aplById(was.prev) ? was.prev : null, ...(bill ? {} : {claim}),
      links: j.links || [], again: a.id});   // (#1897) its documents linked again
    if (back) { openAppeal(back.id); announce(bill ? "The dispute is back." : "The appeal is back."); }
  }} : undefined);
  requestAnimationFrame(() => { if (t.node?.isConnected) t.node.querySelector(".sg-toast-acts button")?.focus(); });
}

/* ---------------------------------------------------------------- Link to an appeal… (doc-links.js docLinksPart)
   A document of Kind Appeal not linked to one: "Link to an appeal", either an appeal already here (those not linked to
   doc yet) or a new appeal for a claim (every claim the records have: an event with a Costs row), a search over the one
   chosen (titles, what they say and their dates' words). Resolves {type: "appeal", id}, {claim: its event id}, or null */
function aplPicker({doc}) {
  const linked = docList?.docs?.find(d => d.doc === doc)?.links || [], words = (...xs) => xs.filter(Boolean).join(" ").toLowerCase();
  const appeals = (DATA?.appeals || []).filter(a => !linked.some(l => l.type === "appeal" && l.id === a.id)).map(a => {
    const c = a.claim != null ? byId.get(a.claim) : null, title = aplTitle(a), meta = aplStatusLine(a);
    return {v: {type: "appeal", id: a.id}, k: "claim", title, meta, _w: words(title, meta, c ? linkDateWords(c.ts) : "",
      (b => b ? linkDateWords(dayTs(b.service)) : "")(aplBill(a)))};   // (claim appeals 3) a dispute's bill's day
  });
  const seen = new Set(), claims = [];
  for (const c of DATA?.costs || []) {
    const e = c.id > 0 && !seen.has(c.id) ? byId.get(c.id) : null;
    if (!e) continue;
    seen.add(e.id);
    claims.push({v: {claim: e.id}, k: e.k, ts: e.ts, title: e.title, meta: [fmtD(e.ts), e.sub].filter(Boolean).join(" · "), _w: words(e.title, e.sub, linkDateWords(e.ts))});
  }
  claims.sort((x, y) => y.ts - x.ts);
  const here = el("input", {type: "radio", name: "aplPickHow", id: "aplPickHere", value: "here", checked: appeals.length ? "" : null});
  const fresh = el("input", {type: "radio", name: "aplPickHow", id: "aplPickNew", value: "new", checked: appeals.length ? null : ""});
  const node = el("fieldset", {class: "rec-pick-how"}, el("legend", {class: "vh", text: "Which appeal"}),
    el("label", {class: "check"}, here, "An appeal already here"), el("label", {class: "check"}, fresh, "New appeal for a claim"));
  const more = {shown: LINK_PAGE};
  // the other way chosen: its search's name, and what's chosen and shown so far dropped (the search's own input, linkDialog)
  here.onchange = fresh.onchange = () => {
    const q = document.getElementById("aplPickQ"), l = document.querySelector("label[for=aplPickQ]");
    if (l) l.textContent = fresh.checked ? "Search claims" : "Search appeals";
    more.shown = LINK_PAGE;
    q?.dispatchEvent(new Event("input"));
  };
  const got = linkDialog({id: "aplPick", title: "Link to an appeal", label: appeals.length ? "Search appeals" : "Search claims", action: "Choose",
    extra: {node, focus: () => appeals.length ? here : fresh},
    draw(qv, name, picked) {
      more.again = () => document.querySelector("dialog.rec-pick-dlg")?.sgRedraw?.();
      const ws = linkWords(qv), now = picked(), list = fresh.checked ? claims : appeals;
      const same = x => !!now && (x.v.claim != null ? now.claim === x.v.claim : linkSame(now, x.v));
      return linkGroups([[fresh.checked ? "New appeal for a claim" : "An appeal already here", list.filter(x => ws.every(w => x._w.includes(w)))]],
        x => linkChoice(name, x.v, same(x), x.k, x.title, x.meta), fresh.checked ? "No claims match." : "No appeals match.", more);
    }});
  return got;
}
