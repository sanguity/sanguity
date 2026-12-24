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

   Scan pages (phones only): each picture the camera takes is drawn upright (createImageBitmap reads its EXIF) on a
   canvas at most DOC_SCAN_SIDE pixels on its long side and made a JPEG there, so the server gets plain JPEG pages
   whatever the camera wrote (HEIC too); Done sends them as one document of pages, "Scanned pages". The pages are kept
   apart from the dialog's list, and like the list they don't change while an Add is on its way (ui.busy).

   From a record's drawer (documents 3b, #1766: doc-links.js recDocsPart), docAddOpen(files, {link}): each document
   added is linked to that record (the Add's link), and a file already here linked to it rather than refused (sent
   with skip_known); once added, the drawer is drawn again (doc-links.js recDocsAdded), not the Documents tab shown.

   docAddOpen(files, {link}): the dialog (a sheet on a phone); docAddSend(files, opts): the send, for Scan pages too;
   docAddResume(): Add → Add documents (#add-documents). Plain script, loaded by index.html after documents.js, and by
   sources.html for its Documents group (#1862); all files share one global scope. */
"use strict";
const DOC_ADD_ACCEPT = ".pdf,.jpg,.jpeg,.png,application/pdf,image/jpeg,image/png";
const DOC_SCAN_SIDE = 2400, DOC_SCAN_TITLE = "Scanned pages";
let docAddUI = null;   // the dialog while it's open: {d, files, kept, ...}
/* the profile added to and who may add: the Documents tab's (PROFILE, canEdit: index.html), or Sources' (SgSources,
   sources-page.js: its Documents group, #1862) */
const docAddPid = () => typeof SgSources !== "undefined" ? SgSources.pid() : PROFILE?.id;
const docAddCan = () => typeof SgSources !== "undefined" ? SgSources.canEdit() : canEdit();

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
   -> {added, skipped, upload}; a refusal throws {status, detail, known, upload} (upload kept only on Already here: a 409 with known).
   gone(): whether it was cancelled meanwhile, asked before each step up to the Add: it goes no further, and nothing is added */
async function docAddSend(files, {one = false, title = null, skip = false, upload = null, link = null, gone = () => false} = {}) {
  const pid = docAddPid();
  const call = async (path, opts) => {
    let r;
    try { r = await api(`profiles/${pid}/${path}`, opts); }
    catch (e) { throw docAddFail(0, "Couldn't reach the server: " + e.message); }
    const j = await r.json().catch(() => ({}));
    if (!r.ok) throw docAddFail(r.status, typeof j.detail === "string" ? j.detail : `The server said ${r.status}.`, {known: Array.isArray(j.known) ? j.known : null});
    return j;
  };
  const stop = () => { if (gone()) throw docAddFail(0, "Nothing was added."); };
  const drop = id => api(`profiles/${pid}/uploads/${id}`, {method: "DELETE"}).catch(() => {});
  let up = upload;
  if (!up) {
    const id = (await call("uploads", {method: "POST"})).id, names = docAddNames(files);
    try {
      for (let i = 0; i < files.length; i++) {
        stop();
        await call(`uploads/${id}/files?path=${encodeURIComponent(names[i])}`, {method: "PUT", body: files[i], headers: {"Content-Type": "application/octet-stream"}});
      }
      stop();
      await call(`uploads/${id}/finish`, {method: "POST"});
      stop();
    } catch (e) { drop(id); throw e; }
    up = {id, names};
  }
  try {
    const j = await call("documents/add", {method: "POST", body: JSON.stringify({upload: up.id, files: up.names, one: !!one,
      title: title || null, skip_known: !!skip, at: docAddAt(), ...(link ? {link} : {})})});
    return {added: j.added || [], skipped: j.skipped || [], linked: Array.isArray(j.linked) ? j.linked : [], upload: up};
  } catch (e) {
    if (e.status === 409 && e.known?.length) e.upload = up;   // kept for Skip the ones already here (another 409, an upload's own, isn't one)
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

function docAddOpen(files = [], {link = null} = {}) {
  if (!docAddPid() || !docAddCan() || typeof OFFLINE !== "undefined" && OFFLINE.on) return;
  if (docAddUI) { docAddPut(files); return; }   // open already: the files join the list
  const pick = el("input", {type: "file", id: "docAddPick", multiple: "", accept: DOC_ADD_ACCEPT, "aria-describedby": "docAddTypes"});
  const list = el("ul", {id: "docAddList", class: "doc-add-list"});
  const count = el("p", {id: "docAddCount", class: "doc-add-count", role: "status"});
  const radio = (value, text, checked) => el("label", {class: "doc-add-how-o"},
    el("input", {type: "radio", name: "docAddHow", value, checked: checked || null}), el("span", {text}));
  const how = el("fieldset", {id: "docAddHow", class: "doc-add-how", "aria-label": "How to add them"},
    radio("each", "Each file a document of its own", true), radio("one", "One document of these pages, in this order", false));
  const msg = el("div", {id: "docAddMsg", class: "doc-add-msg", role: "alert", tabindex: "-1"});
  const go = el("button", {class: "btn primary", type: "button", id: "docAddGo", text: "Add", "aria-describedby": "docScanFirst"});
  const skip = el("button", {class: "btn", type: "button", id: "docAddSkip", text: "Skip the ones already here", hidden: true});
  const cancel = el("button", {class: "btn", type: "button", id: "docAddCancel", text: "Cancel"});
  const scan = docScanBuild();
  const body = el("div", {class: "sheet-body doc-add-body"}, scan.box,
    el("div", {class: "doc-add-drop"},
      el("label", {class: "btn pick", id: "docAddPickL"}, "Choose files", pick),
      el("span", {class: "doc-add-or", text: "or drop them here"}),
      el("p", {class: "hint", id: "docAddTypes", text: "PDF, JPEG or PNG"})),
    count, list, how, link ? el("p", {class: "hint", id: "docAddLinked", text: "Each document added is linked to this record and waits in the Inbox."}) : null, msg, scan.first);
  const d = phoneSheet("Add documents", body, el("div", {class: "sheet-foot"}, cancel, skip, go));
  d.id = "docAddDlg";
  d.classList.add("doc-add-dlg");
  const ui = docAddUI = {d, pick, list, count, how, msg, go, skip, scan, files: [], kept: null, busy: false, link};
  const phone = () => { scan.box.hidden = !PHONE.matches; };   // (Scan pages on a phone only)
  phone();
  PHONE.addEventListener("change", phone);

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
  // closed another way (Escape, a phone's Back, the sheet swiped down, ✕) with files chosen or pages scanned: asked first
  let asking = false;
  d.sgDismiss = () => {
    if (!ui.files.length && !ui.scan.pages.length) { d.close(); return true; }
    if (!asking) {
      asking = true;
      ask({title: "Close without adding?", message: "What you chose or scanned here isn't added yet.", action: "Discard", cancel: "Keep them", danger: true})
        .then(yes => { asking = false; if (yes && d.open) d.close(); });
    }
    return false;
  };
  d.addEventListener("cancel", ev => { if (ev.target !== d) return; ev.preventDefault(); d.sgDismiss(); });   // (not the file picker's own cancel)
  // (#1400) leaving the page asks first while files are chosen or pages scanned (the browser's own "Leave site?"), so a
  // sign-in that ended doesn't take the page away with them (pwa.js SgIdle)
  const leaving = ev => { if (!sgLeaving && (ui.files.length || ui.scan.pages.length)) { ev.preventDefault(); ev.returnValue = ""; } };
  addEventListener("beforeunload", leaving);
  d.addEventListener("close", () => {
    removeEventListener("beforeunload", leaving);
    if (ui.kept) api(`profiles/${docAddPid()}/uploads/${ui.kept.id}`, {method: "DELETE"}).catch(() => {});   // the server's copy, Skip not taken
    ui.kept = null;
    PHONE.removeEventListener("change", phone);
    if (docAddUI === ui) docAddUI = null;
    d.remove();
  });
  // drawn with no files too (opened by its button): the choice of how hidden, and Add off, till there are files for them
  ui.files.push(...files);
  docAddDraw();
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
  if (ui.kept) { api(`profiles/${docAddPid()}/uploads/${ui.kept.id}`, {method: "DELETE"}).catch(() => {}); ui.kept = null; }
  ui.msg.replaceChildren(); ui.skip.hidden = true;
  docAddDraw();
}
function docAddDraw() {
  const {files, list, count, how, go} = docAddUI;
  const n = files.length;
  count.textContent = n ? `${n} file${n === 1 ? "" : "s"}: ${files.map(f => f.name).join(", ")}` : "";
  how.hidden = n < 2;
  if (n < 2) how.querySelector("input[value=each]").checked = true;   // (one is chosen only by the person, for two or more)
  const waiting = docAddUI.scan.pages.length > 0;   // scanned pages not yet added: Done first, so they aren't lost
  docAddUI.scan.first.hidden = !waiting;
  go.setAttribute("aria-disabled", String(!n || waiting));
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
  for (const b of [ui.scan.start, ui.scan.more, ui.scan.done]) b.setAttribute("aria-disabled", String(on));
}
/* Add, or Skip the ones already here (the upload the server kept, sent again with skip_known) */
function docAddGo(skipping) {
  const ui = docAddUI;
  if (!ui || ui.busy || ui.scan.reading || ui.scan.pages.length || !ui.files.length || skipping && !ui.kept) return;
  docAddRun(ui, [...ui.files], {one: ui.files.length > 1 && ui.how.querySelector("input[value=one]").checked, skipping});
}
/* the send of the list's files, or of Scan pages' (one document, its title given); said in the dialog if refused */
async function docAddRun(ui, files, {one = false, title = null, skipping = false, scan = false} = {}) {
  const pid = docAddPid();
  if (!skipping && ui.kept) {   // a new upload is sent: the one an earlier refusal kept is no longer of use
    api(`profiles/${pid}/uploads/${ui.kept.id}`, {method: "DELETE"}).catch(() => {});
    ui.kept = null;
  }
  docAddBusy(ui, true);
  ui.msg.replaceChildren(); ui.skip.hidden = true;
  let got;
  try {
    // (documents 3b) from a record's drawer: each added linked to it, and each already here linked instead of refused
    got = await docAddSend(files, {one, title, skip: skipping || !!ui.link, upload: skipping ? ui.kept : null, link: ui.link?.rec || null, gone: () => docAddUI !== ui});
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
    } else ui.msg.replaceChildren(e.status === 401   // (#1400) the files stay chosen: sent once signed in again
      ? el("p", {}, ...signedOutSaid(scan ? "press Done again: the pages are still here." : "press Add again: the files are still here."))
      : el("p", {text: e.detail || e.message}));
    ui.msg.focus();
    return;
  } finally {
    docAddBusy(ui, false);
  }
  ui.kept = null;   // the server took it (a Skip's), or none was kept (the earlier one discarded above)
  let closed = false;
  if (docAddUI === ui) {
    if (scan && ui.files.length) docScanReset(ui);   // the scanned pages added: the list's files stay for their own Add
    else { ui.d.close(); closed = true; }
  }
  docAddDone(pid, got, closed, ui.link);
}
/* Scan pages: the button, the camera's own picker, what was said, Take another and Done */
function docScanBuild() {
  const start = el("button", {class: "btn doc-scan-btn", type: "button", id: "docScan"}, icon("scan-line"), el("span", {text: "Scan pages"}));
  const input = el("input", {type: "file", id: "docScanIn", accept: "image/*", capture: "environment", hidden: "", tabindex: "-1", "aria-hidden": "true"});
  const said = el("p", {id: "docScanSaid", class: "doc-scan-said", role: "status"});
  const first = el("p", {id: "docScanFirst", class: "hint doc-scan-first", text: "Press Done to add the scanned pages first.", hidden: ""});
  const more = el("button", {class: "btn", type: "button", id: "docScanMore", text: "Take another", hidden: ""});
  const done = el("button", {class: "btn primary", type: "button", id: "docScanDone", text: "Done", hidden: ""});
  const box = el("div", {class: "doc-scan", id: "docScanBox"}, start, input, said, el("div", {class: "doc-scan-acts"}, more, done));
  const camera = () => { if (docAddUI && !docAddUI.busy && !docAddUI.scan.reading) input.click(); };
  start.addEventListener("click", camera);
  more.addEventListener("click", camera);
  input.addEventListener("change", () => { const f = input.files[0]; input.value = ""; if (f) docScanTake(f); });
  done.addEventListener("click", () => {
    const ui = docAddUI;
    if (!ui || ui.busy || ui.scan.reading || !ui.scan.pages.length) return;
    docAddRun(ui, [...ui.scan.pages], {one: true, title: DOC_SCAN_TITLE, scan: true});
  });
  return {box, start, input, said, first, more, done, pages: [], reading: false};
}
/* the scanned pages added while the list has files of its own: Scan pages as at first, focus on the list's Add */
function docScanReset(ui) {
  const sc = ui.scan;
  sc.pages = [];
  sc.said.textContent = `Added ${DOC_SCAN_TITLE}.`;
  sc.more.hidden = sc.done.hidden = true;
  sc.start.hidden = false;
  docAddDraw();
  ui.go.focus();
}
/* a picture from the camera: made a page, or said it couldn't be */
async function docScanTake(file) {
  const ui = docAddUI;
  if (!ui) return;
  const sc = ui.scan, busy = "That picture wasn't added: an Add was on its way. Take it again once it's done.";
  // never while an Add is on its way (the pages, or the upload kept for Skip, may be what it's sending), nor while
  // the picture before is still being read
  if (ui.busy) { sc.said.textContent = busy; return; }
  if (sc.reading) { sc.said.textContent = "That picture wasn't added: the one before was still being read. Take it again."; return; }
  const n = sc.pages.length + 1;
  sc.reading = true;
  let page = null;
  try { page = await docScanPage(file, n); } catch { page = null; }
  sc.reading = false;
  if (docAddUI !== ui) return;   // closed meanwhile
  if (ui.busy) { sc.said.textContent = busy; return; }   // an Add started while it was read (Add, Skip and Done wait for it: a guard)
  if (!page) { sc.said.textContent = "That picture couldn't be read: take it again."; return; }
  if (ui.kept) { api(`profiles/${docAddPid()}/uploads/${ui.kept.id}`, {method: "DELETE"}).catch(() => {}); ui.kept = null; }   // (it no longer matches)
  ui.msg.replaceChildren(); ui.skip.hidden = true;
  sc.pages.push(page);
  sc.said.textContent = `Page ${n} added`;
  sc.more.hidden = sc.done.hidden = false;
  sc.start.hidden = true;
  docAddDraw();   // (the footer's Add waits for Done)
  sc.more.focus();
}
/* a picture drawn upright (its EXIF orientation) at most DOC_SCAN_SIDE on its long side, as a JPEG page */
async function docScanPage(file, n) {
  const bmp = await createImageBitmap(file, {imageOrientation: "from-image"});
  try {
    const k = Math.min(1, DOC_SCAN_SIDE / Math.max(bmp.width, bmp.height));
    const w = Math.max(1, Math.round(bmp.width * k)), h = Math.max(1, Math.round(bmp.height * k));
    const c = el("canvas", {width: w, height: h});
    const g = c.getContext("2d");
    // paper under a picture with see-through parts (a JPEG has none: they'd be black): every byte 255, no theme colour
    g.putImageData(new ImageData(new Uint8ClampedArray(w * h * 4).fill(255), w, h), 0, 0);
    g.drawImage(bmp, 0, 0, w, h);
    const blob = await new Promise(ok => c.toBlob(ok, "image/jpeg", 0.85));
    if (!blob) throw new Error("no JPEG");
    return new File([blob], `Scanned page ${n}.jpg`, {type: "image/jpeg"});
  } finally { bmp.close(); }
}

/* added (from a record's drawer, link {rec, again, at}: doc-links.js recDocsAdded instead): the records read again and drawn in place (a profile that had none: its tabs, app.js recordsFirst), the
   Documents tab shown, and a toast; focus (the dialog closed by this Add: drawing the records again would leave it on
   the page's body) on the first document added's row, as a Delete puts it on the list (documents.js docFocusFirst) */
async function docAddDone(pid, {added, skipped, linked}, focus = false, link = null) {
  const n = added.length;
  docsFoundAgain();   // (what's searched for may be in it: util-app.js)
  if (typeof SgSources !== "undefined") return SgSources.docsAdded(pid, added, focus);   // on Sources: said there, with the way to them (#1862)
  if (link && typeof recDocsAdded === "function") return recDocsAdded(pid, {added, skipped, linked}, link);   // (documents 3b) back to the record's drawer
  toast(!n ? "Nothing added: every file is already here." : n === 1 ? `Added ${added[0].title}.` : `Added ${n} documents.`);
  if (!n || !PROFILE || PROFILE.id !== pid) return;
  const r = await api(`profiles/${pid}/data`).catch(() => null);
  if (!r || r.status !== 200 || !PROFILE || PROFILE.id !== pid) return;
  await (DATA ? recordsAgain : recordsFirst)(await r.json());
  switchTab("documents");
  if (focus) await docFocusFirst(pid, added[0]?.doc);
}

/* Add → Add documents (#add-documents), on this page or arriving from another (app.js calls it once the records are
   drawn): the Documents tab (task 12), its address the tab's, then the dialog for those who can add */
function docAddResume() {
  if (location.hash !== "#add-documents") return;
  if (DATA) switchTab("documents");
  history.replaceState(history.state, "", location.pathname + location.search + (DATA ? tabHash() : ""));
  if (canEdit()) docAddOpen();
}
