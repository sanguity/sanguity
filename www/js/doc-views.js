/* Sanguity · saved views of the Documents tab (documents 5, #1402; design §5.8): what the tab shows (Inbox or All
   documents, the facets, the search and the sort: documents.js docState) kept under a name, the account's own on each
   profile. CFG.documents.views is this profile's list as GET …/settings gives it (server/docviews.py; no other
   account's, no other profile's); saved whole with the views it was made from (PUT …/doc-views {value, was}, util-app.js
   saveWhole: 409 when changed since in another tab, read again). In the Filters column (the Filters sheet on a phone),
   after Inbox and All documents: each view a button that shows it, the one shown pressed; Pin to Overview and Delete
   (with an Undo) for that one; Save this view… names what's shown now. Pinned (at most 3), a view is a card on the
   Overview of its five newest documents (docViewCards, called by overview.js). Not in the demo, where nothing a visitor
   changes is saved. Plain script, loaded after documents.js; all files share one global scope. */
"use strict";
const DOC_VIEW_PINS = 3, DOC_VIEW_ROWS = 5;
let docViewForm = {open: false, name: ""};   // Save this view…'s form and the name typed: kept across draws and tabs
let docViewSaid = {text: "", bad: false, quiet: false};   // said under the group at its next draw
let docViewShown = "";   // the name of the view last shown or saved: of two with the same filters, the one pressed

/* a name as the server compares names (casefold, near enough: "ß" and "SS" alike) */
const docViewFold = n => n.toUpperCase().toLowerCase();
/* the state view v shows, in docState's shape (the tab's own, or a card's to match with); a Kind the page doesn't list left out */
function docViewState(v) {
  const f = v.filters || {}, set = k => new Set(Array.isArray(f[k]) ? f[k] : []);
  return {q: v.q || "", sort: ["new", "old", "title"].includes(v.sort) ? v.sort : "new", view: f.view === "inbox" ? "inbox" : "all",
    facets: {kind: new Set([...set("kind")].filter(k => k in DOC_KINDS)), tag: set("tag"), from: set("from"), year: set("year"),
      source: set("source"), linked: set("linked")}, key: f.key === true};
}
/* what st shows, as a view keeps it (without its name and pin; the server's docviews.check shape) */
function docViewOf(st = docState) {
  const filters = {};
  if (st.view === "inbox") filters.view = "inbox";
  for (const k of ["kind", "tag", "from", "year", "source", "linked"]) if (st.facets[k].size) filters[k] = [...st.facets[k]];
  if (st.key) filters.key = true;
  return {filters, q: st.q.trim(), sort: st.sort};
}
/* one key for what a view shows, its values in any order */
const docViewKey = v => JSON.stringify([v.q || "", v.sort || "new", v.filters?.view || "all", !!v.filters?.key,
  ...["kind", "tag", "from", "year", "source", "linked"].map(k => (v.filters?.[k] || []).map(String).sort())]);
/* the saved view that is what's shown now, if one is (of two with the same filters, the one last shown or saved) */
function docViewCurrent() {
  const now = docViewKey(docViewOf()), same = (CFG.documents?.views || []).filter(v => docViewKey(v) === now);
  return same.find(v => v.name === docViewShown) || same[0] || null;
}
/* view v shown on the tab (the rows chosen stay chosen); quiet: opened from its card, which says where it goes */
function docViewApply(v, {quiet = false} = {}) {
  const st = docViewState(v);
  docViewShown = v.name;
  Object.assign(docState, {q: st.q, sort: st.sort, view: st.view, key: st.key, facets: st.facets, shown: DOC_PAGE, pid: PROFILE.id});
  if (docUI) { docUI.q.value = docState.q; docUI.sort.value = docState.sort; }
  docTextSearch();
  if (state.tab === "documents" && docUI?.wrap.isConnected) keepFocus(docDraw);
  if (!quiet) announce(`Showing “${v.name}”.`);
}
/* views saved (whole, with those they were made from: changed since elsewhere, refused and read again) on profile pid
   (this one's unless said); focus: where focus goes when what had it was drawn away (as trends-views.js tvStore, #1198) */
async function docViewStore(views, said, {quiet = false, was = CFG.documents.views, focus = null, pid = PROFILE.id, closeForm = false} = {}) {
  let ok = false, now = null;
  try {
    const r = await saveWhole(`profiles/${pid}/doc-views`, views, was);   // (util-app.js, #923, #956)
    const j = await r.json().catch(() => ({}));
    if (r.status === 409) now = await api(`profiles/${pid}/settings`).then(x => x.ok ? x.json() : null).catch(() => null);
    if (PROFILE?.id === pid) {   // (another profile since: its page is its own, nothing of this one said there)
      if (now) applySettings(now);
      if (r.status === 401) docViewSaid = {text: signedOutSaid("try again."), bad: true};   // (#1400)
      else if (!r.ok) docViewSaid = {text: typeof j.detail === "string" ? j.detail : `Couldn't save the views (${r.status}).`, bad: true};
      else { CFG.documents.views = Array.isArray(j.views) ? j.views : views; docViewSaid = {text: said, bad: false, quiet}; }
    }
    ok = r.ok;
  } catch (e) { if (PROFILE?.id === pid) docViewSaid = {text: "Couldn't reach the server: " + e.message, bad: true}; }
  if (ok && closeForm) docViewForm = {open: false, name: ""};   // (Save's own: Pin, Delete and Undo, and a refusal, leave the form and the name typed as they are)
  if (PROFILE?.id !== pid || state.tab !== "documents" || !docUI?.wrap.isConnected) return ok;
  const a = document.activeElement;
  keepFocus(docDraw);
  if (a && a !== document.body && !a.isConnected && document.activeElement === document.body)
    ((focus && $(focus)) || $("#dvSaveOpen") || $("#dvName") || $("#docViewAll"))?.focus();
  return ok;
}
async function docViewSave() {
  const n = docViewForm.name.trim().replace(/\s+/g, " ");
  if (!n) { docViewSaid = {text: "Give the view a name.", bad: true}; keepFocus(docDraw); $("#dvName")?.focus(); return; }
  const views = CFG.documents.views, old = views.find(v => docViewFold(v.name) === docViewFold(n));
  const made = {name: n, ...docViewOf(), pin: !!old?.pin};
  docViewShown = n;   // (before the save's draw, which presses it; refused, no view has the name and the first of its filters is pressed)
  await docViewStore(old ? views.map(v => v === old ? made : v) : [...views, made], old ? `Updated “${n}”.` : `Saved “${n}”.`,
    {focus: "#dvView" + (old ? views.indexOf(old) : views.length), closeForm: true});
}
/* a deleted view's Undo: back among the views as the server has them now, in its place, pinned again only if there's
   room; one saved under its name since is left as it is (tvPutBack's rule, #359). pid: the profile it was deleted on */
async function docViewPutBack(gone, order, pid) {
  const r = await api(`profiles/${pid}/settings`);
  if (!r.ok) throw new Error(`the server answered ${r.status}`);
  const j = await r.json(), now = Array.isArray(j.documents?.views) ? j.documents.views : [];
  if (now.some(v => docViewFold(v.name) === docViewFold(gone.name))) {
    if (PROFILE?.id !== pid) return;
    applySettings(j);
    docViewSaid = {text: `A view called “${gone.name}” was saved since: it's left as it is.`, bad: false};
    if (state.tab === "documents" && docUI?.wrap.isConnected) keepFocus(docDraw);
    return;
  }
  const i = order.indexOf(gone.name), at = n => now.findIndex(v => v.name === n);
  const after = order.slice(i + 1).map(at).find(k => k >= 0), before = order.slice(0, i).reverse().map(at).find(k => k >= 0);
  const next = [...now];
  next.splice(after ?? (before == null ? next.length : before + 1), 0, {...gone, pin: gone.pin && now.filter(v => v.pin).length < DOC_VIEW_PINS});
  if (!await docViewStore(next, `Undone: “${gone.name}” is back.`, {was: now, pid})) throw new Error("it couldn't be saved");
}
/* the group in the Filters column, after Inbox and All documents (documents.js docDraw) */
function docViewGroup() {
  if (sgDemo()) return null;   // (demo mode) nothing a visitor changes is saved: PUT …/doc-views is read-only there
  const views = CFG.documents?.views || [], cur = docViewCurrent();
  const msg = el("p", {class: "hint dv-msg", id: "dvMsg"});
  sayIn(msg, docViewSaid.text, docViewSaid.bad, {say: !docViewSaid.quiet});
  docViewSaid = {text: "", bad: false, quiet: false};
  const list = views.length
    ? el("div", {class: "doc-views", role: "group", "aria-labelledby": "dvHd"}, ...views.map((v, i) => el("button", {class: "doc-view", type: "button",
        id: `dvView${i}`, "aria-pressed": String(v === cur), text: v.name, onclick: () => { if (v !== docViewCurrent()) docViewApply(v); }})))
    : el("p", {class: "hint", id: "dvNone", text: "No saved views yet."});
  const tools = el("div", {class: "dv-tools"});
  if (cur) tools.append(
    el("button", {class: "btn small", type: "button", id: "dvPin", "aria-pressed": String(!!cur.pin), text: "Pin to Overview",
      onclick: () => { const c = docViewCurrent(); if (!c) return keepFocus(docDraw);   // (CFG read again since the draw: the view as it is now)
        return docViewStore(CFG.documents.views.map(v => v === c ? {...v, pin: !v.pin} : v),
          c.pin ? `“${c.name}” is no longer on the Overview.` : `“${c.name}” is pinned to the Overview.`, {focus: "#dvPin"}); }}),
    el("button", {class: "btn small", type: "button", id: "dvDelete", text: "Delete", "aria-label": `Delete the view ${cur.name}`, onclick: async () => {
      const c = docViewCurrent(); if (!c) return keepFocus(docDraw);   // (as Pin's)
      const all = CFG.documents.views, said = `Deleted “${c.name}”.`, gone = {...c}, order = all.map(v => v.name), pid = PROFILE.id;
      if (await docViewStore(all.filter(v => v !== c), said, {quiet: true, focus: docViewForm.open ? "#dvName" : "#dvSaveOpen"}))
        toast(said, {action: "Undo", onAction: () => docViewPutBack(gone, order, pid)});
    }}));
  if (!docViewForm.open) tools.append(el("button", {class: "btn small", type: "button", id: "dvSaveOpen", text: "Save this view…", onclick: () => {
    docViewForm = {open: true, name: cur ? cur.name : ""}; keepFocus(docDraw); $("#dvName")?.focus(); }}));
  const out = el("div", {class: "dv", id: "docViews"}, el("p", {class: "dv-h", id: "dvHd", text: "Saved views"}), list, tools);
  if (docViewForm.open) {
    const name = el("input", {id: "dvName", maxlength: 60, placeholder: "Name, like Dental letters", autocomplete: "off", value: docViewForm.name,
      "aria-describedby": "dvHint"});
    const close = () => { docViewForm = {open: false, name: ""}; keepFocus(docDraw); $("#dvSaveOpen")?.focus(); };
    name.addEventListener("input", () => { docViewForm.name = name.value; });
    name.addEventListener("keydown", ev => {
      if (ev.key === "Enter") { ev.preventDefault(); docViewSave(); }
      if (ev.key === "Escape") { ev.preventDefault(); ev.stopPropagation(); close(); }   // (the form, not the Filters sheet)
    });
    out.append(el("div", {class: "dv-form"}, el("label", {for: "dvName", text: "Name of the view"}), name,
      el("button", {class: "btn small primary", type: "button", id: "dvSave", text: "Save", onclick: docViewSave}),
      el("button", {class: "btn small", type: "button", id: "dvCancel", text: "Cancel", onclick: close})),
      el("p", {class: "hint", id: "dvHint", text: "What's shown now: its filters, search and sort. A view with the same name is replaced."}));
  }
  out.append(msg);
  return out;
}
/* (overview.js renderOverview, the record column after Follow-ups) a card for each view pinned, in the views' order: its
   five newest documents, newest first whatever its sort, found as the tab finds them (docMatch: its search's words, and
   from 3 letters its documents' text, util-app.js docsFound); drawn at once and filled in when the list comes (docLoad,
   the tab's own GET …/documents, asked only when a view is pinned) */
function docViewCards() {
  const pinned = (CFG.documents?.views || []).filter(v => v.pin).slice(0, DOC_VIEW_PINS);
  if (!pinned.length || !PROFILE) return [];
  const off = typeof OFFLINE !== "undefined" && OFFLINE.on, pid = PROFILE.id;
  if (!off) docLoad();
  return pinned.map((v, i) => {
    const body = el("div", {class: "dv-card-body"},
      el("p", {class: "hint", text: off ? "The list of documents needs the server: you're offline." : "Loading documents…"}));
    const card = el("div", {class: "card ov-card dv-card", id: `ovDocView${i}`}, ovHead(v.name),
      el("p", {class: "hint", text: "Your saved view on Documents: only you see it."}), body);
    if (!off) docViewFill(card, body, v, pid);
    return card;
  });
}
async function docViewFill(card, body, v, pid) {
  for (let n = 0; n < 3; n++) {   // (the records changed while the list came: asked again with them, a few times at most)
    await docList?.drawn?.catch(() => {});
    if (!card.isConnected || PROFILE?.id !== pid) return;   // (the Overview drawn again, or another profile, since)
    if (!docList || docList.pid !== pid) docLoad();
    else if (!docList.loading) break;
  }
  if (!docList?.docs || docList.pid !== pid) {
    body.replaceChildren(el("p", {class: "hint", text: "The list of documents couldn't be loaded. Try again in a moment."}));
    return;
  }
  const st = docViewState(v), q = st.q.trim(), found = q.length >= 3 ? await docsFound(pid, q) : new Set();
  if (!card.isConnected || PROFILE?.id !== pid) return;
  const rows = docMatch(docRows(), {...st, sort: "new"}, r => r.ids.some(id => found.has(id)) ? "" : undefined);
  // (the view applied and the tab shown only once words typed in the drawer are kept or let go: drawer.js drawerGuard)
  const go = shownTabs().includes("documents") ? ovGo("documents", rows.length > DOC_VIEW_ROWS ? `All ${rows.length} on Documents` : "Open on Documents",
    () => drawerGuard(() => { docViewApply(v, {quiet: true}); pickTab("documents"); })) : null;
  body.replaceChildren(...(rows.length ? rows.slice(0, DOC_VIEW_ROWS).map(r => eventRow(r.e, [DOC_KINDS[r.kind], r.from].filter(Boolean).join(" · ")))
    : [el("p", {class: "hint", text: "Nothing matches this view now."})]), ...(go ? [el("div", {class: "ov-feat-foot"}, el("span"), go)] : []));
}
