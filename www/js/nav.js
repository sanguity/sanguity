/* Sanguity · the top bar on every signed-in page (after util.js, pwa.js, util-app.js and groups.js, before the page's own script).

   The same on every page (#264), a row only on a phone: the brand (back to the records), the profile menu (its own page, "<name>'s profile",
   #1166, and its Emergency card; Sources; switch profile; New profile), the records tabs as links, then two menus. Add:
   today's (a dose, a journal entry, a home reading) and records in (what's waiting for you, #283; upload, connect, type
   in, a Health Link). The person's own menu: Settings (#991: yours and, for admins, the server's, in
   one page; "backups late" beside it for an admin: nav.js asks the API itself, #200), Getting started (the first-run
   guide, #199), Help (#1689), the light/dark toggle, log out. The items keep the ids the pages
   already use (#importLink, #journalBtn, #settingsLink, #theme, #logout, #who, #profile, #tab-labs), so each page's
   script sets them up as before; nav.js only builds the bar and its menus (menuWire, below), and sets up the two that
   are the same on every page itself, the light/dark toggle and Log out. At 1100 px or wider the
   bar is a sidebar down the left instead (SIDE, below; app.css), with Manage's links too, and from 701 to 1099 px that
   sidebar narrowed to a rail of icons (RAIL, #1272). On a phone it's a row, the tabs at the screen's foot. (More, and
   its Edit tabs…, only on a phone: in the rail and the sidebar Tabs is reached from the profile's page, Manage's
   Profile, under Dashboard.)

   <header class="topbar" data-profile> gets the bar; data-profile says the page fills the profile menu itself
   (SgNav.profiles). Anything already in it (the records page's Install app button) stays, before the menus. */
"use strict";
/* A menu (#191, #261): a button and its list of [role^=menuitem] items (tabindex -1, replaceable while it's closed),
   for every menu in the app: the top bar's Add and your menu, the records bar's More… periods, the Timeline's kind
   menus and Settings' row menus. The list is a popover="auto": the browser opens and closes it from its button, and
   closes it on a click elsewhere, on Escape or when another menu opens, so no page writes that itself. app.css places
   it under its button (CSS anchor positioning, where the browser has it; menuPlace() below where it doesn't), fading
   in. This keeps the rest: the button's aria-expanded; Enter, Space or the down arrow on the button opens it on its
   first item; the arrow keys, Home and End move through it; Tab leaves it, closed; and when it closes with focus
   inside it (Escape, an item picked), focus goes back to the button, unless the item sent it somewhere else.
   m is {btn, list, wrap?, onOpen?, text?}; menuWire(m) gives it open() and close(), and returns it (SgNav.menu). With
   text, the list is words rather than items (Labs' Legend and ⓘ, #279): the button opens and closes it as any button
   does, and focus stays on it. */
/* (#1405) what a bug report needs, one line, built when asked for and sent nowhere: the version, the browser and the
   system, the screen and window, light or dark, and the text size as a percent of the browser's 16 px */
function bugDetails(label, stage) {
  const ua = navigator.userAgent, brands = navigator.userAgentData?.brands?.filter(b => !/not.?a.?brand/i.test(b.brand)) || [];
  const found = [[/Edg\/([\d.]+)/, "Edge"], [/OPR\/([\d.]+)/, "Opera"], [/Firefox\/([\d.]+)/, "Firefox"], [/(?:Chrome|CriOS)\/([\d.]+)/, "Chrome"], [/Version\/([\d.]+).*Safari/, "Safari"]]
    .map(([re, name]) => ua.match(re) && `${name} ${ua.match(re)[1]}`).find(Boolean);
  const browser = found || (brands.length ? `${brands.at(-1).brand} ${brands.at(-1).version}` : "an unknown browser");
  const os = [[/Windows/, "Windows"], [/Android/, "Android"], [/iPhone|iPad|iPod/, "iOS"], [/Mac OS X|Macintosh/, "macOS"], [/CrOS/, "ChromeOS"], [/Linux/, "Linux"]]
    .find(([re]) => re.test(ua))?.[1] || "an unknown system";
  const dark = document.documentElement.dataset.theme ? document.documentElement.dataset.theme === "dark" : matchMedia("(prefers-color-scheme: dark)").matches;
  const text = Math.round(parseFloat(getComputedStyle(document.documentElement).fontSize) / 16 * 100);
  return [`Sanguity ${label}${stage ? " " + stage : ""}`, `${browser} on ${os}`, `screen ${screen.width}×${screen.height}, window ${innerWidth}×${innerHeight}`,
    dark ? "dark" : "light", `text ${text}%`].join(" · ");
}
/* (#1974) a profile's initials: the first letter or digit of the first and last word that have one, uppercased; or the
   first emoji of an all-emoji name; or "?" */
function profileInitials(name) {
  const text = plainText(name).trim();
  const words = text.split(/\s+/).map(w => w.match(/[\p{L}\p{N}]/u)?.[0]).filter(Boolean);
  if (words.length) return (words.length > 1 ? [words[0], words.at(-1)] : words).join("").toUpperCase();
  const parts = typeof Intl?.Segmenter === "function"
    ? [...new Intl.Segmenter(undefined, {granularity: "grapheme"}).segment(text)].map(x => x.segment)
    : [...text];
  return parts.find(g => /(?:\p{Extended_Pictographic}|\p{Regional_Indicator})/u.test(g)) || "?";
}
function menuWire(m) {
  const {btn, list} = m, its = () => [...list.querySelectorAll("[role^=menuitem]")].filter(x => !x.hidden);
  list.removeAttribute("hidden");
  list.popover = "auto";
  btn.popoverTargetElement = list;   // a click toggles it, and a click on its own button isn't one "elsewhere"
  const isOpen = () => list.matches(":popover-open");
  m.open = () => { if (!isOpen() && list.isConnected) list.showPopover({source: btn}); };
  m.close = () => { if (isOpen()) list.hidePopover(); };
  let leaving = false;
  // placed before it's drawn, and again while open as the page scrolls or resizes (#356); a list taken out of the page
  // while open closes with no beforetoggle, so then its listeners go at the next scroll or resize (#450)
  const follow = () => { if (list.isConnected) return menuPlace(m); removeEventListener("scroll", follow, {capture: true}); removeEventListener("resize", follow); };
  list.addEventListener("beforetoggle", ev => {
    const on = ev.newState === "open";
    btn.setAttribute("aria-expanded", String(on));
    if (on) {
      menuPlace(m);
      addEventListener("scroll", follow, {capture: true, passive: true});
      addEventListener("resize", follow);
    } else {
      removeEventListener("scroll", follow, {capture: true});
      removeEventListener("resize", follow);
    }
    if (!on && !leaving && list.contains(document.activeElement)) btn.focus({preventScroll: true});
    leaving = false;
  });
  list.addEventListener("toggle", ev => { if (ev.newState === "open") m.onOpen?.(); });
  btn.addEventListener("keydown", ev => {
    if (m.text) return;   // words, not items (Labs' Legend and ⓘ, #279): Enter and Space are the button's own, opening and closing it
    if (ev.key !== "ArrowDown" && ev.key !== "Enter" && ev.key !== " ") return;
    ev.preventDefault();
    m.open();
    if (!m.sheet) its()[0]?.focus();   // a sheet opens on its picked item (menuSheet, below)
  });
  list.addEventListener("keydown", ev => {
    const all = its(), i = all.indexOf(document.activeElement);
    const to = {ArrowDown: all[(i + 1) % all.length], ArrowUp: all[(i - 1 + all.length) % all.length], Home: all[0], End: all.at(-1)}[ev.key];
    if (to) { ev.preventDefault(); to.focus(); }
    else if (ev.key === "Tab" && !m.sheet) { leaving = true; m.close(); }   // on to what's next, not back to the button (a sheet keeps it, below)
  });
  list.addEventListener("click", ev => { if (ev.target.closest("[role^=menuitem]")) setTimeout(m.close); });
  return m;
}
/* where a menu opens (#356, #357), from where its button is now. Everywhere: how tall it may be, the larger of the room
   under its button and over it (6 px from the button, 8 px from the screen's edge), so it fits on one side or the
   other, scrolling inside if it must; app.css's anchor positioning (or the rest of this) puts it there. Without CSS
   anchor positioning (app.css, @supports not (anchor-name: --a)) the rest is worked out here: under its button, or
   over it where there's no room under and there is over; 8 px inside the screen sideways, its right edge on the
   button's when that's on the right. Called as it's about to open, before it's drawn (measured shown, unseen, for a
   moment), and while it's open as the page scrolls or the window changes size. */
function menuPlace(m) {
  const {btn, list} = m, r = btn.getBoundingClientRect(), vw = document.documentElement.clientWidth, vh = document.documentElement.clientHeight;
  const below = Math.floor(vh - r.bottom - 14), above = Math.floor(r.top - 14);
  placeAt(list, {"--menu-room": Math.max(below, above, 40)});   // util.js; at least about one item
  if (CSS.supports("anchor-name: --a")) return;
  list.classList.add("sg-measure");   // shown (unseen) to be measured, if it isn't yet
  const w = list.offsetWidth, h = list.offsetHeight;
  list.classList.remove("sg-measure");
  const right = r.left + r.width / 2 > vw / 2;
  const left = Math.max(8, Math.min(right ? r.right - w : r.left, vw - 8 - w));
  const top = h <= below || below >= above ? r.bottom + 6 : r.top - 6 - h;
  placeAt(list, {"--menu-top": top, "--menu-left": left});
}
/* what's waiting for you on a profile (#283), from its jobs in state "preview" (GET .../jobs?state=preview) and its
   connections (GET .../connections): each import left at its preview to save or cancel, {job, conn} (conn: the portal
   whose first pull it is, or null), newest first, then each portal that needs you, {conn}: its access ended, or it
   stopped syncing; not an import with nothing in it (sgNothing). Kept for the getting-started guide (guide.js); Add's
   count and Sources' Waiting for you read the server's list instead (GET .../look and .../look/count, server/look.py,
   whose look.nothing is sgNothing's rule) */
function sgWaiting(jobs, conns) {
  const cs = (conns && conns.connections || []).filter(c => c.state !== "disconnected");
  return [...(jobs || []).filter(j => j.state === "preview" && !sgNothing(j)).map(job => ({job, conn: cs.find(c => c.first_job === job.id) || null})),
    ...cs.filter(c => c.state === "needs reconnect" || c.warning).map(conn => ({conn}))];
}
/* a preview with nothing in it, new or already here (#534: an upload of cycle records only, once tracking is turned
   off): its review says so (import-jobs.js), and it isn't waiting for anyone */
const sgNothing = j => j.new === false && !j.stale && !j.choices && !j.columns && !(j.possible || []).length
  && !((j.scan?.rows || []).length || (j.scan?.unread || []).length)   // (a scanned read's values and lines not read are to check: #1672)
  && !["events", "results", "other"].some(k => (j.duplicates || {})[k]) && !Object.values((j.duplicates || {}).watch || {}).some(n => n > 0);
/* whether some of a preview is in the profile already, by its duplicates; and whether its choice left its dates, which
   can be read either way, with no one answer: the rows with such dates aren't read (sources-waiting.js, import-jobs.js) */
const sgHere = j => [...["events", "results", "other"].map(k => (j.duplicates || {})[k]), ...Object.values((j.duplicates || {}).watch || {})].some(n => n > 0);
const sgDatesAsked = j => !!j.choice && (j.choices?.lists || []).some(l => l.key === "dates") && (j.choice.applied?.dates || []).length !== 1;
/* the top bar's Search (#273): opens the command palette (palette.js wires it, and puts the keys that open it too in
   its tip). An icon, its name said. Hidden with the rest of the bar by lock() */
function barSearch() {
  // its word and keys are shown only in the sidebar (SIDE, below: "Search records") and the rail ("Search"); its name the
  // longer, holding either word it shows
  const mac = /Mac|iP(hone|ad|od)/.test(navigator.platform || "");
  return el("button", {class: "iconbtn bar-search", type: "button", id: "barSearch", "aria-label": "Search records", "aria-haspopup": "dialog", "data-tip": "Search"},
    icon(sgIcon("search")), el("span", {class: "bar-search-word", "aria-hidden": "true", text: "Search"}, el("span", {class: "bar-search-more", text: " records"})),
    // the keys drawn from data-key by app.css, not as the button's text: axe counts even hidden text as what the button
    // shows (label-content-name-mismatch), and the keys aren't its name; they're said by aria-keyshortcuts (palette.js)
    el("kbd", {class: "bar-search-key", "aria-hidden": "true", "data-key": mac ? "⌘K" : "Ctrl K"}));
}
/* ---- phones (#268, #269): at 700 px or narrower the top bar's menus, the records bar's period and the Timeline's
   filters open as sheets from the foot of the screen (openDialog's, util.js: #262), in reach of a thumb, the screen's
   width, swiped down by their grab handle or their heading, or closed with Escape or their ✕. */
const PHONE = matchMedia("(max-width:700px)");
/* ---- a wide screen (1100 px or wider): the top bar is a sidebar down the left instead (app.css), every tab in it
   one under another, so none goes under More; the bar takes no height over the page (--bar-h 0), and Search comes
   after the profile menu, as it's seen. The width matches app.css's. */
const SIDE = matchMedia("(min-width:1100px)");
/* ---- a tablet or a narrow laptop window (701 to 1099 px, #1272): the sidebar narrowed to a rail (app.css), each tab and
   Manage's link an icon with a short name under it, so every one is there and none goes under More; the profile menu's
   button the profile's initial. As the sidebar, it takes no height over the page (--bar-h 0). The widths match
   app.css's. */
const RAIL = matchMedia("(min-width:701px) and (max-width:1099px)");
const barSide = () => SIDE.matches || RAIL.matches;   // the bar a column down the left, wide or a rail
/* a sheet: its heading and ✕ (the heading a handle to swipe it down by, as its grab bar is), then kids; kept in the page
   (closed) for openDialog(d, {as: "sheet"}). -> the <dialog> */
function phoneSheet(title, ...kids) {
  const id = "sheet" + (phoneSheet.n = (phoneSheet.n || 0) + 1);
  const d = el("dialog", {class: "sheet", "aria-labelledby": id},
    el("div", {class: "sheet-hd", "data-grab": ""}, el("h2", {id, text: title}),
      el("button", {class: "btn quiet sheet-x", type: "button", "aria-label": "Close", onclick: () => d.sgDismiss ? d.sgDismiss() : d.close()}, icon("x"))), ...kids);
  document.body.append(d);
  return d;
}
/* a menu (menuWire's m) that's a sheet on a phone and its popover wider, changing as the window does: the same list,
   moved into the sheet, the items worked the same way (the arrow keys, Home and End; Tab on to what follows in the
   sheet, not out of it); opened on its picked item, or its first (m.first: always its first, as its popover); closed
   when one is picked. extra: what the sheet has under the menu (the period's date boxes). -> m */
function menuSheet(m, title, ...extra) {
  const {btn, list} = m, pop = {open: m.open, close: m.close}, home = list.parentNode;
  const body = el("div", {class: "sheet-body"}, ...extra), d = phoneSheet(title, body);
  d.sgFrom = btn;   // where ask() sends focus back once the sheet has gone (Log out, util.js)
  d.addEventListener("close", () => btn.setAttribute("aria-expanded", "false"));
  btn.addEventListener("click", () => { if (m.sheet) d.open ? d.close() : m.open(); });
  const sheet = () => {
    m.open = () => {
      if (d.open || !btn.isConnected) return;
      openDialog(d, {as: "sheet"});
      btn.setAttribute("aria-expanded", "true");
      m.onOpen?.();
      const its = [...list.querySelectorAll("[role^=menuitem]")].filter(x => !x.hidden);
      ((!m.first && its.find(x => x.getAttribute("aria-checked") === "true")) || its[0])?.focus();
    };
    m.close = () => d.close();
  };
  function mode() {
    if (m.sheet === PHONE.matches) return;
    m.sheet = PHONE.matches;
    if (m.sheet) {
      pop.close();
      list.removeAttribute("popover");
      btn.popoverTargetElement = null;
      body.prepend(list);
      sheet();
    } else {
      d.close();
      home.append(list);
      list.popover = "auto";
      btn.popoverTargetElement = list;
      Object.assign(m, pop);
    }
    btn.setAttribute("aria-haspopup", m.sheet ? "dialog" : "menu");
  }
  PHONE.addEventListener("change", mode);
  mode();
  return m;
}
/* New profile is offered only to someone who may create one on this server (#1001, the owner's decision): /api/me's
   may_create_profiles (Settings → Install → Accounts and sign-in → Sign-in rules: admins only, or everyone signed in). The profile
   menu's (and so the palette's), the records page's empty state (app.js) and each [data-np] of a page: "offer" shown
   to who may, "ask" (ask an admin) to who may not. The server refuses the rest (403). Only once /api/me says so: the
   profile menu's is hidden until then (#1050: it showed to a member while /api/me was slow) */
const sgMayNew = me => me?.may_create_profiles === true;
/* the way back to the records: this browser's last profile (ht-profile) named, so Start on Household doesn't send it to Household; ./ when none */
const sgRecordsHref = () => {
  let id = ""; try { id = localStorage.getItem("ht-profile") || ""; } catch (e) {}
  return /^\d+$/.test(id) ? "./?profile=" + encodeURIComponent(id) : "./";
};
const SgNav = (() => {
  const header = document.querySelector("header.topbar");
  if (!header) return {sync() {}, lock() {}, profiles() { return null; }, profile() { return null; }, layout() { return {}; }, fit() {}, waited() {}, synced() {}, carry() {}, menu: menuWire, TABS: []};
  const svgLogo = header.querySelector(".brand-name");
  const onRecords = !!document.getElementById("view-overview"), page = location.pathname.split("/").pop() || "index.html";

  /* the brand: a link back to the records, except on the records page itself */
  if (svgLogo && !onRecords) {
    const a = el("a", {class: "brand-link", href: sgRecordsHref(), "data-tip": "Back to your records"});
    a.append(...svgLogo.childNodes);
    svgLogo.append(a);
  }

  const items = m => [...m.list.querySelectorAll("[role^=menuitem]")].filter(x => !x.hidden);   // menuitem, menuitemradio (#191)
  const caret = () => el("span", {class: "menu-caret", "aria-hidden": "true"}, icon("chevron-down"));
  function menu(id, label, ico, entries) {
    const btn = el("button", {class: "iconbtn menu-btn", type: "button", id: id + "Btn", "aria-haspopup": "menu", "aria-expanded": "false",
      "aria-controls": id + "List"}, ico ? el("span", {class: "menu-ico", "aria-hidden": "true"}, icon(sgIcon(ico))) : null, label ? el("span", {class: "menu-word", text: label}) : null);
    const list = el("div", {class: "menu-list", id: id + "List", role: "menu", "aria-labelledby": id + "Btn"}, ...entries);
    for (const x of list.querySelectorAll("[role^=menuitem]")) x.tabIndex = -1;
    return menuWire({btn, list, wrap: el("div", {class: "menu", id}, btn, list)});
  }
  /* each item with its icon before its words (#354), hidden from assistive technology; a link to the page you're on
     says so (aria-current: Settings, to its You part, on Settings, #991). ico: the place's key in groups.js's one list
     of icons (sgIcon, #399) */
  const link = (href, ico, text, attrs = {}) => el("a", {class: "menu-item acct", role: "menuitem", href,
    "aria-current": href.split(/[?#]/)[0] === page ? "page" : null, ...attrs}, icon(sgIcon(ico)), text);
  const action = (id, ico, text, attrs = {}) => el("button", {class: "menu-item", role: "menuitem", type: "button", id, ...attrs}, icon(sgIcon(ico)), text);
  const sep = () => el("div", {class: "menu-sep", role: "separator"});
  const head = text => el("div", {class: "menu-head", "aria-hidden": "true", text});
  const group = (label, ...kids) => el("div", {role: "group", "aria-label": label}, head(label), ...kids);

  /* ---- the profile menu (#170, #264): the profile shown, by name and your role; in it, the other profiles shared
     with you (your role in each), this profile's own pages and New profile. The choice itself is kept in a hidden
     <select id="profile">, so the pages' scripts read its value and follow its "change" as they did when it was the
     picker; a page that stops the change (Settings, with changes not saved, #210) leaves it as it was. The page fills
     it once it knows who's signed in, SgNav.profiles(list, want); on a page that isn't about a profile (Account,
     Admin: no data-profile) nav.js does. The choice is this browser's (ht-profile) and the address's (?profile=2,
     when the address names one). */
  const ROLE = {owner: "owner", editor: "editor", viewer: "view only"};
  let pick = header.querySelector("#profile");
  if (pick) pick.remove(); else pick = el("select", {id: "profile", "aria-label": "Profile"});
  pick.className = "";
  pick.hidden = true;
  const prof = menu("profileMenu", "", "", []);
  prof.btn.classList.add("profile-btn");
  const radios = el("div", {role: "group", "aria-label": "Switch profile"}), rSep = sep();
  // (#1166, the owner's decision) its own page first, "<name>'s profile" (everything about it: About, Dashboard and
  // labs, Sharing; Settings' This person and the Sharing page before), its Emergency card one tap away (#1126: About's
  // group there), then Sources, the profiles to switch to, and New profile
  const pageLink = link("sharing.html", "sharing", "Profile", {id: "sharingLink"});
  const pLinks = [pageLink, link("sharing.html#emergency", "sharing/emergency", "Emergency card", {id: "emergencyLink", "aria-current": null}),
    link("sources.html", "sources", "Sources", {id: "sourcesLink"})];
  // (household 3, #1669) Household first, for an account on two or more profiles that aren't the demo (draw)
  const hhLink = link("household.html", "household", "Household", {id: "householdLink"}), hhSep = sep();
  hhLink.hidden = hhSep.hidden = true;
  const npSep = sep(), npLink = link("guide.html?new", "sharing/newProfile", "New profile", {id: "newProfileLink"});
  npSep.hidden = npLink.hidden = true;   // (until /api/me says this person may: sgMayNew)
  /* (#1677) no other profile shared with this account: where they'd be listed, how someone else's comes to be here (their
     owner shares it), with the username they'd share it with (/api/me). The menu's description, no item: the arrows
     pass it by, as the version line (#1740) */
  const alone = el("div", {class: "menu-say", id: "switchAlone", hidden: ""});
  let myName = "";
  function sayAlone() {
    alone.hidden = !(known.length === 1 && myName && !sgDemo());
    alone.textContent = alone.hidden ? "" : `Looking for someone else's records? Their owner can share them with you; your username is ${myName}.`;
    if (alone.hidden) prof.list.removeAttribute("aria-describedby"); else prof.list.setAttribute("aria-describedby", alone.id);
    rSep.hidden = known.length < 2 && alone.hidden;
  }
  prof.list.append(hhLink, hhSep, ...pLinks, rSep, radios, alone, npSep, npLink);
  for (const x of items(prof)) x.tabIndex = -1;
  const wrap = el("div", {class: "profile-pick", id: "profilePick", hidden: ""}, prof.wrap, pick);
  svgLogo.after(wrap);
  // before the page's own "change" listeners, so a page that reloads (the records page) opens the new one
  pick.addEventListener("change", () => remember(pick.value), true);
  document.addEventListener("change", ev => { if (ev.target === pick) draw(); });
  prof.list.addEventListener("click", ev => {
    const b = ev.target.closest("[data-pid]");
    if (!b || b.getAttribute("aria-disabled") === "true") return;
    prof.close();   // first, so focus is back on its button before the page follows the change
    if (pick.value === b.dataset.pid) return;
    pick.value = b.dataset.pid;
    pick.dispatchEvent(new Event("change", {bubbles: true}));
    draw();
  });
  /* this browser's last profile, and the page's own address (#415: always, not only when it named one, so a page
     opened at / keeps its profile on a reload after another browser tab has switched) */
  function remember(id) {
    try { localStorage.setItem("ht-profile", String(id)); } catch (e) {}
    const bl = document.querySelector("a.brand-link"); if (bl) bl.setAttribute("href", sgRecordsHref());
    const q = new URLSearchParams(location.search);
    if (q.get("profile") === String(id)) return;
    q.set("profile", id);
    try { history.replaceState(history.state, "", location.pathname + "?" + q + location.hash); } catch (e) {}
  }
  let known = [], locked = false;
  // the bar fitted again as its name's box changes: its height follows the text size, which the bar's observers (below)
  // can miss, nothing in the bar changing width with it (#832: at 360 px, text from 130% to 150% left the name cut
  // short of its floor, never on its own row)
  const nameSeen = new ResizeObserver(() => requestAnimationFrame(fit));
  /* the button and the menu for the profile chosen now (the select's value): its name and role; the others to switch
     to (not while the select is disabled: offline, or a save under way); its pages' and the tabs' addresses */
  function draw() {
    const p = known.find(x => String(x.id) === pick.value);
    wrap.hidden = tabs.hidden = sideSrc.hidden = sideProf.hidden = moreSrc.hidden = moreProf.hidden = !p || locked;   // no profile left (#501: after Leave): no records tabs either
    if (sgDemo()) sideSrc.hidden = moreSrc.hidden = true;   // (demo mode) sources.html isn't served
    sync();   // Add, by your role on it (#401)
    waitingFor(p);   // and what's waiting for you there (#283)
    canEditTabs(p);
    hhLink.hidden = hhSep.hidden = sideHh.hidden = moreHh.hidden = known.filter(x => !x.demo).length < 2;
    if (!p) return;
    tabsOf(p.id);   // its tabs, whenever the profile changes (#415)
    empty = new Set(Array.isArray(p.empty) ? p.empty : []);   // (#1103) its tabs with nothing in them, as GET me says (phoneSlots)
    const role = x => ROLE[x.role] || x.role;
    const name = el("span", {class: "profile-name", text: p.name});
    // (#1272) its initials, a circle before the name in the sidebar and the rail's button in place of the name and role
    // (app.css), which are still its name: drawn from data-i, so they're no part of its words
    const init = el("span", {class: "profile-init", "aria-hidden": "true", "data-i": profileInitials(p.name)});
    // the name over its role in the sidebar ("owner · switch" there while there's another profile to switch to)
    prof.btn.classList.toggle("profile-many", known.length > 1);
    prof.btn.replaceChildren(el("span", {class: "vh", text: "Profile: "}), init,
      el("span", {class: "profile-txt"}, name, " ", el("span", {class: "profile-role", text: role(p)})), caret());
    nameSeen.disconnect(); nameSeen.observe(name);
    radios.replaceChildren(...(known.length < 2 ? [] : [head("Switch profile"), ...known.map(x => el("button", {class: "menu-item", role: "menuitemradio",
      type: "button", tabindex: "-1", "data-pid": x.id}, icon("check"), x.name, el("span", {class: "menu-note", text: role(x)})))]));
    sayAlone();   // (#1677) and the separator over the list, or over that line
    pageLink.lastChild.textContent = sideProf.lastChild.textContent = moreProf.lastChild.textContent = `${possessive(plainText(p.name))} profile`;   // (#1166) its page, by its name (util-app.js possessive, util.js plainText)
    railTips();
    mark();
    for (const a of header.querySelectorAll("a[href]")) carry(a, p.id);
    for (const m of [prof, add, user, more]) for (const a of m.list.querySelectorAll("a[href]")) carry(a, p.id);   // (a sheet's list is out of the bar, #269)
  }
  /* a link that goes to another page, or to the records page's tabs from another, opens the profile shown here, not
     this browser's last (#397: one browser tab per child, each its own), as the palette's links do: ?profile= added,
     the link's own query kept. A link within the page (#log-dose on the records page) and New profile are left. */
  const hrefs = new WeakMap();
  function carry(a, id) {
    if (!hrefs.has(a)) hrefs.set(a, a.getAttribute("href"));
    const h = hrefs.get(a);
    if (!h || h[0] === "#" || a.id === "newProfileLink") return;
    const [path, hash] = h.split("#"), [file, qs] = path.split("?"), q = new URLSearchParams(qs || "");
    q.set("profile", id);
    a.setAttribute("href", `${file}?${q}${hash !== undefined ? "#" + hash : ""}`);
  }
  /* fill the menu with the profiles shared with you and choose one: want, else the address's, else this browser's
     last, else the first. Returns the profile's id (null when there are none). On a page that shows a profile, an
     address naming one that isn't among them, as the page is opened, opens none (app test a3): missing() says so */
  let opened = false, lost = false;
  function profiles(list, want) {
    known = list || [];
    const first = !opened && known.length > 0;
    if (first) opened = true;
    let named = null;
    try { named = new URLSearchParams(location.search).get("profile"); } catch (e) {}
    if (!known.some(p => p.id === want)) {
      if (lost || (first && showsProfile && named && !known.some(p => String(p.id) === named))) return missing();   // (asked again, as the menu's names change: still none)
      try { want = +(named || localStorage.getItem("ht-profile")); } catch (e) {}
    }
    const p = known.find(x => x.id === want) || known[0];
    pick.replaceChildren(...known.map(x => el("option", {value: x.id, text: `${x.name} (${ROLE[x.role] || x.role})`})));
    if (p) { pick.value = p.id; remember(p.id); }
    draw();
    return p ? p.id : null;
  }
  /* (app test a3) the address names a profile that isn't one of yours: one that doesn't exist, or one not shared with
     you, said in the same words (which it is isn't told). Nothing of another profile is opened in its place, nor is the
     address or this browser's last changed: the page's own parts are put away, the profiles you can open offered,
     each a link to this page for it. -> null, as with no profile */
  const showsProfile = onRecords || ["sources.html", "sharing.html", "guide.html"].includes(page);
  function missing() {
    lost = true;
    pick.replaceChildren(...known.map(x => el("option", {value: x.id, text: `${x.name} (${ROLE[x.role] || x.role})`})));
    pick.value = "";
    draw();
    const main = document.querySelector("main"), say = "This profile doesn't exist or isn't shared with you";
    if (!main || document.getElementById("profileMissing")) return null;
    for (const c of main.children) if (c.id !== "insecure") c.hidden = true;   // (the plain-HTTP warning stays, when it's shown)
    const to = id => {
      const q = new URLSearchParams(location.search);
      q.set("profile", id);
      return `${page}?${q}${location.hash}`;
    };
    const h1 = el("h1", {id: "profileMissingHd", tabindex: "-1", text: say});
    main.append(el("section", {class: "card", id: "profileMissing", "aria-labelledby": "profileMissingHd"}, h1,
      el("p", {text: "The link you followed names a profile you can't open here. Pick one of yours:"}),
      el("ul", {class: "profile-missing-list"}, ...known.map(x => el("li", {}, el("a", {href: to(x.id), text: x.name}))))));
    document.title = `${say} · ${document.title.split(" · ").pop() || "Sanguity"}`;
    h1.focus({preventScroll: true});
    return null;
  }
  /* which is chosen, and whether another can be: as the menu opens too (the select disabled since, or put back by its
     page) */
  function mark() {
    for (const b of radios.querySelectorAll("[data-pid]")) {
      b.setAttribute("aria-checked", String(b.dataset.pid === pick.value));
      if (pick.disabled) b.setAttribute("aria-disabled", "true"); else b.removeAttribute("aria-disabled");
    }
  }
  prof.onOpen = mark;

  /* ---- the records tabs (#264): links to the records page's tabs, on every page, in the profile's order without its
     hidden ones (the profile's page → Dashboard → Tabs: the records page passes its own, other pages ask for it). On the records
     page app.js shows the one picked (aria-current, then SgNav.fit()) and follows the links itself. Above 700 px every
     one is in the bar, a column down the left (the sidebar, or its rail from 701 to 1099 px, #1272: before it, those
     that didn't fit a top bar went under More, #265, which at 800 px was all but the one shown). On a phone they're the
     bar at the screen's foot instead, five places, the rest under More, which ends with Edit tabs… (phoneBar, below). */
  const TABS = [["overview", "Overview"], ["health", "Body and activity"], ["medications", "Medications"], ["timeline", "Timeline"], ["documents", "Documents"], ["labs", "Labs"], ["costs", "Costs"]];
  const TIPS = {health: "Watch, sleep and smart-scale data"};
  const tabEl = Object.fromEntries(TABS.map(([t, text]) => [t, el("a", {id: "tab-" + t, href: (onRecords ? "#" : "./#") + t, text, "data-tip": TIPS[t] || null})]));
  const editTabs = el("a", {class: "menu-item acct", role: "menuitem", id: "editTabs", href: "sharing.html#sec-tabs"}, icon(sgIcon("sharing/sec-tabs")), "Edit tabs…");
  const editSep = sep(), mSep = sep(), more = menu("tabMore", "More", "", [editSep, editTabs, mSep]);
  let manageHere = null;   // (#1273) More's Manage item for this page, when it's one of them (below)
  more.btn.className = "tab-more";
  more.btn.append(caret());
  const tabs = el("nav", {class: "tabs", "aria-label": "Records"}, ...Object.values(tabEl), more.wrap);
  wrap.after(tabs);
  let order = TABS.map(([t]) => t), hidden = new Set();
  let ordered = false, empty = new Set();   // (#1103) an order of the person's own (not the usual one); the tabs with nothing in them (draw)
  function fit() {
    const shown = order.filter(t => !hidden.has(t)).map(t => tabEl[t]), had = document.activeElement;
    const cur = shown.find(a => a.getAttribute("aria-current") === "page");
    const vis = PHONE.matches ? phoneSlots(shown, cur) : shown;
    for (const a of shown) {
      const out = !vis.includes(a);
      a.classList.toggle("menu-item", out);
      if (out) { a.setAttribute("role", "menuitem"); a.tabIndex = -1; } else { a.removeAttribute("role"); a.removeAttribute("tabindex"); }
    }
    tabs.prepend(...vis);
    more.list.prepend(...shown.filter(a => !vis.includes(a)));
    // (#1273) on a phone More holds Manage too, so on Sources, the profile's page and Settings it stays, raised as the
    // place you are, its item there "current page" (manageHere, below); its separators only between things. (The
    // sidebar and its rail have Manage's own links, #1272)
    const out = vis.length < shown.length, here = !!manageHere && !barSide();
    more.wrap.hidden = !out && !here;
    editSep.hidden = editTabs.hidden || !out;
    mSep.hidden = !out && editTabs.hidden;
    more.btn.setAttribute("aria-label", here ? `More, with ${manageHere.lastChild.textContent}, the page you're on` : "More tabs");
    more.btn.classList.toggle("tab-cur", here);
    const name = wrap.hidden ? null : prof.btn.querySelector(".profile-name"), fs = name ? parseFloat(getComputedStyle(name).fontSize) : 0;
    // on a phone with larger text (the name over 16 px, #622), a name cut short with less than 6 em of room beside the
    // brand and the menus goes to a row of its own under them (.prof-row); the room counted as it is on one row,
    // whichever it's on. At the usual size the bar stays one row, a name cut at 320 px as before (#268, #315)
    header.classList.remove("prof-row");
    if (name && PHONE.matches) {
      const cs = getComputedStyle(header), gap = parseFloat(cs.columnGap) || 0, flow = [...header.children].filter(c => c.checkVisibility() && !/fixed|absolute/.test(getComputedStyle(c).position));
      const room = header.clientWidth - parseFloat(cs.paddingLeft) - parseFloat(cs.paddingRight) - (flow.length - 1) * gap
        - flow.reduce((s, c) => s + (c === wrap ? prof.btn.offsetWidth - name.clientWidth : c.matches(".spacer") ? 0 : c.offsetWidth), 0);
      header.classList.toggle("prof-row", fs > 16 && room < Math.min(name.scrollWidth + 1, 6 * fs));
    }
    // the profile's name cut short, or in the rail its initial alone: the whole of it in a tip (said in the button's name
    // already, #396); in the rail your menu's too, where its name is cut short
    if (name && (RAIL.matches || name.scrollWidth > name.clientWidth)) prof.btn.dataset.tip = name.textContent; else delete prof.btn.dataset.tip;
    if (RAIL.matches && who.scrollWidth > who.clientWidth) user.btn.dataset.tip = who.textContent; else delete user.btn.dataset.tip;
    // a tab that had focus and moved: focus stays with it, or goes to More when it's put away
    if (shown.includes(had) && document.activeElement !== had) (had.parentElement === tabs ? had : more.btn).focus({preventScroll: true});
    railShow();
  }
  /* (#1272) in the rail or the sidebar of a short window, the column scrolls: the one you're on scrolled into sight in
     it, above Add and your menu at its foot (stuck over what's under them), once as it's marked or the bar changes
     (sideMode) or its size does, so a column scrolled by hand stays as it was left. Only the column: the page stays where it is */
  let railCur = null;
  function railShow() {
    const c = barSide() ? header.querySelector(":is(.tabs,.side-manage)>[aria-current=page]") : null;
    if (c === railCur) return;
    railCur = c;
    if (!c || header.scrollHeight <= header.clientHeight) return;
    const foot = header.querySelector(".bar-menus"), H = header.getBoundingClientRect(), C = c.getBoundingClientRect();
    const bottom = Math.min(H.bottom, foot ? foot.getBoundingClientRect().top : H.bottom), pad = 8;
    if (C.bottom > bottom) header.scrollTop += C.bottom - bottom + pad;
    else if (C.top < H.top) header.scrollTop -= H.top - C.top + pad;
  }
  /* the profile's layout ({order, hidden}, as Settings saves it): every tab in order, a tab it doesn't name after the
     rest, except Medications, after Body and activity, and Documents, after the Timeline (a layout from before it,
     kept offline: server/settings.py tab_layout gives the server's so, #275, documents 1), at least one shown.
     Returns {order, hidden} */
  const NEW_TABS = {medications: "health", documents: "timeline"};
  function layout(cfg) {
    const ids = TABS.map(([t]) => t), ok = x => Array.isArray(x) ? x.filter(t => ids.includes(t)) : [];
    order = [...new Set(ok(cfg && cfg.order))];
    for (const t of ids) if (!order.includes(t)) order.splice(order.includes(NEW_TABS[t]) ? order.indexOf(NEW_TABS[t]) + 1 : order.length, 0, t);
    ordered = order.join() !== ids.join();   // (#1103) the usual order, filled in as above, is no order of their own
    hidden = new Set(ok(cfg && cfg.hidden));
    if (hidden.size >= ids.length) hidden.clear();
    for (const t of ids) tabEl[t].hidden = hidden.has(t);
    fit();
    return {order, hidden};
  }
  /* the profile's tabs, on a page other than the records page: asked for as it's chosen, the first time and on every
     switch (#415); not found, the usual ones rather than the last profile's */
  let tabsFor = null;
  function tabsOf(pid) {
    if (onRecords || tabsFor === pid) return;
    tabsFor = pid;
    const put = s => { if (tabsFor === pid) layout(s && s.tabs); };
    api(`profiles/${pid}/settings`).then(r => r.ok ? r.json() : null).then(put, () => put(null));
  }
  /* Edit tabs… (More's) for those who can change the profile's tabs, its owners and editors: a viewer would find only
     switches they can't turn (#415) */
  function canEditTabs(p) {
    setHidden(editTabs, !(p && (p.role === "owner" || p.role === "editor")));
    fit();   // (its separators: fit's put)
  }

  /* ---- Add (#264), in two groups. Today: a dose of a current medication (the Medications tab's Today, #275, or the
     Overview's doses: app.js), a medication of your own (its form on the records page, medmine.js, #1092), a journal entry (its form opens on the records page; from another page the link takes you there and it
     opens, #173), a home reading (Type records in, with a blood pressure's form). Records: each way in, opening its
     section of the Sources page (#166), and Document, Add documents on the records page's Documents tab (documents 2, #1400). On the Sources page itself only the address's #section changes: the page
     isn't loaded again, so the profile in its address (?profile=2) and what's typed in are kept (#388) */
  const src = page === "sources.html" ? "" : "sources.html", rec = onRecords ? "" : "./";
  const add = menu("addMenu", "Add", "add", [
    group("Today",
      link(rec + "#log-dose", "dose", "Log a dose", {id: "doseLink", "data-needs": "import"}),
      link(rec + "#add-medication", "medadd", "Add a medication", {id: "medAddLink", "data-needs": "import"}),   // your own (#1092)
      onRecords ? action("journalBtn", "journal", "Journal entry", {hidden: ""}) : link("./#new-journal-entry", "journal", "Journal entry", {id: "journalBtn"}),
      link(src + "#home-reading", "reading", "Home reading", {"data-needs": "import"}),
      link(rec + "#add-followup", "fuadd", "Follow-up", {id: "fuAddLink", "data-needs": "import"})),   // (#1138, followups.js)
    group("Records",
      link(src + "#waiting", "sources/waiting", "Waiting for you", {id: "waitingLink", "data-needs": "import", "data-none": ""}),   // #283, below
      link(src + "#upload", "sources/upload", "Upload files", {id: "importLink", "data-needs": "import"}),
      link(rec + "#add-documents", "docadd", "Document", {id: "docAddLink", "data-needs": "import"}),   // Add documents on the Documents tab (documents 2, #1400: doc-add.js)
      link(src + "#portals", "sources/portals", "Connect a source", {id: "connectLink", "data-needs": "import", "data-none": ""}),   // (#1096: while connected sources are on, below)
      link(src + "#manual", "sources/manual", "Type records in", {"data-needs": "import"}),
      link(src + "#link", "sources/link", "Paste a Health Link (experimental)", {"data-needs": "import"}),   // (#1122)
      link(rec + "#records-request", "rqadd", "Records request", {id: "rqAddLink", "data-needs": "import"})),   // (#1133, requests.js)
  ]);
  /* the person's own menu (#264): what's theirs whichever profile is shown. Settings (#991: Account, Display and Admin
     before) opens its You part (#you: its first group, Sign-in and security); the server's is its
     other part (a profile's, its own page's, #1166) */
  const who = el("span", {id: "who", text: "Account"});
  const user = menu("userMenu", "", "", [
    link("settings.html#you", "settings", "Settings", {id: "settingsLink"}),
    link("guide.html", "guide", "Getting started", {id: "guideLink"}),   // the first-run guide, any time (#199)
    link("help.html", "help", "Help", {id: "helpLink"}),   // what Sanguity is, records in, is my data safe, who to ask (#1689)
    action("theme", "theme", "Dark mode"),
    sep(),
    action("logout", "logout", "Log out"),
  ]);
  /* Log out (util-app.js logOut: it asks first about what isn't saved, #391) works from the moment it's shown: set here,
     as the menu is built, not by the page's own script, which runs later (every script deferred, cold load 1, #1321).
     Pressed in between, it did nothing */
  user.list.querySelector("#logout").onclick = logOut;
  /* its foot (#1405): the version this server runs, to anyone signed in (from /api/me, below), and the details a bug report
     needs, put together on the click and copied: nothing is sent anywhere */
  // (#1740) the version line is no menu item, so the arrows pass it by: it's Copy details' description, heard with it
  const verText = el("div", {class: "menu-ver", id: "menuVer"});
  const verBox = el("div", {role: "group", "aria-label": "This version", hidden: true}, sep(), verText,
    el("div", {class: "menu-ver"}, copyBtn(() => bugDetails(verBox.dataset.label, verBox.dataset.stage), {what: "details for a bug report"})));
  const copy = verBox.querySelector(".copy-btn");
  const wording = () => { copy.textContent = "Copy details for a bug report"; copy.removeAttribute("aria-label"); };   // (its name is what it shows)   // (copyBtn goes back to "Copy" after its own 2 seconds)
  wording();
  user.onOpen = wording;
  copy.setAttribute("role", "menuitem");
  copy.setAttribute("aria-describedby", "menuVer");
  copy.tabIndex = -1;
  user.list.append(verBox);
  // its name starts with what it shows, "demo, your menu" (#400: speech input says what it sees, WCAG 2.5.3), as one text
  // run: a hidden span after the name was read after a space ("alex , your menu", #1424); kept as the page sets the name
  const named = () => user.btn.setAttribute("aria-label", `${who.textContent.trim()}, your menu`);
  user.btn.replaceChildren(who, caret());
  named();
  new MutationObserver(named).observe(who, {childList: true, characterData: true, subtree: true});
  add.btn.append(caret());
  // the spacer before the records page's Install app button, so it sits with the menus
  const inst = document.getElementById("installBtn");
  if (inst) inst.before(el("span", {class: "spacer"}));
  else header.append(el("span", {class: "spacer"}));
  // in one box, so where the bar wraps on a phone the two go to the next row together, never your menu alone (#319)
  /* the watch's last sync, in the sidebar over your menu (#1316): "Watch and scale synced today, 6:55 AM", its dot in
     --good. The records page says when (synced, from app.js once the watch's data is in); none without a watch, and
     none elsewhere, which doesn't load it */
  const syncLine = el("p", {class: "side-sync", hidden: ""}, el("span", {class: "side-sync-dot", "aria-hidden": "true"}), el("span"));
  function synced(t) {
    const ms = t ? (typeof t === "string" ? zParse(t) : +t) : NaN;
    syncLine.hidden = !isFinite(ms);
    if (syncLine.hidden) return;
    syncLine.lastChild.textContent = "Watch and scale synced " + (isoDay(ms) === zToday() ? "today, " + fmtTime(ms) : fmtDT(ms));
  }
  const search = barSearch(), menus = el("div", {class: "bar-menus"}, syncLine, search, add.wrap, user.wrap);
  header.append(menus);
  /* the sidebar's Manage (SIDE, and its rail: RAIL, #1272): the profile's Sources and its page, and your Settings, in
     sight there as the tabs are; the profile menu and your menu keep theirs. Not on a phone (app.css), where More has
     them instead, as a group after its tabs (#1273): the same three, made by the same sideLink() as menu items (menu:
     link's class and role). In the rail the profile's page is "Profile" (data-short, as a phone's tabs have it), its
     whole name its own and its tip (railTips) */
  const sideLink = (href, ico, text, menu = false) => el("a", {href, "aria-current": href.split(/[?#]/)[0] === page ? "page" : null,
    ...menu ? {class: "menu-item acct", role: "menuitem", tabindex: "-1"} : {}}, icon(sgIcon(ico)), el("span", {class: menu ? null : "tab-long", text}));
  // Household first, only for an account on two or more profiles (draw, as the profile menu's)
  const [sideHh, moreHh] = [false, true].map(m => sideLink("household.html", "household", "Household", m));
  sideHh.hidden = moreHh.hidden = true;
  const MANAGE = [["sources.html", "sources", "Sources"], ["sharing.html", "sharing", "Profile"], ["settings.html#you", "settings", "Settings"]];
  const [sideSrc, sideProf, sideSet] = MANAGE.map(m => sideLink(...m)), [moreSrc, moreProf, moreSet] = MANAGE.map(m => sideLink(...m, true));
  sideProf.dataset.short = "Profile";
  const manage = el("nav", {class: "side-manage", "aria-labelledby": "sideManage"}, el("p", {class: "side-hd", id: "sideManage", text: "Manage"}),
    sideHh, sideSrc, sideProf, sideSet);
  tabs.after(manage);
  const moreManage = group("Manage", moreHh, moreSrc, moreProf, moreSet);
  more.list.append(moreManage);
  manageHere = moreManage.querySelector("[aria-current=page]");
  if (manageHere === moreHh) manageHere = null;   // (Household isn't one of the three: its bar is as on any other page)
  /* (#1316) on the records page beside the sidebar or its rail, Add is in the page's top bar (index.html #pageAdd, at
     its right, after the Overview's period), not at the column's foot: one Add on the screen either way */
  const pageAdd = document.getElementById("pageAdd");
  function sideMode() {   // Search where it's seen, so focus meets it in that order too
    if (barSide()) { if (search.previousElementSibling !== wrap) wrap.after(search); }
    else if (search.parentNode !== menus) syncLine.after(search);
    if (pageAdd && barSide()) { if (add.wrap.parentNode !== pageAdd) pageAdd.append(add.wrap); }
    else if (add.wrap.parentNode !== menus) user.wrap.before(add.wrap);
    railTips();
    railCur = null;   // (its current item shown again in the column it's now in, railShow)
    barH();
    requestAnimationFrame(fit);
  }
  /* (#1272) in the rail a name cut short says the whole of it in a tip: Body and Meds (their tabs' own tip after it),
     and the profile's page; elsewhere only a tab's own */
  function railTips() {
    for (const [t, text] of TABS) {
      const a = tabEl[t], tip = RAIL.matches && a.dataset.short ? [text, TIPS[t]].filter(Boolean).join("\n") : TIPS[t];
      if (tip) a.dataset.tip = tip; else delete a.dataset.tip;
    }
    if (RAIL.matches) sideProf.dataset.tip = sideProf.lastChild.textContent; else delete sideProf.dataset.tip;
  }
  for (const q of [SIDE, RAIL]) q.addEventListener("change", sideMode);
  sideMode();
  // your name as the page sets it (who: the person signed in), cut short in the rail: its tip then (fit)
  new MutationObserver(() => requestAnimationFrame(fit)).observe(who, {childList: true, characterData: true, subtree: true});

  /* light or dark (#410): the account's theme, as Settings → Display has it, shown at once and saved, a toast saying
     so with an Undo (back to what it was, if it's still as set here); a page with it shown draws it again (theme:changed,
     settings.js). Someone with a password to change first (lock()) can't save settings yet: theirs is this browser's
     own, the only one there is (applyTheme in util.js) */
  const isDark = () => document.documentElement.dataset.theme ? document.documentElement.dataset.theme === "dark" : matchMedia("(prefers-color-scheme: dark)").matches;
  const themeBtn = document.getElementById("theme");
  const themeLabel = () => { themeBtn.lastChild.textContent = isDark() ? "Light mode" : "Dark mode"; };   // after its icon
  const putTheme = async v => {
    const r = await api("settings/user/theme", {method: "PUT", body: JSON.stringify({value: v})});
    if (!r.ok) { const j = await r.json().catch(() => ({})); throw Object.assign(new Error(j.detail || noAnswer(r)), {code: j.code}); }
    try { localStorage.removeItem("ht-theme"); } catch (e) {}
    applyTheme(v);
    document.dispatchEvent(new Event("theme:changed"));
  };
  themeBtn.onclick = async () => {
    const to = isDark() ? "light" : "dark";
    // (demo mode) this browser's own, as a locked account's is: nothing is sent, nothing said
    if (locked || sgDemo()) { try { localStorage.setItem("ht-theme", to); } catch (e) {} applyTheme(); return; }
    const was = document.documentElement.dataset.theme;
    document.documentElement.dataset.theme = to;   // shown as it's picked
    let from;
    try { from = (await (await api("settings/user")).json()).theme; await putTheme(to); }
    catch (e) {
      if (e.code === "demo_read_only") {   // the first click on a visitor's first page, before the hint was set
        sgDemoSet(true);
        try { localStorage.setItem("ht-theme", to); } catch (x) {}
        applyTheme();
        return;
      }
      if (themeLater(to, e)) return;
      if (was) document.documentElement.dataset.theme = was; else delete document.documentElement.dataset.theme; toast(`The theme isn't saved: ${e.message}`); return;
    }
    toast(`Saved your theme: ${to === "dark" ? "Dark" : "Light"}.`, {action: "Undo", onAction: async () => {
      const now = (await (await api("settings/user")).json()).theme;
      if (now !== to) { toast("The theme was changed since, so it's left as it is."); return; }
      await putTheme(from);
    }});
  };
  new MutationObserver(themeLabel).observe(document.documentElement, {attributes: true, attributeFilter: ["data-theme"]});
  themeLabel();
  /* offline (#414): the server can't be reached (offline.js's or offline-page.js's OFFLINE, or a request that never
     got an answer), so the theme picked is this browser's own for now, as before #410, and saved for the account
     once the server answers again: on the next page opened online, or here when the connection is back */
  const LATER = "sg-theme-later", away = e => (typeof OFFLINE !== "undefined" && OFFLINE.on) || e instanceof TypeError;
  const themeName = v => v === "dark" ? "Dark" : "Light";
  function themeLater(to, e) {
    if (!away(e)) return false;
    try { localStorage.setItem("ht-theme", to); localStorage.setItem(LATER, to); } catch (x) {}
    applyTheme();
    toast(`${themeName(to)} mode on this browser for now: you're offline. It's saved for your account once you're back online.`);
    return true;
  }
  async function saveLater() {
    if (sgDemo()) return;
    let v = null, saved = true;
    try { v = localStorage.getItem(LATER); } catch (e) {}
    if (!v || locked) return;
    try { await putTheme(v); }
    catch (e) { if (away(e)) return; saved = false; }   // not reached yet: another time; refused: it stays this browser's own (Display says so)
    try { localStorage.removeItem(LATER); } catch (e) {}
    if (saved) toast(`Saved your theme for your account: ${themeName(v)}, as picked offline.`);
  }
  addEventListener("online", () => setTimeout(saveLater, 1000));

  /* Add follows your role on the profile shown (#401), on every page and as you switch profile: its ways to add are
     for the profile's owners and editors, and Log a dose is for one with a current medication where the page knows
     (the records page marks it data-none when there's none); a group with nothing in it goes, and with nothing in it
     at all (no profile shown, or one you can only view), Add goes, and the command palette offers none of them */
  const setHidden = (x, h) => { if (x.hidden !== h) x.hidden = h; };   // only real changes: the observer below sees these
  function sync() {
    const p = known.find(x => String(x.id) === pick.value), can = !!p && (p.role === "owner" || p.role === "editor");
    for (const x of add.list.querySelectorAll("[data-needs], #journalBtn")) setHidden(x, !can || x.hasAttribute("data-none"));
    for (const g of add.list.querySelectorAll("[role=group]")) setHidden(g, ![...g.querySelectorAll("[role^=menuitem]")].some(x => !x.hidden));
    setHidden(add.wrap, locked || items(add).length === 0);
  }
  new MutationObserver(sync).observe(add.list, {attributes: true, subtree: true, attributeFilter: ["data-none"]});
  sync();

  /* ---- Waiting for you (#283), first under Add's Records while something is: how many things are waiting for you,
     one request (GET .../look/count, needs-a-look 1: imports to review, portals that need you, results in a unit
     Sanguity can't convert, possibly the same result or payment, dates that can't be right), opening Sources' Waiting for you where they're listed. Asked for the
     profile shown, by its owners and editors (the list is theirs), once the page is idle and each time Add opens;
     Sources' Waiting for you and All sources, which read it themselves, give its count (SgNav.waited) */
  const waitLink = document.getElementById("waitingLink"), waitN = el("span", {class: "menu-n"});
  waitLink.append(" ", waitN);
  let waitFor = null, waitSeq = 0;
  function waited(pid, n) {
    if (String(pid) !== pick.value) return;
    waitN.textContent = n ? String(n) : "";
    if (n) waitLink.removeAttribute("data-none"); else waitLink.setAttribute("data-none", "");
  }
  async function askWaiting(polled = false) {   // polled: asked on the page's own, as a profile is drawn (#1063: not use)
    const p = known.find(x => String(x.id) === pick.value), mine = ++waitSeq;
    if (!p || locked || (p.role !== "owner" && p.role !== "editor") || (typeof OFFLINE !== "undefined" && OFFLINE.on)) return;
    try {
      const r = await api(`profiles/${p.id}/look/count`, polled ? background() : {});   // (the server reads connections only while they're on)
      const j = r.ok ? await r.json() : null;
      if (mine === waitSeq && j) waited(p.id, j.total || 0);
    } catch (e) {}   // (offline, or the server away: nothing said)
  }
  function waitingFor(p) {   // the profile drawn (draw, above): asked again once it's another
    if (!p || p.id === waitFor) return;
    waitFor = p.id;
    waited(p.id, 0);
    if (window.requestIdleCallback) requestIdleCallback(() => askWaiting(true), {timeout: 3000}); else setTimeout(() => askWaiting(true), 1000);
  }
  add.onOpen = askWaiting;

  /* ---- a menu's link to a group or a part of a page with a sidebar (#398, #400): focus goes to what it opened, the
     group's heading (the page's h1) or the part's, as the palette's links do. On that page itself it only changes the
     address, which the sidebar follows (About this person from Settings' profile menu); to another page, once that
     page has drawn it (Edit tabs… from the records page: Settings → Tabs), unless something else had focus first. */
  const ARRIVE = "sg-arrive", sidePage = f => typeof SG_PAGES !== "undefined" && Object.values(SG_PAGES).some(P => P.page === f);
  function headingOf(id) {   // (a group, a label's first group as in settings.html#you, #991, or a part)
    const gs = Object.values(SG_PAGES).find(P => P.page === page)?.groups || [], is = g => g.id === id || g.part?.toLowerCase() === id;
    const group = gs.some(is), part = !group && document.getElementById(id);
    if (!group && !part) return null;   // (#home-reading: its page puts focus in the form it opens)
    if (group && !is(gs.find(g => g.id === document.querySelector("main.sets")?.dataset.group) || {})) return null;   // (the group once it's shown: #991)
    let t = part && part.querySelector(":scope > h2, :scope > .set-hd > h2");
    if (!t || t.classList.contains("vh")) t = document.getElementById("groupTitle");   // a card alone in its group: the h1 says it
    return t && t.checkVisibility() ? t : null;
  }
  /* quiet: the link was clicked with a pointer, not taken from the keyboard: focus still moves to the heading, for a screen
     reader, but with no ring (a page just opened takes a script's focus as a keyboard's, so a click left a ring round the
     h1 until the next click). Its class goes once focus leaves it */
  function focusOn(id, wait, quiet = false) {
    const go = () => {
      if (wait && document.activeElement !== document.body) return true;
      const modal = document.querySelector("dialog:modal");   // a phone's sheet the link was in: once it's closed, and has given focus back
      if (modal) { modal.addEventListener("close", () => setTimeout(go), {once: true}); return true; }
      const t = headingOf(id);
      if (!t) return false;
      if (!t.hasAttribute("tabindex")) t.tabIndex = -1;
      if (quiet) { t.classList.add("sg-quiet"); t.addEventListener("blur", () => t.classList.remove("sg-quiet"), {once: true}); }
      focusDrawn(t, {preventScroll: true});   // (the sidebar has scrolled to it; its part drawn first: util-app.js)
      return true;
    };
    if (!wait) return void setTimeout(go);
    if (go()) return;
    const ob = new MutationObserver(() => { if (go()) ob.disconnect(); });
    ob.observe(document.body, {childList: true, subtree: true, attributes: true, attributeFilter: ["hidden", "class"]});
    setTimeout(() => ob.disconnect(), wait);
  }
  for (const m of [prof, add, user, more, {list: manage}]) m.list.addEventListener("click", ev => {   // (and the sidebar's Manage)
    const a = ev.target.closest("a[href]");
    if (!a || ev.defaultPrevented || ev.button || ev.metaKey || ev.ctrlKey || ev.shiftKey || ev.altKey) return;
    const u = new URL(a.href), file = u.pathname.split("/").pop() || "index.html", id = hashName(u.hash);
    if (!id || !sidePage(file)) return;
    const quiet = ev.detail > 0;   // a pointer's click (a link taken with Enter is a click with detail 0)
    if (file !== page) { try { sessionStorage.setItem(ARRIVE, file + "#" + id + (quiet ? "|quiet" : "")); } catch (e) {} return; }
    ev.preventDefault();   // the same page: the address only, the profile shown kept
    addEventListener("hashchange", () => focusOn(id, 0, quiet), {once: true});
    if (location.hash !== u.hash) location.hash = u.hash;
    else dispatchEvent(new HashChangeEvent("hashchange", {oldURL: location.href, newURL: location.href}));   // (the page's own listeners read newURL)
  });
  document.addEventListener("DOMContentLoaded", () => {   // (groups.js is there by then)
    let w = null;
    try { w = sessionStorage.getItem(ARRIVE); sessionStorage.removeItem(ARRIVE); } catch (e) {}
    const id = hashName(), quiet = !!w && w.endsWith("|quiet");
    if (quiet) w = w.slice(0, -"|quiet".length);
    if (w && id && w === page + "#" + id) focusOn(id, 10000, quiet);
  });
  /* for an admin, "backups late" beside Settings (#200; beside Admin before #991: Settings → Backups says why, in
     Install): once the page's own scripts have asked who's signed in; and on a page that isn't about a profile, the
     profile menu. With no profile at all, no records tabs on any page, here for every one: those
     that fill the menu themselves may stop first (#505: Sources and the guide's New profile did) */
  const own = onRecords || header.hasAttribute("data-profile");
  /* (demo mode) first in <main> on every page with content: what a visitor must know before anything else */
  function demoBanner() {
    const main = document.querySelector("main");
    if (!main || document.getElementById("demoBanner")) return;
    main.prepend(el("p", {class: "demo-banner", id: "demoBanner"}, "Demo with fictional records: nothing you do is saved. ",
      el("a", {href: "https://sanguity.com", rel: "noopener", text: "About Sanguity"})));
  }
  /* (#1598) first in <main> on every page while an update holds changes (every account, locked too) */
  let updatingTimer = null;
  function updatingBanner() {
    const main = document.querySelector("main");
    if (!main || document.getElementById("updatingBanner")) return;
    main.prepend(el("p", {class: "sg-updating", id: "updatingBanner",
      text: "Sanguity is updating and will be back in a few minutes. Changes can't be saved until then."}));
    if (updatingTimer) return;
    updatingTimer = setInterval(() => {
      if (!document.getElementById("updatingBanner")) { clearInterval(updatingTimer); updatingTimer = null; return; }
      // healthz first: a failed "me" turns the records page offline (offline.js); background(): not use (#1063)
      fetch("api/healthz", {cache: "no-store"}).then(r => r.ok ? api("me", background()) : null).then(r => r?.ok ? r.json() : null).then(me => {
        if (me && !me.offline && !me.updating) {
          document.getElementById("updatingBanner")?.remove();
          clearInterval(updatingTimer);
          updatingTimer = null;
        }
      }).catch(() => {});
    }, 60000);
  }
  document.addEventListener("DOMContentLoaded", () => {
    api("me").then(r => r.ok ? r.json() : null).then(me => {
      if (me) sgDemoSet(!!me.demo);   // the per-browser hint (util-app.js)
      if (me?.demo) {
        demoBanner();
        // nothing to log out of, and the Sources page isn't served (a 404 in the demo)
        document.getElementById("logout").hidden = true;
        document.getElementById("sourcesLink").hidden = true;
        sideSrc.hidden = moreSrc.hidden = true;
      }
      if (me?.updating) updatingBanner();   // (#1598) every account, locked too
      if (me?.instance_name) sgInstance(me.instance_name);   // (#1159) the title and the top bar (util-app.js)
      if (me) {   // New profile where it's offered (sgMayNew)
        npSep.hidden = npLink.hidden = !sgMayNew(me);
        for (const e of document.querySelectorAll("[data-np]")) e.hidden = (e.dataset.np === "offer") !== sgMayNew(me);
      }
      if (sgConnected(me)) {   // (#1096) connected sources, while they're on: Add's Connect, and each page's [data-cs]
        const c = document.getElementById("connectLink");
        c.lastChild.textContent = "Connect a source (experimental)";
        c.removeAttribute("data-none");
        for (const e of document.querySelectorAll("[data-cs]")) e.hidden = false;
      }
      if (me?.user) { myName = me.user.username || ""; sayAlone(); }   // (#1677) who'd be shared with
      if (me?.user) {   // your menu's foot (#1405): the version, whoever's signed in
        verBox.dataset.label = me.label || "";
        verBox.dataset.stage = me.stage || "";
        verText.replaceChildren(...present("Sanguity " + (me.label || "").trim(), me.stage ? " " + me.stage : null));
        verBox.hidden = !me.label;
      }
      // the records page's foot: the version this server runs, a link to General's About for an admin, else its words
      const fv = document.getElementById("footVer");
      if (fv && me?.user) {
        const v = "Sanguity" + (me.label ? " " + me.label : me.version ? " " + me.version : "");   // (#1405: a checkout says so)
        fv.replaceChildren(...present(me.user.is_admin ? el("a", {href: "settings.html#install-about", text: v}) : v, stageTag(me.stage)));
      }
      if (me && (!own || me.profiles?.length === 0) && !locked) profiles(me.profiles);
      if (me && !me.offline) {
        saveLater();   // a theme picked offline (#414)
        if (Array.isArray(me.profiles)) forgetProfiles(id => !me.profiles.some(p => p.id === id));   // a profile no longer theirs (pwa.js, #936)
      }
      if (me && me.user && me.user.is_admin && me.backups_late && !locked)
        document.getElementById("settingsLink").append(" ", el("span", {class: "badge bk-late"}, icon("triangle-alert"), " backups late"));
      if (me?.updated && !locked) updated(me.updated);
      if (me?.update_ended && !locked) updateEnded(me.update_ended);   // (#1598)
    }).catch(() => {});
  });
  /* a page left open while Sanguity was updated (a phone keeps the app open for days): its scripts are the old version's.
     Once /api/me names another version than it first did, a line offers to load the page again; never by itself, as
     something may be typed on it. Heard as anything asks, and asked as the page is shown again, 10 minutes after the last answer at most */
  let ranVersion = null, versionAt = 0;
  function versionHeard(me) {
    const v = me && !me.offline && (me.version || me.label);
    if (!v) return;
    versionAt = Date.now();
    ranVersion ??= v;
    const main = document.querySelector("main");
    if (v === ranVersion || !main || document.getElementById("newerBanner")) return;
    main.prepend(el("p", {class: "sg-updating", id: "newerBanner", role: "status"}, "Sanguity was updated while this page was open. ",
      el("button", {class: "btn small", type: "button", text: "Reload the page", onclick: () => location.reload()})));
  }
  apiHeard.push((path, opts, got) => { if (path === "me") got.then(r => r.ok ? r.clone().json() : null).then(versionHeard).catch(() => {}); });
  document.addEventListener("visibilitychange", () => {
    if (document.hidden || !versionAt || Date.now() - versionAt < 600000) return;
    versionAt = Date.now();
    fetch("api/healthz", {cache: "no-store"}).then(r => r.ok ? api("me", background()) : null).catch(() => {});   // (healthz first, as updatingBanner's; not use, #1063)
  });
  /* (#1597) for an admin, once after an update: "Updated to Sanguity X.Y.Z" at the top of the page, with its release notes, until
     an admin dismisses it (the server keeps that) */
  function updated(u) {
    const main = document.querySelector("main");
    if (!main || document.getElementById("updatedNotice")) return;
    const msg = el("span", {class: "msg"});
    const close = el("button", {type: "button", class: "btn small", text: "Dismiss", "aria-label": `Dismiss: updated to ${u.version}`, onclick: async () => {
      let why = null;
      try {
        const r = await api("settings/install/updates/seen", {method: "POST"});
        if (!r.ok) why = (await r.json().catch(() => ({}))).detail || noAnswer(r);
      } catch (e) { why = "the server couldn't be reached"; }
      if (why) return sayIn(msg, `Not dismissed: ${typeof why === "string" ? why : "try again"}`, true);
      const back = b.contains(document.activeElement);
      keep.disconnect();
      b.remove();
      if (back) { const h = main.querySelector("h1"); if (h) { if (!h.hasAttribute("tabindex")) h.tabIndex = -1; h.focus(); } }
    }});
    // (#1739) first in <main>, so moving by landmark meets it and Skip to content lands before it; its live region
    // goes in empty and its words a frame later, as a screen reader only says a change to a region already there
    const said = el("p", {role: "status"});
    const b = el("div", {class: "card sg-updated", id: "updatedNotice"}, said, close, msg);
    main.prepend(b);
    // a page that rebuilds <main> once it's in (app.js emptyCard: the records page empty or not loaded) would drop it:
    // put back first, until it's dismissed
    const keep = new MutationObserver(() => { if (!b.isConnected) main.prepend(b); });
    keep.observe(main, {childList: true});
    requestAnimationFrame(() => said.append(el("b", {text: `Updated to Sanguity ${u.version}.`}), " ",
      el("a", {href: u.url, rel: "noopener", target: "_blank", text: `What's new in ${u.version}`})));
  }
  /* (#1598) for an admin, after an update went back or got stuck, on every page until an admin dismisses it */
  function updateEnded(e) {
    const main = document.querySelector("main");
    if (!main || document.getElementById("updateEnded")) return;
    const msg = el("span", {class: "msg"});
    const close = el("button", {type: "button", class: "btn small", text: "Dismiss",
      "aria-label": `Dismiss: the update to ${e.to}`, onclick: async () => {
        let why = null;
        try {
          const r = await api("settings/install/updates/seen", {method: "POST", body: JSON.stringify({run: e.run})});
          if (!r.ok) why = (await r.json().catch(() => ({}))).detail || noAnswer(r);
        } catch (_) { why = "the server couldn't be reached"; }
        if (why) return sayIn(msg, `Not dismissed: ${typeof why === "string" ? why : "try again"}`, true);
        const back = b.contains(document.activeElement);
        keep.disconnect();
        b.remove();
        if (back) { const h = main.querySelector("h1"); if (h) { if (!h.hasAttribute("tabindex")) h.tabIndex = -1; h.focus(); } }
      }});
    const said = el("p", {role: "status"});
    const b = el("div", {class: "card sg-updated sg-ended", id: "updateEnded"}, said, close, msg);
    main.prepend(b);
    const keep = new MutationObserver(() => { if (!b.isConnected) main.prepend(b); });
    keep.observe(main, {childList: true});
    requestAnimationFrame(() => {
      if (e.state === "stuck") {
        said.append(el("b", {text: `The update to Sanguity ${e.to} failed, and so did going back.`}),
          " Sanguity may not be running as it should.",
          ...(e.message ? [" ", e.message] : []));
      } else {
        said.append(el("b", {text: `The update to Sanguity ${e.to} didn't work.`}),
          ...(e.message ? [" ", e.message] : []),
          ...(e.backup ? [` The backup from before the update is kept: ${e.backup}.`] : []));
      }
    });
  }
  /* nothing to go to but Log out (a password to change or a second factor to set up first, account.js) */
  function lock() {
    locked = true;
    add.wrap.hidden = wrap.hidden = tabs.hidden = manage.hidden = $("#barSearch").hidden = true;
    for (const x of items(user)) if (x.id !== "logout" && x.id !== "theme") x.hidden = true;
    for (const s of user.list.querySelectorAll(".menu-sep")) s.hidden = true;
    const b = header.querySelector(".brand-link");
    if (b) { b.removeAttribute("href"); b.removeAttribute("title"); }
  }
  /* the bar's height as --bar-h, so what gets focus is scrolled clear of it (scroll-padding in app.css, #202); and
     the tabs fitted again as the bar's room changes (the window, the profile's name, the fonts arriving), in the
     next frame, not inside the observer's own */
  function barH() { document.documentElement.style.setProperty("--bar-h", (barSide() ? 0 : header.offsetHeight) + "px"); }   // (the sidebar and its rail are over none of it)
  // (#1386) a phone's tab bar, fixed at the foot, as --tabbar-h: the page ends above it however large the text or few the tabs
  function tabbarH() { const r = document.documentElement.style; if (getComputedStyle(tabs).position === "fixed" && tabs.offsetHeight) r.setProperty("--tabbar-h", tabs.offsetHeight + "px"); else r.removeProperty("--tabbar-h"); }
  new ResizeObserver(tabbarH).observe(tabs);
  new ResizeObserver(() => {
    barH(); tabbarH();
    requestAnimationFrame(fit);
  }).observe(header);
  for (const x of [wrap, menus]) new ResizeObserver(() => requestAnimationFrame(fit)).observe(x);
  // (#1807) the column's sticky foot (Add and your menu) as --foot-h, so a link focused or scrolled to stops above it, as large as the text is
  function footH() { placeAt(document.documentElement, {"--side-foot-h": menus.offsetHeight}); }   // (util.js)
  new ResizeObserver(footH).observe(menus);
  // (#1272) the column or what's in it a new size (the window, the text larger, the profile's menu shown once its
  // profiles are known): the one you're on shown in it again
  for (const x of [header, wrap, tabs, header.querySelector(".side-manage")]) new ResizeObserver(() => { railCur = null; requestAnimationFrame(railShow); }).observe(x);
  document.fonts?.ready.then(fit);

  /* ---- phones (#268): the top bar one row, the brand (its mark alone at 480 px or narrower), the profile menu, then
     Add and your menu as icons; the records tabs a bar fixed at the screen's foot (app.css), each an icon and a short
     name ("Body": the whole name is still its name, for a screen reader and #tabTitle). The bar has five places: every
     tab while there are five or fewer, else four and More, the tab shown among the four (phoneSlots). Under 500 px
     tall the tabs go back to a row in the top bar, which scrolls away with the page (#308). The top bar's menus are
     sheets there (menuSheet, above, #269). */
  const SECOND = new Set(["documents"]);   // (documents 1) tabs that never take a bar place by #1103's move-up
  function phoneSlots(shown, cur) {
    if (shown.length <= (manageHere ? 4 : 5)) return shown;   // (#1273: on a Manage page More is one of the five)
    // (#1103) while the order is the usual one, a tab with nothing in it (Body and activity with no phone or watch
    // data) gives its place to one with records: those after it move up, Labs first; an order the person set stays.
    // (documents 1) A SECOND tab (Documents) never moves up into the four: it's ranked after every other tab with
    // something in it, before the empty ones; only the tab shown, or an order the person set, puts it in the bar
    if (!ordered) {
      const rank = a => empty.has(a.id.slice(4)) ? 2 : SECOND.has(a.id.slice(4)) ? 1 : 0;
      shown = [0, 1, 2].flatMap(n => shown.filter(a => rank(a) === n));
    }
    const vis = shown.slice(0, 4);
    if (cur && !vis.includes(cur)) vis[3] = cur;
    return vis;
  }
  function phoneBar() {
    const SHORT = {health: "Body", medications: "Meds"};
    for (const [t] of TABS) {
      const a = tabEl[t];
      a.replaceChildren(icon(sgIcon(t)), el("span", {class: "tab-long", text: a.textContent}));
      if (SHORT[t]) a.dataset.short = SHORT[t];
    }
    more.btn.prepend(el("span", {class: "menu-ico", "aria-hidden": "true"}, icon(sgIcon("more"))));
    user.btn.prepend(el("span", {class: "menu-ico", "aria-hidden": "true"}, icon(sgIcon("you"))));
    const brand = header.querySelector(".brand-link") || svgLogo, word = brand && [...brand.childNodes].find(n => n.nodeType === 3 && n.textContent.trim());
    if (word) word.replaceWith(el("span", {class: "brand-word", text: word.textContent}));
    prof.first = true;   // (#1166) on the profile's own page, its first item, not the profile shown among those to switch to
    menuSheet(prof, "Profile");
    menuSheet(add, "Add");
    menuSheet(user, "Your menu");
    menuSheet(more, "More");
  }
  phoneBar();
  /* the profile shown, {id, name, role}, or null (a drop anywhere uploads to it: drop.js, #281) */
  const profile = () => locked ? null : known.find(x => String(x.id) === pick.value) || null;
  return {sync, lock, profiles, profile, layout, fit, waited, synced, carry, menu: menuWire, TABS: TABS.map(([t]) => t)};   // (carry: Help's links too, #1689)
})();
