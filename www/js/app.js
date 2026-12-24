/* Sanguity · tabs, render dispatch and startup (signs in, picks the profile, loads its data, settings and watch data).
   Plain script, loaded in order by index.html; all files share one global scope. */
"use strict";
/* ---------------------------------------------------------------- tabs & boot */
/* "health" is Body and activity (watch, sleep and smart-scale data) and "labs" is Labs, the chart and heatmap of
   the lab results (#172): Trends and Lab heatmap were two tabs, and their old ids still open Labs (TAB_ALIAS, core.js) */
const TABS = SgNav.TABS;   // the top bar's links to them (nav.js, #264)
/* the profile's tab layout (#40, CFG.tabs): its order, and the hidden tabs, which leave the top bar (nav.js puts
   them in it); asking for a hidden tab (a saved view, a link, a button elsewhere) opens the first shown one. The
   server gives a layout saved with the old tabs in the new ones (server/settings.py, tab_layout) */
let TAB_ORDER = [...TABS], TAB_HIDDEN = new Set();
const shownTabs = () => TAB_ORDER.filter(t => !TAB_HIDDEN.has(t));
function applyTabs(cfg) { ({order: TAB_ORDER, hidden: TAB_HIDDEN} = SgNav.layout(cfg)); }
/* the tab in the address (#208), with its view (#442): index.html#overview, #health, #medications (#275), #timeline,
   #timeline-journal (the Timeline as the journal, #277), Labs' views each at its own, #labs-chart (its charts),
   #labs-heatmap, #labs-compare (#297) and #labs-latest (#993), and #labs alone Labs where it opens (labsHome, core.js:
   the view picked, else Latest, #997, #1160; another page's tab bar links there; #1026: it was the
   charts too, so a chart reloaded came back as Latest or the view picked), #costs (Costs' Summary, #1163), #costs-claims or #costs-paid (what
   you paid, #278); the old #trends and #heatmap still open Labs as charts or the heatmap. What follows a ? is left out (#costs?drug=… named a drug's claims until #1524: no address names one now). An
   address with no # opens the tab last used (save(), core.js). tabOfHash: the address's [tab, its
   view], or null; setView: a view, by its name, on the tab it belongs to */
const HASH_TABS = {...TAB_ALIAS, labs: ["labs", "home"], "labs-chart": ["labs", "chart"], "labs-heatmap": ["labs", "heatmap"], "labs-compare": ["labs", "compare"], "labs-latest": ["labs", "latest"], timeline: ["timeline", "timeline"], "timeline-journal": ["timeline", "journal"],
  costs: ["costs", "summary"], "costs-claims": ["costs", "claims"], "costs-paid": ["costs", "paid"]};   // (#1163: Summary first)
const tabOfHash = () => { const h = hashName().toLowerCase().replace(/\?.*/s, ""); return HASH_TABS[h] || (TABS.includes(h) ? [h] : null); };
const tabHash = () => "#" + state.tab + (state.tab === "labs" ? "-" + state.labsView : state.tab === "timeline" && state.tlView === "journal" ? "-journal"
  : state.tab === "costs" && costState.view !== "summary" ? "-" + costState.view : "");
function setView(v) {
  if (v === "home") state.labsView = labsHome();   // (#labs alone, #1026)
  else if (LABS_VIEWS.includes(v)) state.labsView = v;
  else if (v === "timeline" || v === "journal") state.tlView = v;
  else if (v === "summary" || v === "claims" || v === "paid") costState.view = v;
}
/* the address follows the tab shown: a new history entry when someone picks another tab or another view of one (push:
   each tab's view switch too, #442), so Back and Forward move between them; the boot, an old alias and the app's own
   switches replace the entry instead. history's own
   calls fire no hashchange, so the listener below doesn't run again. At the boot, another # in the address (Add →
   Journal entry's #new-journal-entry) is left for its page to read */
function tabAddress(push) {
  const h = tabHash();
  if (location.hash === h || (!booted && location.hash.length > 1 && !tabOfHash())) return;
  // (#1354) a drawer's entry left behind as it closed (drawer.js drawerStale) is this one's: Back never lands on its address
  const stale = drawerStale();
  try { if (push && !stale) history.pushState(null, "", h); else history.replaceState(stale ? drawerUnmarked() : history.state, "", h); } catch (e) {}
}
const pickTab = (t, view) => switchTab(t, view, true);   // someone chose it: a tab, a tile, a button that opens a tab
/* t: a tab, or an old id ("trends", "heatmap": the Labs tab in that view); view: Labs' "chart" or "heatmap", the
   Timeline's "timeline" or "journal" (#277), or Costs' "claims" or "paid" (#442), if given; push: someone picked it
   (pickTab), so Back returns to the tab, or the view, before. The Timeline picked from elsewhere (an event, a medication's dates) is the timeline itself; its own tab
   link opens it as it was last shown, as Labs' does */
let tabLeaving = false;
function switchTab(t, view, push) {
  // (#1354) words typed in the drawer: another tab is shown only once Discard is chosen. Back or a link has moved the address
  // already: put back where it was, and a question already up (the first Back's) is the one answered
  if (!tabLeaving) {
    let to = TAB_ALIAS[t]?.[0] ?? t;
    if (!shownTabs().includes(to)) to = shownTabs()[0];
    if (to !== state.tab && drawerHolds()) {
      if (!push && location.hash !== tabHash()) try { history.replaceState(drawerUnmarked(), "", tabHash()); } catch (e) {}
      drawerGuard(() => { tabLeaving = true; try { switchTab(t, view, push); } finally { tabLeaving = false; } });
      return;
    }
  }
  if (catsKept && t !== "timeline") { state.cats = catsKept; catsKept = null; }   // a link's kinds were for the Timeline's visit (#475): the person's own elsewhere (#479)
  if (TAB_ALIAS[t]) [t, state.labsView] = TAB_ALIAS[t];
  if (t === "timeline" && push && !view) view = "timeline";
  setView(view);
  if (!shownTabs().includes(t)) t = shownTabs()[0];
  const changed = t !== state.tab;
  // details belong to the tab they were opened from; the drawer's own history entry (drawer.js, #1354) becomes the tab's
  const over = changed && drawer.classList.contains("open") && drawerOnEntry();
  if (changed && drawer.classList.contains("open")) { drawerKeepEntry = over; closeDrawer({force: true}); drawerKeepEntry = false; }   // force: asked above (drawerGuard)
  if (changed) closeRename(false);   // (rename.js: kept over a click elsewhere, #772, not over another tab)
  periodLeave(t);   // (a period for one tab's visit alone, core.js periodVisit)
  hideTip(); state.tab = t;
  for (const k of TABS) { $("#tab-" + k).setAttribute("aria-current", t === k ? "page" : "false"); $("#view-" + k).hidden = t !== k; }   // the top bar's link (nav.js, #264)
  SgNav.fit();   // kept in sight: out from under More if it was there (#265)
  // on a phone the tabs are a row that scrolls sideways: the one shown in the middle of it
  { const b = $("#tab-" + t), bar = $(".tabs"); if (b.parentElement === bar && bar.scrollWidth > bar.clientWidth) bar.scrollTo({left: bar.scrollLeft + b.getBoundingClientRect().left - bar.getBoundingClientRect().left - (bar.clientWidth - b.offsetWidth) / 2, behavior: smoothly()}); }
  { const b = $("#tab-" + t); $("#tabTitle").textContent = b.textContent; viewTitle([b.textContent, PROFILE && PROFILE.name].filter(Boolean).join(" · "), changed && booted && b.textContent); }   // "Labs · Ben · Sanguity"; said once opened (#209), from the tab bar too: its links' aria-current isn't reliably said (#1075)
  periodBar();
  renderAll();
  if (changed) window.scrollTo({top: 0, left: 0, behavior: "instant"});   // each tab starts at the top
  tabAddress(push && !over);   // #208: a new entry when the tab or its view changed (#442)
}
/* the records bar: its period, on every tab and view with time that follows it (#171); each tab's own filters are in
   the tab (the Timeline's kinds and search in its Events card's header, #277; Labs' lab names in its list's, #192).
   Not on a profile with nothing a period could leave out (periodless), nor on the Overview, Documents (a Year facet instead, documents.js), Words (static explanations, words.js) or Costs' Summary (its own Year, #1301, #1381):
   called as a tab is switched to and as Costs draws a view. Shown again, its Since buttons are fitted to the row,
   which they can't be while it's hidden (core.js presetsFit) */
function periodBar() {
  const f = $(".filters"), t = state.tab, was = f.style.display === "none";
  const off = periodless() || t === "overview" || t === "documents" || t === "words" || t === "costs" && typeof costState === "object" && costState.drawn === "summary";
  f.style.display = off ? "none" : "";
  if (was && !off && booted) presetsFit();
}
/* the tabs are links (#264): Tab reaches each, Enter or a click opens it here, Labs as it was last shown; one opened in
   a new window (Ctrl, ⌘ or Shift) is the browser's. One picked under More (#265) comes into the bar, with focus. Where
   the browser has them, and less motion isn't asked for, the page changes as a View Transition */
for (const k of TABS) $("#tab-" + k).addEventListener("click", ev => {
  if (ev.ctrlKey || ev.metaKey || ev.shiftKey || ev.altKey || ev.button) return;
  ev.preventDefault();
  const fromMore = !!ev.currentTarget.closest("[role=menu]");
  const go = () => { pickTab(k, k === "timeline" ? state.tlView : null); if (fromMore) $("#tab-" + k).focus({preventScroll: true}); };
  if (k === state.tab || !document.startViewTransition || matchMedia("(prefers-reduced-motion: reduce)").matches) go();
  else document.startViewTransition(go);
});
let booted = false;
let tabsAllIn = false;   // (#1321, cold-load 2) every tab's scripts in: tabFiles, below (tests wait for it)
/* (#1321, cold-load 2) the scripts of the tabs the first load doesn't need, loaded the first time their tab is opened
   and, once the page is ready, in the background (boot, below). Each file is fetched once and run once, in this order
   (an inserted script with async off runs in the order inserted); one that failed is asked for again next time. Every
   file is in sw.js's FILES, so the service worker keeps them for offline use (tests/test_pwa.py) */
const TAB_FILES = {"labs": ["growth", "trends", "trends-views", "lab-panel", "lab-matches", "event-track", "heatmap", "compare", "latest", "health"], "health": ["growth", "health"], "costs": ["costs"], "words": ["words"]};
const tabGot = {}, tabDone = new Set();   // file: its promise; the files that have run
const tabIn = t => (TAB_FILES[t] || []).every(f => tabDone.has(f));
function tabFiles(t) {
  return Promise.all((TAB_FILES[t] || []).map(f => tabGot[f] ||= new Promise((ok, no) => {
    const s = el("script", {src: `js/${f}.js`});
    s.async = false;
    s.onload = () => { tabDone.add(f); tabsAllIn = Object.keys(TAB_FILES).every(tabIn); ok(); };
    s.onerror = () => { delete tabGot[f]; s.remove(); no(new Error(f)); };
    document.body.append(s);
  })));
}
/* go once tab t's scripts are in (at once if they are); if they can't be loaded, the tab, saying so */
const tabThen = (t, go) => tabIn(t) ? go() : tabFiles(t).then(go, () => pickTab(t));
/* the tab shown while its scripts are on their way: a line saying so, the rest of it hidden (aria-busy, app.css); drawn
   once they're in, if it's still the tab shown. Asked again (renderAll as the records change), it only says so again */
const tabWaiting = new Set();
function tabWait(t) {
  const sec = $("#view-" + t), name = $("#tab-" + t).textContent.trim();
  let line = sec.querySelector(":scope > .tab-wait");
  if (!line) { line = el("p", {class: "hint tab-wait", role: "status"}); sec.prepend(line); }
  sec.setAttribute("aria-busy", "true");
  line.replaceChildren(`Loading ${name}…`);
  if (tabWaiting.has(t)) return;
  tabWaiting.add(t);
  tabFiles(t).then(() => {
    tabWaiting.delete(t);
    const had = line.contains(document.activeElement);
    line.remove(); sec.removeAttribute("aria-busy");
    if (state.tab !== t) return;
    periodBar(); keepFocus(renderAll);
    if (had || document.activeElement === document.body) $("#tab-" + t).focus({preventScroll: true});
  }, () => {
    tabWaiting.delete(t);
    line.replaceChildren(`Couldn't load ${name}. Check the connection and try again. `, el("button", {class: "btn small", type: "button", text: "Try again",
      onclick: () => { line.tabIndex = -1; line.focus(); tabWait(t); }}));
  });
}
// Back, Forward, a link or a typed address: the tab it names (an old alias's # becomes its tab's own)
addEventListener("hashchange", ev => {
  // Add's forms open in the drawer, Add's link's entry its own when the tab's address is the one before it (drawer.js)
  try { drawerAddFrom = new URL(ev.oldURL).hash; } catch (e) {}
  try { return hashGo(); } finally { drawerAddFrom = null; }
});
function hashGo() {
  // Add → Add a medication (medmine.js, #1092): on a profile with nothing imported too, its first medication of its own
  if (location.hash === "#add-medication" && (booted || PROFILE && !DATA)) return medAddResume();
  if (/^#(family-history|add-relative)$/.test(location.hash) && (booted || PROFILE && !DATA)) return famResume();   // (#1134)
  if (location.hash === "#add-followup" && (booted || PROFILE && !DATA)) return fuAddResume();   // (followups.js, #1138)
  if (location.hash === "#add-documents" && (booted || PROFILE && !DATA)) return docAddResume();   // (doc-add.js, documents 2)
  if (/^#(records-request|link-import-\d+)$/.test(location.hash) && (booted || PROFILE && !DATA)) return rqAddResume();   // (requests.js, #1133)
  if (!booted) return;
  if (location.hash === "#log-dose") return logDose();
  const t = tabOfHash();
  if (t) switchTab(t[0], t[1]);
}
/* Add → Log a dose (#264): today's doses (medlog.js) on the Medications tab, where the log lives (#275), or on the
   Overview while that tab is hidden, the first button focused; with none to log (no current medication, no records
   yet, or a profile you can only view: an address typed in), a toast says why. Add offers it only for a profile with
   a current medication (doseOffer, #401) */
function logDose() {
  // the address the tab's again (a reload doesn't do it twice), then the tab, asked once with words typed in the drawer
  // (Gemini review G9: Discard closed the drawer and stayed on the tab, as medAddResume's medAddGo does)
  try { history.replaceState(history.state, "", location.pathname + location.search + (DATA ? tabHash() : "")); } catch (e) {}
  logDoseGo();
}
function logDoseGo() {
  if (drawerHeld(logDoseGo, arguments)) return;   // words not saved in the drawer: asked first (drawer.js)
  if (drawer.classList.contains("open")) closeDrawer({force: true});   // force: asked above, or nothing to ask; the drawer goes on its own tab too (switchTab closes it only for another, re-review I-A)
  const t = shownTabs().includes("medications") ? "medications" : "overview";
  if (DATA) switchTab(t);
  const card = canEdit() && $(t === "medications" ? "#medToday" : "#ovDoses");
  const first = card && (card.querySelector(".dose-quick button") || card.querySelector("button"));
  if (!first) {
    toast(!canEdit() ? `You can view ${PROFILE.name}: its owners and editors log its doses.`
      : `${PROFILE.name} has no current medication to log a dose for.`);
    return;
  }
  card.scrollIntoView({block: "start"});
  first.focus({preventScroll: true});
}
const doseOffer = () => $("#doseLink").toggleAttribute("data-none", !DATA || !MEDS.some(mrOnToday));   // nav.js hides it then (#401); not for one that starts after today (#1359)
$("#optMarks").onchange = e => { state.marks = e.target.checked; renderCharts(); save(); };
$("#optSmooth").onchange = e => { state.smooth = e.target.checked; renderCharts(); save(); };
/* the page header's headline slot (#1270, index.html #tabHd): a tab's renderer gives its headline sentence and the lead
   under it (text or nodes), the sentence an h2 in the page's large type under the bar with the tab's name, its h1
   (#tabTitle), always in sight there; with no sentence, the bar's name alone, any lead under it. renderAll empties it
   (and the bar's tools, the Overview's period) before the tab draws, so a tab without a headline of its own shows its
   name, never the last tab's sentence */
function tabHead(head, ...lead) {
  const h = $("#tabHead"), l = $("#tabLead"), kids = present(...lead);
  h.textContent = head || ""; h.hidden = !head;
  l.replaceChildren(...kids); l.hidden = !kids.length;
  $("#tabTitle").classList.remove("vh");   // (an empty profile's card hid it, emptyCard)
}
function renderAll() {
  if (!DATA) return;   // no records (an empty profile's card, #199): nothing to draw, as when the window is resized
  tabHead();
  $("#pageTools").replaceChildren();
  renderFilters();
  renderFilterSum();   // what the filters leave out, and the Filters button's count (#190, filters.js)
  $("#optMarks").checked = state.marks; $("#optSmooth").checked = state.smooth;
  if (!tabIn(state.tab)) tabWait(state.tab);   // (#1321) its scripts on their way: drawn once they're in
  else if (state.tab === "timeline") renderTimelineTab();   // the timeline or the journal (timeline.js, #277)
  else if (state.tab === "labs") renderLabs();
  else if (state.tab === "costs") renderCosts();
  else if (state.tab === "health") renderHealth();
  else if (state.tab === "medications") renderMedications();   // medications.js (#275)
  else if (state.tab === "documents") renderDocuments();   // documents.js (documents 1, #1399)
  else if (state.tab === "words") renderWords();           // words.js (#1520 slice 11)
  else renderOverview();
  phoneBar();   // on a phone, Body's and Labs' period beside Show (core.js, #615)
  if (tabIn("labs")) labAgain();   // a lab's panel in the drawer, for the period now shown (lab-panel.js, #296)
  save();
}
/* the parts of the records each tab shows (store.js, #271): when one changes (a dose logged, an entry or an edit
   saved), the tab shown is drawn again in place, its scroll and focus kept; the others are drawn when they're opened */
const TAB_SHOWS = {overview: ["events", "labs", "medications"], health: ["events"], medications: ["events", "medications"],
  timeline: ["events", "medications", "journal"], documents: ["events"], words: ["labs"], labs: ["events", "labs", "medications", "journal"], costs: ["events", "costs"]};
storeOn(STORE_PARTS, parts => {
  if (parts.has("medications")) doseOffer();
  if (booted) periodBar();   // the first record, or none left
  if (booted && TAB_SHOWS[state.tab].some(p => parts.has(p))) keepFocus(renderAll);
});
/* no records to show (an empty profile, none shared, or an error): a message instead of the tabs, and none of the
   controls that would render them, since those need DATA and the tab sections this replaces. One empty state
   (emptyState, util-app.js: #199), or the words of an error. The page's h1 kept over it, named by head (#514: with no
   profile, or on an empty one, the page had none; it's the tab's name again once records come), and the document's
   title with it */
let mainKids = null;   // the tabs' sections, kept for an empty profile's first records (recordsFirst)
function emptyCard(head, ...kids) {
  loaded();
  $(".tabs").hidden = true; $(".filters").hidden = true;
  const one = kids.length === 1 && kids[0].nodeType ? kids[0] : el("div", {class: "card"}, ...kids);
  one.classList.add("empty");
  const main = document.querySelector("main");
  mainKids ??= [...main.childNodes];
  const hd = mainKids.find(n => n.id === "tabHd"), h1 = hd.querySelector("h1");   // the page header (#1270): only its h1, unseen, the card saying it
  h1.textContent = head; h1.classList.add("vh"); hd.querySelectorAll("p, h2").forEach(p => p.hidden = true);
  viewTitle(head);   // the browser tab's title says it too (#518: "Sanguity" alone; the tab's name once records come)
  // (offline with no records kept, the banner has the page's h1: offline.js notAvailable, #424)
  const bar = mainKids.find(n => n.classList?.contains("filters"));   // the period bar, hidden, kept in the page for what reads it (core.js)
  main.replaceChildren(...present(document.querySelector("#offlineBanner > h1") ? null : hd, bar, one));
}
/* an empty profile's first records, saved from the upload dialog (drop.js, #504): its tabs in place of the empty
   card, drawn as the page draws them when it loads, without loading it again (the toast's Undo, the dialog's other
   reviews and a file still sending stay). Records that come while they're being drawn are drawn in place after */
let firstDrawn = null;
function recordsFirst(data) {
  if (firstDrawn || DATA) return (firstDrawn || Promise.resolve()).then(() => recordsAgain(data));
  if (mainKids) document.querySelector("main").replaceChildren(...mainKids);
  $(".tabs").hidden = false; $(".filters").hidden = false;
  return firstDrawn = recordsDraw(data);
}
/* the profile's records read again (an import saved from the upload dialog, drop.js, or undone: sg:imports below)
   drawn in place, with the watch data and cycle records, which come apart from them (#522: an Apple Health zip's
   readings and cycle records, which only a reload drew, and an Undo left drawn); read as recordsDraw reads them, then
   joined to the records (storeRecords). One at a time, each after the last (#526: two together put the cycle records
   in twice) */
let againLast = Promise.resolve();
function recordsAgain(data) {
  return againLast = againLast.catch(() => {}).then(async () => {
    await watchLoad();
    await cycleLoad();
    missedSay();
    storeRecords(data);
  });
}
/* a profile with no records at all (GET .../data's 204): drawn as one with nothing imported (records.journal_page's
   shape, no entries), so its tabs stay, each with its own empty state and the Overview's Get started (ovStart), as
   the guide shows them, rather than one card in place of them all */
const noRecords = () => ({imports: {}, events: [], details: {}, labs: [], costs: [], journal: [], labNames: {}});
/* the profile shown has nothing at all yet (noRecords, or none of it left): its first record is shown where it is */
const recordless = () => !DATA || !Object.keys(DATA.imports || {}).length && !DATA.events.length && !DATA.labs.length
  && !(DATA.journal || []).length && !MEDS.length && !WATCH;
/* nothing a period could leave out: not even what comes with no import, bills, payments, cycle records or doses */
const periodless = () => recordless() && !((DATA?.oop || {}).bills || []).length && !((DATA?.outOfPocket || {}).payments || []).length && !CYCLE.length && !DOSES.length;
/* an import of the profile shown undone (a toast's Undo, import-jobs.js told, #508): its records read again and drawn
   in place (recordsAgain: its watch data and cycle records too, #522), none left drawn as a profile with no records
   (noRecords), as a reload would show it; focus, where the import's card isn't shown (the upload dialog closed), on
   the tab's own link (it's always in the bar, nav.js), else its first heading shown */
document.addEventListener("sg:imports", ev => {
  const d = ev.detail;
  if (!d.undone || !PROFILE || d.pid !== PROFILE.id || !(DATA || firstDrawn)) return;
  d.wait((async () => {
    await firstDrawn;   // (an empty profile's first records still being drawn)
    const r = await api(`profiles/${PROFILE.id}/data`);
    if (r.status === 200 || r.status === 204) {
      await recordsAgain(r.status === 200 ? await r.json() : noRecords());
      // the drawer showing one of the import's records, or a medication only it brought, closes (#513: it stayed, with
      // its pencil, ⋯ and Source link), and whatever else it shows that's gone with it (drawerStill, #517: an upcoming
      // appointment); focus where it closes to (drawer.js)
      if (drawer.classList.contains("open") && (state.selEv != null && !byId.has(state.selEv) || drawer.dataset.med != null && !medShown()
          || drawerStill && !drawerStill())) closeDrawer();
      d.focus =[$("#tab-" + state.tab), ...document.querySelectorAll(`#view-${state.tab} h2:not(.vh)`)].find(h => h.checkVisibility());
    }
  })());
});
/* another profile: the page again (nav.js remembers the choice first), on the tab that profile last showed here, so
   the address loses its tab's # (#208) */
function renderProfileMenu() {
  $("#profile").onchange = () => { try { history.replaceState(history.state, "", location.pathname + location.search); } catch (e) {} location.reload(); };
}
/* a connected source that stopped syncing (#102): one line under the header, linking to it. Owners and editors can
   fix it, so theirs is a warning; viewers get a quieter note that the records may be behind */
async function syncWarning(pid) {
  let d;
  try { const r = await api(`profiles/${pid}/connections/warnings`); if (!r.ok) return; d = await r.json(); } catch (e) { return; }
  const w = d.warnings, box = $("#syncWarn");
  if (!w.length) { box.hidden = true; return; }
  const more = w.length > 1 ? ` (and ${w.length - 1} more)` : "";
  const link = el("a", {href: `sources.html?profile=${pid}#conn-${w[0].connection}`}, d.can_fix ? "Portals and health plans " : "Details ", icon("arrow-right"));
  box.classList.toggle("quiet", !d.can_fix);
  box.replaceChildren(d.can_fix ? el("span", {}, icon("triangle-alert", {label: "Warning:"}), " " + w[0].text + more) :
    el("span", {text: `Records from ${w[0].source} may be out of date: ${w[0].text.replace(/^[^:]*: /, "")}${more}`}), link);
  box.hidden = false;
}
/* this profile's settings (changed on the Settings page) -> whether they could be loaded; if not, those in use stay */
async function settingsLoad() {
  try {
    const s = await api(`profiles/${PROFILE.id}/settings`);
    if (!s.ok) throw new Error(s.status);
    applySettings(await s.json());
    return true;
  } catch (e) { console.warn("settings not loaded:", e.message); return false; }
}
/* the watch data, optional: a phone's, watch's or scale's (204: none now, #526); not loaded is said, never as none.
   Offline, the kept copy's answer is all there is */
async function watchLoad() {
  let ok = false;
  try {
    const w = await api(`profiles/${PROFILE.id}/watch`);
    if (w.status === 200) WATCH = await w.json(); else if (w.status === 204) WATCH = null;
    ok = w.ok;
  } catch (e) {}
  missed("watch", !ok && !OFFLINE.on);
}
/* parts of this page that couldn't be loaded, each said in one line at the top with a Try again, so what's missing
   isn't taken for what the records say. In here while it's missing: a key of MISSED_SAYS */
const MISSED = new Set();
const MISSED_SAYS = {settings: "Your settings couldn't be loaded, so your own ranges, milestones, names and units aren't used.",
  watch: "The watch data couldn't be loaded, so readings from a phone, watch or scale are missing here.",
  cycle: "Cycle tracking, where it's on, couldn't be loaded."};
const missed = (part, is) => { if (is) MISSED.add(part); else MISSED.delete(part); };
function missedSay() {
  let p = document.getElementById("missedSay");
  if (!MISSED.size) { p?.remove(); return; }
  if (!p) $("#syncWarn").after(p = el("p", {class: "sync-warn", id: "missedSay", role: "status"}));
  p.replaceChildren(...present(Object.keys(MISSED_SAYS).filter(k => MISSED.has(k)).map(k => MISSED_SAYS[k]).join(" ") + " ",
    OFFLINE.on ? null : el("button", {class: "btn small", type: "button", text: "Try again", onclick: () => location.reload()})));
}
/* while the records are on their way, a line saying so (not for a load quicker than 400 ms); loaded(): it goes */
const loaded = (() => {
  let line = null;
  const t = setTimeout(() => { line = el("p", {class: "hint tab-wait", role: "status", text: "Loading your records…"}); document.querySelector("main").prepend(line); }, 400);
  return () => { clearTimeout(t); line?.remove(); };
})();
(async function boot() {
  const dates = datesReady();   // this person's time zone and date format (dates.js), read alongside the rest
  let data;
  try {
    const m = await api("me");
    if (m.status === 401) { const s = await api("setup").then(r => r.json()).catch(() => ({})); location.replace(s.needed ? "setup.html" : "login.html"); return; }
    if (!m.ok) throw new Error(noAnswer(m));
    ME = await m.json();
    if (ME.user.must_change_pw) { location.replace("settings.html#password"); return; }
    if (ME.user.needs_two_factor) { location.replace("settings.html#twofa"); return; }
    // (household 4, #1669) Start on Household: the app's root, with no profile named (sign-in lands here), opens Household; an address naming a profile or a tab opens it
    if (ME.household_start && !location.search && !location.hash) { location.replace("household.html"); return; }
    $("#who").textContent = ME.user.username;
    doseOffer();   // none until the records are here (#401)
    // the first-run guide and the empty states (#199): with no profile, make one (guide.html?new)
    if (!ME.profiles.length) {   // (with the account's own theme, as Settings shows it, #433)
      const u = await api("settings/user").then(x => x.ok ? x.json() : null).catch(() => null);
      if (u) applyTheme(u.theme, u.inRange, u.tone, u.textSize);
      emptyCard("No health profile yet", sgMayNew(ME)   // (#1001: an admin's alone, on this server: who to ask, nothing to create)
        ? emptyState(`No health profile is shared with you yet: create one of your own, or ask a profile's owner to share theirs with ${ME.user.username}.`, {href: "guide.html?new", text: "Create a profile"})
        : emptyState(`No health profile is shared with you yet: ask a profile's owner to share theirs with ${ME.user.username}, or an admin to create one for you.`));
      if (typeof sgEarlyEnd === "function") sgEarlyEnd();
      return;
    }
    // the top bar's picker (nav.js, #170): the profile the address names, else this browser's last, else the first
    const pid = SgNav.profiles(ME.profiles);
    PROFILE = ME.profiles.find(p => p.id === pid);
    if (!PROFILE) { loaded(); if (typeof sgEarlyEnd === "function") sgEarlyEnd(); return; }   // (app test a3) the address names a profile that isn't yours: nav.js says so, and none is opened
    hLoad();
    renderProfileMenu();
    if (sgConnected(ME)) syncWarning(PROFILE.id);   // (#1096) none while connected sources are off
    explainLoad();   // a lab's explanation and its page (explain.js, #163, #1520), alongside the records
    const r = await api(`profiles/${PROFILE.id}/data`);
    if (r.status === 401) { location.replace("login.html"); return; }
    if (r.status >= 500) { const j = await r.json().catch(() => ({})); throw new Error(j.detail || noAnswer(r)); }
    if (r.status === 204) {   // no records yet (#199): the getting-started guide, opened by itself the first time
      if (PROFILE.role === "owner" && !PROFILE.demo && ME.profiles.filter(p => !p.demo).length === 1) {   // your own profile, and your only one (the demo beside it doesn't count, #1101)
        const u = await api("settings/user").then(x => x.ok ? x.json() : {}).catch(() => ({}));
        if (u.guide === "" && !location.hash) { location.replace(`guide.html?profile=${PROFILE.id}`); return; }   // not seen yet (it opens by itself once: the guide marks it "shown"); not when Add sent them to do something here (#479), or a tab was chosen (the sidebar's, from the guide itself: it sent them back there)
      }
      data = noRecords();   // its tabs, each empty (noRecords)
    } else {
      if (!r.ok) throw new Error(noAnswer(r));
      data = await r.json();
    }
    // asked once more; still not loaded, the defaults are used, said so, and nothing is called in range or saved over (RANGES_LOST)
    if (!await settingsLoad() && !await settingsLoad()) { RANGES_LOST = true; MISSED.add("settings"); }
  } catch (e) { if (typeof sgEarlyEnd === "function") sgEarlyEnd(); emptyCard("Records", e.message === noServer() ? noServer() : "Couldn't load the records: " + e.message); return; }
  await recordsDraw(data);
  try { performance.mark("sanguity:ready"); } catch (e) {}   // the records page is ready: what docs/performance.md times (#201)
  if (typeof sgEarlyEnd === "function") sgEarlyEnd();   // (#1321, cold load 3b) early.js's answers nobody took, let go
  for (const t of Object.keys(TAB_FILES)) tabFiles(t).catch(() => {});   // (#1321) every other tab's scripts now, so one opened later is drawn at once
  journalSaved();   // the first entry on a profile with no records, saved: the page again, with it open (journal.js, #477)
  journalResume();  // Add → Journal entry from another page (journal.js)
  SgPalette.resume();   // a lab or an event chosen in the command palette on another page (palette.js, #273)
  if (location.hash === "#log-dose") logDose();   // arriving from Add on another page (nav.js)
  medAddResume();   // Add → Add a medication, from here or another page (medmine.js, #1092)
  medOftenLost();   // Add a medication's How often not saved before the page loaded again (medmine.js, #1683)
  famResume();   // the palette's Family history or Add a relative, from here or another page (family.js, #1134)
  fuAddResume();    // Add → Follow-up (followups.js, #1138)
  docAddResume();   // Add → Document (doc-add.js, documents 2, #1400)
  rqAddResume();    // Add → Records request, and an import's result linking a request (requests.js, #1133)
})();
/* the records drawn: as the page loads, or an empty profile's first (recordsFirst) */
async function recordsDraw(data) {
  applyTabs(CFG.tabs);
  if (!RANGES_LOST) applyTheme(CFG.theme, CFG.inRange, CFG.tone, CFG.textSize);   // this user's default theme (#45), unless this browser has its own (the light/dark toggle), and In-range results (#1108), the tone (#1316) and the text size (#1688)
  // these three are waited for 2 s at most: the page is drawn without one still on its way, and again in place once it's in
  const enough = new Promise(r => setTimeout(r, 2000));
  const soon = got => { let late = false; got.then(() => { if (late && booted) keepFocus(renderAll); }); return Promise.race([got, enough.then(() => { late = true; })]); };
  const explained = soon(explainLoad());   // the labs' explanations, so the ?s are there at the first draw (#163, #1520)
  const seen = soon(ltSeenLoad());   // what's new to this account on Latest (core.js, #1259), alongside the rest
  const news = soon(newsLoad());   // what others' imports brought since this account's Done (news.js, #1670), alongside the rest
  const workouts = hAsk(data);   // the visits the workout rules count (health-data.js, #1468), so Body is drawn once, with them
  await watchLoad();
  await datesReady();   // before any time is read: one without an offset is this person's wall-clock time
  storeRecords(data);   // the records, the watch's joined to them, ready to draw (store.js, #271)
  if (RANGES_USED) for (const n of document.querySelectorAll(".range-note")) n.textContent += RANGE_NOTE_SETTINGS;
  await cycleLoad();   // cycle tracking, only when turned on and for owners and editors (cycle.js, #183)
  await seen;
  await news;
  await workouts;
  storeSpan();
  // when the records were built from their imports, and the watch's last sync: not the build's own name (a file's,
  // the owner's report), but the demo's, which says it's made up (#1101); a profile of imports alone has no build to
  // name (#199: it said "undefined · built"). Each date whole on its line (no-break spaces; a time may go to the next)
  const nb = d => d.replace(/ /g, "\u00a0").replace(/,\u00a0(?=\d{1,2}:)/, ", ");
  $("#meta").textContent = [PROFILE?.demo && DATA.source, DATA.built && "records imported " + nb(fmtD(DATA.built)), watchSynced() && "watch synced " + nb(fmtDT(watchSynced()))]
    .filter(Boolean).join(" · ");
  SgNav.synced(watchSynced());   // and in the sidebar's foot (nav.js)
  restore();   // a saved period naming a milestone that's since gone is All (setPeriod)
  // Labs opens on Latest till a view's picked (#997, #1160), whatever was shown last; #labs
  // alone opens it there too, and each view's own address that view (#1026)
  if (!labsPicked) state.labsView = labsHome();
  const arrived = tabOfHash();
  if (arrived) { state.tab = arrived[0]; setView(arrived[1]); }
  // a journal and nothing imported (#472): the Timeline's Journal view, where its entries are, unless the address
  // names another tab; a watch's alone (#477: a phone connected first), Body and activity, where its charts are
  else if (DATA.imports && !Object.keys(DATA.imports).length) {
    if (WATCH && !(DATA.journal || []).length && shownTabs().includes("health")) state.tab = "health";
    // medications of your own and no journal (#1091): Medications, where they are
    else if (MEDS.length && !(DATA.journal || []).length && shownTabs().includes("medications")) state.tab = "medications";
    // follow-ups or records requests alone (#1138, #1133): the Overview, whose card lists them
    // nothing at all (noRecords): the Overview too, its Get started first (ovStart)
    else if (!(DATA.journal || []).length) state.tab = "overview";
    else [state.tab, state.tlView] = ["timeline", "journal"];
  }
  const drug = medCostsArrive(arrived?.[0] === "costs");   // (a drug's claims opened in a new tab, #452, #1524)
  if (!state.sel.size) state.sel = startLabs();   // the default saved view, else trends.defaultLabs (trends.js)
  if (state.preset !== "custom" || !(state.to > state.from)) setPeriod(state.preset);
  await explained;
  await tabFiles(shownTabs().includes(state.tab) ? state.tab : shownTabs()[0]).catch(() => {});   // (#1321) a deep link's tab drawn at ready, with its scripts
  loaded();
  missedSay();
  switchTab(state.tab);
  if (drug) medCostsShow();   // the drug's claims in sight, focus in their search, as a click on the link (#456)
  booted = true;
}
