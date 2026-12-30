/* Sanguity · importing an upload in the background (#20), in one card from the first file sent to the records saved
   (#281). The upload's drop target (import.js) makes the card (frame, below), sends the files with it, then calls
     window.sanguityImport.uploaded({profileId, uploadId[, frame][, container][, importer][, title][, size: said beside it]})
   once the upload is finished; a Health Link (import-shl.js) calls it too, and follow() shows an import started
   elsewhere (a connected source's first pull, one waiting for you). This starts the import, polls it (about once a
   second, slower the longer it runs), shows the stage, then its review (#22, #282: jobReview): what it would add by kind, the dates it covers, and the
   duplicates of what the profile has, skipped unless ticked to keep, lab names Sanguity doesn't know with a series
   suggested for each (#23: confirm it, pick another or keep it separate; remembered for later imports), tests in another
   unit than their chart's, or in two units within the upload (#1648: chart together, keep apart, the same unit, another
   test), results
   possibly the same as one another source brought (#96: ticked to show once), with its Add button and Cancel. Adding
   polls again and shows what came in, with a link to the timeline; cancelling throws the import and its upload away.

   The card (#281): what's imported, the stage line (Sending → Unpacking → Recognising → Review → Saved; an import that
   wasn't uploaded here starts at Recognising), one progress bar, a line saying what's happening now (said as each
   stage starts), then the job's own part (.import-job), which the review, the result or what went wrong fills. Focus
   moves to the review once it's ready, unless it has gone somewhere else on the page meanwhile; after its Add or
   Cancel, to the line saying how it went (#489). fresh(card) draws a review again, as the server reads it now (#490), keeping the choices made (#497).
   The PDFs and pictures an upload held that no importer reads (the job's aside) are offered as documents, with a
   button that adds them through POST …/documents/add, under a failed, cancelled or saved card's words (asideOffer, #1863, #1887).
   Once saved, a line says how many of its results are outside their reference range or flagged on their report, as
   What's new reads them (flaggedLine, #1670); ranges.js is needed for its words (flaggedCount).
   A spreadsheet refused as lab results gets the template, Type records in and Still stuck? under its words (sheetHelp, #1383).
   Plain script: no inline code (the pages' CSP allows scripts from js/ only); from other files it needs util.js (el,
   icon, kindIcon, CAT_OF, keepDates, aboutWords for the ⓘ, #280, sayIn, announce, smoothly, sgLocalAt, sgAddedLine), dates.js and chartkit.js
   (ckStack, the review's split, #1307). */
"use strict";
(function () {
  const STAGES = {queued: "Waiting for another import to finish…", detecting: "Recognising the files…",
                  parsing: "Reading the records…", reading: "Reading the scanned page…", saving: "Saving the records…"};
  const HOWTO = {"pdf-labs": "Experimental: check each value against the PDF before adding.",   // (#1122)
                 "scan-labs": "Read by text recognition: confirm or change each value against its picture below."};   // (#1672)
  // (#1383) under a spreadsheet refused as lab results (a failed job read as "csv"): the template, Type records in, and
  // the issue form under Still stuck? (the server's words said which columns it needs and which it lacks)
  const ISSUES = "https://github.com/sanguity/sanguity/issues/new?template=portal-export.yml";   // jobs.ISSUES (tests/test_jobs.py pins it)
  const SHEET_WORDS = "Start from the template, with the columns Sanguity reads and two example rows to replace with your own, or type the results in: rows copied from a spreadsheet can be pasted there.";
  const STUCK_WORDS = " saying where the file came from, with its column names but no real names, dates or values.";
  const STEPS = {send: "Sending", unpack: "Unpacking", find: "Recognising", review: "Review", saved: "Saved"};
  const KIND = {visit: ["visit", "visits"], lab: ["lab draw", "lab draws"], imaging: ["imaging study", "imaging studies"],
                procedure: ["procedure", "procedures"], study: ["report", "reports"], message: ["message", "messages"],
                appt_msg: ["appointment message", "appointment messages"], auto_msg: ["automated message", "automated messages"],
                letter: ["letter", "letters"], document: ["document", "documents"], stay: ["hospital stay", "hospital stays"],
                med: ["medication", "medications"], rx: ["pharmacy fill", "pharmacy fills"], claim: ["claim", "claims"],
                exercise: ["workout", "workouts"], immunization: ["immunization", "immunizations"]};   // #179

  function node(tag, attrs, ...kids) {
    const e = document.createElement(tag);
    for (const [k, v] of Object.entries(attrs || {})) {
      if (v == null || v === false) continue;
      if (k === "text") e.textContent = v; else if (k.startsWith("on")) e.addEventListener(k.slice(2), v); else e.setAttribute(k, v);
    }
    for (const c of kids.flat()) if (c != null) e.append(c);
    return e;
  }
  // the background behind an ⓘ at the end of a part's instructions (#280, util.js aboutWords), named for what it's about
  const about = (title, text) => aboutWords({title}, text);
  function call(path, opts) {
    opts = opts || {};
    const write = opts.method && opts.method !== "GET";
    const send = () => fetch("api/" + path, {cache: "no-store", credentials: "same-origin", ...opts,
      headers: {...(write ? {"X-Sanguity": "1", "Content-Type": "application/json"} : {}), ...opts.headers}});
    return write ? asSelf(send).then(signedOutAnswer) : send();
  }
  async function detail(r) {
    const j = await r.json().catch(() => ({}));
    return typeof j.detail === "string" ? j.detail : `The server answered ${r.status}.`;
  }
  const plural = (n, [one, many]) => `${n.toLocaleString("en-US")} ${n === 1 ? one : many}`;
  // a time's day in the person's zone, as the Timeline says it (dates.js; #1102: its source's date, a day off)
  const day = s => { const t = zParse(s); return isNaN(t) ? s : fmtD(t); };

  function host(container) {
    let h = container;
    if (typeof h === "string") h = document.querySelector(h);
    if (!h) h = document.querySelector("#import-status");
    if (!h) { h = node("section", {id: "import-status"}); (document.querySelector("main") || document.body).append(h); }
    return h;
  }

  /* the card (#281). opts {container, title, size, steps, pid}: steps, the STEPS it goes through (a zip's upload all
     of them; a file, several or a folder has nothing to unpack, #489, #497); pid, the profile it imports into (data-pid: Sources puts
     away a review for another profile once another is chosen, #490).
     -> {card, body, title, step(id, text), text(t), note(t), progress(v), end(how), focus(), hold()}. card is the whole card,
     body its job's own part (.import-job), which the rest of this file fills and calls the card (FRAMES finds its
     frame). step marks the stages before it done and shows and says text; text(t) changes the line without saying it
     (a count as it goes); note(t) adds to what's said beside the title ("2 files once unpacked"); progress(v): a
     fraction, null while there's nothing to measure (the bar moves to and fro), false for no bar; end("done") marks
     them all done, end("failed") or end("cancelled") the stage it stopped at */
  const FRAMES = new WeakMap();
  function frame(opts) {
    opts = opts || {};
    const ids = opts.steps || Object.keys(STEPS);
    const lis = ids.map(id => node("li", {}, node("span", {class: "job-dot", "aria-hidden": "true"}), STEPS[id], node("span", {class: "vh"})));
    const bar = node("progress", {class: "job-bar", max: "1", "aria-label": "Progress"});
    const now = node("p", {class: "job-now"});
    const body = node("div", {class: "import-job", tabindex: "-1"});
    const about = node("span", {class: "muted", text: opts.size || ""});
    const card = node("div", {class: "card job", "data-pid": opts.pid ?? null},
      node("div", {class: "job-hd"}, node("h3", {text: opts.title || "Import"}), about),
      node("ol", {class: "job-steps", "aria-label": "Stages"}, lis), bar, now, body);
    host(opts.container).append(card);
    let at = 0;
    const mark = (upto, how) => lis.forEach((li, i) => {
      const done = i < upto || i === upto && how === "done", bad = i === upto && how === "bad";
      li.className = done ? "done" : bad ? "bad" : i === upto ? "now" : "";
      if (i === upto && !how) li.setAttribute("aria-current", "step"); else li.removeAttribute("aria-current");
      li.firstChild.replaceChildren(...(done ? [icon("check")] : bad ? [icon("x")] : []));
      li.lastChild.textContent = done ? " (done)" : bad ? " (stopped)" : "";
    });
    const f = {card, body, title: opts.title || "Import",
      step(id, text) {
        at = Math.max(0, ids.indexOf(id));
        card.dataset.step = id;
        mark(at);
        now.hidden = false;
        if (text) sayIn(now, text, false, {say: !card.hidden});   // (said unless put away for another profile, #497)
      },
      text(t) { now.textContent = t; },
      note(t) { about.textContent = [about.textContent, t].filter(Boolean).join(" · "); },
      progress(v) {
        bar.hidden = v === false;
        if (v == null || v === false) bar.removeAttribute("value"); else bar.value = Math.max(0, Math.min(1, v));
      },
      end(how) {
        f.progress(false);
        card.dataset.step = how;
        mark(how === "done" ? ids.length - 1 : at, how === "done" ? "done" : "bad");
        now.hidden = true;
      },
      // focus on the line saying what's happening, where it was on the card's button just gone (f.held, #489)
      hold() {
        const a = document.activeElement;
        if (!f.held || a && a !== document.body && !card.contains(a)) return;
        now.tabIndex = -1;
        now.focus({preventScroll: true});
      },
      // focus to the review: from where the files were chosen or dropped (the card's own section or dialog), or from
      // nowhere in particular, not from wherever someone has gone since
      focus() {
        const a = document.activeElement, from = card.parentElement.closest("section, dialog") || card.parentElement;
        if (a && a !== document.body && !from.contains(a) || !card.checkVisibility()) return false;
        body.focus({preventScroll: true});
        card.scrollIntoView({block: "start", behavior: smoothly()});   // the card's top under the top bar (scroll-padding)
        return true;
      }};
    FRAMES.set(body, f);
    f.step(ids[0]);
    f.progress(null);
    return f;
  }
  // an import started from files already on the server: in the upload's card (frame), else in a card of its own
  // from Recognising on
  const own = opts => opts.frame || frame({container: opts.container, title: opts.title, size: opts.size, steps: ["find", "review", "saved"], pid: opts.profileId});
  /* a mark on the card for Sources (#283), on its job's own part, which its scripts look for, and on the whole card */
  const tag = (card, k, v) => { card.dataset[k] = v; const f = FRAMES.get(card); if (f) f.card.dataset[k] = v; };

  // what came in, counted as the review counts it (counted, below: a lab draw left out where there are results, #490)
  // how many tests n lab results are for, said only where it's fewer (#1103: not "5 lab results in 6 tests", nor "6 in 6")
  const forTests = (n, series) => series && series < n ? " for " + plural(series, ["test", "tests"]) : "";
  const countItems = c => counted(c).map(x => node("li", {text: plural(x.n, x.words) + (x.k === "results" ? forTests(x.n, c.series) : "")}));
  const rangeText = r => r ? (r.from === r.to ? ` from ${day(r.from)}` : ` from ${day(r.from)} to ${day(r.to)}`) : "";
  // (#1432) open when one says something of the file was left out, skipped or not read, so it's seen beside the counts
  const SAYS_LEFT_OUT = /\b(?:left out|skipped|(?:weren't|wasn't) read)\b/i;
  const notes = j => (j.warnings || []).length ? node("details", {open: !!(j.unread || j.unchecked) || j.warnings.some(w => SAYS_LEFT_OUT.test(w)) || null}, node("summary", {text: plural(j.warnings.length, ["note", "notes"]) + " from the import"}),
                                                 node("ul", {}, j.warnings.map(w => node("li", {text: w})))) : null;
  // (#1383) in a review, those marked to be looked at before Add stand open (j.check: dates read either way); the rest stay notes
  const reviewNotes = j => { const open = new Set(j.check || []), all = j.warnings || [];
    return [...all.filter(w => open.has(w)).map(w => node("p", {class: "imp-check", text: w})),
      notes({...j, warnings: all.filter(w => !open.has(w))})]; };

  /* (#1863) the files an upload set aside (aside: {upload, files}, the job's: PDFs and pictures no importer reads)
     offered as documents: where "review" under the review's notes, "over" under a failed, cancelled or saved card's words.
     Its button adds them (POST …/documents/add, as Add documents does) and the box becomes what came of it: the line
     saying what was added with the way to them (util-app.js sgAddedLine), or the server's refusal as an alert, with Add the
     others when some files weren't already here; the upload is the server's to keep or discard. Focus, when it was in
     the box, goes to what's said. -> the box, or null when nothing was set aside */
  function asideOffer(pid, aside, where) {
    if (!pid || !aside?.files?.length) return null;
    const files = aside.files, one = files.length === 1, list = files.join(", ");
    const words = node("p", {class: "imp-aside-words"});
    if (where === "review") words.append(node("b", {text: "Not part of this import:"}), one
      ? ` ${list}. It can be kept as a document instead.` : ` ${list}. They can be kept as documents instead.`);
    else words.textContent = one ? `This PDF or picture can be kept as a document instead: ${list}.`
      : `The PDFs and pictures can be kept as documents instead: ${list}.`;
    const msg = node("p", {class: "msg", role: "status", tabindex: "-1"});
    const box = node("div", {class: "imp-aside"});
    const add = async (btn, skip) => {
      const held = box.contains(document.activeElement);
      btn.disabled = true;
      msg.textContent = "Adding…";
      let r;
      try {
        r = await call(`profiles/${encodeURIComponent(pid)}/documents/add`, {method: "POST",
          body: JSON.stringify({upload: aside.upload, files, at: sgLocalAt(), skip_known: skip})});
      } catch (e) {
        msg.textContent = "Couldn't reach the server. Check the connection and try again.";
        btn.disabled = false;
        if (held) btn.focus();
        return;
      }
      const b = await r.json().catch(() => ({}));
      const said = typeof b.detail === "string" ? b.detail : `The server answered ${r.status}.`;
      if (r.ok) {
        msg.replaceChildren(...sgAddedLine(pid, b.added || []));
        for (const c of [...box.children]) if (c !== msg) c.remove();   // (msg kept in place: its live region stays)
        if (held) msg.focus();
        return;
      }
      msg.replaceChildren();
      const alert = node("p", {class: "imp-aside-alert", role: "alert", tabindex: "-1"}, signInWords(said));
      const known = r.status === 409 && Array.isArray(b.known) ? b.known : null;
      const others = known && known.length < files.length
        ? node("button", {type: "button", class: "btn", text: "Add the others", onclick: e => add(e.currentTarget, true)}) : null;
      box.replaceChildren(...[alert, others, msg].filter(Boolean));
      if (held) alert.focus();
    };
    box.append(words, node("button", {type: "button", class: "btn", text: one ? "Add as a document" : "Add as documents",
                                      onclick: e => add(e.currentTarget, false)}), msg);
    return box;
  }

  /* ---- the review (#282): what an import ready to review would add, and the choices to make before it's saved.
     jobReview(job, card) fills the card (the card's frame, its stage line and focus are the job's, above) and resolves
     with the job once it's saved (or failed) or cancelled. In it: a headline of what it brings (#1307), the format and
     the dates under it; how many are new, already here or possibly the same; a tile per kind of record in the
     Timeline's colours with a few of each; the lab names
     to match, a table whose series are typed with a list to pick from; results possibly the same as another source's
     and the duplicates, each acted on only when ticked; and a bar at the foot whose button says what it adds. */
  const KEEP = "";   // a lab name kept as a series of its own: no series has an empty name
  const unitText = u => u ? ` (${unitSaid(u)})` : "";   // (as people write it, #1103)

  // the lab names to match (#23), one row each: the series typed or picked from a list (the match made before or the
  // sure suggestion first), or left empty to keep it a series of its own; a similar name is a "Maybe" beside an empty
  // box, never chosen for the person (#546), as is a match remembered before that to check (#569). -> {part, picked, wrong, kept, put}
  function labTable(j) {
    const listed = j.labs || [];
    if (!listed.length) return {part: null, picked: () => ({}), wrong: () => null, kept: () => ({}), put: () => {}, moved: () => new Set()};
    const named = new Map((j.lab_targets || []).map(t => [t.name.toLowerCase(), t.name]));
    const exact = new Set(named.values());   // (two series may differ in letter case only: the one typed as spelled is it)
    const rows = listed.map((l, i) => {
      const id = `imp${j.id}-lab${i}`, before = l.before;
      const sure = (l.suggestions || []).filter(s => s.sure), unsure = (l.suggestions || []).filter(s => !s.sure);
      const opts = [], seen = new Set();
      const add = (value, label) => { if (seen.has(value)) return; seen.add(value); exact.add(value); named.set(value.toLowerCase(), value); opts.push(node("option", {value, label})); };
      if (before && before.target) add(before.target, "Matched as before");
      if (l.check) add(l.check.target, "Maybe: matched before, to check");   // (#569: remembered before #546, not applied)
      for (const s of [...sure, ...unsure]) add(s.name, `${s.sure ? "Suggested" : "Maybe"}: ${s.reason}`);
      for (const t of j.lab_targets || []) add(t.name, t.unit || null);
      // (#497) a row of a series saved meanwhile, whose words say where its results go when left empty: empty, so only a series
      // the person picks moves it
      const meanwhile = l.asked || l.kept_apart || l.own_chart || l.same === l.name;
      const initial = before ? before.target || KEEP : !meanwhile && sure.length ? sure[0].name : KEEP;
      const top = before ? null : sure[0] || unsure[0];
      const said = before ? (before.target == null ? "Kept separate as before." : "Matched as before.")
                 : l.check && !top?.sure ? `Maybe: ${l.check.target}, matched before by a rule Sanguity no longer uses, so it's not used until an admin checks it. Pick it from the list to match it; your choice is used for later imports too.`
                 // (saved meanwhile, #497; a name in another letter case is a series of its own, so it isn't said there)
                 : l.asked ? `This profile has a series of this name now (${l.same}), in another unit: say what these results are below, or pick another series here.`
                 : l.kept_apart ? `This profile has a series of this name now (${l.same}), in another unit: left empty, these results stay their own chart, as chosen before.`
                 : l.own_chart ? `This profile has a series of this name now (${l.same}): left empty, these results stay their own chart.`
                 : l.same === l.name ? `This profile has a series of this name now (${l.same}): left empty, its results go there.`
                 : top ? (top.sure ? `Suggested: ${top.name}, ${top.reason}.` : `Maybe: ${top.name}, ${top.reason}. Pick it from the list to match it.`)
                 : "Nothing in this profile looks like it.";
      const why = node("span", {class: before ? "before" : "why", id: id + "-why", text: said});
      const box = node("input", {type: "text", list: id + "-list", value: initial, placeholder: "A series of its own", autocomplete: "off",
                                 spellcheck: "false", "aria-label": `Series for ${l.name}`, "aria-describedby": id + "-why", "data-ref": l.ref});
      // what's typed, as a series' own name (any case), "" to keep it separate, or null when there's no such series
      const read = () => { const v = box.value.trim(); return v ? (exact.has(v) ? v : named.get(v.toLowerCase()) ?? null) : KEEP; };
      box.addEventListener("input", () => {
        if (read() !== null && box.hasAttribute("aria-invalid")) { box.removeAttribute("aria-invalid"); why.textContent = said; why.classList.remove("err"); }
      });
      box.addEventListener("change", () => {
        const bad = read() === null;
        if (bad) box.setAttribute("aria-invalid", "true"); else box.removeAttribute("aria-invalid");
        why.classList.toggle("err", bad);
        why.textContent = bad ? "No series by that name: pick one from the list, or leave it empty to keep it separate." : said;
      });
      const tr = node("tr", {"data-ref": l.ref},
        node("td", {}, node("b", {text: l.name}), unitText(l.unit), l.loinc ? node("span", {class: "loinc", text: ` · LOINC ${l.loinc}`}) : null),
        node("td", {class: "num", "data-label": "Results"}, (l.n || 0).toLocaleString("en-US")),
        node("td", {}, box, node("datalist", {id: id + "-list"}, opts), why));
      return {l, box, read, initial, tr};
    });
    // (#1103) a first import into a profile with no lab series yet: closed, each name kept as it is unless matched
    const part = node("details", {class: "imp-labs", open: j.labs_first ? null : ""},
      node("summary", {text: `${plural(listed.length, ["lab name", "lab names"])} to match` + (j.labs_first ? " (optional)" : "")}),
      node("p", {class: "howto"}, "Sanguity doesn't know these test names. Type or pick the series each belongs to, or leave it empty to keep it " +
        "separate; your choice is used for this profile's later imports from this source. ",
        about("matching lab names", "In a series, a result is charted with the same test from other labs. Only the series changes: each result keeps the " +
        "name the lab gave it. A match made before can be changed here for this import; to change it for good, and to see every match: Profile → Labs and ranges → Lab name matches.")),
      node("table", {class: "data stack"},
        node("thead", {}, node("tr", {}, node("th", {scope: "col", text: "Name from the lab"}), node("th", {scope: "col", class: "num", text: "Results"}),
                                         node("th", {scope: "col", text: "Series"}))),
        node("tbody", {}, rows.map(r => r.tr))));
    // sent, and remembered for later imports: a suggestion left chosen, or any choice changed by hand (a suggestion
    // emptied: kept separate, remembered like a match, #1097). A name matched before is sent only when changed (for this
    // import only); a box left empty beside a Maybe isn't a choice (#546, #569: one to check stays a Maybe) and isn't sent
    const picked = () => Object.fromEntries(rows.map(r => [r, r.read()]).filter(([r, v]) => v !== r.initial || (!r.l.before && r.initial !== KEEP))
      .map(([r, v]) => [r.l.ref, v === KEEP ? null : v]));
    // the first box naming no series, marked as such
    const wrong = () => { const r = rows.find(r => r.read() === null); if (r) { part.open = true; r.box.dispatchEvent(new Event("change")); } return r ? r.box : null; };
    // what's been typed, by ref, and typed again in a review drawn again (#497): a name still listed gets it back,
    // marked as naming no series only where the person's own change had marked it (#504: not one half typed)
    const kept = () => Object.fromEntries(rows.filter(r => r.box.value !== r.initial).map(r => [r.l.ref, [r.box.value, r.box.hasAttribute("aria-invalid")]]));
    const put = typed => { for (const r of rows) if (r.l.ref in typed) {
      const [v, bad] = typed[r.l.ref];
      r.box.value = v;
      if (bad) r.box.dispatchEvent(new Event("change"));
    } };
    // the rows of a unit question whose series, saved meanwhile, was filed elsewhere: it isn't about them any more
    const moved = () => new Set(rows.filter(r => r.l.asked && r.read() && r.read().toLowerCase() !== r.l.same.toLowerCase())
      .map(r => r.l.ref));
    return {part, picked, wrong, kept, put, moved};
  }

  /* (#1671) what tells a unit question's two groups of results apart, for a person to say if they're one test: their
     panels where they differ (panels: [these', the others'], "" for none), codes of their source, names in two letter
     cases; and, for an exact pair any of it leaves open (never sure), that a choice is needed before act (typing in's too) */
  function unitDiffers(x, act) {
    const [these, others] = x.panels || [];
    return [!x.panels ? null : these && others ? `These results are from “${these}”, the others from “${others}”.`
        : these ? `These results are from “${these}”; the others name no panel.` : `These results name no panel; the others are from “${others}”.`,
      x.codes ? "Their source gives the two different codes." : null,
      x.cased ? `Their names differ in letter case: “${x.name}” and “${x.test}”.` : null,
      unitNeeds(x) ? `They may be two tests, so choose before ${act}.` : null].filter(Boolean).join(" ");
  }
  const unitNeeds = x => x.exact && !x.sure;   // to be answered, nothing picked for the person
  const unitConverts = x => x.exact ? `Sanguity converts ${x.unit} to ${x.to_unit} exactly.` : "Sanguity converts only by exact, fixed factors, and has none between these.";

  /* (needs-a-look 5, #1648) a test's results in another unit than its chart's, one fieldset each: two units within this
     upload that Sanguity converts exactly, Chart them together (picked, as a sure suggestion is, only where nothing tells
     the two apart: unitDiffers; else one has to be picked) or Keep them apart;
     else Keep them as their own chart, the same unit written another way (only where Sanguity can't tell the two
     apart: may_alias) or another test (one offered). One left unchosen is kept as its own chart. -> {part, picked,
     wrong, kept, put} */
  function unitTable(j) {
    const listed = j.units || [];
    if (!listed.length) return {part: null, picked: () => ({}), wrong: () => null, kept: () => ({}), put: () => {}};
    const rows = listed.map((x, i) => {
      const name = `imp${j.id}-unit${i}`, what = `${x.test} in ${x.unit}`;
      const radio = (value, words, on) => {
        const inp = node("input", {type: "radio", name, value, "data-ref": `${x.ref}:${value}`});
        if (on) inp.checked = true;
        return node("label", {class: "check"}, inp, words);
      };
      const pick = !x.exact && (x.targets || []).length ? node("select", {"aria-label": `The test the results of ${what} are`},
        node("option", {value: "", text: "Pick a test"}),
        ...x.targets.map(t => node("option", {value: t.name, text: t.unit ? `${t.name} (${t.unit})` : t.name}))) : null;
      const li = node("li", {"data-ref": x.ref},
        node("b", {text: `${x.test} · ${plural(x.n || 0, ["result", "results"])} in ${x.unit}`}),
        node("span", {class: "why", text: [x.same === "profile" ? `This profile charts ${x.test} in ${x.to_unit}, the same unit.`
          : x.same ? `This import has ${x.test} in ${x.to_unit} too, the same unit written another way.`
          : (x.kind === "split" ? `This import has ${x.test} in ${x.to_unit} too. ` : `This profile charts ${x.test} in ${x.to_unit}. `) + unitConverts(x),
          unitDiffers(x, "adding")].filter(Boolean).join(" ")}),
        node("fieldset", {class: "src-unit-pick"}, node("legend", {class: "vh", text: `What are the results of ${what}?`}),
          ...(x.exact ? [radio("together", `Chart them together with ${x.test}`, !unitNeeds(x)), radio("apart", `Keep them as their own chart, “${x.apart}”`)]
            : [radio("apart", `Keep them as their own chart, “${x.apart}”`),
               x.may_alias ? radio("alias", `They're the same unit as ${x.to_unit}, written another way`) : null,
               pick ? node("div", {class: "src-unit-other"}, radio("other", "They're another test:"), pick) : null])));
      const row = {x, li, pick, name, touched: false};
      li.addEventListener("change", () => { row.touched = true; });
      if (pick) pick.addEventListener("change", () => { if (pick.value) li.querySelector('input[value="other"]').checked = true; });
      row.read = () => { const c = li.querySelector(`input[name="${name}"]:checked`);
        return c ? (c.value === "other" ? {choice: "other", target: pick.value} : {choice: c.value}) : null; };
      return row;
    });
    const part = node("details", {class: "imp-units", open: ""},
      node("summary", {text: `${plural(listed.length, ["test", "tests"])} in another unit`}),
      node("p", {class: "howto"}, "These results are in another unit than their test's chart. Choose what each is; your choice is used for " +
        "this profile's later imports too. " + (listed.every(unitNeeds) ? "" : listed.some(unitNeeds)
          ? "One left unchosen is kept as its own chart, unless it says to choose. " : "One left unchosen is kept as its own chart. "),
        about("tests in another unit", "Sanguity converts only by exact, fixed factors, never an estimate. Results in a unit with no such factor " +
        "to their test's chart are kept as a chart of their own, named for their unit, until you say what they are: here, or later in Sources → Waiting for you.")),
      node("ul", {}, rows.map(r => r.li)));
    const picks = rs => Object.fromEntries(rs.map(r => [r.x.ref, r.read()]).filter(([, v]) => v));
    // (moved, labTable's: a question all of whose rows were filed elsewhere is neither asked nor answered)
    const open = moved => rows.filter(r => !(r.x.of ? r.x.of.map(i => "s:" + i) : ["s:" + r.x.ref.slice(2)]).every(s => moved.has(s)));
    const picked = moved => picks(open(moved)), kept = () => picks(rows.filter(r => r.touched));   // (one picked for the person isn't put back in a review drawn again)
    // what stops Add, [what's said, where to choose], the part opened: another test picked with no test chosen, or one to be answered that isn't
    const wrong = moved => {
      const r = open(moved).find(r => r.read() ? r.read().choice === "other" && !r.pick.value : unitNeeds(r.x));
      if (!r) return null;
      part.open = true;
      return r.read() ? ["Pick the test they are first.", r.pick] : [`Choose what the results of ${r.x.test} in ${r.x.unit} are first.`, r.li.querySelector("input")];
    };
    const put = had => { for (const r of rows) { const v = had[r.x.ref]; if (!v) continue;
      const c = r.li.querySelector(`input[name="${r.name}"][value="${CSS.escape(v.choice)}"]`);
      if (c) { c.checked = true; r.touched = true; }
      if (r.pick && v.target && [...r.pick.options].some(o => o.value === v.target)) r.pick.value = v.target; } };
    return {part, picked, wrong, kept, put};
  }

  // results that look like ones already in the profile from another source (#96): flagged, never merged unless ticked
  // when each was taken, in the person's zone and date format, its time kept whole (dates.js, #522: not the browser's)
  const when = t => { t = String(t); const ms = zParse(t); if (!isFinite(ms)) return t;
    return t.length === 10 || /T(00:00|12:00):00$/.test(t) ? fmtD(ms) : fmtDT(ms); };
  const valueText = x => `${x.value} ${unitSaid(x.unit) || ""}`.trim();   // (as people write it, #1103)
  function sameChoices(j) {
    const listed = j.possible || [];
    if (!listed.length) return {part: null, picked: () => [], tick: () => {}};
    const boxes = [];
    const part = node("details", {class: "imp-same", open: ""},
      node("summary", {text: `${plural(listed.length, ["result", "results"])} possibly in the profile already, from another source`}),
      node("p", {class: "howto"}, "Each of these has the same test, time and value as a result another source brought. " +   // (#855: exact copies, #825)
        "Exact copies (the same lab, unit, time and value) show once on their own; tick the others that are the same result to show them once. ",
        about("results shown once", "Values are compared with their units converted. A result shown once lists both sources, and you can undo the link " +
        "later from the result's panel.")),
      node("ul", {}, listed.map(x => {
        const b = node("input", {type: "checkbox", value: x.ref, "aria-label": `Same result: ${x.name} ${valueText(x)}`});
        boxes.push(b);
        return node("li", {"data-ref": x.ref}, node("label", {}, b, " Same result"),
          node("span", {}, node("b", {text: x.name}), ` ${valueText(x)} · ${when(x.t)} · from ${j.label || j.importer}`),
          node("span", {class: "why", text: `Possibly the same result as ${x.other.name} ${valueText(x.other)} · ${when(x.other.t)} · from ${x.other.label || "another import"}`}));
      })));
    return {part, picked: () => boxes.filter(b => b.checked).map(b => b.value),
            tick: refs => { for (const b of boxes) if (refs.includes(b.value)) b.checked = true; }};   // drawn again (#497)
  }

  /* how many records are already here: one count for the bar and the list (#490), a lab draw left out where there
     are results, as what's new leaves it out (counted, below): they're its */
  const draws = j => (j.total || j.counts || {}).results > 0;
  const hereCount = j => { const d = j.duplicates || {};
    return Math.max(0, (d.events || 0) - (draws(j) ? (d.kinds || {}).lab || 0 : 0) + (d.results || 0) + (d.other || 0)); };
  // ...and with a wearable's data there already (#500): the bar's count, and the list's (#504)
  const allHere = j => { const w = (j.duplicates || {}).watch || {}; return hereCount(j) + [...WATCH].reduce((a, k) => a + (w[k] || 0), 0); };
  /* lab results already here that this file adds again (#846: the server's preview.find "copies"), in the bar as already
     here, and said under it by what each brings (#868, "brings"): its report's range, its flag, or its row in the file's
     own lab day (which said "with its report's range and flag" of a file that printed neither) */
  const copiesHere = j => (j.duplicates || {}).copies || 0;
  const copiesLine = j => {
    const n = copiesHere(j), b = (j.duplicates || {}).brings || {};
    if (!n) return null;
    const said = [["range", "with its report's range"], ["flag", "with its report's flag"]].filter(([k]) => b[k]), kinds = said.length + (b.row ? 1 : 0);
    const lost = said.length ? ", so neither report's is lost" : "", row = ", to go with its own lab day";
    return node("p", {class: "hint imp-copies", text: `${cap(plural(n, ["lab result", "lab results"]))} already here ${n === 1 ? "is" : "are"} added again from this file` +
      (kinds > 1 ? ": " + said.map(([k, w]) => `${b[k]} ${w}`).join(" and ") + lost + (b.row ? `, and ${b.row}${row.slice(1)}` : "")
        : said.length ? " " + said[0][1] + lost : b.row ? row : lost || ", so neither report's is lost") + "."});
  };
  /* lab results already here that their source sends again, saying something else of their range and flag: updated in
     place (#869, the server's "updates"), in the bar as already here, and said under it */
  const updatesHere = j => (j.duplicates || {}).updates || 0;
  const updatesLine = j => { const n = updatesHere(j); return n ? node("p", {class: "hint imp-updates", text: `${cap(plural(n, ["lab result", "lab results"]))} ` +
    `already here from the same source ${n === 1 ? "is" : "are"} updated with the value, range and flag this file gives now, not added again.`}) : null; };
  /* records here of any kind that their source sends again saying something else (#920, the server's "changed": a
     medication stopped, a problem resolved, a claim processed): updated in place, said by kind */
  const changedHere = j => ((j.duplicates || {}).changed || {}).n || 0;
  const changedLine = j => {
    const n = changedHere(j), k = Object.entries(((j.duplicates || {}).changed || {}).kinds || {});
    if (!n) return null;
    const said = k.map(([kind, m]) => plural(m, KIND[kind] || LISTED[kind] || [kind, kind]));
    return node("p", {class: "hint imp-updates", text: `${cap(said.length > 1 ? said.slice(0, -1).join(", ") + " and " + said.at(-1) : said[0])} ` +
      `already here from the same source ${n === 1 ? "is" : "are"} updated with what this file says of ${n === 1 ? "it" : "them"} now, not added again.`});
  };
  // what saving it only updates (#869 results, #920 records, less those ticked to leave out: left, #955), in the button's
  // words: "Update 4 lab results", "Update 3 records"
  const updateWords = (j, left = 0) => { const r = updatesHere(j), n = r + changedHere(j) - left;
    return n ? "Update " + plural(n, !changedHere(j) ? ["lab result", "lab results"] : ["record", "records"]) : null; };
  /* (#955) each record here this file updates in place, by name, with what it changes (the server's changed.items:
     [field, as it is, as it'd be]), and a box to leave it as it is ("x:" refs, sent with the duplicates kept) */
  const FIELD = {title: "name", sub: "summary", t: "date", end: "end", date: "date", status: "status", who: "who", where: "where",
    dx: "diagnosis", instructions: "instructions", billed: "billed", paid: "paid by insurance", owe: "you owe", note: "note"};
  const fieldSaid = (f, v) => !v ? "none" : ["t", "end", "date"].includes(f) && /^\d{4}-\d{2}-\d{2}/.test(v) ? day(v.slice(0, 10)) : v;
  function changeChoices(j) {
    // the lab results it updates come first, then the records; and those left as they are, this file being the older,
    // each updated only where ticked (server: preview._results_said)
    const d = j.duplicates || {}, older = d.older || [], boxes = new Map();
    const items = [...(d.updated || []), ...((d.changed || {}).items || [])];
    const list = its => node("ul", {}, its.map(it => {
        const b = node("input", {type: "checkbox", value: it.ref});
        boxes.set(it, b);
        const kind = it.kind === "results" ? "lab result" : (KIND[it.kind] || LISTED[it.kind] || [it.kind])[0];
        const what = (it.what || []).map(([f, was, now]) => `${FIELD[f] || f.replace(/_/g, " ")}: ${fieldSaid(f, was)} → ${fieldSaid(f, now)}`).join("; ");
        return node("li", {}, node("label", {}, b, " ", node("span", {class: "d"}, it.t ? keepDates(day(it.t)) : "Undated"), " ",
          `${kind}: ${it.title}`, what ? ` · ${what}` : "", it.unsure ? " · nothing says which is newer" : ""));
      }));
    const newer = items.length ? node("details", {class: "imp-changes", open: ""},
      node("summary", {text: `Updated from this file: ${plural(items.length, ["record", "records"])}, unless ticked`}),
      node("p", {class: "hint", text: "Each is updated with what this file says of it now; what it leaves out stays as it is. Tick any to leave it as it is."}),
      list(items)) : null;
    const left = older.length ? node("details", {class: "imp-changes", open: ""},
      node("summary", {text: `Left as they are: ${plural(older.length, ["lab result", "lab results"])}, unless ticked`}),
      node("p", {class: "hint", text: "This file says something else of these, but what's here looks newer. Tick any to use what this file says."}),
      list(older)) : null;
    const part = newer && left ? node("div", {}, newer, left) : newer || left;
    const picked = () => [...boxes].filter(([, b]) => b.checked).map(([it]) => it.ref);
    // how many fewer it updates for the boxes ticked: one left as it is, less one updated all the same
    const less = () => [...boxes].reduce((n, [it, b]) => n + (!b.checked ? 0 : it.ref.startsWith("u:") ? -1 : 1), 0);
    const tick = refs => { for (const [it, b] of boxes) if (refs.includes(it.ref)) b.checked = true; };
    return {part, picked, tick, less};
  }
  // what saving it does, in the button's words: "update" where it updates results here and adds nothing ("Update 4 lab
  // results", #869), else "add" (it said "until you add it with the button" beside "Update 4 lab results")
  const saveVerb = j => !j.restores && !addWords(j.counts || {}) && updateWords(j) ? `update the ${changedHere(j) ? "records" : "results"}` : "add it";
  // the duplicates of what the profile has (#22): skipped, each with a box to add it again anyway; a series' results
  // dated from the first to the last (#490), a lab draw not offered beside its own results
  function dupChoices(j) {
    const d = j.duplicates || {items: []}, n = hereCount(j), all = allHere(j), boxes = new Map();
    const items = (d.items || []).filter(it => !(it.kind === "lab" && draws(j)));   // a draw goes with its results
    const watch = watchHere(d.watch);   // a wearable's days and workouts there already (#497), named after the list
    const dups = plural(all, ["duplicate", "duplicates"]);
    const part = items.length ? node("details", {class: "imp-dups"},
      node("summary", {text: `Already here: ${dups}, skipped unless ticked`}),
      node("p", {class: "hint", text: "These are in the profile already. Tick any you want added again anyway; an allergy, problem or " +
        "appointment already in its lists isn't added twice."}),
      node("ul", {}, items.map(it => {
        // an entry of the profile's lists has no ref (#497): named, with no box
        const b = it.ref ? node("input", {type: "checkbox", value: it.ref}) : node("span", {class: "imp-dup-none"});
        if (it.ref) boxes.set(it, b);
        const kind = (KIND[it.kind] || LISTED[it.kind] || [it.kind])[0];
        const what = it.kind === "results" ? plural(it.n || 0, ["lab result", "lab results"]) + ": " + it.title
                   : it.title.toLowerCase().startsWith(kind + ":") ? it.title : kind + ": " + it.title;   // ("Allergy: Peanuts" says so)
        const when = it.t ? keepDates(it.to && day(it.to) !== day(it.t) ? `${day(it.t)} – ${day(it.to)}` : day(it.t)) : "Undated";
        return node("li", {}, node(it.ref ? "label" : "span", {}, b, " ", node("span", {class: "d"}, when), " ", what));
      })),
      d.more ? node("p", {class: "hint", text: `…and ${d.more.toLocaleString("en-US")} more.`}) : null,
      watch ? node("p", {class: "hint", text: `Of these, not listed and always skipped: ${watch}.`}) : null)
      : all ? node("p", {class: "hint imp-dups-line", text: !n ? `Already here, skipped: ${watch}.` : `Already here: ${dups}, skipped` + (watch ? `, ${watch} among them.` : ".")})
      : null;
    // (.imp-dups-line: the one line said where there's no list, named so it's found wherever it sits in the review)
    // what the ticked ones add, by count key: a result's n results, an event one of its kind
    const ticked = () => items.filter(it => boxes.get(it)?.checked);
    // the boxes ticked, by ref, and ticked again in a review drawn again (#497)
    const kept = () => ticked().map(it => it.ref);
    const tick = refs => { for (const [it, b] of boxes) if (refs.includes(it.ref)) b.checked = true; };
    return {part, picked: kept, ticked, kept, tick};
  }
  // the profile-wide lists' entries a duplicate can be (#497)
  const LISTED = {allergy: ["allergy", "allergies"], problem: ["problem or diagnosis", "problems or diagnoses"],
                  upcoming: ["upcoming appointment", "upcoming appointments"], family: ["family history entry", "family history entries"],
                  "outOfPocket.payments": ["payment", "payments"]};   // (#1163) one already here
  // what a Sanguity export brings besides its records (#589: its corrections, journal, medication log and reminders),
  // to be put back (the review) or put back (done): a line, or null when it brings none
  const RESTORED = [["corrections", ["correction", "corrections"]], ["journal", ["journal entry", "journal entries"]],
    ["photos", ["photo", "photos"]], ["doses", ["logged dose", "logged doses"]], ["reminders", ["medication reminder", "medication reminders"]],
    ["medEntries", ["medication you added or changed", "medications you added or changed"]],   // (#1091)
    ["supply", ["medication's supply settings", "medications' supply settings"]],   // (refill 3 Q10, #1667)
    ["costPlans", ["plan year", "plan years"]], ["costBills", ["bill", "bills"]],
    ["familyEntries", ["family history entry you added or hid", "family history entries you added or hid"]],   // (#1127, #1128)
    ["insurance", ["insurance plan", "insurance plans"]],   // (#1137)
    ["followups", ["follow-up", "follow-ups"]],   // (#1138)
    ["requests", ["records request", "records requests"]],   // (#1133)
    ["appeals", ["appeal of a claim or dispute of a bill", "appeals of claims and disputes of bills"]],   // (#1673)
    ["prep", ["question or note for a visit", "questions and notes for visits"]],   // (visit-prep 8, #1668)
    ["docCatalog", ["document's details", "documents' details"]], ["docTags", ["document tag", "document tags"]],   // (#1401)
    ["docLinks", ["link between a document and a record", "links between documents and records"]],   // (documents 3b)
    ["docRules", ["document rule", "document rules"]]];   // (documents 4)
  // the corrections, and the changes to medications (meds: how many of those listed), go with the import's Undo, but for any
  // changed since (server/brought.py); back: whether a saved one's corrections do (its takes_back: none for one saved
  // before that was kept), true in a review
  function restoredLine(r, done, back = true, meds = 0) {
    const said = RESTORED.filter(([k]) => (r || {})[k] > 0).map(([k, words]) => plural(r[k], words));
    if (!said.length) return null;
    const list = said.length > 1 ? said.slice(0, -1).join(", ") + " and " + said.at(-1) : said[0];
    const fixes = back ? r.corrections || 0 : 0, n = fixes + (meds || 0), all = RESTORED.reduce((s, [k]) => s + (r[k] > 0 ? r[k] : 0), 0);
    const go = [fixes && (fixes === 1 ? "the correction" : "the corrections"), meds && (meds === 1 ? "the change to a medication" : "the changes to medications")].filter(Boolean);
    const undo = !n ? "keeps them" : n === all ? (done ? `takes ${n === 1 ? "it" : "them"} back, unless changed since` : "takes back what it put in, unless changed since")
      : `keeps them, but for ${go.join(" and ")}, which ${n === 1 ? "goes with it unless it was" : "go with it unless they were"} changed since`;
    return node("p", {class: "hint", text: done ? `Put back from the export: ${list}. They belong to the profile, ${n ? "and" : "so"} undoing this import ${undo}.`
      : `From the export, put back with the records: ${list}. What this profile has already is left as it is; undoing the import ${undo}.`});
  }
  // which of them change records that are here (server/corrected_here.py): the first few in words, "to"
  // what the record becomes (a title, a day, a category), and how many more
  const CATEGORY = {visit: "Visits", contact: "Chart activity", procedure: "Procedures", imaging: "Imaging", study: "Reports & studies",
    message: "Messages", appt_msg: "Appointment messages", auto_msg: "Automated messages", letter: "Letters", document: "Documents"};
  const CORRECTS = {med_hide: (x, it) => `hides the medication ${it}`, med_stop: (x, it) => `marks the medication ${it} stopped${x.t ? ` on ${day(x.t)}` : ""}`,
    med_status: (x, it) => `marks the medication ${it} as “${x.to}”${x.t ? ` on ${day(x.t)}` : ""}`,
    med_again: (x, it) => `marks the medication ${it} as taken again from ${day(x.t)}`,
    med_change: (x, it) => x.to ? `renames the medication ${it} to “${x.to}”` : `changes the medication ${it}`, med_supply: (x, it) => `changes the supply settings of ${it}`,
    unit_alias: (x, it) => `charts ${it} in ${x.unit} together with ${x.to}, as the same unit`, unit_apart: (x, it) => `keeps ${it} in ${x.unit} on a chart of its own`,
    hide: (x, it) => `hides ${it}${x.t ? `, ${day(x.t)}` : ""}`, merge: (x, it) => `merges ${it} into “${x.to}”`,
    same: (x, it) => `shows ${it} once, as the same result as another`, date: (x, it) => `changes the date of ${it}${x.t ? ` from ${day(x.t)}` : ""} to ${day(x.to)}`,
    result_day: (x, it) => `moves the result of ${it} from ${day(x.t)} to ${day(x.to)}`,
    kind_rule: (x, it) => `moves ${plural(x.n || 1, ["entry", "entries"])} named ${it} to ${CATEGORY[x.to] || x.to}`,
    kind: (x, it) => `moves ${it} to ${CATEGORY[x.to] || x.to}`, not_stay: (x, it) => `marks ${it} as not a hospital stay${x.to ? ` and renames it to “${x.to}”` : ""}`,
    rename: (x, it) => `renames ${it} to “${x.to}”`, refiled: (x, it) => `charts ${it} under “${x.to}”`, mark: (x, it) => `changes how Costs counts ${it}`};
  function correctsLine(c) {
    const items = (c?.items || []).filter(x => Object.hasOwn(CORRECTS, x.do));
    if (!items.length) return null;
    const said = items.map(x => CORRECTS[x.do](x, `“${x.title || "Untitled"}”`)), more = c.n - items.length;
    return node("p", {class: "hint imp-corrects", text: `${c.n.toLocaleString("en-US")} of the corrections${items[0].do.startsWith("med_") ? " and changes to medications" : ""} ${c.n === 1 ? "changes a record" : "change records"} you have already: `
      + said.join("; ") + (more > 0 ? `, and ${more.toLocaleString("en-US")} more.` : ".")});
  }
  // (#2139) the schedules here that end by what the export brings, every one named (server/corrected_here.py schedules)
  function schedulesLine(items) {
    if (!items?.length) return null;
    const one = x => {
      const it = `“${x.title}”`, stop = x.reminds ? "stop" : "stops", when = x.t ? ` after ${day(x.t)}` : x.from ? ` until ${day(x.from)}` : "";
      return x.to ? `The schedule of ${it} stays under that name, not “${x.to}”${x.reminds ? ", so its reminders stop" : ""}.`
        : `${x.some ? (x.reminds ? "Some reminders" : "Part of the schedule") : x.reminds ? "The reminders" : "The schedule"} of ${it} ${stop}${when}.`;
    };
    const said = items.filter(x => !x.left).map(one), left = items.filter(x => x.left).map(one);
    if (left.length) said.push("If you leave the records it updates as they are:", ...left);
    return node("p", {class: "hint imp-schedules", text: `${said.join(" ")} Undoing the import brings them back.`});
  }
  // (visit-prep 8) the uploader's own Only me questions and notes put back, which only they are told of, and what of
  // them couldn't be read (prepOwnNote): theirs, not the profile's, so said apart from restoredLine's
  function ownLine(j) {
    const n = (j.restored || {}).prepOwn;
    return [n > 0 ? node("p", {class: "hint", text: `Put back for you alone: ${plural(n, ["question or note for a visit that only you see",
      "questions and notes for visits that only you see"])}. Undoing this import keeps them.`}) : null,
      j.prepOwnNote ? node("p", {class: "hint", text: j.prepOwnNote}) : null];
  }
  // (re-review N1) an export's visit prep items past what a profile keeps, left out: on its review (restores) and result
  function prepLeftLine(r, most) {   // most: the server's (prepMost, visitprep.ALL_ITEMS_MOST)
    const n = (r || {}).prepLeft;
    return n > 0 ? node("p", {class: "hint", text: `${plural(n, ["question or note for a visit was", "questions and notes for visits were"])
      } left out` + (most > 0 ? `: a profile keeps at most ${most.toLocaleString("en-US")} of them.` : ".")}) : null;
  }
  // an export's plan years that overlap one here, left out: on its result
  const plansLeftLine = r => (n => n > 0 ? node("p", {class: "hint", text: `${plural(n, ["plan year", "plan years"])} from the export left out, as ${
    n === 1 ? "it overlaps one" : "they overlap ones"} this profile has: plan years can't overlap.`}) : null)((r || {}).costPlansLeft);
  // (#1899) an export's document links left out, said on a saved import's result and under a cancelled card's words
  function droppedLine(n) {
    if (!(n > 0)) return null;
    const words = plural(n, ["link between a document and a record was", "links between documents and records were"]);
    return node("p", {class: "hint imp-links-dropped", text: `${words} left out because ${n === 1 ? "its record wasn't" : "their records weren't"} in the file.`});
  }
  // what of a wearable's data is there already, in words ("2 days of activity data and 1 workout"), or ""
  function watchHere(w) {
    const said = EXTRA.filter(([k]) => (w || {})[k] > 0).map(([k, words]) => plural(w[k], words));
    return said.length > 1 ? said.slice(0, -1).join(", ") + " and " + said.at(-1) : said[0] || "";
  }

  // what an import brings besides events, in the order the counts are listed: [count key, words, icon, colour]: a
  // kind's colour, or the data's neutral grey as CATS gives the kinds without one (--other, #1265)
  // (#179 the profile's lists, #182 ECGs, #223 an Apple Health export's readings and cycle records)
  const UPDATED = ["lab result updated", "lab results updated"];   // (#869: counts' "updated", once saved)
  const CHANGED = ["record updated", "records updated"];   // (#920: counts' "changed", once saved)
  const EXTRA = [["results", ["lab result", "lab results"], "test-tube-diagonal", "var(--c-lab)"],
    ["documents", ["attached file", "attached files"], "file-text", OTHER],
    ["allergies", ["allergy", "allergies"], "triangle-alert", OTHER],
    ["problems", ["problem or diagnosis", "problems or diagnoses"], "clipboard", OTHER],
    ["upcoming", ["upcoming appointment", "upcoming appointments"], "calendar", "var(--c-visit)"],
    ["payments", ["payment", "payments"], "banknote", OTHER],   // a payments spreadsheet's, for Costs (#1163)
    ["family", ["family history entry", "family history entries"], "users", OTHER],   // a relative's (#1201: jobs.summarise)
    ["watch_days", ["day of activity data", "days of activity data"], "watch", OTHER],
    ["workouts", KIND.exercise, "dumbbell", OTHER],
    ["ecgs", ["ECG recording", "ECG recordings"], "activity", OTHER],
    ["rhythm", ["irregular rhythm notification", "irregular rhythm notifications"], "activity", OTHER],
    ["bp_readings", ["blood pressure reading", "blood pressure readings"], "heart-pulse", OTHER],
    ["temp_readings", ["body temperature reading", "body temperature readings"], "gauge", OTHER],
    ["glucose_readings", ["glucose meter reading", "glucose meter readings"], "droplet", OTHER],
    ["cgm_days", ["day of CGM readings", "days of CGM readings"], "droplet", OTHER],
    ["heights", ["height, offered for About this person", "heights, offered for About this person"], "ruler", OTHER],
    ["cycle", ["cycle tracking record", "cycle tracking records"], "droplet", "var(--c-cycle)"],
    ["updated", UPDATED, "test-tube-diagonal", "var(--c-lab)"],   // results here updated in place (#869), once saved
    ["changed", CHANGED, "pencil", OTHER]];   // records here updated in place (#920), once saved
  const RECORDS = new Set(["results", "allergies", "problems", "upcoming", "payments", "family"]);   // besides events: what's a record
  // a wearable's (the server's jobs._watch_counts), counted in the review's bar beside the records (#500)
  const WATCH = new Set(["watch_days", "workouts", "ecgs", "rhythm", "bp_readings", "temp_readings", "glucose_readings", "cgm_days", "heights", "cycle"]);
  // the counts c, each {k, n, words, mark, tone, record}: events by kind, most first (a lab draw left out where there are
  // results: they're its), then EXTRA's
  function counted(c) {
    const kinds = c.kinds || {};
    const ev = Object.entries(kinds).filter(([k, n]) => n > 0 && k !== "labitem" && !(k === "lab" && c.results)).sort((a, b) => b[1] - a[1])
      .map(([k, n]) => ({k, n, words: KIND[k] || [k, k], mark: () => kindIcon(k), tone: (CAT_OF[k] || {}).color || OTHER, record: true}));
    return ev.concat(EXTRA.filter(([k]) => c[k] > 0 && !(k === "workouts" && kinds.exercise))
      .map(([k, words, ic, tone]) => ({k, n: c[k], words, mark: () => icon(ic), tone, record: RECORDS.has(k)})));
  }
  /* where what an import saved (its counts, c) is, each [tab, words], as What's new says it (news.js newsLinks): readings
     taken at home and a phone's or watch's days are on Body and activity, not in the timeline */
  const ON_BODY = new Set(["watch_days", "bp_readings", "temp_readings", "glucose_readings", "cgm_days"]);
  const importLinks = c => {
    const all = counted(c), body = all.some(x => ON_BODY.has(x.k));
    return [(!body || all.some(x => !ON_BODY.has(x.k))) && ["timeline", "See them on the timeline"], body && ["health", "See the readings"]].filter(Boolean);
  };
  const cap = s => s.charAt(0).toUpperCase() + s.slice(1);
  // a kind's icon in its colour, by its colour attribute (SVG's presentation of color: the CSS's currentColor, .imp-k)
  const toned = (i, c) => { i.classList.add("imp-k"); i.setAttribute("color", c); return i; };

  /* a tile per kind, as the Overview's (#1307): its icon in the kind's colour and its name, the count, a one-line hint,
     and a few of what's new of it (the job's samples, latest first) as small dated rows of the ledger (.ov-row). In a
     narrow card (a phone) the tiles are compact, two a row: the rows give way to the hint of the latest one's day, so
     the counts and the split fit about one screen (app.css) */
  function tiles(j) {
    const c = j.counts || {}, s = j.samples || {}, list = counted(c);
    if (!list.length) return null;
    const rows = k => k === "results" ? (s.results || []).map(r => [r.t, `${r.name} ${valueText(r)}`])
      : (k in (s.events || {}) ? s.events[k] : s[k] || []).map(r => [r.t, r.title]);
    return node("div", {class: "imp-kinds"}, node("div", {class: "tiles imp-tiles"}, list.map(x => {
      const some = rows(x.k).filter(r => r[1]), latest = some.find(r => r[0]);
      const tests = x.k === "results" ? [forTests(x.n, c.series).trim(), (c.kinds || {}).lab ? "from " + plural(c.kinds.lab, KIND.lab) : ""].filter(Boolean).join(", ") : "";
      return node("div", {class: "tile"},
        node("span", {class: "lbl"}, toned(x.mark(), x.tone), node("span", {text: cap(x.words[x.n === 1 ? 0 : 1])})),
        node("span", {class: "val", text: x.n.toLocaleString("en-US")}),
        tests ? node("span", {class: "delta", text: tests}) : null,
        latest ? node("span", {class: "delta imp-latest", text: (x.n > 1 ? "Latest " : "") + day(latest[0]).replace(/ /g, "\u00a0")}) : null,   // (its day kept whole; "Latest" on a line above it where both don't fit: text at 200% at 320 px, #753, #1316)
        some.length ? node("ul", {class: "imp-rows"}, some.map(([t, what]) => node("li", {class: "ov-row still"},
            node("span", {class: "r", text: t ? day(t) : ""}), node("span", {class: "n plain", text: what})))) : null,
        some.length && x.n > some.length ? node("p", {class: "more", text: `and ${(x.n - some.length).toLocaleString("en-US")} more`}) : null);
    })));
  }

  /* how many records are new, already here or possibly the same as another source's: [key, n, words] each. A wearable's
     data counts beside them (#500: a later export's new day and workout, and those it has already) */
  function splitParts(j) {
    const c = j.counts || {}, same = (j.possible || []).length, copies = copiesHere(j);
    const records = counted(c).filter(x => x.record || WATCH.has(x.k)).reduce((a, x) => a + x.n, 0);
    const here = allHere(j) + copies + updatesHere(j) + changedHere(j);   // (updated in place, #869, #920: not in what's new)
    return {records, parts: [["new", Math.max(0, records - same - copies), "new"], ["here", here, "already here"], ["same", same, "possibly the same"]]};
  }
  /* ...drawn by the chart kit as one stacked bar and its key (#1307): what's new in the first sequential data step,
     what's here already in --muted, what's possibly the same in the warning colour (a thing to see to below); never the
     controls' --accent */
  const SPLIT = {new: "var(--seq1)", here: "var(--muted)", same: "var(--warn)"};
  function split(j) {
    const {parts} = splitParts(j), box = ckStack(parts.map(([k, n, words]) => [n, SPLIT[k], words]), {cls: "imp-split"});
    box?.querySelectorAll(".legend>li").forEach((s, i) => s.classList.add(parts[i][0]));   // (each key's part by its name: .new, .here, .same)
    return box;
  }

  /* the review's headline (#1307): what the upload brings, from the counts and the split. "19 new records: 11 lab
     results, 2 medications, 2 visits and 4 others; none already in this profile". The kinds are the records counted
     most first, four named, else three and the rest summed; then what's already here and possibly the same.
     Where some of what it brings is a copy or possibly the same, so fewer are new than it brings, it says both. Where
     nothing's new, what there is already */
  function headline(j) {
    const {records, parts} = splitParts(j), [nw, here, same] = parts.map(p => p[1]);
    const list = j.new ? counted(j.counts || {}).filter(x => x.record || WATCH.has(x.k)).sort((a, b) => b.n - a.n) : [];
    if (!list.length || !records) return here ? `Nothing new: ${plural(here, ["record", "records"])} already in this profile` : "Nothing new to add";
    const named = (list.length > 4 ? list.slice(0, 3) : list).map(x => plural(x.n, x.words).replace(" ", "\u00a0"));   // (a count kept with its word)
    if (list.length > 4) named.push(plural(list.slice(3).reduce((a, x) => a + x.n, 0), ["other", "others"]).replace(" ", "\u00a0"));
    const kinds = named.length > 1 ? named.slice(0, -1).join(", ") + " and " + named.at(-1) : named[0];
    const tail = [here ? `${here.toLocaleString("en-US")} already in this profile` : "", same ? `${same.toLocaleString("en-US")} possibly the same as another source's` : ""].filter(Boolean);
    const rest = tail.length ? tail.join(" and ") : "none already in this profile";
    return nw === records ? `${plural(nw, ["new record", "new records"])}: ${kinds}; ${rest}`
      : `${plural(records, ["record", "records"])} in this upload: ${kinds}; ${nw.toLocaleString("en-US")} new, ${rest}`;
  }

  // the button's words: what it adds (#282), "Add 6 lab results", or null when it adds nothing
  function addWords(c) {
    const list = counted(c).filter(x => x.k !== "documents");
    if (!list.length) return null;
    if (list.length === 1) return "Add " + plural(list[0].n, list[0].words);
    const records = list.filter(x => x.record);
    return records.length === list.length ? "Add " + plural(records.reduce((a, x) => a + x.n, 0), ["record", "records"]) : "Add all of this";
  }

  /* the review. Drawn again when the profile's records may have changed under it (f.fresh: opened again from
     Waiting for you, or another import of the profile saved on the page, #490): the server reads the preview again,
     so the same file saved meanwhile shows as already here; the choices made keep (#497): a series typed, a
     duplicate or a possible match ticked, where it's still offered */
  // (#1164) A payments file chosen from, its first read: which categories and accounts are care, whether money in under
  // them counts as refunds, and the payee words that do. -> {part, sent}: sent() is what's asked to be read with
  // (finance 7) A payments spreadsheet's "Every row is care" comes first, and sets the lists and words aside while it's ticked
  function chooseForm(j, applied) {
    const c = j.choices, lists = [], flags = [], sets = [];
    let all = null;
    const range = c.from ? (c.from === c.to ? day(c.from) : `${day(c.from)} – ${day(c.to)}`) : "";
    const box = (text, value, on) => {
      const i = node("input", {type: "checkbox", value});
      i.checked = !!on;
      return [i, node("label", {class: "imp-choose-box"}, i, document.createTextNode(text))];
    };
    const parts = [node("p", {class: "imp-choose-lead", text: `${(c.total || 0).toLocaleString("en-US")} transactions${range ? ", " + range : ""}. Which are care? Only those are kept; the rest aren't saved.`})];
    for (const l of c.lists || []) {
      const had = new Set(applied?.[l.key] || []);
      const made = (l.items || []).map(it => box(`${it.label || it.name} (${it.n})`, it.name, had.has(it.name)));
      lists.push({key: l.key, made, items: l.items || []});
      const hide = made.length > 8 && !made.slice(8).some(([i]) => i.checked);
      const rest = made.slice(8).map(([, lab]) => lab);
      if (hide) rest.forEach(lab => { lab.hidden = true; });
      const more = hide ? node("button", {class: "btn", type: "button", text: `Show all ${made.length}`}) : null;
      if (more) more.addEventListener("click", () => { rest.forEach(lab => { lab.hidden = false; }); more.remove(); rest[0].querySelector("input")?.focus(); });
      const set = node("fieldset", {class: "imp-choose-list"}, node("legend", {text: l.label}), ...made.map(m => m[1]),
        more, l.more ? node("p", {class: "hint", text: `${l.more.toLocaleString("en-US")} more not listed`}) : null);
      sets.push(set);
      parts.push(set);
    }
    for (const fl of c.flags || []) {
      const m = box(fl.label, fl.key, applied?.[fl.key] ?? fl.on);
      flags.push({key: fl.key, input: m[0]});
      if (fl.key === "all") { all = {input: m[0]}; parts.splice(1, 0, m[1]); } else parts.push(m[1]);
    }
    let words = null;
    if (c.words) {
      const sug = new Map((c.words.suggested || []).map(w => [w.word, w.n]));
      words = (applied?.words || [...sug.keys()]).slice(0, 60);
      const list = node("ul", {class: "imp-choose-chips"});
      const input = node("input", {type: "text", maxlength: "40", autocomplete: "off", "aria-label": "A word to add"});
      const pick = node("p", {class: "imp-choose-pick", role: "status"});
      const render = () => {
        list.replaceChildren(...words.map(w => {
          const rm = node("button", {class: "btn", type: "button", "aria-label": `Remove ${w}`, text: "×"});
          rm.addEventListener("click", () => { words.splice(words.indexOf(w), 1); render(); input.focus(); });
          return node("li", {}, node("span", {text: w}), rm);
        }));
        const n = Math.min(c.words.of || 0, words.reduce((t, w) => t + (sug.get(w) || 0), 0));
        pick.textContent = `Would pick up to ${n.toLocaleString("en-US")} of ${(c.words.of || 0).toLocaleString("en-US")}` + (words.some(w => !sug.has(w)) ? "; new words are counted when read" : "");
      };
      const add = () => {
        const w = input.value.trim().slice(0, 40).toLowerCase();
        if (w && words.length < 60 && !words.includes(w)) { words.push(w); render(); }
        input.value = "";
        input.focus();
      };
      const plus = node("button", {class: "btn", type: "button", text: "Add a word"});
      plus.addEventListener("click", add);
      input.addEventListener("keydown", e => { if (e.key === "Enter") { e.preventDefault(); add(); } });
      render();
      const set = node("fieldset", {class: "imp-choose-words"}, node("legend", {text: c.words.label}), list,
        node("div", {class: "imp-choose-add"}, input, plus), pick);
      sets.push(set);
      parts.push(set);
    }
    if (all) {   // (finance 7) every row kept: what else is offered waits, disabled, until it's unticked
      const sync = () => sets.forEach(f => { f.disabled = all.input.checked; });
      all.input.addEventListener("change", sync);
      sync();
    }
    parts.push(node("p", {class: "hint", text: "The file is kept, encrypted, only until you save or discard this, then deleted."}));
    return {part: node("div", {class: "imp-choose"}, ...parts), sent: () => ({
      ...Object.fromEntries(lists.map(l => [l.key, l.made.filter(([i]) => i.checked).map(([i]) => i.value)])),
      ...Object.fromEntries(flags.map(x => [x.key, x.input.checked])),
      ...(words ? {words: [...words]} : {})})};
  }
  // (#1164) a review read with a choice says what it was, with a way to change it, and how many rows it took
  function chosenLine(j, change) {
    const a = j.choice.applied || {}, said = sgChoiceSaid(a, j.choices?.lists);
    const out = sgLeftOut(j.choice.left_out);
    const ch = node("button", {class: "btn", type: "button", text: "Change"});
    ch.addEventListener("click", change);
    return [node("p", {class: "imp-chosen"}, a.all ? "Every row in this file is kept as a payment for care. "   // (finance 7)
      : `Read with your choice for ${j.label} files: ${said || "nothing chosen"}. `, ch),
      node("p", {class: "imp-chosen-counts", text: `${j.choice.read.toLocaleString("en-US")} transactions read, ${j.choice.kept.toLocaleString("en-US")} kept.${out ? ` ${out} left out.` : ""}`}),
      node("p", {class: "hint", text: "The file is kept, encrypted, only until you save or discard this, then deleted."})];
  }

  // (#1383) lab spreadsheet column matching: fields csv_labs.parse takes, in review order
  const CSV_FIELDS = [["", "Not used"], ["date", "Date"], ["time", "Time"], ["test", "Test"], ["value", "Value"],
    ["unit", "Unit"], ["range", "Reference range"], ["low", "Low"], ["high", "High"], ["flag", "Flag"],
    ["panel", "Panel"], ["lab", "Lab"], ["loinc", "LOINC code"]];
  const CSV_REQUIRED = [["date", "the date"], ["test", "the test's name"], ["value", "the value"]];
  const joinAnd = xs => xs.length > 1 ? xs.slice(0, -1).join(", ") + " and " + xs.at(-1) : xs[0] || "";
  function typeInLink(pid, label) {
    const a = node("a", {class: "btn small", href: `sources.html?profile=${encodeURIComponent(pid)}${document.getElementById("guideSteps") ? "&guide=records" : ""}#manual`, text: label});
    if (typeof SgSources !== "undefined" && SgSources.pid() === +pid) a.addEventListener("click", ev => {
      ev.preventDefault();
      SgSources.show("manual");
      const h = document.querySelector("#groupTitle");
      if (h) { h.tabIndex = -1; h.focus(); }
    });
    return a;
  }
  function columnForm(j, pid, onChange) {
    const files = Object.entries(j.columns || {}), selects = {};
    const status = node("p", {class: "imp-cols-status", role: "status", "aria-live": "polite"});
    const sections = files.map(([file, info]) => {
      const headers = info.headers || [], sample = info.sample || [], guess = info.guess || {};
      const shownFile = plainText(file);
      selects[file] = [];
      const counts = new Map();
      for (const rawH of headers) {
        const key = plainText(rawH).toLowerCase();
        counts.set(key, (counts.get(key) || 0) + 1);
      }
      const rows = headers.map((rawH, idx) => {
        const h = plainText(rawH), g = guess[String(idx)], vals = sample.map(r => plainText(r?.[idx] ?? "")).filter(Boolean);
        const dup = !h || counts.get(h.toLowerCase()) > 1;
        const label = h ? (dup ? `${h} (column ${idx + 1})` : h) : `column ${idx + 1}`;
        const sel = node("select", {class: "imp-cols-sel", "aria-label": `What ${label} is in ${shownFile}`, "data-col": String(idx),
          onchange: () => update()},
          CSV_FIELDS.map(([val, lbl]) => node("option", {value: val, text: lbl, selected: g?.field === val ? "" : null})));
        selects[file].push(sel);
        return node("tr", {},
          node("td", {"data-label": "Column"},
            node("b", {text: h || `Column ${idx + 1}`}),
            g?.guessed ? node("span", {class: "tag imp-cols-guess", text: "guessed"}) : null),
          node("td", {"data-label": "Sample values"},
            vals.length ? node("span", {class: "imp-cols-samples", text: vals.join(" · ")})
              : node("span", {class: "muted", text: "No sample values"})),
          node("td", {"data-label": "What it is"}, sel));
      });
      return node("section", {class: "imp-cols-file", "data-file": shownFile},
        files.length > 1 || info.files > 1 ? node("h4", {class: "imp-cols-name", text: info.files > 1
          ? `${shownFile} and ${info.files - 1} more with the same column names` : shownFile}) : null,
        node("table", {class: "data stack imp-cols-table"},
          node("caption", {class: "vh", text: `Columns in ${shownFile}`}),
          node("thead", {}, node("tr", {},
            node("th", {scope: "col", text: "Column"}),
            node("th", {scope: "col", text: "Sample values"}),
            node("th", {scope: "col", text: "What it is"}))),
          node("tbody", {}, rows)));
    });
    const check = () => {
      const problems = [];
      for (const [file, list] of Object.entries(selects)) {
        const seen = new Set(), dupes = new Set();
        for (const s of list) {
          if (!s.value) continue;
          if (seen.has(s.value)) dupes.add(s.value);
          seen.add(s.value);
        }
        const prefix = files.length > 1 ? `${plainText(file)}: ` : "";
        if (dupes.size) {
          const names = [...dupes].map(k => (CSV_FIELDS.find(([v]) => v === k) || [k, k])[1]);
          problems.push(`${prefix}${joinAnd(names)} matched to more than one column.`);
        }
        const missing = CSV_REQUIRED.filter(([k]) => !seen.has(k)).map(([, lbl]) => lbl);
        if (missing.length) problems.push(`${prefix}Choose the column with ${joinAnd(missing)}.`);
      }
      return problems;
    };
    const update = () => {
      const probs = check(), ok = !probs.length;
      status.classList.toggle("err", !ok);
      const bare = Object.entries(selects).filter(([, list]) => !list.some(s => s.value === "unit"))   // (its unit question isn't asked either)
        .map(([file]) => (files.length > 1 ? `${plainText(file)}: ` : "") + "No column is chosen for the unit, so results are saved without one.");
      status.textContent = (ok ? ["Ready to read with these columns.", ...bare] : probs).join(" ");
      if (onChange) onChange(ok);
      return ok;
    };
    const sent = () => Object.fromEntries(Object.entries(selects).map(([file, list]) =>
      [file, Object.fromEntries(list.map((s, i) => [String(i), s.value]).filter(([, v]) => v))]));
    const links = node("div", {class: "row imp-sheet imp-cols-help"},
      node("a", {class: "btn small", href: "api/import/templates/lab-results.csv", download: "lab-results.csv", text: "Download the template (lab-results.csv)"}),
      typeInLink(pid, "Type them in instead"));
    const part = node("div", {class: "imp-cols"},
      node("p", {class: "imp-cols-lead", text: "Choose which column holds each part of your lab results. Your choices are remembered for spreadsheets with the same column names."}),
      ...sections, status, links);
    return {part, sent, ready: () => !check().length, sync: update};
  }
  function csvMapLine(j, rematch) {
    const used = j.csv_map_used && Object.entries(j.csv_map_used);
    if (used && used.length) {
      const dates = [...new Set(used.map(([, m]) => m?.created ? fmtD(m.created * 1000) : "").filter(Boolean))];
      const btn = node("button", {class: "btn small", type: "button", text: "Match again", onclick: rematch});
      const words = dates.length === 1 ? `Read with the columns you matched on ${dates[0]}. ` : "Read with the columns you matched before. ";
      return node("p", {class: "imp-cols-used"}, words, btn);
    }
    if (j.csv_columns && Object.keys(j.csv_columns).length) {
      const btn = node("button", {class: "btn small", type: "button", text: "Match again", onclick: rematch});
      return node("p", {class: "imp-cols-used"}, "Read with the columns you chose. ", btn);
    }
    return null;
  }

  function jobReview(job, card) {
    const pid = job.profile_id, base = `profiles/${encodeURIComponent(pid)}/jobs/${job.id}`, f = FRAMES.get(card);
    return new Promise(finish => {
      // the review ended: a scanned read's page pictures let go (scan-check.js, #1833)
      const done = v => { if (typeof SgScanCheck !== "undefined") SgScanCheck.end(job); finish(v); };
      let shown = null;   // the choices drawn: kept when it's drawn again (#497)
      let sc = null;   // a scanned read's card drawn (scan-check.js): its focus put once it's on the page
      let changing = false;   // (#1164) a payments file's choice asked again, after it was read with one
      let aside = null;   // (#1863) the files set aside offered as documents: one box, moved on each draw, so what it says stays
      function draw(j, again) {
        if (j.aside && !aside) aside = asideOffer(pid, j.aside, "review");
        const range = j.range ? (j.range.from === j.range.to ? day(j.range.from) : `${day(j.range.from)} – ${day(j.range.to)}`) : "";
        const labs = labTable(j), units = unitTable(j), same = sameChoices(j), dups = dupChoices(j), changes = changeChoices(j);
        if (shown) { labs.put(shown.labs.kept()); units.put(shown.units.kept()); dups.tick(shown.dups.kept()); same.tick(shown.same.picked()); changes.tick(shown.changes.picked()); }
        shown = {labs, units, same, dups, changes};
        const msg = node("span", {class: "msg", role: "status"});
        const add = node("button", {class: "btn primary", type: "button"});
        // (#1672, scanned lab results 3) a scanned read's values are checked in a card of their own, and Add waits for
        // them: the words beside it say how many are still to check
        const scanned = j.importer === "scan-labs" && j.scan && typeof SgScanCheck !== "undefined";
        const slot = scanned ? node("div", {class: "scan-slot"}) : null;
        const still = scanned ? SgScanCheck.left(j) : 0;
        const why = node("span", {class: "scan-why", id: `scanWhy${j.id}`, text: still ? (still === 1 ? "1 value or line still to check." : `${still} values and lines still to check.`) : ""});
        sc = scanned ? SgScanCheck.draw(j, slot, nj => { draw({profile_id: pid, ...nj}, true); sc?.settle(); }) : null;
        const cancel = node("button", {class: "btn", type: "button", text: "Cancel"});
        // the button follows the duplicates ticked: each adds its results, or one of its kind
        const words = () => {
          const c = JSON.parse(JSON.stringify(j.counts || {}));
          c.kinds = c.kinds || {};
          for (const it of dups.ticked()) {
            if (it.kind === "results") c.results = (c.results || 0) + (it.n || 0);
            else c.kinds[it.kind] = (c.kinds[it.kind] || 0) + 1;
          }
          // (#589: its journal... only; #869: results here updated in place, only)
          const w = addWords(c) || (j.restores ? "Add from the export" : updateWords(j, changes.less()));
          add.textContent = w || "Nothing to add";
          add.disabled = !w || still > 0;
          if (still) add.setAttribute("aria-describedby", why.id); else add.removeAttribute("aria-describedby");
        };
        words();
        if (dups.part) dups.part.addEventListener("change", words);
        if (changes.part) changes.part.addEventListener("change", words);   // (#955: a change left out)
        const say = t => { msg.replaceChildren(...signInWords(t)); };
        const busy = on => { cancel.disabled = on; if (on) add.disabled = true; else words(); };
        // the card while it's saved, until it says it's saved (poll, showDone)
        const saving = () => {
          card.replaceChildren();
          f.step("saved", STAGES.saving);
          f.progress(null);
          f.hold();
          done(poll(card, pid, j.id, STAGES.saving));
        };
        // -> true: done; false: refused, said; null: cancelled meanwhile (#542: cycle tracking turned off in another
        // tab), the card then saying so as Cancel would, or saved meanwhile (#548: in another tab), the card then
        // saying so as Add would
        const act = async (what, body) => {
          let r;
          try { r = await call(`${base}/${what}`, {method: "POST", body: JSON.stringify(body || {})}); }
          catch (e) { say("Couldn't reach the server. Check the connection and try again."); return false; }
          if (!r.ok) {
            const why = plainText(await detail(r));
            const now = r.status === 409 ? await call(base).then(g => g.ok ? g.json() : null).catch(() => null) : null;
            if (now?.state === "discarded") { showCancelled(card, now.message, null, {restored: now.restored, prepOwnNote: now.prepOwnNote}, now.links_dropped); done(now); return null; }
            if (now?.state === "done") { showDone(card, pid, now); done(now); return null; }
            if (now?.stage === "saving") { saving(); return null; }
            say(why);
            return false;
          }
          return true;
        };
        // focus on the button pressed stays in the card while it changes under it (#489): while it's saved, on the
        // line saying so; then on the line saying how it ended (result, below). A button pressed in vain keeps it
        const back = b => { if (f.held && !card.contains(document.activeElement)) b.focus({preventScroll: true}); };
        add.addEventListener("click", async () => {
          const bad = labs.wrong();
          if (bad) { say("A lab name has a series that isn't there: pick one from its list, or leave it empty."); bad.focus(); return; }
          const moved = labs.moved(), odd = units.wrong(moved);
          if (odd) { say(odd[0]); odd[1].focus(); return; }
          f.held = card.contains(document.activeElement);
          busy(true); say("Adding…");
          const ok = await act("confirm", {keep: [...dups.picked(), ...changes.picked()], labs: labs.picked(), units: units.picked(moved), same: same.picked()});
          if (ok === null) return;
          if (!ok) { busy(false); back(add); return; }
          saving();
        });
        // how a payments spreadsheet's signs were read (#1199): which is money paid out, as most of the file's amounts
        // are or as chosen, the others refunds; and a way to read a file the other way (jobs.py reread), the review
        // drawn again once it's read
        const signs = Object.entries(j.signs || {}).map(([file, x]) => {
          const other = x.out === "negative" ? "positive" : "negative", flip = node("button", {class: "btn", type: "button", text: `Read ${other} amounts as paid out`});
          flip.addEventListener("click", async () => {
            f.held = card.contains(document.activeElement);
            busy(true); flip.disabled = true; say("Reading it again…");
            const ok = await act("reread", {money_out: {[file]: other}});
            if (ok === null) return;
            if (!ok) { busy(false); flip.disabled = false; back(flip); return; }
            card.replaceChildren();
            f.step("find", STAGES.parsing);
            f.progress(null);
            f.hold();
            done(poll(card, pid, j.id, STAGES.parsing));
          });
          return node("p", {class: "imp-signs"}, `${file}: ${x.out} amounts read as paid out${x.chosen ? ", as chosen" : ", as most are"}: ` +
            `${plural(x.payments, ["payment", "payments"])}, ${plural(x.refunds, ["refund", "refunds"])}. `, flip);
        });
        // (#2032) a spreadsheet's dates that could be read either way, a question for each file and separator: how
        // they were read ticked, month first listed first; picking the other reads the upload again (jobs.py reread)
        // and the review is drawn again
        const asked = Object.entries(j.dates || {});
        const dates = asked.flatMap(([file, seps], i) => Object.entries(seps).map(([sep, q], n) => {
          const hint = node("p", {class: "hint", id: `datesHint${j.id}-${i}-${n}`, text: "Picking the other one reads the file again."});
          const set = node("fieldset", {class: "imp-dates", "aria-describedby": hint.id},
            node("legend", {text: `Dates such as ${q.sample}${asked.length > 1 ? ` in ${plainText(file)}` : ""} mean`}), hint);
          const radios = ["month first", "day first"].map((value, k) => {
            const input = node("input", {type: "radio", name: `dates-${j.id}-${i}-${n}`, value});
            input.checked = q.as === value;
            set.append(node("label", {class: "imp-choose-box"}, input, document.createTextNode(`${q.items[k]} (${q.n})`)));
            return input;
          });
          for (const input of radios) input.addEventListener("change", async () => {
            f.held = card.contains(document.activeElement);
            busy(true); set.disabled = true; say("Reading it again…");
            const ok = await act("reread", {dates: {[file]: {[sep]: input.value}}});
            if (ok === null) return;
            if (!ok) {   // as it was read, ticked again
              const was = radios.find(x => x.value === q.as);
              busy(false); set.disabled = false; was.checked = true; back(was);
              return;
            }
            card.replaceChildren();
            f.step("find", STAGES.parsing);
            f.progress(null);
            f.hold();
            done(poll(card, pid, j.id, STAGES.parsing));
          });
          return set;
        }));
        cancel.addEventListener("click", async () => {
          f.held = card.contains(document.activeElement);
          busy(true); say("Cancelling…");
          const ok = await act("discard");
          if (ok === null) return;
          if (!ok) { busy(false); back(cancel); return; }
          showCancelled(card);
          done(j);
        });
        if (j.columns) {   // (#1383) unrecognised lab spreadsheet: match its columns before parsing
          const read = node("button", {class: "btn primary", type: "button", text: "Read with these columns"});
          const form = columnForm(j, pid, ok => { read.disabled = !ok; });
          form.sync();
          const all = Object.values(j.columns).reduce((n, x) => n + x.files, 0);
          const title = all === 1 ? plainText(Object.keys(j.columns)[0]) : `${all} spreadsheets`;
          read.addEventListener("click", async () => {
            if (!form.ready()) return;
            f.held = card.contains(document.activeElement);
            cancel.disabled = true; read.disabled = true; say("Reading it…");
            const ok = await act("reread", {columns: form.sent()});
            if (ok === null) return;
            if (!ok) { cancel.disabled = false; read.disabled = !form.ready(); back(read); return; }
            card.replaceChildren();
            f.step("find", STAGES.parsing);
            f.progress(null);
            f.hold();
            done(poll(card, pid, j.id, STAGES.parsing));
          });
          fill(card,
            node("p", {class: "imp-state", text: COLUMNS}),
            node("h3", {class: "imp-title", text: title}),
            form.part,
            node("div", {class: "sg-bar imp-actions", role: "region", "aria-label": "Read this spreadsheet with these columns or cancel"},
              node("span", {class: "sg-bar-what"}, node("span", {class: "sg-bar-n", text: "Nothing saved yet"}), msg),
              node("span", {class: "sg-bar-acts"}, cancel, read)));
          sgFoot();
          if (again) return;
          f.step("review");
          f.text("");
          f.progress(false);
          if (!f.focus() && !f.card.hidden) announce(`${COLUMNS}: ${f.title}.`);
          return;
        }
        const rematch = async ev => {
          const btn = ev.currentTarget;
          f.held = card.contains(document.activeElement);
          busy(true); btn.disabled = true; say("Opening column matching…");
          const ok = await act("reread", {match_again: true});
          if (ok === null) return;
          if (!ok) { busy(false); btn.disabled = false; back(btn); return; }
          card.replaceChildren();
          f.step("find", STAGES.parsing);
          f.progress(null);
          f.hold();
          done(poll(card, pid, j.id, STAGES.parsing));
        };
        if (j.choices && (!j.choice || changing)) {   // (#1164) a payments file chosen from: which are care, before anything is read
          const form = chooseForm(j, changing ? j.choice?.applied : null);
          const read = node("button", {class: "btn primary", type: "button", text: "Read with these"});
          cancel.textContent = "Discard";
          read.addEventListener("click", async () => {
            f.held = card.contains(document.activeElement);
            busy(true); read.disabled = true; say("Reading it…");
            const ok = await act("reread", {choose: form.sent()});
            if (ok === null) return;
            if (!ok) { busy(false); read.disabled = false; back(read); return; }
            changing = false;
            card.replaceChildren();
            f.step("find", STAGES.parsing);
            f.progress(null);
            f.hold();
            done(poll(card, pid, j.id, STAGES.parsing));
          });
          fill(card,
            node("p", {class: "imp-state", text: ASKED}),   // (finance 7) under Change too
            node("h3", {class: "imp-title", text: j.label || j.importer}),
            node("p", {class: "imp-from"}, keepDates([j.label || j.importer, range].filter(Boolean).join(" · "))),
            form.part,
            node("div", {class: "sg-bar imp-actions", role: "region", "aria-label": "Read this file with your choice or discard it"},
              node("span", {class: "sg-bar-what"}, node("span", {class: "sg-bar-n", text: "Nothing saved yet"}), msg),
              node("span", {class: "sg-bar-acts"}, cancel, read)));
          sgFoot();
          if (again) return;
          f.step("review");
          f.text("");
          f.progress(false);
          if (!f.focus() && !f.card.hidden) announce(`${ASKED}: ${f.title}.`);
          return;
        }
        fill(card,
          node("p", {class: "imp-state", text: stateWords(j)}),
          node("h3", {class: "imp-title", text: headline(j)}),   // (#1307: what it brings; the format and its dates under it, then the split it draws)
          node("p", {class: "imp-from"}, keepDates([j.label || j.importer, range].filter(Boolean).join(" · "))),
          node("p", {class: "hint", text: j.new ? `Nothing is saved until you ${saveVerb(j)} with the button at the foot.`
            : sgNothing(j) ? `Nothing ${j.unread || j.unchecked ? "that was read" : "in this upload"} is left to add to this profile. Cancel it to remove the upload.`
            : typeof SgScanCheck !== "undefined" && j.scan && !still && SgScanCheck.out(j) ? "Every value was left out: nothing to add. Cancel to remove it."
            : still ? `Nothing is saved until you ${saveVerb(j)} with the button at the foot, once every value below is checked.`
            : sgDatesAsked(j) ? "Its dates can be read either way, so the rows with such dates weren't read. Press Change and say which way, or cancel."
            : j.choice && !sgHere(j) ? `None of ${j.unread || j.unchecked ? "what was read" : "it"} was kept with your choice, so there's nothing to add. Press Change to choose again, or cancel.`
            : `Everything ${j.unread || j.unchecked ? "that was read" : "in this upload"} is in this profile already. Tick a duplicate to add it again anyway, or cancel.`}),
          // whose records the upload says they are (server: importers/_people.py), stressed where that may not be this profile's
          j.people ? node("p", {class: j.people.differs ? "imp-check imp-whose" : "hint imp-whose", text: j.people.text.join(" ")}) : null,
          HOWTO[j.importer] ? node("p", {class: "howto", text: HOWTO[j.importer]}) : null,   // (#1122)
          ...(j.choice ? chosenLine(j, () => { changing = true; draw(j); }) : []),   // (#1164)
          csvMapLine(j, rematch),   // (#1383) remembered or chosen CSV column map
          ...signs, split(j), j.new ? tiles(j) : null, restoredLine(j.restores, false, true, j.med_changes), correctsLine(j.corrects), schedulesLine(j.schedules), prepLeftLine(j.restores, j.prepMost),
          j.ownFile ? node("p", {class: "hint", text: "Your own Only me questions and notes in it come back for you alone when it's added."}) : null,
          // (#2032: how dates read comes first, as reading them again starts the answers below over)
          ...dates, labs.part, units.part, same.part, dups.part, copiesLine(j), updatesLine(j), changedLine(j), changes.part, ...reviewNotes(j), aside, slot,
          node("div", {class: "sg-bar imp-actions", role: "region", "aria-label": "Add or cancel this import"},
            node("span", {class: "sg-bar-what"}, node("span", {class: "sg-bar-n", text: "Not saved yet"}), msg, still ? why : null),
            node("span", {class: "sg-bar-acts"}, cancel, add)));
        sgFoot();   // (its room at the foot, util.js: #489, #544)
        if (sc) { sc.settle(); if (again) return; }
        if (again) return;
        // the stage line says Review (#281); its "Ready to import" is said by focus on it, or else here, unless the
        // card is put away for another profile (Sources, #497): nothing is said of a card no one sees
        f.step("review");
        f.text("");
        f.progress(false);
        if (!f.focus() && !f.card.hidden) announce(`${stateWords(j)}: ${f.title}. Nothing is saved until you ${saveVerb(j)}.`);
      }
      f.fresh = async () => {
        let j = null;
        try { const r = await call(base); if (r.ok) j = await r.json(); } catch (e) {}
        if (j?.state === "discarded" && f.card.dataset.step === "review") { showCancelled(card, j.message, null, {restored: j.restored, prepOwnNote: j.prepOwnNote}, j.links_dropped); done(j); return; }   // (#539: nothing left once cycle tracking was turned off)
        if (!j || j.state !== "preview" || f.card.dataset.step !== "review") return;   // (saved or cancelled meanwhile)
        if (card.querySelector(".imp-choose, .imp-cols")) return;   // (#1164, #1383) a form being filled in isn't drawn over
        // each list's open state, and focus on the same control, found again by what it's for (#500), where it's
        // still offered; else on the card
        const a = document.activeElement, had = card.contains(a), back = had && a !== card ? spot(card, a) : null;
        const open = [...card.querySelectorAll("details")].map(d => [listSel(d), d.open]);
        draw({profile_id: pid, ...j}, true);
        for (const [sel, o] of open) { const d = card.querySelector(sel); if (d) d.open = o; }
        if (had && aside?.contains(a)) a.focus({preventScroll: true});   // (#1863) the offer's box is the same node, moved
        else if (had) { const to = back && back(); (to && !to.disabled && to.checkVisibility() ? to : card).focus({preventScroll: true}); }
      };
      draw(job);
    });
  }
  // what a review says it is: one with nothing in it (#534: its cycle records left out once tracking was turned off)
  // isn't all duplicates
  const ASKED = "Choose what counts as care";   // (#1164) a payments file's choice asked, first or under Change
  const COLUMNS = "Columns to match";   // (#1383) an unrecognised lab spreadsheet waiting for column matching
  const stateWords = j => j.columns ? COLUMNS : j.choices && !j.choice ? ASKED : j.new ? "Ready to import" : sgNothing(j) ? "Nothing left to import"
    : sgDatesAsked(j) ? "Needs your choice" : j.choice && !sgHere(j) ? "Nothing new to add"
    : typeof SgScanCheck !== "undefined" && j.scan && SgScanCheck.left(j) ? "Waiting for your check"
    : typeof SgScanCheck !== "undefined" && j.scan && SgScanCheck.out(j) ? "Every value left out" : "All duplicates";
  // a review drawn again (f.fresh, above): one opened again (Sources' Waiting for you), or each other one of the
  // profile on the page once an import of it is saved
  const fresh = card => FRAMES.get(card)?.fresh?.();
  // a review's list (the lab names, possible matches, duplicates, the notes), as a selector that finds it drawn again
  const listSel = d => d.classList.length ? "details." + d.classList[0] : "details:not([class])";
  // the control a, found again in the card drawn again (#500): a box by its ref, a list's summary, the bar's Add or
  // Cancel by which it is (#504: a list gone, its ⓘ with it, moves the places of the rest), else the same kind of
  // control at the same place in its list, or among the card's outside the lists -> () => the element or undefined
  // (f.fresh puts focus on the card when it's gone or disabled)
  function spot(card, a) {
    const d = a.closest("details"), at = d ? listSel(d) + " " : "";
    const sel = a.matches("summary") ? at + "summary"
      : a.matches("input[data-ref]") ? at + `input[data-ref="${CSS.escape(a.dataset.ref)}"]`
      : a.matches("input[type=checkbox]") ? at + `input[type=checkbox][value="${CSS.escape(a.value)}"]`
      : a.matches(".imp-actions button") ? ".imp-actions " + (a.matches(".primary") ? ".primary" : "button:not(.primary)") : null;
    if (sel) return () => card.querySelector(sel);
    const all = () => [...card.querySelectorAll(at + a.localName)].filter(x => d || !x.closest("details")), i = all().indexOf(a);
    return () => all()[i];
  }
  const freshOthers = (card, pid) => { for (const c of document.querySelectorAll(`.job[data-step=review][data-pid="${pid}"] .import-job`)) if (c !== card) fresh(c); };

  // replaceChildren turns a null into the text "null"; parts that aren't there are left out instead
  function fill(card, ...parts) { card.replaceChildren(...parts.filter(p => p != null)); }
  /* the line saying how it ended takes focus where focus was in the card, or was on its Add or Cancel and went
     nowhere else meanwhile (#489: the button pressed is gone). -> whether it did */
  function result(card, line) {
    const f = FRAMES.get(card), a = document.activeElement;
    if (!f.card.contains(a) && !(f.held && (!a || a === document.body))) return false;
    f.held = false;
    line.tabIndex = -1;
    line.focus();
    return true;
  }
  /* a card whose import is over (saved, failed or cancelled): Sources clears it once another section is shown (#283) */
  const settled = card => tag(card, "settled", "");

  /* (#1670, whats-new 3) what an import's results flagged, as What's new reads it (GET …/news/import/{iid}: its report's
     flag or range, or a range from settings, by the one rule; never the page's own reading): its sentence ("3 results
     are outside their reference range.", ranges.js flaggedCount), or null for none flagged or a read that failed (the
     console says its status only) */
  async function flaggedOf(pid, iid) {
    try {
      const r = await call(`profiles/${pid}/news/import/${iid}`);
      if (!r.ok) { console.warn("Flagged results not shown:", r.status); return null; }
      const j = await r.json(), flags = (j.flagged || []).map(e => e.words ? "Flagged" : e.flag),   // (as news.js newsFlag)
        more = j.flagged_more || 0;
      return flags.length + more ? flaggedCount(flags, more, true) + "." : null;
    } catch (e) { console.warn("Flagged results not shown:", e?.name || "no answer"); return null; }
  }
  /* the card's line of it, with the way to them on Labs' Latest: hidden until read, and only while the card's there;
     said once, as the status it is (the card's Imported. has focus, the toast has spoken) */
  function flaggedLine(pid, iid) {
    const p = node("p", {class: "hint imp-flagged", hidden: ""});
    flaggedOf(pid, iid).then(said => {
      if (!said || !p.isConnected) return;
      p.append(said, " ", node("a", {href: `index.html?profile=${pid}#labs-latest`, text: "See them on Labs"}));
      p.hidden = false;
      announce(said);
    });
    return p;
  }

  function showDone(card, pid, j) {
    settled(card);
    freshOthers(card, pid);
    FRAMES.get(card).end("done");
    const c = {...j.counts, ...(j.cycle ? {cycle: j.cycle} : {})}, items = countItems(c), sk = j.skipped || {};   // (cycle: #534)
    // the duplicates skipped, in the review's one count and its words (#508: allHere, a wearable's data there already
    // among them; a lab draw with its results, #497): "10 duplicates skipped, 2 days of activity data and 1 workout among them."
    const was = {duplicates: sk, counts: {results: (c.results || 0) + (sk.results || 0)}};
    const skipped = hereCount(was), all = allHere(was), watch = watchHere(sk.watch);
    const ln = j.lab_names || {};
    const said = node("p", {}, node("b", {text: "Imported."}), ` Read as ${j.label || j.importer}${rangeText(j.range)}.`);
    const dup = !all ? [] : [!skipped ? `${cap(watch)} already here, not added again.`
      : `${plural(all, ["duplicate", "duplicates"])} skipped` + (watch ? `, ${watch} among them.` : ".")];
    fill(card, said,
      items.length ? node("ul", {}, items) : j.restored || j.prepOwnNote ? null
        : node("p", {text: dup.length ? "Nothing new: it was all in the profile already." : "The files held no records to show."}),
      // (#1670, whats-new 3) what its results flagged, when it brought any
      j.import_id > 0 && (c.results || 0) > 0 ? flaggedLine(pid, j.import_id) : null,
      restoredLine(j.restored, true, !!j.takes_back, j.takes_back_meds),
      prepLeftLine(j.restored, j.prepMost),
      plansLeftLine(j.restored),
      ...ownLine(j),
      droppedLine(j.links_dropped),
      dup.length ? node("p", {class: "hint", text: dup.join(" ")}) : null,
      ln.matched ? node("p", {class: "hint", text: `${plural(ln.matched, ["lab name", "lab names"])} put in an existing series.`}) : null,
      j.unit_choices ? node("p", {class: "hint", text: `Your ${j.unit_choices === 1 ? "choice" : "choices"} for ${plural(j.unit_choices, ["test", "tests"])} in another unit ${j.unit_choices === 1 ? "is" : "are"} kept for this profile's later imports.`}) : null,
      j.linked ? node("p", {class: "hint", text: `${plural(j.linked, ["result", "results"])} shown once, as the same result from another source.`}) : null,
      notes(j),
      node("p", {}, importLinks(c).flatMap(([tab, text], i) => [i ? " · " : null, node("a", {href: `index.html?profile=${pid}#${tab}`, text})])),   // its profile and tab (#208)
      j.import_id != null && items.length ? rqOffer(pid, j.import_id) : null,
      asideOffer(pid, j.aside, "over"));   // (#1887) what the read set aside stays offered once the import is saved
    result(card, said);
    // said by a toast (#263), with the way to what came in and an Undo, which asks first in Import history's words
    // (#360: it can't be reversed): the card stays as it is
    const what = items.map(li => li.textContent);
    const most = counted(c).map((x, i) => [x.n, what[i]]).sort((a, b) => b[0] - a[0]).map(x => x[1]);   // the largest first (#497)
    const labs = c.results > 0 || c.updated > 0, where = labs ? "labs" : importLinks(c)[0][0];
    // (#869: results here updated in place, and nothing else: "Updated 4 lab results.")
    const t = toast(what.length === 1 && (c.updated || c.changed) ? `Updated ${c.updated ? plural(c.updated, ["lab result", "lab results"]) : plural(c.changed, ["record", "records"])}.`
      : what.length ? `Imported ${most.slice(0, 2).join(", ")}${what.length > 2 ? " and more" : ""}.`
      : j.takes_back ? "Imported: corrections put back from the export." : j.takes_back_meds ? "Imported: changes to medications put back from the export." : "Imported: nothing new.", {
      actions: [{text: labs ? "Open Labs" : where === "health" ? "Open Body and activity" : "Open the timeline", href: `index.html?profile=${pid}#${where}`},
        ...(j.import_id != null && (what.length || j.takes_back || j.takes_back_meds) ? [{text: "Undo…", onClick: () => undoImport(card, pid, j)}] : [])]});
    if (j.import_id != null) {
      tag(card, "saved", j.import_id);   // which import it saved: undone elsewhere, it says so (told, #513)
      undoable(t, j.import_id);
      told(pid, j.import_id, false);   // Import history read again (#508: a save from Waiting for you too), the guide's steps
    }
  }
  /* (#1133) the records a request was waiting for? With records requests waiting and not yet linked, a line linking
     this import to one, on the records page (requests.js #link-import-<id>); none otherwise */
  function rqOffer(pid, id) {
    const p = node("p", {class: "hint", hidden: ""});
    call(`profiles/${pid}/requests`).then(r => r.ok ? r.json() : null).then(j => {
      const open = (j?.requests || []).filter(q => (q.status === "waiting" || q.status === "extended") && !q.import);
      if (!open.length) return;
      p.append(open.length === 1 ? `The records you asked ${open[0].to} for? ` : "The records of a request you made? ",
        node("a", {href: `index.html?profile=${pid}#link-import-${id}`, text: "Link this import to the request"}));
      p.hidden = false;
    }).catch(() => {});
    return p;
  }
  /* a toast with an import's Undo (an upload's, Type them in's), marked with the import, for told to take its Undo away
     once the import is undone elsewhere (#513) */
  function undoable(t, id) { if (t?.node) t.node.dataset.undoImport = id; }
  const undoneLine = () => node("p", {}, node("b", {text: "Undone."}), " The import's records are gone from the profile; Import history lists it as undone.");
  /* an import undone, wherever it was (#513: Import history's Undo, another toast's): its toasts offer no Undo now and
     say it was undone, and its saved cards say so, focus kept on what's left of them (not the toast whose Undo is
     running: it goes once that's done, undoImport); the profile's other reviews drawn again, as what the import brought
     is no longer a duplicate */
  function undoneElsewhere(pid, id) {
    for (const t of document.querySelectorAll(`#sgToasts .sg-toast[data-undo-import="${id}"]`)) {
      const b = [...t.querySelectorAll(".sg-toast-acts button")].find(x => x.textContent === "Undo…");
      if (!b || b.getAttribute("aria-disabled") === "true") continue;
      // its Open link goes with its Undo (#517: "Open Labs" to records that are gone)
      const acts = b.closest(".sg-toast-acts"), had = acts.contains(document.activeElement);
      acts.remove();
      t.querySelector(".sg-toast-text").textContent = "Undone: the import's records are gone from the profile.";
      if (had) t.querySelector("button").focus();
    }
    for (const c of document.querySelectorAll(`.import-job[data-saved="${id}"]`)) {
      const had = c.contains(document.activeElement), line = undoneLine();
      c.replaceChildren(line);
      if (had) { line.tabIndex = -1; line.focus(); }
    }
    // Type records in's line saying what was saved, and its links (#517: "Saved 1 result. See them on Labs" stayed)
    for (const m of document.querySelectorAll(`[data-saved-line="${id}"]`)) {
      const had = m.contains(document.activeElement);
      sayIn(m, "Undone: what was saved is gone from the profile.", false, {say: false});
      delete m.dataset.savedLine;
      if (had) { m.tabIndex = -1; m.focus(); }
    }
    freshOthers(null, pid);
  }
  /* an import's counts in Import history's words (import-history.js lists them: "1 lab draw, 1 lab result in 1 test");
     the Undo's question says them too (#508), with a lab draw left out where there are results (draws false), as the
     review and the toast count it (counted, above) */
  const HKIND = {visit: ["visit", "visits"], lab: ["lab draw", "lab draws"], imaging: ["imaging study", "imaging studies"],
                 procedure: ["procedure", "procedures"], study: ["report", "reports"], message: ["message", "messages"],
                 letter: ["letter", "letters"], document: ["document", "documents"], stay: ["hospital stay", "hospital stays"],
                 med: ["medication", "medications"], rx: ["pharmacy fill", "pharmacy fills"], claim: ["claim", "claims"],
                 immunization: ["immunization", "immunizations"]};   // #179
  // records typed in, by kind (the save's counts.typed, routes_manual.py), in Type records in's words (#517: a problem,
  // an appointment and a payment were "No records", a vitals entry "3 lab results in 3 tests"); readings at home as
  // one count, as before (#224); a height is said below
  const TYPED = {...HKIND, labs: ["lab result", "lab results"], study: ["report or study", "reports or studies"],
                 claim: ["insurance claim", "insurance claims"], problem: LISTED.problem, upcoming: LISTED.upcoming, payment: ["payment", "payments"],
                 vitals: ["vitals entry", "vitals entries"], home: ["weight or steps entry at home", "weight or steps entries at home"],
                 workout: ["workout", "workouts"], readings: ["reading taken at home", "readings taken at home"]};
  const AT_HOME = ["home_bp", "home_glucose", "home_temp", "home_spo2"];
  /* the same counts as parts, each {k, text, mark()}: its kind's icon in its colour (the review's, counted above), for
     Import history's row (#1308); importCounts is their words joined */
  function importParts(c, draws = true) {
    c = c || {};
    const out = [];
    if (c.typed) {
      const typed = Object.entries(c.typed).filter(([k, n]) => n > 0 && k !== "height" && !AT_HOME.includes(k));
      const home = AT_HOME.reduce((n, k) => n + (c.typed[k] || 0), 0);
      if (home) typed.push(["readings", home]);
      // "for 2 tests" only where the results are all lab results: vitals are charted as results too
      out.push(...typed.sort((a, b) => b[1] - a[1]).map(([k, n]) => [k, plural(n, TYPED[k] || [k, k])
        + (k === "labs" && !c.typed.vitals ? forTests(n, c.series) : "")]));
      if (c.heights_set) out.push(["heights", plural(c.heights_set, ["height", "heights"]) + " put in About this person (kept there if this is undone)"]);
      return out.map(part);
    }
    const listed = Object.entries(c.kinds || {}).filter(([k]) => k !== "labitem").sort((a, b) => b[1] - a[1]);
    const kinds = listed.filter(([k]) => !(k === "lab" && !draws && c.results));
    if (kinds.length) out.push(...kinds.map(([k, v]) => [k, plural(v, HKIND[k] || [k, k])]));
    else if (c.events && !listed.length) out.push(["events", plural(c.events, ["event", "events"])]);
    if (c.results) out.push(["results", plural(c.results, ["lab result", "lab results"]) + forTests(c.results, c.series)]);
    if (c.documents) out.push(["documents", plural(c.documents, ["attached file", "attached files"])]);
    if (c.allergies) out.push(["allergies", plural(c.allergies, ["allergy", "allergies"])]);   // #179 (jobs.summarise)
    if (c.problems) out.push(["problems", plural(c.problems, ["problem or diagnosis", "problems or diagnoses"])]);
    if (c.upcoming) out.push(["upcoming", plural(c.upcoming, ["upcoming appointment", "upcoming appointments"])]);
    if (c.payments) out.push(["payments", plural(c.payments, ["payment", "payments"])]);   // typed in before its counts were kept (#517)
    if (c.family) out.push(["family", plural(c.family, LISTED.family)]);   // (#1201)
    if (c.entries) out.push(["entries", plural(c.entries, ["problem, appointment or weight", "problems, appointments or weights"])]);
    if (c.watch_days) out.push(["watch_days", plural(c.watch_days, EXTRA.find(x => x[0] === "watch_days")[1])]);   // as the review says it (#534)
    if (c.workouts) out.push(["workouts", plural(c.workouts, ["workout", "workouts"])]);
    if (c.readings) out.push(["readings", plural(c.readings, ["reading taken at home", "readings taken at home"])]);   // typed in (#224)
    if (c.heights_set) out.push(["heights", plural(c.heights_set, ["height", "heights"]) + " put in About this person (kept there if this is undone)"]);
    if (c.ecgs) out.push(["ecgs", plural(c.ecgs, ["ECG recording", "ECG recordings"])]);   // #182
    if (c.rhythm) out.push(["rhythm", plural(c.rhythm, ["irregular rhythm notification", "irregular rhythm notifications"])]);
    if (c.bp_readings) out.push(["bp_readings", plural(c.bp_readings, ["blood pressure reading", "blood pressure readings"])]);   // #223 (never cycle records)
    if (c.temp_readings) out.push(["temp_readings", plural(c.temp_readings, ["body temperature reading", "body temperature readings"])]);
    if (c.glucose_readings) out.push(["glucose_readings", plural(c.glucose_readings, ["glucose meter reading", "glucose meter readings"])]);
    if (c.cgm_days) out.push(["cgm_days", plural(c.cgm_days, ["day of CGM readings", "days of CGM readings"])]);
    if (c.heights) out.push(["heights", plural(c.heights, ["height", "heights"])]);
    if (c.updated) out.push(["updated", plural(c.updated, UPDATED)]);   // results here updated in place (#869)
    if (c.changed) out.push(["changed", plural(c.changed, CHANGED)]);   // records here updated in place (#920)
    return out.map(part);
  }
  // a part's icon and colour: a kind's own (util-app.js kindIcon, its category's --c-*), else the review's for that count (EXTRA)
  const PART = {labs: "results", entries: "problems", readings: "bp_readings", problem: "problems", payment: "payments",
                workout: "workouts", home: "heights", vitals: "bp_readings"};   // weight or steps typed in at home: the ruler, not a watch
  function part([k, text]) {
    const x = EXTRA.find(e => e[0] === (PART[k] || k));
    return {k, text, mark: () => x ? toned(icon(x[2]), x[3]) : toned(kindIcon(k), (CAT_OF[k] || {}).color || OTHER)};
  }
  function importCounts(c, draws = true) {
    return importParts(c, draws).map(p => p.text).join(", ") || "No records";
  }
  /* what an Undo asks, of an import as Import history has it (e, GET imports' entry), in one wording wherever it's
     asked (#504; #508: the toast's, Type them in's and Import history's): what goes, in one count (importCounts), the
     files uploaded for it only when it was uploaded, and the lab-name matches its review made, as many as undoing it
     would forget now (#500, the server's labmap.forgettable: not those another import has used since); e.cycle: the
     cycle records it saved, which only the toast of the person who saved them knows (#534); takes_back: the corrections
     an export's import brought, which go with it (server/brought.py), takes_back_meds: its changes to medications */
  function undoAsks(e) {
    const n = e.lab_matches || 0, typed = e.origin === "manual", upd = (e.counts || {}).updated || 0;   // (#869: results updated in place)
    const back = [[e.takes_back, "correction", "corrections"], [e.takes_back_meds, "change to a medication", "changes to medications"]].filter(([k]) => k > 0);
    const chg = (e.counts || {}).changed || 0;   // (#920: records updated in place)
    const what = [importCounts({...e.counts, updated: 0, changed: 0}, false), e.cycle && plural(e.cycle, EXTRA.find(x => x[0] === "cycle")[1])].filter(w => w && w !== "No records").join(", ");
    const had = e.also || {}, only = Object.values(had).filter(Boolean).length === 1;   // (allergies first)
    const parts = [["allergies", ["allergy", "allergies"]], ["results", ["lab result", "lab results"]], ["problems", ["problem", "problems"]],
      ["records", only ? ["record", "records"] : ["other record", "other records"]]].filter(([k]) => had[k]).map(([k, w]) => plural(had[k], w));
    const also = parts.length > 1 ? `${parts.slice(0, -1).join(", ")} and ${parts.at(-1)}` : parts.join("");
    return `Everything this ${typed ? "typed-in" : e.label} import brought is removed${what ? ": " + what.toLowerCase() : ""}` +
      (e.upload != null ? ", and the files uploaded for it" : "") + "." +
      (upd ? ` The ${plural(upd, ["lab result", "lab results"])} it updated ${upd === 1 ? "gets" : "get"} back the value, range and flag ${upd === 1 ? "it" : "they"} had.` : "") +
      (chg ? ` The ${plural(chg, ["record", "records"])} it updated ${chg === 1 ? "gets" : "get"} back what ${chg === 1 ? "it" : "they"} said before.` : "") +
      (!n ? "" : n === 1 ? " The lab-name match made for it is forgotten too: the next import of that name asks about it again."
       : ` The ${n.toLocaleString("en-US")} lab-name matches made for it are forgotten too: the next import of those names asks about them again.`) +
      (!back.length ? "" : back.length === 1 && back[0][0] === 1 ? ` The ${back[0][1]} it brought goes too, unless it was changed since.`
       : ` The ${back.map(([k, one, many]) => plural(k, [one, many])).join(" and ")} it brought go too, but for any changed since.`) +
      (also ? ` The file of a later import had ${also} of these too: they go as well, and importing that file again brings them back.` : "") +
      (!e.requests ? "" : e.requests === 1 ? " The records request linked to it stays marked received: change its status if you're still waiting for records."
       : ` The ${e.requests} records requests linked to it stay marked received: change their status if you're still waiting for records.`) +
      ` This can't be reversed; you can ${typed ? "type them in" : "import the files"} again.`;
  }
  /* an import saved or undone, told to the page (#508) as document's "sg:imports", detail {pid, id, undone, wait(p),
     focus}: Import history reads its list again, the guide its steps, the records page its records (an empty profile's
     card back). Each gives wait() what it's doing, and after an Undo the page may name where focus goes when the card
     isn't shown (focus). -> the detail, once they're done */
  function told(pid, id, undone) {
    if (undone) undoneElsewhere(pid, id);
    const waits = [], detail = {pid: +pid, id, undone, wait: p => waits.push(Promise.resolve(p).catch(() => {})), focus: null};
    document.dispatchEvent(new CustomEvent("sg:imports", {detail}));
    return Promise.all(waits).then(() => detail);
  }
  /* an Undo from a toast (an upload's card's, Type them in's): asked first as Import history asks it, of the import as
     the history has it now (undoAsks; fallback, as the toast knows it, if the list can't be read), then undone and the
     page told (told). -> false: kept; else told's detail. Throws what went wrong, which the toast says */
  async function undoAsk(pid, id, fallback, cycle) {
    const path = `profiles/${encodeURIComponent(pid)}/imports`;
    const now = await api(path).then(r => r.ok ? r.json() : null).catch(() => null);
    const list = (now || {}).imports || [], e = list.find(x => x.id === id && x.state === "active") || list.find(x => x.id === id) || fallback;
    if (e.state === "undone") throw new Error("This import was undone already.");   // (elsewhere, #513: not asked about)
    if (!await ask({title: "Undo this import?", danger: true, action: "Undo import", cancel: "Keep it", message: undoAsks({...e, cycle})})) return false;
    // the import asked about, by when it was saved too: never another that has its id (#512, from before ids stayed
    // their own); one undone already is refused
    const r = await api(`${path}/${id}/undo${e.state === "active" ? "?at=" + e.at : ""}`, {method: "POST"});
    if (!r.ok) { const x = await r.json().catch(() => ({})); throw new Error(typeof x.detail === "string" ? x.detail : `the server answered ${r.status}`); }
    return told(pid, id, true);
  }
  /* focus after a toast's Undo: on line, the one saying it's undone, where it's shown (#504: not the next toast's ✕);
     else (the card put away: the upload dialog closed) once the toast has gone and given focus back where it came
     from, if that left it on a toast or nowhere (#508), where the page names (told's focus), else its first heading */
  function undoneFocus(line, said) {
    const lost = () => { const a = document.activeElement; return !a || a === document.body || !!a.closest("#sgToasts"); };
    if (line && lost() && line.checkVisibility()) { line.tabIndex = -1; line.focus(); return; }
    setTimeout(() => {
      if (!lost()) return;
      const to = said?.focus || [...document.querySelectorAll("main h1, main h2")].find(h => h.checkVisibility() && !h.matches(".vh"));
      if (!to) return;
      if (to.matches("h1, h2, h3")) to.tabIndex = -1;
      to.focus({preventScroll: true});
      to.scrollIntoView({block: "nearest"});
    });
  }
  /* the Undo of an upload's toast (undoAsk), the card then saying it's undone, and focus on that line (undoneFocus) */
  async function undoImport(card, pid, j) {
    // its cycle records as they are now (#542): none once tracking is turned off or they're deleted
    const now = await call(`profiles/${encodeURIComponent(pid)}/jobs/${j.id}`).then(r => r.ok ? r.json() : null).catch(() => null);
    const said = await undoAsk(pid, j.import_id, {label: j.label || j.importer, counts: j.counts, upload: j.upload_id ?? null, takes_back: j.takes_back, takes_back_meds: j.takes_back_meds}, now?.cycle);
    if (!said) return false;
    const line = undoneLine();
    card.replaceChildren(line);
    undoneFocus(line, said);
    toast("Undone: the import's records are gone from the profile.");
  }

  /* (#1383) a lab spreadsheet refused: what to do instead. On Sources for the profile shown, Type records in shows its
     group (this settled card goes with it, #283) and focus goes to its title, as the way back does; elsewhere (a drop's
     dialog on another page) it's a link there */
  function sheetHelp(pid) {
    return [node("p", {class: "imp-sheet-words", text: SHEET_WORDS}),
      node("div", {class: "row imp-sheet"},
        node("a", {class: "btn small", href: "api/import/templates/lab-results.csv", download: "lab-results.csv", text: "Download the template (lab-results.csv)"}),
        typeInLink(pid, "Type records in")),
      node("p", {class: "imp-stuck"}, "Still stuck? ",
        node("a", {href: ISSUES, target: "_blank", rel: "noopener noreferrer", text: "Open an issue on GitHub"}), STUCK_WORDS)];
  }

  function showFailed(card, text, pid = null, j = null) {   // pid, j: the job failed, offering what it set aside (#1863)
    // the message is plain text; any address in it (the issues page) becomes a link, nothing else is markup. (#1383) A
    // lab spreadsheet's refusal quotes the file's own column names, so none of it is a link: its issue form is below
    const sheet = j?.importer === "csv";
    const plain = plainText(String(text || "The import failed; nothing was saved."));   // (#1818) as util.js's el(): no direction controls
    const parts = sheet ? [plain] : plain.split(/(https:\/\/[^\s)]+[^\s).,])/);
    const said = node("p", {}, node("b", {text: "Not imported. "}),
      parts.map((p, i) => i % 2 ? node("a", {href: p, target: "_blank", rel: "noopener noreferrer", text: p}) : p));
    card.replaceChildren(said, ...(sheet ? sheetHelp(pid) : []));
    const offer = asideOffer(pid, j?.aside, "over");
    if (offer) card.append(offer);
    result(card, said);
    card.classList.add("error");
    settled(card);
    const f = FRAMES.get(card);
    f.end("failed");
    if (!f.card.hidden) announce("Not imported: " + f.title, {error: true});   // (one put away says nothing, #497)
  }

  async function uploaded(opts) {
    opts = opts || {};
    const pid = opts.profileId, up = opts.uploadId, f = own(opts), card = f.body;
    f.step("find", "Starting the import…");
    f.progress(null);
    let r;
    try {
      r = await call(`profiles/${encodeURIComponent(pid)}/uploads/${encodeURIComponent(up)}/import`,
                     {method: "POST", body: JSON.stringify(opts.importer ? {importer: opts.importer} : {})});
    } catch (e) { showFailed(card, "Couldn't reach the server to start the import. Check the connection and try again."); return null; }
    if (r.status === 401) { location.replace("login.html"); return null; }
    if (!r.ok) { showFailed(card, await detail(r)); return null; }
    return poll(card, pid, (await r.json()).id);
  }

  async function poll(card, pid, jid, said = null) {   // said: the stage's words said already
    tag(card, "job", jid);   // which import it is: Sources' "Waiting for you" opens the card there is, not another (#283)
    const f = FRAMES.get(card), began = Date.now();
    let wait = 1000, misses = 0;
    for (;;) {
      await new Promise(go => setTimeout(go, wait));
      let j = null;
      try {
        const g = await call(`profiles/${encodeURIComponent(pid)}/jobs/${jid}`, background());   // (#1063: not use)
        if (g.status === 401) { location.replace("login.html"); return null; }
        if (!g.ok) { showFailed(card, await detail(g)); return null; }
        j = await g.json(); misses = 0;
      } catch (e) {
        misses++;
        f.text("Lost touch with the server; still trying… (the import carries on there)");
      }
      if (j) {
        if (j.state === "done") { showDone(card, pid, j); return j; }
        if (j.state === "failed") { showFailed(card, j.message, pid, j); return j; }
        if (j.state === "discarded") { showCancelled(card, j.message, pid, j); return j; }
        if (j.state === "preview") return jobReview({profile_id: pid, ...j}, card);
        const secs = Math.round((Date.now() - began) / 1000);
        const stage = j.state === "queued" && j.stage !== "saving" ? "queued" : j.stage, words = STAGES[stage] || "Working…";
        if (words !== said) { f.step(stage === "saving" ? "saved" : "find", words); said = words; }   // said once, as it starts
        else f.text(words + (secs >= 5 ? ` (${secs} s)` : ""));
      }
      // about once a second at first; slower for a long import, and slower still while the server can't be reached
      const elapsed = Date.now() - began;
      wait = misses ? Math.min(10000, 1000 * 2 ** misses) : elapsed < 20000 ? 1000 : elapsed < 120000 ? 2000 : 5000;
    }
  }

  // why: the server's, for one it cancelled itself (#542: an upload holding nothing it could import); pid, j: that job,
  // offering what it set aside (#1863: only one with nothing to import has any; a Cancel discards it)
  function showCancelled(card, why, pid = null, j = null, dropped = 0) {
    settled(card);
    const f = FRAMES.get(card), text = why || "Nothing was saved, and the upload was removed.";
    f.end("cancelled");
    const said = node("p", {}, node("b", {text: "Cancelled."}), " " + text);
    card.replaceChildren(said);
    const links = droppedLine(dropped || j?.links_dropped);   // (#1899) an export that only left links out
    if (links) card.append(links);
    if (j) for (const p of ownLine(j)) if (p) card.append(p);   // (visit-prep 8) the uploader's own put back, to them alone
    const offer = asideOffer(pid, j?.aside, "over");
    if (offer) card.append(offer);
    // said where focus didn't go to it (#548: focus on Choose files, an upload holding nothing), as showFailed says
    if (!result(card, said) && !f.card.hidden) announce(`Cancelled: ${f.title}. ${text}`);
  }

  // an import someone else started (a connected source's first pull, connect.js), or one left at its preview (Sources'
  // "Waiting for you", #283, with opts.text: what it says until the preview is there): its progress and preview here
  function follow(opts) {
    const f = own(opts || {}), text = opts.text || STAGES.parsing;
    f.step("find", text);
    return poll(f.body, opts.profileId, opts.jobId, text);
  }

  // reviewsAgain(pid): the profile's open reviews read again, as after a save: cycle tracking turned on or off, or its
  // records deleted (sources-cycle.js, #530: a review kept offering the cycle records turning it off left out)
  window.sanguityImport = {uploaded, follow, frame, fresh, importCounts, importParts, undoAsks, undoAsk, undoneFocus, told, undoable, flaggedOf, unitDiffers, unitConverts, reviewsAgain: pid => freshOthers(null, pid)};
})();
