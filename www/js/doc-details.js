/* Sanguity · a document's Details (documents 3, #1401): the part of a document's drawer, on any tab, that reads and
   edits its catalogue. What it shows is the record's "doc" (server/doccat.py annotate): its Kind (and, for a Key
   document, its legal kind), who it's From, its tags (the profile's own, DATA.docTags, each a chip in one of the
   twelve colours, tokens.css --tag-N), a note, where the paper is Kept at, what a document rule set on it and still
   holds ("Set by a rule": "Kind, by the rule “…”", documents 4, #1402; the rule by its label, DATA.docRules), and whether
   it's Filed or still In the Inbox (a document added by hand waits there until a person files it; one that came with an
   import has no such line).
   Where each is kept: Title and Date are the corrections of the document's first record (server/edits.py, as the ⋯
   menu's Rename and Fix date are: changed everywhere, Undo in its Edited list); the rest its catalogue row, kept by a
   keyed hash of that record's key, so a re-pull keeps it. Any save files it.

   Owners and editors get Edit, which opens the form under the list (an .edit-form, so words not saved are asked
   about before the drawer shows something else), and Mark filed beside In the Inbox. Viewers, and a demo session (its
   visitor is a viewer), read the list only. Save sends only what changed (PUT …/documents/{doc}/details): a Title or
   Date sent as it was would still write a correction. A refusal is said beside the buttons in the server's own words;
   Cancel empties the form and puts focus back on Edit. Each field sent says what it held here ("was"), so one someone
   else changed since is refused, with what it says now shown beside what's typed; Save again then puts it in its place.
   Plain script, loaded in order by index.html; all files share one global scope. */
"use strict";
const docTagOf = id => (DATA.docTags || []).find(t => t.id === id);
// who the records name as a document's From, offered as it's typed: the Froms already given and the people and places
// of visits, procedures and imaging (their line under the title), distinct, at most 200
function docFromNames() {
  const seen = new Map();
  const add = v => { const s = String(v || "").trim(); if (s && s.length <= 200 && !seen.has(s.toLowerCase())) seen.set(s.toLowerCase(), s); };
  for (const e of DATA.events || []) {
    add(e.doc?.from);
    if (e.who) add(e.who);
    if (e.k === "visit" || e.k === "procedure" || e.k === "imaging") for (const p of String(e.sub || "").split(" · ")) add(p);
    if (seen.size >= 200) break;
  }
  return [...seen.values()].slice(0, 200).sort((a, b) => a.localeCompare(b));
}
/* the document's first record: the lowest id of the records linking to its file, which the server writes Title and Date
   to (doccat.first_event), so the form shows and compares that record's, not the one the drawer is open on (a letter
   linked from its visit too, opened on the visit). Read from the Documents list when it's loaded, else from the
   records holding a document with a lower id, their details (the file's address) loaded first (details.js) */
async function docFirstRecord(e, doc) {
  const listed = docList?.docs?.find(x => x.doc === doc);
  if (listed) { const evs = listed.events.map(id => byId.get(id)).filter(Boolean).sort((a, b) => a.id - b.id); if (evs.length) return evs[0]; }
  const before = (DATA.events || []).filter(x => x.doc && x.id < e.id);
  if (before.length) await loadDetails(before.map(x => x.id));
  return before.filter(x => docOf(DATA.details[x.id]?.url) === doc).sort((a, b) => a.id - b.id)[0] || e;
}
function docDetailsPart(e, d) {
  if (d?.type !== "file" || !d.url || !e?.doc) return null;
  const doc = e.doc, id = docOf(d.url), edit = canEdit() && !!id;
  const msg = el("p", {class: "hint edit-msg", role: "status"});
  let editBtn = null;
  const tags = (doc.tags || []).map(docTagOf).filter(Boolean);
  const rows = [["Kind", DOC_KINDS[doc.kind] || DOC_KINDS.other]];
  if (doc.kind === "key" && KEYDOC[doc.keyKind]) rows.push(["Legal kind", KEYDOC[doc.keyKind]]);
  if (doc.from) rows.push(["From", doc.from]);
  if (tags.length) rows.push(["Tags", el("span", {class: "tag-chips"}, ...tags.map(docTagChip))]);
  if (doc.note) rows.push(["Note", el("span", {class: "doc-note", text: doc.note})]);
  if (doc.kept) rows.push(["Kept at", doc.kept]);
  // (documents 4, #1402) what a rule set and still holds (the server sends only those, doccat.annotate), by its label
  const ruleOf = rid => (DATA.docRules || []).find(r => r.id === rid);
  const byRule = [["kind", "Kind"], ["from", "From"]].filter(([f]) => ruleOf(doc.ruled?.[f])).map(([f, w]) => `${w}, by the rule “${ruleOf(doc.ruled[f]).label}”`)
    .concat(Object.entries(doc.ruled?.tags || {}).filter(([t, r]) => docTagOf(+t) && ruleOf(r)).map(([t, r]) => `Tag ${docTagOf(+t).name}, by the rule “${ruleOf(r).label}”`));
  if (byRule.length) rows.push(["Set by a rule", el("span", {class: "doc-ruled"}, ...byRule.map(t => el("span", {class: "doc-ruled-line", text: t})))]);
  const sect = el("section", {class: "doc-cat", id: "docCat", "data-doc": id, "data-url": d.url, "aria-labelledby": "docCatHead"}, el("h4", {id: "docCatHead", text: "Details"}));
  const dl = el("dl", {class: "kv"}, ...rows.flatMap(([k, v]) => [el("dt", {text: k}), el("dd", {}, v)]));
  // one save at a time, from the form or Mark filed; the records come back with it (afterEdit draws the drawer again)
  // stale(now): refused as someone changed the same fields since (409): what they hold now, before it's said
  const send = async (body, from, button, stale) => {
    if (button?.getAttribute("aria-disabled") === "true") return;
    const free = drawerBusy(from), at = drawerNow(), pid = PROFILE.id;
    if (!free) return;
    button?.setAttribute("aria-disabled", "true");
    sayIn(msg, "Saving…");
    let r, j;
    try { r = await api(`profiles/${PROFILE.id}/documents/${encodeURIComponent(id)}/details`, {method: "PUT", body: JSON.stringify(body)}); j = await r.json().catch(() => ({})); }
    catch (err) { free(); button?.removeAttribute("aria-disabled"); sayIn(msg, noServer(msg), true); return; }
    if (!r.ok) {
      free(); button?.removeAttribute("aria-disabled");
      const why = r.status === 409 && j.now && stale ? stale(j.now) : r.status === 401 ? signedOutSaid(button?.id === "docFile" ? "try again." : "press Save again: what you typed is still here.")   // (#1400)
        : typeof j.detail === "string" ? j.detail : `Couldn't save it (${r.status}).`;
      sayIn(msg, why, true);
      return;
    }
    if (j?.records) free();   // (else the page again: left busy)
    // focus back on Edit once the drawer is drawn again (the Save or Mark filed pressed is gone with the redraw)
    afterEdit({event: e.id, focus: () => document.getElementById("docEdit")}, j, from, at);
    if (button?.id === "docFile" && j?.undo) docUndoToast("Filed.", j.undo, pid);
    // Mark filed with words not saved in the form: the drawer isn't drawn again (drawerKeep), so its line says so here
    if (button?.id === "docFile" && button.isConnected) {
      button.previousElementSibling.textContent = "Filed";
      if (button === document.activeElement) editBtn?.focus();
      button.remove();
    }
  };
  if ("filed" in doc) {
    const filed = doc.filed !== false;
    const mark = !filed && edit ? el("button", {class: "btn small", type: "button", id: "docFile", text: "Mark filed"}) : null;
    if (mark) mark.onclick = () => send({filed: true}, mark, mark);
    dl.append(el("dt", {text: "Filed"}), el("dd", {class: "doc-filed"}, el("span", {text: filed ? "Filed" : "In the Inbox"}), mark));
  }
  sect.append(dl);
  if (!edit) return {part: [sect]};
  const form = el("div", {class: "edit-form", id: "docCatForm"});
  editBtn = el("button", {class: "btn small", type: "button", id: "docEdit", text: "Edit", "aria-expanded": false, "aria-controls": "docCatForm"});
  const close = () => { form.replaceChildren(); editBtn.setAttribute("aria-expanded", "false"); };
  editBtn.onclick = async () => {
    if (form.childElementCount) { form.querySelector("input, select, textarea")?.focus(); return; }
    if (editBtn.getAttribute("aria-disabled") === "true") return;
    const at = drawerNow();
    editBtn.setAttribute("aria-disabled", "true");
    let first;
    try { first = await docFirstRecord(e, id); } finally { editBtn.removeAttribute("aria-disabled"); }
    if (at !== drawerNow() || !form.isConnected || form.childElementCount) return;   // (drawn anew meanwhile)
    form.replaceChildren(...docDetailsForm(first, doc, form, msg, send, editBtn, close));
    editBtn.setAttribute("aria-expanded", "true");
    form.querySelector("#docTitle").focus();
  };
  sect.append(el("div", {class: "btns"}, editBtn), form, msg);
  return {part: [sect]};
}
// the form's fields, as the document's first record (docFirstRecord: Title and Date are its) and the catalogue are now;
// Save sends only what changed
function docDetailsForm(e, doc, form, msg, send, editBtn, close) {
  const field = (label, input, attrs = {}) => el("label", attrs, el("span", {text: label}), input);
  const title = el("input", {type: "text", id: "docTitle", maxlength: 300}); title.value = e.title || "";
  const day = String(e.t || "").slice(0, 10);
  const date = el("input", {type: "date", id: "docDate"}); date.value = day;
  const kind = el("select", {id: "docKind"}, ...Object.entries(DOC_KINDS).map(([v, t]) => el("option", {value: v, text: t})));
  kind.value = DOC_KINDS[doc.kind] ? doc.kind : "other";
  const keyKind = el("select", {id: "docKeyKind"}, ...Object.entries(KEYDOC).map(([v, t]) => el("option", {value: v, text: t})));
  if (KEYDOC[doc.keyKind]) keyKind.value = doc.keyKind;
  const keyRow = field("Legal kind", keyKind);
  const showKey = () => { keyRow.hidden = kind.value !== "key"; };
  kind.onchange = showKey; showKey();
  const from = el("input", {type: "text", id: "docFrom", maxlength: 200, list: "docFromList", autocomplete: "off"}); from.value = doc.from || "";
  const fromList = el("datalist", {id: "docFromList"}, ...docFromNames().map(n => el("option", {value: n})));
  const note = el("textarea", {id: "docNote", maxlength: 2000, rows: 3}); note.value = doc.note || "";
  const kept = el("input", {type: "text", id: "docKept", maxlength: 200}); kept.value = doc.kept || "";
  // the tags: a checkbox each, labelled by its chip; "+ Tag" makes one (POST …/doc-tags), ticked once it's made, or Save does with one still typed
  const had = new Set(doc.tags || []);
  const pick = t => el("label", {class: "check"}, el("input", {type: "checkbox", class: "tag-pick", value: String(t.id), checked: had.has(t.id) || null}), docTagChip(t));
  const picks = el("div", {class: "tag-picks"}, ...(DATA.docTags || []).map(pick));
  const newName = el("input", {type: "text", id: "docNewTag", maxlength: 60});
  const addTag = el("button", {class: "btn small", type: "button", text: "Add"});
  const plus = el("button", {class: "btn small", type: "button", text: "+ Tag", "aria-expanded": false, "aria-controls": "docTagNew"});
  // put away without adding (its Cancel, or Escape in its field, which doesn't close the drawer): focus back on + Tag
  const putAway = () => { newName.value = ""; newRow.hidden = true; plus.setAttribute("aria-expanded", "false"); plus.focus(); };
  const newRow = el("div", {class: "tag-new", id: "docTagNew", hidden: ""}, field("New tag", newName), addTag,
    el("button", {class: "btn small", type: "button", text: "Cancel", onclick: putAway}));
  plus.onclick = () => { newRow.hidden = false; plus.setAttribute("aria-expanded", "true"); newName.focus(); };
  const make = async () => {   // -> true once it's made and ticked
    if (addTag.getAttribute("aria-disabled") === "true") return false;
    const pid = PROFILE.id, colour = (DATA.docTags || []).length % 12;
    addTag.setAttribute("aria-disabled", "true");
    try {
      const r = await api(`profiles/${pid}/doc-tags`, {method: "POST", body: JSON.stringify({name: newName.value, colour})});
      const j = await r.json().catch(() => ({}));
      if (!r.ok || !j.tag) {
        const why = r.status === 401 ? signedOutSaid("press Add again: what you typed is still here.")
          : typeof j.detail === "string" ? j.detail : `Couldn't add the tag (${r.status}).`;
        sayIn(msg, why, true); newName.focus(); return false;
      }
      if (PROFILE?.id !== pid || !form.isConnected) return false;
      // kept here until the next save's records bring it (a Cancel leaves it made, as it is on the server)
      if (!(DATA.docTags || []).some(t => t.id === j.tag.id)) DATA.docTags = [...(DATA.docTags || []), j.tag];
      const row = pick(j.tag), box = row.querySelector("input");
      box.checked = true;
      picks.append(row);
      newName.value = ""; newRow.hidden = true; plus.setAttribute("aria-expanded", "false");
      sayIn(msg, "");
      box.focus();
      return true;
    } catch (err) { sayIn(msg, noServer(msg), true); return false; }
    finally { addTag.removeAttribute("aria-disabled"); }
  };
  addTag.onclick = make;
  newName.onkeydown = ev => {
    if (ev.key === "Enter") { ev.preventDefault(); make(); }
    else if (ev.key === "Escape") { ev.preventDefault(); ev.stopPropagation(); putAway(); }
  };
  const tagSet = el("fieldset", {class: "doc-tags"}, el("legend", {text: "Tags"}), picks, el("div", {class: "btns"}, plus), newRow);
  // what the fields held when the form was opened, or once a refusal has said what they hold now
  const base = {title: (e.title || "").trim(), date: day, kind: DOC_KINDS[doc.kind] ? doc.kind : "other", keyKind: doc.keyKind || "", from: doc.from || "", note: doc.note || "", kept: doc.kept || ""};
  const stale = now => {
    for (const k of Object.keys(now)) base[k] = now[k] || "";
    const says = {title: ["Title"], date: ["Date", v => fmtD(dayTs(v))], kind: ["Kind", v => DOC_KINDS[v] || v], keyKind: ["Legal kind", v => KEYDOC[v] || v], from: ["From"], note: ["Note"], kept: ["Kept at"]};
    return "Someone else changed this since you opened it. " + Object.entries(now).map(([k, v]) => v ? `${says[k][0]} now says “${(says[k][1] || String)(v)}”.` : `${says[k][0]} is now empty.`).join(" ")
      + " What you typed is still here: press Save again to save yours instead.";
  };
  const save = el("button", {class: "btn primary", type: "button", text: "Save"});
  save.onclick = async () => {
    if (!newRow.hidden && newName.value.trim() && !await make()) return;   // a tag typed and not added yet: added first, or said why not
    const body = {}, was = new Set(doc.tags || []);
    if (title.value.trim() !== base.title) body.title = title.value;
    if (date.value && date.value !== base.date) body.date = date.value;
    const k = kind.value;
    if (k !== base.kind) body.kind = k;
    if (k === "key" && (k !== base.kind || keyKind.value !== base.keyKind)) body.keyKind = keyKind.value;
    else if (k !== "key" && base.kind === "key") body.keyKind = "";   // (goes with its Kind: said, so one changed since is asked about)
    for (const [name, input] of [["from", from], ["note", note], ["kept", kept]]) if (input.value !== base[name]) body[name] = input.value;
    const held = Object.fromEntries(Object.keys(body).map(f => [f, base[f] || null]));
    const now = [...picks.querySelectorAll("input.tag-pick:checked")].map(x => +x.value);
    // only what was ticked and unticked, so a tag added since the page loaded (by a rule, or another editor) stays
    const added = now.filter(t => !was.has(t)), taken = [...was].filter(t => !now.includes(t));
    if (added.length) body.add_tags = added;
    if (taken.length) body.remove_tags = taken;
    if (!Object.keys(body).length) { sayIn(msg, "There's nothing to change.", true); return; }
    if (Object.keys(held).length) body.was = held;
    send(body, form, save, stale);
  };
  const cancel = el("button", {class: "btn", type: "button", text: "Cancel", onclick: () => { close(); sayIn(msg, ""); editBtn.focus(); }});
  return [field("Title", title), field("Date", date), field("Kind", kind), keyRow, field("From", from), fromList, tagSet,
    field("Note", note), field("Kept at", kept), el("div", {class: "btns"}, save, cancel)];
}
