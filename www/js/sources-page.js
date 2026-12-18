/* Sanguity · the Sources page (#166): everything about records coming into a profile, one section at a time, with a
   sidebar of them like Settings' and Admin's. Loaded before the parts' own scripts (import*.js, connect.js,
   providers.js, sources-watch.js, sources-overview.js), which draw their sections as they did on their own pages.

   This script signs the page in (who's signed in, the plain-HTTP warning, Log out), fills the one Profile choice every
   section follows (#profile, the top bar's picker: nav.js, #170), and shows one group of sections at a time, in the
   sidebar every account page has (sidebar.js, #266): All sources (its id overview), then what stays Connected (portals and health
   plans, the phone and watch), what comes in One-off (files, typed in, a Health Link) and the History. The address
   follows the group (sources.html#portals); an address naming something inside a section (#import-12, a record's
   Source link, #100) opens that section's group, and the old pages' addresses (import.html#manual, connect.html,
   providers.html, settings.html#watch: moved.js) land on theirs.

   window.SgSources: ready (a promise of /api/me, or null when there's nothing to show), pid(), profile(),
   canEdit() (owner or editor of the profile chosen), show(group), group() (the id of the group shown, null while
   none is), docsAdded(pid, added, focus) (Documents' Add said, #1862). Files dropped while Documents is shown go to its
   Add documents, the veil saying so (drop.js, #1863). Choosing another profile is a "change" on #profile, as before; showing another group is a "sources:group"
   event on document. */
"use strict";   // $, el and api come from util.js
const SgSources = (() => {
  const main = $("main.src"), sel = $("#profile");
  const GROUPS = SG_PAGES.sources.groups;   // groups.js: one list, which the command palette searches too (#273)
  let ME = null, none = false;   // none: no profile, so no group (#527)
  const profile = () => ME && ME.profiles.find(p => p.id === +sel.value) || null;
  const canEdit = () => { const p = profile(); return !!p && (p.role === "owner" || p.role === "editor"); };

  /* ---------------------------------------------------------------- the sidebar */
  /* the groups that bring records in are for the profile's owners and editors (needs, as Sharing's, #401): for someone
     who can only view it, All sources and the import history; an address naming another shows All sources. Until
     /api/me has said whose this is, every group is (a part's script may show its group as the page loads) */
  const nav = sideNav({id: "srcNav", page: "Sources", groups: GROUPS, find: "Find in Sources", none: q => `Nothing in Sources matches “${q}”.`,
    allowed: g => !none && (!g.needs || !ME || canEdit()) && (!g.cs || sgConnected(ME)), refuse: () => !!profile(),   // (#1096: once /api/me says they're on)
    alias: {zip: "upload", folder: "upload", files: "upload", payment: "manual", "home-reading": "manual", watch: "phone"},   // Add → Home reading (#264);   // the old pages' addresses (import.html#manual, #link, #zip, #payment; settings.html#watch: moved.js)
    later: [[/^import-\d+$/, "history"], [/^conn-\d+$/, "portals"]],   // drawn after the page loads: an import in the history (a record's Source link, #100), a connection
    intro: hint, shown: g => document.dispatchEvent(new CustomEvent("sources:group", {detail: g.id})),
    // All sources' state in a sentence under its title (#1306: sources-overview.js srcFound, loaded after this one);
    // the import history's too (#1308: import-history.js histFound); Phone and watch's and the portals' (#1309:
    // sources-watch.js watchFound, connect.js connFound)
    found: g => g.id === "overview" && typeof srcFound === "function" ? srcFound()
      : g.id === "history" && typeof histFound === "function" ? histFound()
      : g.id === "phone" && typeof watchFound === "function" ? watchFound()
      : g.id === "portals" && typeof connFound === "function" ? connFound() : null});
  const show = (id, opts) => nav.show(id, opts);
  nav.start();
  /* the way back to the getting-started guide (#199): its links here carry ?guide=records or ?guide=phone (util-app.js guideBar) */
  const toGuide = guideBar({records: "Getting started: bring in the first records here, then go back to the guide.",
            phone: "Getting started: set up the phone here, then go back to the guide."}, nav.nav);
  // the import history's section comes from its own script (import-history.js), after this one
  document.addEventListener("DOMContentLoaded", nav.again);
  /* an import's card once it's over (saved, failed or cancelled: import-jobs.js marks it settled) goes when another
     section is shown, so finished cards don't stay under every section, nor pile up (#283); one whose box still has
     a button (Add as documents, #1863) stays, so the offer isn't lost by looking at Documents first (#1888): it goes
     at the next group shown once the button is gone */
  document.addEventListener("sources:group", () => {
    for (const c of document.querySelectorAll(".job[data-settled]")) if (!c.querySelector(".imp-aside button")) c.remove();   // (the whole card, #281)
  });
  /* on a phone the sidebar gives way to All sources' cards, the way into each section (#283, app.css): above the
     others' titles, the way back to them, focus on All sources' title */
  const srcBack = $(".src-back");
  srcBack.replaceChildren(icon("chevron-down"), "All sources");   // its group's name: not "Overview", the bottom bar's records tab (#1076, #1273)
  srcBack.onclick = ev => { ev.preventDefault(); show("overview", {push: true}); const h = $("#groupTitle"); h.tabIndex = -1; h.focus(); };

  /* ---------------------------------------------------------------- Documents (#1862) */
  /* the Documents tab's Add documents (doc-add.js, loaded after this script), with Scan pages on a phone; after an Add,
     how many were added and the way to them on the Documents tab, for the profile they went to (doc-add.js docAddDone
     calls docsAdded here, focus: the dialog closed by the Add, so focus goes to what's said). What was said goes when
     another group or profile is shown */
  const docMsg = $("#srcDocMsg");
  $("#srcDocAdd").addEventListener("click", () => {   // offline, said here, as Upload files says it (import.js)
    if (typeof OFFLINE !== "undefined" && OFFLINE.on) { docMsg.textContent = "You're offline. Adding documents needs the server."; return; }
    docMsg.replaceChildren();
    docAddOpen();
  });
  document.addEventListener("sources:group", () => docMsg.replaceChildren());
  sel.addEventListener("change", () => docMsg.replaceChildren());
  function docsAdded(pid, added, focus) {
    if (pid !== +sel.value) return;   // another profile chosen meanwhile
    docMsg.replaceChildren(...sgAddedLine(pid, added));   // (util-app.js: the offer on an upload's card says it too, #1863)
    if (focus) docMsg.focus();
  }
  /* (#1863) a drop while Documents is shown, for its owners and editors: Add documents with the files, as its button */
  if (typeof SgDrop !== "undefined")
    SgDrop.here({zone: $("#srcDocs"), take: items => docAddOpen(items.map(i => i.file))}, null,
      () => nav.current()?.id === "documents" && canEdit(), p => `Drop to add documents to ${p.name}`);

  /* ---------------------------------------------------------------- whose records, and what you can do here */
  function hint(g = nav.current()) {   // (sideNav's intro gives the group shown, null while searching)
    const p = profile();
    if (!p) return;
    main.dataset.role = canEdit() ? "editor" : "viewer";   // the sidebar lists its groups again (sidebar.js)
    // All sources says its state instead, in a sentence above (#1306: whose they are is the top bar's picker); so do
    // Phone and watch and the portals (#1309); Waiting for you has its own lead (needs-a-look 1)
    $("#introHint").hidden = ["overview", "phone", "portals", "waiting"].includes(g?.id);
    $("#introHint").replaceChildren(el("strong", {text: p.name}), canEdit()
      ? ": what you add here goes into this profile, for everyone it's shared with."
      : ": you can view this profile, so you see what reaches it; its owners and editors add records.");
  }

  /* ---------------------------------------------------------------- start */
  $("#logout").onclick = logOut;   // util-app.js: asks first about what isn't saved (#391)
  const ready = (async () => {
    let r;
    try { r = await api("me"); } catch (e) { return null; }
    if (r.status === 401) { location.replace("login.html"); return null; }
    if (!r.ok) return null;
    const me = await r.json();
    await datesReady();   // dates in this person's time zone and format (dates.js)
    if (me.user.must_change_pw) { location.replace("settings.html#password"); return null; }
    if (me.user.needs_two_factor) { location.replace("settings.html#twofa"); return null; }
    $("#who").textContent = me.user.username;
    { const w = plainHttpWarning(); if (w) { $("#insecure").textContent = w; $("#insecure").hidden = false; } }
    if (!me.profiles.length) { none = true; nav.hide(true); $("#noProfiles").hidden = false; return null; }   // nor in the title (#527)
    ME = me;
    if (SgNav.profiles(me.profiles) == null) { none = true; nav.hide(true); return null; }   // the top bar's picker (nav.js, #170); none when the address names a profile that isn't yours (app test a3: nav.js says so)
    toGuide?.again();   // #199: the profile picked
    sel.addEventListener("change", () => { hint(); show(nav.current()); });   // a group this role can't use: All sources, in the address too
    $("#intro").hidden = false;
    $("#srcDocs").hidden = false;   // Documents' section (#1862), shown with its group, which sideNav lists for owners and editors only
    hint();
    nav.follow();   // the address's group, now that the role is known
    return me;
  })();
  return {ready, pid: () => +sel.value || null, profile, canEdit, show: id => show(id, {push: true}),
    group: () => nav.current()?.id || null, docsAdded};
})();
