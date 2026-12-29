/* Sanguity · helpers every page shares, sign-in and setup too: $, el (build DOM), api (call the backend)…; the
   app's pages' other helpers are util-app.js's (#1321). Plain script, loaded first; all files share one global scope. */
"use strict";
const $ = s => document.querySelector(s);
/* text without direction controls (#1747, server/bidi.py's): a right-to-left override (U+202E) turns the letters after
   it round, so a name stored with one would show other than as typed. el() leaves them out of every text it puts in
   and of the words of a title, label, alt, placeholder or tooltip (data-tip); right-to-left letters themselves are kept */
const BIDI_CONTROLS = /[\u061c\u200e\u200f\u202a-\u202e\u2066-\u2069]/g;
const plainText = s => String(s).replace(BIDI_CONTROLS, "");
const SAID_ATTRS = new Set(["title", "aria-label", "alt", "placeholder", "data-tip"]);
const el = (tag, attrs = {}, ...kids) => {
  const e = tag.startsWith("svg:") ? document.createElementNS("http://www.w3.org/2000/svg", tag.slice(4)) : document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    // an ARIA state is "true" or "false", never left out: CSS and screen readers read [aria-pressed="false"] as off
    if (k.startsWith("aria-") && typeof v === "boolean") { e.setAttribute(k, String(v)); continue; }
    if (v == null || v === false) continue;
    if (k === "text") e.textContent = plainText(v);
    else if (k === "class") e.setAttribute("class", v);
    else if (k.startsWith("on")) e.addEventListener(k.slice(2), v);
    else if (k === "style" && typeof v === "object") Object.assign(e.style, v);
    else e.setAttribute(k, SAID_ATTRS.has(k) ? plainText(v) : v);
  }
  for (const c of kids.flat()) if (c != null) e.append(c.nodeType ? c : document.createTextNode(plainText(c)));
  return e;
};
/* the background to a part of a page (#280): how it works, where its numbers come from, what stays private. Behind
   the ⓘ beside its heading (aboutWire, below), so a heading has one line of hint under it at most. Put where the
   words are wanted, after the heading and its hint; strings become paragraphs, nulls are left out; a first {title}
   names it ("About the charts") and puts its ⓘ there, where there's no heading to put it beside; a {name} names it
   alone, its ⓘ still beside the heading (Today's doses, under headings that differ by tab, #460). Pages write the
   same <div class="about-words" hidden> by hand (data-title for a title). */
function aboutWords(...kids) {
  const o = kids[0] && !kids[0].nodeType && typeof kids[0] === "object" && !Array.isArray(kids[0]) ? kids.shift() : {};
  const w = el("div", {class: "about-words", hidden: "", "data-title": o.title, "data-name": o.name, id: o.id},
    ...kids.flat().filter(k => k != null && k !== "").map(k => typeof k === "string" ? el("p", {text: k}) : k));
  aboutWire.later.add(w);
  if (aboutWire.later.size === 1) { queueMicrotask(aboutWire); requestAnimationFrame(() => aboutWire()); }
  return w;
}
/* a setting row (#286, app.css .set-row): lbl, what's set (its heading or label, a hint, its ⓘ's words), on the
   left; ctl, its control and message, on the right; attrs the row's own (a class added to set-row's; tag: "section"
   for another element than a div). -> the row */
const setRow = (lbl, ctl, {tag = "div", ...attrs} = {}) => el(tag, {...attrs, class: "set-row" + (attrs.class ? " " + attrs.class : "")},
  el("div", {class: "set-row-lbl"}, lbl), el("div", {class: "set-row-ctl"}, ctl));
/* a password field (#290), every one in the app (#492: sign-in, setup, Account's, Admin's, a Health Link's passcode).
   A Show button in the field's end shows what's typed, and Hide hides it again (named "Show password", or "Show" and
   the name given: "Show passcode"); pwSent(form) hides it again as the form is really sent, after its own checks
   (#492: hidden on any submit, a mismatch was said over two hidden fields), so a browser saves it as a password.
   With min (a new password), the hint given (the field's aria-describedby) counts toward it as it's typed, "9 of 15",
   and says once that it's long enough. -> {box: the field and its Show, to place where a field made here goes; count(min):
   a new minimum, as the server gives it} */
function pwField(input, {min = 0, hint = null, name = "password"} = {}) {
  const show = el("button", {type: "button", class: "btn quiet small pw-show", id: input.id ? input.id + "Show" : null, "aria-controls": input.id || null});
  const shown = on => {
    input.type = on ? "text" : "password";
    show.textContent = on ? "Hide" : "Show";
    show.setAttribute("aria-label", `${on ? "Hide" : "Show"} ${name}`);
  };
  shown(false);
  show.onclick = () => shown(input.type === "password");
  input.addEventListener("pw-sent", () => shown(false));
  const label = input.closest("label");
  // in its label, the field named by the label's own words, not with Show's after them ("Current password Show …")
  if (label && !input.hasAttribute("aria-label")) input.setAttribute("aria-label", label.textContent.trim());
  const box = el(label ? "span" : "div", {class: "pw"});   // (a label holds phrasing content only)
  input.replaceWith(box);
  box.append(input, show);
  if (!hint) return {box, count() {}};
  const n = el("span", {class: "pw-count"});
  let enough = false;
  const count = () => {
    const len = [...input.value].length, ok = len >= min;
    n.classList.toggle("ok", ok);
    n.replaceChildren(...(ok ? [icon("check"), " Long enough"] : [`${len} of ${min}`]));
    if (ok && !enough && document.activeElement === input) announce(`Long enough: ${len} characters.`);
    enough = ok;
  };
  hint.replaceChildren(el("span", {class: "pw-hint", text: hint.textContent.replace(/\d+/, () => min)}), n);
  input.addEventListener("input", count);
  count();
  return {box, count(m) { if (m) { min = m; hint.firstChild.textContent = hint.firstChild.textContent.replace(/\d+/, m); count(); } }};
}
/* the passwords in a form (or any box) hidden again as it's sent (pwField) */
const pwSent = box => box.querySelectorAll(".pw > input").forEach(i => i.dispatchEvent(new Event("pw-sent")));
/* sign-in's and setup's reason (#505): err, their alert line, put under the field it's about, which is marked invalid,
   described by it (aria-errormessage and -describedby) and given focus, the field's label, the field and the reason
   scrolled into sight together (on a phone the reason was under the button, out of sight); with no field, back at its
   place, after home; place: what to put it after instead of the field. Each send clears the last mark ("" and no field) */
function fieldSaid(err, text, field, home, place) {
  for (const f of document.querySelectorAll(`[aria-errormessage="${err.id}"]`)) {
    const d = f.getAttribute("aria-describedby").split(" ").filter(x => x !== err.id).join(" ");
    f.removeAttribute("aria-invalid"); f.removeAttribute("aria-errormessage");
    if (d) f.setAttribute("aria-describedby", d); else f.removeAttribute("aria-describedby");
  }
  (field ? place || field.closest(".pw") || field : home).after(err);   // moved before its words, so they're said where it is
  err.textContent = text;
  if (!field) { if (text) err.scrollIntoView({block: "nearest"}); return; }
  field.setAttribute("aria-invalid", "true");
  field.setAttribute("aria-errormessage", err.id);
  field.setAttribute("aria-describedby", [err.id, field.getAttribute("aria-describedby")].filter(Boolean).join(" "));
  field.focus({preventScroll: true});
  err.scrollIntoView({block: "nearest"});
  field.labels?.[0]?.scrollIntoView({block: "nearest"});
}
/* every form's date and time fields (#1073): one typed only partly ("0830" with no AM or PM) reads as empty, and was
   dropped without a word (a reminder saved with its other time only). No form is sent while one is: the first is
   marked invalid, named in the form's message line (or said, with none) and given focus, before its own handler runs */
document.addEventListener("submit", ev => {
  const f = [...ev.target.querySelectorAll("input[type=date], input[type=time], input[type=datetime-local], input[type=month]")].find(i => i.validity.badInput);
  if (!f) return;
  ev.preventDefault(); ev.stopImmediatePropagation();
  const name = (f.labels?.[0]?.textContent || f.getAttribute("aria-label") || "A date or time").replace(/\s*\(.*\)\s*$/, "").trim();
  const words = `${name} is only partly typed: finish it, or clear it.`, line = ev.target.querySelector(".edit-msg, .msg");
  f.setAttribute("aria-invalid", "true");
  f.addEventListener("input", () => f.removeAttribute("aria-invalid"), {once: true});
  f.focus();
  if (line) sayIn(line, words, true); else announce(words, {error: true});
}, true);
/* every backend call: same-origin cookie, never cached, and the X-Sanguity header the API requires on changes; a
   change sent once at a time from where it was sent (#1206, sendingFrom), a create with its key (onceKey); each told
   to apiHeard's listeners as it goes, with its answer to come (pwa.js SgIdle, #1202: idle sign-out on the page).
   reads: a POST that changes nothing, only asks in its body (a live preview, a search), sent by the page on its own
   as often as not: it holds no button. (Flake 18: the visit summary's preview, sent from its timer just after a
   click on Reset to defaults, held that button, and the next click on it did nothing till the preview's answer) */
/* a #'s name (the address's, unless given), decoded; one ending in a malformed % ("#100%") is no name, not an error that stops the page */
const hashName = (h = location.hash) => { try { return decodeURIComponent(h.slice(1)); } catch (e) { return ""; } };
const apiHeard = [];
/* an answer that failed with no words of its own (the server's 500, a proxy's 502), in plain words with what to do */
const noAnswer = r => r.status >= 500 ? `The server couldn't answer just now (${r.status}). Try again in a moment.` : `The server answered ${r.status}.`;
/* the server not reached (no answer: no signal, or it's off), in the same words everywhere, never the browser's own "Failed
   to fetch"; near: the message line they go in, a form's saying what's typed in it is still there */
const noServer = near => "Couldn't reach the server: check the connection and try again."
  + (near?.closest?.("form")?.querySelector("textarea, select, input") ? " What you typed is still here." : "");
/* a change refused because the sign-in has ended (the server's "Not signed in.", not a wrong password's 401): its answer
   says so in the same words on every page, and the page stays, with what's typed on it, rather than going to the
   sign-in page. sayIn() and toast() give those words their link, the sign-in in a new tab (signInWords) */
const SIGN_IN_AGAIN = "Sign in again in a new tab";
const SIGNED_OUT = `Your sign-in has ended. ${SIGN_IN_AGAIN}, then try again: this page stays as it is.`;
async function signedOutAnswer(r) {
  if (r.status !== 401) return r;
  const j = await r.clone().json().catch(() => null);
  if (j?.code ? j.code !== "not_signed_in" : j?.detail !== "Not signed in.") return r;   // (an older server names none)
  signInGone();
  return new Response(JSON.stringify({...j, detail: SIGNED_OUT}), {status: 401, headers: {"Content-Type": "application/json"}});
}
/* from then on the next sign-in in this browser may be someone else's: before the next change is sent (and as the tab is
   shown again, pwa.js SgIdle same()), who's signed in is asked. The page's own person: it's sent. Someone else: the page
   leaves, and it isn't. send: sends the change, -> its answer */
let signInLost = 0, signInTurn = 0;   // (0: known to be its own person's; else which time it came into doubt, so an answer asked for before that doesn't settle it)
const signInUnsure = () => { signInLost = ++signInTurn; };
function signInGone() {
  signInUnsure();
  if (typeof SgOffline !== "undefined") SgOffline.forget();   // (the records kept on this device go with the sign-in, though the page stays: pwa.js)
}
const asSelf = send => !signInLost || typeof SgIdle === "undefined" || !SgIdle ? send() : SgIdle.same().then(r => r || send());
const signInWords = text => !String(text).includes(SIGNED_OUT) ? [text] : String(text).split(SIGN_IN_AGAIN)
  .flatMap((t, i) => i ? [el("a", {href: "login.html", target: "_blank", rel: "noopener", text: SIGN_IN_AGAIN}), t] : [t]);
const DEMO_TOAST_MS = 10000;
let demoSaidAt = 0;
function sgDemoSaid(words) {
  if (Date.now() - demoSaidAt < DEMO_TOAST_MS) return;
  demoSaidAt = Date.now();
  toast(words);
}
const api = (path, {reads = false, ...opts} = {}) => {
  const change = !!opts.method && opts.method !== "GET" && opts.method !== "HEAD";
  const once = change ? onceKey(path, opts) : {}, mine = once["X-Sanguity-Once"] ? ONCE : null;
  const send = () => fetch("api/" + path, {cache: "no-store", credentials: "same-origin", ...opts,
    headers: {...(change ? {"X-Sanguity": "1", "Content-Type": "application/json", ...once} : {}), ...opts.headers}});
  const sent = change && path !== "logout" ? asSelf(send) : send();   // (signing out is anyone's to do)
  const got = change ? sent.then(signedOutAnswer) : sent;
  if (mine) got.then(() => { if (ONCE === mine) ONCE = null; }, () => {});   // answered: the same again is a create of its own
  if (change && !reads && !opts.headers?.["X-Sanguity-Background"]) sendingFrom(got);
  // (demo mode) a change a person made that the demo refuses says so, once; the page's own (background) calls never do
  if (change && !opts.headers?.["X-Sanguity-Background"])
    got.then(r => r.status === 403 && r.clone().json().then(j => j?.code === "demo_read_only" && sgDemoSaid(j.detail), () => {}), () => {});
  for (const f of apiHeard) f(path, opts, got);
  return got;
};
/* (#1206) one create, however often it's sent. A create (a POST) carries a key made here (X-Sanguity-Once), the same
   one for the same request sent again within ONCE_MS while it's the last change this page sent and the first has no
   answer yet: still on its way (a double tap on Taken, Enter pressed again on Save) or never answered (the network
   failed, so it's tried again): the server answers the second with the first's reply (server/once.py), so nothing is
   made twice. Once any answer is in, the key is dropped: the same typed again (two $25 copays) is a create of its own.
   Any other change sent between starts a new key, so a dose taken, undone and taken again is two. */
const ONCE_MS = 30000;
let ONCE = null;   // {sig: the request, key, at}
function onceKey(path, opts) {
  if (opts.method !== "POST" || typeof opts.body !== "string") { ONCE = null; return {}; }
  const sig = path + "\n" + opts.body, now = Date.now();
  if (!ONCE || ONCE.sig !== sig || now - ONCE.at > ONCE_MS)
    ONCE = {sig, at: now, key: Array.from(crypto.getRandomValues(new Uint8Array(16)), b => b.toString(16).padStart(2, "0")).join("")};
  return {"X-Sanguity-Once": ONCE.key};
}
/* (#1206) the button a change was sent from (clicked, or a form's submit button: Enter clicks it too), held while the
   change is on its way: aria-disabled (focus stays on it), and a click on it, or its form sent, does nothing until the
   answer is in. One at a time from each button, on every page, whichever form sends it. */
let SENT_FROM = null;   // {el, at}
document.addEventListener("click", ev => {
  const b = ev.target.closest?.("button, input[type=submit], [role=button]");
  if (b?.dataset.sending) { ev.preventDefault(); ev.stopImmediatePropagation(); return; }
  if (b) SENT_FROM = {el: b, at: performance.now()};
}, true);
document.addEventListener("submit", ev => {
  const b = ev.submitter || ev.target.querySelector?.("[type=submit]");
  if (b?.dataset.sending) { ev.preventDefault(); ev.stopImmediatePropagation(); }
}, true);
function sendingFrom(got) {
  const b = SENT_FROM && performance.now() - SENT_FROM.at < 1000 && SENT_FROM.el.isConnected ? SENT_FROM.el : null;
  if (!b) return;
  const n = +(b.dataset.sending || 0);
  if (!n) b.dataset.mine = b.getAttribute("aria-disabled") === "true" ? "" : "1";
  b.dataset.sending = n + 1;
  if (!n && b.dataset.mine) b.setAttribute("aria-disabled", "true");
  const done = () => {
    const left = +(b.dataset.sending || 1) - 1;
    if (left) { b.dataset.sending = left; return; }
    if (b.dataset.mine) b.removeAttribute("aria-disabled");
    delete b.dataset.sending; delete b.dataset.mine;
  };
  got.then(done, done);
}
/* The theme (#45): this browser's own choice (the light/dark toggle) wins, then the account's default (light, dark or
   "system"), remembered here so theme.js can apply it before the next page draws, then the system's. With it, the
   person's In-range results (#1108, "grey" or "green"), remembered the same way ("ht-inrange") and set as data-inrange
   on <html> (tokens.css: the heatmap's --in-range), and the person's tone (#1316, "warm", the default, or "cool"),
   remembered as "ht-tone" when cool and set as data-tone on <html> (tokens.css: the neutrals), and the person's text
   size (#1688, "normal", the default, "large" or "larger"), remembered as "ht-text-size" when not Normal and set as
   data-text-size on <html> (tokens.css: the root's size). */
const TEXT_SIZES = ["large", "larger"];   // (#1688: Normal, the default, sets nothing)
function applyTheme(accountDefault, inRange, tone, textSize) {
  try {
    if (accountDefault !== undefined) {
      if (accountDefault === "light" || accountDefault === "dark") localStorage.setItem("ht-theme-default", accountDefault);
      else localStorage.removeItem("ht-theme-default");
    }
    if (inRange !== undefined) { if (inRange === "green") localStorage.setItem("ht-inrange", inRange); else localStorage.removeItem("ht-inrange"); }
    if (tone !== undefined) { if (tone === "cool") localStorage.setItem("ht-tone", tone); else localStorage.removeItem("ht-tone"); }
    if (textSize !== undefined) { if (TEXT_SIZES.includes(textSize)) localStorage.setItem("ht-text-size", textSize); else localStorage.removeItem("ht-text-size"); }
  } catch (e) {}
  let t = null, g = inRange, n = tone, z = textSize;
  try { t = localStorage.getItem("ht-theme") || localStorage.getItem("ht-theme-default"); g = localStorage.getItem("ht-inrange"); n = localStorage.getItem("ht-tone");
    z = localStorage.getItem("ht-text-size"); } catch (e) {}
  const h = document.documentElement.dataset;
  if (t === "light" || t === "dark") h.theme = t; else delete h.theme;
  if (g === "green") h.inrange = g; else delete h.inrange;
  if (n === "cool") h.tone = n; else delete h.tone;
  if (TEXT_SIZES.includes(z)) h.textSize = z; else delete h.textSize;
}

/* how long a sign-in lasts, as this server is set up (t: the server's {days, hours_without_2fa, idle_minutes}, set in
   Settings → Install → Accounts and sign-in → Sign-in rules or SESSION_* in .env, #1001), said after lead: the sign-in page's note and
   You → Sign-in and security's */
function signInLasts(t, lead) {
  const n = (v, unit) => `${v} ${unit}${v === 1 ? "" : "s"}`;
  let say = lead + (t.hours_without_2fa && t.hours_without_2fa < t.days * 24
    ? `: up to ${n(t.days, "day")} with two-factor sign-in or a passkey, otherwise ${n(t.hours_without_2fa, "hour")}.`
    : `, for up to ${n(t.days, "day")}.`);
  return t.idle_minutes ? say + ` Leave it unused for ${n(t.idle_minutes, "minute")} and you'll be signed out.` : say;
}

/* A warning when this page came over plain HTTP from somewhere other than this machine, the home network or a
   tailnet (where WireGuard already encrypts): passwords and records would cross the internet readable (ASVS 9.1.1). */
function plainHttpWarning() {
  if (location.protocol !== "http:") return null;
  const h = location.hostname.toLowerCase().replace(/^\[|\]$/g, "");
  const ip4 = h.match(/^(\d+)\.(\d+)\.\d+\.\d+$/);
  const local = h === "localhost" || h.endsWith(".localhost") || h.endsWith(".local") || h.endsWith(".lan") ||
    h.endsWith(".home.arpa") || h.endsWith(".internal") || h.endsWith(".ts.net") || !h.includes(".") && !h.includes(":") ||
    (ip4 && (+ip4[1] === 10 || +ip4[1] === 127 || (+ip4[1] === 192 && +ip4[2] === 168) || (+ip4[1] === 172 && +ip4[2] >= 16 && +ip4[2] <= 31) ||
             (+ip4[1] === 169 && +ip4[2] === 254) || (+ip4[1] === 100 && +ip4[2] >= 64 && +ip4[2] <= 127))) ||
    h === "::1" || /^f[cd]/.test(h) || h.startsWith("fe80:");
  return local ? null : "This page isn't using HTTPS, so your password and records travel unencrypted. " +
    "Put Sanguity behind HTTPS (a reverse proxy or Tailscale) before using it over the internet.";
}

/* passkeys (WebAuthn): the server's JSON options in, the browser's answer back out as JSON (base64url) */
const b64u = {
  dec: s => Uint8Array.from(atob(s.replace(/-/g, "+").replace(/_/g, "/") + "===".slice((s.length + 3) % 4)), c => c.charCodeAt(0)).buffer,
  enc: b => btoa(String.fromCharCode(...new Uint8Array(b))).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, ""),
};
/* where passkeys can work: a browser that has them, in a secure context, at a name: a browser refuses them at an IP
   address, over HTTPS too (#527: sign-in offered one there, and only pressing it said so). h: a hostname, to check one */
const ipHost = (h = location.hostname) => /^[\d.]+$/.test(h) || h.includes(":");
const passkeysWork = (h = location.hostname) => !!(window.PublicKeyCredential && navigator.credentials && window.isSecureContext) && !ipHost(h);
const _creds = list => (list || []).map(c => ({...c, id: b64u.dec(c.id)}));
async function passkeyGet(o) {
  const c = await navigator.credentials.get({publicKey: {...o, challenge: b64u.dec(o.challenge), allowCredentials: _creds(o.allowCredentials)}});
  const r = c.response;
  return {id: c.id, rawId: b64u.enc(c.rawId), type: c.type, clientExtensionResults: c.getClientExtensionResults(),
    response: {clientDataJSON: b64u.enc(r.clientDataJSON), authenticatorData: b64u.enc(r.authenticatorData),
      signature: b64u.enc(r.signature), userHandle: r.userHandle && r.userHandle.byteLength ? b64u.enc(r.userHandle) : null}};
}
/* Tell the device which passkeys Sanguity no longer accepts, so it can delete them (the WebAuthn Signal API;
   browsers without it just skip this). */
function passkeySignalUnknown(rpId, credentialId) {
  try { if (PublicKeyCredential.signalUnknownCredential) PublicKeyCredential.signalUnknownCredential({rpId, credentialId}).catch(() => {}); } catch (e) {}
}
/* the browser's refusal, in words: cancelled, timed out, or not allowed here */
const passkeyProblem = e => e && e.name === "NotAllowedError" ? "The passkey request was cancelled or timed out."
  : e && e.name === "InvalidStateError" ? "This device already has a passkey for your account."
  : e && e.name === "SecurityError" ? "Passkeys don't work at this address. Open Sanguity at its https:// name."
  : (e && e.message) || "The passkey didn't work.";

/* ---- keyboard and screen-reader basics (#209)
   announce(text, {error}): says a short message to screen readers through the page's one shared status line, two
   visually hidden live regions every page has (#sgStatus, role=status: said when the reader is free, for saves and
   changes; #sgAlert, role=alert: said at once, for errors). Nothing is shown: a message someone should see goes on
   the page too, beside what it's about (sayIn does both). The same words twice in a row are said twice; messages
   within a moment of each other are said together. Use it for anything that changes without moving focus. */
const announce = (() => {
  const box = {}, wait = {}, next = {};
  const make = () => {
    if (box.status || !document.body) return;
    box.status = el("div", {class: "vh sg-live sg-follow", id: "sgStatus", role: "status"});
    box.alert = el("div", {class: "vh sg-live sg-follow", id: "sgAlert", role: "alert"});
    document.body.append(box.status, box.alert);
  };
  make();   // there from the start: a screen reader only follows a live region that was in the page before it changed
  if (!box.status) document.addEventListener("DOMContentLoaded", make);
  const say = (text, {error = false} = {}) => {
    make();
    const k = error ? "alert" : "status";
    if (!box[k] || !text) return;
    clearTimeout(wait[k]);
    next[k] = [...(next[k] || []), String(text)];
    box[k].textContent = "";   // emptied first, so the same words again are a change too
    wait[k] = setTimeout(() => { box[k].textContent = next[k].join(" "); next[k] = []; }, 60);
  };
  // announce.unsay(text): words no longer true taken out of the status line, said or still to be (#1075: "Loading…")
  // (#1744: and out of the alert line too, an error a later success followed was heard with it)
  say.unsay = text => { for (const k of ["status", "alert"]) { next[k] = (next[k] || []).filter(t => t !== text); if (box[k]?.textContent === text) box[k].textContent = ""; } };
  return say;
})();
/* sayIn(m, text, bad): a page's message line (a .msg beside its Save button, a form's hint): shows the text (or
   nodes: words with a link), marked .bad for an error, and says it through announce(), as an alert when bad. The
   line itself stops being a live region (older markup has role=status), so it isn't said twice. An empty text
   clears it and says nothing, and takes its words out of the status line (#1075: Sharing kept "Loading…" there once
   loaded). repeat: false for a line redrawn as you type, whose same words again aren't said;
   say: false for words a toast says (below), shown here without being said twice. */
function sayIn(m, text, bad = false, {repeat = true, say = true} = {}) {
  if (!m) return;
  if (m.getAttribute("role") === "status") m.removeAttribute("role");
  const was = m.textContent;
  m.replaceChildren(...[].concat(text == null ? [] : text).flatMap(t => typeof t === "string" ? signInWords(t) : t).map(t => typeof t === "string" ? plainText(t) : t));   // (#1818) a name in it shown as typed
  m.classList.toggle("bad", !!bad);
  if (say && m.textContent && (repeat || m.textContent !== was)) announce(m.textContent, {error: !!bad});
  if (was && m.textContent !== was) announce.unsay(was);   // (#1744: the old words, an error say, aren't left to be heard beside the new)
}
/* ---- the app's own dialog (#210)
   ask({title, message, action, danger, safe, cancel, field, need}): asks before doing something, in a <dialog> opened with
   showModal(), not the browser's own pop-up (which ignores dark mode, can't mark the risky button, and on some phones
   is titled with the server's address). It shows the title, the message (words, a list of paragraphs, or nodes),
   Cancel and a button named for the action ("Remove passkey", "Turn off"). danger: the action can't be
   undone (it removes, revokes or turns something off): its button is red and focus starts on Cancel, so a stray
   Enter or Space doesn't do it; otherwise focus starts on the action. safe: the action is not undone by a click but
   would stop or interrupt something (a restart): focus starts on cancel, the action keeps its colour. field: an input inside the message, focused
   first; Enter in it does the action. need: a test of what's in field; the action's button is off until it passes,
   checked as it's typed (Enter does nothing meanwhile) (#1697: a section's heading). Escape or Cancel say no (cancel null: no Cancel, for a dialog that only shows
   something, #1733; shows: true for one, which starts no action, so a pending "Confirm it's you" stays). Resolves true
   for the action, false otherwise, and
   focus goes back to whatever had it (the button that opened it). Use: if (!await ask({...})) return;
   A plain notice isn't asked: it goes in the page's message line beside what it's about (sayIn, above). */
function ask({title, message = "", action = "OK", cancel = "Cancel", danger = false, safe = false, field = null, need = null, cls = "", shows = false, extra = null} = {}) {   // cls: the dialog's own class too; extra: a node after the message, read with it
  if (!shows && typeof cancelReauth === "function") cancelReauth();   // (#1583) another action starts: any pending fresh check closes
  const opener = document.activeElement, id = "sgAsk" + (ask.n = (ask.n || 0) + 1);
  return new Promise(resolve => {
    const no = cancel == null ? null : el("button", {class: "btn", type: "button", text: cancel, onclick: () => box.close("")});   // (none: only told, #1733)
    const yes = el("button", {class: "btn " + (danger ? "danger" : "primary"), type: "submit", value: "yes", text: action, disabled: (need && !need()) || null});
    if (need && field) field.addEventListener("input", () => { yes.disabled = !need(); });   // (#1697) its action off till the field has what it needs
    const box = el("dialog", {class: "sg-ask" + (cls ? " " + cls : ""), role: danger ? "alertdialog" : null, "aria-labelledby": id + "t", "aria-describedby": id + "m" + (extra ? " " + id + "x" : "")},
      el("form", {method: "dialog"},
        el("h2", {id: id + "t", text: title}),
        el("div", {class: "sg-ask-msg", id: id + "m"}, ...[].concat(message).filter(m => m != null && m !== "")
          .map(m => typeof m === "string" ? el("p", {text: m}) : m)),
        extra && el("div", {id: id + "x"}, extra),
        el("div", {class: "sg-ask-acts"}, no, yes)));
    box.addEventListener("close", () => {
      liveFollow();   // the status line back out first (below)
      box.remove();
      // asked from a menu's item (Log out, #391): the menu has closed by now, so focus goes to the button that opens it
      // (a sheet's on a phone, nav.js: #269)
      const pop = opener && opener.closest?.("[popover], dialog.sheet"), back = pop && !(pop.open || pop.matches(":popover-open"))
        ? pop.sgFrom || [...document.querySelectorAll("button")].find(b => b.popoverTargetElement === pop) : opener;
      if (back && back.isConnected && back !== document.body) back.focus();
      resolve(box.returnValue === "yes");
    });
    document.body.append(box);
    openDialog(box);   // centred, modal (below)
    (field || (danger || safe ? no : yes)).focus();
  });
}

/* ---- dialogs, side panels and sheets (#262): the app's one <dialog>, shown one of three ways.
   openDialog(d, {as, modal}): shows the <dialog> d (or changes how it's shown, if it's open already):
     as "center"  a dialog over the middle of the page, ask()'s;
        "side"    a panel down the right edge, sliding in (the records' drawer, drawer.js);
        "sheet"   a sheet from the bottom of the screen, for phones (the drawer, at 700 px or narrower): a grab handle
                  on top, and swiped down by it (or by anything in it marked data-grab, not a control) it closes. A
                  sheet still needs a close button of its own: swiping is never the only way (WCAG 2.5.7).
     modal (default true): the page behind is inert, so Tab and a screen reader stay in it, and a scrim covers the
       page; shown with modal false, the page stays usable (the drawer beside the records).
   Escape closes it (a modal one natively; one that isn't, while focus is in it), and focus goes back to what had it
   before it opened. The browser keeps focus inside a modal one: no page writes a focus trap. d.close() closes it;
   its "close" event says it closed, however that was. While a modal one is open the page behind doesn't scroll, nor move sideways (#370)
   (app.css). One that's open already changes between modal and not only while no other modal dialog is open: shown
   again with showModal() it would go on top of an ask() waiting for an answer over it (a phone turned with the drawer
   open, #364), hiding the question and leaving the page inert. It waits until that one closes, then is shown the way
   it was last asked for. */
function openDialog(d, {as = "center", modal = true} = {}) {
  if (!d.sgWired) wireDialog(d);
  d.sgWant = {as, modal};
  const over = d.open && d.matches(":modal") !== modal && [...document.querySelectorAll("dialog:modal")].filter(x => x !== d).at(-1);
  if (over) {
    if (d.sgWait !== over) {
      d.sgWait = over;
      over.addEventListener("close", () => { if (d.sgWait === over) d.sgWait = null; if (d.open) openDialog(d, d.sgWant); }, {once: true});
    }
    return;
  }
  d.classList.add("sg-dlg");
  for (const k of ["center", "side", "sheet"]) d.classList.toggle("sg-dlg-" + k, k === as);
  if (as === "sheet" && !d.querySelector(":scope > .sg-grab")) d.prepend(el("div", {class: "sg-grab", "aria-hidden": "true"}));
  if (d.open && d.matches(":modal") === modal) return;
  const was = document.activeElement;
  // the first modal one: whether the page has a scrollbar that takes room (not one drawn over it, as on a phone), whose
  // room is kept while the page can't scroll, so nothing behind moves sideways (#370, app.css)
  if (modal && !document.querySelector("dialog:modal")) document.documentElement.toggleAttribute("data-sg-bar", innerWidth > document.documentElement.clientWidth);
  if (d.open) d.close();   // shown the other way: closed and opened again at once (its "close" event sees it open)
  else { d.sgBack = was; placeAt(d, {"--drag": 0}); }
  if (modal) d.showModal(); else d.show();
  if (d.contains(was) && was !== document.activeElement) was.focus({preventScroll: true});
  liveFollow();
}
/* what every page shares (.sg-follow: the status line of announce(), #sgStatus and #sgAlert, the toasts, the
   tooltip and a chart's readout, #tip, #755) goes into the modal dialog on top while one is open, and back to the
   page after: what's behind a modal dialog is inert, and under it (a screen reader would hear nothing said there, a
   toast's Undo couldn't be pressed, a readout wouldn't be seen). The
   toasts (#362) go into a dialog's flow, at its foot, so they're never over what's in it (its buttons, what has
   focus): the modal one on top, or else the drawer open beside the page, which they'd cover; out of one they're a
   popover over the page again. A question (ask()) leaves them where they were, inert behind it (#369): asked from a
   toast's Undo, it would show that toast under its own buttons, and Tab from them would land on it. */
function liveFollow() {
  const modal = [...document.querySelectorAll("dialog:modal")].at(-1), home = modal || document.body;
  for (const r of document.querySelectorAll(".sg-follow:not(#sgToasts)")) if (r.parentElement !== home) {
    if (modal && r.id === "sgAlert") r.textContent = "";   // an error said before the dialog opened isn't part of it
    home.append(r);
  }
  const t = document.getElementById("sgToasts"), to = modal || document.querySelector("dialog:is(.sg-dlg-side,.sg-dlg-sheet)[open]") || document.body;
  if (!t || t.parentElement === to || modal?.matches(".sg-ask")) return;
  const had = t.contains(document.activeElement) ? document.activeElement : null;
  to.append(t);
  if (to !== document.body) t.removeAttribute("popover");
  else if (!t.matches(":popover-open")) { t.setAttribute("popover", "manual"); t.showPopover(); }
  if (had) had.focus({preventScroll: true});   // (a move takes focus away)
  sgFoot();   // (over the page, or not, they're in the foot's layer or not)
}
function wireDialog(d) {
  d.sgWired = true;
  // what every page shares back out first, before the dialog's own close handlers: one may take the dialog out of
  // the page (ins-desk.js's), and the toasts with it, for good
  d.addEventListener("close", liveFollow, {capture: true});
  d.addEventListener("close", () => {
    if (d.open) return;   // opened again the other way
    const back = d.sgBack;
    d.sgBack = null;
    if (back && back.isConnected && back !== document.body && (d.contains(document.activeElement) || document.activeElement === document.body)) back.focus({preventScroll: true});
  });
  // not while a menu or the rename box is open (a popover that isn't the toasts or the tooltip): the browser closes
  // that after this, and only that (#366, as drawer.js's own Escape does)
  d.addEventListener("keydown", ev => {
    if (ev.key !== "Escape" || ev.defaultPrevented || !d.open || d.matches(":modal") || document.querySelector(":popover-open:not([popover=manual])")) return;
    if (d.sgDismiss) { ev.preventDefault(); d.sgDismiss(); } else d.close();
  });
  // a sheet swiped down: by its grab handle, or what's marked data-grab, not a control in it; far enough (a quarter
  // of its height, at most 120 px) or quick, it closes, else it springs back. d.sgDismiss(), where it has one, closes
  // it instead (as its Escape does, above): false when it didn't (the drawer asking first, #771), and it springs back
  d.addEventListener("pointerdown", ev => {
    const g = ev.target.closest(".sg-grab, [data-grab]");
    if (!d.classList.contains("sg-dlg-sheet") || !ev.isPrimary || ev.button !== 0 || !g || !d.contains(g) ||
        ev.target.closest("button, a, input, select, textarea, label, [tabindex]")) return;
    const y0 = ev.clientY, t0 = ev.timeStamp;
    let dy = 0;
    try { g.setPointerCapture(ev.pointerId); } catch (e) {}
    d.classList.add("sg-dragging");
    const move = e => { dy = Math.max(0, e.clientY - y0); placeAt(d, {"--drag": dy}); };
    const up = e => {
      for (const [k, f] of [["pointermove", move], ["pointerup", up], ["pointercancel", up]]) g.removeEventListener(k, f);
      d.classList.remove("sg-dragging");
      const far = e.type === "pointerup" && (dy > Math.min(120, d.offsetHeight / 4) || dy > 24 && dy / Math.max(1, e.timeStamp - t0) > 0.6);
      if (!far || (d.sgDismiss ? !d.sgDismiss() : (d.close(), false))) placeAt(d, {"--drag": 0});
    };
    g.addEventListener("pointermove", move); g.addEventListener("pointerup", up); g.addEventListener("pointercancel", up);
  });
}

/* ---- tooltips (#261): data-tip="words" on an element, for what a native title= would say that isn't said on the
   screen otherwise: an icon button's name (✎, ✕, ⋯), a name cut short or written out under its nickname, a figure's
   date or range. Unlike a title, it shows for the keyboard too (on focus, when focus is shown), stays while the
   pointer moves onto it, never covers its element (above it, or below where there's no room: CSS anchor positioning,
   or placed from here where the browser has none), and Escape puts it away without moving the pointer or focus
   (WCAG 1.4.13); a press on its element puts it away too (on one that's off, shows it: #986), and it has no timer.
   Focus a tap moved shows none: it would lie over what the tap opened.
   While shown it is the element's description (aria-describedby), unless the element's name or description already
   says each line of it (#358: a screen reader would hear it twice). It's for what can take focus, or for hovering
   what's said elsewhere too: a tip on a span or a cell, which the keyboard, a tap and a screen reader don't reach, has
   its words in the page as well, as text for screen readers or a focusable control's tip and description (#358). One
   shared popover="manual", so it never closes an open menu. A title= stays where it's purely a hint beside a name that
   already says it all, on a disabled control (which gets no focus or pointer events) and on an iframe, whose title is
   its name. Charts' own readouts (#tip, core.js) are the chart kit's. */
/* placeAt(node, {"--name": px}): where a browser without CSS anchor positioning shows a popover (a tooltip, a menu:
   nav.js), measured by the script, as custom properties app.css's @supports not (anchor-name: --a) rules read */
const placeAt = (node, at) => { for (const [k, v] of Object.entries(at)) node.style.setProperty(k, v + "px"); };
(() => {
  let box = null, on = null, by = null, wait = 0, gone = 0, tapped = false;   // tapped: the last press was a finger's, no key since
  const norm = s => (s || "").replace(/\s+/g, " ").trim().toLowerCase();
  const textOf = ids => (ids || "").split(" ").filter(x => x && x !== "sgTip").map(x => document.getElementById(x)?.textContent || "").join(" ");
  // what the element says already: its name (aria-labelledby, aria-label, its label's words or its own) and description
  const says = t => norm([textOf(t.getAttribute("aria-labelledby")) || t.getAttribute("aria-label") || (t.labels?.[0] || t).textContent,
    textOf(t.getAttribute("aria-describedby"))].join(" "));
  const describe = (t, add) => {
    const ids = (t.getAttribute("aria-describedby") || "").split(" ").filter(x => x && x !== "sgTip");
    if (add) ids.push("sgTip");
    if (ids.length) t.setAttribute("aria-describedby", ids.join(" ")); else t.removeAttribute("aria-describedby");
  };
  function hide() {
    clearTimeout(wait); clearTimeout(gone);
    if (!on) return;
    on.classList.remove("sg-tip-on"); describe(on, false);
    on = by = null;
    if (box.matches(":popover-open")) box.hidePopover();
  }
  function show(t, how) {
    clearTimeout(wait); clearTimeout(gone);
    const text = t.dataset.tip;
    if (!text || !t.isConnected) return hide();
    if (on !== t) hide();
    // kept in the open modal dialog, else in <main>: inside a landmark, as everything shown is (#1061: axe's region rule
    // doesn't count a tooltip), moved there as it shows (never while shown: moving a popover closes it)
    box ||= el("div", {class: "sg-tip sg-follow", id: "sgTip", role: "tooltip", popover: "manual"});
    const home = document.querySelector("dialog:modal") || document.querySelector("main") || document.body;
    if (box.parentElement !== home && !box.matches(":popover-open")) home.append(box);
    box.textContent = text;
    on = t; by = how;
    t.classList.add("sg-tip-on");   // the anchor app.css places it from
    describe(t, !text.split("\n").every(l => says(t).includes(norm(l))));
    if (!box.matches(":popover-open")) {
      // focus given back while another popover opens (a menu closed by the next one): shown once that's done
      try { box.showPopover(); } catch (e) { wait = setTimeout(() => { if (on === t) { on = null; show(t, how); } }); return; }
    }
    place();
  }
  // without CSS anchor positioning: above, or below where there's no room above; 8 px inside the screen. Again as the
  // page scrolls or the window changes size, so it stays by its element (#356)
  function place() {
    if (!on || CSS.supports("anchor-name: --a")) return;
    const r = on.getBoundingClientRect(), w = box.offsetWidth, h = box.offsetHeight, vw = document.documentElement.clientWidth;
    // in the sidebar or its rail: beside it, as app.css's (#1316), not over the row above
    if (on.closest("header.topbar") && matchMedia("(min-width:701px)").matches)
      return placeAt(box, {"--tip-left": r.right + 8, "--tip-top": Math.max(8, Math.min(r.top + r.height / 2 - h / 2, innerHeight - 8 - h))});
    placeAt(box, {"--tip-left": Math.max(8, Math.min(r.left + r.width / 2 - w / 2, vw - 8 - w)), "--tip-top": r.top - h - 6 >= 0 ? r.top - h - 6 : r.bottom + 6});
  }
  addEventListener("scroll", place, {capture: true, passive: true});
  addEventListener("resize", place);
  const later = (t, how) => { clearTimeout(wait); wait = setTimeout(() => show(t, how), on ? 0 : 400); };
  document.addEventListener("pointerover", ev => {
    if (ev.pointerType === "touch") return;
    if (box && box.contains(ev.target)) { clearTimeout(gone); return; }   // onto the tooltip itself: it stays
    const t = ev.target.closest && ev.target.closest("[data-tip]");
    if (t === on) clearTimeout(gone);
    else if (t) later(t, "hover");
  }, true);
  document.addEventListener("pointerout", ev => {
    const to = ev.relatedTarget;
    if (!(to && (on && on.contains(to) || box && box.contains(to)))) { clearTimeout(wait); if (on && by === "hover") gone = setTimeout(hide, 200); }
  }, true);
  document.addEventListener("focusin", ev => {
    const t = ev.target;
    // brought wholly into view first, in a strip or table that scrolls sideways: focus leaves one half out (#372)
    if (t.matches && t.matches("[data-tip]:focus-visible")) { t.scrollIntoView({block: "nearest", inline: "nearest"}); if (!tapped) show(t, "focus"); }
    else if (on && by === "focus") hide();
  });
  document.addEventListener("focusout", ev => { if (ev.target === on && by !== "hover") hide(); });
  document.addEventListener("pointerdown", ev => { tapped = ev.pointerType === "touch"; if (on && !box.contains(ev.target)) hide(); }, true);
  // a press on a control that's off (aria-disabled) shows why, its tip, beside it (a tap's until the next one): a tap has
  // no hover (#986: a reminder's only time's Remove said why in the form's status line, out of sight). Before offline.js
  // stops a press on what needs the server
  document.addEventListener("click", ev => { const t = ev.target.closest?.("[aria-disabled=true][data-tip]");
    if (t && t !== on) show(t, ev.pointerType === "mouse" ? "hover" : "press"); }, true);
  // Escape: away it goes; one shown by hovering or a press takes the key, so the panel or menu behind stays open
  document.addEventListener("keydown", ev => {
    tapped = false;
    if (ev.key !== "Escape" || !on) return;
    const hovered = by !== "focus";
    hide();
    if (hovered) ev.stopPropagation();
  }, true);
})();

/* ---- an icon (#257): one of Lucide's, from icons/sprite.svg (tools/build_sprite.py lists them), in place of the
   Unicode glyphs the app drew from whichever font had them. icon("x") is
   <svg class="icon i-x" aria-hidden="true" focusable="false"><use href="…/icons/sprite.svg#i-x"/></svg>: 1em square,
   in the text's colour (app.css .icon), hidden from screen readers, as the button or link it's in is named by its
   words, aria-label or title. icon(name, {label}) is an icon that says something itself, with nothing around it to
   name it (a ✓ for "good"): the icon, then the label as visually hidden text, in a span. The sprite's address is
   taken from this script's own, so a page in a subfolder (connect-return.html, at /connect/return) finds it too, as
   its stylesheets do with ../. */
const ICON_SPRITE = new URL("../icons/sprite.svg", document.currentScript ? document.currentScript.src : location.href).pathname;
function icon(name, {label} = {}) {
  const svg = el("svg:svg", {class: `icon i-${name}`, "aria-hidden": "true", focusable: "false"}, el("svg:use", {href: `${ICON_SPRITE}#i-${name}`}));
  return label ? el("span", {class: "icon-l"}, svg, el("span", {class: "vh", text: label})) : svg;
}

/* ---- ⓘ (#280): a part's background (aboutWords, above) behind a button beside its heading, named "About <heading>"
   (its tip too), opening the words under it as Labs' Legend does: a menu's popover of words (nav.js menuWire, text),
   closed by the button again, Escape or a press elsewhere, focus kept on the button or put back on it; on a phone (700
   px or narrower) in a sheet from the screen's foot, as the menus are, one sheet for them all. The heading is the
   nearest before the words (beside them, or before the box they're in); the ⓘ goes after it, in the row it's in (a
   card's .set-hd or .list-hd), or a .set-hd made around it. With a title, the ⓘ is where the words were. Each is done
   once it's in the page: those there at first now (scripts load after the page's HTML), those made later as soon as
   they're put in. */
const ABOUT_PHONE = matchMedia("(max-width:700px)");
function aboutWire() {
  const later = aboutWire.later;
  let did = 0;
  for (const w of [...later, ...document.querySelectorAll(".about-words:not(.pop-text)")]) {
    if (!w.isConnected) { if ((w.sgTries = (w.sgTries || 0) + 1) > 30) later.delete(w); continue; }
    later.delete(w);
    if (w.classList.contains("pop-text")) continue;
    // its heading: the nearest before it within its card (or section, form, the drawer's body), never one outside
    let h = null;
    const stop = w.parentElement.closest(".card, section, form, dialog, #dbody, main");
    if (!w.dataset.title) for (let n = w; n && !h && n !== stop; n = n.parentElement)
      for (let x = n.previousElementSibling; x && !h; x = x.previousElementSibling)
        h = x.matches("h1, h2, h3, h4") ? x : x.querySelector(":scope > :is(h1, h2, h3, h4)");
    // the heading's own words: not its tags ("default", "not saved") or a count ("Journal (3)"); with none, what the
    // part it's in is named by (the drawer: its title), and it's put where it is
    const named = !h && !w.dataset.title && document.getElementById((w.closest("[aria-labelledby]")?.getAttribute("aria-labelledby") || "").split(" ")[0]);
    const title = w.dataset.title || w.dataset.name || (h ? ([...h.childNodes].filter(c => c.nodeType === 3).map(c => c.data).join("").trim() || h.textContent.trim()).replace(/\s*\(\d[\d,]*\)$/, "")
      : named?.textContent.trim() || "this part");
    const name = "About " + title, id = w.id || aboutId(title);
    const btn = el("button", {class: "btn quiet small", type: "button", id: id + "Btn", "aria-label": name, "data-tip": name, "aria-expanded": false, "aria-controls": id}, icon("info"));
    w.removeAttribute("hidden");
    Object.assign(w, {id, popover: "auto"});
    w.classList.add("menu-list", "pop-text");
    w.setAttribute("role", "group"); w.setAttribute("aria-label", name);
    const box = el("span", {class: "menu pop info"});
    if (h) {
      let row = h.parentElement;
      if (!row.matches(".set-hd, .list-hd, .ov-h")) { row = el("div", {class: "set-hd"}); h.replaceWith(row); row.append(h); }
      h.after(box);
    } else w.replaceWith(box);
    box.append(btn, w);
    did++;
    const wire = () => {
      menuWire({btn, list: w, text: true});
      btn.addEventListener("click", () => { if (ABOUT_PHONE.matches) aboutSheet(btn, w); });
      aboutMode(btn);
    };
    if (typeof menuWire === "function") wire(); else document.addEventListener("DOMContentLoaded", wire, {once: true});
  }
  if (later.size) requestAnimationFrame(() => aboutWire());
  if (did) aboutWire.after?.();   // (sidebar.js: a lone card's ⓘ beside the h1)
}
aboutWire.later = new Set();
/* its id, from what it's about (#447): the same each time its part is drawn again, so focus on its button and its words
   left open are found again there (store.js keepFocus); a second of the same name on the page gets a number */
function aboutId(title) {
  const base = "about-" + (title.toLowerCase().replace(/[^\p{L}\p{N}]+/gu, "-").replace(/^-|-$/g, "") || "part");
  let id = base;
  for (let n = 2; document.getElementById(id); n++) id = base + "-" + n;
  return id;
}
/* a popover's on a wider screen, a sheet's on a phone (the button's click opens it: aboutSheet) */
// (an ⓘ whose words have gone with a part drawn again has nothing to show: it goes too, #487's phone run)
const aboutMode = btn => { const w = document.getElementById(btn.getAttribute("aria-controls")); if (!w) { btn.closest(".info")?.remove(); return; } if (ABOUT_PHONE.matches) w.hidePopover?.(); btn.popoverTargetElement = ABOUT_PHONE.matches ? null : w; };
ABOUT_PHONE.addEventListener("change", () => { for (const b of document.querySelectorAll(".info > button")) aboutMode(b); });
function aboutSheet(btn, w) {
  let d = aboutSheet.d;
  if (!d) {
    d = aboutSheet.d = phoneSheet("", el("div", {class: "sheet-body pop-text"}));
    d.addEventListener("close", () => {
      const s = d.sgShows;
      if (!s) return;
      const body = d.querySelector(".sheet-body");
      body.removeAttribute("tabindex");
      s.w.append(...body.childNodes);
      s.btn.setAttribute("aria-expanded", "false");
      d.sgShows = null;
    });
  }
  const body = d.querySelector(".sheet-body");
  d.querySelector(".sheet-hd h2").textContent = w.getAttribute("aria-label");
  body.append(...w.childNodes);
  d.sgShows = {btn, w}; d.sgFrom = btn;
  openDialog(d, {as: "sheet"});
  if (body.scrollHeight > body.clientHeight) body.setAttribute("tabindex", "0");
  else body.removeAttribute("tabindex");
  btn.setAttribute("aria-expanded", "true");
}
aboutWire();

/* ---- toasts (#263): toast(text, {action, onAction, actions, timeout}) says that something has happened, with what
   can be done about it, at the foot of the screen on every page: "Saved “Key labs”. · Undo", "Imported 6 lab results ·
   Open Labs · Undo". action and onAction are a button and what it does (an Undo); actions more of them, each
   {text, onClick} or a link {text, href, onClick} (onClick, if any, before the link is followed). An onClick that
   gives back false wasn't done (a question it asked was answered No): the toast stays. A toast with something to do
   (an Undo) stays until it's done, put away or sent away by a fourth (#362: on a touch screen nothing else could keep
   it, and an Undo may be the only way back), or its actions are taken away (#522); one that only says stays at least 10 seconds (timeout, in ms, can only
   make it longer), its time stopping while the pointer is on it or focus is in it. Its close button puts it away, as
   Escape does with focus in it. Alt+N takes focus to the newest toast's first button (not while typing in a field: on a Mac, Option+N types ñ,
   #361); no toast takes focus by itself. Focus that went into the toasts, however it got there, goes back where it
   came from when its toast goes, however it goes (acted on, put away, or sent away by a fourth; to a dialog's first
   control if it came from the dialog itself, #368), and stays on a button while its action runs. Up to three show at once, the newest at the foot; a fourth sends the oldest away.
   They're one region named Notifications (a landmark a screen reader can go to), its list a polite live region, so
   each toast is said once as it appears: its words are said only there, not through announce() as well (a page's own
   line beside it shows them with sayIn's say: false). The region is a popover over the page, in the foot's layer with
   the page's bar (sgFoot, above), clear of which the page scrolls what takes focus; while a modal dialog (not a question) or the drawer is open it's in that dialog's flow, at
   its foot, over nothing in it (liveFollow, above), and its buttons work there. An action that fails says so in the toast,
   which stays. What can't be undone, or touches security, still asks first (ask()). */
/* the screen's foot as one layer (#544): a phone's tabs, the page's bar (sidebar.js's, .sg-bar-foot: fixed there, in
   its column) and above it the toasts over the page, measured as one. What the page takes from it (app.css):
   --sg-foot-bar, the bar's top from the screen's foot, under the toasts; --sg-foot, the layer's top, which the page's
   end scrolls above (the body's padding) and a review's bar (import-jobs.js), sticky in its card, keeps above;
   --sg-room, the scroll padding, the most of those with a gap, so what takes focus is clear of all of them. A review's
   bar in a phone's sheet (drop.js) makes room in that sheet's body (--sg-bar-room). Measured again as any of them,
   or the page, changes size (what's gone from the page let go) and as the window does; sgFoot() asks for it */
const sgFoot = (() => {
  let raf = 0, was = 0;
  const seen = new Set(), ro = new ResizeObserver(() => fit());
  const px = (n, at, v) => v ? placeAt(n, {[at]: Math.ceil(v)}) : n.style.removeProperty(at);
  const fit = () => raf || (raf = requestAnimationFrame(() => {
    raf = 0;
    const html = document.documentElement, bars = [...document.querySelectorAll(".sg-bar")], t = document.getElementById("sgToasts");
    for (const e of seen) if (!e.isConnected) { ro.unobserve(e); seen.delete(e); }
    for (const e of [document.body, t?.firstElementChild, ...bars]) if (e && !seen.has(e)) { seen.add(e); ro.observe(e); }
    // the page's bar, in its column (its box's content, after a sidebar's: main.sets.with-nav's first column), and
    // the toasts over it there; with no bar, still there, never over the sidebar (#550)
    // (only what's drawn: a bar or toasts in a hidden page or a closed popover measure 0, which read as a whole
    // window's foot and padded the page's end by it, the footer left at the screen's top)
    const drawn = e => e.getClientRects().length > 0;
    const bar = bars.find(b => b.matches(".sg-bar-foot") && drawn(b) && !b.closest("dialog")), p = bar ? bar.parentElement : document.querySelector("main.with-nav");
    let l = 0, w = 0;
    if (p) {
      const s = getComputedStyle(p), cols = s.display === "grid" ? s.gridTemplateColumns.split(" ") : [];
      const pl = parseFloat(s.paddingLeft) + (cols.length > 1 ? parseFloat(cols[0]) + parseFloat(s.columnGap) : 0);
      l = p.getBoundingClientRect().left + p.clientLeft + pl; w = p.clientWidth - pl - parseFloat(s.paddingRight);
    }
    px(html, "--sg-bar-l", l); px(html, "--sg-bar-w", w);
    const under = bar ? innerHeight - bar.getBoundingClientRect().top : 0;
    px(html, "--sg-foot-bar", under);
    // the stack as tall as the newest toasts that fit in it whole: none cut at its top to its Undo alone (#550); the
    // older scroll into it, as all do when the newest alone doesn't fit (in a dialog's flow: its own, app.css; the
    // palette's, a quarter of the screen, fitted so too: #570)
    t?.style.removeProperty("max-height");
    if (t?.parentElement.matches("body, dialog.palette")) {
      const s = getComputedStyle(t), pad = parseFloat(s.paddingTop) + parseFloat(s.paddingBottom), gap = parseFloat(getComputedStyle(t.firstElementChild).rowGap);
      const hs = [...t.firstElementChild.children].map(e => e.getBoundingClientRect().height).reverse();
      let h = -gap, k = 0;
      while (k < hs.length && h + gap + hs[k] <= parseFloat(s.maxHeight) - pad) h += gap + hs[k++];
      if (k && k < hs.length) placeAt(t, {"max-height": h + pad});
    }
    const top = Math.max(under, t?.parentElement === document.body && t.querySelector(".sg-toast") && drawn(t) ? innerHeight - t.getBoundingClientRect().top : 0);
    px(html, "--sg-foot", top);
    // a review's bars: the room each takes from the foot of what scrolls, its own height and what's under it
    let room = top && top + 8;
    const sheets = new Map();
    for (const b of bars) if (b !== bar && !b.hidden && b.offsetHeight) {
      const r = b.offsetHeight + (parseFloat(getComputedStyle(b).bottom) || 0) + 8, s = b.closest(".sheet-body");
      if (s) sheets.set(s, Math.max(sheets.get(s) || 0, r + (parseFloat(getComputedStyle(s).paddingBottom) || 0)));
      else if (!b.closest("dialog")) room = Math.max(room, r);
    }
    px(html, "--sg-room", room);
    for (const s of document.querySelectorAll(".sheet-body")) px(s, "--sg-bar-room", sheets.get(s));
    // grown over what has focus (a toast come as focus moved, #387's saved line), that's brought clear of it again, if
    // it fits (not a review's whole card, #281)
    const a = document.activeElement, r = room > was && a?.closest && !a.closest("#sgToasts, .sg-bar, dialog") ? a.getBoundingClientRect() : null;
    if (r && r.height && r.top < innerHeight && r.bottom > innerHeight - room && r.height < innerHeight - room - parseFloat(getComputedStyle(html).scrollPaddingTop))
      a.scrollIntoView({block: "nearest"});
    was = room;
  }));
  addEventListener("resize", fit);
  // a box for text, given focus, is brought into view whole (as far as it fits), clear of all that: the browser
  // brings only its caret's line (#544: My questions, under the toasts but its first line)
  document.addEventListener("focusin", e => {
    const a = e.target;
    if (a.localName === "textarea" && !a.closest("dialog")) requestAnimationFrame(() => {
      if (document.activeElement === a && a.getBoundingClientRect().bottom > innerHeight - parseFloat(getComputedStyle(document.documentElement).scrollPaddingBottom)) a.scrollIntoView({block: "nearest"});
    });
  });
  return fit;
})();
const toast = (() => {
  let region = null, list = null, back = null;
  const make = () => {
    // every page with app.css, where its look is: not sign-in or setup, on auth.css (#1321), which have nothing to report or undo
    if (region || !document.body || !document.querySelector('link[rel=stylesheet][href$="app.css"]')) return;
    list = el("div", {class: "sg-toast-list", "aria-live": "polite", "aria-relevant": "additions"});
    region = el("section", {class: "sg-toasts sg-follow", id: "sgToasts", "aria-label": "Notifications", popover: "manual"}, list);
    document.body.append(region);
    region.showPopover();
    liveFollow();   // into a dialog, if one is open
    sgFoot();   // measured, and watched from now: on the page too, where nothing else asks (Sources, #550)
  };
  make();   // there from the start, as announce()'s lines are: a live region is followed only if it was there first
  if (!region) document.addEventListener("DOMContentLoaded", make);
  // where focus came from into the toasts (Alt+N, Tab or a click), to go back to: not a question asked from a toast
  // (its answer gives focus back to the toast) and not nowhere
  const from = ev => { const r = ev.relatedTarget; if (r && !region.contains(r) && !r.closest("dialog.sg-ask")) back = r; };
  // (a <select> takes no typed text: Alt+N works from one, #368)
  const typing = e => !!e?.closest?.("textarea, [contenteditable]:not([contenteditable=false])") ||
    e?.tagName === "INPUT" && !/^(checkbox|radio|button|submit|reset|range|color|file|image)$/.test(e.type);
  document.addEventListener("keydown", ev => {
    if (!ev.altKey || ev.ctrlKey || ev.metaKey || ev.code !== "KeyN" || !list || !list.lastElementChild || typing(ev.target)) return;
    ev.preventDefault();
    const t = list.lastElementChild;
    if (!region.contains(document.activeElement)) back = document.activeElement;
    t.querySelector("button, a").focus();
  });
  return (text, {action, onAction, actions = [], timeout = 10000} = {}) => {
    make();
    if (!list) { announce(text); return {close() {}, node: null}; }
    if (!action && String(text).includes(SIGNED_OUT)) [action, onAction] = ["Sign in", () => { window.open("login.html", "_blank", "noopener"); }];
    const acts = [...(action ? [{text: action, onClick: onAction}] : []), ...actions];
    const words = el("p", {class: "sg-toast-text", text});
    let left = Math.max(10000, timeout), start = 0, timer = 0, over = false, t = null;
    const gone = () => {
      clearTimeout(timer);
      if (!t.isConnected) return;
      const had = t.contains(document.activeElement);
      t.remove();
      sgFoot();   // the stack refitted (#570, below)
      if (had) {
        // where focus was, or what took its place when the page was drawn again (the same id); else another toast
        let to = !back || back === document.body ? null : back.isConnected ? back : back.id ? document.getElementById(back.id) : null;
        // a dialog itself (a click on its text focuses it): its first control, not the dialog (#368)
        if (to?.tagName === "DIALOG") to = [...to.querySelectorAll("button, a[href], input, select, textarea")].find(c => !c.disabled && c.getClientRects().length) || to;
        if (to) { back = null; to.focus({preventScroll: true}); }
        else list.lastElementChild?.querySelector("button, a").focus();
      }
    };
    const acting = () => !!t.querySelector(".sg-toast-acts");   // (taken away, it only says: #522)
    const run = () => { clearTimeout(timer); if (!acting()) { start = Date.now(); timer = setTimeout(gone, left); } };   // (one to act on stays)
    const pause = () => { if (timer) { clearTimeout(timer); timer = 0; left = Math.max(2000, left - (Date.now() - start)); } };
    const resume = () => { if (!over && !t.contains(document.activeElement)) run(); };
    // its words and its actions in one box, which wraps the actions under the words, and its ✕ beside that box, on the
    // first line: never wrapped onto a line of its own (#389)
    t = el("div", {class: "sg-toast", role: "group", "aria-label": "Notification"},
      el("div", {class: "sg-toast-body"}, words,
      acts.length ? el("div", {class: "sg-toast-acts"}, ...acts.map(a => a.href ? el("a", {class: "btn small", href: a.href, text: a.text, onclick: a.onClick})
        : el("button", {class: "btn small", type: "button", text: a.text, onclick: async ev => {
          // not disabled while it runs (aria-disabled): focus stays on it, to go back from when the toast goes
          const b = ev.currentTarget;
          if (b.getAttribute("aria-disabled") === "true") return;
          b.setAttribute("aria-disabled", "true");
          try { if (await a.onClick() === false) b.removeAttribute("aria-disabled"); else gone(); }   // false: not done (a question answered No)
          catch (e) { b.removeAttribute("aria-disabled"); words.textContent = `${text} ${a.text} didn't work: ${e.message}`; }
        }}))) : null),
      el("button", {class: "btn quiet sg-toast-x", type: "button", "aria-label": "Dismiss", onclick: gone}, icon("x")),
      acts.length ? el("span", {class: "vh", text: " Alt+N goes to it."}) : null);
    // its actions taken away (an Undo done elsewhere: import-jobs.js undoneElsewhere), it only says, so it goes in
    // time as one that only says does (#522: it stayed, over Import history's foot)
    if (acts.length) new MutationObserver((_, o) => { if (!acting()) { o.disconnect(); resume(); } }).observe(t.firstElementChild, {childList: true});
    t.addEventListener("pointerenter", () => { over = true; pause(); });
    t.addEventListener("pointerleave", () => { over = false; resume(); });
    t.addEventListener("focusin", ev => { from(ev); pause(); });
    t.addEventListener("focusout", ev => { if (!t.contains(ev.relatedTarget)) resume(); });
    t.addEventListener("keydown", ev => { if (ev.key === "Escape") { ev.preventDefault(); ev.stopPropagation(); gone(); } });
    while (list.children.length >= 3) list.firstElementChild.sgGone();   // focus in it goes back too
    t.sgGone = gone;
    list.append(t);
    // (the list's ResizeObserver alone missed a fourth the height of the oldest it sent away: the stack's height kept
    // for the toasts before, the newest two cut, #570)
    sgFoot();
    run();
    return {close: gone, node: t};
  };
})();

/* Log out (#391, logOut in util-app.js), said yes to: the page's beforeunload guards stand aside (sgLeaving) */
let sgLeaving = false;
