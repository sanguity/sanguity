/* Sanguity · the profile's page → Rename or delete (#402, #1166; Settings → This person's before, under Sharing → Profile before that): the profile's name and
   deleting it, for its owners only (as the server allows: PATCH and DELETE profiles/{id}); no one else is shown the
   group. A rename has an Undo (#272) that puts the name before back, if it's still the one given here. Deleting can't
   be undone, so it's in the danger zone (util.js, #287) behind "Delete profile…", offers Export everything first, and goes ahead only once the profile's
   name is typed exactly (the server checks it again, confirm_name) and it's them (settings.js fresh, asked in its card);
   then the next profile is shown, or with none
   left, the page's note, as for someone who has no profile yet. drawProfile(p), from settings.js as a profile
   is shown; call(), ME and PID are settings.js's, shrFill sharing.js's. Plain script; all files share one scope. */
"use strict";
function drawProfile(p) {
  const card = $("#profileCard"), msg = $("#profileMsg"), fail = e => sayIn(msg, e.message, true);
  sayIn(msg, ""); cancelReauth();   // (one asked for the profile shown before goes with it)
  card.hidden = p.role !== "owner";
  if (card.hidden) { $("#profileBody").replaceChildren(); return; }
  const name = el("input", {value: plainText(p.name), maxlength: 80, id: "profileName"});   // ids: focus back after a rename (#409); (#1818) the name as typed
  $("#profileBody").replaceChildren(
    // its label shown (#419): the card's own "Name" is said only, under the group's title, while it's alone there; a
    // setting row each (#286, util.js), the name and deleting it
    setRow(el("label", {for: "profileName", text: "Profile name"}), el("form", {class: "form inline", onsubmit: async ev => { ev.preventDefault();
      const was = p.name, to = name.value.trim();
      if (to === was) return;
      const had = document.activeElement?.id;
      try { await call("profiles/" + p.id, "PATCH", {name: to}); await profileNamed(p.id); } catch (e) { fail(e); return; }
      if (had) document.getElementById(had)?.focus({preventScroll: true});
      sayIn($("#profileMsg"), `Renamed to “${to}”.`, false, {say: false});
      toast(`Renamed “${was}” to “${to}”.`, {action: "Undo", onAction: async () => {
        const now = (await call("me")).profiles.find(x => x.id === p.id), back = !!now && now.name === to;
        if (back) await call("profiles/" + p.id, "PATCH", {name: was});
        const text = back ? `Undone: the profile is “${was}” again.` : "The profile was renamed since, so its name is left as it is.";
        if (await profileNamed(p.id)) sayIn($("#profileMsg"), text); else toast(text);   // another profile shown now (#367)
      }}); }},
      name, el("button", {class: "btn", type: "submit", id: "profileRename", text: "Rename"}))),
    ...profileDelete(p));
  const back = sessionStorage.getItem("sgOidcSaid");   // back from confirming it's you at the sign-in provider (login.js): said once, as Settings does
  if (back) { sessionStorage.removeItem("sgOidcSaid"); toast(JSON.parse(back).text); }
}
/* the names as they are now: in the top bar's profile menu, and in this card while it's pid's. -> whether it is */
async function profileNamed(pid) {
  ME = await call("me");
  SgNav.profiles(ME.profiles, PID);
  const p = ME.profiles.find(x => x.id === pid);
  if (!p || PID !== pid) return false;
  drawProfile(p);
  return true;
}
/* deleting it: the danger zone (util.js, #287), apart from the name above it; its name typed (no placeholder in the box:
   it would look filled in), with Export everything first; and where it's asked that it's them, under it -> [nodes] */
function profileDelete(p) {
  const prove = el("div", {class: "reauth", id: "profileReauth", hidden: true});
  return [dangerZone({title: "Delete this profile", hint: "For everyone it's shared with. It can't be undone.", open: "Delete profile…", name: p.name,
    says: n => el("p", {}, "This deletes ", el("b", {text: n}), " for everyone it's shared with: its records, documents, settings, ",
      "activity log and sharing, what the watch receiver keeps from its phone, and the lab-name matches made in its ",
      "imports' reviews. The files uploaded here go too. Your original exports stay where you keep them: on your own computer, ",
      "or in the server's records folder. Backups made before now stay as well.",
      profileOffsite(ME.offsite_kept) ? " " + profileOffsite(ME.offsite_kept) : ""),
    first: () => el("a", {class: "btn small", href: `api/profiles/${p.id}/export`, download: "", text: "Export everything first"}),
    action: "Delete it and everything in it",
    run: async typed => {
      const r = await fresh(() => call(`profiles/${p.id}`, "DELETE", {confirm_name: typed}), prove, `delete “${p.name}”`);
      forgetProfiles(id => id === p.id);   // what this browser kept of it (pwa.js, #936)
      toast(`Deleted “${p.name}”.` + (r && r.unlinked_build ? " Its records came from the setup build, which won't be loaded into a profile again unless an admin asks for it." : "")
        + (ME.profiles.some(x => x.id !== p.id) ? " This page now shows another of your profiles." : ""));
      await profileGone();
    }}).node, prove];
}
/* (#156, Q8) how long its records stay in off-site copies, from /api/me's offsite_kept: the longest the counts keep,
   or the storage's own rule, and copies sent earlier to a place no longer in use (left); null when there are none to
   say. Where they are is never said */
function profileOffsite(kept) {
  if (!kept) return null;
  const left = kept.left ? " Copies sent earlier to a place no longer in use stay there until they're deleted at that storage." : "";
  if (kept.left && !kept.storage && !kept.months && !kept.weeks && !kept.days)
    return "Its records stay in the off-site copies sent earlier, now that sending is off, until they're deleted at that storage.";
  if (kept.storage) return "Its records stay in off-site copies too, until the storage's own rule deletes them." + left;
  const [k, w] = kept.months ? ["months", "month"] : kept.weeks ? ["weeks", "week"] : ["days", "day"], n = kept[k] || 1;
  return `Its records stay in off-site copies too, until those are deleted: by this server's settings, up to ${n} ${n === 1 ? w : k}.` + left;
}
/* after a delete: the next profile, as if picked (the one deleted isn't asked about: nothing of it can be kept), or
   with none left, your own settings only */
async function profileGone() {
  ME = await call("me");
  PID = null; SHOWN = {};   // (what was on its way for it isn't drawn: settings.js)
  for (const id of ["about", "targets", "profileCard"]) $("#" + id).removeAttribute("data-dirty");
  await shrFill();   // the page's (sharing.js, #1166): the next profile, or with none left, its note
  goneFocus();
}
/* focus on the page's heading: the button it was on went with the profile (#417); with none left, the note's */
function goneFocus() {
  const h = $("#intro").hidden ? $("#noProfiles h1") : $("#groupTitle");
  if (!h) return;
  if (!h.hasAttribute("tabindex")) h.tabIndex = -1;
  h.focus();
}
