/* Sanguity · the shared lab pieces (#1268): a lab's ledger row's cells and the finding sentences, said and drawn one
   way wherever a lab's latest is shown: the Overview's Key labs, headline and featured trend, Labs' Latest and headline
   (#1297, #1298), a lab draw in the drawer (#1295) and a share link's page (#1314) call them, not copy them.
   Words from the records only: what's flagged against the reports' own ranges, never a judgement of it.
   Loaded by index.html after chartkit.js and before overview.js, and by share.html after units.js (#1314); plain
   script, all files share one global scope. */
"use strict";
/* "1 result", "3 results" */
const nResults = n => `${n} result${n === 1 ? "" : "s"}`;
/* a result with a range to be within: a low, a high, or a flag (a report's own H or L counts as one) */
const labHasRange = p => p[2] != null || p[3] != null || !!p[4];
/* a series' sparkline (chartkit.js ckSpark) in its colour: the labs' blue, a watch's or the scale's --measure; its line
   in that colour too, not the chart kit's grey (the ledger's "trend in period", as the Overview's design draws it) */
const labSpark = (s, pts, {band = true, flags = false} = {}) => {
  const color = s.watch ? "var(--measure)" : "var(--c-lab)", svg = ckSpark(pts, {band, color, cls: "lab-spark", flags});
  svg.querySelector("path:not([class])")?.setAttribute("stroke", color);
  return svg;
};
/* a result's place in its range as a ledger row draws it (chartkit.js ckPosStrip): the tinted band's ends marked by a
   tick each, the dot 12 px in a ring of the card's colour, and a result outside its range its ▲, ▼ or ◆ (abnMark) in
   that ring, never a red dot alone (#60) */
function labPosStrip(p, out) {
  const svg = ckPosStrip(p, {out}), dot = svg.querySelector(".ck-pos-dot");
  if (!dot) return svg;
  const tick = x => el("svg:svg", {x, y: 0, overflow: "visible"}, el("svg:rect", {class: "ck-pos-edge", x: -0.75, y: 5, width: 1.5, height: 10}));
  svg.querySelector(".ck-pos-band").after(tick("25%"), tick("75%"));
  if (out && p[4]) dot.replaceWith(el("svg:svg", {x: dot.getAttribute("cx"), y: 10, overflow: "visible"}, abnMark(0, 0, p[4], 7, "ck-pos-dot out")));
  else dot.setAttribute("r", 6);
  return svg;
}
/* a result's place in its range said for a screen reader, for the strip drawn aria-hidden (#1532): "within its range, 150
   to 400", "above its range, 150 to 400", "below …", "flagged on its report" (as high or low, where it says so of a value its own
   range doesn't put there), "no reference range". The range is the
   result's own (converted with its value where the series was, #1656), a range from settings said so (#752) */
function labRangeWords(p, only = null) {
  const lo = p[2], hi = p[3], edge = String(p[7] || ""),
    range = lo != null && hi != null ? `${lo} to ${hi}` : hi != null ? `${edge.includes("<") ? "under" : "up to"} ${hi}` : lo != null ? `${edge.includes(">") ? "over" : "at least"} ${lo}` : "",
    src = range && p.rs === "settings" ? ` (${RANGE_FROM_SETTINGS})` : "", f = FLAG_OF(p[4]);
  if (only === "figures") return range ? `range ${range}${src}` : "";   // where the status is said beside it already
  const past = f && f.way && FLAG_OF(rangeFlag(p[1], lo, hi, rangeCmp(p[5]), edge))?.way === f.way, reported = f && "flagged on its report" + (f.way ? ` as ${f.way > 0 ? "high" : "low"}` : "");
  if (only === "bare") return past ? `${f.way > 0 ? "above" : "below"} its range` : f ? reported : rangeUnplaced(p) ? "may be in or out of its range" : range ? "within its range" : "no reference range";   // where the range is shown beside it
  if (past) return `${f.way > 0 ? "above" : "below"} its range${range ? ", " + range + src : ""}`;
  if (f) return reported + (range ? ", range " + range + src : "");
  return rangeUnplaced(p) ? `may be in or out of its range, ${range}${src}` : range ? `within its range, ${range}${src}` : "no reference range";
}
/* a series' trend over the results pts (its sparkline, aria-hidden) said for a screen reader (#1532): "trend in the
   period: from 12.1 to 13.4, 6 results" from its first and last figures, "one result in the period" for a lone one.
   six: pts are the 6 months up to the result, not the period shown (Latest, #1737): "trend over the 6 months up to it:
   …", "one result in the 6 months up to it" */
function labTrendWords(pts, six = false) {
  const v = pts.filter(p => Number.isFinite(p[1])), span = six ? "the 6 months up to it" : "the period";
  return v.length > 1 ? `trend ${six ? "over" : "in"} ${span}: from ${fmtNum(v[0][1])} to ${fmtNum(v.at(-1)[1])}, ${nResults(v.length)}`
    : v.length ? `one result in ${span}` : `no figures in ${span}`;
}
/* a change in labChgWords' words as a signed figure, as the ledger's Change column says it: "+0.4", "−15", "±0" */
const labChgSigned = w => w === "no change" ? "\u00b10" : w.replace(/^↑ /, "+").replace(/^↓ /, "\u2212");

/* ---- a ledger row's cells for a lab's result `last` in its series s, against the result before it, prev (null for
   none): -> {pos, posWords, posBare, posFigures, trendWords, val, orig, spark, chg, sure}
   - pos: the result's place in its own range (chartkit.js ckPosStrip), in red when it's outside it; posWords and
     trendWords: what the strip and the sparkline say, in words for a screen reader (labRangeWords, labTrendWords, #1532)
     the trend said over the 6 months up to it where no from is given, as the sparkline draws it (#1737);
   - val: the value as the report gave it ("<5" too), its unit beside it; orig: "Reported 5.2 mmol/L" where it was
     converted (#41), else null;
   - spark: the 6 months up to it (chartkit.js ckSpark), or up to upTo (a time) where given, as a visit summary would
     end at its visit; from (a time) where given, from it instead of 6 months before (a share link's page: every
     result in the link's dates, #1314); flags: each earlier result out of its range marked on it too (ckSpark); its room kept but nothing drawn under three results, ckSpark's fewest for a line (#1103: a lone
     dot in a band says nothing about a trend);
   - chg: the change since prev as ↑ / ↓ or "no change", in the words Latest says it (labChgWords, below, #1201),
     never from a value given as "<5" or ">90" (#718: "<5" then 6 was "↑ 1"): "change not worked out", as the lab
     panel says it (labSure), and sure false; null without prev. Never ▲ / ▼, a result's own flags (#623). signed: the
     same change as a signed figure ("+0.4", "−15", "±0", labChgSigned), the ledger's Change column's; null where chg
     isn't a figure */
function labLedgerCells(s, last, prev, {upTo = null, from = null, flags = false} = {}) {
  const st = statusOf(last), end = upTo ?? last.ts, sure = !prev || labSure(prev) && labSure(last);
  const recent = s.pts.filter(p => p.ts >= (from ?? end - 182 * DAY) && p.ts <= end);
  return {
    pos: labPosStrip(last, !!st && st.cls !== "ok"),
    posWords: labRangeWords(last), posBare: labRangeWords(last, "bare"), posFigures: labRangeWords(last, "figures"), trendWords: labTrendWords(recent, from == null),   // (#1532) for a screen reader, beside the strip and the sparkline, which are aria-hidden
    val: el("span", {class: "val"}, last[5] || fmtNum(last[1]), el("small", {text: s.unit})),
    orig: ucOrig(s, last) ? el("span", {class: "orig", text: "Reported " + ucOrig(s, last)}) : null,
    spark: labSpark(s, recent.filter(p => Number.isFinite(p[1])).length < 3 ? [] : recent, {flags}),
    chg: !prev ? null : sure ? labChgWords(prev, last) : "change not worked\u00a0out", sure,
    signed: prev && sure ? labChgSigned(labChgWords(prev, last)) : null,
  };
}

/* the tests whose latest result up to upTo (a time) is given in words, the last number before it flagged, in any of their
   units. -> [{test, s, p, ts, words}]: the number's series and point (of two at its time, a flagged one), the words and their time */
function flaggedBeforeWords(upTo = Infinity) {
  const by = new Map();
  for (const s of SERIES) if (!s.watch) {
    const t = s.unitAsk?.test ?? s.name, x = by.get(t) || by.set(t, {test: t, s: null, p: null, ts: -Infinity, words: ""}).get(t);   // (its test, as units.js testOf)
    for (const p of s.pts || []) if (p.ts <= upTo && (!x.p || p.ts > x.p.ts || p.ts === x.p.ts && p[4] && !x.p[4])) { x.s = s; x.p = p; }
    for (const w of s.txt || []) { const ts = zParse(String(w[0])); if (ts <= upTo && ts > x.ts) { x.ts = ts; x.words = String(w[1] ?? ""); } }
  }
  return [...by.values()].filter(x => x.p && x.p[4] && x.ts > x.p.ts);
}
const flaggedBeforeSaid = (xs, how) => flaggedBefore(xs.map(({s, p}) => [nice(s.name), flaggedNumber(p[5] || fmtNum(p[1]), s.unit, p[4], p.crit), fmtD(p.ts)]), how);

/* ---- a draw's finding (the Overview's headline, in the page header: #tabHead, #1270): how many of the results from
   the draw at time `draw` are outside their reference range, or that none is. Every result of the two days up to it is
   counted, not only each lab's last, and each day they're from is named ("the Nov 20 and Nov 21 draws"). upTo (a
   time): the results up to it, for a period that ends before today's (Labs' headline, #1298: the latest draw in the period shown, said as it was then). year: the draw's date said with
   its year, for a period in a past year (#1298). -> the sentence, without its full stop; null with no draw or nothing
   from it.
   flags, where a draw's results are known (the drawer's lab day or result, drawer.js resultFinding, #1295: a draw of
   any day, not only the latest): each result's flag, "" for none; its ▲ and ▼ outside their range, a ◆ flagged on its
   report and said so (#819). of: what they're from, in words ("this panel"), for "the Apr 20 draw" (its year said
   where it isn't this year's: the drawer opens a draw of any year). ranged: with flags, whether each result had a
   range to be within (labHasRange), so results with none are said as such, as labFinding says them; unplaced: whether
   each is a bound its range can't place (ranges.js rangeUnplaced). Without flags (the
   Overview's and Labs' headlines), each result is counted the same way: its ▲ and ▼ outside, a ◆ flagged on its
   report and said so in the drawer's words (#1955: a ◆ was counted outside its range) */
function drawFinding(draw, {flags = null, of = null, ranged = null, unplaced = [], upTo = null, year = false} = {}) {
  if (flags) {
    const n = flags.length, out = flags.filter(flagOut).length, dia = flags.filter(flagSaysNeither).length;
    if (!n) return null;
    const bare = ranged ? ranged.filter(r => !r).length : 0, thisYear = zdate(draw).getFullYear() === zdate(Date.now()).getFullYear();
    const from = of || `the ${thisYear ? fmtD(draw).replace(/, \d{4}$/, "") : fmtD(draw)} draw`;
    if (RANGES_LOST && !out) return rangesUnsaid(`anything from ${from}`) + drawFlaggedWords(dia);
    if (bare === n && !dia) return `${nResults(n)} from ${from}, none with a reference range`;
    return (out ? `${n === 1 ? "The one result" : `${out} of ${nResults(n)}`} from ${from} ${out === 1 ? "is" : "are"} outside ${out === 1 ? "its" : "their"} reference range`
      : `Nothing from ${from} is outside its reference range`) + drawFlaggedWords(dia)
      + (RANGES_LOST ? RANGES_MORE : noRangeWords(bare, n, n === 1 ? " result" : " results")) + unplacedWords(unplaced.filter(Boolean).length);
  }
  const labs = SERIES.filter(s => !s.watch), its = t => t >= draw - 2 * DAY && (upTo == null || t <= upTo);
  const drawn = draw ? labs.flatMap(s => s.pts.filter(p => its(p.ts))) : [];
  if (!drawn.length) return null;
  // (#1236) a result of the draw given in words ("Detected") that its own report flags: flagged, a High one too, as it
  // has no range to be outside of
  const inWords = is => labs.filter(s => (s.txt || []).some(p => is(p) && its(zParse(p[0]))));
  const before = flaggedBeforeSaid(flaggedBeforeWords(upTo ?? Infinity).filter(x => its(x.ts) && !its(x.p.ts)));   // (one of these days is counted)
  const words = inWords(p => p.flag).length, others = inWords(p => p.other), unsure = expectedFirst(inWords(p => p.unknown), s => others.includes(s)).map(s => nice(s.name));   // (unsure: whether their report flags them can't be told)
  const fl = drawn.map(p => p[4]), out = fl.filter(flagOut).length, dia = fl.filter(flagSaysNeither).length + words;
  const on = new Map([draw, ...drawn.map(p => p.ts), ...labs.flatMap(s => (s.txt || []).map(p => zParse(p[0])).filter(its))].sort((a, b) => a - b).map(t => [isoDay(t), t]));
  const days = [...on.values()].map(t => year ? fmtD(t) : fmtD(t).replace(/, \d{4}$/, "")), bare = drawn.filter(p => !labHasRange(p)).length;
  const from = `the ${days.length > 1 ? days.slice(0, -1).join(", ") + " and " : ""}${days.at(-1)} draw${days.length > 1 ? "s" : ""}`;
  const num = labs.some(s => (s.txt || []).some(p => its(zParse(p[0])))) ? " given in numbers" : "";   // (its results in words aren't in the count)
  if (RANGES_LOST && !out) return rangesUnsaid(`anything from ${from}`) + drawFlaggedWords(dia) + before;
  if (bare === drawn.length && !dia) return `${nResults(bare)}${num} from ${from}, none with a reference range${before}` + (unsure.length ? `; ${wordsNotJudged(unsure)}` : "");
  return (out ? `${drawn.length === 1 ? "The one result" : `${out} of ${drawn.length} results`}${num} from ${from} ${out === 1 ? "is" : "are"} outside ${out === 1 ? "its" : "their"} reference range`
    : `${unsure.length ? NONE_IN_NUMBERS : "Nothing"} from ${from} is outside its reference range`) + drawFlaggedWords(dia) + (RANGES_LOST ? "" : noRangeWords(bare, drawn.length, (drawn.length === 1 ? " result" : " results") + num))
    + unplacedWords(drawn.filter(rangeUnplaced).length) + before
    + (unsure.length ? `; ${wordsNotJudged(unsure)}` : "") + (RANGES_LOST ? RANGES_MORE : "");
}
/* a draw's results flagged on their report alone (◆, a flag that says neither way, #819), said after what's outside its
   range by drawFinding, with flags or without: "; 1 is flagged on its report", "; 2 are flagged on their report"; ""
   for none */
const drawFlaggedWords = dia => dia ? `; ${dia} ${dia === 1 ? "is" : "are"} flagged on ${dia === 1 ? "its" : "their"} report` : "";

/* ---- how many of n labs are flagged in what a view shows (Labs' views' hints, #1298): out of them outside their
   reference range (▲ ▼), odd flagged by their report alone (◆, a flag that says neither way, counted with them and said
   so). when(k): where, for k labs ("at its latest result" for one, or none of them, "at their latest results" for more).
   "3 of 12 labs are outside their reference range at their latest results", "None of the 12 labs is outside its
   reference range at its latest result". other (#1268, Key labs' count of those its list leaves out): the flagged ones
   alone, "2 other labs are outside their reference range at their latest results".
   bare: how many of the n came with no range to be outside of, unplaced: how many are a bound theirs can't place, said too.
   before: the labs flagged before a latest result in words, as flaggedBeforeSaid says them.
   -> the sentence, without its full stop; null for no labs */
function labsOutWords(n, out, odd, when, other = false, unsure = [], bare = 0, unplaced = 0, before = "") {   // unsure (#1236): the labs whose latest is in words that can't be told flagged or not
  if (!n) return null;
  const k = out + odd, its = k === 1 ? "its" : "their";
  if (RANGES_LOST && !k) return rangesUnsaid(n === 1 ? "the one lab" : `any of the ${n.toLocaleString("en-US")} labs`) + before;
  const more = (bare < n && !RANGES_LOST ? noRangeWords(bare, n) : "") + unplacedWords(unplaced) + before + (unsure.length ? `; ${wordsNotJudged(unsure)}` : "") + (RANGES_LOST && (other || n > k) ? RANGES_MORE : "");
  if (!k && bare === n) return `${n === 1 ? "The one lab has no" : `None of the ${n.toLocaleString("en-US")} labs has a`} reference range ${when(0)}${more}`;
  if (!k && unsure.length) return `${NONE_IN_NUMBERS} is outside its reference range ${when(0)}${more}`;
  if (!k) return `${n === 1 ? "The one lab isn't" : `None of the ${n.toLocaleString("en-US")} labs is`} outside its reference range ${when(0)}${more}`;
  const who = other ? `${k.toLocaleString("en-US")} other lab${k === 1 ? " is" : "s are"}`
    : n === 1 ? "The one lab is" : `${k.toLocaleString("en-US")} of ${n.toLocaleString("en-US")} labs ${k === 1 ? "is" : "are"}`;
  return `${who} outside ${its} reference range${odd ? ` or flagged by ${its} report` : ""} ${when(k)}${more}`;
}

/* ---- a lab's finding over its results pts (the Overview's featured trend, #ovFeatured): its latest outside its range;
   else since when it's been in it, after how many outside it in pts; else in it throughout. "Within" only for results
   that have a range to be within (labHasRange), so results with none are said as such; with the person's own ranges not
   loaded (RANGES_LOST), one with none may have theirs: not said of the latest. Its latest result given in
   words after them, before upTo (a time), is said as its latest, a flagged number before it as what it was. -> the
   sentence, without its full stop */
function labFinding(s, pts, upTo = Infinity) {
  const flagged = pts.filter(p => p[4]), last = s.pts.at(-1), lastOut = flagged.at(-1), back = lastOut && pts.find(p => p.ts > lastOut.ts);
  const after = pts.filter(p => !lastOut || p.ts > lastOut.ts), bare = after.filter(p => !labHasRange(p)).length, vague = after.filter(rangeUnplaced).length, name = nice(s.name);
  const words = SERIES.filter(x => !x.watch && testOf(x) === testOf(s)).flatMap(x => x.txt || []).map(p => [zParse(p[0]), p[1]])
    .filter(([t]) => t > last.ts && t < upTo).sort((a, b) => a[0] - b[0]).at(-1);
  if (words) return (last[4] ? `${name} was ${FLAG_OF(last[4]).word} at ${last[5] || fmtNum(last[1])} ${s.unit} on ${fmtD(last.ts)}` : `${name}: ${nResults(pts.length)} given in numbers in this period`)
    + `; its latest result, on ${fmtD(words[0])}, is given in words: “${words[1]}”`;
  if (RANGES_LOST && !last[4] && !labHasRange(last)) return rangesUnsaid(`${name} at its latest result`);
  return last[4] ? `${name} is ${FLAG_OF(last[4]).word} at ${last[5] || fmtNum(last[1])} ${s.unit}, as of ${fmtD(last.ts)}`
    : !pts.some(labHasRange) ? `${name}: ${nResults(pts.length)} in this period, none with a reference range`
    : bare ? `${name}: ${bare} of the ${nResults(after.length)} ${lastOut ? "since its last one outside its reference range" : "in this period"} came with no reference range${RANGES_LOST ? "; your own ranges couldn't be loaded" : ""}`
    : vague ? `${name}: ${vague} of the ${nResults(after.length)} ${lastOut ? "since its last one outside its reference range" : "in this period"} may be in or out of ${vague === 1 ? "its" : "their"} range, given only as above or below a number`
    : back ? `${name} has been within its reference range since ${zdate(back.ts).toLocaleDateString(undefined, {month: "long", year: "numeric"})}, after ${flagged.length} result${flagged.length === 1 ? "" : "s"} outside it in this period${RANGES_LOST && !pts.every(labHasRange) ? RANGES_MORE : ""}`
    : pts.length === 1 ? `${name} was within its reference range at its one result in this period, on ${fmtD(pts[0].ts)}`
    : `${name} stayed within its reference range over this period`;
}
/* the decimals a result is printed with, so a median or a change is said to the same places ("14.8", "0.91", "4,5"), by
   the page's one reader of a value (ranges.js valueRead, #888: its own pattern read "4,5" with none, so "4,5" to "4,9" was
   "+0"); its number's where what's printed isn't one */
const labDec = p => (valueRead(String(p[5] ?? "")) || numberRead(p[1]))?.dec || 0;
/* a lab's change from result a to result b, as every view says it (Labs > Latest, the lab panel, the Overview's key-lab
   tiles): its amount to the places either result is printed with (labDec), so 0.018 to 0.021 is "0.003" (#1201: the
   tile rounded it to fmtNum's 2 places, "no change"), and in words ("↑ 0.003", "no change": util-app.js chgWords) */
const labChgAmt = (a, b) => Math.abs(b[1] - a[1]).toFixed(Math.max(labDec(a), labDec(b)));
const labChgWords = (a, b) => chgWords(b[1] - a[1], labChgAmt(a, b));
/* a result given as the value measured, not as a bound ("<0.5", ">90", ranges.js rangeCmp): a change is worked out only
   between two such, here and on the Overview's tiles (#718), and Compare's medians are of these (#752) */
const labSure = p => !rangeCmp(p[5]);
