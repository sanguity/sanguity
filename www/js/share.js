/* Sanguity · a share link's page (#47): the part of a profile its owner chose to show, read-only, for someone
   without an account (server/share_links.py).

   The token is in the link's address after the #, which the browser never sends to any server: it's posted to
   api/share/view in the request body. Once read it goes from the address (#1555: a printed page's header or footer
   has the address, so each sheet carried a working link), kept for the page's own requests and, for a reload, in its
   history entry (history.state). The browser's own history and address suggestions still hold the address first
   opened, token and all: taking it out of the address can't reach those. The answer holds only what the link shows;
   nothing here can change anything, sign anyone in or reach any other page's data. No cookie is used or set. What this
   browser keeps: the light or dark choice, if one is made here (ht-theme), and nothing else of the app: the page
   doesn't load pwa.js, so no service worker (#1590); in a browser the app isn't used in, one an earlier version
   registered here goes, with its copy of the app's files.
   Dates are shown in this browser's own format (dates.js, without anyone's settings), on the days they were for the
   link's maker; a time says its offset from UTC where the server knows it (#1671).
   For a clinician (#289): a bar of the sections that stays in view, lab results as one table of the latest ones that
   open their histories, labs by the names the profile gives them, and Print (app.css's print rules: the records, not the controls).
   Ten years of records (#491): a long table shows its latest rows, with Show all, which asks the server for the rest (#498). */
"use strict";
const SH_KIND = {visit: "Visit", stay: "Hospital stay", procedure: "Procedure", imaging: "Imaging", study: "Report / study",
  note: "Note", symptom: "Symptom", side_effect: "Side effect", mood: "Mood"};
const shDay = t => t ? fmtD(zParse(String(t).slice(0, 10))) : "";
const SH_INS = {kind: {medical: "Medical", dental: "Dental", vision: "Vision", pharmacy: "Pharmacy"}, order: {primary: "primary", secondary: "secondary"},   // (#1168, as insurance.js says them)
  relation: {self: "Self", spouse: "Spouse or partner", child: "Child", other: "Other"}};
const shWhen = (t, offset = "") => !t ? "" : /T\d\d:\d\d/.test(t) ? fmtDT(zParse(String(t).slice(0, 19))) + (offset ? " " + offset : "") : shDay(t);   // (offset: "UTC−8", #1671)
const DAY = 864e5;   // (core.js's, which this page doesn't load: the kit's time axis counts in it, #302)
const shUsd = v => v == null ? "" : v.toLocaleString("en-US", {style: "currency", currency: "USD"});   // "$22.06", as the app writes it (#543)

$("#theme").onclick = () => {
  const dark = document.documentElement.dataset.theme ? document.documentElement.dataset.theme === "dark" : matchMedia("(prefers-color-scheme: dark)").matches;
  try { localStorage.setItem("ht-theme", dark ? "light" : "dark"); } catch (e) {}
  applyTheme();
};

/* a table that scrolls sideways inside its card on a narrow screen, never the page. printed: a head row naming it, over
   its column names, shown only in print, where each page the table spans repeats its head (#491: a history's pages
   each name its test) */
function shTable(heads, rows, empty, cls = "", name = "", printed = "") {   // cls "measures": stays a table on a phone (#225); else a cell a line where it doesn't fit (.share-cq, #514)
  if (!rows.length) return el("p", {class: "muted", text: empty});
  return scrollBox({class: cls === "measures" ? "share-scroll" : "share-scroll share-cq", "aria-label": name || heads.filter(Boolean).join(", ")}, el("table", {class: ("tbl " + cls).trim()},
    el("thead", {}, printed ? el("tr", {class: "share-printed"}, el("th", {colspan: heads.length, text: printed})) : null,
      el("tr", {}, ...heads.map(h => el("th", {text: h})))),
    el("tbody", {}, ...rows.map(shRow))));
}
// a date kept whole and a time with its AM or PM (keepDates, #509: "10:30 / AM" in Visits; #514: a history's dates wrap)
const shRow = r => el("tr", {}, ...r.map(c => el("td", {}, c && c.nodeType ? c : keepDates(c == null ? "" : String(c)))));
/* a long table, newest first (#491: ten years are 2,000 claims, and 1,000 readings of a home measure). The server sends
   a long section's latest rows and how many it has (#498, SH_CUT: share_links.py FIRST and MANY), said here, with Show
   all, which asks it for the rest (a view logged like the page's), puts them in and gives the first of them focus.
   id: the section; more(): its rows in full, as cells; total: how many there are, when even those are only the
   latest (a measure's block, measures.LINK_MOST) */
let SH_CUT = {};
function shLong(heads, rows, empty, cls, noun, id, more, total = rows.length) {
  const box = shTable(heads, rows, empty, cls), whole = SH_CUT[id] || 0;
  total = Math.max(total, whole);
  const n = k => k.toLocaleString("en-US"), said = k => total > k ? `The latest ${n(k)} of ${n(total)}${noun ? " " + noun : ""}.` : "";
  if (!whole) return total > rows.length ? el("div", {}, box, el("p", {class: "hint", text: said(rows.length)})) : box;
  // #501: the note a live region the button is described by, saying it's loading and why it failed; the button
  // aria-disabled while it loads, not disabled, so focus stays on it; the new rows take focus only if it's still there
  const note = el("p", {class: "hint", role: "status", id: "shMore-" + id, text: said(rows.length)});
  const label = total > whole ? `Show the latest ${n(whole)}` : `Show all ${n(whole)}`;
  const all = el("button", {class: "btn small", type: "button", text: label, "aria-describedby": note.id,
    onclick: async () => {
      if (all.getAttribute("aria-disabled")) return;
      all.setAttribute("aria-disabled", "true");
      all.textContent = note.textContent = "Loading…";
      let got;
      try { got = (await more()).map(shRow); }
      catch (e) {
        note.textContent = e.status === 429 ? "This link has been opened many times in a short while. Try again in a few minutes."
          : "The rest couldn't be loaded. Try again, or reload the page.";
        all.removeAttribute("aria-disabled");
        all.textContent = label;
        return;
      }
      const here = document.activeElement === all, head = tools.closest("section")?.querySelector("h2")?.textContent;
      box.querySelector("tbody").replaceChildren(...got);
      note.textContent = said(got.length);
      (note.textContent ? all : tools).remove();
      // #505: every row in, and focus moved on: said in the page's live line, which stays (the note went with the button)
      if (!here && !note.textContent) announce(`${head ? head + ": " : ""}all ${n(got.length)} ${noun || "rows"} shown.`);
      if (!here) return;
      const first = got[rows.length] || got[0];
      first.tabIndex = -1;
      first.focus();
    }});
  const tools = el("div", {class: "share-tools share-more"}, note, all);
  return el("div", {}, box, tools);
}
/* a long section in full, for its Show all (#498): asked for by the token, like the view */
async function shWhole(id) {
  const r = await fetch("api/share/view", {method: "POST", cache: "no-store", credentials: "omit",
    headers: {"X-Sanguity": "1", "Content-Type": "application/json"}, body: JSON.stringify({token: SH_TOKEN, section: id})});
  if (!r.ok) throw Object.assign(new Error(r.status), {status: r.status});
  return (await r.json())[id];
}

/* a long section's table (#498): its rows as cells, now and once Show all has the rest. cls: its table's (shTable) */
const shList = (id, heads, cells, empty, noun, cls = "") => list => shLong(heads, list.map(cells), empty, cls, noun, id,
  async () => (await shWhole(id)).map(cells));
/* a visit's or an appointment's date (#1314): its words, and the Overview's date badge (its day and its month and
   year, and its time) that a phone's compact row shows in their place (app.css .share-dated), drawn for the eye only:
   the words stay for a screen reader, and are what's shown on a wider screen and printed. A stay's badge is its first
   day, "to Jun 29" under it; its words its first and last days. One that ended the day it began says that day once */
function shDated(t, end, offset = "") {
  const last = end && String(end).slice(0, 10) !== String(t).slice(0, 10) ? end : null;
  const z = zdate(zParse(String(t).slice(0, 10))), time = !end && /T\d\d:\d\d/.test(t) ? fmtTime(zParse(String(t).slice(0, 19))) + (offset ? " " + offset : "") : "";
  return el("span", {class: "share-date"}, el("span", {class: "share-badge", "aria-hidden": "true"}, ...dayBadge(z, z.toLocaleDateString(undefined, {month: "short", year: "numeric"})),
    time || last ? el("small", {text: time || "to " + zdate(zParse(String(last).slice(0, 10))).toLocaleDateString(undefined, {month: "short", day: "numeric"})}) : null),
    el("span", {class: "share-said"}, ...keepDates(last ? `${shDay(t)} – ${shDay(last)}` : end ? shDay(t) : shWhen(t, offset))));
}
// a stay's kind before its title, unless the title starts with it (#514: "Hospital stay: Hospital stay · Northfield…")
const shKindOf = v => { const k = v.kind !== "visit" && SH_KIND[v.kind]; return k && !String(v.title || "").toLowerCase().startsWith(k.toLowerCase()) ? k + ": " : ""; };
/* over Medications on a link with a last day: each is as it was then, so "Active" isn't read as now. Said on every such
   link, whether or not anything changed since */
const shAsOn = (id, to) => id === "medications" && to ? el("p", {class: "hint"}, keepDates(`As on ${shDay(to)}, with any change typed in since`)) : null;
const SH_DRAW = {
  visits: shList("visits", ["Date", "What", "Details"], v => [shDated(v.t, v.end, v.offset), shKindOf(v) + v.title, v.sub],
    "No visits or stays in this period.", "visits and stays", "share-dated"),
  procedures: shList("procedures", ["Date", "Kind", "Title"], v => [shDay(v.t), SH_KIND[v.kind] || "", v.title], "None in this period.", "records"),
  // (more than one strength listed as current: the day each one's record is from, and a sentence saying so, the server's;
  // one started again after a stop: the days it wasn't taken, beside its first)
  medications: list => (t => list.some(m => m.note) ? el("div", {}, t, el("p", {class: "muted", text: [...new Set(list.map(m => m.note).filter(Boolean))].join(" ")})) : t)(
    shTable(["Medication", "Instructions", "From", "Until"], list.map(m => [m.name + (m.strength ? ` ${m.strength}` : "") + (m.status ? ` (${m.status})` : "") + (m.listed ? ` (listed ${shDay(m.listed)})` : ""),
      m.instructions, shDay(m.since) + (m.gaps || []).map(g => `; ${g.stopped ? `stopped ${shDay(g.stopped)}, ` : ""}${g.again > isoDay(Date.now()) ? "starts" : "started"} again ${shDay(g.again)}`).join(""), m.until ? shDay(m.until) : "—"]), "No medications in this period.")),
  results: list => shResults(list),
  appointments: list => shTable(["When", "What", "With", "Where"], list.map(a => [shDated(a.t, null, a.offset), a.title, a.who, a.where]), "No upcoming appointments.", "share-dated"),
  journal: list => list.length ? el("div", {}, ...list.map(j => el("div", {class: "share-entry"},
    el("div", {}, el("b", {text: (SH_KIND[j.kind] || "Note") + (j.title ? `: ${j.title}` : "")}),
      // the medication an entry is linked to (#518), whole on the next line if it doesn't fit (#523: "Allopurinol 300 / mg tablet")
      j.med ? " · " : null, j.med ? el("span", {class: "share-med", text: j.med}) : null,
      j.severity ? el("span", {class: "tag", text: `severity ${j.severity}`}) : null,
      j.kind === "mood" ? el("span", {class: "tag", text: [j.mood != null && `mood ${j.mood}/10`, j.energy != null && `energy ${j.energy}/10`].filter(Boolean).join(", ")}) : null,
      el("span", {class: "muted"}, " ", keepDates(shWhen(j.t, j.offset)))),
    j.where?.length || j.group ? el("p", {class: "muted", text: [j.where?.length && "Where: " + j.where.join(", "), j.group && `Logged with “${j.group}”`].filter(Boolean).join(" · ")}) : null,   // #161
    j.note ? el("p", {class: "share-note", text: j.note}) : null,
    j.photos?.length ? el("div", {class: "share-pics"}, ...j.photos.map((p, i) => shPhoto(p, `Photo ${i + 1} of ${j.photos.length} for ${j.title || "this entry"}`))) : null)))
    : el("p", {class: "muted", text: "No journal entries in this period."}),
  about: a => el("div", {}, el("dl", {class: "share-about"},   // #194: only when the link's owner ticked it
    el("dt", {text: "Birth date"}), el("dd", {text: a.birthDate ? shDay(a.birthDate) : "Not given"}),
    el("dt", {text: "Sex used for reference ranges"}), el("dd", {text: a.sex || "Not given"})),
    shTable(["Date", "Height"], (a.heights || []).map(h => [shDay(h.date), h.text]), "No heights written down in this period.")),
  // insurance cards (#1137), only when the link's owner ticked them: each plan's numbers and what else its card says
  // (#1168: its type, policyholder, dates, pharmacy numbers, payer ID, website), then its card's photos, as cropped
  insurance: list => list.length ? el("div", {}, ...list.map(c => el("div", {class: "share-entry"},
    el("div", {}, el("b", {text: c.name})),
    el("dl", {class: "share-about"}, ...[["Plan type", [SH_INS.kind[c.kind], SH_INS.order[c.order]].filter(Boolean).join(", ")],
      ["Member ID", c.member], ["Group number", c.group],
      ["Policyholder", c.holder && c.holder + (c.relation ? ` (${SH_INS.relation[c.relation]})` : "")],
      ["Dates", [c.start && `from ${shDay(c.start)}`, c.end && `to ${shDay(c.end)}`].filter(Boolean).join(" ").replace(/^./, m => m.toUpperCase())],
      ["RxBIN", c.rxbin], ["RxPCN", c.rxpcn], ["RxGroup", c.rxgroup], ["Payer ID", c.payer], ["Website", c.website],
      ...c.phones.map(p => [p.label || "Phone", p.number])]
      .filter(([, v]) => v).flatMap(([k, v]) => [el("dt", {text: k}), el("dd", {text: v})])),
    c.front || c.back ? el("div", {class: "share-pics"}, ...["front", "back"].filter(s => c[s]).map(s =>
      shPhoto({alt: `${s === "front" ? "Front" : "Back"} of the card for ${c.name}`}, "", {card: c.id, side: s}))) : null)))
    : el("p", {class: "muted", text: "No insurance plans."}),
  costs: shList("costs", ["Date", "Service", "Provider", "Billed", "Paid by insurance", "Your share"],
    c => [shDay(c.t), c.title, c.provider, shUsd(c.billed), shUsd(c.paid), shUsd(c.owe)], "No claims in this period.", "claims"),
};

/* Lab results (#289): one Latest results table, a row per test (by the profile's name for it, under its panel, labGroups
   in util.js). Each row a lab's ledger row, as the Overview's Key labs draws it (lab-ledger.js labLedgerCells, #1314):
   its name with the range printed on its latest result's report under it, that result with its unit, flag and date,
   its place in that range (chartkit.js ckPosStrip), a sparkline of the results in the link's dates in the labs' blue,
   and how many there are. Still a table, for a screen reader and for print. A test's name opens its history under it:
   a chart of them (#302) over a table, newest first;
   Open every history opens them all (to print them). A flag is said in words beside ▲/▼, never in red alone. */
const shFlag = (f, crit = false) => f ? el("span", {class: "share-flag", text: flagWord(f) + (crit ? `, ${CRITICAL_SAID}` : "")}) : "";   // (ranges.js, #845)
/* a test's results, newest first as the server sends them, as the kit's points, oldest first, each with its value as
   its report gives it ("<5" too) where a lab's point keeps it (p[5], lab-ledger.js) */
const shPts = pts => pts.map(p => Object.assign(ckPt(zParse(String(p.t).slice(0, 19)), p.v, p.lo, p.hi, p.flag, p.edge), {p, 5: p.value || String(p.v ?? "")},
  p.reported ? {orig: {v: p.reported, own: true}} : {})).reverse();   // (#1540: what was reported, which units.js ucOrig says)
/* its chart above its history's table (chartkit.js ckSolo, #302), of two numbers or more: from what the link sends
   (each result's value, range and flag; nothing more is asked for), drawn as the history's opened. Printed, it's
   beside its table's first rows, drawn 320 wide (app.css): over them, the history's start was too tall to break, and
   left pages a third empty (#501, #505) */
function shChart(s) {
  // up to today: one dated ahead would be where the line ends. How many aren't drawn is said; the table has them, marked
  const ahead = s.results.filter(p => p.ahead).length, note = ahead ? `${ahead.toLocaleString("en-US")} result${ahead === 1 ? "" : "s"} dated ahead of today ${ahead === 1 ? "isn't" : "aren't"} drawn.` : "";
  const pts = shPts(s.results.filter(p => !p.ahead)).filter(q => Number.isFinite(q[1]));
  if (pts.length < 2) return null;
  const out = pts.filter(q => q[4]).map(q => q[4]);   // (#819: an "A" inside its range was counted "outside the range")
  return el("div", {class: "share-chart"}, ckSolo(pts, {unit: s.unit, print: {w: 320, h: 80},
    label: `${s.label}: a chart of ${pts.length} results, ${shDay(pts[0].p.t)} to ${shDay(pts.at(-1).p.t)}${out.length ? `, ${out.length} ${flaggedWords(out)}` : ""}. ${note ? note + " " : ""}The table under it lists each.`,
    say: q => `${shWhen(q.p.t, q.p.offset)}: ${q.p.value}${s.unit ? " " + s.unit : ""}${q[4] ? " " + flagWord(q[4]) : ""}`}),
    note ? el("p", {class: "hint", text: note}) : null);
}
/* a date, marked where the result is dated ahead of today (the server's "ahead") */
const shAhead = (p, when) => p.ahead ? el("span", {}, ...keepDates(when), " ", el("small", {class: "muted", text: "dated ahead of today"})) : when;
let SH_HIST = 0;
/* Lab results (#289): Latest results' table of the tests with numbers, then the results given in words (#1236:
   "Negative", "No growth"; a profile of those alone said "No lab results in this period"), a row each: test, date, words */
function shResults(list) {
  const nums = list.filter(s => s.results.length), words = list.filter(s => (s.texts || []).length);
  if (!nums.length && !words.length) return el("p", {class: "muted", text: "No lab results in this period."});
  const box = nums.length ? shLatest(nums) : el("div");   // (Latest results' own box, as it was: its print's page breaks are its, #501)
  if (!words.length) return box;
  const n = words.reduce((a, s) => a + s.texts.length, 0);
  box.append(el("p", {class: "share-count", text: `${n.toLocaleString("en-US")} result${n === 1 ? "" : "s"} given in words, in ${words.length.toLocaleString("en-US")} test${words.length === 1 ? "" : "s"}.`}),
    shTable(["Test", "Date", "Result"], words.flatMap(s => s.texts.map(w => [s.label, shAhead(w, shDay(w.t)), w.flag ? el("span", {}, w.value, " ", shFlag(w.flag)) : w.value])), "", "", "Results given in words"));
  return box;
}
function shLatest(list) {
  const groups = labGroups(list, list), heads = ["Test", "Latest", "Place in its range", "Trend", "Results"], hists = [];
  const n = list.reduce((a, s) => a + s.results.length, 0);
  const row = s => {
    // its latest is its newest up to today: one dated ahead (a year typed wrong) is counted beside it, and marked in the
    // history; all of them ahead, the newest, marked
    const past = s.results.filter(p => !p.ahead), shown = past.length ? past : s.results, ahead = s.results.length - past.length;
    const last = shown[0], id = "shareHist" + ++SH_HIST, days = new Set(s.results.map(p => String(p.t).slice(0, 10)));
    const open = el("button", {class: "cell-btn share-open", type: "button", "aria-expanded": false, "aria-controls": id,
      onclick: () => { shOpen(open, hist, open.getAttribute("aria-expanded") !== "true"); follow(); }}, icon("chevron-down"), s.label);
    const hist = el("tr", {class: "share-hist", id, hidden: ""}, el("td", {colspan: heads.length},
      // its reports' name only where the owner renamed it (#1335: the server's "renamed"); Sanguity's name for a lab
      // isn't a rename, and its series' name is often not what a report printed ("Automated Abs Neutrophil Cnt")
      s.renamed ? el("p", {class: "hint", text: `Named “${s.name}” on its reports.`}) : null, shChart(s),
      // a result's flag beside its value, under it where there's no room (#523: at 320 px "◆ Abnormal" in a column of
      // its own put the history 23 px past its box)
      shTable(["Date", "Result", "Reference range"], s.results.map(p => [shAhead(p, days.size < s.results.length ? shWhen(p.t, p.offset) : shDay(p.t)),
        el("span", {}, ...(p.flag ? [p.value + " ", shFlag(p.flag, p.critical)] : [p.value]),   // (#1540: what was reported, beside it)
          p.reported ? el("small", {class: "muted", text: ` (reported ${p.reported})`}) : null), p.range]), "", "measures", `${s.label}: every result`,
        `${s.label}${unitAfter(s.label, s.unit)}: every result`)));   // (#1695: its unit once)
    hists.push([open, hist]);
    // its latest where that's given in words after its numbers: in the value's place, with no place in a range
    const said = (s.texts || []).find(w => !w.ahead && zParse(String(w.t).slice(0, 19)) > (past.length ? zParse(String(past[0].t).slice(0, 19)) : -Infinity)), now = said || last;
    // its ledger row's cells (lab-ledger.js, #1314): no change worked out (a clinician reads the history), the
    // sparkline from the link's first result, not 6 months
    const pts = shPts(shown), c = labLedgerCells({unit: s.unit, pts}, pts.at(-1), null, {from: pts[0].ts});
    if (said) c.val = el("span", {class: "val in-words", text: said.value});
    const was = said && past[0]?.flag ? past[0] : null;   // the number before its words, flagged: said under them
    c.val.classList.add("share-v");
    c.val.querySelector("small")?.before(" ");   // "25 U/L" read with its space
    c.spark.classList.add("share-spark");
    return [el("tr", {class: now.flag ? "out" : null},
      el("th", {scope: "row"}, open, last.range && !said ? el("span", {class: "share-range", text: `Range ${last.range}`}) : null),
      el("td", {class: "share-last"}, c.val, now.flag ? [" ", shFlag(now.flag, now.critical)] : null, el("span", {class: "share-when", text: shDay(now.t)}),
        was ? el("span", {class: "share-when"}, ...keepDates(beforeWords(flaggedNumber(was.value, s.unit, was.flag, was.critical), shDay(was.t)))) : null,
        ahead ? el("span", {class: "share-when", text: past.length ? `${ahead.toLocaleString("en-US")} dated ahead of today` : "dated ahead of today"}) : null),
      el("td", {class: "share-pos"}, said ? null : c.pos, el("span", {class: "vh", text: said ? "given in words" : c.posBare})),
      el("td", {class: "share-tr"}, c.spark, el("span", {class: "vh", text: c.trendWords})),   // (#1532) the drawn strip and sparkline, said
      el("td", {class: "share-n"}, String(s.results.length), el("span", {class: "share-n-w", "aria-hidden": "true", text: s.results.length === 1 ? " result" : " results"}))), hist];
  };
  const table = el("table", {class: "tbl share-latest"}, el("caption", {class: "vh", text: "Latest results"}),
    el("thead", {}, el("tr", {}, ...heads.map(h => el("th", {scope: "col", text: h})))),
    ...groups.map(g => el("tbody", {}, groups.length > 1 ? el("tr", {class: "share-panel"}, el("th", {scope: "rowgroup", colspan: heads.length, text: g.panel})) : null,
      ...g.labs.flatMap(row))));
  const all = el("button", {class: "btn small", type: "button", "aria-pressed": false, text: "Open every history", onclick: () => {
    const on = all.getAttribute("aria-pressed") !== "true";
    for (const [b, h] of hists) shOpen(b, h, on);
    follow();
  }});
  // pressed while every history is open (#491): with one closed by hand, the next press opens them all again
  const follow = () => all.setAttribute("aria-pressed", String(hists.every(([b]) => b.getAttribute("aria-expanded") === "true")));
  const many = (k, w) => `${k.toLocaleString("en-US")} ${w}${k === 1 ? "" : "s"}`;   // "5,432 results", as the page's other counts (#505)
  return el("div", {}, el("div", {class: "share-tools"}, el("p", {class: "share-count"},
    `The latest of ${many(n, "result")} in ${many(list.length, "test")}.`, el("span", {text: " A test's name opens its history."})), list.length > 1 ? all : null),
    scrollBox({class: "share-scroll"}, table));
}
function shOpen(btn, hist, on) { btn.setAttribute("aria-expanded", String(on)); hist.hidden = !on; }
/* printed (#509): each open history taken out of Latest results' table, a block between tables of its rows (each with
   its head), and put back after. A table's head repeats on each page it spans, so it was over a history alone (most of
   a ten-year print's pages), and a history in a table's row went to the next page whole (app.css). #514: only a long
   one, of more than SH_ROWS results: a short one stays in its row, whole on its page with its test, so the head isn't
   above each test's row after one (three or four times a page) */
let shSplit = null;
const SH_ROWS = 6;
addEventListener("beforeprint", () => {
  const t = document.querySelector("#share-results .share-latest");
  const open = t ? [...t.querySelectorAll(".share-hist:not([hidden])")].filter(r => r.querySelector("tbody")?.rows.length > SH_ROWS) : [];
  if (shSplit || !open.length) return;
  const at = document.activeElement, rows = [...t.tBodies].map(b => [b, [...b.rows]]), out = el("div", {class: "share-split"});
  let seg = null;
  for (const [, rs] of rows) for (const r of rs) {
    if (open.includes(r)) { out.append(el("div", {class: "share-histp"}, ...r.cells[0].childNodes)); r.remove(); seg = null; }
    else if (!out.firstChild) continue;   // (rows before the first stay in its table)
    else if (r.hidden) r.remove();   // a closed history: nothing left at a table's foot to break before
    else {
      if (!seg) out.append(el("table", {class: "tbl share-latest"}, t.tHead.cloneNode(true), seg = el("tbody")));
      seg.append(r);
    }
  }
  shSplit = {rows, open, out, at};
  t.closest(".share-scroll").after(out);
});
addEventListener("afterprint", () => {
  if (!shSplit) return;
  const {rows, open, out, at} = shSplit, hists = out.querySelectorAll(":scope>.share-histp");
  shSplit = null;
  for (const [b, rs] of rows) b.replaceChildren(...rs);
  open.forEach((r, i) => r.cells[0].replaceChildren(...hists[i].childNodes));
  out.remove();
  if (at !== document.activeElement && at?.isConnected) at.focus({preventScroll: true});
});

/* the sections' bar (#289): a chip per section, sticky under the page's header, that scrolls to it and gives its heading
   focus; the one in view is marked. Buttons, not #links: a # in this page's address is read as a link's token. On a
   narrow screen its chips scroll sideways (#491); on a wider one they wrap to two rows at most, scrolling sideways
   beyond them (#498: three or four rows were a third of a laptop's window), and under 700 px tall isn't sticky (app.css;
   #501: a phone's one row is). A chip given focus scrolls wholly into the bar's view (#501). */
function shBar(secs) {
  const bar = $("#shareBar");
  bar.replaceChildren(el("div", {class: "share-chips"}, ...secs.map(s => el("button", {class: "chip", type: "button", "data-for": "share-" + s.id, text: s.label, onclick: () => {
    const h = document.querySelector(`#share-${s.id} h2`);
    h.closest("section").querySelector('.share-unfold[aria-expanded="false"]')?.click();
    shPick = "share-" + s.id;   // marked, though the page's foot may stop it short of the bar
    h.tabIndex = -1;
    h.focus({preventScroll: true});
    h.closest("section").scrollIntoView({behavior: smoothly(), block: "start"});
    shSpy();
  }}))));
  bar.hidden = secs.length < 2;
  shTop();
}
/* the width the chips wrap in to make two rows at most (#498): the bar's own, or the least wider one that does, as the
   browser wraps them (each row as many as fit) */
function shChipsW(bar) {
  const ws = [...bar.querySelectorAll(".chip")].map(c => c.getBoundingClientRect().width), gap = parseFloat(getComputedStyle(bar.firstChild).columnGap) || 0;
  const rows = w => { let n = 1, x = 0; for (const c of ws) { if (x && x + gap + c > w) { n++; x = c; } else x += (x ? gap : 0) + c; } return n; };
  let w = bar.clientWidth;
  while (rows(w) > 2) w += 8;
  return Math.ceil(w);
}
function shTop() {   // the header's and the bar's heights: the bar sticks under the one, what gets focus scrolls clear of both
  const head = document.querySelector("body>header"), bar = $("#shareBar"), root = document.documentElement.style;
  const stuck = getComputedStyle(head).position === "sticky" ? head.offsetHeight : 0;   // not under 500 px tall (#491)
  if (bar.firstChild) root.setProperty("--chips-w", shChipsW(bar) + "px");
  root.setProperty("--head-h", head.offsetHeight + "px");
  root.setProperty("--bar-h", stuck + (bar.hidden || getComputedStyle(bar).position !== "sticky" ? 0 : bar.offsetHeight) + "px");   // the bar: not sticky under 700 px tall (#498)
}
{ const ro = new ResizeObserver(shTop); ro.observe(document.querySelector("body>header")); ro.observe($("#shareBar")); }
for (const q of ["(max-height:500px)", "(min-width:641px) and (max-height:699px)"]) matchMedia(q).addEventListener("change", shTop);
let shPick = null;   // the section a chip went to, until the page is scrolled by hand
function shSpy() {   // the section in view: of those not all under the bar (#491), the last whose top has passed under it
  const bar = $("#shareBar"), chips = [...bar.querySelectorAll(".chip")];   // or else the first; or the last, at the page's foot
  if (bar.hidden || !chips.length) return;
  const under = bar.getBoundingClientRect().bottom, line = under + 16, box = c => document.getElementById(c.dataset.for)?.getBoundingClientRect();
  const seen = chips.filter(c => box(c)?.bottom > under);
  let on = seen[0] || chips[chips.length - 1];
  for (const c of seen) if (box(c).top <= line) on = c;
  if (innerHeight + scrollY >= document.documentElement.scrollHeight - 2) on = chips[chips.length - 1];
  on = chips.find(c => c.dataset.for === shPick) || on;
  for (const c of chips) if (c === on) c.setAttribute("aria-current", "true"); else c.removeAttribute("aria-current");
  // kept in sight where the bar scrolls sideways, unless a chip has focus, which is (#501)
  if (!bar.contains(document.activeElement)) shSee(bar, on);
}
function shSee(bar, c) {   // a chip wholly in the bar's view, 8 px clear of its edges where it can be
  const r = c.getBoundingClientRect(), b = bar.getBoundingClientRect(), right = b.left + bar.clientWidth;
  if (r.left < b.left) bar.scrollLeft += r.left - b.left - 8;
  else if (r.right > right) bar.scrollLeft += Math.min(r.right - right + 8, r.left - b.left - 8);
}
$("#shareBar").addEventListener("focusin", ev => { if (ev.target.matches(".chip")) shSee(ev.currentTarget, ev.target); });
let shSpied = 0;
for (const t of ["scroll", "resize"]) addEventListener(t, () => { shSpied ||= requestAnimationFrame(() => { shSpied = 0; shSpy(); }); }, {passive: true});
for (const t of ["wheel", "touchstart", "keydown", "pointerdown"]) addEventListener(t, ev => { if (!ev.target.closest?.("#shareBar")) shPick = null; }, {passive: true});

/* a journal photo (#161), only in a link whose owner ticked "Photos in the journal": asked for by the token like the
   view itself, and shown from its own bytes as a data: address (the page's policy allows no other) */
let SH_TOKEN = "";
function shPhoto(p, fallback, which = {photo: p.id}) {   // which: {card, side} for an insurance card's (#1137)
  const img = el("img", {alt: p.alt || fallback}), fig = el("figure", {class: "share-pic"}, img, p.alt ? el("figcaption", {text: p.alt}) : null);
  (async () => {
    try {
      const r = await fetch("api/share/view", {method: "POST", cache: "no-store", credentials: "omit",
        headers: {"X-Sanguity": "1", "Content-Type": "application/json"}, body: JSON.stringify({token: SH_TOKEN, ...which})});
      if (!r.ok) throw new Error(r.status);
      const blob = await r.blob();
      img.src = await new Promise((ok, no) => { const rd = new FileReader(); rd.onload = () => ok(rd.result); rd.onerror = no; rd.readAsDataURL(blob); });
    } catch (e) { fig.replaceChildren(el("p", {class: "muted", text: "This photo couldn't be loaded. Reload the page to try again."})); }
  })();
  return fig;
}

/* the phone's and watch's measures, immunizations, ECGs and BMI (#225; server/measures.py): a block's lead lines, its
   table and the note under it. Times are the local times the phone took them at, written in this browser's format.
   What its rows are comes with it, for "The latest 20 of 1,381 readings." (#527, #531: "days and readings" where they mix) */
function shBlock(b, id) {
  // the server's text as it is, its counts written as the page's own, "1,381" (#540: a typed "120,135,140" was rewritten)
  const cellOf = (kind, v) => !v ? v : kind === "day" ? shDay(v) : kind === "time" ? fmtDT(zParse(v)) : v, rows = b.rows || [];
  const cells = rs => rs.map(r => r.map((v, i) => cellOf(b.cols[i][1], v)));
  return el("div", {}, ...(b.lead || []).map(t => el("p", {text: t})),
    shLong((b.cols || []).map(c => c[0]), cells(rows), b.empty || "None in this period.", "measures", b.of, id,
      async () => cells((await shWhole(id)).rows || []), Math.max(b.total || 0, rows.length)),
    b.note ? el("p", {class: "hint", text: b.note}) : null);
}

/* the page's headline (#1314), under its h1, in the page header's way (the Overview's draw, app.js tabHead): from
   what the link sent, nothing more asked for. Its lab results in one sentence: how many tests, the day of the latest
   draw, and how many are outside their reference range at their latest result, flagged against the reports' own
   ranges, in the words the app says it in (ranges.js flaggedWords: "or flagged on its report" where one is a ◆, #819;
   "their" of more than one, FLAGGED_FORMS.their). None flagged says the whole form, "or flagged on its report" too, as
   the visit summary's headline does (summary.js): none is a ◆ either. Under it, those tests by name, each with its flag in words and its result's date where that's another day
   (three, then how many more), and the next appointment where the link shows them. Words from the records only, never
   a judgement of them. -> its paragraphs, none where the link shows neither */
function shFind(d) {
  const ids = new Set(d.sections.map(s => s.id)), sent = ids.has("results") ? d.results || [] : [];
  // (#1236) a test's latest result given in words is its latest where it has no number since, and is flagged where its own
  // report flags it: a test of such results alone counts only where one is. Words after its last number are its latest
  // whatever they say, and an old High before them is said as what it was
  const soon = isoDay(Date.now() + 864e5), upTo = xs => (xs || []).find(p => !p.ahead && String(p.t).slice(0, 10) <= soon);
  const when = p => zParse(String(p.t).slice(0, 19));
  const inWords = s => { const w = upTo(s.texts), n = upTo(s.results); return w && (n ? when(w) > when(n) || w.flag && when(w) === when(n) : w.flag) ? w : null; };
  const labs = sent.filter(s => s.results.length || inWords(s));
  const ups = ids.has("appointments") ? [...(d.appointments || [])].sort((a, b) => zParse(a.t) - zParse(b.t)) : [];
  const out = [], lead = [];
  if (labs.length) {
    // each test's latest result up to today (#1671: one dated ahead, a year typed wrong, isn't the latest, as on the
    // Overview, #1356); its first where all are ahead. The latest day is theirs. Up to tomorrow by this visitor's clock,
    // as the sharer's today may be a day on
    const latest = s => inWords(s) || upTo(s.results) || s.results[0], past = labs.map(s => inWords(s) || upTo(s.results)).filter(Boolean);
    const lastT = Math.max(...(past.length ? past : labs.map(latest)).map(p => zParse(String(p.t).slice(0, 19)))), lastDay = isoDay(lastT);
    const unsure = d.notJudged || [];   // (#1236: the tests whose latest is in words that may be flagged on their report or not)
    // what it counts, the same words on every link (#1648: a test may have results in a unit the link doesn't show)
    // (each result sent with its range's limits, null for none)
    const bare = labs.filter(s => !inWords(s) && latest(s).lo === null && latest(s).hi === null && !latest(s).flag).length;
    const vague = labs.map(s => inWords(s) || latest(s)).filter(p => p.value && rangeUnplaced([null, p.v, p.lo, p.hi, p.flag, p.value, null, p.edge])).length;
    const before = labs.filter(inWords).map(s => [s, upTo(s.results)]).filter(([s, n]) => n?.flag && when(n) < when(inWords(s)));
    const was = flaggedBefore(before.map(([s, n]) => [s.label, flaggedNumber(n.value, s.unit, n.flag, n.critical), shDay(String(n.t).slice(0, 10))]));
    const more = (bare < labs.length ? noRangeWords(bare, labs.length) : "") + unplacedWords(vague) + was + (unsure.length ? `; ${wordsNotJudged(unsure)}.` : ".") + " This counts only the results on this page, each in the unit shown.";
    const flagged = labs.filter(s => latest(s).flag), k = flagged.length, flags = flagged.map(s => inWords(s) ? "Flagged" : latest(s).flag);
    const tests = `${labs.length.toLocaleString("en-US")} test${labs.length === 1 ? "" : "s"}`;
    out.push(el("p", {class: "share-find"}, ...keepDates(`${tests}, the latest drawn ${fmtD(lastT)}; ` + (k
      ? `${k} ${k === 1 ? "is" : "are"} ${flaggedWords(flags, k === 1 ? "its" : "their")} at ${k === 1 ? "its" : "their"} latest result${more}`
      : bare === labs.length ? `none has a reference range at its latest result${more}`
      : `${unsure.length ? "no result given in numbers" : "none"} is ${FLAGGED_FORMS.its.join("")} at its latest result${more}`))));
    const said = flagged.slice(0, 3).map(s => { const p = latest(s), day = String(p.t).slice(0, 10);
      return [el("b", {text: s.label}), ` ${flagWord(p.flag)}${p.critical ? `, ${CRITICAL_SAID}` : ""}`, ...(isoDay(zParse(String(p.t).slice(0, 19))) === lastDay ? [] : [" on ", ...keepDates(shDay(day))])]; });
    if (said.length) lead.push(...said.flatMap((x, i) => [i ? (i === said.length - 1 && k <= 3 ? " and " : ", ") : "", ...x]),
      k > 3 ? `, and ${k - 3} more in Lab results.` : ".");
  }
  if (ups.length) {
    const u = ups[0];
    lead.push(lead.length ? " " : "", "Next: ", el("b", {text: u.title || "Appointment"}), u.who ? ` with ${u.who}` : "", ", ", ...keepDates(shDay(u.t)), ".");
  }
  if (lead.length) out.push(el("p", {class: "share-next"}, ...lead));
  return out;
}

/* the page's order: what a clinician looks for first, then the rest as the server lists them */
const SH_FIRST = ["medications", "results"];
const shOrder = secs => [...SH_FIRST.flatMap(id => secs.filter(s => s.id === id)), ...secs.filter(s => !SH_FIRST.includes(s.id))];
/* the claims, shut until asked for (their count a button; the bar's chip opens them too): there on paper either way
   (share.css's .share-fold hides them on a screen alone) */
function shFold(part, n) {
  const body = el("div", {class: "share-fold", id: "shareFold"}, part);
  const btn = el("button", {class: "btn small share-unfold", type: "button", "aria-expanded": "false", "aria-controls": body.id,
    onclick: () => { const on = btn.getAttribute("aria-expanded") !== "true"; btn.setAttribute("aria-expanded", String(on)); body.classList.toggle("open", on); }},
    icon("chevron-down"), `${n.toLocaleString("en-US")} claim${n === 1 ? "" : "s"}`);
  return el("div", {}, btn, body);
}

async function shLoad() {
  const token = location.hash.slice(1) || history.state?.shareToken || "";
  if (location.hash) try { history.replaceState({shareToken: token}, "", location.pathname + location.search); } catch (e) {}   // (#1555)
  // what went wrong, in the header, the records of a link shown before gone (#523: its title; #527: a # changed to a
  // link that couldn't be reached threw, as the first load's #shareStatus was gone, and left them)
  const failed = (h, why) => {
    document.title = `${h} · Sanguity`;
    $("#shareHead").replaceChildren(el("div", {class: "share-hd"}, el("h1", {text: h})), el("p", {class: "hint", text: why}));
    $("#shareBody").replaceChildren();
    shBar([]);
    announce(why);   // (util.js: the page's live line)
  };
  const broken = () => failed("This link doesn't work", "It may have expired or been revoked, or the address may be incomplete. Ask the person who sent it for a new link.");
  // (#1555) the page's address alone: copied or bookmarked once the token had gone from it
  if (!token) { failed("Open the link again", "This page's address doesn't hold the link itself, which is taken out of it once read. Open the link you were sent again."); return; }
  if (!/^[A-Za-z0-9_-]{20,100}$/.test(token)) { broken(); return; }
  SH_TOKEN = token;
  SH_CUT = {};
  let r;
  try {
    r = await fetch("api/share/view", {method: "POST", cache: "no-store", credentials: "omit",
      headers: {"X-Sanguity": "1", "Content-Type": "application/json"}, body: JSON.stringify({token})});
  } catch (e) { failed("Shared records", "Couldn't reach the server. Check the connection and reload the page."); return; }
  if (r.status === 429) { failed("Shared records", "This link has been opened many times in a short while. Try again in a few minutes."); return; }
  if (!r.ok) { broken(); return; }
  const d = unitsSaid(await r.json());   // every unit as people write it (util-app.js, #1103)
  SH_CUT = d.cut || {};   // the long sections, sent only their latest rows (#498)
  const range = d.from && d.to ? `from ${shDay(d.from)} to ${shDay(d.to)}` : d.from ? `from ${shDay(d.from)} on` : d.to ? `up to ${shDay(d.to)}` : "of any date";
  document.title = `${plainText(d.profile)} · shared records · Sanguity`;
  $("#shareHead").replaceChildren(el("div", {class: "share-hd"}, el("h1", {text: `${d.profile}: shared records`}),
    el("button", {class: "btn", type: "button", text: "Print", onclick: () => print()})), ...shFind(d),
    el("p", {class: "hint"}, keepDates(`Records ${range}, shared read-only through a link by an owner of this profile. ` +
      `The link stops working on ${fmtDT(d.expires * 1000)}, or earlier if it's revoked. Each time it's opened, the profile's owners see that in its activity log.`)));
  // #161: the journal's photos are shown with their entries, not as a section of their own
  const secs = shOrder(d.sections.filter(s => s.id !== "journal_photos"));
  const drawn = s => {
    const part = SH_DRAW[s.id] ? SH_DRAW[s.id](d[s.id] || []) : shBlock(d[s.id] || {}, s.id);   // a measure's block (#225)
    return s.id === "costs" && d.costs?.length ? shFold(part, SH_CUT.costs || d.costs.length) : part;
  };
  $("#shareBody").replaceChildren(...secs.map(s => el("section", {class: "card", id: "share-" + s.id},
    el("h2", {text: s.label}), el("p", {class: "hint", text: s.what}), shAsOn(s.id, d.to), drawn(s))));
  shBar(secs);
  shSpy();
}
shLoad();
/* a # changed to another link, and Back or Forward between links opened in this tab (#1555: the address is the page's
   alone, each entry's token in its state, so only popstate says so): one load for a step that fires both */
let shNav = 0;
const shAgain = () => { if (!shNav) shNav = setTimeout(() => { shNav = 0; shLoad(); }); };
addEventListener("hashchange", shAgain);
addEventListener("popstate", shAgain);
/* (#1590) no service worker for a share link's visitor: in a browser the app isn't used in, the one an earlier version
   registered here (when this page loaded pwa.js) goes, with its copy of the app's files (sw.js, sanguity-shell-…). In
   one it's used in (a profile picked or viewed here, or offline records on), they're left, so it still starts offline */
(() => {
  let used = true;
  try { used = Object.keys(localStorage).some(k => k === "ht-profile" || k === "sg-offline-records" || k.startsWith("ht-state:")); } catch (e) {}
  if (used) return;
  const shells = () => "caches" in window ? caches.keys().then(ks => ks.filter(k => k.startsWith("sanguity-shell"))) : Promise.resolve([]);
  const drop = () => shells().then(ks => Promise.all(ks.map(k => caches.delete(k)))).catch(() => {});
  // the worker still serves this page until it's left, keeping what it fetches (sw.js): once the page has loaded, its
  // copy is looked for every half second and deleted, until a look finds none (20 looks at most), and again as it's left
  const sweep = n => shells().then(ks => { if (ks.length || n > 18) drop().then(() => n && setTimeout(() => sweep(n - 1), 500)); }).catch(() => {});
  Promise.resolve(navigator.serviceWorker?.getRegistration()).then(r => r && r.unregister()).catch(() => {}).then(drop);
  addEventListener("load", () => sweep(20));
  addEventListener("pagehide", drop);
})();
