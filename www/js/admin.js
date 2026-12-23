/* Sanguity · Settings → Install (#991; the Admin page before, #167): what only admins do, for the whole server, as
   groups of Settings' sidebar (settings-nav.js, which starts this: adminStart): General (#998, its sections their own
   scripts), Accounts and sign-in (People; Sign-in rules, gen-security.js, #1001; Sign-in provider, gen-signin.js:
   General's before #1119), Backups (admin-backups.js, #200; its folder and key, gen-backups.js), Logs and activity
   (Logging, gen-backups.js; Install activity, activity.js), Connected sources (experimental: the switch,
   gen-security.js; Set up a source and the sync defaults, the Provider directory, both admin-sources.js; #1153),
   Outside connections (outside.js) and About (gen-about.js), with the admins' notices over each. Someone who isn't an admin
   isn't shown them (settings-nav.js says why where an address names one), and the server refuses them their routes.
   Admins need a second factor of their own once the server has more than one account: until then each part says
   so. call(), say(), when(), plural() and ME are settings.js's. */
"use strict";   // $, el and api come from util.js

/* ---------------------------------------------------------------- notices: failed sign-ins, sources that stopped */
async function loadNotice() {
  const all = await call("security/notice"), n = all.notice, box = $("#secNotice");
  syncNotice(all.sync || []);
  codeNotice(all.codes_stopped || []);
  box.hidden = !n;
  if (!n) return;
  const list = (rows, key) => rows.map(r => `${r[key]} (${r.failures})`).join(", ");
  const msg = el("span", {class: "msg"});   // a Dismiss that didn't work says so here (#210: not in a pop-up)
  box.replaceChildren(
    el("b", {text: `${n.total} failed sign-in${n.total === 1 ? "" : "s"} since ${when(n.since)}`}), " (last at ", when(n.last), "). ",
    // #931: a wrong password or code from a device already signed in to the account (the fresh check, a password change...)
    n.checks ? `${n.checks === n.total ? "All" : n.checks.toLocaleString("en-US")} of them ${n.checks === 1 && n.total !== 1 ? "was" : "were"} a wrong password or code ` +
      "from a device already signed in to the account: someone there may be guessing it. Resetting its password signs it out everywhere. " : "",
    n.addresses.length ? `From: ${list(n.addresses, "ip")}. ` : "",
    n.accounts.length ? `Accounts tried: ${list(n.accounts, "username")}. ` : "",
    "Throttling slows guessing down; if you don't recognise this, check that the accounts tried have strong passwords " +
    "or two-factor sign-in, and look at the app's log (docker compose logs app) for details. ",
    el("button", {class: "btn small", type: "button", text: "Dismiss", onclick: async () => {
      cancelReauth();
      try { await call("security/notice/dismiss", "POST"); box.hidden = true; } catch (e) { sayIn(msg, e.message, true); } }}),
    msg);
}

/* accounts whose authenticator codes stopped after 100 wrong ones since the last right one (#928): while it lasts */
function codeNotice(rows) {
  const box = $("#codeNotice");
  box.hidden = !rows.length;
  if (!rows.length) return;
  box.replaceChildren(el("b", {text: "Sign-in with an authenticator code is stopped for " +
    rows.map(r => r.username + (r.since ? ` (since ${when(r.since)})` : "")).join(", ") + ". "}),
    "Too many wrong codes were entered since the last right one, so someone may know the password. If the person " +
    "didn't make them, reset their password and their two-factor sign-in under Accounts and sign-in. A recovery code or a passkey " +
    "still signs them in; a recovery code lets codes work again.");
}

/* connected sources that stopped syncing, across the install (#102): counts per source, no profiles named */
let SYNC_ROWS = [];   // the sources needing attention, as last read: shown again when connected sources are (csShown)
function syncNotice(rows) {
  const box = $("#syncNotice");
  SYNC_ROWS = rows;
  box.hidden = !rows.length || !sgConnected(ME);   // (#1153) off, nothing of theirs: the group shows the switch alone
  if (box.hidden) return;
  const part = r => [r.access && `${r.access} with access ended`, r.failing && `${r.failing} failing`,
    r.stale && `${r.stale} not synced lately`].filter(Boolean).join(", ");
  box.replaceChildren(el("b", {text: "Connected sources need attention: "}),
    rows.map(r => `${r.source} (${part(r)})`).join("; ") + ". ",
    "Each profile's owners and editors see it on the profile's page and can sign in again or sync from ",
    el("a", {href: "sources.html#portals", text: "Sources → Portals and health plans"}), ".");
}

/* ---------------------------------------------------------------- accounts (admin) */
/* admins need a second factor of their own once the server has more than one account: until then, say so (the
   server refuses the rest of this page until then too), once in each group: on its first card, with the way there, the
   others hidden (Accounts' first is People, which says it itself, #adminTf) */
function adminGate() {
  cancelReauth();
  $("#adminTf").hidden = false; $("#adminTools").hidden = $("#userDanger").hidden = true; $("#users").hidden = false;
  $("#secNotice").hidden = $("#codeNotice").hidden = $("#syncNotice").hidden = $("#backupNotice").hidden = true;
  // (#1153) connected sources' parts only while they're on (a group's csHas): off, their group holds the switch alone
  const off = sgConnected(ME) ? [] : SG_PAGES.settings.groups.flatMap(g => g.cs ? g.has : g.csHas || []);   // (#1442) a cs group's all
  for (const id of ["gen-instance", "gen-host", "gen-sharing", "signin-rules", "signin-provider", "gen-phone", "gen-notify", "gen-uploads", "gen-ocr", "gen-demo", "backups", "offsite", "bk-files",
                    "logging", "installLog", "cs-switch", "admin", "sec-sync", "directory", "install-about"]) if (!off.includes(id)) {
    gateCard($("#" + id));
    $("#" + id).hidden = SG_PAGES.settings.groups.find(g => g.has.includes(id))?.has[0] !== id;
  }
}
function gateCard(card) {
  if (card.querySelector(".adm-gate")) return;
  const title = card.querySelector("h2")?.textContent;   // the card's title, wherever it sits in the card
  for (const c of card.children) c.hidden = true;
  card.append(...(title ? [el("h2", {text: title})] : []), el("div", {class: "adm-gate"},
    el("p", {class: "warn", text: "First turn on two-factor sign-in (the authenticator app) or add a passkey for your own account."}),
    el("a", {class: "btn", href: "#security", text: "Go to Sign-in and security"})));
}
/* (#1583) only one "Confirm it's you" check may wait at a time: starting another action or switching Settings groups
   cancels and closes any pending one so typing a password later can never complete an earlier action */
let REAUTH = null, REAUTH_SEQ = 0;
const supersededReauth = () => Object.assign(new Error("Not done: another action was started."), {why: "another action was started.", superseded: true});
function cancelReauth() {
  REAUTH_SEQ++;
  const cur = REAUTH;
  REAUTH = null;
  if (cur) cur.cancel();
}
/* resetting a password, turning off someone's 2FA, making an admin, and (#590) giving a profile an owner, disabling
   its only owner or handing its profiles over needs a fresh check (the password, a code or a
   passkey within a few minutes): when the server asks, ask the person, naming what it's for (#1583), then try again.
   box: where to ask (Backups has its own, #200); what: the action ("reset alex's password") */
async function fresh(action, box = $("#reauth"), what = "") {
  cancelReauth();
  const mine = REAUTH_SEQ;
  try { return await action(); }
  catch (e) { if (e.detail !== "reauth_required") throw e; }
  if (mine !== REAUTH_SEQ) throw supersededReauth();
  await confirmIdentity(box, what, mine);
  if (mine !== REAUTH_SEQ) throw supersededReauth();
  return action();
}
/* (#998) an install setting's change the server asks to be confirmed first, one rule for all (routes_settings.py
   _confirmed: 409 {confirm: {count, message, type, title, action}}; the days of activity kept, a shorter sign-in, the
   public addresses): asked in the app's dialog, what it says to type typed in, then sent again with it; asked again,
   saying so, if that isn't it (or a count has grown since). send(typed) sends the change with what's typed; typed:
   one the page asked for itself (Host's box). Gives back what send does, or null when the answer was no */
async function confirmed(send, typed) {
  for (let again = false; ; again = true) {
    try { return await send(typed); }
    catch (e) {
      const c = e.status === 409 && e.detail?.confirm;
      if (!c) throw e;
      const field = el("input", {autocomplete: "off", autocapitalize: "none", spellcheck: "false", required: true,
        ...(/^\d+$/.test(c.type) ? {inputmode: "numeric"} : {})});
      if (!await ask({title: c.title, danger: true, field, action: c.action,
          message: [again ? "That isn't it: type it as it's shown." : null, c.message, el("label", {}, `Type ${c.type} to confirm`, field)]})) return null;
      typed = field.value;
    }
  }
}
/* its Use a passkey only where one can work (#528: at an IP address, or with none made here, it could only say so once
   pressed): a browser that has them, at a name with HTTPS (util.js passkeysWork), and a passkey of yours made here; a
   code asked for only from someone with an authenticator app (#532: an admin whose second factor is a passkey has none).
   what: the action being confirmed (#1583), shown in bold and announced; seq: fresh()'s turn token */
async function confirmIdentity(box = $("#reauth"), what = "", seq = null) {
  if (seq === null) { cancelReauth(); seq = REAUTH_SEQ; }
  const [pk, app] = await Promise.all([passkeysWork() && call("me/passkeys?origin=" + encodeURIComponent(location.origin))
    .then(st => !st.problem && st.passkeys.some(k => k.here), () => false), call("me/2fa").then(st => st.on, () => true)]);
  if (seq !== REAUTH_SEQ) throw supersededReauth();
  // (#1109's review) with Sign in with OIDC only on, no password: a code, a passkey, or signing in again at the provider
  const only = ME.sign_in_provider?.only ? ME.sign_in_provider.label : null;
  const ways = [!only && "your password", app && "a code from your authenticator app", pk && "a passkey", only && `signing in again with ${only}`].filter(Boolean);
  return new Promise((resolve, reject) => {
    if (seq !== REAUTH_SEQ) return reject(supersededReauth());
    let settled = false;
    const lead = what ? `Confirm it's you to ${what}. ` : "Confirm it's you. ";
    const tid = "reauthTitle" + seq, pid = "reauthDesc" + seq;
    const msg = el("span", {class: "msg", role: "status"});
    const secret = only ? el("input", {inputmode: "numeric", autocomplete: "one-time-code", placeholder: "Code", "aria-label": "Code from your authenticator app", "aria-describedby": pid, required: true})
      : el("input", {type: "password", autocomplete: "current-password", placeholder: app ? "Password or code" : "Password",
        "aria-label": app ? "Your password, or a code from your authenticator app" : "Your password", "aria-describedby": pid, required: true});
    const viaProvider = async () => {   // to the provider and back (login.js), here again with it said; then do it again
      try {
        const r = await call("me/reauth/oidc/start", "POST");
        if (settled) return;
        sessionStorage.setItem("sgOidcBack", location.pathname.split("/").pop() + location.search + location.hash);
        location.assign(r.url);
      } catch (e) { if (!settled) failed(e); }
    };
    const done = (ok, err = null) => {
      if (settled) return;
      settled = true;
      sayIn(msg, "");
      if (REAUTH?.seq === seq) REAUTH = null;
      box.hidden = true;
      box.removeAttribute("role");
      box.removeAttribute("aria-labelledby");
      box.replaceChildren();
      announce.unsay(lead.trim());   // (its why, for a line saying "Not saved" itself: #536)
      if (ok && seq === REAUTH_SEQ) resolve();
      else reject(err || (ok ? supersededReauth() : Object.assign(new Error("Not done: you didn't confirm it's you."), {why: "you didn't confirm it's you."})));
    };
    REAUTH = {seq, cancel: () => done(false, supersededReauth())};
    const failed = e => sayIn(msg, e.message, true);
    const viaPasskey = async () => {
      try {
        const o = await call("me/reauth/passkey/options", "POST");
        if (settled) return;
        let credential;
        try { credential = await passkeyGet(o.options); } catch (e) { throw new Error(passkeyProblem(e)); }
        if (settled) return;
        await call("me/reauth/passkey", "POST", {state: o.state, credential});
        done(true);
      } catch (e) { if (!settled) failed(e); }
    };
    box.setAttribute("role", "group");
    box.setAttribute("aria-labelledby", tid);
    box.replaceChildren(
      el("p", {id: pid}, el("b", {id: tid, text: lead}), `This needs ${ways.slice(0, -1).join(", ")}${ways.length > 1 ? " or " : ""}${ways.at(-1)} ` +
        `(it then isn't asked again for ${ME.reauth_minutes} minutes).`),
      el("form", {class: "row", onsubmit: async ev => { ev.preventDefault();
        pwSent(ev.target);
        sayIn(msg, "");   // (#1744: the last try's refusal, not left said beside what follows)
        try { await call("me/reauth", "POST", {secret: secret.value}); done(true); } catch (e) { if (!settled) failed(e); } }},
        ...(!only ? [pwField(secret, {name: app ? "password or code" : "password"}).box, el("button", {class: "btn primary small", type: "submit", text: "Confirm"})]
          : app ? [secret, el("button", {class: "btn primary small", type: "submit", text: "Confirm"})] : []),
        pk ? el("button", {class: "btn small", type: "button", text: "Use a passkey", onclick: viaPasskey}) : null,
        only ? el("button", {class: "btn small", type: "button", text: `Sign in again with ${only}`, onclick: viaProvider}) : null,
        el("button", {class: "btn small", type: "button", text: "Cancel", onclick: () => done(false)})),
      msg);
    box.hidden = false;
    announce(lead.trim());
    box.scrollIntoView({block: "nearest"});
    (secret.isConnected ? secret : box.querySelector("button")).focus();
  });
}
/* a one-time password (#499): shown once, so where it's seen, with focus on its Copy, in view: under Create an account,
   over the list (for a reset from a row's ⋯ too: #userMsg, where it was, is under the list); under the note asking for
   a second factor, once Admin waits for one. It stays until the next one, or until its account (id) is removed,
   disabled or renamed (#502: loadUsers) */
const TEMP = el("div", {id: "userTemp", class: "temp-pw", role: "group", "aria-labelledby": "userTempName"});
function showTemp(username, pw, days, id) {
  Object.assign(TEMP.dataset, {user: id, name: username});
  const code = el("code", {text: pw}), copy = copyBtn(pw, {what: "the one-time password", sel: code});
  const how = `Give it to them privately: it isn't shown again, and stops working if it isn't used within ${days || 7} days.`;
  TEMP.replaceChildren(el("div", {class: "copy-val"}, el("span", {class: "copy-val-name", id: "userTempName", text: `One-time password for ${username}`}),
    el("div", {class: "copy-val-row"}, code, copy)), el("p", {class: "hint", text: how}));
  ($("#adminTools").hidden ? $("#adminTf") : $("#userNewRow")).after(TEMP);
  sayIn($("#userMsg"), ""); sayIn($("#userNewMsg"), "");   // (an earlier "Not done" there no longer so)
  announce(`One-time password for ${username}: ${pw}. ${how}`);
  copy.focus({preventScroll: true});
  TEMP.scrollIntoView({block: "nearest"});
}
/* the accounts (#287): a row each, its name with badges (admin, two-factor, disabled; "(you)" on your own), where it's
   signed in, and a ⋯ menu of what can be done to it (util-app.js rowMenu, as Settings' rows). Your own row has none: none
   of those can be done to your own account here. Removing one is the danger zone's, under the list. On a phone each row
   is a little card, each value under its column's name (util-app.js labelCells, #320). */
const devices = n => n ? plural(n, "device") : "no device";
/* the only account, an admin's with no second factor: said by Create account that a second one makes it needed here
   (adminGate); solo: whether it's the only one (once known, the account's second factor may change: account.js adminAgain) */
let SOLO = false;
function userSolo(solo = SOLO) {
  SOLO = solo;
  $("#userSolo").hidden = !solo || !!ME.user.two_factor;
}
/* mine: the account whose ⋯ focus goes back to once drawn again (a change from its row, #493: remembered before it's
   asked or checked, by which time focus has moved on); by default the row focus is in now */
async function loadUsers(mine = document.activeElement?.closest?.("#userList tr[data-user]")?.dataset.user) {
  // the profiles without an owner too, drawn before what's said and focused under them (#515: drawn after, the zone's
  // reply went out of sight); they're drawn again only where they changed
  const [list] = await Promise.all([call("users"), loadOwnerless()]);
  const t = TEMP.isConnected && list.find(u => String(u.id) === TEMP.dataset.user);
  if (TEMP.isConnected && (!t || t.disabled || t.username !== TEMP.dataset.name)) TEMP.remove();   // its password no use now (#502)
  userSolo(list.length < 2);
  $("#userList").replaceChildren(el("table", {class: "tbl users"},
    el("thead", {}, el("tr", {}, ...["Account", "Signed in on", ""].map(thOf))),
    el("tbody", {}, ...list.map(u => {
      const self = u.id === ME.user.id;
      return el("tr", {"data-user": u.id},
        el("td", {class: "who"}, el("b", {text: u.username}), self ? el("span", {class: "muted", text: " (you)"}) : null,
          u.is_admin ? el("span", {class: "tag", text: "admin"}) : null,
          u.two_factor ? el("span", {class: "tag", text: "two-factor"}) : null,
          ME.sign_in_provider && u.oidc.some(i => i.current) ? el("span", {class: "tag", text: ME.sign_in_provider.label}) : null,   // (#1109)
          u.codes_stopped ? el("span", {class: "tag off", text: "codes stopped"}) : null,   // (#928)
          u.disabled ? el("span", {class: "tag off", text: "disabled"}) : null,
          !u.disabled && u.must_change_pw ? el("span", {class: "muted new-pw", text: "Hasn't chosen a password yet"}) : null),
        el("td", {text: devices(u.sessions)}),
        el("td", {class: "acts"}, self ? null : userMenu(u)));
    }))));
  accountsZone(list.filter(u => u.id !== ME.user.id));
  // a change from a row's menu redraws the list: focus back on that row's ⋯
  if (mine) rowBack(mine);
}
/* focus back on an account's ⋯ (#287), unless it's somewhere else that's still there (the zone's box, the reauth form),
   and the row in view (#499: the check, over the list, had scrolled it away) */
const rowBack = id => {
  const a = document.activeElement, b = $(`#userList tr[data-user="${id}"] .set-more-btn`);
  if (b && (!a || a === document.body || !a.isConnected)) { b.focus({preventScroll: true}); b.scrollIntoView({block: "nearest"}); }
};
/* a row's ⋯: each change but Enable is asked first (#249), before any fresh check, so Cancel sends nothing */
function userMenu(u) {
  const n = u.username;
  return rowMenu(`Manage ${n}`, [
    u.is_admin
      ? {text: "Remove admin…", run: () => changeUser(u, {is_admin: false}, {title: `Remove ${possessive(n)} admin role?`,
          message: "They keep their account and the profiles shared with them, but can't use Settings → Install any more.", action: "Remove admin"},
          `${n} isn't an admin any more.`, `remove ${possessive(n)} admin role`)}
      : u.disabled ? false   // (#1078: enabled first; a disabled account can't sign in to be one)
      : {text: "Make admin…", run: () => changeUser(u, {is_admin: true}, {title: `Make ${n} an admin?`, message: [
          "Admins look after every account on this server: they can add, disable and remove accounts, reset passwords and " +
          "turn off two-factor sign-in, and look after backups and sources.",
          "They don't see a profile's records unless it's shared with them. They'll need two-factor sign-in of their own to use Settings → Install."],
          action: "Make admin", danger: true}, `${n} is an admin now.`, `make ${n} an admin`)},
    {text: "Reset password…", run: () => ME.sign_in_provider?.only   // (#1109: no password signs in; the server says so too)
      ? rowSay(u.id, `Passwords are off while Sign in with ${ME.sign_in_provider.label} only is on: ${n} signs in there. Link their identity ` +
          "from this menu, or turn OIDC only off first, under Accounts and sign-in, Sign-in provider.", true)
      : changeUser(u, {reset_password: true}, {title: `Reset ${possessive(n)} password?`, message: [
      "Their password stops working at once, and they're signed out everywhere.",
      "You'll get a one-time password to give them; they choose a new one when they first sign in with it." +
      (u.two_factor ? " Their two-factor sign-in stays on." : "")], action: "Reset password", danger: true},
      r => showTemp(n, r.temporary_password, r.temporary_days, u.id), `reset ${possessive(n)} password`)},
    u.two_factor ? {text: "Turn off two-factor sign-in…", run: () => changeUser(u, {disable_2fa: true}, {title: `Turn off two-factor sign-in for ${n}?`,
      message: [tfOffSays(u), "They'll be signed out everywhere."], action: "Turn off", danger: true},
      `Turned off two-factor sign-in for ${n}: ${tfOffGone(u)} removed.`, `turn off two-factor sign-in for ${n}`)} : false,
    u.disabled
      ? {text: "Enable", run: () => changeUser(u, {disabled: false}, null, `Enabled ${n}: they can sign in again.`, `enable ${n}`)}
      : {text: "Disable…", run: () => changeUser(u, {disabled: true}, {title: `Disable ${n}?`, message: [
          "They're signed out everywhere and can't sign in until an admin enables the account again.",
          "Their profiles and records stay as they are."], action: "Disable", danger: true},
          `Disabled ${n}: they're signed out everywhere.`, `disable ${n}`)},
    ...oidcItems(u),
    null,
    {text: "Remove account…", danger: true, run: () => { cancelReauth(); $("#rmUser").value = u.id; USERZONE.show(n); }}].filter(e => e !== false), "user", "user-more");
}
/* (#1109) an account's identities at the install's sign-in provider: one linked by its subject (the provider's ID for
   the person, its ID tokens' sub), each unlinked (an earlier provider's too, #1588), which signs the account out
   everywhere; after the fresh check */
function oidcItems(u) {
  const p = ME.sign_in_provider, n = u.username;
  return [...(!p || u.oidc.some(i => i.current) ? [] : [{text: `Link a ${p.label} identity…`, run: async () => {
      cancelReauth();
      const field = el("input", {autocomplete: "off", autocapitalize: "none", spellcheck: "false", required: true});
      if (!await ask({title: `Link a ${p.label} identity to ${n}?`, action: "Link", field, message: [
          `${n} can then sign in with ${p.label}. Its subject is the provider's ID for the person (the sub of its ID tokens), shown on their page there.`,
          "It can't be checked until it's first used: the name the provider gives it shows here then, and " + n + " is told it was linked for them.",
          el("label", {}, "Subject", field)]})) return;
      changeUser(u, () => call(`users/${u.id}/oidc`, "POST", {subject: field.value}), null, `Linked ${field.value.trim()} to ${n}.`,
        `link a ${p.label} identity to ${n}`);
    }}]),
    // (#1588) every identity, an earlier provider's too, marked: it would sign in again were that provider set back
    ...u.oidc.map(i => ({text: `Unlink ${i.name || i.subject}${i.current ? "" : " (earlier provider)"}…`, run: () => changeUser(u, () => call(`users/${u.id}/oidc/${i.id}`, "DELETE"),
      {title: `Unlink “${i.name || i.subject}” from ${n}?`, message: [...i.current ? [] : ["It was linked at an earlier sign-in provider, and would sign in again were that provider set back."],
        `${n} no longer signs in with it, and is signed out everywhere.`],
       action: "Unlink", danger: true}, `Unlinked it from ${n}: they're signed out everywhere.`,
       `unlink “${i.name || i.subject}” from ${n}`)}))];
}
/* what turning off someone's two-factor sign-in removes (#536: a passkey-only account was told of a phone and recovery
   codes it never had, and not that its passkeys go): the server takes the authenticator app, its codes and every passkey */
function tfOffSays(u) {
  const k = u.passkeys, keys = k > 1 ? `their ${k} passkeys` : "their passkey", any = k > 1 ? "any of them" : "it";
  if (!u.authenticator_app) return `It removes ${keys}. Do this only if they can't use ${any} any more.`;
  return `It removes their authenticator app${k ? `, its recovery codes and ${keys}` : " and its recovery codes"}. Do this only if they lost both ` +
    `their phone and their recovery codes${k ? `, and can't use ${k > 1 ? "any of their passkeys" : "their passkey"}` : ""}.`;
}
/* and, once done, what went (#541) */
const tfOffGone = u => u.authenticator_app ? `the authenticator app${u.passkeys ? `, its recovery codes and ${plural(u.passkeys, "passkey")}` : " and its recovery codes"}`
  : plural(u.passkeys, "passkey");
/* what the last action under Accounts said in a row, or where one was, in the accounts' list or the ownerless one's,
   gone as the next starts (#532: “No such account.” stayed through a Make owner, and “No such profile.” where the
   ownerless list was until it changed) */
const accQuiet = () => { cancelReauth(); for (const m of document.querySelectorAll("#userList .row-msg, #ownerless .row-msg")) m.remove(); say("#userMsg", ""); };
/* a row's action's reply (#502: it was under the list, out of sight): said in its row, under the account's name, until
   the next action starts (id null: just that) */
function rowSay(id, text, bad = false) {
  accQuiet();
  const tr = id != null && $(`#userList tr[data-user="${id}"]`);
  if (!tr) return text && say("#userMsg", text, bad);
  const m = el("p", {class: "msg row-msg"});
  tr.querySelector("td.who").append(m);
  sayIn(m, text, bad);
  rowBack(id);   // focus on its ⋯ if it was lost, and the row in view where it fits
  tr.scrollIntoView({block: "nearest"});
}
/* done: what follows (a reset's password shown), or the words saying it worked, in its row (#541: it said nothing) */
async function changeUser(u, body, sure, done, what = "") {
  rowSay(null);
  if (sure && !await ask(sure)) return;
  try {
    let r;
    try { r = await fresh(typeof body === "function" ? body : () => call("users/" + u.id, "PATCH", body), $("#reauth"), what); }   // (a function: its own call, #1109)
    catch (e) {   // disabling the only owner of a profile: the server says which, and it's asked once more
      if (!(e.detail && e.detail.sole_owner_of)) throw e;
      if (!await ask({title: `Disable ${u.username} anyway?`, message: e.message, action: "Disable anyway", danger: true})) throw new Error("Not disabled.");
      r = await fresh(() => call("users/" + u.id, "PATCH", {...body, force: true}), $("#reauth"), what);   // (#590: the fresh check too)
    }
    await loadUsers(u.id);
    typeof done === "function" ? done(r) : rowSay(u.id, done);   // (a reset's password then shown, focus on it: #499)
  } catch (e) {
    if (e.superseded) return;
    if (e.status !== 404) return rowSay(u.id, e.message, true);   // (the check's Cancel: its form went with it)
    // removed meanwhile (#528: its row stayed, and the zone offered it): drawn away, why said where it was (util.js)
    const rows = () => [...$("#userList tbody").rows], at = rows().findIndex(r => r.dataset.user === String(u.id));
    await loadUsers();
    goneSay(rows(), Math.max(at, 0), e.message, ".set-more-btn", $("#users h2"), $("#userList"));
  }
}
/* profiles nobody can manage (every owner disabled or removed): an admin names a new owner; never shows records. Drawn
   again only when the list changed, and then a profile's row only if it did (#515: each account's action emptied every
   name typed or picked here, and what Make owner said): OWNERLESS has each row drawn, by profile id, with what from */
let OWNERLESS = new Map();
async function loadOwnerless() {
  const list = await call("ownerless"), box = $("#ownerless"), drawn = JSON.stringify(list);
  if (box.dataset.drawn === drawn) return;
  box.dataset.drawn = drawn;
  const had = OWNERLESS, a = document.activeElement;
  OWNERLESS = new Map(list.map(p => { const k = JSON.stringify(p), o = had.get(p.id); return [p.id, o && o[0] === k ? o : [k, ownerlessRow(p)]]; }));
  if (!list.length) { box.replaceChildren(); return; }
  box.replaceChildren(el("div", {class: "ownerless"},
    el("p", {}, el("b", {text: "Profiles without an owner. "}), "Every owner of these was disabled or removed, so nobody can ",
      "share or rename them. Give each an owner who should look after it. Whoever you choose can see its records."),
    ...[...OWNERLESS.values()].map(([, row]) => row)));
  if (a && a.isConnected && a !== document.activeElement) a.focus({preventScroll: true});   // (a row kept: moved, it lost focus)
}
const ownRows = () => [...$("#ownerless").querySelectorAll(".ownerless > .row")];
/* a profile's row: who's in it, a new owner picked or typed, and Make owner */
function ownerlessRow(p) {
  const active = p.members.filter(m => !m.disabled);
  const pick = el("select", {"aria-label": `New owner of ${p.name}`},
    ...active.map(m => el("option", {value: m.username, text: `${m.username} (now ${m.role})`})),
    el("option", {value: "", text: "Another account…"}));
  const other = el("input", {placeholder: "username", autocapitalize: "none", spellcheck: "false", "aria-label": "Another account", hidden: active.length > 0});
  pick.onchange = () => { other.hidden = pick.value !== ""; if (!other.hidden) other.focus(); };
  const go = el("button", {class: "btn small", type: "button", text: "Make owner", onclick: async () => {
    cancelReauth();
    const who = (pick.value || other.value).trim();
    if (!who) return;
    if (who.toLowerCase() === ME.user.username.toLowerCase() &&
        !await ask({title: `Own ${p.name} yourself?`, message: `This gives you access to the records in ${p.name}.`, action: "Make me owner"})) return;
    const row = go.closest(".row"), at = ownRows().indexOf(row);
    ownSay(null);
    try { await fresh(() => call(`ownerless/${p.id}/owner`, "POST", {username: who}), $("#reauth"), `make ${who} the owner of ${p.name}`); await loadOwnerless(); }   // (#590: the fresh check)
    catch (e) {
      if (e.superseded) return;
      // the profile deleted, or given an owner, meanwhile (#528: its row stayed): drawn away, why said where it was
      if (e.status === 404 || e.status === 409) { await loadOwnerless(); if (!OWNERLESS.has(p.id)) return goneSay(ownRows(), at, e.message, "button", null, $("#ownerless")); }   // (none left: focus on what's said, #532)
      return ownSay(row, e.message, true);   // under its row, focus still on its Make owner (#510)
    }
    // its row gone (#502: focus fell to the page): on the next profile's Make owner, else the one before's, what it
    // said where its row was (#510: it was under the accounts list, out of sight); the last one gone, where the list
    // was, with focus on it (#506: focus went to the card's heading, the message out of sight under the accounts)
    const rows = ownRows(), done = `${who} now owns ${p.name}.`;
    if (rows.length) { focusNear(rows, at, "button"); return rows[at] ? ownSay(rows[at], done, false, true) : ownSay(rows[at - 1], done); }
    const m = el("p", {class: "msg", tabindex: "-1", text: done + " Every profile has an owner now."});
    $("#ownerless").replaceChildren(m);
    m.focus({preventScroll: true}); m.scrollIntoView({block: "nearest"});
  }});
  other.onkeydown = ev => { if (ev.key === "Enter" && !ev.isComposing) { ev.preventDefault(); go.click(); } };   // as Make owner (#524)
  return el("div", {class: "row"}, el("b", {text: p.name}),
    el("span", {class: "muted", text: p.members.length ? p.members.map(m => `${m.username} (${m.role}${m.disabled ? ", disabled" : ""})`).join(", ") : "no members"}),
    pick, other, go);
}
/* Make owner's reply (#510), as a row's action's is (rowSay): under its row, or, its row gone, before the next one,
   in view with the Make owner focus is on, until the next Make owner (row null: just that) */
function ownSay(row, text, bad = false, before = false) {
  accQuiet();
  if (!row) return;
  const m = el("p", {class: "msg row-msg"});
  row[before ? "before" : "after"](m);
  sayIn(m, text, bad);
  m.scrollIntoView({block: "nearest"});
}

/* removing an account for good (#287): the danger zone under the list (util-app.js dangerZone, as deleting a profile), the
   account picked there or by its row's "Remove account…", its username typed before it goes (the server checks it
   again). If they alone own profiles, who takes those over is asked then. others: every account but your own */
let USERZONE, USERS = new Map();
function accountsZone(others) {
  USERS = new Map(others.map(u => [String(u.id), u]));
  if (!USERZONE) {
    const pick = el("select", {id: "rmUser"});
    USERZONE = dangerZone({title: "Remove an account", hint: "For good: they lose access to every profile. It can't be undone.",
      pick: el("label", {class: "dz-name"}, "Account to remove", pick),
      says: () => ["They're signed out everywhere and lose access to every profile shared with them.",
                   "Their past activity stays in the logs, marked as removed. Their profiles' records stay."],
      action: "Remove the account", run: typed => removeAccount(USERS.get(pick.value), typed)});
    pick.onchange = () => { cancelReauth(); const u = USERS.get(pick.value); u ? USERZONE.show(u.username, {focus: false}) : USERZONE.hide(); };
    $("#userDanger").replaceChildren(USERZONE.node);
  }
  const pick = $("#rmUser"), was = pick.value;
  pick.replaceChildren(el("option", {value: "", text: "Choose an account…"}), ...others.map(u => el("option", {value: u.id, text: u.username})));
  pick.value = USERS.has(was) ? was : "";
  if (!pick.value) USERZONE.hide();
  USERZONE.node.hidden = !others.length;   // yours alone: nothing to remove here
}
/* an account gone from the zone: said on its line, focus on its picker (the box it was typed in went with it), both in
   view once the list over them is drawn (#515: under a phone's tabs); with no other account left, the zone hidden, on
   Accounts' line and the page's heading (#493) */
function zoneSay(text, bad = false) {
  if (USERZONE.node.hidden) { say("#userMsg", text, bad); focusNear([], 0, null, $("#users h2")); }
  else { sayIn(USERZONE.msg, text, bad); $("#rmUser").focus({preventScroll: true}); USERZONE.node.scrollIntoView({block: "nearest"}); }
}
async function removeAccount(u, typed) {
  accQuiet();
  let body = {confirm_name: typed};
  for (;;) {
    try {
      const r = await fresh(() => call("users/" + u.id, "DELETE", body), $("#reauth"), `remove ${u.username}`);   // handing profiles over: the fresh check (#590)
      $("#rmUser").value = "";
      await loadUsers();
      zoneSay(`Removed ${u.username}.` + (r.handed_over.length ? ` ${body.hand_to} now owns ${r.handed_over.join(", ")}.` : ""));
      return;
    } catch (e) {
      if (e.superseded) return;
      // removed meanwhile (by another admin, or in another tab): the list and the zone's picker drawn again without it,
      // the zone closed, saying why (#493: it stayed listed)
      if (e.status === 404) { await loadUsers(); zoneSay(e.message, true); return; }
      if (!(e.detail && e.detail.sole_owner_of)) throw e;
      // who takes their profiles over: asked in the app's dialog, with a box for the name (#210: was the browser's prompt)
      const field = el("input", {autocapitalize: "none", spellcheck: "false", autocomplete: "off"});
      if (!await ask({title: `Who takes over from ${u.username}?`,
                      message: [e.message, el("label", {}, "New owner's username", field),
                                "Leave it empty to remove the account anyway: an admin can give the profile an owner later, under Accounts and sign-in."],
                      action: "Remove account", danger: true, field})) throw new Error("Not removed.");
      body = {confirm_name: typed, ...(field.value.trim() ? {hand_to: field.value.trim()} : {force: true})};
    }
  }
}
$("#userNew").onsubmit = async ev => {
  ev.preventDefault();
  const form = ev.target;
  sayIn($("#userNewMsg"), ""); accQuiet();
  try {
    const body = {username: $("#userName").value.trim(), is_admin: $("#userAdmin").checked};
    const what = body.username ? (body.is_admin ? `create an admin account for ${body.username}` : `create an account for ${body.username}`) : "create an account";
    const r = await fresh(() => call("users", "POST", body), $("#reauth"), what);
    form.reset();
    if (r.admin_needs_two_factor) { ME.user.admin_needs_two_factor = true; adminGate(); }   // not the only account any more
    else await loadUsers();
    showTemp(r.username, r.temporary_password, r.temporary_days, r.id);
  } catch (e) {
    if (e.superseded) return;
    // said beside the form (#499: it was under the list, out of sight); after the check's Cancel (its form went with
    // it: an admin's is the one Create that asks), focus back on Create, in view
    say("#userNewMsg", e.message, true);
    if (!form.contains(document.activeElement)) form.querySelector("[type=submit]").focus({preventScroll: true});
    form.closest(".set-row-ctl").scrollIntoView({block: "nearest"});
  }
};

/* ---------------------------------------------------------------- install activity (requiring two-factor sign-in: gen-security.js, #1001) */
/* account events only: who created, disabled or reset which account, and the server's own changes (no records) */
function loadInstallLog() {
  $("#acctLog").replaceChildren(activityPanel("activity", null, {open: true}));
}

/* ---------------------------------------------------------------- start (settings-nav.js) */
/* for an admin, once first (this person's settings drawn) is done: Install's groups shown, then their content (the
   outside connections' for an admin still without a second factor too: they say what's missing) */
async function adminStart(first) {
  if (!ME.user.is_admin) return;
  await first;
  const cs = sgConnected(ME);   // (#1096) connected sources' parts only while they're on (csShown)
  for (const g of SG_PAGES.settings.groups) if (g.admin) for (const id of g.has) $("#" + id).hidden = !cs && (!!g.cs || !!g.csHas?.includes(id));   // (#1442) a cs group's all
  $("#csOffWhy").hidden = cs;
  SgOutside.load();     // outside.js
  if (ME.user.admin_needs_two_factor) { adminGate(); SET_NAV.again(); return; }
  loadInstallLog();
  await Promise.all([loadUsers(), loadNotice(), loadGenSecurity(), loadRequireTf(), cs && loadSetup(), cs && loadSync(), loadBackups(), loadOffsite(),
                     loadHost(), loadSignin(), loadGenBackups(), loadPhone(), loadNotifyServer(), loadRestart(), loadGenInstance(), loadGenExperimental(), loadGenOcr(), loadGenDemo(), loadGenAbout(),
                     cs && loadDirectory()]);   // General's parts (#998); #992: the directory's lists, an admin's alone
  SET_NAV.again();
}
/* (#1096) connected sources switched on or off in their group's switch (#1153: General → Experimental's before): the
   rest of the group here (Set up a source with the sync defaults, the Provider directory) shown and read, or hidden,
   the switch alone saying why; the outside connections and About read again. The rest of the app follows as each
   page is next opened (its /api/me) */
async function csShown(on) {
  cancelReauth();
  ME.connected_sources = on;
  for (const g of SG_PAGES.settings.groups) for (const id of g.csHas || []) $("#" + id).hidden = !on;
  $("#csOffWhy").hidden = on;
  syncNotice(SYNC_ROWS);   // (#1153) their notice too
  SgOutside.load();
  await Promise.all([loadGenAbout(), hostWords(), loadRestart(), on && loadSetup(), on && loadSync(), on && loadDirectory()]);   // (#1173: their restart settings too)
  SET_NAV.again();
}
