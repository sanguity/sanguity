/* Sanguity · Settings → Install → General → Demo profile (#1101): the fictional demo as a profile of its own, added
   here (or as the first account is made, setup.html) and removed whole in one step, Remove demo, by its owner; an admin
   it isn't shared with is told there is one, nothing of it (#1474). A fresh install has
   none: it starts empty. GET, POST and DELETE settings/install/demo (server/demo.py); then the top bar's profile menu
   is drawn again, and with the demo shown when it goes, the next profile is (Settings shows no profile's own, #1166). call(),
   ME is settings.js's; fresh() is admin.js's; forgetProfiles is pwa.js's. */
"use strict";
async function loadGenDemo() {
  const box = $("#genDemo"), msg = $("#genDemoMsg");
  let d;
  try { d = await call("settings/install/demo"); }
  catch (e) { box.replaceChildren(); sayIn(msg, e.message, true); return; }
  const btn = (id, text, onclick, cls = "btn") => el("button", {class: cls, type: "button", id, text, onclick});
  if (!d.profile) {
    box.replaceChildren(setRow([el("p", {class: "set-row-name", text: "No demo profile"}),   // (the rows' pattern, #494)
        el("p", {class: "hint", text: d.available ? `Adds a profile named “${d.name}”, yours, with about two years of made-up records.`
          : "This install has no demo generator (demo/generate.py)."})],
      btn("demoAdd", "Add a demo profile", async ev => {
        ev.target.disabled = true;
        try {
          const p = await call("settings/install/demo", "POST");
          await demoMenu();
          await loadGenDemo();
          sayIn(msg, `Added “${p.name}”: it's in the profile menu.`);
          $("#demoOpen")?.focus();
        } catch (e) { ev.target.disabled = false; sayIn(msg, e.message, true); }
      })));
    $("#demoAdd").disabled = !d.available;
    return;
  }
  const p = d.profile;
  if (!p.shared) {   // (#1474) as any profile not shared with you: there is one, and nothing of it
    box.replaceChildren(setRow([el("p", {class: "set-row-name", text: "There's a demo profile, not shared with you"}),
      el("p", {class: "hint", text: "Only the people it's shared with see it, and its owner can remove it. There's one at a time."})], null));
    return;
  }
  const owner = p.role === "owner";   // (#1474) only its owner removes it, as any profile
  box.replaceChildren(setRow([el("p", {class: "set-row-name"}, "“", el("b", {text: p.name}), "” is on this server"),
      el("p", {class: "hint", text: owner ? "Remove demo deletes it and everything in it, for everyone it's shared with. No other profile is touched."
        : "It's shared with you. Its owner can remove it."})],
    el("div", {class: "form inline"}, el("a", {class: "btn", id: "demoOpen", href: `./?profile=${p.id}`, text: "Open it"}),
     !owner ? null : btn("demoRemove", "Remove demo", async () => {
       if (!await ask({title: "Remove the demo profile?", danger: true, action: "Remove demo",
         message: `This deletes “${p.name}”: its made-up records, and anything added to it since. No other profile is touched.`})) return;
       try { await fresh(() => call("settings/install/demo", "DELETE"), $("#genDemoReauth"), "remove the demo profile"); }   // (it asks to confirm it's you, #1208)
       catch (e) { if (!e.superseded) sayIn(msg, e.message, true); return; }
       forgetProfiles(id => id === p.id);   // what this browser kept of it (pwa.js)
       await demoMenu();
       await loadGenDemo();
       sayIn(msg, `Removed “${p.name}”.`);
       $("#demoAdd")?.focus();
     }, "btn danger"))));
}
/* the profile menu as it is now (nav.js), the profile shown kept */
async function demoMenu() {
  ME = await call("me");
  SgNav.profiles(ME.profiles, +$("#profile").value);   // (the one shown, while it's there)
  $("#noProfiles").hidden = ME.profiles.length > 0;
}
