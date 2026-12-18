/* Sanguity · the emergency card (#1126, #1162), on Sharing → Emergency card. Nothing goes on it by itself: owners and
   editors make it here, in its editor, from what the records suggest (each with Add) and lines of their own, and save
   it (server/ecard.py keeps it, encrypted). Beside the editor, a preview of each file, as the card being edited would
   make it (POST emergency/preview, a moment after each change), and the files made from the saved card (unsaved
   changes are saved first), each a file the person keeps (no address opens it, no share link carries it):
   - the printed card, a PDF the server makes (server/emergency.py): a full page or a wallet card to fold, on Letter
     or A4 (the browser's region chooses at first);
   - the lock-screen image, a PNG drawn here on a canvas from the card's lock-screen sections, sized for this screen
     and upright, "More: see the card in my wallet" only with "I carry the printed card" on (off each time). A
     canvas's PNG holds the picture and nothing else: no text, no time, no place; sections of one's own (#1697), as
     any, last in the QR code and cut first on the image.
   The QR code (off at first) holds the card's own words (the server chooses them, at most 800 bytes, and says what
   didn't fit), each file's from that file's sections alone: the printed card's (view.qr.text) and, with "On the
   lock-screen image too", the image's (view.qr.lockText). qr.js draws them here, for the preview and the lock screen,
   and sends the printed card's modules, with the text they encode, for the PDF. A save and a PDF carry the version of the card this page read (#1192): when it was changed
   since, elsewhere, the server refuses (409) and the card is read again (over a save's unsaved changes only if asked).
   Viewers see the saved card and make its files. drawEmergency(p) draws it for p (sharing.js, when the group is shown
   or the profile changes); call() and api() are the page's. Nothing here is put into innerHTML. Plain script; all
   files share one scope. */
"use strict";
let EC = null;   // {p, got: GET emergency's answer, card: the card being edited, view: its preview, dirty, qrOff: the lock-screen image left its QR code off}
const EC_LETTER = /-(US|CA|MX|PH|CL|CO|VE|GT|CR|PA|DO|PR|SV|NI|HN|BZ)$/i;   // regions that print on Letter
const EC_QR_MOST = 23;   // the QR code's largest version: 857 bytes at level M, small enough to scan at wallet size
const EC_FROM = {records: "From the records", about: "From About this person", insurance: "From Insurance cards"};
const EC_EXAMPLE = {alerts: "Such as: Irradiated blood products only", contacts: "Name (relationship): phone",
  careteam: "Name, clinic: phone (24-hour line)", devices: "Such as: Port, right chest"};
const EC_OWN_MOST = 5, EC_HEAD_MOST = 40;   // (#1697) sections of one's own a card holds, and their heading's characters (server/ecard.py)
const EC_OWN = Array.from({length: EC_OWN_MOST}, (_, n) => `custom-${n + 1}`);
const ecIsOwn = id => EC_OWN.includes(id);
/* (#1697) what's left out of a part, said: a built-in section by its heading in lower case ("allergies", "2 of 5
   allergies"), one of the person's own by theirs as typed ("Pets at home", "2 of 5 lines of Pets at home") */
const ecLeftSaid = x => ecIsOwn(x.id) ? (x.left === x.of ? x.heading : `${x.left} of ${x.of} lines of ${x.heading}`)
  : x.left === x.of ? x.heading.toLowerCase() : `${x.left} of ${x.of} ${x.heading.toLowerCase()}`;
async function drawEmergency(p) {
  const was = EC, box = $("#emergency");
  if (was && was.p === p && (was.loading || was.dirty)) { if (!was.loading) busyPart(box, false); return; }   // drawn again while it loads, or with changes not saved: kept
  EC = {p, loading: true};
  busyPart(box, true);   // (till it's drawn, the card drawn before, the last profile's perhaps, can't be used: settings.js)
  sayIn($("#ecMsg"), "");
  let got;
  try { got = await call(`profiles/${p.id}/emergency`); }
  catch (e) { if (EC.p === p) { EC.loading = false; $("#ecBody").replaceChildren(); busyPart(box, false); sayIn($("#ecMsg"), e.message, true); } return; }
  if (EC.p !== p || !EC.loading) return;   // (or a save's answer drawn meanwhile: ecSave)
  EC.loading = false;
  ecTake(got, was && was.p === p ? was : null);
  $("#emergency").dataset.profile = p.id;   // whose card is drawn (the browser check waits for it)
}
/* the answer of GET or PUT emergency, drawn: the card as saved, nothing changed yet */
function ecTake(got, was) {
  Object.assign(EC, {got, card: structuredClone(got.card), view: got.view, dirty: false, typed: {}});
  const paper = was?.paper || (EC_LETTER.test(navigator.language || "") ? "letter" : "a4");
  Object.assign(EC, {paper, form: was?.form || "page", wallet: false});
  $("#ecBody").replaceChildren(el("div", {class: "ec-wrap"}, el("div", {class: "ec-edit", id: "ecEdit"}), el("div", {class: "ec-out", id: "ecOut"})));
  ecEditor();
  ecFiles();
  $("#emergency").removeAttribute("data-dirty");
  busyPart($("#emergency"), false);
}
const ecDay = d => fmtD(dayTs(d));
const ecSec = id => EC.got.sections.find(s => s.id === id);
const ecHead = (id, card = EC.card) => ecIsOwn(id) ? card.sections[id].heading : ecSec(id).heading;   // (#1697) one's own: its heading as typed
/* a change not saved: marked for the sidebar (data-dirty), so the group's bar offers Save and Discard for it (sharing.js),
   and switching profile or leaving the page asks first */
function ecChanged(redraw, focus) {
  EC.dirty = true;
  $("#emergency").setAttribute("data-dirty", 1);
  $("#ecUnsaved").hidden = false;
  if (redraw) ecEditor(focus);
  clearTimeout(EC.timer);
  EC.timer = setTimeout(ecPreview, 250);
}
async function ecPreview() {
  const p = EC.p;
  try { const v = await call(`profiles/${p.id}/emergency/preview`, "POST", {card: EC.card}, {reads: true}); if (EC.p === p) { EC.view = v; ecShow(); } }
  catch (e) { if (EC.p === p) sayIn($("#ecMsg"), e.message, true); }
}

/* ---------------------------------------------------------------- the editor */
function ecEditor(focus) {
  const box = $("#ecEdit"), g = EC.got, c = EC.card, back = focus || (box.contains(document.activeElement) ? document.activeElement.id : null);
  const top = el("p", {id: "ecStatus", class: "hint"}, g.view.saved ? `Card last updated ${ecDay(g.view.saved)}.` : "Not saved yet: nothing is on the card until you add it.");
  if (!g.canEdit) {
    box.replaceChildren(top, el("p", {class: "hint", text: "Owners and editors change what's on it; you can make its files."}));
    return;
  }
  const fresh = g.newSince ? el("p", {class: "ec-new", id: "ecNew"}, el("span", {class: "tag", text: "New"}), " ",
    `${g.newSince} new suggestion${g.newSince === 1 ? "" : "s"} since you saved this card. Nothing on the card changed: add them below if you want them.`) : null;
  const name = el("input", {id: "ecName", maxlength: 120, autocomplete: "name", value: c.name, placeholder: EC.p.name,
    "aria-describedby": "ecNameHint", oninput: ev => { c.name = ev.target.value; ecChanged(); }});
  const order = c.order.map((id, i) => ecSection(id, i));
  const qr = el("input", {type: "checkbox", role: "switch", id: "ecQr", checked: c.qr.on, onchange: ev => { c.qr.on = ev.target.checked; c.qr.lock = c.qr.lock && c.qr.on; ecChanged(true, "ecQr"); }});
  const qrLock = el("input", {type: "checkbox", id: "ecQrLock", checked: c.qr.lock, disabled: !c.qr.on || null, onchange: ev => { c.qr.lock = ev.target.checked; ecChanged(); }});
  box.replaceChildren(...[top, fresh].filter(Boolean),
    el("div", {class: "ec-name"}, el("label", {for: "ecName", text: "Full legal name"}), name,
      el("p", {class: "hint", id: "ecNameHint", text: `Leave it empty for the profile's name, ${EC.p.name}.`})),
    ...order,
    // (#1697) a section of one's own, under the last section: Add a section asks for its heading (ecOwnAsk)
    el("div", {class: "row ec-own-add"}, el("button", {class: "btn", type: "button", id: "ecOwnAdd", disabled: EC_OWN.every(i => c.sections[i]) || null,
      "aria-describedby": "ecOwnAddHint", onclick: ecOwnAdd, text: EC_OWN.every(i => c.sections[i]) ? `Up to ${EC_OWN_MOST} sections of your own` : "Add a section"})),
    el("p", {class: "hint", id: "ecOwnAddHint", text: "For what fits none of the sections above: a heading of your own, with lines under it."}),
    el("fieldset", {class: "ec-sec", id: "ecQrSec"}, el("legend", {text: "QR code"}),
      el("label", {class: "check switch"}, qr, "Add a QR code of the card's text"),
      el("p", {class: "hint", text: "Off at first. It holds the card's own words, read offline by any phone's camera: never a link, nothing online."}),
      el("label", {class: "check"}, qrLock, "On the lock-screen image too"),
      el("p", {class: "hint", id: "ecQrLeft", "aria-live": "polite"})),
    el("div", {class: "row ec-save"}, el("button", {class: "btn primary", type: "button", id: "ecSave", text: "Save the card", onclick: ecSave}),
      el("span", {class: "hint", id: "ecUnsaved", hidden: !EC.dirty || null, text: "Changes not saved yet."})));
  ecQrLeft();
  const f = back && document.getElementById(back);
  if (f) f.focus({preventScroll: false});
}
/* one section: where it goes, moved up or down (Critical alerts stay first), its lines (reworded, moved, removed), a
   line of one's own, and what the records suggest for it; (#1697) one of one's own: its heading as its legend, Rename
   and Remove, and nothing ever suggested into it */
function ecSection(id, at) {
  const c = EC.card, s = c.sections[id], own = ecIsOwn(id), h = ecHead(id), sugs = own ? [] : (EC.got.suggestions || []).filter(x => x.section === id);
  const box = (k, label) => el("label", {class: "check"}, el("input", {type: "checkbox", id: `ec${k}-${id}`, checked: s[k.toLowerCase()],
    onchange: ev => { s[k.toLowerCase()] = ev.target.checked; ecChanged(); }}), label);
  const moveSec = by => { const o = c.order, j = at + by; [o[at], o[j]] = [o[j], o[at]];
    sayIn($("#ecMsg"), `Moved ${h} ${by < 0 ? "up" : "down"}.`); ecChanged(true, document.getElementById(`ecSecUp-${id}`) && by < 0 && j > 1 ? `ecSecUp-${id}` : by > 0 && j < c.order.length - 1 ? `ecSecDown-${id}` : `ecSecHd-${id}`); };
  const head = el("div", {class: "ec-place"}, box("Print", "Printed card"), box("Lock", "Lock screen"),
    own ? el("span", {class: "ec-own-acts"},
      el("button", {class: "btn small", type: "button", id: `ecOwnRename-${id}`, text: "Rename", "aria-label": `Rename ${h}`, onclick: () => ecOwnRename(id)}),
      el("button", {class: "btn small", type: "button", id: `ecOwnRemove-${id}`, text: "Remove", "aria-label": `Remove the section ${h}`, onclick: () => ecOwnRemove(id)})) : null,
    id === "alerts" ? null : el("span", {class: "ec-moves"},
      at > 1 ? el("button", {class: "btn small", type: "button", id: `ecSecUp-${id}`, "aria-label": `Move ${h} up`, onclick: () => moveSec(-1)}, icon("arrow-up")) : null,
      at < c.order.length - 1 ? el("button", {class: "btn small", type: "button", id: `ecSecDown-${id}`, "aria-label": `Move ${h} down`, onclick: () => moveSec(1)}, icon("arrow-down")) : null));
  const body = id === "details" ? ecDetails(sugs) : ecLines(id, h, sugs);
  const note = id === "contacts" || id === "blood" ? el("p", {class: "hint"}, `${id === "contacts" ? "Emergency contacts" : "A blood type"} typed in `,
    el("a", {href: `sharing.html?profile=${EC.p.id}#about`, text: "About this person"}), " are suggested here.") : null;
  return el("fieldset", {class: "ec-sec" + (id === "alerts" ? " ec-alerts" : "") + (own ? " ec-own" : ""), id: `ecSec-${id}`},
    el("legend", {id: `ecSecHd-${id}`, tabindex: -1, text: h}), head, note, ...body);
}
function ecLines(id, h, sugs) {
  const lines = EC.card.sections[id].lines, gone = new Set(EC.got.gone || []);
  const move = (i, by) => { [lines[i], lines[i + by]] = [lines[i + by], lines[i]]; sayIn($("#ecMsg"), `Moved line ${i + 1} of ${h} ${by < 0 ? "up" : "down"}.`);
    ecChanged(true, by < 0 ? (i + by > 0 ? `ecUp-${id}-${i + by}` : `ecDown-${id}-0`) : (i + by < lines.length - 1 ? `ecDown-${id}-${i + by}` : `ecUp-${id}-${i + by}`)); };
  const remove = i => { const [x] = lines.splice(i, 1), back = EC.taken?.[x.from];   // a suggestion's line: suggested again
    if (back) { EC.got.suggestions.push(back); delete EC.taken[x.from]; }
    sayIn($("#ecMsg"), `Removed “${x.text}” from ${h}.`);
    ecChanged(true, lines.length ? `ecLine-${id}-${Math.min(i, lines.length - 1)}` : `ecAdd-${id}`); };
  const list = lines.length ? el("ol", {class: "ec-lines"}, ...lines.map((x, i) => el("li", {},
    el("input", {id: `ecLine-${id}-${i}`, maxlength: 300, value: x.text, "aria-label": `${h}, line ${i + 1}`,
      oninput: ev => { x.text = ev.target.value; ecChanged(); }}),
    gone.has(x.from) ? el("span", {class: "hint", text: "Not in the records now"}) : null,
    el("span", {class: "ec-moves"},
      i > 0 ? el("button", {class: "btn small", type: "button", id: `ecUp-${id}-${i}`, "aria-label": `Move line ${i + 1} of ${h} up`, onclick: () => move(i, -1)}, icon("arrow-up")) : null,
      i < lines.length - 1 ? el("button", {class: "btn small", type: "button", id: `ecDown-${id}-${i}`, "aria-label": `Move line ${i + 1} of ${h} down`, onclick: () => move(i, 1)}, icon("arrow-down")) : null,
      el("button", {class: "btn small", type: "button", text: "Remove", "aria-label": `Remove line ${i + 1} of ${h}`, onclick: () => remove(i)})))))
    : el("p", {class: "muted", text: "Nothing here yet: it's left off the card."});
  // (#1353) what's typed in the box is a change: kept across redraws, and added as a line on Save if Add wasn't pressed
  const add = el("input", {id: `ecAdd-${id}`, maxlength: 300, "aria-label": `A line of your own for ${h}`, placeholder: EC_EXAMPLE[id] || "", autocomplete: "off",
    value: EC.typed[id] || "", oninput: ev => { EC.typed[id] = ev.target.value; if (ev.target.value.trim()) ecChanged(); }});
  const form = el("form", {class: "ec-addrow", onsubmit: ev => { ev.preventDefault();
    const t = add.value.trim(); if (!t) { add.focus(); return; }
    delete EC.typed[id]; lines.push({text: t, from: ""}); sayIn($("#ecMsg"), `Added “${t}” to ${h}.`); ecChanged(true, `ecAdd-${id}`); }},
    add, el("button", {class: "btn", type: "submit", text: "Add", "aria-label": `Add your line to ${h}`}));
  return [list, ecSuggested(sugs, h, (x, next) => { lines.push({text: x.text, from: x.key}); sayIn($("#ecMsg"), `Added “${x.text}” to ${h}.`); ecChanged(true, next || `ecLine-${id}-${lines.length - 1}`); }), form];
}
/* the suggestions for a section, each with Add (focus then goes to the next one, so several are quick to add) */
function ecSuggested(sugs, h, take) {
  if (!sugs.length) return null;
  const gone = x => { EC.got.suggestions.splice(EC.got.suggestions.indexOf(x), 1); (EC.taken ||= {})[x.key] = x; };
  return el("div", {class: "ec-sugs"}, el("p", {class: "hint", text: "Suggested from your records and settings:"}),
    el("ul", {}, ...sugs.map((x, i) => el("li", {},
      el("span", {}, x.new ? el("span", {class: "tag", text: "New"}) : null, x.new ? " " : null, x.field ? `${EC.got.details.find(d => d.id === x.field).label}: ` : "", x.text,
        el("span", {class: "hint", text: ` · ${EC_FROM[x.from] || ""}`})),
      el("button", {class: "btn small", type: "button", id: `ecSug-${x.key}`, text: x.field ? "Use" : "Add",
        "aria-label": `${x.field ? "Use" : "Add"} “${x.text}” ${x.field ? "for" : "to"} ${h}`,
        onclick: () => { gone(x); take(x, sugs[i + 1] ? `ecSug-${sugs[i + 1].key}` : null); }})))));
}
function ecDetails(sugs) {
  const c = EC.card, d = c.details;
  const field = ({id, label}) => {
    const attrs = {id: `ecDet-${id}`, maxlength: 120, autocomplete: "off", oninput: ev => { d[id] = ev.target.value; delete c.detailsFrom[id]; ecChanged(); }};
    const ctl = id === "donor" ? el("select", {...attrs, onchange: attrs.oninput, oninput: null},
      ...[["", "Not said"], ["Yes", "Yes"], ["No", "No"]].map(([v, t]) => el("option", {value: v, text: t, selected: d[id] === v})))
      : el("input", {...attrs, value: d[id]});
    return el("div", {class: "ec-det"}, el("label", {for: `ecDet-${id}`, text: label}), ctl);
  };
  return [el("div", {class: "ec-dets"}, ...EC.got.details.map(field)),
    ecSuggested(sugs, "Personal details", (x, next) => { d[x.field] = x.text; c.detailsFrom[x.field] = x.key;
      sayIn($("#ecMsg"), `${EC.got.details.find(f => f.id === x.field).label}: ${x.text}.`); ecChanged(true, next || `ecDet-${x.field}`); })];
}
/* (#1697) a section's heading asked for (ask, util.js), to add one (id null) or rename one: Save is off till it has
   words no other section's heading has (letter case and spaces aside). Cleaned as the server cleans it (ecard._text):
   direction and control characters left out, spaces evened, so one of those alone is no heading (the server would drop
   the section, its lines with it). -> the heading, cleaned; null if not given */
async function ecOwnAsk(id) {
  const clean = t => plainText(t).replace(/\s+/g, " ").replace(/[\p{Cc}\p{Cs}]/gu, "").replace(/ +/g, " ").trim(), norm = t => clean(t).toLowerCase();
  const c = EC.card, was = id ? c.sections[id].heading : "";
  const taken = new Set([...EC.got.sections.map(s => s.heading), ...EC_OWN.filter(i => c.sections[i] && i !== id).map(i => c.sections[i].heading)].map(norm));
  const input = el("input", {id: "ecOwnHead", maxlength: EC_HEAD_MOST, autocomplete: "off", value: was, "aria-describedby": "ecOwnHeadHint ecOwnHeadTaken"});
  const said = el("p", {class: "hint", id: "ecOwnHeadTaken", "aria-live": "polite"});
  const need = () => { const t = norm(input.value), dup = !!t && taken.has(t);
    said.textContent = dup ? `The card has a section called “${clean(input.value)}” already.` : ""; return !!t && !dup; };
  if (!await ask({title: id ? `Rename “${was}”` : "Add a section", action: "Save", field: input, need, message: [
    el("label", {for: "ecOwnHead", text: "Heading"}), input,
    el("p", {class: "hint", id: "ecOwnHeadHint", text: `Up to ${EC_HEAD_MOST} characters, such as “Pets at home” or “Religious wishes”.`}), said]})) return null;
  return clean(input.value);
}
async function ecOwnAdd() {
  const at = EC, id = EC_OWN.find(i => !at.card.sections[i]);
  if (!id) return;
  const h = await ecOwnAsk(null);
  if (h == null || EC !== at || at.card.sections[id]) return;   // (the card drawn again meanwhile: nothing added)
  at.card.sections[id] = {heading: h, print: true, lock: false, lines: []};
  at.card.order.push(id);
  sayIn($("#ecMsg"), `Added the section “${h}”.`);
  ecChanged(true, `ecAdd-${id}`);
}
/* (review M1) Rename and Remove act on the card as it is once they're answered: a save that lands meanwhile draws it
   afresh (ecTake), so the section is found again by its id and heading, not as the object it was */
async function ecOwnRename(id) {
  const at = EC, was = at.card.sections[id].heading, h = await ecOwnAsk(id), s = at.card.sections[id];
  if (h == null || EC !== at || s?.heading !== was || h === was) return;
  s.heading = h;
  sayIn($("#ecMsg"), `Renamed “${was}” to “${h}”.`);
  ecChanged(true, `ecOwnRename-${id}`);
}
async function ecOwnRemove(id) {
  const at = EC, was = at.card.sections[id].heading, n = at.card.sections[id].lines.length + (at.typed[id]?.trim() ? 1 : 0);   // (a line typed in its box, not added, goes too)
  if (!await ask({title: `Remove “${was}”${n ? ` and its ${n === 1 ? "line" : `${n} lines`}` : ""}?`,
    message: "Its heading and lines come off the card when you save it.", action: "Remove section", danger: true})) return;
  if (EC !== at || at.card.sections[id]?.heading !== was) return;
  delete at.card.sections[id];
  at.card.order = at.card.order.filter(i => i !== id);
  delete at.typed[id];   // (a line typed in its box goes with it)
  sayIn($("#ecMsg"), `Removed the section “${was}”.`);
  ecChanged(true, "ecOwnAdd");
}
async function ecSave() {
  const b = $("#ecSave");
  if (b.getAttribute("aria-disabled") === "true") return false;
  b.setAttribute("aria-disabled", "true");
  // the card saved, at: another profile's card drawn since (picked meanwhile), what's answered is said in a toast with
  // this one's name (#367), not drawn in its place; this one's drawn again since, the answer drawn in it if it has no
  // changes. -> whether it's saved and still drawn (what ecBusy then makes is of this card)
  const at = EC;
  try {
    clearTimeout(EC.timer);
    // (#1353) a line typed in a section's box but not added with Add goes on the card too, and the answer says so
    const card = structuredClone(at.card), folded = [];
    for (const [id, text] of Object.entries(at.typed || {})) {
      const t = text.trim();
      if (t && card.sections[id]?.lines) { card.sections[id].lines.push({text: t, from: ""}); folded.push(`“${t}” to ${ecHead(id, card)}`); }
    }
    const got = await call(`profiles/${at.p.id}/emergency`, "PUT", {card, was: at.got.version});
    const said = (folded.length ? `Added ${folded.join(" and ")}, typed but not added with Add. ` : "") + `Saved. Card last updated ${ecDay(got.view.saved)}.`;
    if (EC !== at) {
      if (EC.p.id !== at.p.id) toast(`${at.p.name}: Saved the emergency card.`);
      else if (!EC.dirty) { EC.loading = false; ecTake(got, EC); sayIn($("#ecMsg"), said); }
      return false;
    }
    ecTake(got, EC);
    $("#ecSave").focus();
    sayIn($("#ecMsg"), said);
    return true;
  } catch (e) {
    if (EC !== at) { if (EC.p.id !== at.p.id) toast(`${at.p.name}: ${e.message}`); else sayIn($("#ecMsg"), e.message, true); return false; }
    if (e.status === 409) sayIn($("#ecMsg"), [e.message + " ", el("button", {class: "btn", type: "button", id: "ecReload", text: "Load the saved card",
      onclick: () => ecReload("ecSave", "Loaded the card as it's saved now. The changes made here weren't saved.")})], true);
    else sayIn($("#ecMsg"), e.message, true);
    return false;
  }
  finally { $("#ecSave")?.removeAttribute("aria-disabled"); }
}
/* (#1192) the card read again as it's saved now (it was changed elsewhere since this page read it), focus on focus */
async function ecReload(focus, said) {
  EC.dirty = false;
  $("#emergency").removeAttribute("data-dirty");
  await drawEmergency(EC.p);
  (document.getElementById(focus) || $("#ecMsg"))?.focus();
  sayIn($("#ecMsg"), said, true);
}
/* the group bar's Discard: the card as it was read, focus on its name */
function ecDiscard() {
  ecTake(EC.got, EC);
  sayIn($("#ecMsg"), "Changes discarded: back as saved.");
  $("#ecName")?.focus();
}
/* another profile picked (sharing.js): the changes not saved to the last one's card, if it was asked about, are let go */
function ecLeave(p) {
  if (!EC || EC.p.id === p.id) return;
  EC.dirty = false;
  $("#emergency").removeAttribute("data-dirty");
}
function ecQrLeft() {
  const q = EC.view.qr, m = $("#ecQrLeft");
  if (!m) return;
  const said = (where, all, left) => `${where}, ` + (!left.length ? `it holds all of ${all} (at most ${q.most} characters).`
    : `it holds ${all}; not in it (at most ${q.most} characters, so it scans at wallet size): ` + left.map(ecLeftSaid).join(", ") + ".");
  m.textContent = !q.on ? "" : said("On the printed card", "its sections", q.left) +
    (!q.lock || EC.qrOff ? "" : " " + said("On the lock-screen image", "the lock-screen sections, nothing else", q.lockLeft || []));   // (#1580) left off it: said under the image
}

/* ---------------------------------------------------------------- the previews and the files */
function ecFiles() {
  const paper = el("select", {id: "ecPaper", onchange: ev => { EC.paper = ev.target.value; }},
    el("option", {value: "letter", text: "Letter"}), el("option", {value: "a4", text: "A4"}));
  paper.value = EC.paper;
  const form = el("select", {id: "ecForm", onchange: ev => { EC.form = ev.target.value; ecShow(); }},
    el("option", {value: "page", text: "Full page"}), el("option", {value: "wallet", text: "Wallet card to fold"}));
  form.value = EC.form;
  const wallet = el("input", {type: "checkbox", role: "switch", id: "ecWallet", onchange: ev => { EC.wallet = ev.target.checked; ecShow(); }});
  $("#ecOut").replaceChildren(
    el("h3", {class: "sub", text: "Printed card (PDF)"}),
    el("div", {class: "ec-pick"}, el("label", {}, "Format ", form), el("label", {}, "Paper ", paper)),
    el("div", {id: "ecPrint", class: "ec-paper", role: "group"}),   // its words read, the QR code by its own name (#1220: one image, its words hidden)
    el("p", {class: "hint", id: "ecPdfChars"}),
    el("div", {class: "row"}, el("button", {class: "btn primary", type: "button", id: "ecPdf", text: "Download PDF", "aria-describedby": "ecPdfChars", onclick: ev => ecPdf(ev.currentTarget)})),
    el("h3", {class: "sub", text: "Lock-screen image (PNG)"}),
    el("p", {class: "hint", text: "To set as your phone's lock screen."}),
    aboutWords("Sized for this screen, with the sections ticked for Lock screen."),
    el("label", {class: "check switch"}, wallet, "I carry the printed card"),
    el("p", {class: "hint", text: `Adds “${EC.got.walletNote}” to the image.`}),
    el("img", {id: "ecImg", class: "ec-img", alt: ""}),
    el("p", {class: "hint", id: "ecCut"}),
    el("div", {class: "row"}, el("button", {class: "btn", type: "button", id: "ecPng", text: "Download image", onclick: ev => ecPng(ev.currentTarget)})));
  ecShow();
}
/* the previews, from the card being edited: the printed card as HTML (the PDF's sections, in its order), the lock-screen
   image as it will be drawn */
function ecShow() {
  const v = EC.view, parts = v.parts.filter(x => x.print), wallet = EC.form === "wallet";
  const box = $("#ecPrint");
  if (!box) return;
  box.classList.toggle("wallet", wallet);
  box.setAttribute("aria-label", `Preview of the printed card${wallet ? ", wallet format" : ""}`);
  const qr = v.qr.on && v.qr.text ? qrSvg(v.qr.text, {label: "The card's text as a QR code", most: EC_QR_MOST}) : null;
  box.replaceChildren(el("p", {class: "ec-p-title", text: wallet ? "EMERGENCY" : "EMERGENCY CARD"}), el("p", {class: "ec-p-name", text: v.name}),
    el("p", {class: "ec-p-date", text: v.updated}),
    ...parts.length ? parts.map(x => el("div", {class: "ec-p-part" + (x.id === "alerts" ? " ec-alerts" : "")},
      el("p", {class: "ec-p-head", text: x.heading.toUpperCase()}), ...x.lines.map(t => el("p", {text: t}))))
      : [el("p", {class: "muted", text: "Nothing on the printed card yet."})],
    ...qr ? [el("div", {class: "ec-p-qr"}, qr, el("p", {text: "Scan with a phone's camera: the card's text, read offline. It isn't a link."}))] : []);
  const cv = ecCanvas(v, EC.wallet), img = $("#ecImg");
  img.src = cv.toDataURL("image/png");
  img.alt = "Preview of the lock-screen image: " + cv.lines.join(". ");   // (what it shows, cut short or not)
  EC.qrOff = !!(v.qr.on && v.qr.lock && v.qr.lockText) && !cv.qr;
  $("#ecCut").textContent = [EC.qrOff ? "The QR code is left off the image to make room for the sections." : "",
    cv.cut.length ? "Cut to fit the screen: " + cv.cut.map(ecLeftSaid).join(", ") + " (“and N more” says so on it)." : ""].filter(Boolean).join(" ");
  ecQrLeft();
  ecPdfChars();
}
/* (#1192) the characters the PDF's fonts show otherwise, said before it's made: "≠" prints as "!="; (#1220) and the
   lines they're in, each with its part and as it prints ("Emergency contacts: “Алексей (брат)” prints as “??????? (????)”") */
function ecPdfChars() {
  const m = $("#ecPdfChars"), ch = EC.view.pdfChanged || [], ls = EC.view.pdfLines || [];
  if (!m) return;
  m.hidden = !ch.length;
  m.textContent = !ch.length ? "" : "The PDF's fonts can't show every character: " +
    ch.map(x => `“${x.char}” prints as ${x.prints ? `“${x.prints}”` : "nothing"}`).join(", ") + "." +
    (ls.length ? ` The line${ls.length === 1 ? "" : "s"} with them: ` + ls.map(x => `${x.part}: “${x.text}” prints as “${x.prints}”`).join("; ") + "." : "") +
    " Reword those lines if that changes what they say.";
}

/* a file saved from memory, as the visit summary's (summary.js) */
function ecSaveFile(blob, name) {
  const url = URL.createObjectURL(blob), a = el("a", {href: url, download: name, hidden: true});
  document.body.append(a); a.click(); a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 60000);
  sayIn($("#ecMsg"), `Downloaded ${name}.`);
}
/* not disabled while it's made (aria-disabled): focus stays on the button. Unsaved changes are saved first. */
async function ecBusy(b, said, work) {
  if (b.getAttribute("aria-disabled") === "true") return;
  if (EC.dirty && !(await ecSave())) return;
  b = document.getElementById(b.id) || b;
  b.focus();
  b.setAttribute("aria-disabled", "true"); sayIn($("#ecMsg"), said);
  try { await work(); } catch (e) { sayIn($("#ecMsg"), e.message, true); } finally { b.removeAttribute("aria-disabled"); }
}
const ecModules = v => v.qr.on && v.qr.text ? qrCode(v.qr.text, {most: EC_QR_MOST})?.modules.map(r => r.join("")) || null : null;
const ecPdf = b => ecBusy(b, "Making the PDF…", async () => {
  const v = EC.got.view;
  const qr = ecModules(v);   // (#1192) with the text it encodes and the card's version: refused if the card's changed since
  const r = await api(`profiles/${EC.p.id}/emergency/pdf`, {method: "POST", body: JSON.stringify({paper: EC.paper, form: EC.form, qr, qrText: qr ? v.qr.text : null, was: EC.got.version})});
  if (r.status === 401) { location.replace("login.html"); return; }
  if (!r.ok) {
    const j = await r.json().catch(() => ({})), says = (typeof j.detail === "string" && j.detail) || `Not made (${r.status}).`;
    if (r.status === 409) return ecReload("ecPdf", says.replace(/ Load it again.*$/, "") + " It's shown again as saved now: check it, then download again.");
    throw new Error(says);
  }
  ecSaveFile(await r.blob(), (/filename="([^"]+)"/.exec(r.headers.get("content-disposition") || "") || [])[1] || "emergency-card.pdf");
});
const ecPng = b => ecBusy(b, "Making the image…", async () => {
  const v = await call(`profiles/${EC.p.id}/emergency/image`, "POST", {wallet: EC.wallet});   // the card as saved (and logged)
  const blob = await new Promise(ok => ecCanvas(v, EC.wallet).toBlob(ok, "image/png"));
  if (!blob) throw new Error("This browser couldn't make the image.");
  ecSaveFile(blob, v.filename);
});

/* ---------------------------------------------------------------- the lock-screen image */
/* its lines, top to bottom: [{t, k}], k the kind ("title", "name", "head", "alert", "line", "note", "date"). keep: how
   many of a section's lines are shown ({allergies: n}; all, if not said), the rest said as "and N more allergies" */
function ecImageLines(v, wallet, keep = {}) {
  const out = [{t: "EMERGENCY INFORMATION", k: "title"}, {t: v.name, k: "name"}];
  for (const s of v.parts.filter(x => x.lock)) {
    const n = Math.min(keep[s.id] ?? s.lines.length, s.lines.length), more = s.lines.length - n;
    out.push({t: s.heading.toUpperCase(), k: "head"}, ...s.lines.slice(0, n).map(t => ({t, k: s.id === "alerts" ? "alert" : "line"})));
    if (more) out.push({t: `and ${more} more ${s.nouns[more === 1 ? 0 : 1]}`, k: "line"});
  }
  if (wallet) out.push({t: EC?.got?.walletNote || "More: see the card in my wallet", k: "note"});
  out.push({t: v.updated, k: "date"});
  return out;
}
/* a canvas the size of this screen in device pixels, upright: white on black, the lines in the lower two thirds (the
   clock and notifications have the top), in the largest type that fits, EC_MIN of the width at the least; the QR code
   of the lock-screen sections alone (view.qr.lockText), when the card has one for the lock screen, under them, dark on
   a light square. The sections of one's own give way first at each size, down to their first line, before the type
   gets smaller (#1697). When even that doesn't fit, the lines start higher (below the clock), then sections are cut
   short ("and N more", the first line kept): the others first (the sections of one's own before any, #1697), then
   allergies, then contacts, then critical alerts, never
   below their first line (#1580); then the QR code is left off the image and the sections cut again in its room; then
   the type goes below EC_MIN, the largest that fits with the lines from below the clock: it never runs off the bottom.
   The canvas says what it shows: lines (their words), cut ([{heading, left, of}]), qr (the QR code on it), size (the
   type, px), top (where the lines start, px) and end (the last line's foot, px). */
const EC_MIN = 1 / 26;
function ecCanvas(v, wallet) {
  const r = Math.min(window.devicePixelRatio || 1, 4), a = Math.round(screen.width * r), b = Math.round(screen.height * r);
  const W = Math.min(a, b), H = Math.max(a, b), cv = el("canvas", {width: W, height: H}), g = cv.getContext("2d");
  const font = getComputedStyle(document.body).fontFamily || "sans-serif";
  // each kind's [size, weight, space above (in lines)]; rows 1.25 lines apart
  const KIND = {title: [1.05, 700, 0], name: [1.6, 700, 0.1], head: [0.8, 700, 0.9], alert: [1, 700, 0], line: [1, 400, 0], note: [0.9, 400, 0.9], date: [0.7, 400, 1.2]};
  let q = v.qr.on && v.qr.lock && v.qr.lockText ? qrCode(v.qr.lockText, {most: EC_QR_MOST}) : null;
  const qside = Math.round(W * 0.46), left = W * 0.07, room = W * 0.86;
  let foot = H * 0.95 - (q ? qside + H * 0.02 : 0);
  const wrap = (t, k, s) => {   // the line broken into what fits the width, at size s; a phone number after ": " kept whole
    const [f, w] = KIND[k];
    g.font = `${w} ${Math.round(s * f)}px ${font}`;
    const out = [];
    let line = "";
    const at = t.lastIndexOf(": "), ph = at < 0 ? "" : t.slice(at + 2);   // a contact's phone: what follows ": ", no letters in it
    const kept = /\d/.test(ph) && !/\p{L}/u.test(ph) ? t.slice(0, at + 2) + ph.replace(/ /g, " ") : t;
    for (const word of kept.split(" ")) {
      const next = line ? line + " " + word : word;
      if (line && g.measureText(next).width > room) { out.push(line); line = word; } else line = next;
    }
    return [...out, line];
  };
  const height = (laid, s) => laid.reduce((h, l) => h + Math.round(s * KIND[l.k][0]) * (KIND[l.k][2] + 1.25 * l.rows.length), 0);
  const lock = v.parts.filter(x => x.lock), count = id => (lock.find(x => x.id === id) || {lines: []}).lines.length;
  let keep = {}, s, top, laid;
  const lay = () => { laid = ecImageLines(v, wallet, keep).map(l => ({...l, rows: wrap(l.t, l.k, s)})); return height(laid, s); };
  const last = () => s * 0.94 < W * EC_MIN;
  const fitsAt = () => {   // at size s: the lines lower down while they can be; at the last size (EC_MIN) higher, up to below the clock
    const h = lay();
    if (h <= foot - H * 0.36) { top = H * 0.36; return true; }
    if (last()) { top = Math.max(H * 0.12, foot - h); return h <= foot - H * 0.12; }
    return false;
  };
  const fit = () => {   // the largest type down to EC_MIN that fits
    for (s = W / 15; ; s *= 0.94) { if (fitsAt()) return true; if (last()) return false; }
  };
  // (#1697, review I1) fit(), but at each size the sections of one's own give way first, the last first, a line at a
  // time down to their first (#1580), before the type gets smaller: type made smaller to keep them crowds the others
  const mine = lock.map(x => x.id).filter(ecIsOwn).reverse();
  const fitMine = () => {
    for (s = W / 15; ; s *= 0.94) {
      for (const id of mine) delete keep[id];
      if (fitsAt()) return true;
      for (const id of mine) while ((keep[id] ?? count(id)) > 1) { keep[id] = (keep[id] ?? count(id)) - 1; if (fitsAt()) return true; }
      if (last()) return false;
    }
  };
  const shrink = () => {   // (#1580) below EC_MIN: the largest type whose lines fit from below the clock
    for (s = W * EC_MIN; s > 1; s *= 0.94) {
      const h = lay();
      if (h <= foot - H * 0.12) { top = foot - h; return; }
    }
  };
  const trim = id => { while (!fit() && (keep[id] ?? count(id)) > 1) keep[id] = (keep[id] ?? count(id)) - 1; };
  const ids = lock.map(x => x.id).reverse(), others = [...ids.filter(ecIsOwn), ...ids.filter(id => !ecIsOwn(id) && !["alerts", "allergies", "contacts"].includes(id))];   // (#1697) one's own cut first
  const cut = () => { for (const id of [...others, "allergies", "contacts", "alerts"]) trim(id); return fit(); };
  if (!fitMine() && !cut() && q) { q = null; foot = H * 0.95; keep = {}; fitMine() || cut(); }
  if (!fit()) shrink();   // (#1580) smaller type before any section's first line goes
  const tok = getComputedStyle(document.documentElement);   // white on black whatever the theme (tokens.css --lock-*)
  g.fillStyle = tok.getPropertyValue("--lock-bg").trim(); g.fillRect(0, 0, W, H);
  g.fillStyle = tok.getPropertyValue("--lock-ink").trim(); g.textBaseline = "alphabetic";
  let y = top;
  for (const l of laid) {
    const [f, w, above] = KIND[l.k], px = Math.round(s * f);
    g.font = `${w} ${px}px ${font}`;
    y += px * above;
    for (const row of l.rows) { y += px * 1.25; g.fillText(row, left, y - px * 0.2, room); }
  }
  if (q) {   // dark modules on a light square (lock-ink), its quiet zone inside it: readable by any camera
    const x0 = Math.round((W - qside) / 2), y0 = Math.round(H * 0.95 - qside), m = qside / (q.size + 8);
    g.fillRect(x0, y0, qside, qside);
    g.fillStyle = tok.getPropertyValue("--lock-bg").trim();
    q.modules.forEach((row, rr) => row.forEach((d, cc) => { if (d) g.fillRect(x0 + (cc + 4) * m, y0 + (rr + 4) * m, Math.ceil(m), Math.ceil(m)); }));
  }
  const short = lock.filter(x => (keep[x.id] ?? x.lines.length) < x.lines.length).map(x => ({id: x.id, heading: x.heading, left: x.lines.length - keep[x.id], of: x.lines.length}));
  return Object.assign(cv, {lines: laid.map(l => l.t), cut: short, qr: !!q, size: s, top, end: y});
}
