/* Sanguity · Sources → All sources (#166, #283, #1273: its id overview): the hub of the Sources page. Waiting for you
   is a group of its own (sources-waiting.js, needs-a-look 1); here, for the profile's owners and editors, how many
   things are, the sentence's link to it, and Add's count (nav.js) told.
   - Where records come from (#srcOverview): a ledger row per way in (#1306), each with how it's doing ("Connected",
     "Not set up"), how many it has brought and when it last did, its name the link to its section; on a phone, where
     the sidebar gives way to them (app.css), one line each, the way into each section. A profile nothing has come into
     yet has an empty state with a picture above them; someone who can only view the profile sees the ways that brought
     it records, and the history.
   - Latest imports (#srcLatest, #1306): the last few, beside them where there's room.
   Above them, under the title, the group's state in a sentence (srcFound, for sidebar.js o.found: "The phone sent
   readings 2 h ago. 2 things are waiting for you."), in place of the page's line about whose records these are.
   Read again when the profile changes, each time All sources is shown, and once an import is saved or undone while
   it's shown (#513, #521).
     GET api/profiles/{pid}/connections         what each connection is doing, and when it last pulled (connect.js's)
     GET api/profiles/{pid}/imports             every import, a sync's naming its connection (import-history.js's)
     GET api/profiles/{pid}/watch/receiver      the phone's setup and its last upload (owners and editors)
     GET api/profiles/{pid}/look/count          how many things are waiting for you (owners and editors) */
"use strict";   // $, el and api come from util.js
(() => {
  const when = fmtWhen;   // dates.js
  const box = $("#srcOverview");
  let seq = 0, cs = false;   // cs: connected sources on (#1096: groups.js sgConnected), else no portals' card or request

  async function get(path) {
    const r = await api(path);
    if (r.status === 401) { location.replace("login.html"); throw new Error("signed out"); }
    const j = await r.json().catch(() => ({}));
    if (!r.ok) throw new Error((typeof j.detail === "string" && j.detail) || r.status + " " + r.statusText);
    return j;
  }
  /* how long ago, for a status line ("synced 2 h ago"); a date once it's a week or more */
  function ago(s) {
    const d = Date.now() / 1000 - s;
    return d < 60 ? "just now" : d < 3600 ? `${Math.floor(d / 60)} min ago` : d < 86400 ? `${Math.floor(d / 3600)} h ago`
      : d < 7 * 86400 ? `${Math.floor(d / 86400)} day${d < 2 * 86400 ? "" : "s"} ago` : fmtD(s * 1000);
  }
  const plural = (n, one, many) => `${n.toLocaleString("en-US")} ${n === 1 ? one : many}`;

  /* ---------------------------------------------------------------- the ways in */
  /* a ledger row each (#1306, the Overview's .ov-row): its icon and name (the link to its section, when it can be
     opened: the whole row answers a press), how it's doing (a dot, --good or --crit, and words; none while it's not set
     up), how many it has brought, when it last did, and a line under them (what it's for, while it isn't used yet; a
     portal's connections). On a phone one line each: the icon, the name and its state */
  function way({id, title, ico, state, st, n, at, sub, link = true}) {
    const g = SG_PAGES.sources.groups.find(x => x.id === id);
    return el("li", {class: "ov-row src-in", "data-way": id, "data-state": state || null},
      el("span", {class: "n src-in-n"}, icon(ico || g.icon), link ? el("a", {href: "#" + id, text: title || g.title}) : el("span", {text: title || g.title})),
      el("span", {class: "src-in-st"}, st || ""),
      el("span", {class: "v src-in-v"}, n || ""),
      el("span", {class: "r src-in-r"}, at ? el("time", {datetime: new Date(at * 1000).toISOString(), title: when(at), text: ago(at)}) : ""),
      sub ? el("div", {class: "s src-in-s"}, sub) : null);
  }
  const count = (list, one, many) => list.length ? plural(list.length, one, many) : "";
  function portals(conns, imports) {
    const live = conns.filter(c => c.state !== "disconnected");
    if (!live.length) return {state: "off", st: "Not set up", sub: "Experimental, not recommended yet: sign in to a patient portal or health plan once, and new records come in by themselves."};
    const syncs = imports.filter(e => e.origin === "sync" && e.state === "active");
    const synced = Math.max(0, ...live.map(c => c.last_sync || 0)), ended = live.filter(c => c.state === "needs reconnect"), stopped = live.filter(c => c.state !== "needs reconnect" && c.warning);
    return {state: ended.length || stopped.length ? "bad" : "ok",
      st: ended.length ? (live.length === 1 ? "Access ended" : `${ended.length} of ${live.length}: access ended`)
        : stopped.length ? (live.length === 1 ? "Stopped syncing" : `${stopped.length} of ${live.length} stopped syncing`)
        : live.length === 1 ? "Connected" : `${live.length} connected`,
      n: count(syncs, "sync", "syncs"), at: synced || null,
      sub: el("ul", {class: "src-in-list"}, ...live.map(c => {
        const bad = c.state === "needs reconnect", warn = c.warning && c.warning.text;
        return el("li", {class: bad || warn ? "bad" : null}, bad || warn ? icon("triangle-alert", {label: "Warning:"}) : null,
          el("b", {text: c.source}), ` · ${bad ? "access ended" : warn ? warn : c.phase === "first pull preview" ? "first pull ready to review"
            : c.phase === "first pull" ? "pulling its records for the first time…" : "syncing on a schedule"}`);
      }))};
  }
  /* the phone: waiting for its first upload with a new secret, as Phone and watch says it (sources-watch.js waiting(),
     #1069: the receiver takes nothing signed with the old one) */
  function phone(st) {
    if (!(st.has_secret || st.legacy)) return {state: "off", st: "Not set up", sub: "Steps, sleep, heart rate and weight, sent by the phone app."};
    const waits = !st.last || (st.created && st.last < st.created);
    return {state: waits ? null : "ok", st: waits ? (st.last ? "Waiting for an upload with the new secret" : "Set up · nothing received yet") : "Connected", at: st.last || null};
  }
  function uploads(imports) {
    const all = imports.filter(x => x.origin === "upload" && x.state === "active");   // newest first
    return all.length ? {state: "ok", st: "In use", n: count(all, "upload", "uploads"), at: all[0].at}
      : {state: "off", st: "Nothing uploaded yet", sub: "The export you downloaded from a portal or app: a zip, a folder or single files."};
  }
  /* documents added (Add documents, #1862): each an import of its own, typed in as the server keeps it (doc_add.py's
     format "documents") */
  function docs(imports) {
    const all = imports.filter(x => x.origin === "manual" && x.format === "documents" && x.state === "active");
    return all.length ? {state: "ok", st: "In use", n: count(all, "document", "documents"), at: all[0].at}
      : {state: "off", st: "Nothing added yet", sub: "PDFs and photos of letters, reports and bills, or paper pages scanned on a phone."};
  }
  function typed(imports) {
    const all = imports.filter(x => x.origin === "manual" && x.format !== "documents" && x.state === "active");   // (documents added: Documents' row, #1862)
    return all.length ? {state: "ok", st: "In use", n: count(all, "time", "times"), at: all[0].at}
      : {state: "off", st: "Nothing typed in yet", sub: "Records on paper, or from a portal with no export."};
  }

  /* ---------------------------------------------------------------- the latest imports */
  /* beside the ways in where there's room, under them on a phone (#1306): the last few, newest first, each a row with
     its day's badge (the Overview's Up next), its name the link to it in the import history, and what it brought */
  const LATEST = 5;
  const ORIGIN = {upload: "Uploaded", manual: "Typed in", sync: "Synced", dataset: "Loaded from the command line", build: "From the setup build"};   // (import-history.js's)
  function latest(done) {
    const rows = done.slice(0, LATEST).map(e => {
      const d = zdate(e.at * 1000), what = typeof sanguityImport !== "undefined" ? sanguityImport.importCounts(e.counts) : "";   // import-jobs.js, as import-history.js's
      return el("li", {class: "ov-row up-row src-imp"},
        el("span", {class: "up-date", "aria-hidden": "true"}, el("b", {text: d.getDate()}), el("small", {text: d.toLocaleDateString(undefined, {month: "short"})})),
        el("span", {class: "n"}, el("a", {href: "#import-" + e.id, text: e.name || e.label || "An import"})),
        el("span", {class: "r", text: `${ORIGIN[e.origin] || "Imported"} ${fmtD(e.at * 1000)}${e.by && e.origin !== "build" ? " · " + e.by : ""}`}),   // (who, as in the history; not the build's "setup build" again)
        what && what !== "No records" ? el("span", {class: "s", text: what}) : null);
    });
    $("#srcLatestList").replaceChildren(...rows,
      el("li", {class: "src-latest-foot"}, el("a", {href: "#history", text: done.length > LATEST ? `All ${plural(done.length, "import", "imports")} in Import history` : "Import history"})));
  }

  /* ---------------------------------------------------------------- the sentence */
  /* All sources' state, under its title (#1306, sidebar.js o.found): a portal that needs you, as a warning (--warn,
     never --crit: nothing's out of range); then what last brought records, and when; then how many things are waiting
     for you, the link to Waiting for you (sidebar.js draws {href, text} as a link). Only what the requests above said;
     null till they have */
  let said = null;
  const since = s => (Date.now() / 1000 - s < 7 * 86400 ? "" : "on ") + ago(s);   // "2 h ago", "on Dec 3, 2026"
  function sentence({edit, conns, done, watch, waiting}) {
    const last = done[0], ph = watch && (watch.has_secret || watch.legacy) && watch.last || 0;
    const lastWords = ph && (!last || ph >= last.at) ? `the phone sent readings ${since(ph)}`
      : !last ? null
      : last.origin === "upload" ? `an upload brought records ${since(last.at)}`
      : last.origin === "manual" ? `records were last typed in ${since(last.at)}`
      : `${last.name || last.label || "an import"} brought records ${since(last.at)}`;
    if (!edit) return [last ? `You can view this profile: ${plural(done.length, "import has", "imports have")} brought it records, the latest ${since(last.at)}.`
      : "You can view this profile: nothing has come into it yet."];
    const warns = conns.filter(c => c.state !== "disconnected" && (c.state === "needs reconnect" || c.warning))
      .map(c => ({warn: c.state === "needs reconnect" ? `${c.source} needs you to sign in again.` : `${c.source} has stopped syncing.`}));
    const n = waiting || 0;   // (null: the count couldn't be read, so not said)
    const waits = waiting == null ? null : n ? {href: "#waiting", text: `${plural(n, "thing is", "things are")} waiting for you.`} : "Nothing is waiting for you.";
    return [...warns, lastWords ? `${capFirst(lastWords)}.` : n ? null : "Nothing has come into this profile yet.", lastWords || n ? waits : null];
  }
  window.srcFound = () => said;

  /* nothing has come in yet: what would be here, a picture of the ways in, and the first step */
  function empty(edit) {
    const e = emptyState(edit ? `Nothing has come into this profile yet: each upload, record typed in, ${cs ? "portal and phone" : "and phone"} that brings records is listed here.`
      : "Nothing has come into this profile yet: what brings it records is listed here.", edit ? {href: "#upload", text: "Upload files"} : null, {cls: "src-empty"});
    e.prepend(el("div", {class: "src-pic", "aria-hidden": "true"},
      ...["upload", cs ? "plug" : null, "watch"].filter(Boolean).map(i => el("span", {class: "src-pic-way"}, icon(i))), icon("arrow-right"),
      el("span", {class: "src-pic-to"}, icon("database"))));
    return e;
  }

  async function load() {
    const pid = SgSources.pid(), mine = ++seq, edit = SgSources.canEdit();
    if (!pid) return;
    let conns, imps, watch = null, waits = null;
    try {
      [conns, imps, watch, waits] = await Promise.all([cs ? get(`profiles/${pid}/connections`) : {connections: []}, get(`profiles/${pid}/imports`),
        edit ? get(`profiles/${pid}/watch/receiver`).catch(() => null) : null, edit ? get(`profiles/${pid}/look/count`).catch(() => null) : null]);
    } catch (e) {
      if (mine === seq) { $("#srcList").replaceChildren(el("p", {class: "msg bad", role: "alert", text: "Couldn't read this profile's sources: " + e.message})); box.hidden = false; $("#srcLatest").hidden = true; }
      return;
    }
    if (mine !== seq) return;   // another profile was chosen meanwhile
    const imports = imps.imports || [], waiting = edit && waits ? waits.total || 0 : null;
    if (waits) SgNav.waited(pid, waiting);   // Add's count (nav.js)
    const done = imports.filter(e => e.state === "active"), total = done.length, live = conns.connections.filter(c => c.state !== "disconnected");
    const set = watch && (watch.has_secret || watch.legacy);
    const ways = [
      cs && (edit || live.length) ? way({id: "portals", link: edit, ...portals(conns.connections, imports)}) : null,
      edit && watch ? way({id: "phone", ...phone(watch)}) : null,
      edit || imports.some(x => x.origin === "upload") ? way({id: "upload", title: edit ? null : "Uploads", link: edit, ...uploads(imports)}) : null,
      edit ? way({id: "documents", ...docs(imports)}) : null,
      edit || imports.some(x => x.origin === "manual") ? way({id: "manual", title: edit ? null : "Typed in", link: edit, ...typed(imports)}) : null,
      edit ? way({id: "link", sub: "Experimental: a SMART Health Link or its QR code, from a provider, insurer or app."}) : null,
      way({id: "history", st: total ? plural(total, "import", "imports") : "Nothing imported yet", at: total ? done[0].at : null})].filter(Boolean);   // (the setup build's too)
    const nothing = !live.length && !total && !set;
    $("#srcList").replaceChildren(...[nothing ? empty(edit) : null, nothing && !edit ? null : el("ul", {class: "src-ways"}, ...ways)].filter(Boolean));
    box.hidden = false;
    if (total) latest(done);
    $("#srcLatest").hidden = !total;
    said = sentence({edit, conns: conns.connections, done, watch, waiting});
    sideFound();   // sidebar.js
  }

  (async () => {
    const me = await SgSources.ready;
    if (!me) return;
    cs = sgConnected(me);
    $("#profile").addEventListener("change", () => { said = null; $("#srcLatest").hidden = true; sideFound(); load(); });
    document.addEventListener("sources:group", ev => { if (ev.detail === "overview") load(); });
    // an import of the profile saved or undone, wherever it was (import-jobs.js told, #513: a Review here added, a
    // toast's Undo): the cards and how many are waiting read again, if All sources is shown (sidebar.js's grp-off); else
    // when it's next shown, not refreshing every waiting preview meanwhile beside the one under review (#521)
    document.addEventListener("sg:imports", ev => { if (ev.detail.pid === SgSources.pid() && !box.classList.contains("grp-off")) ev.detail.wait(load()); });
    load();
  })();
})();
