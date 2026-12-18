/* Sanguity · What's new since you last looked (#1670, whats-new 2): the Overview's card of what someone else's imports
   brought into this profile since this person last said Done here (server/whats_new.py: GET …/news, read with the
   records, app.js recordsDraw; Done: PUT …/news/seen, their own marker). Each flagged result a row as Labs' Latest says
   it (latest.js ltRow: its value and unit as reported or converted, units.js; ▲ ▼ ◆ with words and its range as
   ranges.js says them); the server's own words where the page has no such result. Nothing new, no card; the demo's
   visitor has no marker, so no card there. Words only from the records: never what a result means.
   Loaded by index.html after prep.js; plain script, all files share one global scope (its names start news / NEWS). */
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
/* the flagged list's heading, as every heading of flagged results says them (ranges.js flaggedWords, #819): flags, the
   listed results' (the server's H, L, A); more, those past the list */
const newsFlagHead = (flags, more = 0) => { const n = flags.length + more;
  return `${newsN(n, ["result", "results"])} ${flaggedWords(flags, n === 1 ? "its" : "their")}`; };
const newsMoreLine = n => `${n} more ${n === 1 ? "isn't" : "aren't"} listed here.`;
const newsAllWords = (n, all) => all ? `Show the first ${NEWS_PHONE}` : `Show all ${n}`;
