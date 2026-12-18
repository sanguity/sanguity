/* Sanguity · Settings → Install → Accounts and sign-in: Sign-in provider (#1109; General's before #1119). One OpenID Connect provider for the install
   (routes_oidc.py): its issuer, client ID, client secret (never shown back: only whether one is saved, or set by
   OIDC_CLIENT_SECRET in the server's environment), each of which the environment may manage (#1158, opt-in: shown
   locked, util-app.js envRow), the button's name on the sign-in page, the scopes and the acr that
   counts as two factors, kept as typed and marked "not saved" until the group's bar (settings-nav.js) saves them
   (signinSave, after the fresh check, in the card: admin.js fresh) or puts them back (signinDiscard). Beside them, the
   redirect URI to register, Test connection (the provider's discovery document and keys, read again), and Sign in with
   OIDC only, switched at once, offered once this admin's own identity there has signed in. admin.js starts it
   (adminStart: loadSignin). call(), say() and plural() are settings.js's. */
"use strict";   // $, el, setRow, ask, toast and sayIn come from util.js, helpNodes and present from util-app.js

let SIGNIN = null, SIGNIN_REAUTH = null;
const signinReauth = () => SIGNIN_REAUTH || (SIGNIN_REAUTH = el("div", {id: "signinReauth", class: "reauth", hidden: true}));
const SIGNIN_FIELDS = [
  ["issuer", "Issuer", "url", "https://auth.example.com/realms/home",
    "The provider's issuer address, exactly as it shows it (with its last slash, if it has one). https:// only."],
  ["client_id", "Client ID", "text", "sanguity", "The ID the provider gave Sanguity's app (its client)."],
  ["secret", "Client secret", "password", "", ""],
  ["label", "Button's name", "text", "single sign-on", "On the sign-in page: Sign in with this name."],
  ["scopes", "Scopes", "text", "openid email profile", "What's asked for, with spaces between: openid is needed; email and profile give the name shown for a linked identity."],
  ["acr", "acr that counts as two factors", "text", "", "Optional. A sign-in whose ID token has this acr counts as two factors, as one whose amr says mfa, or names " +
    "methods of two factors (pwd and otp, say), does; any other is followed by the account's own code or passkey, where it has one."]];
const signinIn = k => document.getElementById("signin-" + k);
const signinTyped = () => SIGNIN ? SIGNIN_FIELDS.filter(([k]) => { const i = signinIn(k); return i && !i.readOnly && i.value.trim() !== (k === "secret" ? "" : String(SIGNIN.d[k] ?? "")); }) : [];

async function loadSignin(note) {
  const card = $("#signin-provider");
  let d;
  try { d = await call("settings/install/oidc"); }
  catch (e) { card.replaceChildren(el("h2", {text: "Sign-in provider"}), el("p", {class: "msg bad", text: e.message})); return; }
  drawSignin(d, note);
}

function drawSignin(d, note) {
  const card = $("#signin-provider"), locked = d.only;
  SIGNIN = {d};
  const msg = el("span", {class: "msg set-msg"});
  const mark = () => { const n = signinTyped().length; for (const [k] of SIGNIN_FIELDS) signinIn(k)?.closest(".set-row").classList.toggle("set-changed", signinTyped().some(([t]) => t === k));
    cardDirty(card, n); };
  const secretHint = d.secret ? "Saved, encrypted, and never shown again. Type a new one to replace it; left empty, it's kept."
    : "None saved: Sanguity signs in as a public client, with PKCE alone. Type the provider's secret for a confidential one.";
  const rows = SIGNIN_FIELDS.map(([k, label, type, placeholder, hint]) => {
    const id = "signin-" + k;
    // (#1119) what can't be changed here is text, never a field: what the environment manages (#1158: the secret only
    // that it's set), and with OIDC only on, all but the button's name
    if (d.managed?.[k])
      return envRow({key: "oidc." + k, label, env: d.managed[k], help: k !== "secret" ? hint : d.secret_elsewhere   // (#1553)
          ? "It was first sent to another provider, so it isn't sent to this one: python -m server.manage secrets-rebind, on the server, sends it here." : "The provider's secret, for a confidential client. Never shown."},
        d.settings_at, {value: k === "secret" ? (d.secret_elsewhere ? "Set there (not sent to this provider)" : "Set there (never shown here)") : k === "issuer" ? el("code", {text: d[k]}) : d[k] || "None",
          head: ["p", {class: "set-row-name", id: id + "-lbl"}]});
    if (locked && k !== "label")
      return setRow([el("p", {class: "set-row-name", id: id + "-lbl"}, label), el("p", {class: "hint", text: (k === "secret" ? "" : hint + " ") + "Turn off Sign in with OIDC only, below, to change it."})],
        el("p", {}, k === "secret" ? (d.secret ? "Saved (never shown)" : "None: a public client, with PKCE alone") : k === "issuer" ? el("code", {text: d[k]}) : d[k] || "None"),
        {class: "set", "data-key": "oidc." + k});
    const input = el("input", {id, type, spellcheck: "false", autocapitalize: "none", autocomplete: k === "secret" ? "new-password" : "off",
      placeholder: k === "secret" && d.secret ? "Saved" : placeholder, "aria-describedby": id + "-h", oninput: mark});
    input.value = k === "secret" ? "" : d[k] ?? "";
    return setRow([el("label", {for: id}, label, el("span", {class: "tag set-unsaved", text: "not saved"})), el("p", {class: "hint", id: id + "-h", text: k === "secret" ? secretHint : hint})],
      k === "secret" ? pwField(input, {name: "client secret"}).box : input, {class: "set", "data-key": "oidc." + k});   // (Show, as every password field has: #492)
  });
  const testMsg = el("span", {class: "msg", role: "status"});
  const test = el("button", {type: "button", class: "btn", text: "Test connection", onclick: async () => {
    test.disabled = true; sayIn(testMsg, "Asking the provider…");
    try {
      const r = await call("settings/install/oidc/test", "POST");
      sayIn(testMsg, ["Reached it: its discovery document names ", el("code", {text: r.issuer}), `, with ${plural(r.keys, "signing key")} Sanguity can check its ID tokens with.`]);   // (the address in code: it wraps anywhere, at 320 px with 200% text too, #1364)
    } catch (e) { sayIn(testMsg, e.message, true); }
    test.disabled = false;
    SgOutside.load();   // (each contact is listed there)
  }});
  // (#1119) what can't be used yet is said, never a disabled control: Test connection before it's set up, OIDC only
  // before this admin's own identity there has signed in
  const offered = d.configured && (d.only || d.may_go_only) && !d.managed?.only;   // (#1158: OIDC_ONLY's, shown as text)
  const only = offered ? el("input", {type: "checkbox", role: "switch", id: "signinOnly", checked: d.only, "aria-describedby": "signinOnlyH signinOnlyMsg",
    onchange: () => signinOnly(only)}) : null;
  const onlyHint = `Passwords, and passkeys on their own, stop signing in: everyone signs in with ${d.label}, then with their own code or passkey where ` +
    "it asks. " + (offered ? "" : d.configured ? "Offered once your own identity there has signed in: link it under Sign-in and security. " : "Offered once it's set up. ") +
    "If the provider stops working, python -m server.manage oidc-only off turns this back.";
  card.replaceChildren(...present(
    el("div", {class: "set-hd"}, el("h2", {id: "signin-provider-hd", tabindex: -1, text: "Sign-in provider"})),
    // (its first line the hint, the rest behind the heading's ⓘ: one line at 1400 px, as every card's)
    helpNodes("One OpenID Connect provider, to sign in with on the sign-in page.\nLike Authentik, Keycloak, Authelia or Google: " +
      "each person who links their identity there signs in with it. Nobody is contacted until it's set up. Its fields apply with Save; Sign in with OIDC only, at once."),
    msg, signinReauth(), ...rows,
    factRow("Redirect URI", d.from_public_address ? "Register exactly this with the provider, as the app's redirect URI (or callback URL). It's made from the address the app gives out, under Host."
      : "Register exactly this with the provider, as the app's redirect URI (or callback URL). It's this page's address: set a public address under Host so it stays the same.",
      el("p", {}, el("code", {text: d.redirect_uri || "none"}))),
    setRow([el("h3", {class: "sub", text: "Test connection"}), el("p", {class: "hint", text: d.configured
      ? `Reads the provider's discovery document and signing keys, from ${d.hosts.join(", ")}. ${d.linked === 1 ? "1 identity" : `${d.linked} identities`} linked.`
      : "Set the issuer and the client ID, and save them, first."})], d.configured ? el("div", {class: "row"}, test, testMsg) : el("p", {text: "Not set up yet."})),
    setRow([el("p", {class: "set-row-name", id: "signinOnlyL"}, "Sign in with OIDC only"), el("p", {class: "hint", id: "signinOnlyH", text: onlyHint})],
      [only ? el("label", {class: "check switch"}, only, ` Sign in with ${d.label} only`)
        : el("p", {}, d.only ? "On" : "Off", d.managed?.only ? envTag(d.managed.only).map(t => typeof t === "string" ? t : (t.textContent = "Managed by the environment: " + d.managed.only, t)) : null),
       el("p", {class: "msg", id: "signinOnlyMsg", role: "status"})])));
  if (note) sayIn(msg, note, false, {say: false});
  mark();
}

/* the bar's Save: what's typed, after the fresh check */
async function signinSave(msg, had) {
  const typed = signinTyped();
  if (!typed.length) return;
  const body = Object.fromEntries(typed.map(([k]) => [k, signinIn(k).value.trim()]));
  try { await fresh(() => call("settings/install/oidc", "PUT", body), signinReauth(), "save the sign-in provider"); }
  catch (e) { if (!e.superseded) sayIn(msg, `The sign-in provider isn't saved: ${e.message}`, true); return; }
  await loadSignin("Saved the sign-in provider.");
  if (had) $("#signin-provider-hd").focus();
  toast("Saved the sign-in provider.");
  ME.sign_in_provider = SIGNIN.d.configured ? {label: SIGNIN.d.label, only: SIGNIN.d.only} : null;
  if (typeof loadOidc === "function") loadOidc();   // (You → Sign-in and security's card, account.js)
}
function signinDiscard() {
  if (!SIGNIN) return;
  drawSignin(SIGNIN.d, "Changes discarded: back as saved.");
  $("#signin-provider-hd").focus();
}
/* Sign in with OIDC only: switched at once, after the fresh check; turning it on is asked first */
async function signinOnly(box) {
  const on = box.checked, m = $("#signinOnlyMsg");
  if (on && !await ask({title: `Sign in with ${SIGNIN.d.label} only?`, danger: true, action: "Turn it on", message: [
      "Passwords, and passkeys on their own, stop signing in for every account. Someone whose identity there isn't linked can't sign in until it is.",
      "If the provider stops working, python -m server.manage oidc-only off, on the server, turns this back."]})) { box.checked = false; return; }
  try { await fresh(() => call("settings/install/oidc", "PUT", {only: on}), signinReauth(),
    on ? `turn on Sign in with ${SIGNIN.d.label} only` : `turn off Sign in with ${SIGNIN.d.label} only`); }
  catch (e) { box.checked = !on; if (!e.superseded) sayIn(m, e.message, true); return; }
  await loadSignin();
  $("#signinOnly").focus();
  sayIn($("#signinOnlyMsg"), on ? `Only ${SIGNIN.d.label} signs in now.` : "Passwords and passkeys sign in again.");
}
