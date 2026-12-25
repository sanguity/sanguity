/* Sanguity · the explanations themselves (#1520), for the pages that say them: the records page's ? popovers (explain.js)
   and Help's What does this word mean? (words.js). Loads the two indexes, holds the fixed words said around an entry, and
   finds a unit's key. Reads no records. Plain script, one global scope. */
"use strict";
let TEST_PAGES = null;   // {pages: [{url, title, site}], codes: {code: n}, names: {name: n}}, or null
let EXPLAIN = null;      // {labs: [{measures, why, credit, reviewed}], codes, names, panels, panelNames, units, terms, places}, or null
let EXPLAIN_P = null;
/* the popover's fixed words, written as JSON: tests/test_explanations.py reads them and lints them as it lints the file */
const EXPLAIN_SAYS = {"measures": "What it measures", "why": "Why it's done", "general": "This is about the test in general, not about any result in these records.", "panelGeneral": "This is about this group of tests in general, not about any result in these records.", "reviewed": "Reviewed by a clinician.", "notReviewed": "Not reviewed by a clinician yet.", "more": "Read more on", "about": "About this test", "worded": "What is this test?", "unit": "Unit:", "shown": "Shown in", "reported": "reported in", "resultsTitle": "About these results", "resultsFoot": "Each range is the report's own, or the range set in Profile, Labs and ranges. A mark is the report's, or comes from comparing the value with that range. Sanguity doesn't judge results."};
/* both read once, side by side; each that fails leaves its own null and isn't asked for again this session (a page
   opened offline keeps the links, which say they need the server, #378). Never rejects */
function explainLoad() {
  const get = path => api(path).then(r => r.ok ? r.json() : null).catch(() => null);
  return EXPLAIN_P = EXPLAIN_P || Promise.all([get("explanations").then(d => { EXPLAIN = d; }), get("lab-test-pages").then(d => { TEST_PAGES = d; })]).then(() => {});
}
/* (#1520 slice 7) a unit's key in the units table: server/importers/common.py unit_for("", u) step for step (_counts,
   _NORM, the seconds rule), for a unit as the page shows it (util-app.js unitSaid; server/explanations.py unit_key says
   a unit the same way before keying it). tests/test_explanations.py PageUnits holds the two alike */
const EXPLAIN_UNIT_COUNTS = [[/(?:x?10(?:[*^e]|\*\*)?3|x?10³|tho(?:u(?:s(?:and)?)?)?)\//g, "k/"], [/(?:x?10(?:[*^e]|\*\*)?6|x?10⁶|mil)\//g, "m/"],
  [/\/(?:c(?:u\.?)?mm|mm(?:\^?3|³))$/, "/ul"], [/^mm\[hg\]$/, "mmhg"]];
const EXPLAIN_UNIT_SPELT = [["gm/dl", "g/dl"], ["x10e3/ul", "k/ul"], ["10*3/ul", "k/ul"], ["x10e6/ul", "m/ul"], ["10*6/ul", "m/ul"],
  ["iu/l", "u/l"], ["ml/min/1.73m2", "ml/min"], ["/100wbc", ""], ["seconds", "sec"], ["secs", "sec"]];
function explainUnitKey(u) {
  let k = String(u ?? "").trim().toLowerCase().replaceAll(" ", "").replace(/[µμ]/g, "u");
  for (const [rx, to] of EXPLAIN_UNIT_COUNTS) k = k.replace(rx, to);
  for (const [a, b] of EXPLAIN_UNIT_SPELT) k = k.replaceAll(a, b);
  return k;
}
