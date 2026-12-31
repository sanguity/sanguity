const f = document.getElementById("f"), btn = document.getElementById("b"), err = document.getElementById("e");
/* (demo mode) /api/setup isn't served there (404): ask who's here, and a demo goes to the Overview. Outside demo /api/setup
   answers, so nothing else is asked. */
api("setup").then(r => r.status === 404 ? api("me").then(m => m.ok ? m.json() : null).then(m => { if (m?.demo) location.replace("index.html"); }) :
  r.json().then(s => { if (s.needed) location.replace("setup.html"); else { stayNote(s.session); originsNote(s.origins_unread); } })).catch(() => {});
function stayNote(t) {   // how long a sign-in lasts, as this server is set up (util.js)
  if (t) document.getElementById("stay").textContent = signInLasts(t, "Private medical records. You'll stay signed in on this device until you log out");
}
function originsNote(t) {   // (#1748) the saved public addresses don't read back: why only localhost, an IP address and this network's names are answered
  if (typeof t === "string" && t && !document.getElementById("originsUnread"))
    document.getElementById("insecure").after(el("p", {class: "insecure", id: "originsUnread", role: "alert", text: t}));
}
{ const w = plainHttpWarning(), box = document.getElementById("insecure"); if (w) { box.textContent = w; box.hidden = false; } }
/* a Log out made without the server (#422, pwa.js SgLogout): this device's part is done; the sign-in on the server is
   ended here as soon as the server answers (tried at once, when the browser says it's online, and every few seconds,
   as that isn't always said), and the page says which has happened. Signing in waits for that, so it can never end
   the new sign-in. */
const settled = async () => !SgLogout.due() || await SgLogout.finish();
if (SgLogout.due()) {
  const out = el("p", {class: "note", id: "outNote"});
  f.querySelector(".logo").after(out);
  sayIn(out, "Signed out on this device, and what it kept for offline is deleted. Your sign-in on the server ends once " +
    "this device reaches it again; until then, Sanguity here opens on this page.");
  let trying = false, done = false;
  const end = async () => {   // (ended from another tab's sign-in page, #429: said here too)
    if (trying || done) return;
    trying = true;
    if (!SgLogout.due() || await SgLogout.finish()) { done = true; clearInterval(again); sayIn(out, "Signed out. Your sign-in on the server has ended too."); }
    trying = false;
  };
  const again = setInterval(end, 4000);
  end();
  addEventListener("online", end);
  addEventListener("storage", e => { if (e.key === SgLogout.KEY) end(); });
}
pwField(document.getElementById("p"));   // Show and Hide (util.js, #290)
for (const id of ["p", "c"]) document.getElementById(id).addEventListener("input", ev => ev.target.removeAttribute("aria-invalid"));   // (#505)
let ticket = null;   // after a correct password, when the account has two-factor sign-in on
const pkBtn = document.getElementById("pk"), pkBox = document.getElementById("pkBox");
pkBox.hidden = !passkeysWork();   // only over HTTPS (or localhost), in a browser that has them
function codeStep(on, methods = {code: true}) {
  ticket = on || null;
  const code = !on || methods.code !== false, sites = methods.sites || [];
  // #540: none of the account's passkeys made at this name: said, with where they were, and no passkey button (#543:
  // for an account with a code too, whose "Use a passkey" was refused)
  const away = !!on && passkeysWork() && sites.length > 0 && !sites.includes(location.hostname);
  document.getElementById("step1").hidden = !!on; document.getElementById("step2").hidden = !on;
  document.getElementById("codeBox").hidden = !on || !code; btn.hidden = !code;
  // #928: the account's codes stopped after too many wrong ones: said under the box, which takes a recovery code still
  document.getElementById("cn").textContent = on && methods.codes_stopped
    ? "Codes from your authenticator app are stopped for this account: too many wrong ones were entered. Enter one of your recovery codes" +
      (methods.passkey ? ", or use a passkey." : ".")
    : "Lost your phone? Enter one of your recovery codes instead.";
  document.getElementById("u").readOnly = !!on; document.getElementById("p").required = !on;
  btn.textContent = on ? "Continue" : "Sign in";
  // after the password: a passkey is the other way to finish, if the account has one; before it, one signs in alone
  pkBox.hidden = !passkeysWork() || (on && !methods.passkey) || away;
  document.getElementById("pkOr").hidden = on && !code;
  pkBtn.textContent = on ? "Use a passkey" : "Sign in with a passkey";
  // a passkey the only way on: what's needed said, and the button described by it (#518: it said "Use a passkey" alone)
  const says = document.getElementById("pkSays"), pkOnly = !!on && !code;
  says.hidden = !pkOnly && !away;
  if (pkOnly) pkBtn.setAttribute("aria-describedby", says.id); else pkBtn.removeAttribute("aria-describedby");
  // #523: where passkeys can't work (plain HTTP away from localhost, or a browser without them) there's no button to
  // press: the step says why and how to sign in instead, and takes focus itself
  const stuck = pkOnly && (!passkeysWork() || away);
  if (stuck) says.tabIndex = -1; else says.removeAttribute("tabindex");
  // this computer's own address (#531): where the account's passkeys were made, as links (#535: localhost, though they
  // were made at another name), else localhost, which works without HTTPS; a name's port isn't kept (passkeys.py where).
  // localhost a link only from a page on this computer (#543): elsewhere (another device, a proxy on 443) the page's
  // scheme and port aren't the server's, and localhost is the device itself
  const own = /^(127\.|\[::1\]$)/.test(location.hostname), port = location.port ? ":" + location.port : "";
  const loop = own || /(^|\.)localhost$/.test(location.hostname);
  const go = (sites.length ? sites : ["localhost"]).flatMap((h, i) => {
    const lh = /(^|\.)localhost$/.test(h), at = lh ? `${location.protocol}//${h}${port}` : `https://${h}`;
    return [i ? " or " : "", lh && !loop ? `${h} (on the computer it runs on)` : el("a", {href: at + location.pathname, text: at})];
  });
  // with a code (#543): beside its box, which the code's field is described by
  document.getElementById("c").setAttribute("aria-describedby", away && code ? "cn pkSays" : "cn");
  sayIn(says, away && code ? ["None of this account's passkeys was made at this address. To use one, open Sanguity at ", ...go, " and sign in there."] :
    !pkOnly ? "" : !stuck ? "Password accepted. Use your passkey to finish signing in." :
    away ? ["Password accepted, but this account finishes signing in with a passkey, and none of its passkeys was made at this address. Open Sanguity at ",
      ...go, " and sign in there, or use another account."] :
    // on plain HTTP or at an IP (#527), where the account's passkeys were made (#549: "its https:// address" or name)
    ["Password accepted, but this account finishes signing in with a passkey, and passkeys don't work here: ",
      ...(window.isSecureContext && !ipHost() ? ["this browser doesn't have them. Sign in with one that does"]
        : [!window.isSecureContext ? "this page isn't using HTTPS" : "this is an IP address", ". Open Sanguity at ", ...go, " and sign in there"]),
      ", or use another account."],
    false, {say: pkOnly && !stuck});   // (read as it, or the code's field, takes focus)
  if (on) (code ? document.getElementById("c") : stuck ? says : pkBtn).focus();
}
/* ---------------------------------------------------------------- the install's sign-in provider (#1109)
   Its button, where one is set up (GET /api/login/oidc); with Sign in with OIDC only, the only way in, the password
   and a passkey on its own put away. Pressed: the provider's address from the server (which sets a cookie only this
   browser sends back), then the provider. Back here with ?code=&state= (this page is the redirect URI): taken from the
   address and history at once, and posted same-origin, where the server checks them. Signed in as with a password, or
   its second step (the account's code or passkey), or, for a link started under Settings (OIDC_LINK), back there with
   what happened (OIDC_SAID, account.js) */
const oidcBtn = document.getElementById("oidc"), oidcBox = document.getElementById("oidcBox");
const OIDC_SAID = "sgOidcSaid", OIDC_LINK = "sgOidcLink", OIDC_BACK = "sgOidcBack";
let oidcOnly = false, oidcP = null;
function oidcShow(p) {
  if (!p || !p.label) return;
  if (p.off) {   // (#1167) switched off under Outside connections: no button; with OIDC only (nothing else signs in), why, and how an admin gets back in
    if (p.only && !ticket) {
      for (const id of ["u", "step1"]) document.getElementById(id).hidden = true;
      document.querySelector('label[for="u"]').hidden = btn.hidden = pkBox.hidden = true;
      oidcBox.replaceWith(el("p", {class: "warn", id: "oidcOff", role: "alert", text: p.off}));
    }
    return;
  }
  oidcP = p;
  oidcBtn.textContent = `Sign in with ${p.label}`;
  document.getElementById("oidcNote").textContent = `Logging out of Sanguity doesn't log you out of ${p.label}. On a shared device, log out there too.`;
  oidcBox.hidden = !!ticket;   // (not beside a second step)
  oidcOnly = !!p.only;
  if (oidcOnly && !ticket) {   // nothing else signs in: the button alone
    for (const id of ["u", "step1"]) document.getElementById(id).hidden = true;
    document.querySelector('label[for="u"]').hidden = btn.hidden = pkBox.hidden = document.getElementById("oidcOr").hidden = true;
    oidcBtn.classList.add("primary");
    if (!document.activeElement || document.activeElement === document.body || document.activeElement.id === "u") oidcBtn.focus();
  }
}
oidcBtn.addEventListener("click", async () => {
  oidcBtn.disabled = true; fieldSaid(err, "", null, oidcBox);
  try {
    if (!await settled()) throw new Error("Couldn't reach the server.");
    const r = await api("login/oidc/start", {method: "POST"}), j = await r.json().catch(() => ({}));
    if (!r.ok) throw new Error(j.detail || "Sign-in failed (" + r.status + ").");
    sessionStorage.removeItem(OIDC_LINK);
    location.assign(j.url);
    return;
  } catch (e) { fieldSaid(err, e.message === "Failed to fetch" ? "Couldn't reach the server." : e.message, null, oidcBox); }
  oidcBtn.disabled = false;
  oidcBtn.focus({preventScroll: true});
});
async function oidcBack(p) {
  try { history.replaceState(null, "", location.pathname); } catch (e) {}
  const linking = sessionStorage.getItem(OIDC_LINK) === "1", back = sessionStorage.getItem(OIDC_BACK);
  sessionStorage.removeItem(OIDC_LINK); sessionStorage.removeItem(OIDC_BACK);
  const busy = el("p", {class: "note", id: "oidcBusy", role: "status", text: "Finishing the sign-in…"});
  f.querySelector(".logo").after(busy);
  let r, j = {};
  try {
    if (!await settled()) throw new Error("not reached");   // (a Log out still to finish ends the sign-in before this one)
    r = await api("login/oidc/return", {method: "POST", body: JSON.stringify({code: p.get("code"), state: p.get("state"), error: p.get("error")})});
    j = await r.json().catch(() => ({}));
  } catch (e) { j = {detail: "Couldn't reach the server to finish the sign-in. Start it again."}; }
  busy.remove();
  const said = j.detail || (r && !r.ok ? "The sign-in couldn't be finished (" + r.status + ")." : "");
  if (linking) {   // back to Sign-in and security, where it was started, with what happened
    sessionStorage.setItem(OIDC_SAID, JSON.stringify(r && r.ok ? {text: `Linked${j.name ? ` “${j.name}”` : ""}: you can sign in with it now.`, where: "oidc"}
      : {text: said, bad: true, where: "oidc"}));
    location.replace("settings.html#oidc");
    return;
  }
  if (back && /^(settings|sharing)\.html(?=[?#]|$)/.test(back)) {   // the fresh check at the provider (settings.js confirmIdentity): back where it was asked
    sessionStorage.setItem(OIDC_SAID, JSON.stringify(r && r.ok && j.reauth ? {text: "Confirmed it's you: do it again now."} : {text: said, bad: true}));
    location.replace(back);
    return;
  }
  if (r && r.ok && j.two_factor) {
    document.getElementById("u").value = j.username || "";
    oidcBox.hidden = true;
    codeStep(j.ticket, j.methods);
    return;
  }
  if (r && r.ok) { signedIn(j); return; }
  fieldSaid(err, said, null, oidcBox);
  oidcBtn.focus({preventScroll: true});
}
{
  const p = new URLSearchParams(location.search), back = p.has("state") || p.has("code") || p.has("error");
  api("login/oidc").then(r => r.ok ? r.json() : null).then(oidcShow).catch(() => {});
  if (back) oidcBack(p);
}
/* Use another account (#518): back to the first step, its username and password empty, from the second step */
document.getElementById("other").addEventListener("click", ev => {
  ev.preventDefault();
  codeStep(null);
  if (oidcOnly) { location.replace("login.html"); return; }   // (#1109: the provider's button again, alone)
  if (oidcP) oidcBox.hidden = false;
  for (const id of ["u", "p", "c"]) document.getElementById(id).value = "";
  fieldSaid(err, "", null, pkBox);
  document.getElementById("u").focus();
});
/* (#1501) where a sign-in goes: the page of the app this tab found itself signed out on (pwa.js keeps its address,
   sg-asked), when it's one: at this server, in the app's folder, the records page or another page of the app by its
   name alone (not the sign-in, setup or a share link's page), its address as that page had it and nothing more; else
   the records page. Taken away either way, so it's used once. Another site ("https://…", "//host", a backslash), a
   scheme or a folder is refused; and the last account this tab's pages heard of (sg-asked-who), when it isn't the
   one signing in now: a sign-in the server ended, found by a page's own request, isn't the next person's way to the
   last one's page. Resolves to the address */
async function askedPage() {
  let v = null, was = null;
  try {
    v = sessionStorage.getItem("sg-asked"); was = sessionStorage.getItem("sg-asked-who");
    sessionStorage.removeItem("sg-asked"); sessionStorage.removeItem("sg-asked-who");
  } catch (e) {}
  if (!v || /[\\\s]|^[^?#]*[/:]/.test(v)) return "./";   // (its page's name alone before its query: no folder, host or scheme)
  let u = null;
  try { u = new URL(v, SgOffline.base); } catch (e) { return "./"; }
  const name = u.pathname.slice(SgOffline.base.pathname.length);
  if (u.origin !== location.origin || !u.pathname.startsWith(SgOffline.base.pathname) || !/^([a-z][a-z0-9-]*\.html)?$/.test(name)
      || /^(login|setup|share)\.html$/.test(name)) return "./";
  if (was) {
    const me = await api("me").then(r => r.ok ? r.json() : null).catch(() => null);
    if (!me || !me.user || String(me.user.id) !== was) return "./";
  }
  return u.href;
}
function signedIn(j) {
  SgLogout.signedIn();   // (the other tabs ask whose sign-in it is now, before they show or save anything: pwa.js SgIdle)
  const asked = askedPage();
  // the account's own theme, remembered before the first page draws (theme.js), as signing out took the last one's
  // (#433): asked here, at most half a second, so a dark account's first page doesn't start light (#436)
  const themed = Promise.race([api("settings/user").then(r => r.ok ? r.json() : null).then(s => s && applyTheme(s.theme, s.inRange, s.tone, s.textSize)).catch(() => {}),
    new Promise(r => setTimeout(r, 500))]);
  const next = () => Promise.all([themed, asked]).then(([, to]) => location.replace(j.must_change_pw ? "settings.html#password" : to));
  if (j.recovery_codes_left == null) { next(); return; }
  // a recovery code was used: say what that means before going on, on the page with a Continue (#210: not a pop-up)
  const note = el("p", {id: "recoveryNote"}), go = el("button", {type: "button", class: "btn primary large", id: "recoveryGo", text: "Continue", onclick: next});
  f.replaceChildren(f.querySelector(".logo"), note, go);
  sayIn(note, `Signed in with a recovery code. You have ${j.recovery_codes_left} left, and every other device was signed out. ` +
              "If you lost your phone, set up two-factor sign-in again under Settings → You → Sign-in and security." +
              // (#1558) its notification topic made new with them: the ntfy app is still on the old one
              (j.notify_topic ? " Your notifications go to a new topic too: subscribe to it again under Settings → You → Notifications." : ""));
  go.focus();
}
pkBtn.addEventListener("click", async () => {
  pkBtn.disabled = btn.disabled = true; fieldSaid(err, "", null, pkBox);
  let said = "", again = null;
  try {
    if (!await settled()) throw new Error("Couldn't reach the server.");
    let r = await api("login/passkey/options", {method: "POST", body: JSON.stringify({ticket})});
    let j = await r.json().catch(() => ({}));
    if (r.ok) {
      const rpId = j.options.rpId;
      let credential;
      try { credential = await passkeyGet(j.options); } catch (e) { throw new Error(passkeyProblem(e)); }
      r = await api("login/passkey", {method: "POST", body: JSON.stringify({state: j.state, credential, ticket})});
      j = await r.json().catch(() => ({}));
      if (r.ok) { signedIn(j); return; }
      if (j.code ? j.code === "passkey_unknown" : /isn't registered here/.test(j.detail || "")) passkeySignalUnknown(rpId, credential.id);   // the device may delete it
    }
    said = j.detail || "Sign-in failed (" + r.status + ").";
    if (ticket && (j.code ? j.code === "took_too_long_password" : /too long. Enter your password/.test(j.detail || ""))) { codeStep(null); again = document.getElementById("p"); again.value = ""; }
  } catch (e) { said = e.message === "Failed to fetch" ? "Couldn't reach the server." : e.message; }
  pkBtn.disabled = btn.disabled = false;
  // the second step timed out: back to the password, which takes focus with the reason under it, as Sign in's (#514)
  if (again) { fieldSaid(err, said, again, pkBox); return; }
  // focus back on the button (#509: disabled while it asked, it dropped focus to the page), its reason in sight under it
  pkBtn.focus({preventScroll: true});
  fieldSaid(err, said, null, pkBox);
  pkBtn.scrollIntoView({block: "nearest"});
});
f.addEventListener("submit", async ev => {
  ev.preventDefault();
  // a passkey the only way on (#523): Enter in the username sent the hidden Continue's empty code, refused as too late
  if (ticket && document.getElementById("codeBox").hidden) return;
  const username = document.getElementById("u").value.trim(), password = document.getElementById("p").value;
  btn.disabled = true; fieldSaid(err, "", null, pkBox); pwSent(f);   // hidden as it's sent, so a browser saves it as a password
  let said = "", refused = false;
  try {
    if (!await settled()) throw new Error("not reached");   // said as the server not reached, below
    const r = ticket
      ? await api("login/code", {method: "POST", body: JSON.stringify({ticket, code: document.getElementById("c").value})})
      : await api("login", {method: "POST", body: JSON.stringify({username, password})});
    const j = await r.json().catch(() => ({}));
    if (r.ok && j.two_factor) { codeStep(j.ticket, j.methods); btn.disabled = false; return; }
    if (r.ok) { signedIn(j); return; }
    said = j.detail || "Sign-in failed (" + r.status + ").";
    refused = r.status === 401;   // the password or the code wrong: the reason under it, in sight with it (#505)
    if (ticket && (j.code ? j.code === "took_too_long_password" : /too long/.test(j.detail || ""))) { codeStep(null); document.getElementById("p").value = ""; }
  } catch (e) { said = "Couldn't reach the server."; }
  btn.disabled = false;
  const field = ticket ? document.getElementById("c") : document.getElementById("p");
  field.select();
  fieldSaid(err, said, refused ? field : null, pkBox);
});
