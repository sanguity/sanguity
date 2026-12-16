/* Sanguity · Help (#1689): help.html, from your menu. The page's words are its own (help.html), but for the export list,
   util.js exportWhere's, the one the getting-started guide's step 2 shows. This asks who's signed in (signed out, to
   sign in; a password to replace or a second factor to set up first, there), fills the profile menu, carries the
   profile shown into the links to Sources and the guide (as the menus' links carry it, nav.js carry: #397), and
   focuses a section's heading when the address names one (#about, #records, #safe, #ask: the palette's way to them).
   Reads no records; plain script, one global scope. */
"use strict";

/* the heading of the section the address names, focused (the browser has scrolled to the section). On the page's
   first load only once it has loaded: the browser's own move to the section, at its load, takes the focus away */
function helpFocus() {
  const id = decodeURIComponent(location.hash.slice(1)), s = id && document.getElementById(id);
  const h = s && s.matches("main > section.card") ? s.querySelector("h2") : null;
  if (h) focusDrawn(h);
}

/* the links marked data-carry, to the profile shown (?profile=), their own address kept */
function helpCarry(pid) {
  for (const a of document.querySelectorAll("main a[data-carry]")) {
    const [path, hash] = a.getAttribute("href").split("#"), [file, qs] = path.split("?"), q = new URLSearchParams(qs || "");
    if (pid == null) q.delete("profile"); else q.set("profile", pid);
    a.setAttribute("href", file + (q.size ? "?" + q : "") + (hash !== undefined ? "#" + hash : ""));
  }
}

async function helpStart() {
  document.getElementById("logout").onclick = logOut;   // asks first about what isn't saved (util.js)
  document.getElementById("helpWhere").append(exportWhere());
  if (document.readyState === "complete") helpFocus(); else addEventListener("load", () => setTimeout(helpFocus), {once: true});
  addEventListener("hashchange", helpFocus);
  let r;
  try { r = await api("me"); } catch (e) { return; }
  if (r.status === 401) { location.replace("login.html"); return; }
  if (!r.ok) return;
  const me = await r.json();
  if (me.user.must_change_pw) { location.replace("settings.html#password"); return; }
  if (me.user.needs_two_factor) { location.replace("settings.html#twofa"); return; }
  document.getElementById("who").textContent = me.user.username;
  if (me.demo) for (const e of document.querySelectorAll("main [data-nodemo]")) e.hidden = true;   // (demo mode) Sources isn't served
  { const w = plainHttpWarning(); if (w) { const b = document.getElementById("insecure"); b.textContent = w; b.hidden = false; } }
  helpCarry(SgNav.profiles(me.profiles));
  const pick = document.getElementById("profile");
  if (pick) pick.addEventListener("change", () => helpCarry(pick.value));
}
document.addEventListener("DOMContentLoaded", helpStart);
