/* Sanguity · What's new since you last looked (#1670, whats-new 2): the Overview's card of what someone else's imports
   brought into this profile since this person last said Done here (server/whats_new.py: GET …/news, read with the
   records, app.js recordsDraw; Done: PUT …/news/seen, their own marker). Each flagged result a row as Labs' Latest says
   it (latest.js ltRow: its value and unit as reported or converted, units.js; ▲ ▼ ◆ with words and its range as
   ranges.js says them); the server's own words where the page has no such result. Nothing new, no card; the demo's
   visitor has no marker, so no card there. Words only from the records: never what a result means.
   Loaded by index.html after prep.js, and by sources.html for Import history's What it brought (newsSaidRow and the
   words only: nothing else here runs there); plain script, all files share one global scope (its names start news / NEWS). */
"use strict";
// an import's records by kind, in import-jobs.js KIND's words and order (inside its IIFE there); a lab draw is counted as
// its results (the server's counts), a workout with the phone's and watch's workouts; any other kind as "other records"
const NEWS_KIND = {visit: ["visit", "visits"], imaging: ["imaging study", "imaging studies"], procedure: ["procedure", "procedures"],
  study: ["report", "reports"], message: ["message", "messages"], appt_msg: ["appointment message", "appointment messages"],
  auto_msg: ["automated message", "automated messages"], letter: ["letter", "letters"], document: ["document", "documents"],
  stay: ["hospital stay", "hospital stays"], med: ["medication", "medications"], rx: ["pharmacy fill", "pharmacy fills"],
  claim: ["claim", "claims"], immunization: ["immunization", "immunizations"]};
const NEWS_NAMED = 3;   // imports named on the first line, the newest; the rest counted
const NEWS_PHONE = 3;   // flagged results shown on a phone till Show all (design §5; app.css #ovNews hides the rest)
const NEWS_FAILED = "Couldn't save that: try again.";
const NEWS_ABOUT = [
  "What's new lists the imports brought into this profile since you last said Done here, by someone else or from elsewhere: an upload, records typed in, a connected source's pull or the command line. Your own imports aren't listed.",
  "Done is yours alone: it marks what's listed as seen for you, on every device, and changes nothing for anyone else. What arrives after it shows here next time.",
  "The results listed are those their own report flags, by its flag or its range, or that a range set for this profile flags where the report gives none, marked “range from settings”. Each value is shown in your units, with what was reported beside a converted one.",
  "These are the flags each report printed or its range gives. Sanguity doesn't say what they mean.",
  "Labs' Latest marks new results with its own New, until you leave it."];
const newsN = (n, [one, many]) => `${n} ${n === 1 ? one : many}`;
/* the first line: "2 imports since Dec 3: Typed in (by Sam, Dec 10), MyChart export (uploaded by Sam, Dec 9)", the newest
   NEWS_NAMED named, newest first; who as the server says it (slice 1's by: an account, a fixed phrase, or null for one
   typed in by an account since removed). day: an epoch second -> its words */
function newsImportsLine(reply, day) {
  const imps = reply.imports || [], n = imps.length + (reply.imports_more || 0);
  const named = imps.slice(0, NEWS_NAMED).map(i => `${i.label} (${i.by == null ? "" : `${i.origin === "upload" ? "uploaded by" : "by"} ${i.by}, `}${day(i.at)})`);
  const rest = n - named.length;
  return `${newsN(n, ["import", "imports"])} since ${day(reply.since.at)}: ${named.join(", ")}${rest ? `, and ${rest} more` : ""}`;
}
/* the second line: what they brought, the days it covers and what's dated ahead ("14 lab results, 2 visits, 1 letter ·
   records from Nov 28 to Dec 9"); "" for nothing. dayOf: a "YYYY-MM-DD" -> its words */
function newsCountsLine(reply, dayOf) {
  const c = reply.counts || {}, k = {...(c.kinds || {})}, parts = [];
  if (c.results) parts.push(newsN(c.results, ["lab result", "lab results"]));
  const workouts = (k.exercise || 0) + (c.workouts || 0);
  delete k.exercise;
  for (const [kind, words] of Object.entries(NEWS_KIND)) if (k[kind]) { parts.push(newsN(k[kind], words)); delete k[kind]; }
  const other = Object.values(k).reduce((a, b) => a + b, 0);
  if (other) parts.push(newsN(other, ["other record", "other records"]));
  if (c.documents) parts.push(newsN(c.documents, ["attached file", "attached files"]));
  if (c.watch_days) parts.push(newsN(c.watch_days, ["day of activity data", "days of activity data"]));
  if (workouts) parts.push(newsN(workouts, ["workout", "workouts"]));
  if (c.readings) parts.push(newsN(c.readings, ["reading taken at home", "readings taken at home"]));
  const r = reply.range, span = r && (r.from === r.to ? `records of ${dayOf(r.from)}` : `records from ${dayOf(r.from)} to ${dayOf(r.to)}`);
  const ahead = reply.dated_ahead ? `${newsN(reply.dated_ahead, ["result", "results"])} dated ahead of today` : null;
  return [parts.join(", "), span, ahead].filter(Boolean).join(" · ");
}
/* the flagged list's heading, as every heading of flagged results says them (ranges.js flaggedCount, #819): flags, the
   listed results' (the server's H, L, A); more, those past the list */
const newsFlag = e => e.words ? "Flagged" : e.flag;   // (#1236: one given in words is flagged on its report, a High one too: it has no range)
const newsFlagHead = (flags, more = 0) => flaggedCount(flags, more);
const newsMoreLine = n => `${n.toLocaleString("en-US")} more ${n === 1 ? "isn't" : "aren't"} listed here.`;
const newsAllWords = (n, all) => all ? `Show the first ${NEWS_PHONE}` : `Show all ${n}`;

/* the links to what's new, each [id, address, words], for the tabs shown: readings taken at home and a phone's or watch's
   days are on Body and activity, not in the timeline; the timeline's link only for what it lists */
function newsLinks(counts, flagged, tabs) {
  const c = counts || {}, body = c.readings || c.watch_days, rest = !body || newsCountsLine({counts: {...c, readings: 0, watch_days: 0}});
  return [flagged && tabs.includes("labs") && ["newsLabs", "#labs-latest", "See them on Labs"],
    rest && tabs.includes("timeline") && ["newsTimeline", "#timeline", "See them on the timeline"],
    body && tabs.includes("health") && ["newsBody", "#health", "See the readings on Body and activity"]].filter(Boolean);
}

let NEWS = null;   // {pid, reply (GET …/news's), done (Done said: no card till the page loads again), all (Show all, on a phone)}
/* GET …/news, beside Latest's own (app.js recordsDraw, after /data has answered: slice 1 reads the records it filled);
   not offline (nothing of it is kept). A failure is no card, and a line in the console with its status only */
async function newsLoad() {
  NEWS = null;
  if (!PROFILE || (typeof OFFLINE !== "undefined" && OFFLINE.on)) return;
  const pid = PROFILE.id;
  try {
    const r = await api(`profiles/${pid}/news`);
    if (!r.ok) return void console.warn("What's new not shown:", r.status);
    const reply = await r.json();
    if (PROFILE?.id === pid) NEWS = {pid, reply, done: false, all: false};
  } catch (e) { console.warn("What's new not shown:", e?.name || "no answer"); }
}
/* a flagged result as the page has it: the lab series (not a watch's) of its name with the result at its time from its
   import (or a copy of it, same.js p.also), flagged on the page too (ranges.js applyRangeOverrides); null for none */
function newsPoint(e) {
  if (e.words) return null;   // (#1236: given in words, said in the server's)
  for (const s of SERIES) if (!s.watch && s.name === e.series)
    for (const p of s.pts) if (p[0] === e.t && (p.imp === e.imp || p.also?.includes(e.imp)) && FLAG_OF(p[4])) return {s, p};
  return null;
}
const newsSep = () => el("span", {class: "vh", text: ", "});
/* a flagged result's row: its name, value and unit, its flag with its word, its range ("ref" said, not shown; none
   "no range on its report"), its day and what was reported beside a converted value */
function newsRowOf(series, shown, val, f, range, when, orig) {
  val.insertBefore(document.createTextNode(" "), val.lastChild);
  return el("li", {class: "ov-row still news-row", "data-lab": series},
    el("span", {class: "n", text: shown}), newsSep(),
    el("span", {class: "v" + (f ? " out" : "")}, val, " ",
      f ? el("span", {class: "st " + f.cls}, el("span", {"aria-hidden": "true", text: f.mark}), " " + f.word) : null), newsSep(),
    el("span", {class: "r"}, ...(range ? [el("span", {class: "vh", text: "ref "}), range] : ["no range on its report"])), newsSep(),
    el("span", {class: "d", text: when}),
    orig ? el("span", {class: "orig"}, newsSep(), "Reported " + orig) : null);
}
/* (whats-new 3) a flagged result in the server's own words (whats_new.flagged: the value and unit as charted, a
   joined series' in its first unit, what was reported beside it; its range as range_words says it): the Overview's
   where the page has no such result, and Import history's on Sources, which hasn't the records. name: a series'
   name -> as shown; day: an epoch ms -> its words */
function newsSaidRow(e, name, day) {
  return newsRowOf(e.series, name(e.series), el("span", {class: "val"}, e.value, el("small", {text: unitSaid(e.unit)})), FLAG_OF(e.flag),
    e.range ? `${e.range}${e.source === "settings" ? ` (${RANGE_FROM_SETTINGS})` : ""} ${unitSaid(e.unit)}` : null, day(dayTs(e.day)), e.reported || "");
}
/* a flagged result's row as Labs' Latest says it (latest.js ltRow): its value and unit (lab-ledger.js labLedgerCells:
   converted where the person's units or a joined series put it, #1540), its flag, its range as refWords says it, its
   day, and what was reported beside a converted one (units.js ucOrig); the server's own words where the page has no
   such result */
function newsRow(e) {
  const got = newsPoint(e);
  if (!got) return newsSaidRow(e, nice, ovShortD);
  const {s, p} = got;
  return newsRowOf(e.series, nice(e.series), labLedgerCells(s, p).val, FLAG_OF(p[4]), refWords(p) ? `${refWords(p)} ${s.unit}` : null, ovShortD(p.ts), ucOrig(s, p));
}
/* the card (overview.js renderOverview: after the headline, which is in the page header, and before the two columns),
   or null: nothing new, Done said, or not read */
function ovNews() {
  const n = NEWS, reply = n?.reply;
  if (!n || n.done || n.pid !== PROFILE?.id || !reply?.imports?.length) return null;
  const flagged = reply.flagged || [], more = reply.flagged_more || 0, rows = flagged.map(newsRow), tabs = shownTabs();
  const settings = flagged.some(e => (newsPoint(e)?.p.rs ?? (e.source === "settings" ? "settings" : "")) === "settings");
  const links = newsLinks(reply.counts, rows.length, tabs).map(([id, href, text]) => el("a", {id, href, text}));
  const counts = newsCountsLine(reply, d => ovShortD(dayTs(d)));
  return el("div", {class: "card ov-card" + (n.all ? " news-all" : ""), id: "ovNews"},
    el("div", {class: "ov-card-h set-hd"}, el("h2", {text: "What's new since you last looked"}),
      el("button", {class: "btn", type: "button", id: "newsDone", text: "Done", "aria-label": "Done: mark what's new as seen", onclick: newsDone})),
    aboutWords(...NEWS_ABOUT),
    el("p", {class: "news-line", id: "newsImports", text: newsImportsLine(reply, t => ovShortD(t * 1000))}),
    counts ? el("p", {class: "news-line", id: "newsCounts", text: counts}) : null,
    ...(rows.length ? [el("h3", {id: "newsFlagsH", tabindex: "-1", text: newsFlagHead(flagged.map(newsFlag), more)}),
      el("ul", {class: "news-flags", id: "newsFlags", "aria-labelledby": "newsFlagsH"}, ...rows),
      rows.length > NEWS_PHONE ? el("button", {class: "btn quiet small", type: "button", id: "newsAll", "aria-controls": "newsFlags",
        "aria-expanded": n.all, text: newsAllWords(rows.length, n.all), onclick: newsAll,
        onblur: ev => { if (!ev.relatedTarget) newsAllGone(ev.currentTarget); }}) : null,
      more ? el("p", {class: "hint", text: newsMoreLine(more)}) : null] : []),
    // (the dot its own, hidden where a phone's links go a line each: none left at a line's end)
    links.length ? el("p", {class: "news-go"}, ...links.flatMap((a, i) => [i ? el("span", {class: "news-dot", "aria-hidden": "true", text: " · "}) : null, a])) : null,
    el("p", {class: "news-msg", id: "newsMsg"}),   // what Done's failure says (Task 5)
    rows.length ? el("p", {class: "hint news-note", text: RANGE_NOTE + (settings ? RANGE_NOTE_SETTINGS : "")}) : null);
}
/* Done: the account's own marker moved to the newest import shown (PUT …/news/seen; api() holds the button while it's on
   its way). Done, the card goes for this page load and focus to the next card's heading, as a removed card's would;
   refused or out of reach, the card stays and says so, focus staying on Done */
async function newsDone() {
  const n = NEWS;
  if (!n?.reply?.imports?.length) return;
  let r = null, j = null;
  try {
    r = await api(`profiles/${n.pid}/news/seen`, {method: "PUT", body: JSON.stringify({import: n.reply.imports[0].id})});
    j = await r.json().catch(() => null);
  } catch (e) {}   // out of reach: said below, as a refusal is
  // (its line read once the answer's in: the Overview drawn again meanwhile, a period picked, has a new one)
  if (!r?.ok) return sayIn(document.getElementById("newsMsg"), typeof j?.detail === "string" ? j.detail : NEWS_FAILED, true);
  n.done = true;
  const card = document.getElementById("ovNews"), had = !!card?.contains(document.activeElement);
  card?.remove();
  const h = had && (document.querySelector("#ovGrid :is(h2, h3)") || document.getElementById("tabTitle"));
  if (h) { h.tabIndex = -1; h.focus({preventScroll: true}); h.scrollIntoView({block: "nearest"}); }
  announce("What's new marked as seen.");
}
/* Show all / Show the first 3 (a phone's: app.css hides the rest), kept for the page's next draw; focus stays on it */
function newsAll(ev) {
  if (!NEWS) return;
  NEWS.all = !NEWS.all;
  document.getElementById("ovNews")?.classList.toggle("news-all", NEWS.all);
  ev.currentTarget.setAttribute("aria-expanded", String(NEWS.all));
  ev.currentTarget.textContent = newsAllWords(document.querySelectorAll("#newsFlags > li").length, NEWS.all);
}
/* wider than a phone, Show all isn't shown: focus on it goes to the list's heading (overview.js OV_PHONE). The browser
   may take focus from it as it's hidden (Chrome: a blur with nowhere to go, the page's body focused) before the width's
   change is told, or tell the change first; either way it lands on the heading. Not on a phone (a redraw, the window
   left) nor where it was taken somewhere */
function newsAllGone(b) {
  const h = document.getElementById("newsFlagsH");
  if (h && b.isConnected && !OV_PHONE.matches && [b, document.body].includes(document.activeElement)) { h.tabIndex = -1; h.focus({preventScroll: true}); }
}
if (typeof OV_PHONE !== "undefined") OV_PHONE.addEventListener("change", () => {   // (not in node)
  const b = document.getElementById("newsAll");
  if (b && document.activeElement === b) newsAllGone(b);
});
