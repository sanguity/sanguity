/* Sanguity · several documents at once (documents 3, #1401): choosing rows on the Documents page, the bar that acts on
   them, and downloading them as one zip.

   The selection is docSel, the same Set as documents.js's docState.picked (one source: its rows' checkboxes, .doc-pick,
   write it, and docDraw drops the ids no longer listed); it's kept for the visit across redraws, filters and the
   records changing, so a document chosen and then filtered out of sight is still counted. Only owners and editors have
   the checkboxes, so only they get the bar; viewers, and a demo session (its visitor is a viewer), never see it.
   Choosing: a click or Space toggles a row's box; Shift+click sets every box from the last one toggled to this one as
   this one is now; Shift+ArrowDown or Shift+ArrowUp on a box chooses it and the next (or previous) row's, focus moving
   there. Select all shown, beside the count, chooses every row in the list (docPickShown).

   The bar (#docBulk, a toolbar over the list, drawn while anything is chosen): "{n} selected" (a polite live region),
   then Add tag and Remove tag (menus of the profile's tags, each its chip; Remove lists only those a chosen document
   has), Kind (the list less Key document: that one is set one document at a time, with its legal kind, in Details),
   From… (a small form under the bar: a name, offered from the records as Details does; empty takes From off, asked
   first when any of them has one, nothing sent when none has), Mark
   filed, Download and Clear. One control of the bar is in the Tab order at a time; Left and Right (Home, End) move
   between them. A change is POST …/documents/bulk with the chosen ids and only what it changes (server/doccat.py
   bulk: every change files them too; a Key document keeps its Kind); its reply carries the records, put in place as
   Details' are (storeRecords), the list asked again, the selection kept, and a toast says how many changed (and how
   many were gone since the page loaded). A refusal is said under the bar in the server's own words.
   Download: one document is its own download (drawer.js docDownload); several, at most 200, are one zip
   (GET …/doc-zip?docs=a,b,c, named by the server as each file's own download is).
   Plain script, loaded in order by index.html after documents.js; all files share one global scope. */
"use strict";
const docSel = docState.picked;   // (lead ruling) the selection is the rows' own Set: never a second one
const DOC_ZIP_MOST = 200;         // server/doccat.py ZIP_MOST
let docBulkUI = null, docBulkAnchor = null, docBulkBusy = false;

// a menu of the bar: its button and its list (nav.js SgNav.menu: arrow keys, Escape, focus back on the button)
function docBulkMenu(id, text, label) {
  const btn = el("button", {class: "btn small doc-bulk-ctl", type: "button", id, text, "aria-haspopup": "menu", "aria-expanded": "false", "aria-controls": id + "List"});
  const list = el("div", {class: "menu-list", id: id + "List", role: "menu", "aria-label": label});
  return SgNav.menu({btn, list, wrap: el("span", {class: "menu doc-bulk-menu"}, btn, list)});
}
function docBulkBuild() {
  const n = el("span", {id: "docBulkN", class: "doc-bulk-n", "aria-live": "polite"});
  const add = docBulkMenu("docBulkAdd", "Add tag", "Add a tag to the selected documents");
  const remove = docBulkMenu("docBulkRemove", "Remove tag", "Remove a tag from the selected documents");
  const kind = docBulkMenu("docBulkKind", "Kind", "Set the Kind of the selected documents");
  kind.list.append(...Object.entries(DOC_KINDS).filter(([k]) => k !== "key").map(([k, t]) =>
    el("button", {class: "menu-item", role: "menuitem", type: "button", tabindex: "-1", text: t, onclick: () => docBulkSend({kind: k})})));
  const btn = (id, text, run) => el("button", {class: "btn small doc-bulk-ctl", type: "button", id, text, onclick: run});
  const from = btn("docBulkFrom", "From…", () => docBulkFromOpen());
  from.setAttribute("aria-expanded", "false"); from.setAttribute("aria-controls", "docBulkFromForm");
  const file = btn("docBulkFile", "Mark filed", () => docBulkSend({filed: true}, n => `Filed ${docCount(n)}.`));
  const dl = btn("docBulkDl", "Download", () => docBulkDownload());
  const clear = btn("docBulkClear", "Clear", () => docBulkClear());
  const bar = el("div", {id: "docBulk", class: "doc-bulk-bar", role: "toolbar", "aria-label": "Selected documents"},
    n, add.wrap, remove.wrap, kind.wrap, from, file, dl, clear);
  // From…: a name for every chosen document (empty takes it off), Save or Enter sends it; Cancel or Escape puts it away
  const fromIn = el("input", {type: "text", id: "docBulkFromIn", maxlength: 200, list: "docBulkFromList", autocomplete: "off"});
  const fromList = el("datalist", {id: "docBulkFromList"});
  const fromSave = el("button", {class: "btn small primary", type: "button", text: "Save"});
  const fromForm = el("div", {class: "doc-bulk-from", id: "docBulkFromForm", hidden: ""},
    el("label", {}, el("span", {text: "From"}), fromIn), fromList, fromSave,
    el("button", {class: "btn small", type: "button", text: "Cancel", onclick: () => docBulkFromClose(true)}));
  fromSave.onclick = async () => {
    // (empty takes From off) none of them has one: nothing to do; some have: asked first
    if (!fromIn.value.trim()) {
      const had = docRows().filter(r => docSel.has(r.doc) && r.from).length;
      if (!had) { docBulkFromClose(true); return; }
      if (!await ask({title: `Take From off ${docCount(had)}?`, action: "Take off", danger: true})) return;
    }
    if (await docBulkSend({from: fromIn.value})) docBulkFromClose(true);
  };
  fromIn.addEventListener("keydown", ev => {
    if (ev.key === "Enter") { ev.preventDefault(); fromSave.click(); }
    else if (ev.key === "Escape") { ev.preventDefault(); ev.stopPropagation(); docBulkFromClose(true); }
  });
  const msg = el("p", {class: "hint doc-bulk-msg"});
  const wrap = el("div", {class: "doc-bulk"}, bar, fromForm, msg);
  // the toolbar's roving focus: one control in the Tab order, the arrows move between those shown
  const ctls = () => [...bar.querySelectorAll(".doc-bulk-ctl")].filter(x => !x.closest("[hidden]") && !x.hidden);
  bar.addEventListener("keydown", ev => {
    const all = ctls(), i = all.indexOf(ev.target);
    if (i < 0 || ev.altKey || ev.ctrlKey || ev.metaKey) return;   // (inside an open menu: the menu's own keys)
    const to = {ArrowRight: all[(i + 1) % all.length], ArrowLeft: all[(i - 1 + all.length) % all.length], Home: all[0], End: all.at(-1)}[ev.key];
    if (to) { ev.preventDefault(); to.focus(); }
  });
  bar.addEventListener("focusin", ev => { if (ctls().includes(ev.target)) docBulkRove(ev.target); });
  docBulkUI = {wrap, bar, n, add, remove, kind, from, file, dl, clear, fromForm, fromIn, fromList, fromSave, msg, ctls, tagsSaid: null};
}
// the control in the Tab order: to (or the one that was, while it's still shown; else the first)
function docBulkRove(to) {
  const all = docBulkUI.ctls();   // (those hidden out of the Tab order too: a menu shown again later isn't a second stop)
  to = all.includes(to) ? to : all.find(x => x.tabIndex === 0) || all[0];
  for (const x of docBulkUI.bar.querySelectorAll(".doc-bulk-ctl")) x.tabIndex = x === to ? 0 : -1;
}
/* drawn after each change to the selection and each draw of the list (documents.js): the bar over the list while
   something is chosen by someone who can change it; taken away otherwise, focus going to the list's first box (or the
   search) if it was on the bar */
function docBulkDraw() {
  if (!docUI) return;
  if (!docSel.size || !canEdit()) {
    if (docBulkUI?.wrap.isConnected) {
      const had = docBulkUI.wrap.contains(document.activeElement);
      for (const m of [docBulkUI.add, docBulkUI.remove, docBulkUI.kind]) m.close();
      docBulkFromClose(false);
      sayIn(docBulkUI.msg, "");
      docBulkUI.wrap.remove();
      if (had) (docUI.list.querySelector(".doc-pick") || docUI.q).focus();
    }
    return;
  }
  if (!docBulkUI) docBulkBuild();
  const u = docBulkUI;
  if (u.wrap.nextElementSibling !== docUI.list) docUI.list.before(u.wrap);
  const said = `${docSel.size} selected`;
  if (u.n.textContent !== said) { u.n.textContent = said; sayIn(u.msg, ""); }   // (a refusal was about the choice before)
  // the tag menus: the profile's tags, by name; Remove only those a chosen document has (left as they are while open)
  const tags = [...(DATA?.docTags || [])].sort((a, b) => a.name.localeCompare(b.name));
  const held = new Set(docRows().filter(r => docSel.has(r.doc)).flatMap(r => r.tags));
  const item = (t, run) => el("button", {class: "menu-item doc-bulk-tag", role: "menuitem", type: "button", tabindex: "-1", onclick: run}, docTagChip(t));
  const sig = JSON.stringify([tags.map(t => [t.id, t.name, t.colour]), [...held]]);
  if (sig !== u.tagsSaid && !u.add.list.matches(":popover-open") && !u.remove.list.matches(":popover-open")) {
    u.tagsSaid = sig;
    u.add.list.replaceChildren(...tags.map(t => item(t, () => docBulkSend({add_tags: [t.id]}))));
    u.remove.list.replaceChildren(...tags.filter(t => held.has(t.id)).map(t => item(t, () => docBulkSend({remove_tags: [t.id]}))));
    u.add.wrap.hidden = !tags.length;
    u.remove.wrap.hidden = !u.remove.list.childElementCount;
  }
  docBulkRove(document.activeElement);
}
/* one change to every chosen document; said: the toast's words for n changed. -> whether it was saved */
async function docBulkSend(change, said = n => `Changed ${docCount(n)}.`) {
  if (docBulkBusy || !docSel.size || !PROFILE) return false;
  const pid = PROFILE.id, docs = [...docSel], u = docBulkUI;
  docBulkBusy = true; u.bar.setAttribute("aria-busy", "true");
  let r, j;
  try {
    r = await api(`profiles/${pid}/documents/bulk`, {method: "POST", body: JSON.stringify({docs, ...change})});
    j = await r.json().catch(() => ({}));
  } catch (err) { sayIn(u.msg, noServer(u.msg), true); return false; }
  finally { docBulkBusy = false; u.bar.removeAttribute("aria-busy"); }
  if (r.status === 401) { sayIn(u.msg, signedOutSaid("try again."), true); return false; }
  if (!r.ok) { sayIn(u.msg, typeof j.detail === "string" ? j.detail : `Couldn't change them (${r.status}).`, true); return false; }
  if (PROFILE?.id !== pid) return true;   // another profile since: its page is drawn already
  if (!j?.records) { location.reload(); return true; }
  sayIn(u.msg, "");
  storeRecords(j.records);   // (as Details' save: the records in place; the list asked again, the selection kept)
  const n = Number.isInteger(j.changed) ? j.changed : docs.length, gone = Array.isArray(j.missing) ? j.missing.length : 0;
  docUndoToast(said(n) + (gone ? ` ${docCount(gone)} chosen ${gone === 1 ? "is" : "are"} no longer in the records.` : ""), j.undo, pid);
  docLoad();
  return true;
}
function docBulkFromOpen() {
  const u = docBulkUI;
  if (!u.fromForm.hidden) { u.fromIn.focus(); return; }
  u.fromList.replaceChildren(...docFromNames().map(v => el("option", {value: v})));   // (doc-details.js)
  const froms = new Set(docRows().filter(r => docSel.has(r.doc)).map(r => r.from));
  u.fromIn.value = froms.size === 1 ? [...froms][0] : "";   // the one they share, if they share one
  u.fromForm.hidden = false; u.from.setAttribute("aria-expanded", "true");
  u.fromIn.focus();
}
function docBulkFromClose(refocus) {
  const u = docBulkUI;
  if (!u || u.fromForm.hidden) return;
  u.fromForm.hidden = true; u.from.setAttribute("aria-expanded", "false");
  if (refocus && u.wrap.isConnected) u.from.focus();
}
function docBulkDownload() {
  const docs = [...docSel], pid = PROFILE?.id;
  if (!docs.length || pid == null) return;
  if (docs.length > DOC_ZIP_MOST) { sayIn(docBulkUI.msg, `Choose at most ${DOC_ZIP_MOST} documents to download at once.`, true); return; }
  sayIn(docBulkUI.msg, "");
  location.href = docs.length === 1 ? docDownload(`api/profiles/${pid}/documents/${encodeURIComponent(docs[0])}`)
    : `api/profiles/${pid}/doc-zip?docs=${docs.map(encodeURIComponent).join(",")}`;
}
function docBulkClear() {
  docSel.clear(); docBulkAnchor = null;
  for (const b of docUI.list.querySelectorAll(".doc-pick")) b.checked = false;
  docBulkDraw();   // (the bar goes; focus to the list's first box)
}
/* the list's Select all shown: every row in it now (not those under Show more, nor filtered away), with any chosen before */
function docPickShown() {
  const had = !!docSel.size;
  for (const b of docBoxes()) docPickSet(b, true);
  docBulkDraw();
  if (!had) announce(`${docSel.size} selected`);   // (the bar, there already, says its own count)
}
/* Shift+click and Shift+arrows on the rows' boxes; the last box toggled is where Shift+click extends from */
const docBoxes = () => docUI ? [...docUI.list.querySelectorAll(".doc-pick")] : [];
function docPickSet(box, on) {
  box.checked = on;
  on ? docSel.add(box.dataset.doc) : docSel.delete(box.dataset.doc);
}
document.addEventListener("click", ev => {   // (before the box's change: its own handler then writes it, as now)
  const box = ev.target.closest?.("#docList .doc-pick");
  if (!box || !ev.shiftKey || docBulkAnchor == null) return;
  const all = docBoxes(), i = all.findIndex(b => b.dataset.doc === docBulkAnchor), k = all.indexOf(box);
  if (i < 0 || k < 0) return;
  for (const b of all.slice(Math.min(i, k), Math.max(i, k) + 1)) if (b !== box) docPickSet(b, box.checked);
});
document.addEventListener("change", ev => {
  const box = ev.target.closest?.("#docList .doc-pick");
  if (box) docBulkAnchor = box.dataset.doc;
});
document.addEventListener("keydown", ev => {
  const box = ev.target.closest?.("#docList .doc-pick");
  if (!box || !ev.shiftKey || ev.altKey || ev.ctrlKey || ev.metaKey || (ev.key !== "ArrowDown" && ev.key !== "ArrowUp")) return;
  const all = docBoxes(), next = all[all.indexOf(box) + (ev.key === "ArrowDown" ? 1 : -1)];
  if (!next) return;
  ev.preventDefault();
  if (docBulkAnchor == null) docBulkAnchor = box.dataset.doc;
  docPickSet(box, true); docPickSet(next, true);
  docBulkDraw();
  next.focus();
});
