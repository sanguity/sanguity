/* Sanguity · the Medications tab (#275): "what is she taking now?", in one place. Four parts:
   - Today: each of today's doses of a current medication, logged with Taken, Taken late or Skipped (medlog.js's
     todayDoses: the dose log, #235, lives here; the Overview shows the same rows). A viewer sees what was logged.
   - Current: each medication whose latest listing gives no end (meds.js mrCurrent): since when the listings run
     unbroken, its latest listing's words, its last pharmacy fill, its last 6 months as a strip, its schedule (#1094,
     #162), a ledger row each as the Overview's (#1288). A row opens its drawer (meds.js openMedication: its history,
     schedule and log). A fill that came as a pharmacy claim too links to the claims on Costs, that drug's.
   - Past: the rest, in the same rows, closed until it's opened, then as it was left.
   - Over time: the medications over the records bar's period (#1682: it had one of its own, #1289, a second period
     control on the page), on to today and the last dose logged; its finding in a sentence and the milestones named
     over it, a row each, drawn as the Timeline's Medications lane is (meds.js medRow, chartkit.js ckLane: the
     listings, where they stopped, the fills, the doses logged), each mark opening what it is.
   It says what the records list, never whether a medication or a dose is right. Hideable like any tab (Settings →
   Tabs): Add → Log a dose then goes to the Overview's doses (app.js logDose).
   Plain script, loaded in order by index.html after medlog.js; all files share one global scope. */
"use strict";
/* since when it's been taken: the listing running today, and back through those it runs on from unbroken (a gap of
   more than a day starts again; #1359, review round 2: never "since Jun 2027" for one taken now). With none running
   today (stopped, then listed again from a day ahead: review round 3, it said "since Feb 2025", back across the gap),
   the day it starts, after today (the Current row says "Starts", medStarts); never back across a gap */
function medSince(m) {
  const s = m.spans, today = zToday();
  let i = s.findLastIndex(x => !(x.from > today) && medRuns(x, today));
  if (i < 0) i = s.findLastIndex(x => !(x.from > today) && (x.to == null || !(x.to < today)));
  if (i < 0) { const next = s.find(x => x.from > today); return (next || s.at(-1)).ts; }
  // (one taken beside others runs to its own end, not to the next one's day)
  const end = x => x.until ? dayTs(x.until) : x.still ? Infinity : x.te ?? Infinity;
  return s.slice(0, i).reduceRight((ts, x) => end(x) >= ts - DAY ? x.ts : ts, s[i].ts);
}
// "Since Mar 4, 2026" for one being taken, "Starts Jan 3, 2027" for one that starts after today
const medStarts = m => `${mrStarted(m) ? "Since" : "Starts"} ${fmtD(medSince(m))}`;
const medLastFill = m => medKept(m).reduce((a, f) => !a || f.ts > a.ts ? f : a, null);   // (refill 1) never a void claim
/* a Past row's dates: the end of the listing it's known by (medLead), else its fills' (refill 1: those not void), else none */
function medPastWhen(m) {
  const s = medLead(m), kept = medKept(m), end = s && (s.until || s.to);
  if (s) return [`${fmtD(m.spans[0].ts)} – ${end && end !== s.from ? fmtD(dayTs(end)) : "listed as " + (s.status || "stopped").toLowerCase()}`,
    ...(s.reason ? [` · Why it stopped: ${s.reason}`] : [])];   // (#1161) in the person's own words
  return kept.length ? [`pharmacy fills, ${fmtD(kept[0].ts)} – ${fmtD(medLastFill(m).ts)}`] : ["no pharmacy fill in the records"];
}
/* its listing's words, the name apart: "Take 1 tablet twice daily"; and each other strength, or
   other instructions listed together (server/medications.newest_first), the records list as active */
function medListed(m) {
  if (!m.spans.length) return "";
  const more = medBeside(m), said = (s, all) => [(all || s.title !== m.name) && s.title, s.dose].filter(Boolean).join(" · ");
  if (!more.length) return said(medLead(m)) + (medLater(m) ? ` (listed ${fmtD(dayTs(medSeen(medLead(m))))})` : "");
  // (each by its own title, with the day its record is from, the newest first)
  const all = [medLead(m), ...more], at = s => all.findIndex(x => x === s || s.together && x.together === s.together);
  const [first, ...rest] = [...all].sort((a, b) => (medSeen(b) > medSeen(a)) - (medSeen(b) < medSeen(a)) || at(a) - at(b) || m.spans.indexOf(a) - m.spans.indexOf(b))
    .map(s => `${said(s, true)} (listed ${fmtD(dayTs(medSeen(s)))})`);
  return `${first}; also listed: ${rest.join("; ")}`;
}
/* its schedule now (#1094): "2 tablets at 8:00 AM every day; 8:00 PM on Mon and Fri (paused)", and "· no reminders"
   when none of it has Remind me on; "None" with none, or all ended. A line that hasn't begun says from when, one with an
   end until when: an old one and the one that takes its place tomorrow aren't both every day's */
function medReminds(m) {
  const rs = mrAll(m).filter(r => mrState(r, m).cls !== "ended");
  return rs.length ? rs.map(r => mrWhat(r) + (r.from > zToday() ? ` from ${fmtD(dayTs(r.from))}` : "") + (mrEnds(r, m)?.why === "until" ? ` until ${fmtD(dayTs(r.until))}` : "") + (r.paused ? " (paused)" : "")).join("; ") + (rs.some(r => r.on && !r.asneeded && !r.paused) ? "" : " · no reminders") : "None";
}
/* the drug's pharmacy claims, on Costs (#55): its claims listed there, in a period that has them. Its link's address is
   Costs' claims alone, never the drug (#1524: an address stays in the browser's history and suggestions after Log
   out). One opened in a new window or tab (Ctrl, ⌘, Shift or the middle button) is the browser's (#452), the drug
   handed to it in this browser's storage (medHandOver), read once as the page opens (medCostsArrive) and gone at
   sign-out too (pwa.js forgetWaiting) */
const medClaims = m => (DATA.costs || []).filter(c => c.kind === "pharmacy" && c.d && medKeyOf(c.title) === m.key);
const MED_CLAIMS = "sg-med-claims:";   // + the hand-over's own name
function medCostsSet(m) {
  const ds = medClaims(m).map(c => dayTs(c.d));
  if (state.preset !== "all" && !ds.some(t => t >= state.from && t <= state.to)) periodVisit("all");   // for this visit: theirs stays saved (#475)
  // on Claims, whichever view Costs was left on (What you paid has no search), with only the filters that find the drug's
  if (typeof costState === "object") Object.assign(costState, {view: "claims", q: m.key, cat: "Pharmacy", deniedOnly: false, appealed: ""});
}
/* a hand-over for the new tab this click opens: a random name, in the link's address for this click alone (put back
   after it) and the drug stored under it, so each tab takes only its own: two opened before either loads get theirs */
function medHandOver(m, a) {
  const h = [...crypto.getRandomValues(new Uint8Array(9))].map(b => b.toString(16).padStart(2, "0")).join("");
  try { localStorage.setItem(MED_CLAIMS + h, JSON.stringify({key: m.key, pid: PROFILE.id, at: Date.now()})); } catch (e) { return; }
  a.setAttribute("href", "#costs-claims?h=" + h);
  setTimeout(() => a.setAttribute("href", "#costs-claims"));
}
/* as the page opens (app.js): the drug its address's hand-over (?h=) was for, handed over by this profile's page within
   the last minute, taken from the storage whether or not it's used; any other past its minute (a tab that never opened)
   goes too. onCosts: the page opens on Costs, which is then set to show its claims; -> whether it was, so that once
   Costs is drawn they're shown as a click shows them (medCostsShow, #456) */
function medCostsArrive(onCosts) {
  const h = new URLSearchParams(location.hash.split("?")[1] || "").get("h");
  let w = null;
  try {
    if (h && /^[0-9a-f]{18}$/.test(h)) { w = JSON.parse(localStorage.getItem(MED_CLAIMS + h) || "null"); localStorage.removeItem(MED_CLAIMS + h); }
    const old = [];
    for (let i = 0; i < localStorage.length; i++) {
      const k = localStorage.key(i);
      if (!k || !k.startsWith(MED_CLAIMS)) continue;
      let at = 0; try { at = JSON.parse(localStorage.getItem(k)).at; } catch (e) {}
      if (!(Date.now() - at < 60000)) old.push(k);
    }
    old.forEach(k => localStorage.removeItem(k));
  } catch (e) {}
  const m = onCosts && w && PROFILE && w.pid === PROFILE.id && Date.now() - w.at < 60000 && MEDS.find(x => x.key === w.key);
  if (!m) return false;
  if (state.preset !== "custom") setPeriod(state.preset);   // (its dates, before they're looked at)
  medCostsSet(m);
  return true;
}
/* the drug's claims in sight, the filter on them said at their top, focus in their search */
function medCostsShow() {
  const q = document.querySelector("#costTable input.search");
  if (q) { $("#costTable").scrollIntoView({block: "start"}); q.focus({preventScroll: true}); }
}
function medOnCosts(m, ev) {
  ev.stopPropagation();   // not the row's drawer
  if (ev.ctrlKey || ev.metaKey || ev.shiftKey || ev.altKey || ev.button) {   // another window's or tab's: the browser's (#452)
    if (!ev.altKey) medHandOver(m, ev.currentTarget);   // (Alt: a download)
    return;
  }
  ev.preventDefault();
  medCostsSet(m);
  pickTab("costs");
  medCostsShow();
}
/* (#1288) a list of medications as the Overview's ledger rows (.ov-row, overview.js), a row each opening its drawer:
   the date of its last pharmacy fill in a badge (.up-date, as Up next's), its name (a button: the row's one stop for
   the keyboard; Its claims on Costs a link of its own) with its words under it (.s) and when (.r), its six months as a
   strip at a sparkline's size (medStrip) and, at the end, its schedule in words, or nothing. Each fact named for a
   screen reader (.med-k), the badge seen, not said (the row says its date). Columns under a header where the card has
   the room, stacked by the badge where it hasn't (app.css). row(m, f): {s, r (nodes), to (the strip's end), costs (a
   link or null), sched (words, or none)}, f its last fill or null. With three heads, no schedule's column (Past) */
const medK = t => el("span", {class: "med-k", text: t});
function medRows(label, heads, list, row) {
  const cls = heads.length === 3 ? " past" : "";
  return [el("div", {class: "med-cols" + cls, "aria-hidden": "true"}, ...heads.map(t => el("span", {text: t}))),
    el("ul", {class: "med-rows" + cls, "aria-label": label}, list.map(m => {
      const f = medLastFill(m), o = row(m, f);
      return el("li", {class: "ov-row med-row", "data-med-key": m.key, onclick: () => openMedication(m)},
        el("span", {class: "up-date" + (f ? "" : " none"), "aria-hidden": "true"}, ...(f ? dayBadge(f.ts, medBadgeMonth(f.ts))   // ("Nov ’25" in another year, meds.js)
          : [el("small", {text: "No fill"})])),
        el("button", {class: "cell-btn n", type: "button", text: m.name, "aria-label": `${m.name}: its history`}),
        el("span", {class: "s"}, ...o.s), el("span", {class: "r"}, ...o.r), medStrip(m, o.to),
        ...present(o.costs, o.sched ? el("span", {class: "med-sched"}, medK("Schedule: "), o.sched) : null));
    }))];
}
/* (#1288) its six months to b as a strip (chartkit.js ckSpanStrip): its listings (a new shade at each, as the lane's),
   its pharmacy fills and the doses logged (medlog.js), said in a sentence from the records, each kind of dose counted */
const MED_STRIP = 182 * DAY;
function medStrip(m, b) {
  const a = b - MED_STRIP, n = (k, one, many = one + "s") => `${k} ${k === 1 ? one : many}`;
  const fills = m.fills.map(f => f.ts).filter(t => t >= a && t <= b), kept = medKept(m).filter(f => f.ts >= a && f.ts <= b).length, doses = dosesOf(m).filter(d => d.ts >= a && d.ts <= b);
  const spans = m.spans.map((s, i) => ({ts: s.ts, te: medEnd(s), alt: i % 2 === 1})), listed = spans.filter(s => s.te >= a && s.ts <= b).length;
  const when = b >= Date.now() - DAY ? "The last 6 months" : `The 6 months to ${fmtD(b)}`;
  const c = doseCounts(doses), how = [c.taken - c.late && `${c.taken - c.late} taken`, c.late && `${c.late} taken late`, c.skipped && `${c.skipped} skipped`].filter(Boolean);
  return ckSpanStrip(a, b, {spans, fills, doses,
    label: `${when}: ${listed ? n(listed, "listing") : "no listing"}, ${kept ? n(kept, "pharmacy fill") : "no pharmacy fill"}`   // (refill 1) every tick, a void claim uncounted
      + (doses.length ? `, ${n(doses.length, "dose")} logged (${how.join(", ")})` : "") + "."});
}

let medPastOpen = false;   // Past as it was left, kept while the tab is drawn again (a dose logged, the window resized)
/* (#1289, #1682) the lane's period: the records bar's. A period to the records' last day runs on to today and the last
   dose logged, so one logged today shows (a calendar year stays its year): "the last 6 months" then counts back from
   there, as long as it says (the records may end long before today, doses and medications of your own not in the
   bar's span); custom dates name the day it runs to. All is the medications' own span; since a milestone, the drawing
   starts two weeks before it. -> {a, b, from, said: the period in words}; from where its sentence counts from: a, but
   the milestone's day where the drawing starts before it */
function medLaneWindow() {
  const p = state.preset, last = DOSES.length ? DOSES.at(-1).ts + DAY / 2 : 0, end = Math.max(Date.now(), last);
  if (p === "all") { const a = Math.min(...MEDS.map(medFrom)); return {a, b: Math.max(end, ...MEDS.map(medTo)), from: a, said: "in all the records"}; }
  if (isYearKey(p)) return {a: state.from, b: state.to, from: state.from, said: "in " + p};
  const b = state.to >= state.max ? Math.max(state.to, end) : state.to, m = msOf(p);
  if (m) return {a: state.from - 14 * DAY, b, from: state.from, said: "since " + lcLabel(m.label)};
  if (PRESET_DAYS[p]) { const a = b - PRESET_DAYS[p] * DAY; return {a, b, from: a, said: "over " + PRESET_TEXT[p]}; }
  return {a: state.from, b, from: state.from, said: `from ${fmtD(state.from)} to ${fmtD(b)}`};
}
/* ---- the tab's headline, in the page header (app.js tabHead, #1270, #1287), built as the Overview's (ovHeadline): how
   many medications are listed as current and since when the newest has been, in one sentence; under it the last
   pharmacy fill (this week's logged doses are said once, at the foot of Today, medlog.js doseWeekSaid). Words from the
   records only: what's listed, never that a dose is due or was missed. It fills the header and returns nothing */
function medHero(all) {
  const month = ts => zdate(ts).toLocaleDateString(undefined, {month: "short", year: "numeric"});
  // one with a start after today is said apart, never "the newest since" a month to come (#1359)
  const cur = all.filter(mrStarted), later = all.length - cur.length;
  const newest = cur.length ? Math.max(...cur.map(medSince)) : null;
  const head = (!cur.length ? "No medication listed as current."
    : `${cur.length} medication${cur.length === 1 ? "" : "s"} listed as current, ${cur.length === 1 ? "since" : "the newest since"} ${month(newest)}.`)
    + (later ? ` ${later} more start${later === 1 ? "s" : ""} after today.` : "");
  const fills = MEDS.map(m => [m, medLastFill(m)]).filter(([, f]) => f), last = fills.reduce((a, b) => !a || b[1].ts > a[1].ts ? b : a, null);
  tabHead(head, ...present(last ? ["Last pharmacy fill: ", el("b", {text: last[0].name}), `, ${fmtD(last[1].ts)}.`] : null).flat());
}
/* a card's heading row (.ov-card-h, overview.js's look, #1287): its h2 (the cards sit right under the page's h1, so h2,
   not the Overview's h3 under its groups' h2s: no level skipped, #331), and what goes on its right (Add a medication) */
const medCardHd = (title, ...right) => el("div", {class: "ov-card-h set-hd"}, el("h2", {text: title}), ...present(...right));
/* each current medication's schedule (#1094), one ledger row each, the name opening its drawer (#1287: the summary
   beside Today, where the Current list had it as a fifth column) */
function medSchedCard(cur) {
  return el("div", {class: "card ov-card", id: "medScheds"}, medCardHd("Schedules"),
    el("p", {class: "hint", text: "As set on each current medication."}),
    el("ul", {class: "med-scheds", "aria-label": "Schedules"}, ...cur.map(m => el("li", {class: "ov-row still", "data-sched-key": m.key},
      el("button", {class: "cell-btn n", type: "button", text: m.name, "aria-label": `${m.name}: its schedule and history`, onclick: () => openMedication(m)}),
      el("span", {class: "s", text: medReminds(m)})))));
}
/* (#1287) the tab as the Overview is laid out (.med-grid, app.css): where there's room, what's listed (Current, Past,
   the lane) on the left, Today, the schedules and Hidden on the right; in one column Today first, under the headline,
   the schedules and Hidden after the lists. The Supply card under Today (refill 5, #1667, supply.js): whenever a
   medication is current, for every role, "Counting…" until the count is in */
function renderMedications() {
  const box = $("#view-medications");
  if (!MEDS.length) {   // (#199) what would be here, and a way to start: one of your own (medmine.js, #1092)
    box.replaceChildren(...present(emptyState("Medications appear here from the records, and those you add: what's listed now, what was before, and the doses logged.",
      canEdit() ? {onclick: () => medEditForm(null), text: "Add a medication"} : null), medHiddenCard()));
    return;
  }
  const cur = MEDS.filter(mrCurrent), past = MEDS.filter(m => !mrCurrent(m)).sort((a, b) => medTo(b) - medTo(a));
  const costs = shownTabs().includes("costs");
  medHero(cur);
  const today = todayDoses({id: "medToday", head: medCardHd("Today")});   // (none without a current medication)
  today?.classList.add("ov-card");
  // its Add a medication always there, for owners and editors (medmine.js, #1092), on its heading's right
  const now = el("div", {class: "card ov-card", id: "medCurrent"}, medCardHd(`Current (${cur.length})`,
      aboutWords({title: "the strips of 6 months"}, "A bar for each listing, a new shade at each; a small triangle under it for each pharmacy fill; a short line over it for each dose logged, shorter for one skipped.",
        "Under Current the 6 months run to today, under Past to the medication's last day."), medAddBtn()),
    el("p", {class: "hint", text: cur.length ? "Listed with no end, or with one to come, each with its last 6 months. A row opens its history." : "No medication without an end, in the records or your own."}),
    ...[MED_SEVERAL, MED_DIRECTIONS, MED_BOTH, MED_LATER].filter(t => cur.some(m => medNote(m) === t)).map(t => el("p", {class: "hint", text: t})),
    cur.length ? medRows("Current medications", ["Last fill", "Medication", "6 months", "Schedule"], cur, (m, f) => {
      const sched = medReminds(m);
      return {to: Date.now(), s: [medK("As listed: "), medListed(m) || "Not given"],
        // its last fill's date said here, seen in the badge: "Since Mar 4, 2026 · last fill (Nov 2, 2026) for 30 days"
        r: [`${medStarts(m)} · `, ...(f ? ["last fill", el("span", {class: "vh", text: " " + fmtD(f.ts)}), f.supply ? ` for ${f.supply} days` : ""]
          : [m.own ? "no fill" : "no fill in the records"]),   // (your own: no records)
          // (refill 5, #1667) " · about 5 days left", from the same count as the Supply card (supply.js supplyShown puts it in when the count comes)
          el("span", {class: "sup-cur"}, ...keepDates(supplyCurrentSays(supplyEst(m.key))))],
        costs: f && costs && medClaims(m).length ? el("a", {href: "#costs-claims", class: "med-costs", onclick: ev => medOnCosts(m, ev),
          onauxclick: ev => ev.button === 1 && medOnCosts(m, ev)}, "Its claims on Costs") : null,
        sched: sched === "None" ? "" : sched};
    }) : null);
  const before = past.length ? el("details", {class: "card ov-card med-past", open: medPastOpen || null, ontoggle: e => { medPastOpen = e.target.open; }},
    el("summary", {}, el("h2", {text: `Past (${past.length})`}), el("span", {class: "hint", text: "Listed with an end, each with its last 6 months. A row opens its history."})),
    medRows("Past medications", ["Last fill", "Medication", "Its last 6 months"], past, m => {
      const listed = medListed(m), k = medKept(m).length;
      return {to: Math.min(Date.now(), medTo(m)), s: medPastWhen(m),
        r: [listed ? `Last listed as ${listed} · ` : "", ...(k ? [`${k} pharmacy fill${k === 1 ? "" : "s"}`, el("span", {class: "vh", text: `, the last ${fmtD(medLastFill(m).ts)}`})] : ["no pharmacy fill"])]};
    })) : null;
  // (#1289) the medications over the records bar's period (#1682), as the Overview's featured trend is laid out: its
  // finding in a sentence from the records ("4 medications listed over the last 2 years; 1 dose change"), the
  // milestones named over it; its ⓘ named for what it's about (#447)
  const {a, b, from, said} = medLaneWindow(), rows = medsShown(a, b, ""), counted = medsShown(from, b, "");
  const changes = counted.reduce((n, m) => n + m.changes.filter(c => dayTs(c.t) >= from && dayTs(c.t) <= b).length, 0);
  const find = counted.length ? `${counted.length} medication${counted.length === 1 ? "" : "s"} listed ${said}; ${changes ? changes : "no"} dose change${changes === 1 ? "" : "s"}` : `No medication listed ${said}`;
  const svg = el("svg:svg", {class: "med-lane", role: "img", "aria-label": `${find}, from ${fmtD(a)} to ${fmtD(b)}, a row each: the same as listed under Current and Past.`});
  const lane = el("div", {class: "card ov-card", id: "medLane"}, medCardHd("Over time",
      rows.length ? aboutWords({title: "the medications lane"}, "A bar for each listing, a new shade where the dose changed; a line across its end where the records say it stopped, an arrow where they give no end; a small triangle under it for each pharmacy fill, a line under that for its days' supply.",
        "Doses logged: ● taken, ◆ taken late, ○ skipped; a longer mark of one of them for several of that kind in a row, too close together to draw apart. Point at a mark for what it is and how many; click it to open it.") : null),
    el("p", {class: "hint", text: "A row a medication: listings, fills and doses logged."}),
    el("p", {class: "ov-feat-find", text: find + "."}), rows.length ? svg : null);
  const side = (cls, ...kids) => (kids = present(...kids)).length ? el("div", {class: "med-side " + cls}, ...kids) : null;
  box.replaceChildren(el("div", {class: "med-grid", id: "medGrid"}, ...present(side("med-side-top", today, cur.length ? supplyCard() : null),
      el("div", {class: "med-main"}, ...present(now, before, lane)), side("med-side-rec", cur.length ? medSchedCard(cur) : null, medHiddenCard()))),   // Hidden (medmine.js, #1093)
    el("p", {class: "hint", text: "What the records list, in order: a listing's dates may not be when a medication started or ended. This isn't medical advice."}));
  if (rows.length) drawMedLane(svg, rows, a, b);
}

/* a row per medication, from a to b, on the kit's time axis (chartkit.js, #300), its rows and axis growing with larger
   text (#633): the names in a column of their own as wide as they need, a quarter of the lane at most, each whole,
   broken into lines that fit it; or each over its row's bars, broken to the lane's width: on a screen 600 px wide or
   less (#1289: there a column took a third of the lane, the names in two lines), or where a word of one doesn't fit
   the column (larger text, #643: cut to "Acyclo…"). The milestones named over it (ckFlagNames), a faint line down
   from each; the rows drawn by the kit's lane (meds.js medRow, chartkit.js ckLane) */
function drawMedLane(svg, rows, a, b) {
  const w = Math.max(280, Math.round(svg.getBoundingClientRect().width) || 600), k = ckK(), R = w - 8;
  const col = Math.min(Math.max(...rows.map(m => labelW(m.name, "medname"))) + 12, w * .25);
  const over = matchMedia("(max-width: 600px)").matches || !rows.every(m => medLines(m.name, col - 8)), L = over ? 8 : col;
  const lay = rows.map(m => {
    const lines = medLines(m.name, over ? R - L : L - 8) || [ckFit(m.name, "medname", R - L)];
    return {m, lines, h: over ? medOverH(lines.length, k) : Math.max(24, lines.length * MED_LH + 8) * k};
  });
  const x = ckScale(a, b, L, R), g = [], ms = MILESTONES.map(m => [dayTs(m.date), m.label]).filter(([t]) => t >= a && t <= b);
  const top = ms.length ? ckFlagNames(g, ms.map(([t, n]) => ({x: x(t), text: n, title: `${n} · ${fmtD(t)}`})), L, R, 0) + 2 * k : 4;
  const plotB = top + lay.reduce((s, r) => s + r.h, 0), tk = ckTimeTicks(a, b, x, w);
  svg.setAttribute("viewBox", `0 0 ${w} ${plotB + ckAxisH(tk.rows)}`); svg.setAttribute("height", plotB + ckAxisH(tk.rows));
  for (const t of tk.ticks) g.push(el("svg:line", {class: "gridline", x1: x(t.t), x2: x(t.t), y1: top, y2: plotB}));
  for (const [t] of ms) g.push(el("svg:line", {class: "msmark faint", x1: x(t), x2: x(t), y1: top - 2 * k, y2: plotB}));
  ckAxis(g, tk, L, R, plotB, plotB + 16);
  let y0 = top;
  for (const {m, lines, h} of lay) {
    const y = over ? y0 + h - 7 : y0 + h / 2, wide = Math.max(...lines.map(l => labelW(l, "medname")));
    g.push(medName(m, lines, over ? Math.max(L, Math.min(x(medFrom(m)), R - wide)) : 0, over ? y0 + 11 * k : y + 4 * k - (lines.length - 1) * MED_LH * k / 2, k));
    medRow(g, m, x, y, L, R, {selectable: true});
    y0 += h;
  }
  svg.replaceChildren(...g);
}
{
  const svgOf = ev => ev.target.closest?.("svg.med-lane");
  const view = $("#view-medications");
  view.addEventListener("pointermove", ev => { if (!svgOf(ev)) return; const ds = ev.target.dataset || {}; ds.med != null ? medTip(MEDS[+ds.med], ds, ev) : hideTip(); });
  view.addEventListener("pointerout", ev => { if (svgOf(ev) && !svgOf({target: ev.relatedTarget || view})) hideTip(); });
  view.addEventListener("click", ev => {
    const ds = svgOf(ev) && ev.target.dataset;
    if (!ds || ds.med == null) return;
    hideTip();
    ds.fill ? openEvent(byId.get(+ds.fill)) : openMedication(MEDS[+ds.med]);
  });
}
