/* Sanguity · Sources → Waiting for you (needs-a-look 1; All sources' card before it, #283, #490): what Sanguity can't
   settle on its own on the profile chosen, for its owners and editors, from one list the server keeps (server/look.py).
   A card per section, its title saying how many, hidden while it has none; with none at all, "Nothing is waiting for
   you." Each section the first 20 and then "Show N more" (#490's few, now 20 in a group of its own).
   - Imports to review: each import left at its preview, a portal's first pull among them, each saying what it would
     bring as the server reads it now, with Review (its preview, opened here: import-jobs.js) and Cancel import…. A
     preview left open when a tab was closed is found again here.
   - Portals: each that needs you (access ended, or stopped syncing), with the way to it.
   - Results in a unit Sanguity can't convert (needs-a-look 4, #1648): a test's results in a unit with no exact
     conversion to its chart's, charted apart and named for their unit. Each with its choices: Keep them as their own
     chart, they're the same unit written another way (only where Sanguity can't tell the two apart), or another test
     (one offered); nothing is saved until Save choice, each with an Undo in its toast. A choice picked and not saved
     stays picked while the list is read again (pending), until the profile changes.
   - Possibly the same: a lab result from two imports (Same result, Not the same), a payment from two (Same payment,
     Two payments), each with an Undo in its toast; a visit, stay, procedure or imaging from two at the same minute with
     the same title (Merge…, the records page with the older one's Merge with… open and the other chosen; Not the
     same, kept: needs-a-look 3).
   - Possibly part of a claim: a payment that may have paid part of a claim's share (Yes, part of it: linked, as on Costs;
     Not this claim, kept: the next claim it may be of is asked about; It paid no claim, which settles it for every claim).
   - Dates that can't be right: a record, or a day of an import's lab results, dated after today, before the birth date
     or before 1900, with Open (the record on the records page, palette.js) when it has one to open, and The date is
     right (needs-a-look 2, #1671: not asked again, with an Undo in its toast).
   - Your answers, closed, under them while there's one: what was answered here (The date is right, Not the same of
     a visit twice, a unit's results kept apart or said to be its chart's unit), each with Ask
     again, which lists it again while it still needs a look; focus then on the next answer, else Your answers, else
     the page's title. Not counted as waiting: with nothing else, "Nothing is waiting for you." above it.
   After an action the list is read again, and focus goes to the same section's next item, else its title, else the
   page's; a refusal (decided in another tab meanwhile) is said in the status line, and the item stays.
   Read when the group is shown, when the profile changes, and once an import is saved or undone while it's shown
   (#513, #521); Add's "Waiting for you" (nav.js) is told its count.
     GET    api/profiles/{pid}/look                 what's waiting (look.listing)
     POST   api/profiles/{pid}/jobs/{id}/discard    Cancel import…
     POST   api/profiles/{pid}/same                 {ref, same}: Same result, Not the same; DELETE .../same/{id} undoes it
     PUT    api/profiles/{pid}/costs/mark           {payment, same}: Same payment, Two payments; same "auto" undoes it.
                                                    {payment, claim}: Yes, part of it; claim 0: It
                                                    paid no claim; claim -1 undoes either
     POST   api/profiles/{pid}/look/marks           {ref, kind: "date_ok" | "not_same_visit"}: The date is right, Not the
                                                    same of a visit twice, No of a part paid; DELETE .../look/marks/{id} undoes it (the
                                                    toast's Undo, Your answers' Ask again)
     POST   api/profiles/{pid}/look/dates           {ref, day: "YYYY-MM-DD", days, mins} (dates.js dayShift): Fix the date…
                                                    for a lab day (needs-a-look 8);
                                                    DELETE .../edits/{id} undoes the batch
     POST   api/profiles/{pid}/look/units           {ref, choice: "apart" | "alias" | "other", target?}: Save choice;
                                                    DELETE .../look/units/{id} undoes a kept one (the toast's Undo, Ask
                                                    again), POST .../labmaps/undo/{change} another test's */
"use strict";   // $, el and api come from util.js
/* where two payments came from, one sentence ("Typed in by you and from a payments file you uploaded"); the same twice, "Both from …" */
function paidFrom(a, b) {
  const low = s => s[0].toLowerCase() + s.slice(1);
  return a && b ? a === b ? `Both ${low(a)}` : `${a} and ${low(b)}` : a || b || "Two imports";
}
/* how a waiting import stands, as its review says it (import-jobs.js): a choice its rows wait for, asked and not made, or
   (its dates, month first or day first) not made with one answer; "All in the profile already" only where the profile
   has records of it, and of what was read only where some wasn't (unread, unchecked). Stale: read before the profile changed */
function importSays(job) {
  if (job.question === "columns") return "Columns to match";
  if (job.choices && !job.choice) return "Needs your choice";
  if (job.new !== false || job.stale) return "Ready to review";
  if (sgDatesAsked(job)) return "Needs your choice";
  if (job.scan && SgScanCheck.left(job)) return "Waiting for your check";
  if (job.scan && SgScanCheck.out(job)) return "Every value left out";
  const part = job.unread || job.unchecked;
  return sgHere(job) ? part ? "All that was read is in the profile already" : "All in the profile already" : part ? "Nothing new in what was read" : "Nothing new to add";
}
(() => {
  const wait = $("#waiting"), waitList = $("#srcWait"), review = $("#srcReview"), msg = $("#lookMsg");
  const none = emptyState("Nothing is waiting for you.");
  none.id = "lookNone";
  none.hidden = true;
  $("#lookSaid").before(none);   // (above Your answers, which isn't waiting)
  let seq = 0;

  async function get(path) {
    const r = await api(path);
    if (r.status === 401) { location.replace("login.html"); throw new Error("signed out"); }
    const j = await r.json().catch(() => ({}));
    if (!r.ok) throw new Error((typeof j.detail === "string" && j.detail) || noAnswer(r));
    return j;
  }
  /* how long ago, for a status line ("uploaded 2 h ago"); a date once it's a week or more (sources-overview.js's) */
  function ago(s) {
    const d = Date.now() / 1000 - s;
    return d < 60 ? "just now" : d < 3600 ? `${Math.floor(d / 60)} min ago` : d < 86400 ? `${Math.floor(d / 3600)} h ago`
      : d < 7 * 86400 ? `${Math.floor(d / 86400)} day${d < 2 * 86400 ? "" : "s"} ago` : fmtD(s * 1000);
  }
  const plural = (n, one, many) => `${n.toLocaleString("en-US")} ${n === 1 ? one : many}`;
  const money = v => (+v || 0).toLocaleString("en-US", {style: "currency", currency: "USD"});   // "$22.06", as the app writes it (#543)
  // a day as the person writes dates; one before the year 1000 (a placeholder such as 0001-01-01) as the record has it,
  // which a Date can't hold as written (it reads years 0-99 as 1900-1999)
  const day = d => typeof d === "string" && /^\d{4}-\d{2}-\d{2}$/.test(d) ? (d < "1000" ? d : fmtD(dayTs(d))) : fmtD(d);
  /* a refusal in words: "<what>: <the server's>" ("<the server's>" alone with bare), else "<what> (500)." */
  const detail = async (r, what, bare = false) => {
    const e = await r.json().catch(() => ({}));
    return typeof e.detail === "string" ? (bare ? e.detail : `${what}: ${e.detail}`) : `${what} (${r.status}).`;
  };

  /* ---------------------------------------------------------------- the sections */
  const SECTIONS = {
    imports: {box: $("#lookImports"), title: "Imports to review"},
    portals: {box: $("#lookPortals"), title: "Portals"},
    units: {box: $("#lookUnits"), title: "Results in a unit Sanguity can't convert"},   // (needs-a-look 4, #1648)
    same: {box: $("#lookSame"), title: "Possibly the same"},
    parts: {box: $("#lookParts"), title: "Possibly part of a claim"},
    dates: {box: $("#lookDates"), title: "Dates that can't be right"},
  };
  for (const s of Object.values(SECTIONS)) { s.list = s.box.querySelector("ul"); s.h = s.box.querySelector("h2"); s.all = false; }
  // Your answers (needs-a-look 2): drawn as a section is, its summary's heading saying how many (a heading, so moving
  // by headings finds it, as Meds' Past medications'); focus on the summary. Not one of SECTIONS (not waiting)
  const SAID = {box: $("#lookSaid"), title: "Your answers", all: false};
  SAID.list = SAID.box.querySelector("ul");
  SAID.h = SAID.box.querySelector("summary>h2");
  SAID.sum = SAID.box.querySelector("summary");
  const pending = new Map();   // (needs-a-look 4) a unit item's ref -> {choice, target}: picked, not saved

  /* focus after an action in a section: on what's at the item's place now (the next item), else the section's title,
     else the page's (cancel's rule, #490) */
  function focusAfter(key, i) {
    const s = SECTIONS[key], row = s.list.children[i];
    const b = !s.box.hidden && row && row.querySelector("input, button, a");   // (a unit row's first choice, needs-a-look 4)
    if (b) return b.focus();
    const h = !s.box.hidden ? s.h : $("#groupTitle");
    h.tabIndex = -1;
    h.focus();
  }
  const placeOf = (key, li) => [...SECTIONS[key].list.children].indexOf(li);

  /* ---------------------------------------------------------------- imports to review */
  /* an import's preview, opened here: the card it has already (a first pull's, connect.js, or one left open in Upload
     files) brought here and drawn again as the server reads it now (#490: the same file may have been saved since), or
     a new one following it, titled by its format as its row is; focus on it. Once it's saved or cancelled the list is
     read again; the card stays, saying so, until another section is shown (sources-page.js) */
  function open(job) {
    let card = document.querySelector(`.import-job[data-job="${job.id}"]:not([data-settled])`);
    if (card) { review.append(card.closest(".job") || card); window.sanguityImport.fresh(card); }   // its whole card (#281)
    else {
      window.sanguityImport.follow({profileId: SgSources.pid(), jobId: job.id, container: review, title: job.label || "An import",   // its format, as its row (#490)
                                    text: "Opening its preview…"}).then(() => load());
      card = review.lastElementChild.querySelector(".import-job");   // the job's own part of its card (#281)
    }
    card.tabIndex = -1;
    card.focus();
    load();
  }
  async function cancel(job, conn, li) {
    if (!await ask({title: "Cancel this import?", danger: true, action: "Cancel import", cancel: "Keep it",
                    message: conn ? `Nothing from ${conn.source}'s first pull is saved. You can pull again from Portals and health plans.`
                                  : "Nothing from it is saved, and the files uploaded for it are removed. You can upload them again."})) return;
    const at = placeOf("imports", li);
    let r;
    try { r = await api(`profiles/${SgSources.pid()}/jobs/${job.id}/discard`, {method: "POST"}); }
    catch (e) { toast("Not cancelled: the server can't be reached."); return; }
    if (!r.ok) { toast(await detail(r, "Not cancelled")); return; }
    document.querySelector(`.job[data-job="${job.id}"]`)?.remove();   // its card elsewhere, with a Save that can't work now
    toast("Cancelled: nothing from that import was saved.");
    await load();
    focusAfter("imports", at);   // the next thing waiting, else the heading
  }
  function importRow(job) {
    const conn = job.conn, r = job.range, cols = job.question === "columns";
    const said = [importSays(job),
      !cols && r ? (r.from === r.to ? `records from ${fmtD(dayTs(r.from))}` : `records from ${fmtD(dayTs(r.from))} to ${fmtD(dayTs(r.to))}`) : null,
      `${conn ? "pulled" : "uploaded"} ${ago(job.created)}`].filter(Boolean).join(" · ");
    const li = el("li", {class: "src-wait-row", "data-job": job.id}, icon(conn ? "plug" : "upload"),
      el("div", {class: "src-wait-t"}, el("b", {text: conn ? `${conn.source}: its first pull` : job.label || "An import"}), el("p", {text: said})));
    li.append(el("div", {class: "src-wait-acts"},
      el("button", {class: "btn primary small needs-server", type: "button", "data-key": "review" + job.id, onclick: () => open(job)}, cols ? "Match columns" : "Review"),
      el("button", {class: "btn small needs-server", type: "button", "data-key": "cancel" + job.id, onclick: () => cancel(job, conn, li)}, "Cancel import…")));
    return li;
  }

  /* ---------------------------------------------------------------- portals */
  function portalRow(p) {
    return el("li", {class: "src-wait-row bad"}, icon("triangle-alert", {label: "Warning:"}),
      el("div", {class: "src-wait-t"}, el("b", {text: p.ended ? `${p.source}: access ended` : p.source}),
        el("p", {text: p.ended ? "Sign in again to keep it up to date." : p.warning || "It has stopped syncing."})),
      el("div", {class: "src-wait-acts"}, el("a", {class: "btn small", href: "#conn-" + p.id, "data-key": "fix" + p.id, text: p.ended ? "Sign in again" : "Fix it"})));
  }

  /* ---------------------------------------------------------------- possibly the same */
  /* an answer (send) to an item of section key, then the list read again and focus where the item was; refused
     (decided in another tab, the payment marked on Costs), the server's words in the status line and the item kept */
  /* -> whether it was saved */
  async function answer(key, li, send, said, undo) {
    sayIn(msg, "");
    const at = placeOf(key, li);
    let r;
    try { r = await send(); }
    catch (e) { sayIn(msg, "Not saved: the server can't be reached.", true); return false; }
    if (!r.ok) { sayIn(msg, await detail(r, "Not saved", true), true); return false; }
    const j = await r.json().catch(() => ({}));
    toast(typeof said === "function" ? said(j) : said, j.id === null ? {} : {action: "Undo", onAction: async () => {
      let u;
      try { u = await undo(j); } catch (e) { toast("Not undone: the server can't be reached."); return; }
      if (!u.ok) { toast(await detail(u, "Not undone")); return; }
      await load();
    }});
    await load();
    focusAfter(key, at);
    return true;   // (saved: a unit row's pick is forgotten only then, review M4)
  }
  function resultRow(x) {
    const pid = SgSources.pid(), when = day(String(x.a.t || "").slice(0, 10)), name = x.name || "A result";
    const li = el("li", {class: "src-wait-row", "data-ref": x.ref}, icon("test-tube-diagonal"),
      el("div", {class: "src-wait-t"}, el("b", {text: `${name} ${x.a.value ?? ""} ${x.a.unit || ""}`.replace(/\s+/g, " ").trim() + `, ${when}`}),
        el("p", {text: `from “${x.a.label || "an import"}” and from “${x.b.label || "an import"}”`})));
    const go = same => answer("same", li,
      () => api(`profiles/${pid}/same`, {method: "POST", body: JSON.stringify({ref: x.ref, same})}),
      same ? "Linked: shown once now." : "Noted: not the same; not asked again.",
      j => api(`profiles/${pid}/same/${j.id}`, {method: "DELETE"}));
    li.append(el("div", {class: "src-wait-acts"},
      el("button", {class: "btn primary small needs-server", type: "button", "data-key": "same" + x.ref, "aria-label": `Same result: ${name}, ${when}`, onclick: () => go(true)}, "Same result"),
      el("button", {class: "btn small needs-server", type: "button", "data-key": "not" + x.ref, "aria-label": `Not the same: ${name}, ${when}`, onclick: () => go(false)}, "Not the same")));
    return li;
  }
  function paymentRow(x) {
    // (the owner's decision) both kinds said: one counted once on evidence, or a twin counted twice until you say; the
    // other payment's day too when it's another ("Dec 2, 2026 and Dec 4, 2026")
    const other = x.b && x.b.d && x.b.d !== x.d ? day(x.b.d) : null;
    const pid = SgSources.pid(), when = other ? `${day(x.d)} and ${other}` : day(x.d), payee = x.payee || "(no payee)";
    const mark = same => api(`profiles/${pid}/costs/mark`, {method: "PUT", body: JSON.stringify({payment: x.key, same})});
    const li = el("li", {class: "src-wait-row", "data-ref": x.ref}, icon("banknote"),
      el("div", {class: "src-wait-t"}, el("b", {text: `Payment ${money(x.amount)} to ${payee}, ${when}`}),
        el("p", {text: `${paidFrom(x.a.src, x.b.src)}${x.counted_once ? " (counted once)" : " (counted twice for now)"}`})));
    const go = same => answer("same", li, () => mark(same),
      same ? "Noted: the same payment, counted once." : "Noted: two payments, each counted.", () => mark("auto"));
    const what = `${money(x.amount)} to ${payee}, ${when}`;
    li.append(el("div", {class: "src-wait-acts"},
      el("button", {class: "btn primary small needs-server", type: "button", "data-key": "same" + x.ref, "aria-label": `Same payment: ${what}`, onclick: () => go(true)}, "Same payment"),
      el("button", {class: "btn small needs-server", type: "button", "data-key": "two" + x.ref, "aria-label": `Two payments: ${what}`, onclick: () => go(false)}, "Two payments")));
    return li;
  }
  /* (needs-a-look 3) the same appointment from two imports, or the same claim from two kinds of file: Merge… (the records page, the older one's Merge with…
     open and the other chosen: palette.js, drawer.js; nothing merged until Save there) or Not the same (kept) */
  function visitRow(x) {
    const pid = SgSources.pid(), title = x.title || "A visit", kind = KIND_LABEL[x.k] || "Visit";
    const when = fmtDT(x.t) || day(String(x.t || "").slice(0, 10)), what = `${title}, ${when}`;
    const li = el("li", {class: "src-wait-row", "data-ref": x.ref}, icon("stethoscope"),
      el("div", {class: "src-wait-t"}, el("b", {text: what}),
        el("p", {text: `${kind} · from “${x.a.label || "an import"}” and from “${x.b.label || "an import"}”`
          + (x.k === "claim" || x.k === "rx" ? ". Costs counts both until they're merged." : "")})));
    const not = () => answer("same", li,
      () => api(`profiles/${pid}/look/marks`, {method: "POST", body: JSON.stringify({ref: x.ref, kind: "not_same_visit"})}),
      "Noted: not the same; not asked again.", j => api(`profiles/${pid}/look/marks/${j.id}`, {method: "DELETE"}));
    li.append(el("div", {class: "src-wait-acts"},
      el("button", {class: "btn primary small", type: "button", "data-key": "merge" + x.ref, "aria-label": `Merge: ${what}`,
                    "data-tip": "Opens the older record on the Timeline, its Merge with… open and the other chosen. Nothing is merged until you save.",
                    onclick: () => SgPalette.openMerge(x.a.event, x.b.event)}, "Merge…"),
      el("button", {class: "btn small needs-server", type: "button", "data-key": "not" + x.ref, "aria-label": `Not the same: ${what}`, onclick: not}, "Not the same")));
    return li;
  }

  /* a payment that may have paid part of a claim's share: Costs counts both until it's said (Yes links it, No is kept) */
  function partRow(x) {
    const pid = SgSources.pid(), c = x.claim, title = c.title || "a claim", some = c.owe - c.left >= 0.005;
    const what = `${money(x.amount)} to ${x.payee || "(no payee)"}, ${day(x.d)}`, of = `“${title}”, ${day(String(c.d || "").slice(0, 10))}`;
    const li = el("li", {class: "src-wait-row", "data-ref": x.ref}, icon("banknote"),
      el("div", {class: "src-wait-t"}, el("b", {text: `Payment ${what}`}),
        el("p", {text: `Did it pay part of your share of ${of} (${some ? `${money(c.left)} left of ` : ""}${money(c.owe)})? Costs counts both in full until you say.`})));
    const mark = claim => api(`profiles/${pid}/costs/mark`, {method: "PUT", body: JSON.stringify({payment: x.key, claim})});
    const left = j => { const s = ((j.oop || {}).claims || []).find(s => s.id === c.event);   // as Costs shows it now: another payment may be the rest
      return s ? `; ${s.counted >= 0.005 ? money(s.counted) : "nothing"} left` : ""; };
    const yes = () => answer("parts", li, () => mark(c.event), j => `Noted: it paid part of the claim${left(j)}.`, () => mark(-1));
    const none = () => answer("parts", li, () => mark(0), "Noted: it paid no claim; not asked again.", () => mark(-1));
    const no = () => answer("parts", li,
      () => api(`profiles/${pid}/look/marks`, {method: "POST", body: JSON.stringify({ref: x.ref, kind: "not_same_visit"})}),
      "Noted: it didn't pay that claim; not asked again.", j => api(`profiles/${pid}/look/marks/${j.id}`, {method: "DELETE"}));
    li.append(el("div", {class: "src-wait-acts"},
      el("button", {class: "btn primary small needs-server", type: "button", "data-key": "part" + x.ref, "aria-label": `Yes, part of it: ${what}, for ${of}`, onclick: yes}, "Yes, part of it"),
      el("button", {class: "btn small needs-server", type: "button", "data-key": "not" + x.ref, "aria-label": `Not this claim: ${what}, for ${of}`, onclick: no}, "Not this claim"),
      el("button", {class: "btn small needs-server", type: "button", "data-key": "none" + x.ref, "aria-label": `It paid no claim: ${what}`, onclick: none}, "It paid no claim")));
    return li;
  }

  /* ---------------------------------------------------------------- results in a unit Sanguity can't convert */
  /* (needs-a-look 4, #1648) a test's results in a unit with no exact conversion to its chart's: Keep them as their own
     chart, the same unit written another way (only where Sanguity can't tell the two apart: may_alias), or another test
     (one offered); nothing is saved until Save choice, and a choice picked stays while the list is read again (pending) */
  function unitRow(x) {
    const pid = SgSources.pid(), test = x.test || "A test", what = `${test} in ${x.unit}`, name = "unit" + x.ref, was = pending.get(x.ref) || {};
    const when = x.first && x.last && x.first !== x.last ? `${day(x.first)} to ${day(x.last)}` : x.last ? day(x.last) : "";
    const from = (x.imports || []).map(i => `“${i.label || "an import"}”`);
    const src = from.length > 2 ? `${from[0]} and ${plural(from.length - 1, "other import", "other imports")}` : from.join(" and ");
    const seen = [when, src ? `from ${src}` : ""].filter(Boolean).join(", ");
    const keep = () => { const c = li.querySelector(`input[name="${name}"]:checked`); pending.set(x.ref, {choice: c && c.value, target: pick && pick.value}); };
    const radio = (value, words) => el("label", {class: "check"},
      el("input", {type: "radio", name, value, "data-key": value + x.ref, checked: was.choice === value ? "" : null, onchange: keep}), words);
    const pick = x.targets && x.targets.length ? el("select", {"aria-label": `The test the results of ${what} are`, "data-key": "to" + x.ref,
        onchange: () => { li.querySelector(`input[name="${name}"][value="other"]`).checked = true; keep(); }},
      el("option", {value: "", text: "Pick a test"}),
      ...x.targets.map(t => el("option", {value: t.name, text: t.unit ? `${t.name} (${t.unit})` : t.name, selected: was.target === t.name ? "" : null}))) : null;
    const li = el("li", {class: "src-wait-row", "data-ref": x.ref}, icon("ruler"),
      el("div", {class: "src-wait-t"},
        el("b", {text: `${test} · ${plural(x.n || 0, "result", "results")} in ${x.unit}`}),
        el("p", {text: seen ? `${seen}; its chart is in ${x.to_unit}.` : `Its chart is in ${x.to_unit}.`}),
        el("p", {text: "Sanguity converts only by exact, fixed factors, and has none between these."}),
        el("fieldset", {class: "src-unit-pick"}, el("legend", {class: "vh", text: `What are the results of ${what}?`}),
          radio("apart", `Keep them as their own chart, “${x.name}”`),
          x.may_alias ? radio("alias", `They're the same unit as ${x.to_unit}, written another way`) : null,
          pick ? el("div", {class: "src-unit-other"}, radio("other", "They're another test:"), pick) : null)));
    const save = async () => {
      const c = li.querySelector(`input[name="${name}"]:checked`), choice = c && c.value, target = choice === "other" ? pick.value : "";
      if (!choice) { sayIn(msg, `Choose what the results of ${what} are first.`, true); return; }
      if (choice === "other" && !target) { sayIn(msg, "Pick the test they are first.", true); pick.focus(); return; }
      keep();   // (kept until it's saved: a refusal or no server leaves it picked when the list is read again, review M4)
      if (await answer("units", li,
        () => api(`profiles/${pid}/look/units`, {method: "POST", body: JSON.stringify({ref: x.ref, choice, ...(target ? {target} : {})})}),
        choice === "apart" ? `Kept apart: “${x.name}”.` : choice === "alias" ? `Charted with ${test}, as the same unit as ${x.to_unit}.` : `Charted as ${target} now.`,
        j => choice === "other" ? api(`profiles/${pid}/labmaps/undo/${j.change}`, {method: "POST"}) : api(`profiles/${pid}/look/units/${j.id}`, {method: "DELETE"}))) pending.delete(x.ref);
    };
    li.append(el("div", {class: "src-wait-acts"},
      el("button", {class: "btn primary small needs-server", type: "button", "data-key": "save" + x.ref, "aria-label": `Save choice: ${what}`, onclick: save}, "Save choice")));
    return li;
  }

  /* ---------------------------------------------------------------- dates that can't be right */
  const WHY = {ahead: "after today", before_birth: "before the birth date", too_early: "before 1900"};
  function dateRow(x) {
    const pid = SgSources.pid(), title = x.title || "A record";
    // the day it shows here: a day of results whose first carries an offset (x.at) may be written with the day beside (#1671)
    const at = x.at && x.t >= "1000" && isFinite(zParse(x.at)) ? isoDay(zParse(x.at)) : x.t, when = day(at);
    const said = [[x.kind === "lab" ? plural(x.n || 0, "result", "results") : null, x.imp && x.imp.label ? `from “${x.imp.label}”` : null]
      .filter(Boolean).join(", "), WHY[x.why]].filter(Boolean).join(" · ");
    const li = el("li", {class: "src-wait-row", "data-ref": x.ref}, icon("calendar"),
      el("div", {class: "src-wait-t"}, el("b", {text: `${title}, ${when}`}), el("p", {text: said})));
    const fixBox = el("div", {class: "src-date-box"});
    const openFix = () => {
      if (fixBox.firstChild) { fixBox.firstChild.querySelector("input")?.focus(); return; }
      const input = el("input", {type: "date", "aria-label": `New date for ${title}, ${when}`, value: typeof at === "string" && at >= "1000" ? at : ""});
      const saveBtn = el("button", {class: "btn primary small needs-server", type: "submit"}, "Save");
      let busy = false;
      const close = () => { sayIn(msg, ""); fixBox.replaceChildren(); li.querySelector(`[data-key="fix${x.ref}"]`)?.focus(); };
      const form = el("form", {class: "src-date-form",
        onkeydown: ev => { if (ev.key === "Escape") { ev.preventDefault(); ev.stopPropagation(); close(); } },
        onsubmit: async ev => {
          ev.preventDefault();
          if (busy) return;
          const d = input.value.trim();
          if (!/^\d{4}-\d{2}-\d{2}$/.test(d)) { sayIn(msg, "Give the date as YYYY-MM-DD.", true); input.focus(); return; }
          const [days, mins] = dayShift(x.at || x.t, d);
          busy = true;
          saveBtn.disabled = true;
          try {
            await answer("dates", li,
              () => api(`profiles/${pid}/look/dates`, {method: "POST", body: JSON.stringify({ref: x.ref, day: d, days, mins})}),
              j => `Date updated for ${plural(j.n ?? x.n ?? 1, "result", "results")}.`,
              j => api(`profiles/${pid}/edits/${j.id}`, {method: "DELETE"}));
          } finally {
            busy = false;
            saveBtn.disabled = false;
          }
        }},
      el("label", {}, el("span", {text: "New date"}), input),
      saveBtn,
      el("button", {class: "btn small", type: "button", onclick: close}, "Cancel"));
      fixBox.replaceChildren(form);
      input.focus();
    };
    // (needs-a-look 2) the person's own answer: nothing in the record changes, it's only not asked about again
    const right = () => answer("dates", li,
      () => api(`profiles/${pid}/look/marks`, {method: "POST", body: JSON.stringify({ref: x.ref, kind: "date_ok"})}),
      "Noted: the date is right; not asked again.", j => api(`profiles/${pid}/look/marks/${j.id}`, {method: "DELETE"}));
    li.append(el("div", {class: "src-wait-acts"},
      x.kind === "lab" ? el("button", {class: "btn primary small needs-server", type: "button", "data-key": "fix" + x.ref, "aria-label": `Fix the date: ${title}, ${when}`,
                                       onclick: openFix}, "Fix the date…") : null,
      x.event != null ? el("button", {class: "btn small", type: "button", "data-key": "open" + x.ref, "aria-label": `Open: ${title}, ${when}`,
                                      onclick: () => SgPalette.openEvent(x.event)}, "Open") : null,
      el("button", {class: "btn small needs-server", type: "button", "data-key": "ok" + x.ref, "aria-label": `The date is right: ${title}, ${when}`,
                    onclick: right}, "The date is right")), fixBox);
    return li;
  }

  /* ---------------------------------------------------------------- your answers */
  /* an answer given here (needs-a-look 2): what it answered, how many results, who and when, and Ask again, which takes
     it back (the whole day's); then the list read again, focus on the next answer's button, else Your answers, else the
     page's title; refused, the server's words in the status line */
  async function askAgain(x, li) {
    sayIn(msg, "");
    const at = [...SAID.list.children].indexOf(li);
    let r;
    try { r = await api(`profiles/${SgSources.pid()}/look/${x.kind === "unit" ? "units" : "marks"}/${x.id}`, {method: "DELETE"}); }
    catch (e) { sayIn(msg, "Not saved: the server can't be reached.", true); return; }
    if (!r.ok) { sayIn(msg, await detail(r, "Not saved", true), true); return; }
    toast("Asked again.");
    await load();
    const b = !SAID.box.hidden && SAID.list.children[at]?.querySelector("button");
    if (b) return b.focus();
    const h = !SAID.box.hidden ? SAID.sum : $("#groupTitle");
    if (h === $("#groupTitle")) h.tabIndex = -1;
    h.focus();
  }
  function saidRow(x) {
    if (x.kind === "unit") {   // (needs-a-look 4, #1648) a unit's results kept apart, or said to be its chart's unit
      const what = `${x.test || "A test"} in ${x.unit || "another unit"}`;
      const said = (x.choice === "alias" ? `Said it's the same unit as ${x.to_unit || "its chart's"}` : "Kept as their own chart")
        + (x.by ? ` · ${x.by}` : "") + (x.at ? ` · ${fmtD(x.at * 1000)}` : "");
      const li = el("li", {class: "src-wait-row", "data-mark": "unit" + x.id}, icon("ruler"),
        el("div", {class: "src-wait-t"}, el("b", {text: what}), el("p", {text: said})));
      li.append(el("div", {class: "src-wait-acts"},
        el("button", {class: "btn small needs-server", type: "button", "data-key": "again-unit" + x.id, "aria-label": `Ask again: ${what}`,
                      onclick: () => askAgain(x, li)}, "Ask again")));
      return li;
    }
    // its day as listed when answered; none (an answer from a hand-made export) leaves it out, never "Jan 1, 1970"
    const when = typeof x.t === "string" && x.t ? day(x.t) : "", name = (x.title || "A record") + (when ? `, ${when}` : "");
    const paid = x.of === "payment" ? /^(\S*) (.*)$/s.exec(x.label || "") || ["", "", ""] : null;   // the payment's day and payee (look.say)
    const said = (paid ? `Said the payment${paid[1] ? ` of ${day(paid[1])}` : ""} to ${paid[2] || "(no payee)"} didn't pay part of it`
      : x.kind === "not_same_visit" ? "Said the two aren't the same"   // (needs-a-look 3) a visit twice
      : "Said the date is right" + (x.n > 1 ? ` (${plural(x.n, "result", "results")})` : ""))
      + (x.by ? ` · ${x.by}` : "") + (x.at ? ` · ${fmtD(x.at * 1000)}` : "");
    const li = el("li", {class: "src-wait-row", "data-mark": x.id}, icon(x.of === "payment" ? "banknote" : x.kind === "not_same_visit" ? "stethoscope" : "calendar"),
      el("div", {class: "src-wait-t"}, el("b", {text: name}), el("p", {text: said})));
    li.append(el("div", {class: "src-wait-acts"},
      el("button", {class: "btn small needs-server", type: "button", "data-key": "again" + x.id, "aria-label": `Ask again: ${name}`,
                    onclick: () => askAgain(x, li)}, "Ask again")));
    return li;
  }

  /* ---------------------------------------------------------------- drawing */
  /* a section (SECTIONS', or Your answers): its title with how many, its first FEW rows, then "Show N more" for the
     rest, which stay shown until the profile changes (focus on the first of them) */
  const FEW = 20;
  function section(s, items, row, n) {
    const had = s.list.contains(document.activeElement) && document.activeElement.dataset.key;
    const few = s.all || items.length <= FEW ? items : items.slice(0, FEW);
    s.list.replaceChildren(...few.map(row));
    if (few.length < items.length) {
      s.list.append(el("li", {class: "src-wait-more"}, el("button", {class: "btn quiet small", type: "button", "data-key": "more", onclick: () => {
        s.all = true;
        section(s, items, row, n);
        s.list.children[FEW]?.querySelector("input, button, a")?.focus();   // the first of the rest
      }}, `Show ${(items.length - few.length).toLocaleString("en-US")} more`)));
    }
    s.h.textContent = `${s.title} (${n.toLocaleString("en-US")})`;
    if (had) s.list.querySelector(`[data-key="${had}"]`)?.focus();
    return items.length;
  }
  function draw(j) {
    const c = j.counts || {};
    // imports: not the one open below (its card says what it would bring)
    const jobs = (j.imports || []).filter(x => !review.querySelector(`.import-job[data-job="${x.id}"]:not([data-settled])`));
    section(SECTIONS.imports, jobs, importRow, jobs.length);
    if (!jobs.length && review.children.length) waitList.append(el("li", {class: "src-wait-none", text: "Nothing else is waiting for you."}));
    SECTIONS.imports.box.hidden = !jobs.length && !review.children.length;
    SECTIONS.portals.box.hidden = !section(SECTIONS.portals, j.portals || [], portalRow, c.portals || 0);
    SECTIONS.units.box.hidden = !section(SECTIONS.units, j.units || [], unitRow, c.units || 0);   // (needs-a-look 4)
    const part = x => x.kind === "part";   // (counted with the same: a section of their own)
    SECTIONS.same.box.hidden = !section(SECTIONS.same, (j.same || []).filter(x => !part(x)), x => x.kind === "payment" ? paymentRow(x) : x.kind === "visit" ? visitRow(x) : resultRow(x), (c.same || 0) - (j.parts || 0));
    SECTIONS.parts.box.hidden = !section(SECTIONS.parts, (j.same || []).filter(part), partRow, j.parts || 0);
    SECTIONS.dates.box.hidden = !section(SECTIONS.dates, j.dates || [], dateRow, c.dates || 0);
    SAID.box.hidden = !section(SAID, (j.said && j.said.items) || [], saidRow, (j.said && j.said.n) || 0);   // (open or closed as it was)
    none.hidden = Object.values(SECTIONS).some(s => !s.box.hidden);   // (Your answers isn't waiting)
    wait.hidden = false;
  }

  /* nothing of a profile's list left: its sections and their rows, and the "nothing" line (another profile chosen, or a
     read that failed: never the last profile's rows under this one's title) */
  function clear() {
    for (const s of [...Object.values(SECTIONS), SAID]) { s.list.replaceChildren(); s.box.hidden = true; s.all = false; }
    SAID.box.open = false;
    none.hidden = true;
    pending.clear();   // (a choice picked on another profile's list)
  }

  async function load() {
    const pid = SgSources.pid(), mine = ++seq;
    if (!pid || !SgSources.canEdit()) { clear(); wait.hidden = true; return; }
    let j;
    try { j = await get(`profiles/${pid}/look`); }
    catch (e) {
      if (mine === seq) { clear(); sayIn(msg, "Couldn't read what's waiting for you: " + e.message, true); wait.hidden = false; }
      return;
    }
    if (mine !== seq) return;   // another profile was chosen meanwhile
    if (msg.classList.contains("bad") && /^Couldn't read/.test(msg.textContent)) sayIn(msg, "");
    draw(j);
    SgNav.waited(pid, (j.counts || {}).total || 0);   // Add's count (nav.js)
  }
  const shown = () => !wait.classList.contains("grp-off");

  (async () => {
    const me = await SgSources.ready;
    if (!me) return;
    $("#profile").addEventListener("change", () => {
      review.replaceChildren();
      clear();
      sayIn(msg, "");
      if (shown()) load(); else wait.hidden = true;
    });
    document.addEventListener("sources:group", ev => { if (ev.detail === "waiting") load(); });
    // an import of the profile saved or undone, wherever it was (import-jobs.js told, #513: a Review here added, a
    // toast's Undo): what's waiting read again, if Waiting for you is shown (sidebar.js's grp-off); else when it's next
    // shown, not refreshing every waiting preview meanwhile beside the one under review (#521)
    document.addEventListener("sg:imports", ev => { if (ev.detail.pid === SgSources.pid() && shown()) ev.detail.wait(load()); });
    if (shown()) load();   // the address named it: shown before this script listened
  })();
})();
