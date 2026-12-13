/* Sanguity · Add documents (documents 2, #1400): an editor's own files added on the Documents tab, several at once,
   each a document of its own or, chosen in the dialog, one PDF of photos as pages in the order listed.

   What it sends: the files as one upload (POST …/uploads, PUT each file, finish: the upload routes Sources and a bill's
   file use), then POST …/documents/add with their names in order, how to add them, and the browser's local time (the
   server takes it only within a day of its own). One upload, because the server checks every file before it keeps any
   (an Add is all or nothing) and makes each document an import and an upload of its own (server/doc_add.py), so each
   can be deleted on its own later; once added, the upload that was sent is gone.

   Already here (409): the server names each file it matched (known) and keeps the upload, so "Skip the ones already
   here" adds the rest without sending them again; any other refusal is said as the server words it, and the upload is
   discarded. Cancel, or the dialog closed, discards an upload still kept. Nothing is kept here but on its way.

   docAddOpen(files): the dialog (a sheet on a phone); docAddSend(files, opts): the send, for Scan pages too (Task 9);
   docAddResume(): Add → Add documents (#add-documents). Plain script, loaded by index.html after documents.js; all
   files share one global scope. */
"use strict";
const DOC_ADD_ACCEPT = ".pdf,.jpg,.jpeg,.png,application/pdf,image/jpeg,image/png";
let docAddUI = null;   // the dialog while it's open: {d, files, kept, ...}

/* the browser's local time, as the server takes it: YYYY-MM-DDTHH:MM:SS */
function docAddAt(d = new Date()) {
  const p = n => String(n).padStart(2, "0");
  return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())}T${p(d.getHours())}:${p(d.getMinutes())}:${p(d.getSeconds())}`;
}
/* each file's name in the upload: as the upload keeps it (NFC; no slash, backslash or control character), and one
   already used (in any letter case: the upload's names are) given " (2)" before its extension */
function docAddNames(files) {
  const seen = new Set();
  return files.map(f => {
    const name = (f.name || "").normalize("NFC").replace(/[\\/\u0000-\u001f\u007f]/g, "_").trim() || "file";
    const dot = name.lastIndexOf("."), base = dot > 0 ? name.slice(0, dot) : name, ext = dot > 0 ? name.slice(dot) : "";
    let out = name;
    for (let k = 2; seen.has(out.toLowerCase()); k++) out = `${base} (${k})${ext}`;
    seen.add(out.toLowerCase());
    return out;
  });
}
const docAddFail = (status, detail, more = {}) => Object.assign(new Error(detail), {status, detail, known: null, upload: null, ...more});

/* the files sent and added: one upload (or the one kept from a refusal, upload: {id, names}), then the Add.
   -> {added, skipped, upload}; a refusal throws {status, detail, known, upload} (upload kept only on a 409) */
async function docAddSend(files, {one = false, title = null, skip = false, upload = null} = {}) {
  const pid = PROFILE.id;
  const call = async (path, opts) => {
    let r;
    try { r = await api(`profiles/${pid}/${path}`, opts); }
    catch (e) { throw docAddFail(0, "Couldn't reach the server: " + e.message); }
    const j = await r.json().catch(() => ({}));
    if (!r.ok) throw docAddFail(r.status, typeof j.detail === "string" ? j.detail : `The server said ${r.status}.`, {known: Array.isArray(j.known) ? j.known : null});
    return j;
  };
  const drop = id => api(`profiles/${pid}/uploads/${id}`, {method: "DELETE"}).catch(() => {});
  let up = upload;
  if (!up) {
    const id = (await call("uploads", {method: "POST"})).id, names = docAddNames(files);
    try {
      for (let i = 0; i < files.length; i++)
        await call(`uploads/${id}/files?path=${encodeURIComponent(names[i])}`, {method: "PUT", body: files[i], headers: {"Content-Type": "application/octet-stream"}});
      await call(`uploads/${id}/finish`, {method: "POST"});
    } catch (e) { drop(id); throw e; }
    up = {id, names};
  }
  try {
    const j = await call("documents/add", {method: "POST", body: JSON.stringify({upload: up.id, files: up.names, one: !!one,
      title: title || null, skip_known: !!skip, at: docAddAt()})});
    return {added: j.added || [], skipped: j.skipped || [], upload: up};
  } catch (e) {
    if (e.status === 409) e.upload = up;   // kept for Skip the ones already here
    else drop(up.id);
    throw e;
  }
}

/* what a file already here matched, in the dialog's words; name: the file's name as the person picked it (the
   upload's may have " (2)" added) */
function docAddKnown(k, name = k.file) {
  if (k.hidden) return `${name} is already here, on a record that's hidden on the Timeline.`;
  const t = typeof k.t === "string" && /^\d{4}-\d{2}-\d{2}/.test(k.t) ? fmtD(dayTs(k.t.slice(0, 10))) : "";
  return `${name} is already here: ${k.title || "a record with no title"}${t ? ", " + t : ""}`;
}

function docAddOpen(files = []) {
  if (!PROFILE || !canEdit() || typeof OFFLINE !== "undefined" && OFFLINE.on) return;
  if (docAddUI) { docAddPut(files); return; }   // open already: the files join the list
  const pick = el("input", {type: "file", id: "docAddPick", multiple: "", accept: DOC_ADD_ACCEPT, "aria-describedby": "docAddTypes"});
  const list = el("ul", {id: "docAddList", class: "doc-add-list"});
  const count = el("p", {id: "docAddCount", class: "doc-add-count", role: "status"});
  const radio = (value, text, checked) => el("label", {class: "doc-add-how-o"},
    el("input", {type: "radio", name: "docAddHow", value, checked: checked || null}), el("span", {text}));
  const how = el("fieldset", {id: "docAddHow", class: "doc-add-how", "aria-label": "How to add them"},
    radio("each", "Each file a document of its own", true), radio("one", "One document of these pages, in this order", false));
  const msg = el("div", {id: "docAddMsg", class: "doc-add-msg", role: "alert", tabindex: "-1"});
  const go = el("button", {class: "btn primary", type: "button", id: "docAddGo", text: "Add"});
  const skip = el("button", {class: "btn", type: "button", id: "docAddSkip", text: "Skip the ones already here", hidden: true});
  const cancel = el("button", {class: "btn", type: "button", id: "docAddCancel", text: "Cancel"});
  const body = el("div", {class: "sheet-body doc-add-body"},
    el("div", {class: "doc-add-drop"},
      el("label", {class: "btn pick", id: "docAddPickL"}, "Choose files", pick),
      el("span", {class: "doc-add-or", text: "or drop them here"}),
      el("p", {class: "hint", id: "docAddTypes", text: "PDF, JPEG or PNG"})),
    count, list, how, msg);
  const d = phoneSheet("Add documents", body, el("div", {class: "sheet-foot"}, cancel, skip, go));
  d.id = "docAddDlg";
  d.classList.add("doc-add-dlg");
  const ui = docAddUI = {d, pick, list, count, how, msg, go, skip, files: [], kept: null, busy: false};

  pick.addEventListener("change", () => { const f = [...pick.files]; pick.value = ""; docAddPut(f); });
  how.addEventListener("change", () => docAddChanged());
  // files dropped on the dialog join the list (not drop.js's upload: kept from the page's own listeners)
  const dragging = e => [...(e.dataTransfer?.types || [])].includes("Files");
  for (const t of ["dragenter", "dragover"]) d.addEventListener(t, e => {
    if (!dragging(e)) return;
    e.preventDefault(); e.stopPropagation();
    e.dataTransfer.dropEffect = ui.busy ? "none" : "copy";
  });
  d.addEventListener("drop", e => {
    if (!dragging(e)) return;
    e.preventDefault(); e.stopPropagation();
    if (!ui.busy) docAddPut([...e.dataTransfer.files]);
  });
  go.addEventListener("click", () => docAddGo(false));
  skip.addEventListener("click", () => docAddGo(true));
  cancel.addEventListener("click", () => d.close());
  d.addEventListener("close", () => {
    if (ui.kept) api(`profiles/${PROFILE.id}/uploads/${ui.kept.id}`, {method: "DELETE"}).catch(() => {});   // the server's copy, Skip not taken
    ui.kept = null;
    if (docAddUI === ui) docAddUI = null;
    d.remove();
  });
  docAddPut(files);
  openDialog(d, {as: PHONE.matches ? "sheet" : "center"});
  (files.length ? go : pick).focus();
}

/* files joining the list (chosen, or dropped) */
function docAddPut(files) {
  const ui = docAddUI;
  if (!ui || ui.busy || !files.length) return;   // (the picker and the radios are off while an Add is on its way)
  ui.files.push(...files);
  docAddChanged();
}
/* the list changed: a kept upload no longer matches it, so it's discarded, and what was said goes */
function docAddChanged() {
  const ui = docAddUI;
  if (!ui || ui.busy) return;   // never mid-send: the kept upload may be the one a Skip is sending
  if (ui.kept) { api(`profiles/${PROFILE.id}/uploads/${ui.kept.id}`, {method: "DELETE"}).catch(() => {}); ui.kept = null; }
  ui.msg.replaceChildren(); ui.skip.hidden = true;
  docAddDraw();
}
function docAddDraw() {
  const {files, list, count, how, go} = docAddUI;
  const n = files.length;
  count.textContent = n ? `${n} file${n === 1 ? "" : "s"}: ${files.map(f => f.name).join(", ")}` : "";
  how.hidden = n < 2;
  if (n < 2) how.querySelector("input[value=each]").checked = true;   // (one is chosen only by the person, for two or more)
  go.setAttribute("aria-disabled", String(!n));
  list.replaceChildren(...files.map((f, i) => {
    const b = (cls, label, text, off, act) => el("button", {class: "btn quiet doc-add-mv " + cls, type: "button", "aria-label": label,
      "aria-disabled": off ? "true" : null, text, onclick: () => { if (!off && !docAddUI.busy) act(); }});
    return el("li", {}, el("span", {class: "doc-add-name", text: f.name}),
      b("up", `Move ${f.name} up`, "↑", i === 0, () => docAddMove(i, -1)),
      b("down", `Move ${f.name} down`, "↓", i === n - 1, () => docAddMove(i, 1)),
      b("x", `Remove ${f.name}`, "✕", false, () => docAddRemove(i)));
  }));
}
/* a file moved up or down: focus stays on its button, or the other way's where it can't go further */
function docAddMove(i, by) {
  const {files, list} = docAddUI, j = i + by;
  [files[i], files[j]] = [files[j], files[i]];
  docAddChanged();
  const li = list.children[j], same = li?.querySelector(by < 0 ? ".up" : ".down");
  (same?.getAttribute("aria-disabled") === "true" ? li.querySelector(by < 0 ? ".down" : ".up") : same)?.focus();
}
function docAddRemove(i) {
  const {files, list, pick} = docAddUI;
  const name = files[i].name;
  files.splice(i, 1);
  docAddChanged();
  const next = (list.children[i] || list.children[i - 1])?.querySelector(".x");
  (next || pick).focus();
  announce(`Removed ${name}.`);
}

/* an Add on its way: the picker, the radios and drops off (each would change what's being sent), on again after */
function docAddBusy(ui, on) {
  ui.busy = on;
  if (on) ui.d.setAttribute("aria-busy", "true"); else ui.d.removeAttribute("aria-busy");
  ui.pick.disabled = on;
  for (const r of ui.how.querySelectorAll("input")) r.disabled = on;
}
/* Add, or Skip the ones already here (the upload the server kept, sent again with skip_known) */
async function docAddGo(skipping) {
  const ui = docAddUI;
  if (!ui || ui.busy || !ui.files.length || skipping && !ui.kept) return;
  const pid = PROFILE.id, files = [...ui.files];
  const one = files.length > 1 && ui.how.querySelector("input[value=one]").checked;
  docAddBusy(ui, true);
  ui.msg.replaceChildren(); ui.skip.hidden = true;
  let got;
  try {
    got = await docAddSend(files, {one, skip: skipping, upload: skipping ? ui.kept : null});
  } catch (e) {
    if (docAddUI !== ui) {   // closed while it was on its way: the upload the server kept for Skip is discarded here
      if (e.status === 409 && e.upload) api(`profiles/${pid}/uploads/${e.upload.id}`, {method: "DELETE"}).catch(() => {});
      return;
    }
    ui.kept = e.status === 409 ? e.upload : null;
    if (e.status === 409 && e.known?.length) {
      const picked = new Map((e.upload?.names || []).map((n, i) => [n, files[i]?.name]));   // the upload's names to the files'
      ui.msg.replaceChildren(...e.known.map(k => el("p", {text: docAddKnown(k, picked.get(k.file) || k.file)})));
      ui.skip.hidden = !(!one && e.known.length < files.length);   // some file is new
    } else ui.msg.replaceChildren(el("p", {text: e.detail || e.message}));
    ui.msg.focus();
    return;
  } finally {
    docAddBusy(ui, false);
  }
  ui.kept = null;   // the server took it
  if (docAddUI === ui) ui.d.close();
  docAddDone(pid, got);
}
/* added: the records read again and drawn in place (a profile that had none: its tabs, app.js recordsFirst), the
   Documents tab shown, and a toast */
async function docAddDone(pid, {added, skipped}) {
  const n = added.length;
  toast(!n ? "Nothing added: every file is already here." : n === 1 ? `Added ${added[0].title}.` : `Added ${n} documents.`);
  if (!n || !PROFILE || PROFILE.id !== pid) return;
  const r = await api(`profiles/${pid}/data`).catch(() => null);
  if (!r || r.status !== 200 || !PROFILE || PROFILE.id !== pid) return;
  await (DATA ? recordsAgain : recordsFirst)(await r.json());
  switchTab("documents");
}

/* Add → Add documents (#add-documents), on this page or arriving from another: the address the tab's again, then
   the dialog for those who can add */
function docAddResume() {
  if (location.hash !== "#add-documents") return;
  history.replaceState(history.state, "", location.pathname + location.search + (DATA ? tabHash() : ""));
  if (canEdit()) docAddOpen();
}
