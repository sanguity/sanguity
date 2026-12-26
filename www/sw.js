/* Sanguity · service worker (#56): keeps the app's own pages, styles, scripts, fonts and icons, so it opens from the
   home screen without a connection.

   It never handles /api/ or anything else outside the list below: those requests go to the network exactly as the
   page made them (every API answer is Cache-Control: no-store), and nothing the API sends is kept here. The one copy
   of records a device may keep for offline viewing is written by the page itself (js/offline.js), only after the
   person turns it on under Account, in its own cache ("sanguity-offline"), which this worker never reads or writes.

   Pages, styles and scripts hold no health data (each page asks the API who is signed in). They're fetched from the
   network first, so an update shows at once, and the kept copy is used only when the network can't be reached. */
"use strict";
// The kept copy's name. A new version when FILES changes (v2: the fonts, #253; v3: a smaller Source Serif, #328; v4:
// the icons' sprite, #257; v5: the sprite's icons for kinds of record, sidebars and menus, #354; v6: the records
// page's store, #271; v7: one sidebar, #266, and About this person in Settings, #267; v8: the command palette, #273;
// v9: renaming and deleting a profile in Settings, #402; v10: the other pages offline, #413; v11: the Medications tab,
// #275; v12: a drop anywhere uploads, #281; v13: the QR codes, #284; v14: the chart kit, #291, and a lab's panel, #296;
// v15: Labs' event track, #294; v16: labs compared, #297; v17: Labs' Latest, #993; v19: General's Demo profile, #1101; v20: General's Sign-in provider, #1109; v21: the emergency card, #1126; v22: notifications, insurance cards, follow-ups, records requests and text recognition, #1130, #1137, #1138, #1133, #1129; v23: their own icons in the sprite, #399; v24: insurance cards cropped and at the desk, #1168; v25: General's This server, #1159; v28: Source Serif gone, Inter the one family; v29: the shared lab pieces, #1268; v30: Sources' Waiting for you, needs-a-look 1; v31: the Documents tab, documents 1; v33: today's doses in their own file, household 2; v34: a lab's explanation in the app, #1520; v35: Household's page, household 3; v36: lab results read from a document, scanned lab results 2; v37: a scanned read's check card, scanned lab results 3; v39: Add documents, documents 2; v48: the Firefly III payments label in Costs, finance 2, #1164; v50: Sources' Documents, #1862; v51: the documents' catalogue, documents 3, #1401; v52: an upload's PDFs and pictures added as documents, #1863; v53: Disconnect says which imports it kept, #1872; v54: names and journal text shown as typed, #1818; v55: documents linked to records, documents 3b, #1766; v56: a settled card keeps its Add as documents offer, #1888; v57: a saved import keeps its Add as documents offer, #1887; v58: the Documents tab says a drop adds documents, #1890; v59: a link to a hidden record says so, #1905; v60: a loaded export says how many document links it left out, #1899; v61: an Undo of a removed record brings its document links back, #1897; v62: Costs' empty note centred, #1765; v63: a text size of your own in Display, #1688; v64: a scroll after a chart's drag isn't cut short, #985; v65: a link made at a local address says so, #1679; v66: Costs' Summary without the period bar, #1381; v67: a share link's page leads each section with one short line, #1375; v68: Phone and watch says who can finish its setup, and one time for the phone's last readings, #1686; v70: Add a medication asks how often, its stop fields behind It has stopped, #1683; v71: the period's presets in whole words, Medications' Over time following the period bar, #1682; v72: a share link asks the name its page is headed by, #1678; v75: Help's page, #1689; v77: visit prep in the activity log, visit-prep 3, #1668; v78: visit prep in an appointment's drawer and Up next, visit-prep 4, #1668; v79: visit prep on the visit summary, its drafts moved in, visit-prep 5, #1668; v80: visit prep's Add from since the last visit, visit-prep 6, #1668; v82: visit prep after the visit, visit-prep 7, #1668; v83: a visit prep whose appointment left the records, visit-prep 7b, #1668; v84: visit-prep 8 (#1668): import-jobs, sharing, guide words; v99: Waiting for you's The date is right and Your answers, needs-a-look 2, #1671, General's Sharing port, sharing-port 2, #1339, and sections of one's own on the emergency card, #1697; v100: one-click update's activity words, updater 2, #1598, and the problem list's conditions in Start from a condition's picker, #1831; v101: an OFX or QFX file's payments labelled in Costs, finance 4, #1164, Document rules on the profile page, documents 4b, #1402, the row with focus kept in sight after a phone turns, #1948, appeals of claims on the page, claim appeals 1b, #1673, every page's scripts deferred with sign-in on auth.css, cold load 1, #1321, and the same visit twice in Waiting for you, needs-a-look 3, #1671; v102: a lab with a code found by that code alone, #1951, a result flagged on its report said as that in the headlines, #1955, What's new on the Overview, whats-new 2, #1670, saved views of Documents and their Overview cards, documents 5, #1402, refill running low on Medications, a medication's drawer and the Overview, refill 4 and 5, #1667, a Quicken (QIF) file's payments labelled in Costs, finance 5, #1164, appeals of claims in Costs, the calendar feed and a letter's draft, claim appeals 2, #1673, and a refused lab spreadsheet's card offering the template, spreadsheet columns 1, #1383; v103: Waiting for you's results in a unit Sanguity can't convert, needs-a-look 4, #1648, the records page's tab scripts loaded as their tab opens, cold load 2a, #1321, Remind me on a medication's supply, in the calendar feed, refill 6, #1667, disputes of providers' bills on Costs, claim appeals 3, #1673, a payments spreadsheet chosen from, finance 7, #1164, and an import's flagged results on its card, a typed-in save and Import history, whats-new 3, #1670, off-site copies under Backups, off-site 4, #156, and each page's own stylesheet, cold load 2b, #1321; v104: train 7 — tests in another unit in an import's review, needs-a-look 5, #1671, a lab's explanation saying its unit in words, explanations 7, #1520, Running low notifications, refill 7, #1667, share links and calendar feeds for the internet and General's Check now, sharing-port 5, #1339, off-site recovery sheet and first-run line, off-site 5, #156, New records notifications and Household's What's new, whats-new 4, #1670, one-click update in the app (js/gen-update.js), updater 5, #1598, app stores' pictures, app-stores 2, #1757, payments files' choices editor and demo data, finance 6, #1164, and early.js fetching the records page's boot requests, cold-load 3, #1321; v105: Documents Inbox suggestion alignment (#1973) and profile initials skipping punctuation (#1974); v106: refill carried-over days in Where it's from (#1960) and defer view save until restore (#1968); v107: wrap period bar controls at 400% text (#1957); v108: focusable #listTitle fallback on drawer close (#417, #1667); v110: unit question when typing lab results in, needs-a-look 6 (#1648, #1671); v111: explanations for lab panels (#1520 slice 8); v113: Sharing's words for links and feeds on and off the sharing port, #1339; v114: a test in two units waits for a choice where it may be two tests, #1671; v120: a slow server's records asked for once, the one-click update's waiting and failed states, the period and payments choices kept, explanations' wording, supply on the guide, #2014, #1598, #1968, #1164, #1520, #1667; v121: words in your records, results' and costs' explanations, WebDAV off-site copies, #1520, #156; v122: a lab spreadsheet's columns matched by hand, and a result's date fixed, #1383, #1671): the worker installs a fresh copy under the new name, and
// activating deletes the old one, with any file no longer listed.
const SHELL = "sanguity-shell-v145";
const SCOPE = new URL(self.registration.scope);
// Every page, style, script, font and icon in www/ (tests/test_pwa.py checks this list against the folder). Not the
// fonts' and icons' licence texts, and not connect-return.html: that's where a connected source's sign-in comes back, with a code
// in the address.
const FILES = [
  "", "index.html", "login.html", "setup.html", "account.html", "import.html", "settings.html", "providers.html", "connect.html",
  "summary.html", "share.html", "admin.html", "sharing.html", "household.html", "help.html",
  "manifest.webmanifest", "css/tokens.css", "css/base.css", "css/app.css", "css/auth.css", "css/summary.css", "css/records.css", "css/sources.css", "css/settings.css", "css/sharing.css", "css/share.css",
  "fonts/inter-v4.001-latin.woff2", "fonts/inter-v4.001-latin-ext.woff2",
  "icons/sprite.svg", "icons/icon.svg", "icons/icon-192.png", "icons/icon-512.png", "icons/maskable-512.png", "icons/apple-touch-icon.png",
  "js/account.js", "js/activity.js", "js/admin.js", "js/admin-sources.js", "js/app.js", "js/chartkit.js", "js/charts.js", "js/connect.js", "js/core.js", "js/costs.js", "js/documents.js", "js/doc-add.js", "js/doc-details.js", "js/doc-bulk.js", "js/doc-links.js", "js/doc-views.js", "js/doc-tags.js", "js/doc-rules.js", "js/dates.js", "js/drawer.js", "js/ecg.js", "js/filters.js", "js/health.js", "js/health-data.js",
  "js/heatmap.js", "js/import-history.js", "js/import-jobs.js", "js/scan-check.js", "js/import-manual.js", "js/import-records.js", "js/import-shl.js",
  "js/import.js", "js/drop.js", "js/journal.js", "js/journal-spots.js", "js/login.js", "js/meds.js", "js/nav.js", "js/offline.js", "js/outside.js", "js/overview.js", "js/providers.js",
  "js/person.js", "js/growth.js", "js/growth-lms.json", "js/pwa.js", "js/ranges.js", "js/rename.js", "js/same.js", "js/settings-nav.js", "js/settings.js", "js/presets.js", "js/setup.js",
  "js/sources.js", "js/summary.js", "js/theme.js", "js/early.js", "js/timeline.js", "js/trends.js", "js/trends-views.js", "js/units.js",
  "js/util.js", "js/util-app.js", "js/share.js", "js/share-links.js", "js/sharing.js", "js/calendar-feed.js", "js/moved.js",
  "sources.html", "js/moved.js", "js/sources-overview.js", "js/sources-waiting.js", "js/sources-page.js", "js/sources-watch.js",
  "js/admin-backups.js",
  "js/admin-offsite.js",
  "js/admin-host.js",
  "js/gen-security.js",
  "js/gen-signin.js",
  "js/notify.js",
  "js/gen-backups.js",
  "js/admin-phone.js",
  "js/gen-about.js",
  "js/gen-demo.js",
  "js/gen-instance.js",
  "js/gen-update.js",
  "js/restart.js",
  "js/gen-ocr.js",
  "js/report.js",
  "guide.html", "js/guide.js",
  "js/help.js",
  "js/cycle.js", "js/sources-cycle.js",
  "js/targets.js",
  "js/sidebar.js", "js/about.js",
  "js/journal-body.js",

  "js/doserow.js", "js/household.js", "js/medlog.js", "js/supply.js", "js/medmine.js", "js/family.js", "js/medications.js", "js/followups.js", "js/requests.js", "js/appeals.js", "js/prep.js", "js/news.js",
  "js/details.js",
  "js/explain.js",
  "js/words.js",
  "js/lab-panel.js",
  "js/lab-ledger.js",
  "js/lab-matches.js",
  "js/compare.js", "js/latest.js",
  "js/event-track.js",
  "js/store.js",
  "js/groups.js", "js/palette.js",
  "js/profile-card.js", "js/insurance.js", "js/cardcrop.js", "js/ins-desk.js",
  "js/emergency.js",
  "js/offline-page.js",
  "js/qr.js",
];

/* the part of a same-origin address after the app's own folder, if it's one of the app's own files: "" for the
   start page, "js/app.js"... Pages and files added later (a new js/ file) are kept too once fetched. */
function shellPath(url) {
  if (url.origin !== SCOPE.origin || !url.pathname.startsWith(SCOPE.pathname)) return null;
  const p = url.pathname.slice(SCOPE.pathname.length);
  if (FILES.includes(p)) return p;
  if (/^[a-z-]+\.html$/.test(p) && p !== "connect-return.html") return p;
  if (/^(css|js|fonts|icons)\/[\w.-]+$/.test(p)) return p;
  return null;
}

self.addEventListener("install", e => {
  // the API never reaches this worker where the browser can route around it (#453): a request it would only pass on
  // still waits for the worker first, and one made as the page is left (settings.js saveLeft, keepalive) was lost then
  if (e.addRoutes && self.URLPattern) e.waitUntil(e.addRoutes({condition: {urlPattern: new URLPattern({pathname: SCOPE.pathname + "api/*"})}, source: "network"}).catch(() => {}));
  // each file on its own: one missing file mustn't stop the rest from being kept. A joined file (JOINED) the browser has
  // already isn't fetched again
  e.waitUntil(caches.open(SHELL).then(c => Promise.all(FILES.map(f =>
    fetch(new Request(new URL(f, SCOPE), {cache: JOINED.test(f) ? "default" : "no-store", credentials: "same-origin"}))
      .then(r => r.ok && c.put(new URL(f, SCOPE), r)).catch(() => {}))))
    .then(() => self.skipWaiting()));
});

self.addEventListener("activate", e => {
  e.waitUntil(caches.keys().then(keys => Promise.all(keys.filter(k => k.startsWith("sanguity-shell-") && k !== SHELL).map(k => caches.delete(k))))
    .then(() => self.clients.claim()));
});

self.addEventListener("fetch", e => {
  const req = e.request;
  if (req.method !== "GET") return;
  const path = shellPath(new URL(req.url));
  if (path == null) return;   // the API, documents, connect/return: the network only, untouched
  e.respondWith(fromNetworkThenKept(req, path));
});

// a page's scripts in the published image (tools/join.py, #1321): each file's name has a digest of its contents
const JOINED = /js\/joined-[\w-]+\.[0-9a-f]{12}\.js/;
// whether page r can be kept: only with its joined scripts, which this worker's list has. A page newer than this worker
// is left to the worker that comes with it, so a connection lost in between never leaves a page without its scripts
const keepsWhole = async r => ((await r.text()).match(new RegExp(JOINED, "g")) || []).every(f => FILES.includes(f));

async function fromNetworkThenKept(req, path) {
  const key = new URL(path, SCOPE).href;   // without the query (?profile=...): the file is the same
  if (JOINED.test(path)) {   // the same name is the same file, and a kept page's may be gone from an updated server
    const kept = await caches.match(key);
    if (kept) return kept;
  }
  try {
    const r = await fetch(req);
    // a proxy answering for a server that's off or restarting: the kept file, where there is one (pwa.js SgOffline.down)
    if (r.status >= 502 && r.status <= 504) return await caches.match(key, {cacheName: SHELL}) || r;
    if (r.ok && r.type === "basic" && !r.redirected) {
      const copy = r.clone(), whole = /(^|\.html)$/.test(path) ? keepsWhole(r.clone()) : Promise.resolve(true);
      whole.then(ok => ok && caches.open(SHELL).then(c => c.put(key, copy))).catch(() => {});
    }
    return r;
  } catch (err) {
    const kept = await caches.match(key, {cacheName: SHELL});
    if (kept) return kept;
    return new Response("Sanguity can't reach its server, and this page isn't kept on this device yet.",
      {status: 503, headers: {"Content-Type": "text/plain; charset=utf-8", "Cache-Control": "no-store"}});
  }
}
