/* Sanguity · install as a phone app (#56), on every page (after util.js): registers the service worker (sw.js),
   keeps this device's choice about offline records, and deletes the offline copy whenever the sign-in ends.

   Offline records are off unless the person turns them on, per device, under Settings → This device. When on, the
   records page (js/offline.js) keeps one copy of the last profile it loaded: its records (each record's details once it was opened
   on this device, #217), settings, watch data and insurance cards (#1168), never documents (PDFs, pictures) and never another profile's. That copy is outside the server's encryption at rest, so it's
   deleted on sign-out, when the sign-in page is reached (a sign-in that ended), when the sign-in's own end time passes
   (even with no connection), when the option is turned off, and once the person no longer has the profile (#591:
   removed from it, left it or deleted it; still(), whichever page hears it from the server). The lab names picked on Labs go on sign-out and on
   reaching the sign-in page too (#220).

   Why it isn't encrypted on the device: to open offline, the page needs the key without the server, so the key would
   have to be kept on the phone right beside the copy, and anyone who can open the app on the unlocked phone could
   read it either way. What a key from the server would add (a signed-out device holding nothing readable) comes from
   deleting the copy instead. So it's kept plainly, and Settings → This device says who could see it. */
"use strict";
const SgOffline = (() => {
  const CACHE = "sanguity-offline", FLAG = "sg-offline-records";
  const base = new URL("../", document.currentScript.src);   // the app's own folder (this file is in js/)
  const KEY = new URL("offline-copy", base).href;             // the one entry's name in that cache, not an address
  // service workers and the cache need a secure context: HTTPS, or localhost
  const works = () => "serviceWorker" in navigator && "caches" in window && window.isSecureContext;
  const on = () => { try { return works() && localStorage.getItem(FLAG) === "1"; } catch (e) { return false; } };
  const drop = () => "caches" in window ? caches.delete(CACHE).catch(() => false) : Promise.resolve(false);
  // the choice goes with the copy: a phone handed to someone else doesn't keep theirs without asking
  function forget() { try { localStorage.removeItem(FLAG); } catch (e) {} return drop(); }
  function set(want) { try { want ? localStorage.setItem(FLAG, "1") : localStorage.removeItem(FLAG); } catch (e) {} return want ? Promise.resolve() : drop(); }
  async function save(copy) {
    if (!on()) return;
    const c = await caches.open(CACHE);
    await c.put(KEY, new Response(JSON.stringify(copy), {headers: {"Content-Type": "application/json"}}));
  }
  /* the kept copy, or null; one past its sign-in's end, or unreadable, is deleted */
  async function load() {
    if (!("caches" in window)) return null;
    try {
      const r = await caches.match(KEY, {cacheName: CACHE});
      const c = r ? await r.json() : null;
      if (c && c.v === 1 && c.ends > Date.now() / 1000 && c.profile && typeof c.data === "string") return c;
    } catch (e) {}
    await drop();
    return null;
  }
  /* the copy, while its profile is among the person's (profiles: /api/me's, as the server says now); one whose
     profile isn't is deleted (#591: removed from it, left, or deleted) */
  async function still(profiles) {
    const c = await load();
    if (c && !(Array.isArray(profiles) && profiles.some(p => p && p.id === c.profile.id))) { await drop(); return null; }
    return c;
  }
  /* the person's own settings (theme, dates, units: settings/user, the flat {key: value} its saves answer with), into
     a copy's settings, nested as GET .../settings has them (#424); a copy without settings is left as it is */
  function withUser(copy, flat) {
    if (!copy.settings || !flat || typeof flat !== "object") return false;
    const s = JSON.parse(copy.settings);
    for (const [k, v] of Object.entries(flat)) {
      const path = k.split("."), last = path.pop();
      let d = s;
      for (const p of path) d = d[p] = d[p] && typeof d[p] === "object" ? d[p] : {};
      d[last] = v;
    }
    copy.settings = JSON.stringify(s);
    return true;
  }
  /* and back: the person's own of nested settings (a copy's, or a profile's as a save answers them), flat, as GET
     settings/user has them (#428). They're the settings of scope "user" in server/settings.py, the same on every profile */
  const MINE = ["theme", "tone", "inRange", "textSize", "guide", "dates.timeZone", "dates.format", "units", "latest.show", "household.left", "household.start"];
  function mine(s) {
    const flat = {};
    for (const k of MINE) {
      const v = k.split(".").reduce((d, p) => d && typeof d === "object" ? d[p] : undefined, s);
      if (v !== undefined) flat[k] = v;
    }
    return flat;
  }
  // an answer that says the server isn't there: a proxy's, in front of one that's off or restarting (sw.js has the same)
  const down = r => r.status >= 502 && r.status <= 504;
  return {base, works, down, on, set, save, load, drop, forget, still, withUser, mine};
})();

/* (#2141) the worker is registered once the page no longer needs the connection, as its install fetches every file of
   the app: on the records page (the one with early.js) at its ready mark (app.js), or, where that never comes (the
   records not loaded, no profile yet), 10 s after the page has loaded; on every other page once it has loaded */
if (SgOffline.works()) (() => {
  let asked = false;
  const register = () => {
    if (asked) return;
    asked = true;
    navigator.serviceWorker.register(new URL("sw.js", SgOffline.base), {scope: SgOffline.base.pathname})
      .catch(e => console.warn("offline use unavailable:", e.message));
  };
  const onceLoaded = f => { if (document.readyState === "complete") f(); else addEventListener("load", f, {once: true}); };
  if (typeof sgEarlyEnd !== "function") { onceLoaded(register); return; }
  try {   // (buffered: a mark made before this is heard too)
    new PerformanceObserver((list, o) => { if (list.getEntriesByName("sanguity:ready").length) { o.disconnect(); register(); } }).observe({type: "mark", buffered: true});
  } catch (e) {}   // (a browser without it: the 10 s)
  onceLoaded(() => setTimeout(register, 10000));
})();

/* (#220) the lab series picked on Labs, by name (sel in each profile's view, ht-state:<id>, core.js), go at sign-out
   too, with those switched between Chart and Table (labTable, #1764), and the lab name typed in Labs' Latest filter (q in ht-latest:<id>, latest.js, #994); the rest of each (period,
   tab, kinds; Flagged only and what Latest has shown, each result by its place, #1070) is kept */
function forgetPicks() {
  try {
    const keys = [];
    for (let i = 0; i < localStorage.length; i++) { const k = localStorage.key(i); if (k === "ht-state" || k.startsWith("ht-state:") || k.startsWith("ht-latest:")) keys.push(k); }
    for (const k of keys) {
      let s = null;
      try { s = JSON.parse(localStorage.getItem(k)); } catch (e) {}
      if (s && typeof s === "object") for (const name of k.startsWith("ht-latest:") ? ["q"] : ["sel", "labTable"]) delete s[name];
      if (s && Array.isArray(s.shown)) s.shown = s.shown.filter(x => !String(x).includes("|"));   // a result as written, kept before #1070
      if (s && typeof s === "object") localStorage.setItem(k, JSON.stringify(s));
    }
  } catch (e) {}
}
/* (#936) what this browser keeps of a profile (its view on the records page, ht-state:<id>, with the lab names picked;
   Body and activity's options, ht-health:<id> and ht-glucose:<id>; Labs' Latest's filters, ht-latest:<id>, #994; the
   last one picked, ht-profile) goes with it: on its Delete here (profile-card.js), and as any page hears from the
   server which profiles are the person's (nav.js), for those it doesn't list (deleted elsewhere, or left). gone(id) ->
   whether that profile's go */
function forgetProfiles(gone) {
  try {
    const keys = [];
    for (let i = 0; i < localStorage.length; i++) { const k = localStorage.key(i), m = /^ht-(?:state|health|glucose|latest):(\d+)$/.exec(k || ""); if (m && gone(+m[1])) keys.push(k); }
    if (/^\d+$/.test(localStorage.getItem("ht-profile") || "") && gone(+localStorage.getItem("ht-profile"))) keys.push("ht-profile");
    for (const k of keys) localStorage.removeItem(k);
  } catch (e) {}
}
/* (#429) what the sign-in left waiting on the device, for the account or for the next page, goes too, so the next
   person to sign in here doesn't get it: a theme picked offline, to be saved for the account once online (nav.js,
   sg-theme-later), with this browser's stand-in for it meanwhile (ht-theme, while it's the same), and what the
   command palette left the records page to do (palette.js, sg-palette in this tab), the drug whose claims a new tab
   was to open (medications.js, sg-med-claims:<its name>, #1524) and the provider Settings was to open set up
   (providers.js, sg-setup-source:<its name>, #1644), and the medication named in a line waiting to be said (medmine.js
   MM_OFTEN_LOST); and the account's theme as this
   browser keeps it for the first frame (ht-theme-default, util.js applyTheme), as the next account's isn't it (#433),
   with the account's In-range results (ht-inrange, #1108), tone (ht-tone, #1316) and text size (ht-text-size, #1688) */
function forgetWaiting() {
  try {
    const t = localStorage.getItem("sg-theme-later");
    if (t) { localStorage.removeItem("sg-theme-later"); if (localStorage.getItem("ht-theme") === t) localStorage.removeItem("ht-theme"); }
    localStorage.removeItem("ht-theme-default"); localStorage.removeItem("ht-inrange"); localStorage.removeItem("ht-tone"); localStorage.removeItem("ht-text-size");
    for (const k of Object.keys(localStorage)) if (k.startsWith("sg-med-claims") || k.startsWith("sg-setup-source")) localStorage.removeItem(k);
  } catch (e) {}
  delete document.documentElement.dataset.textSize;   // (#1688) the sign-in reached once a session ended isn't drawn at its size
  try { sessionStorage.removeItem("sg-palette"); sessionStorage.removeItem("sanguity-med-often-lost"); } catch (e) {}
}
// signing out (any page's Log out button) or reaching the sign-in or setup page: whatever the device kept is deleted
document.addEventListener("sg:logout", () => { SgOffline.forget(); forgetPicks(); forgetWaiting(); });   // util-app.js's logOut, once it's going ahead (#391)
if (/\/(login|setup)\.html$/.test(location.pathname)) { SgOffline.forget(); forgetPicks(); forgetWaiting(); }

/* Log out without the server (#422: offline, or it didn't answer): what the device kept goes at once (sg:logout),
   and the sign-in on the server is ended once it's reached, never claimed before. Until then every page here goes
   to the sign-in page, which ends it as soon as the server answers (login.js) and says which has happened. */
const SgLogout = (() => {
  const KEY = "sg-logout-later";
  const due = () => { try { return localStorage.getItem(KEY) === "1"; } catch (e) { return false; } };
  const later = () => { try { localStorage.setItem(KEY, "1"); return true; } catch (e) { return false; } };
  async function finish() {   // true: the server's sign-in is ended (or there was none left)
    try { if (!(await api("logout", {method: "POST"})).ok) return false; } catch (e) { return false; }
    try { localStorage.removeItem(KEY); } catch (e) {}
    return true;
  }
  /* (#432) Log out, online or not, asks the other open tabs first (util-app.js logOut): elsewhere() resolves to the names
     of the pages whose own "Leave site?" guards hold something not saved, as they answer within ms (600: a tab busy
     drawing, or a phone's in the background, still answers, #436); once it's going
     ahead, tell() sends them all to the sign-in page (signedOutElsewhere below) */
  const ch = "BroadcastChannel" in window ? new BroadcastChannel("sg-logout") : null;
  function elsewhere(ms = 600) {
    if (!ch) return Promise.resolve([]);
    const id = [...crypto.getRandomValues(new Uint32Array(2))].map(n => n.toString(36)).join(""), names = [];   // (each tab's ask its own)
    const heard = ({data}) => { if (data && data.answer === id) names.push(data.name); };
    ch.addEventListener("message", heard);
    ch.postMessage({ask: id});
    return new Promise(r => setTimeout(() => { ch.removeEventListener("message", heard); r(names); }, ms));
  }
  const tell = () => { try { ch && ch.postMessage({out: true}); } catch (e) {} };
  /* someone has signed in here (login.js): said to the other tabs the same way, with a mark in this browser, another each
     time (nothing of who), for a tab asleep when it was said. Each asks whose sign-in it is (SgIdle shown) */
  const lastIn = () => { try { return localStorage.getItem("sg-signed-in"); } catch (e) { return null; } };
  function signedIn() {
    try { localStorage.setItem("sg-signed-in", String(Math.random())); } catch (e) {}
    try { ch && ch.postMessage({in: true}); } catch (e) {}
  }
  return {due, later, finish, KEY, elsewhere, tell, ch, lastIn, signedIn};
})();
/* and in every tab: one opened meanwhile, and one already open (#429: Log out in another tab, which says so here with
   a storage event, and a message on the channel online or not, #432; or this one shown again, asleep when it was
   said), goes there at once, so no tab keeps the sign-in alive or shows what it had loaded. What it had typed goes,
   as the sign-out was asked for, after this tab was asked about it */
const SG_SIGNED_IN = !/\/(login|setup|share)\.html$/.test(location.pathname);   // a page of a sign-in (not a share link's)
/* (#1501) a page of a sign-in keeps its own address in this tab (sessionStorage), from the app's folder on, for the
   sign-in page to come back to once signed in (login.js askedPage), when this page finds itself signed out. A sign-in
   that ended or was ended (sgSignedOut below, util-app.js logOut) takes it away, so the next person to sign in here
   starts on the records page, not on the last one's page. With it, the account this tab's pages last heard of
   (sg-asked-who, SgIdle heard): one the server ended, found by a page's own request, goes back there only for the
   same account */
if (SG_SIGNED_IN && location.href.startsWith(SgOffline.base.href)) try { sessionStorage.setItem("sg-asked", location.href.slice(SgOffline.base.href.length)); } catch (e) {}
/* a page whose sign-in has ended (Log out elsewhere, idle sign-out): what it shows goes at once, then the sign-in page */
let sgLeft = false;   // (once: a second going there would cut the first off)
function sgSignedOut() {
  if (sgLeft) return;
  sgLeft = true;
  signInUnsure();   // (what the page would still save as it's left isn't sent: SgIdle same)
  try { sgLeaving = true; } catch (e) {}   // (util.js's: the page's "Leave site?" guards stand aside)
  try { sessionStorage.removeItem("sg-asked"); sessionStorage.removeItem("sg-asked-who"); } catch (e) {}
  try { document.body.replaceChildren(); } catch (e) {}
  location.replace(new URL("login.html", SgOffline.base));
}
(function signedOutElsewhere() {
  if (!SG_SIGNED_IN) return;
  const leave = sgSignedOut;
  const go = () => { if (SgLogout.due()) leave(); };
  if (SgLogout.ch) SgLogout.ch.addEventListener("message", ({data}) => {
    if (!data) return;
    if (data.out) return leave();
    if (!data.ask) return;
    const e = new Event("beforeunload", {cancelable: true});   // (as logOut asks its own page)
    dispatchEvent(e);
    if (e.defaultPrevented) SgLogout.ch.postMessage({answer: data.ask, name: document.title.split(" · ")[0].split(": ")[0]});   // "Settings"
  });
  go();
  addEventListener("storage", e => { if (e.key === SgLogout.KEY || e.key === null) go(); });
  document.addEventListener("visibilitychange", () => { if (!document.hidden) go(); });
  addEventListener("pageshow", e => { if (e.persisted) go(); });
})();

/* (#1202) The page itself leaves once its sign-in has ended. The server ends a sign-in at its own length (12 hours, 30
   days) and, with idle sign-out on (Sign-in rules → "Sign out when unused for"), once it's been left unused that long;
   a page left open (Labs on a shared computer) kept showing what it had loaded. Each page of a sign-in hears from
   /api/me (whoever asks it, through util.js api()) when the server will end it, session_left being by the server's
   clock (a device's may be off). Once that time has passed, timer or tab shown again, the page covers what it shows and
   asks the server in the background (not use, #1063), at most 10 s: signed out, or no answer (no connection, a server
   down or hanging), it clears what it shows and goes to the sign-in page (whose page the service worker keeps; with
   something written and not saved, it stays out of sight and asks to sign in again instead, ended() below); only a
   200 for the account the page was loaded for (another tab of the sign-in used it) shows the page again, scrolled and
   focused as it was; one for someone else signed in in this browser since is as a 401. Its own requests the server has counted already, so
   they aren't told again; the person's keys, clicks, touches, wheel and a click into a document's frame are told as
   they happen (one /api/me, which is use), at most once in near() and at once near the end, one not answered told
   again. These asks go past
   offline.js and offline-page.js (the fetch from before they wrap it), as one that fails mid-session says nothing of
   the page's load. Reading inside a document's frame isn't seen (its events stay in it): Sign-in rules' help says so.
   (#1593, WCAG 2.2.1) Two minutes before the end, a dialog says so (warn() below): idle sign-out's end (the server's
   session_idle_end) with Stay signed in, which is use; the sign-in's own end (12 hours, 30 days), which use doesn't
   move, with the time and the way to keep what's written, and OK. Put away, focus is back where it was. */
const SgIdle = (() => {
  if (!SG_SIGNED_IN) return null;
  const quiet = window.fetch.bind(window);
  let end = 0, idle = 0, timer = 0, later = 0, told = 0, owed = false, asking = false, place = null, kept = null;
  let who = 0, named = "";   // the account the page was loaded for; opened from the kept copy, which has no id: its user name
  let seenIn = SgLogout.lastIn(), newIn = false;   // the last sign-in here this page knows of; one since, not yet known whose
  let fixed = true, warnT = 0, warned = null, warnedFor = 0;   // (#1593: whether use moves the end; the warning, and the end it was for)
  const WARN = 120000;
  const near = () => idle ? Math.min(60000, idle / 4) : 60000;   // (as often as main.py _session notes use, at most)
  function heard(j, n = signInLost) {   // n: signInLost as it was asked
    if (!j) return;
    if (j.offline) { if (!who) named = j.user && j.user.username; return; }   // (offline.js answering from the copy: nothing heard from the server)
    if (other(j)) return ended(true);
    if (signInLost <= n) { signInLost = 0; newIn = false; }
    who ||= j.user && j.user.id;
    if (who) try { sessionStorage.setItem("sg-asked-who", String(who)); } catch (e) {}   // (#1501, above)
    idle = ((j.session && j.session.idle_minutes) || 0) * 60000;
    end = typeof j.session_left === "number" ? Date.now() + j.session_left * 1000 : 0;
    fixed = !(idle && j.session_idle_end);
    plan();
  }
  function plan() {
    clearTimeout(timer); clearTimeout(warnT);
    if (!end) return unwarn();
    // (an hour at most: setTimeout's own limit is under a sign-in's longest)
    timer = setTimeout(check, Math.min(3600000, Math.max(0, end - Date.now() + 1000)));
    const w = end - WARN - Date.now();
    if (w <= 0) return warn();
    unwarn();   // (the end moved on: used)
    if (w < 3600000) warnT = setTimeout(warn, w);   // (further off: check's plan() again within the hour)
  }
  /* (#1593) the warning, once for each end (put away, it isn't put up again unless the end moves): a dialog as
     ended()'s, the records still shown behind it, focus on its button */
  function warn() {
    if (kept || document.documentElement.hidden || !end || Date.now() >= end) return;
    if (warned ? warned.fixed === fixed : Math.abs(end - warnedFor) < 10000) return;
    unwarn();
    warnedFor = end;
    const left = Math.max(1, Math.round((end - Date.now()) / 60000));
    const at = typeof fmtTime === "function" ? fmtTime(end) : new Date(end).toLocaleTimeString("en-US", {hour: "numeric", minute: "2-digit"});
    const go = el("button", {class: "btn primary", type: "button", text: fixed ? "OK" : "Stay signed in", onclick: () => {
      unwarn();
      // (a press is use already, told as its pointer or key went down: one /api/me, not two)
      if (!fixed && !asking && Date.now() - told > 5000) tell();
    }});
    const box = el("dialog", {class: "sg-ask", role: "alertdialog", "aria-labelledby": "sgWarnT", "aria-describedby": "sgWarnM"},
      el("form", {method: "dialog"},
        el("h2", {id: "sgWarnT", text: "Your sign-in is about to end"}),
        el("div", {class: "sg-ask-msg", id: "sgWarnM"}, fixed
          ? el("p", {}, `Your sign-in ends at ${at}. What you've written and not saved is kept: `,
            el("a", {href: "login.html", target: "_blank", rel: "noopener", text: "sign in again in a new tab"}), " to save it.")
          : el("p", {text: `Your sign-in ends in ${left} minute${left === 1 ? "" : "s"} if this page isn't used.`})),
        el("div", {class: "sg-ask-acts"}, go)));
    box.addEventListener("close", () => { if (warned && warned.box === box) unwarn(); });   // (Escape)
    warned = {box, fixed, was: document.activeElement};
    document.body.append(box);
    openDialog(box);
    go.focus();
  }
  function unwarn() {
    if (!warned) return;
    const {box, was} = warned;
    warned = null;
    const had = box.contains(document.activeElement);
    if (box.open) box.close();
    box.remove();
    if ((had || document.activeElement === document.body) && was && was.isConnected && was !== document.body) was.focus({preventScroll: true});
  }
  // someone else's sign-in in this browser now (the cookie theirs): this page's isn't good again, whatever it says
  const other = j => !!(j && j.user && (who ? j.user.id !== who : named && j.user.username !== named));
  // who's signed in, asked past offline.js: -> [the answer, what it says], each null for none within 10 s
  async function askMe(bg) {
    const stop = new AbortController(), t = setTimeout(() => stop.abort(), 10000);
    let r = null, j = null;
    try {
      r = await quiet("api/me", {cache: "no-store", credentials: "same-origin", signal: stop.signal, headers: bg ? {"X-Sanguity-Background": "1"} : {}});
      j = r.ok ? await r.json() : null;
    } catch (e) {}
    clearTimeout(t);
    return [r, j && j.user ? j : null];
  }
  /* this page's sign-in may not be its person's any more (util.js signInLost: the server said here that it ended, or
     someone has signed in in another tab): who's signed in now, asked before its next change and as it's shown again. The
     page's own person (-> null): it goes on, with what's typed on it. Someone else, or a page that never heard whose it
     is: it leaves at once, with what's typed. Nobody yet, or a server that can't say: -> that answer, for the change that
     wasn't sent; the page stays. One question for all who ask meanwhile, and another once a sign-in came after it */
  let asked = null;   // {n: signInLost as it was asked, got}
  function same() {
    if (!asked || asked.n !== signInLost) {
      const mine = asked = {n: signInLost, got: askSame(signInLost).finally(() => { if (asked === mine) asked = null; })};
    }
    return asked.got.then(r => r && r.clone());
  }
  async function askSame(n) {
    const no = () => new Response(JSON.stringify({detail: "Not signed in.", code: "not_signed_in"}), {status: 401});
    if (sgLeft) return no();
    const [r, j] = await askMe(true);
    if (signInLost > n) return same();
    if (!r || r.ok && !j) throw new Error(noServer());
    if (!j) return r;
    if (!who && !named) sgSignedOut(); else if (other(j)) ended(true); else { heard(j, n); return null; }
    return no();
  }
  /* shown again, or someone has signed in in another tab (told): out of sight until who it is is answered (the end passed,
     or the question up: check()'s to ask). With no answer after a sign-in, which may be anyone's, it stays out of sight and says so */
  async function shown(told) {
    const last = SgLogout.lastIn();
    if (told || last !== seenIn) { seenIn = last; newIn = true; signInUnsure(); }
    check();
    if (!signInLost || asking || kept) return;
    cover();
    const r = await same().catch(() => ({status: 0}));
    if (asking || kept) return;
    if (newIn && r && r.status !== 401) return ended(false, true);
    newIn = false;   // (its own person, or nobody any more)
    uncover();
  }
  function check() {
    if (asking) return;
    if (kept) return ask(true);   // (shown again, the question up: signed in again elsewhere, perhaps)
    if (!end) return;
    if (Date.now() < end) return plan();
    cover();   // out of sight before the answer: what it shows may be signed out
    ask(true);
  }
  // the kept copy's end (offline.js): as the sign-in's own end, unless the server has said since whose sign-in this is
  function copyOver() {
    SgOffline.load();   // (drops the copy if it's past its end, though the page may stay for what's typed; a newer one, from another tab, stays)
    if (who || asking || kept) return;
    cover();
    ask(true);
  }
  // hiding the page tears its layout down: where it was scrolled to and what had focus are kept, and put back with it
  function cover() {
    unwarn();   // (focus back where it was first: kept below)
    if (kept) return;   // (out of sight already, ended() below: only its question shown)
    const root = document.documentElement;
    if (!root.hidden) place = {at: document.activeElement, x: scrollX, y: scrollY};
    root.hidden = true;
  }
  function uncover() {
    document.documentElement.hidden = false;
    if (kept) {
      kept.box.close(); kept.box.remove(); kept = null;
      for (const n of document.querySelectorAll("body > [data-sg-ended]")) { n.removeAttribute("data-sg-ended"); n.hidden = false; }
    }
    if (!place) return;
    const {at, x, y} = place;
    place = null;
    scrollTo(x, y);
    if (at && at.isConnected && at !== document.body) at.focus({preventScroll: true});
  }
  async function ask(bg) {
    asking = true;
    const n = signInLost, [r, j] = await askMe(bg), out = !!r && r.status === 401;
    asking = false;
    if (signInLost > n) return shown();   // (in doubt since it was asked: asked again)
    if (out) { signInGone(); newIn = false; }   // (the page may stay, asking to sign in again: ended() below)
    if (out || !j && (bg || newIn) || other(j)) return ended(other(j), newIn && !j);
    if (j) { uncover(); heard(j); }
    // a tell not answered: the end known before stands, its check planned again (the end may have passed while it was
    // asked, the check then waiting on it), and the use told again later
    else { owed = true; plan(); }
    if (owed) use();
  }
  /* The sign-in ended (or no answer): with nothing unsaved, the sign-in page. With something written and not saved (the
     page's "Leave site?" guards, as logOut asks them, or what was typed into a dialog that's open: a journal entry, a
     dose's note), it isn't thrown away: what the page shows stays out of sight, the form with it and its text, and the
     page asks to sign in again in another tab; once the server says the sign-in is good again, the page is back as it
     was, to save it. Or it leaves without saving, said so. elsewhere: someone else is signed in here now; unsure: someone
     has signed in, and the server couldn't be asked who: kept out of sight the same way, whatever is on it */
  const typed = new WeakSet();
  addEventListener("input", e => { if (e.isTrusted) typed.add(e.target); }, true);
  function unsaved() {
    const e = new Event("beforeunload", {cancelable: true});
    dispatchEvent(e);
    return e.defaultPrevented || [...document.querySelectorAll("dialog[open] :is(input, textarea)")].some(f => typed.has(f) && f.value.trim());
  }
  function ended(elsewhere, unsure) {
    unwarn();
    if (!kept && (elsewhere && signInLost || !unsure && !unsaved())) return sgSignedOut();   // (someone else's now: what's typed isn't theirs to see)
    if (!document.documentElement.hidden) place ||= {at: document.activeElement, x: scrollX, y: scrollY};   // (a tell's 401)
    document.documentElement.hidden = false;   // (its parts hidden instead, the question beside them)
    if (kept) {
      if (!kept.box.open) openDialog(kept.box);
      return kept.say(unsure ? noServer() : elsewhere ? "Someone else is signed in in this browser now: sign in again as yourself in another tab first."
        : "Still not signed in: sign in again in another tab first.");
    }
    for (const n of document.body.children) if (!n.hidden) { n.hidden = true; n.setAttribute("data-sg-ended", ""); }
    const msg = el("p", {id: "sgEndedS", role: "status"}), say = t => { msg.textContent = t; };
    const go = el("a", {href: "login.html", target: "_blank", rel: "noopener", text: "sign in again in a new tab"});
    const box = el("dialog", {class: "sg-ask", role: "alertdialog", "aria-labelledby": "sgEndedT", "aria-describedby": "sgEndedM"},
      el("form", {method: "dialog"},
        el("h2", {id: "sgEndedT", text: unsure ? "Someone signed in in this browser" : "Your sign-in has ended"}),
        el("div", {class: "sg-ask-msg", id: "sgEndedM"},
          unsure ? el("p", {}, "The server couldn't be reached to check that it's still you. This page, with anything you wrote on it, is kept, "
            + "out of sight, until it can be. If you're signed out, ", go, ", then come back here.")
            : el("p", {}, "What you wrote on this page and haven't saved is kept, out of sight with the rest of the page. To save it, ", go,
              ", then come back here."),
          msg),
        el("div", {class: "sg-ask-acts"},
          el("button", {class: "btn danger", type: "button", text: "Leave without saving", onclick: sgSignedOut}),
          el("button", {class: "btn primary", type: "button", text: unsure ? "Try again" : "I've signed in again", onclick: () => { if (!asking) { say("Checking…"); ask(true); } }}))));
    box.addEventListener("cancel", e => e.preventDefault());   // (Escape: the page stays out of sight)
    // (Chromium lets Escape, or Android's Back, close it after a few prevented: put back, the page has nothing else)
    box.addEventListener("close", () => { if (kept && kept.box === box) { openDialog(box); go.focus(); } });
    document.body.append(box);
    kept = {box, say};
    openDialog(box);
    go.focus();
  }
  function tell() {
    clearTimeout(later); later = 0;
    if (asking) { owed = true; return; }   // (told once that ask is answered)
    owed = false; told = Date.now(); ask(false);
  }
  function use() {
    if (!end || !idle || kept) return;   // (idle sign-out off: use doesn't move the end)
    if (asking) { owed = true; return; }
    if (Date.now() >= end) return check();
    // near the end, at once (a few seconds apart, should the server not answer)
    const wait = told + (end - Date.now() <= near() ? 5000 : near()) - Date.now();
    if (wait <= 0) return tell();
    owed = true;
    clearTimeout(later);
    later = setTimeout(tell, wait);   // (one trailing tell for what came in between)
  }
  apiHeard.push((path, opts, r) => {
    if (!opts.method || opts.method === "GET") r.then(x => { if (x.status === 401) signInGone(); }, () => {});   // (a change's: util.js signedOutAnswer)
    if (path !== "me") return;
    const n = signInLost;
    if (!(opts.headers && opts.headers["X-Sanguity-Background"])) told = Date.now();   // (the page's load: use, as a tell is)
    r.then(x => x.ok ? x.clone().json() : null).then(j => heard(j, n)).catch(() => {});
  });
  for (const t of ["pointerdown", "keydown", "wheel", "touchstart"]) addEventListener(t, use, {capture: true, passive: true});
  // focus moved into a document's frame (a click in it: what's done inside isn't heard here)
  addEventListener("blur", () => setTimeout(() => { if (document.activeElement instanceof HTMLIFrameElement) use(); }));
  document.addEventListener("visibilitychange", () => { if (!document.hidden) shown(); });
  addEventListener("pageshow", e => { if (e.persisted) shown(); });
  if (SgLogout.ch) SgLogout.ch.addEventListener("message", ({data}) => { if (data && data.in) shown(true); });
  else addEventListener("storage", () => { if (SgLogout.lastIn() !== seenIn) shown(); });   // (no channel: the mark, as it changes)
  addEventListener("focus", () => { if (signInLost && !kept) same().catch(() => {}); });   // (two windows side by side: never hidden)
  return {check, same, copyOver};
})();

/* the browser's bar in the app's colours, light or dark, following the page's own theme switch too */
(function themeColour() {
  const metas = [...document.querySelectorAll('meta[name="theme-color"][media]')];
  // a page drawn in the page's own colour carries its cool tone's too (data-cool, #1316), for a person who chose cool
  const apply = () => {
    const {theme: t, tone} = document.documentElement.dataset;
    for (const m of metas) {
      m.dataset.scheme ||= m.media; m.media = !t ? m.dataset.scheme : m.dataset.scheme.includes(t) ? "all" : "not all";
      if (m.dataset.cool) { m.dataset.warm ||= m.content; m.content = tone === "cool" ? m.dataset.cool : m.dataset.warm; }
    }
  };
  apply();
  new MutationObserver(apply).observe(document.documentElement, {attributes: true, attributeFilter: ["data-theme", "data-tone"]});
})();

/* ---------------------------------------------------------------- Settings → This device: offline records on it */
(async function offlineChoice() {
  const box = document.getElementById("offlineRecords");
  if (!box) return;
  const msg = el("span", {class: "msg", role: "status"});
  const input = el("input", {type: "checkbox", role: "switch", id: "offlineOn"});   // a switch (#259)
  const status = async () => {
    if (!SgOffline.works()) { msg.textContent = "Not available at this address: offline use needs HTTPS (or localhost)."; return; }
    if (!SgOffline.on()) { msg.textContent = "Off. Nothing is kept on this device."; return; }
    const c = await SgOffline.load();
    // the time it was loaded in this person's format: dates.js comes after this file. With the page's scripts deferred
    // (#1321) the document isn't "loading" while they run, so wait for dates.js itself: DOMContentLoaded comes after every script
    if (typeof datesReady !== "function") await new Promise(r => document.addEventListener("DOMContentLoaded", r, {once: true}));
    await datesReady();
    msg.textContent = c ? `On. Kept: the records in ${plainText(c.profile.name)}, loaded ${fmtDT(c.loaded)}.`
      : "On. Open your records once and they'll be kept for offline viewing.";
  };
  input.checked = SgOffline.on();
  input.disabled = !SgOffline.works();
  // at once, with an Undo (#272): off deletes the copy, which comes back once records are opened again
  const turn = async on => { await SgOffline.set(on); input.checked = on; status(); };
  input.onchange = async () => {
    const on = input.checked;
    await turn(on);
    toast(on ? "Offline records are on for this device." : "Offline records are off for this device: its copy is deleted.",
      {action: "Undo", onAction: () => turn(!on)});
  };
  box.replaceChildren(   // the card's head (#494: a line of hint, its ⓘ), then a setting row (#286, util.js): its name, the switch
    el("h2", {text: "Offline records on this device"}),
    el("p", {class: "hint", text: "A copy of the last profile you opened, to read its records here without a connection."}),
    aboutWords("Sanguity opens from your home screen without a connection either way. With this on, this device also keeps a copy of " +
      "the last profile you opened, read-only, with the time it was loaded. A record's details, such as a result's values or a claim's " +
      "lines, are kept once you've opened it on this device.",
      "It holds that one profile's records, settings, watch data and insurance cards, never documents or other profiles. It's deleted when you sign " +
      "out, when your sign-in ends, and when you turn this off."),
    setRow(el("p", {class: "set-row-name", text: "A copy on this device"}),
    // the warning before turning it on stays in full (#280), beside the switch
    [el("p", {class: "howto", text: "That copy isn't encrypted the way records on the server are: anyone who can use this device while " +
      "it's unlocked could open it. Leave it off on a shared device."}),
    el("label", {class: "check switch"}, input, " Keep records for offline viewing on this device"),
    el("div", {class: "row"}, msg)]));
  status();
})();

/* ---------------------------------------------------------------- installing on this device
   Chrome, Edge and Samsung Internet (Android and desktop) offer an install prompt the page may open from a button
   (beforeinstallprompt); iPhone and iPad have no prompt, so the page says where Safari's Add to Home Screen is. The
   header's Install app button shows only while the browser offers that prompt; Settings → This device always says how,
   or why not here (a plain-HTTP address), or that this is the installed app already. */
const SgInstall = (() => {
  let prompt = null;
  const listeners = new Set();
  const changed = () => listeners.forEach(f => f());
  addEventListener("beforeinstallprompt", e => { e.preventDefault(); prompt = e; changed(); });
  addEventListener("appinstalled", () => { prompt = null; changed(); });
  const installed = () => matchMedia("(display-mode: standalone)").matches || navigator.standalone === true;
  // iPadOS reports itself as a Mac: one with touch is an iPad
  const ios = () => /iPhone|iPad|iPod/.test(navigator.userAgent) || (/Macintosh/.test(navigator.userAgent) && navigator.maxTouchPoints > 1);
  async function install() {
    if (!prompt) return "unavailable";
    const p = prompt; prompt = null;
    p.prompt();
    const r = await p.userChoice.catch(() => ({outcome: "dismissed"}));
    changed();
    return r.outcome;   // "accepted" or "dismissed"
  }
  return {installed, ios, install, can: () => !!prompt, onChange: f => listeners.add(f)};
})();

(function headerButton() {
  const b = document.getElementById("installBtn");
  if (!b) return;
  const show = () => { b.hidden = !SgInstall.can() || SgInstall.installed(); };
  b.onclick = () => SgInstall.install();
  SgInstall.onChange(show);
  show();
})();

(function installCard() {
  const box = document.getElementById("installApp");
  if (!box) return;
  const msg = el("span", {class: "msg", role: "status"});
  const body = el("div");
  function draw(https) {
    let parts;
    if (SgInstall.installed()) {
      parts = [el("p", {class: "hint", text: "You're using the installed app on this device. To remove it, delete it from the home screen like any other app."})];
    } else if (!window.isSecureContext) {
      parts = [el("p", {class: "hint", text: "Browsers only install from an HTTPS address, and this page uses plain HTTP."}),
        https ? el("p", {}, "Open ", el("a", {href: https + location.pathname, text: https}),
          " on this device, sign in, and come back here.")
          : el("p", {class: "hint", text: "Ask whoever runs this Sanguity for its HTTPS address."})];
    } else if (SgInstall.can()) {
      const btn = el("button", {class: "btn", type: "button", text: "Install on this device"});
      btn.onclick = async () => {
        const r = await SgInstall.install();
        msg.textContent = r === "accepted" ? "Installed. Open Sanguity from your home screen or app list." : r === "dismissed" ? "Not installed." : "";
        draw(https);   // the prompt is used up: drawn again without the button, keeping this answer
      };
      parts = [el("p", {class: "hint", text: "Adds Sanguity to this device's home screen or app list, with its own icon and window."}),
        el("div", {class: "row"}, btn, msg)];
    } else if (SgInstall.ios()) {
      parts = [el("p", {class: "hint", text: "On iPhone and iPad, Safari installs it:"}),
        el("ol", {class: "install-steps"},
          el("li", {text: "Tap the Share button (the square with an arrow pointing up), at the bottom or top of the screen."}),
          el("li", {text: "Scroll down and tap Add to Home Screen, then Add."}),
          el("li", {text: "Open Sanguity from its new icon. You'll be asked to sign in there once."}))];
    } else {
      parts = [el("p", {class: "hint", text: "Look in your browser's menu for Install app, Install Sanguity or Add to Home screen. " +
        "Chrome and Edge show an install button here when they're ready; Firefox on a computer can't install web apps."})];
    }
    // the last answer stays when the card is drawn again (a used prompt is gone, so the button is too)
    const more = [...parts.slice(1), ...(SgInstall.can() || !msg.textContent ? [] : [el("div", {class: "row"}, msg)])];
    // the card's head a line of hint (#494), then a setting row (#286) where there's more than words
    body.replaceChildren(parts[0], ...(more.length ? [setRow(el("p", {class: "set-row-name", text: "How to install"}), more)] : []));
  }
  box.replaceChildren(el("h2", {text: "Install on this device"}), body);
  let https = null;
  draw(https);
  SgInstall.onChange(() => draw(https));
  if (!window.isSecureContext) fetch("api/me", {credentials: "same-origin"}).then(r => r.ok ? r.json() : {}).then(j => { https = j.https_address || null; draw(https); }).catch(() => {});
})();
