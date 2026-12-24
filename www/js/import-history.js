/* Sanguity · import history (#24): a section of the Sources page (#166) listing the profile's imports, newest first, with
   who, the importer, the upload's files and counts, and an Undo for owners and editors.
     GET  api/profiles/{pid}/imports              {can_undo, imports: [...]}
     POST api/profiles/{pid}/imports/{id}/undo    removes everything that import brought
   It follows the page's Profile choice, which lists every profile shared with you (sources-page.js); with none, a
   choice of its own. After an import is saved or undone anywhere on the page (import-jobs.js told, #508), the list is read again.
   Each import is #import-<id>: a record's Source link on the main page (sources.js, #100) opens
   sources.html?profile=<pid>#import-<id>, and that import is scrolled to and highlighted.
   The look is the Overview's (#1308): the history's state in a sentence under the group's title (histFound, for
   sidebar.js o.found: "4 imports; the latest, records typed in, on Dec 4, 2026"), then a ledger row per import (.ov-row)
   with its day's badge (Up next's .up-date), its name and where it came from, what it brought by kind, each with its
   kind's icon in its colour (import-jobs.js importParts), and its Undo, quiet, on the right; an undone one greyed, with
   its tag. The category rules are rows of the same ledger.
   Each import still here that brought lab results has What it brought, a side panel (a sheet on a phone) with What's
   new's summary of it: the results its report flags, or a range from settings, in the server's words (news.js, #1670).
   Plain script in its own scope; $, el and api come from util.js, the counts' words and the Undo's question from import-jobs.js (importCounts, undoAsks),
   news.js's words and rows (newsCountsLine, newsFlagHead, newsMoreLine, newsSaidRow), nav.js's phoneSheet and PHONE. */
"use strict";
(function () {
  const ORIGIN = {upload: "Uploaded", manual: "Typed in", sync: "Synced", dataset: "Loaded from the command line", build: "From the setup build"};
  const when = t => fmtDT(t * 1000);   // dates.js
  const whoWhen = e => `${ORIGIN[e.origin] || e.origin} ${when(e.at)}` + (e.by ? ` · ${e.by}` : "");   // the row's, and What it brought's
  let ME = null, PID = null, seq = 0;

  const section = el("section", {class: "card", id: "history", hidden: true, "aria-labelledby": "historyTitle"},
    el("h2", {id: "historyTitle", text: "Import history"}),
    el("p", {class: "hint", text: "Everything imported into this profile, newest first. Undoing an import removes the records, " +
      "files and watch data it brought, a Sanguity export's corrections and changes to medications unless changed since, and the matches and choices " +
      "made in its review that no later import used. The rest of the profile stays as it is."}),
    el("div", {class: "form inline", id: "historyPick", hidden: true}, el("label", {}, "Profile ", el("select", {id: "historyProfile"}))),
    el("div", {class: "row"}, el("span", {class: "msg", id: "historyMsg", role: "status"})),
    el("ul", {class: "hist", id: "historyList", "aria-label": "Imports"}),
    // rules that move a source's entries to another category, now and in its later imports (#237; the drawer makes them)
    el("div", {id: "kindRules", hidden: true}, el("h3", {text: "Category rules"}),
      el("p", {class: "hint", text: "Entries from a source that always go to another category, in every import from it, made with " +
        "Change category on an entry. An entry moved on its own stays where it was put."}),
      el("ul", {class: "hist", id: "kindRuleList", "aria-label": "Category rules"})));
  const CATEGORY = {visit: "Visits", contact: "Calls and chart notes", procedure: "Procedures", imaging: "Imaging", study: "Reports & studies",
                    message: "Messages", appt_msg: "Appointment messages", auto_msg: "Automated messages", letter: "Letters", document: "Documents"};
  ($("main") || document.body).append(section);
  const say = (text, bad = false) => sayIn($("#historyMsg"), text, bad);   // shown and said (util.js, #209)
  const plural = (n, one, many) => `${n.toLocaleString("en-US")} ${n === 1 ? one : many}`;

  /* the history in a sentence (#1308), under the group's title (sidebar.js o.found, sources-page.js asks): how many
     imports, how many of them undone, and the latest still here, by its own name, else by where it came from ("the latest
     still here" when the newest was undone, so an older one isn't called the last import). None
     while it's loading, and for an empty history (its empty state says it) */
  let said = null;
  window.histFound = () => said;
  const NAMED = {manual: "records typed in", build: "the setup build"};
  function sentence(list) {
    if (!list.length) return null;
    const live = list.filter(e => e.state !== "undone"), gone = list.length - live.length, last = live[0];
    const n = plural(list.length, "import", "imports");
    if (!last) return `${n}, ${list.length === 1 ? "undone" : "all undone"}.`;
    const what = `${last.name || NAMED[last.origin] || last.label}, on ${fmtD(last.at * 1000)}`;   // dates.js
    const which = last === list[0] ? "the latest" : "the latest still here";
    return list.length === 1 ? `${n}: ${what}.` : `${n}${gone ? `, ${gone} of them undone` : ""}; ${which}, ${what}.`;
  }
  const tell = list => { said = list && sentence(list); if (typeof sideFound === "function") sideFound(); };   // sidebar.js

  // an import's day, badged as the Overview's Up next does (#1308): the day and the month, and the year when it isn't
  // this one's, short ("Nov '23", on one line in the 52 px badge). Its words are in the row (the date and time it came
  // in), so the badge is a picture of them
  function badge(t) {
    const d = zdate(t * 1000), other = d.getFullYear() !== zdate(Date.now()).getFullYear();
    const mon = d.toLocaleDateString(undefined, {month: "short"});
    return el("span", {class: "up-date", "aria-hidden": "true"}, ...dayBadge(d, other ? `${mon} '${String(d.getFullYear()).slice(-2)}` : mon));
  }

  async function call(path, method = "GET") {
    const r = await api(path, {method});
    if (r.status === 401 && method === "GET") { location.replace("login.html"); throw new Error("signed out"); }   // (a change: said, util.js SIGNED_OUT)
    const j = await r.json().catch(() => ({}));
    if (!r.ok) throw new Error((typeof j.detail === "string" && j.detail) || `The server answered ${r.status}.`);
    return j;
  }

  const counts = e => sanguityImport.importCounts(e.counts);   // in the words the Undo asks in (import-jobs.js, #508)
  // what it brought, by kind, each with its kind's icon in its colour (import-jobs.js importParts, #1308), in the same
  // words as counts(e), joined the same way; an import that saved only what's never named here (#534: cycle records,
  // #223) names its source alone
  function brought(e) {
    const parts = sanguityImport.importParts(e.counts);
    return parts.length ? parts.flatMap((x, i) => {   // the icon kept with the count and its word, the comma with what it follows
      const sp = x.text.indexOf(" ", x.text.indexOf(" ") + 1), rest = (sp < 0 ? "" : x.text.slice(sp)) + (i < parts.length - 1 ? "," : "");
      return [i ? " " : "", el("span", {class: "hist-k"}, el("span", {class: "hist-kn"}, x.mark(), sp < 0 ? x.text : x.text.slice(0, sp)), rest)];
    }) : [e.removal ? "No records" : "From " + e.label];
  }

  /* a row of the ledger (.ov-row, #1308): its day's badge; its name (and its format, when it has a name of its own),
     where it came from, when and who, what it brought and the dates of its records, its files, and its note or when it
     was undone; its Undo on the right. An undone one is greyed, with its tag */
  function item(e, canUndo) {
    const undone = e.state === "undone";
    const li = el("li", {class: "ov-row up-row still hist-row" + (undone ? " undone" : ""), id: "import-" + e.id, tabindex: "-1", "data-import": e.id, "data-format": e.format},
      badge(e.at),
      el("div", {class: "hist-body"},
        el("div", {class: "hd"}, el("b", {class: "n", text: e.name || e.label}), e.name ? el("span", {class: "orig", text: `(${e.label})`}) : null,   // its own name (#38)
          undone ? el("span", {class: "tag", text: "undone"}) : null),
        el("p", {class: "r", text: whoWhen(e)}),   // no name: typed in before it was kept (#325)
        el("p", {class: "what s"}, ...brought(e),
          e.range ? el("span", {class: "hist-range", text: ` (${e.range.from === e.range.to ? recordDate(e.range.from) : recordDate(e.range.from) + " to " + recordDate(e.range.to)})`}) : null),   // dates.js (#317)
        e.files && e.files.length ? el("p", {class: "files s", text: "Files: " + e.files.join(", ") +
          (e.file_count > e.files.length ? ` and ${(e.file_count - e.files.length).toLocaleString("en-US")} more` : "")}) : null,
        e.not_read ? el("p", {class: "files s", text: "Not read: " + e.not_read.join(", ") +
          (e.not_read_count > e.not_read.length ? ` and ${(e.not_read_count - e.not_read.length).toLocaleString("en-US")} more` : "")}) : null,
        undone ? el("p", {class: "s", text: `Undone ${when(e.undone_at)} by ${e.undone_by}.`}) : null,
        !undone && e.note ? el("p", {class: "hint note", text: e.note}) : null));
    const acts = [];
    // (#1670, whats-new 3) what it brought, its flagged results among it, for one still here that brought lab results
    if (brings(e)) {
      const b = el("button", {class: "btn small quiet news-open", type: "button", text: "What it brought",
        "aria-label": `What it brought: ${e.name || e.label}, ${when(e.at)}`, "aria-haspopup": "dialog"});
      b.onclick = () => openNews(e);
      acts.push(b);
    }
    if (!undone && canUndo && e.can_undo) {
      const go = el("button", {class: "btn small quiet undo", type: "button", text: "Undo this import…"});
      go.onclick = () => confirmUndo(e, go);
      acts.push(go);
    }
    if (acts.length) li.append(el("div", {class: "hist-act"}, ...acts));
    return li;
  }

  // asked first, in the app's dialog (ask(), util.js; #363), the red button its action and focus on Keep it; in the
  // words the toast's Undo asks in (import-jobs.js undoAsks, #504), the lab-name matches it forgets read as it's asked.
  // One undone meanwhile (#548: in another tab) is refused without asking, as the toast's Undo is (undoAsk)
  async function confirmUndo(e, opener) {
    const now = await call(`profiles/${PID}/imports`).catch(() => null);
    const cur = ((now || {}).imports || []).find(x => x.id === e.id && x.at === e.at);
    if (cur?.state === "undone") return refused(e, opener, "This import was undone already.", true);
    if (!await ask({title: e.removal ? "Put back what this took out?" : "Undo this import?",
      message: e.removal ? `What comes back: ${counts(e).toLowerCase()}.` :
        sanguityImport.undoAsks({...e, lab_matches: cur?.lab_matches ?? e.lab_matches, also: cur ? cur.also : e.also, requests: cur ? cur.requests : e.requests}) + (e.origin === "dataset" ? " What it replaced when it was loaded won't come back." : ""),
      action: e.removal ? "Put them back" : "Undo import", cancel: "Keep it", danger: true})) return;
    opener.disabled = true;
    say("Undoing…");
    try {
      await call(`profiles/${PID}/imports/${e.id}/undo?at=${e.at}`, "POST");   // this one, never another with its id (#512)
      say(e.removal ? "Undone: the records it took out are back." : `Undone: the ${e.label} import's records are gone from the profile.`);
      await sanguityImport.told(PID, e.id, true);   // the page told, as a toast's Undo tells it (#508): this list read again (below)
      const li = document.getElementById("import-" + e.id);   // drawn again, marked undone: focus on it, not lost with the button
      if (li && opener && !opener.isConnected) li.focus();
    } catch (err) {
      opener.disabled = false;
      return refused(e, opener, "Couldn't undo it: " + err.message);
    }
  }
  // an Undo refused (#548): the list read again, so one undone meanwhile loses its Undo (the page told, its toasts'
  // Undo going too); then why, said, and focus on its Undo, or on its row once that's gone (not on <body>)
  async function refused(e, opener, why, undone) {
    await (undone ? sanguityImport.told(PID, e.id, true) : load());
    say(why, true);
    const li = document.getElementById("import-" + e.id);
    (opener.isConnected ? opener : li?.querySelector("button.undo") || li)?.focus();
  }

  /* (#1670, whats-new 3) What it brought: an import's summary as What's new says it (GET …/news/import/{iid}): what it
     brought and the days it covers, then the results its report flags, or a range from settings, each in the
     server's words (news.js newsSaidRow: Sources hasn't the records, so the name and unit as charted, what was
     reported beside a converted one), the range note under them and the way to Labs' Latest. A side panel, a sheet
     on a phone (nav.js PHONE, phoneSheet), focus on its heading; closed, back on the button pressed, or on the
     import's row if the list was drawn again meanwhile. Only for an import still here that brought lab results */
  const brings = e => e.state !== "undone" && !e.removal && (e.counts?.results || 0) > 0;
  let panel = null, panelSeq = 0;
  async function openNews(e) {
    if (!panel) {
      panel = phoneSheet("What it brought", el("div", {class: "sheet-body"}));
      panel.id = "histNews";
      // (not while it's shown again the other way, a phone turned: openDialog closes and opens it at once)
      panel.addEventListener("close", () => { if (!panel.open && !panel.sgBack?.isConnected) document.getElementById("import-" + panel.dataset.import)?.focus(); });
      PHONE.addEventListener("change", () => { if (panel.open) openDialog(panel, {as: PHONE.matches ? "sheet" : "side"}); });
    }
    const mine = ++panelSeq, pid = PID, body = panel.querySelector(".sheet-body"), h = panel.querySelector(".sheet-hd h2");
    panel.dataset.import = e.id;
    const head = el("p", {class: "news-line"}, el("b", {text: e.name || e.label}), " · " + whoWhen(e));
    body.replaceChildren(head, el("p", {class: "news-msg", id: "histNewsMsg", role: "status", text: "Reading…"}));
    openDialog(panel, {as: PHONE.matches ? "sheet" : "side"});
    h.tabIndex = -1;
    h.focus();
    let j;
    try { j = await call(`profiles/${pid}/news/import/${e.id}`); }
    catch (err) {
      if (mine === panelSeq && panel.open) sayIn(document.getElementById("histNewsMsg"), "Couldn't read what it brought: " + err.message, true);
      return;
    }
    if (mine !== panelSeq || !panel.open) return;   // another opened since, or closed
    const flagged = j.flagged || [], more = j.flagged_more || 0, counts = newsCountsLine(j, d => recordDate(d));
    body.replaceChildren(...[head, counts ? el("p", {class: "news-line", text: counts}) : null,   // (replaceChildren would write a null as "null")
      ...(flagged.length ? [el("h3", {id: "histNewsFlagsH", text: newsFlagHead(flagged.map(newsFlag), more)}),
        el("ul", {class: "news-flags", "aria-labelledby": "histNewsFlagsH"}, ...flagged.map(x => newsSaidRow(x, n => n, t => fmtD(t)))),
        more ? el("p", {class: "hint", text: newsMoreLine(more)}) : null,
        el("p", {class: "news-go"}, el("a", {class: "news-labs", href: `index.html?profile=${pid}#labs-latest`, text: "See them on Labs"})),
        el("p", {class: "hint news-note", text: RANGE_NOTE + (flagged.some(x => x.source === "settings") ? RANGE_NOTE_SETTINGS : "")})] : [])].filter(Boolean));
  }

  async function load() {
    const pid = PID, mine = ++seq;
    if (!pid) { section.hidden = true; return; }
    let r;
    try { r = await call(`profiles/${pid}/imports`); }
    catch (err) { if (mine === seq) { section.hidden = false; tell(null); say("Couldn't load the import history: " + err.message, true); } return; }
    if (mine !== seq) return;   // another profile was chosen meanwhile
    section.hidden = false;
    const list = r.imports || [];
    tell(list);
    $("#historyList").replaceChildren(...(list.length ? list.map(e => item(e, r.can_undo))
      : [emptyState("Nothing has been imported into this profile yet: " + (sgConnected(ME) ? "each upload, record typed in and portal pull" : "each upload and record typed in") + " is listed here, with a way to undo it.",
          r.can_undo ? {href: "#upload", text: "Upload files"} : null, {tag: "li", cls: ""})]));   // #199
    highlight(true);
    await rules(pid, mine, r.can_undo);
  }

  async function rules(pid, mine, canEdit) {
    const box = $("#kindRules");
    if (!canEdit) { box.hidden = true; return; }   // edits are listed to owners and editors
    let r;
    try { r = await call(`profiles/${pid}/edits`); } catch (err) { box.hidden = true; return; }
    if (mine !== seq) return;
    const list = (r.edits || []).filter(x => x.action === "kind_rule");
    box.hidden = !list.length;
    $("#kindRuleList").replaceChildren(...list.map(x => {
      const v = x.value || {}, n = x.ids.length;
      const del = el("button", {class: "btn small quiet", type: "button", text: "Remove", "data-rule": x.id, onclick: async () => {
        const at = [...$("#kindRuleList").children].indexOf(del.closest("li"));
        del.disabled = true;
        try { await call(`profiles/${pid}/edits/${x.id}`, "DELETE"); say("Rule removed, with the changes made with it."); }
        catch (err) { del.disabled = false; say("Couldn't remove the rule: " + err.message, true); return; }
        // the list drawn again without it: focus on the next rule's Remove, else the one before's, else the list's
        // heading, or the history's once none is left (#1204: it fell to the page with the button)
        await load();
        focusNear([...$("#kindRuleList").children], Math.max(at, 0), "button", $("#kindRules").hidden ? $("#historyTitle") : $("#kindRules h3"));
      }});
      // a row of the same ledger (#1308): the rule, what it moves now, and its Remove on the right
      return el("li", {class: "ov-row still hist-rule"}, el("span", {class: "n plain"},
        `${CATEGORY[v.from] || v.from} titled “${v.title}”${v.label ? " from " + v.label : ""} go to ${CATEGORY[v.k] || v.k}`,
        el("span", {class: "r", text: ` · ${n ? `moves ${n.toLocaleString("en-US")} now` : "nothing to move now"}`})), " ", el("span", {class: "hist-act"}, del));
    }));
  }

  // the import a record's Source link names (#import-<id>): scrolled to, highlighted and focused, once per link followed
  let shown = null;
  function highlight(fromLoad) {
    const m = /^#import-(\d+)$/.exec(location.hash);
    document.querySelectorAll("#historyList > li.hl").forEach(li => li.classList.remove("hl"));
    const li = m && document.getElementById("import-" + m[1]);
    if (!li) return;
    li.classList.add("hl");
    if (fromLoad && shown === location.hash) return;   // a reload of the list after an undo: leave the focus where it is
    shown = location.hash;
    li.scrollIntoView({block: "center"});
    li.focus({preventScroll: true});
  }
  addEventListener("hashchange", () => highlight(false));

  function choose(pid) {
    pid = +pid || null;
    if (pid === PID) return;
    PID = pid; say(""); tell(null); load();
  }

  (async () => {
    try { ME = await call("me"); } catch (e) { return; }
    const all = ME.profiles || [];
    if (!all.length) return;
    const page = $("#profile");
    if (page) {   // the page's Profile choice is the same list: follow it
      const follow = () => { if (page.value) choose(page.value); };
      page.addEventListener("change", follow);
      new MutationObserver(follow).observe(page, {childList: true});   // filled in by sources-page.js
      setTimeout(follow, 0);
    } else {   // on a page without one: a choice of its own, over every profile
      const sel = $("#historyProfile");
      sel.replaceChildren(...all.map(p => el("option", {value: p.id, text: p.role === "viewer" ? `${p.name} (view only)` : p.name})));
      let want; try { want = +(new URLSearchParams(location.search).get("profile") || localStorage.getItem("ht-profile")); } catch (e) {}
      if (all.some(p => p.id === want)) sel.value = want;
      $("#historyPick").hidden = false;
      sel.onchange = () => choose(sel.value);
      choose(sel.value);
    }
  })();

  // an import of this profile saved or undone, wherever it was (import-jobs.js told, #508: an upload's card, Waiting
  // for you's review, a toast's Undo, this list's own): the list read again
  document.addEventListener("sg:imports", ev => { if (ev.detail.pid === PID) ev.detail.wait(load()); });
  // (#1670) the import shown undone meanwhile (a toast's Undo follows into the panel, liveFollow): what it brought is gone
  document.addEventListener("sg:imports", ev => {
    const d = ev.detail;
    if (!panel?.open || !d.undone || String(d.id) !== panel.dataset.import) return;
    panelSeq++;   // a read still out isn't drawn over it
    const body = panel.querySelector(".sheet-body");
    body.replaceChildren(body.firstElementChild, el("p", {class: "news-line", text: "Undone: the import's records are gone from the profile."}));
    if (!panel.contains(document.activeElement)) panel.querySelector(".sheet-hd h2").focus();   // (its link had it: gone with it)
  });
})();
