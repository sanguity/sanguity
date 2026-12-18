/* Sanguity · renaming where a name is shown (#38): a lab series (Trends, the heatmap, a result in the drawer), a
   result's source tag (the Trends table) and an import, the source of every record (the drawer's and Trends' Source
   lines). A lab or a tag is one entry of the profile's name maps in the settings (labNicknames, sources: the Names
   section of the Settings page), changed one at a time (PUT .../settings/{key}/name); an import keeps its own name
   (PUT .../imports/{id}/name). The name in the records stays on hover and in the drawer. Owners and editors rename;
   everyone sees the names. Plain script, loaded in order by index.html after sources.js; all files share one global
   scope. */
"use strict";
const canRename = () => !!PROFILE && (PROFILE.role === "owner" || PROFILE.role === "editor");
/* what each kind of name is: the name shown now, the name in the records, and how a new one is saved */
const RENAME = {
  lab: {what: "lab", shown: n => nice(n), original: n => n, renamed: n => labRenamed(n, CFG.labNicknames, DATA && DATA.labNames),   // (#1335: the user's own rename)
    built: n => labBuiltName(n, CFG.labNicknames, DATA && DATA.labNames),   // Sanguity's name for it (#1333), or null
    others: n => SERIES.filter(s => s.name !== n && !s.watch).map(s => nice(s.name)),   // the other labs' names as shown
    save: (n, to) => api(`profiles/${PROFILE.id}/settings/labNicknames/name`, {method: "PUT", body: JSON.stringify({name: n, to})}),
    done: j => applySettings(j)},
  tag: {what: "source tag", shown: t => srcName(t), original: t => t,
    save: (t, to) => api(`profiles/${PROFILE.id}/settings/sources/name`, {method: "PUT", body: JSON.stringify({name: t, to})}),
    done: j => applySettings(j)},
  import: {what: "source", shown: i => importName(i), original: i => (sourceOf(i) || {}).label || "",
    save: (i, to) => api(`profiles/${PROFILE.id}/imports/${i}/name`, {method: "PUT", body: JSON.stringify({name: to || null})}),
    done: (j, i) => { const s = sourceOf(i); if (s) { if (j.name) s.name = j.name; else delete s.name; } }},
};
/* "Thrombocytes", with "In the records: Platelet Count" on hover when it's been renamed; else the name it's shown by.
   (#1335) A lab only when the user renamed it (util-app.js labRenamed): a lab shown by Sanguity's name ("Platelets") isn't
   renamed, and its tip says nothing of the name in the records */
const renamedOf = (kind, key) => { const r = RENAME[kind]; return r.renamed ? r.renamed(key) : r.shown(key) !== r.original(key); };
const renamedTitle = (kind, key) => renamedOf(kind, key) ? `In the records: ${RENAME[kind].original(key)}` : RENAME[kind].shown(key);

/* the pencil (✎) beside a name (nothing for someone who can't rename) */
function renameButton(kind, key) {
  if (!canRename()) return null;
  const say = `Rename ${RENAME[kind].shown(key)}`;   // the tip says its name, so it isn't its description too (#358)
  const b = el("button", {class: "rename-btn btn quiet small", type: "button", "data-rename": kind, "data-key": String(key), "data-tip": say, "aria-label": say}, icon("pencil"));
  b.addEventListener("click", ev => { ev.stopPropagation(); ev.preventDefault(); openRename(b, kind, key); });
  return b;
}

/* the small form, beside what opened it: the name in the records, the name to show, Save, the original name back.
   (#1333) A lab Sanguity has a name for says so under it, and has two ways back, each only where it would change what's
   shown: Use Sanguity's name (the user's name taken away) and Use the original name (a lab's always sent as itself: the
   server keeps it as the user's, {name: name}, when Sanguity has a name for it, even one hidden here because another lab
   reads as it, settings.rename). Typing Sanguity's name, where it's shown, is Use Sanguity's name; where it's hidden it
   is kept as the user's name. Save with the name as it was only closes the form.
   A popover="manual" (#772: as an "auto" one, #363, a click outside it, in the drawer too, closed it, the name typed
   gone): Save, Cancel and Escape (taken before the drawer's Escape, drawer.js) close it, and its own button opens and
   closes it. A click outside it closes it only while it holds no name typed (the name as it's shown); with one, it
   stays, the name kept. It goes with the drawer it's in (closeDrawer) and with the tab (switchTab). As it closes with
   focus in it, or lost (a click on nothing), focus goes back to the button. */
let renameBox = null, renameHints = 0;
function closeRename(refocus = true) {
  if (!renameBox) return;
  renameBox.refocus = refocus;
  renameBox.box.hidePopover();
}
function openRename(anchor, kind, key) {
  const again = renameBox && renameBox.anchor === anchor;
  closeRename(false); hideTip();
  if (again) return;   // its own button, pressed again: closed
  const r = RENAME[kind], original = r.original(key), shown = r.shown(key), built = r.built ? r.built(key) : null;
  const hintId = built ? "renameHint" + (++renameHints) : null;
  const input = el("input", {type: "text", maxlength: kind === "import" ? 80 : 120, "aria-label": `Name shown for ${original}`, "aria-describedby": hintId});
  input.value = shown;
  const msg = el("p", {class: "hint rename-msg", role: "status"});
  // (#1333) said, never in the way: another lab already shown by the name typed
  const same = r.others ? el("p", {class: "hint rename-same", "aria-live": "polite"}) : null;
  if (same) input.addEventListener("input", () => {
    const to = input.value.trim(), other = to && !looseSame(to, shown) && r.others(key).find(x => looseSame(x, to));
    same.textContent = other ? `Another lab is shown as “${other}” too.` : "";
  });
  const save = async to => {
    const free = drawerBusy(msg);
    if (!free) return;   // (sent already, on its way: a second Enter sends nothing, drawer.js)
    sayIn(msg, "Saving…");
    const at = drawerNow();   // (drawn again once answered only if the drawer still shows it: drawer.js drawerSaved)
    drawerForget(box);   // sent: no longer a change not saved, so another record opened meanwhile asks nothing (final review M1)
    const failed = said => { free(); sayIn(msg, said, true); if (me.typed()) drawerChangedNow(box); };   // (not saved: the name typed a change again, asked about)
    try {
      const res = await r.save(key, to);
      const j = await res.json().catch(() => ({}));
      if (!res.ok) { failed(typeof j.detail === "string" ? j.detail : `Couldn't save the name (${res.status}).`); return; }
      r.done(j, key);
      afterRename(kind, key, at, box);
    } catch (e) { failed("Couldn't reach the server: " + e.message); }
  };
  const box = el("form", {class: "rename-box", role: "dialog", "aria-label": `Rename ${shown}`, popover: "manual"},
    el("label", {}, el("span", {text: `Show “${original}” as`}), input),
    built ? el("p", {class: "hint", id: hintId, text: `“${built}” is Sanguity's name for it.`}) : null,
    same,
    el("div", {class: "rename-acts"},
      el("button", {class: "btn primary", type: "submit", text: "Save"}),
      built && shown !== built ? el("button", {class: "btn", type: "button", text: "Use Sanguity's name", onclick: () => save("")}) : null,
      shown !== original ? el("button", {class: "btn", type: "button", text: "Use the original name", onclick: () => save(r.built ? original : "")}) : null,
      el("button", {class: "btn", type: "button", text: "Cancel", onclick: () => closeRename()})),
    el("p", {class: "hint", text: kind === "import" ? "Shown wherever a record says where it came from." : "Shown on every tab, for everyone this profile is shared with."}),
    msg);
  box.addEventListener("submit", ev => {
    ev.preventDefault();
    const to = input.value.trim();
    if (to === shown.trim()) { closeRename(); return; }   // nothing changed (#1333)
    save(built && to === built ? "" : to);   // Sanguity's name typed: the user's name taken away (#1333)
  });
  const me = {box, anchor, kind, key, refocus: true, typed: () => input.value.trim() !== shown.trim()};
  box.addEventListener("beforetoggle", ev => {
    if (ev.newState !== "closed") return;
    if (renameBox === me) renameBox = null;
    const a = document.activeElement;   // in it, or lost: on the page, or on the drawer itself (a click on its words)
    const lost = box.contains(a) || a === document.body || a.matches("dialog") && a.contains(anchor);
    if (me.refocus && lost && anchor.isConnected) anchor.focus({preventScroll: true});
  });
  box.addEventListener("toggle", ev => { if (ev.newState === "closed") box.remove(); });
  (anchor.closest("dialog") || document.body).append(box);   // in the drawer while it's a modal dialog (#262): the page behind is inert
  renameBox = me;
  // its invoker, a button (not a heatmap's SVG label): a click on it isn't one outside, and its own click handler
  // opens and closes it
  if ("popoverTargetElement" in anchor) anchor.popoverTargetElement = box;
  box.showPopover(anchor instanceof HTMLElement ? {source: anchor} : {});
  placeRename();
  input.focus(); input.select();
}
/* fixed beside the anchor, inside the window (16 px from its edges on a phone) */
function placeRename() {
  if (!renameBox) return;
  const {box, anchor} = renameBox, a = anchor.getBoundingClientRect(), w = box.offsetWidth, h = box.offsetHeight, pad = 8;
  const left = Math.max(pad, Math.min(a.left, innerWidth - w - pad));
  const top = a.bottom + 6 + h <= innerHeight - pad ? a.bottom + 6 : Math.max(pad, a.top - h - 6);
  box.style.left = left + "px"; box.style.top = top + "px";
}
addEventListener("resize", placeRename);
addEventListener("scroll", placeRename, {passive: true, capture: true});   // the page or the drawer scrolled
/* the new name, everywhere: the open tab again, the drawer's event again (only while the drawer still shows what the
   rename was sent from, at: drawerNow() then; another record opened meanwhile, words typed there and all, is left as it
   is, drawer.js drawerSaved), then focus back where the rename began. box: its form (none: the one open, if any) */
function afterRename(kind, key, at, box = renameBox?.box) {
  if (box && renameBox?.box === box) closeRename(false);   // (another rename box opened meanwhile keeps its name typed)
  box?.remove();   // (its form, saved, isn't a change in the drawer drawn again below: drawer.js drawerChanged)
  renderAll();
  const redrawn = drawerSaved(box, at) && drawer.classList.contains("open") && state.selEv != null && byId.has(state.selEv);
  if (redrawn) { const keep = $("#dbody").scrollTop; openEvent(byId.get(state.selEv)); $("#dbody").scrollTop = keep; }
  // focus to the ✎ only where it was lost (it was in the box, now gone) or the drawer was drawn again under it, never
  // out of a field being typed in meanwhile (final review: another record's title, from the same import, mid-word)
  const a = document.activeElement, lost = !a || a === document.body || !a.isConnected || !!box?.contains(a);
  if (!redrawn && !lost) return;
  const again = [...document.querySelectorAll(`[data-rename="${kind}"][data-key="${CSS.escape(String(key))}"]`)]
    .find(b => b.getClientRects().length);   // the one on screen (another tab keeps its own, hidden)
  if (again) again.focus({preventScroll: true});
}
/* (#772) Escape closes it wherever focus is, and nothing else takes that Escape (the drawer under it, a dialog); a click
   outside it (not on its own button, whose click opens and closes it) closes it only while no name is typed in it */
addEventListener("keydown", ev => {
  if (ev.key !== "Escape" || !renameBox || ev.defaultPrevented || ev.target.closest?.("dialog.sg-ask")) return;
  // (Gemini review G1) not while something is open over it (a question, the command palette: a modal dialog other than
  // the drawer; a menu: an "auto" popover): that Escape is theirs, the name typed here kept
  if (document.querySelector("dialog:modal:not(#drawer), :popover-open:not([popover=manual])")) return;
  ev.preventDefault(); ev.stopPropagation();
  closeRename();
}, true);
addEventListener("click", ev => {   // (as it's let go: focus has gone where the press put it, so it comes back to ✎)
  const r = renameBox;
  if (!r || r.box.contains(ev.target) || r.anchor.contains?.(ev.target) || r.typed()) return;
  closeRename();
}, true);
