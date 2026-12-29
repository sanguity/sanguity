/* Sanguity · detail drawer: one panel for every kind of event.
   Plain script, loaded in order by index.html; all files share one global scope. */
"use strict";
/* ---------------------------------------------------------------- detail drawer */
/* The drawer is a <dialog> (#262), shown by openDialog (util.js). On a screen 1200 px or wider it's docked (#270): a
   side panel beside the records, which stay usable (another record clicked opens in it, which stays open: not modal),
   the page moving over for it (html.sg-docked, app.css) instead of being covered, and drawn again for its new width.
   Anywhere else it's over the page, and modal, so Tab and a screen reader stay in it (#209; #725: Tab went on to the
   controls under it): a side panel down the right edge (the wider one too, which never docks), and on a phone (700 px
   or narrower) a bottom sheet, swiped down by its handle or its header to close. Escape closes it wherever focus is,
   and focus goes back to what opened it, found again if the page was drawn again meanwhile (drawerBack), or to what's
   nearest it in sight (drawerTo). .open says it's open (or opening). */
const drawer = $("#drawer");
let drawerReturn = null, drawerFrom = null;   // what opened it, and where that was on the page (drawerSpot)
/* whether what the drawer shows is still in the records, for what isn't a record of its own (an upcoming appointment,
   a medication's dose or reminder form): set as it's drawn, null again with the next head (drawerHead); after an
   Undo, app.js closes the drawer when it says no (#517) */
let drawerStill = null;
/* o.force: the one way past the question (drawerGuard), only for a caller that has just saved what the drawer held, or
   that asked already; o.after(closed): called once answered. True if it closed now. */
function closeDrawer(o = {}) {
  if (!o.force) return drawerGuard(() => closeDrawer({force: true}), o.after);
  drawerShown++;   // (a save on its way draws nothing in it once answered: drawerSaved)
  drawerHistClose();
  document.querySelector("dialog.sg-ask-start")?.close("");   // a question put from a form in it (medmine.js: Start after today?) goes with it
  if (typeof renameBox !== "undefined" && drawer.contains(renameBox?.box)) closeRename(false);   // the rename box in it (rename.js, #772)
  const a = document.activeElement, want = drawer.classList.contains("open") && (drawer.contains(a) || a === document.body), sel = state.selEv;
  const r = drawerBack(), mine = want && r && drawerTo(sel) === r ? r : null;   // what opened it, as it is now
  drawer.classList.remove("open");
  if (drawer.open) { drawer.close(); liveFollow(); }
  mine?.focus({preventScroll: true});   // once the page behind isn't inert any more; found again as it's drawn (drawerDock)
  setTimeout(() => { if (!drawer.classList.contains("open")) $("#dbody").replaceChildren(); }, 250);   // unload any PDF / document once it has slid away
  state.selEv = null; document.querySelectorAll(".tl-row.sel").forEach(r => r.classList.remove("sel"));
  if (!drawerDock(false)) renderTimeline();   // undocked, the page is drawn again anyway
  // else what's in sight once the page is laid out without it (#421), so the page stays where it is; found again once
  // Labs' charts are drawn (the frame after, trends.js)
  const x = want && !mine ? drawerTo(sel) : null, at = drawerSpot(x);
  x?.focus({preventScroll: true});
  if (at) requestAnimationFrame(() => requestAnimationFrame(() => { if (!x.isConnected && document.activeElement === document.body) drawerFind(at)?.focus({preventScroll: true}); }));
  // what opened it, shown again once the page is laid out without the drawer (#479: a tab under More while docked, More
  // hidden as they all fit again, focus was left on the page)
  if (want && r) {   // the tabs are laid out again a few frames on: tried each frame, for half a second at most
    let n = 0;
    const back = () => {
      const a = document.activeElement;
      if (a !== document.body && a !== r && a.checkVisibility() && !(a.id === "tabMoreBtn")) return;   // somewhere else on purpose
      if (r.isConnected && r.checkVisibility()) { if (a !== r) r.focus({preventScroll: true}); return; }
      if (++n < 30) requestAnimationFrame(back);
    };
    requestAnimationFrame(back);
  }
  drawerReturn = drawerFrom = null;
  return true;
}
$("#dclose").onclick = () => closeDrawer();
drawer.sgDismiss = () => closeDrawer();   // swiped down (util.js) or Escape while docked: asked first too
// closed by the browser (a phone's Back reaching the dialog's close watcher a second time can't be cancelled, only
// answered): with words typed the drawer is shown again and asked about, never closed unasked; with the question up
// already, shown again once it's answered (drawerGuard), never put over it (a modal drawer on top would leave the
// question under it, unanswerable)
drawer.addEventListener("close", () => {
  if (!drawer.classList.contains("open") || drawer.open || drawerAsking) return;
  if (drawerHolds()) drawerFit();
  closeDrawer();
});
const drawerPhone = matchMedia("(max-width: 700px)");
// docked beside the page, which stays usable; else over it, modal (app.css's widths)
const drawerDocks = () => !drawerPhone.matches && !drawer.classList.contains("wide") && innerWidth >= 1200;
function drawerFit() {
  if (!drawer.classList.contains("open")) return;
  const dock = drawerDocks();
  openDialog(drawer, {as: drawerPhone.matches ? "sheet" : "side", modal: !dock});
  drawerDock(dock);
}
/* where a control is, to find it again once what holds it is drawn again (a change saved, a dose logged, a resize, the
   drawer docking: #404): what holds it (its view on the page, or the drawer's body), and its place among the controls
   there that are the same (its tag, id, record, name and words), as many of those along (a chart's marker under each
   chart); a record's row (data-id: the Timeline's, the Overview's) by its record, as a rename changes its words */
const FOCUSABLE = "a[href], button, input, select, textarea, [tabindex]";
const focusSig = x => [x.tagName, x.id, x.dataset?.id, x.getAttribute("aria-label"), x.textContent.trim().slice(0, 80)].join("\u001f");
const recordSig = x => x.dataset?.id ? [x.tagName, x.classList[0], x.dataset.id].join("\u001f") : null;
const kinOf = x => x.tagName + "\u001f" + x.classList[0];   // a row of a list, whichever record (drawerTo)
function drawerSpot(x, v = x?.closest?.("main > section")) {
  if (!v) return null;
  const all = [...v.querySelectorAll(FOCUSABLE)], sig = focusSig(x), rec = recordSig(x), kin = kinOf(x);
  return {v, sig, rec, kin, n: all.filter(y => focusSig(y) === sig).indexOf(x), rn: rec ? all.filter(y => recordSig(y) === rec).indexOf(x) : -1,
    kn: all.filter(y => kinOf(y) === kin).indexOf(x)};
}
function drawerFind(s) {
  if (!s) return null;
  const all = [...s.v.querySelectorAll(FOCUSABLE)];
  return (s.rn >= 0 && all.filter(y => recordSig(y) === s.rec)[s.rn]) || (s.n >= 0 && all.filter(y => focusSig(y) === s.sig)[s.n]) || null;
}
/* what opened the drawer, as it is now: found again if the page was drawn again since (after every redraw, store.js
   keepFocus, and when it docks or closes) */
function drawerBack() {
  if (!drawerReturn) return null;
  const x = drawerReturn.isConnected ? drawerReturn : drawerFind(drawerFrom);
  if (x) { drawerReturn = x; drawerFrom = drawerSpot(x) || drawerFrom; }
  return drawerReturn;
}
/* where focus goes as the drawer closes (#417): what opened it, found again (drawerBack); else, asked once the drawer
   has closed and the page is laid out without it, only what's in sight there (the top bar always is), as the page
   doesn't move (#421): an item of a menu or a sheet that has closed since (a phone's Add → Journal entry), that menu's
   button; when that's gone or out of sight (the page had focus nowhere, as after the command palette or a click on a
   chart's mark; its row hidden or merged away), the open record's row in the view shown, else the row that's now where
   that one was (the next), else the heading of its list or of another part of the view (the chart's), else any control
   there */
function drawerTo(sel = state.selEv) {
  const r = drawerBack();
  let x = r;
  const box = x?.closest?.("dialog"), pop = x?.closest?.("[popover]");
  if (box && box !== drawer && !box.open) x = box.sgFrom;   // a sheet's button (nav.js menuSheet)
  else if (pop && !pop.matches(":popover-open")) x = [...document.querySelectorAll("button")].find(b => b.popoverTargetElement === pop);
  const seen = y => !!y && y.isConnected && y !== document.body && !drawer.contains(y) && y.checkVisibility();
  const hb = document.querySelector("header.topbar")?.getBoundingClientRect(), tabs = document.querySelector("nav.tabs")?.getBoundingClientRect();
  const top = hb && hb.height < innerHeight - 1 ? hb.bottom : 0;   // (the sidebar, 1100 px and wider: over none of the page, nav.js SIDE)
  const low = tabs?.top > innerHeight / 2 ? tabs.top : innerHeight;   // under the top bar, above a phone's tab bar
  const sight = y => seen(y) && (!!y.closest("header.topbar") || (b => b.bottom > top && b.top < low && b.right > 0 && b.left < innerWidth)(y.getBoundingClientRect()));
  if (x === r ? seen(x) : sight(x)) return x;
  const s = drawerFrom, v = [s?.v, document.querySelector("main > section:not([hidden])")].find(seen);
  if (!v) return null;
  const all = [...v.querySelectorAll(FOCUSABLE)].filter(seen), kin = s ? all.filter(y => kinOf(y) === s.kin) : [];
  x = [all.find(y => sel != null && y.dataset.id === String(sel)), s && s.v === v && s.kn >= 0 && kin[Math.min(s.kn, kin.length - 1)],
    v.querySelector("#listTitle"), ...v.querySelectorAll("h2"), ...all].find(sight);   // the Timeline's list's heading first
  if (x?.matches("h2, #listTitle") && !x.hasAttribute("tabindex")) x.tabIndex = -1;
  return x || null;
}
/* docked or not: the page's width changes, so its charts are drawn again; what had focus on it, and what focus goes
   back to, are found again in what's drawn. True if it changed. */
function drawerDock(on) {
  const root = document.documentElement;
  if (root.classList.contains("sg-docked") === on) return false;
  const was = document.activeElement, a = drawerSpot(was);
  drawerBack();
  root.classList.toggle("sg-docked", on);
  dockStill = ptrAt;
  renderAll();
  const back = () => {   // now, and again once Labs' charts are drawn (the frame after, trends.js)
    if (a && !was.isConnected && [was, document.body].includes(document.activeElement)) drawerFind(a)?.focus({preventScroll: true});
  };
  back(); requestAnimationFrame(() => requestAnimationFrame(back));
  // docked, what it was opened from still in view; undocked, what has focus on the page, which the wider page moved
  // (a claim's row, focused as the drawer closed, #467), as the Timeline keeps its row: the whole row, not only the
  // button in it (#473: a claim's name at the window's edge, its date and amounts cut off), then the button clear of a
  // table's sticky headers
  const r = on ? drawerBack() : document.activeElement;
  // (the page scrolls by whole pixels: a row whose foot is at 900.9 px was left that fraction past the window's, #1316)
  const tr = r?.closest?.("main") && r.closest("tr");
  if (tr) { tr.scrollIntoView({block: "nearest"}); const past = tr.getBoundingClientRect().bottom - innerHeight + (parseFloat(getComputedStyle(root).scrollPaddingBottom) || 0); if (past > 0 && past < 1) scrollBy(0, 1); }
  if (r?.closest?.("main")) r.scrollIntoView({block: "nearest"});
  return true;
}
// the page moving over puts something else under a pointer that hasn't moved: no tooltip for it (util.js, by hover,
// which would take the next Escape) until the pointer moves
let ptrAt = "", dockStill = null;
addEventListener("pointermove", ev => { ptrAt = ev.clientX + "," + ev.clientY; if (dockStill !== ptrAt) dockStill = null; }, true);
addEventListener("pointerover", ev => { if (dockStill != null) ev.stopPropagation(); }, true);
addEventListener("resize", drawerFit);
function setWide(on) { drawer.classList.toggle("wide", on); drawerFit(); $("#dwide").setAttribute("aria-pressed", on); $("#dwide").dataset.tip = on ? "Narrower panel" : "Wider panel"; try { localStorage.setItem("ht-wide", on ? "1" : ""); } catch (e) {} }
$("#dwide").onclick = () => setWide(!drawer.classList.contains("wide"));
try { if (localStorage.getItem("ht-wide")) setWide(true); } catch (e) {}
// not an ask() over it, nor a key something else took: a toast's, the rename box's (rename.js takes it first, #772), or
// a menu's (an open popover that isn't the toasts or the tooltip; the browser closes it after this, #364)
addEventListener("keydown", e => {
  if (e.key === "Escape" && !e.defaultPrevented && !e.target.closest?.("dialog:not(#drawer)") && !document.querySelector(":popover-open:not([popover=manual])")) {
    if (!drawer.classList.contains("open")) return closeDrawer();
    // (focus out of it, on the page behind a question: that question's Escape, the browser's)
    if (document.querySelector("dialog:modal:not(#drawer)")) return;
    e.preventDefault();   // (the browser's own Escape would close the question closeDrawer has just put on top)
    closeDrawer();
  }
});
// modal, the browser would close it on any Escape: only that listener does, so a form in it (renaming) keeps its own
// (a phone's Back through the close watcher: asked, not dropped). One that can't be cancelled (a Back again with no tap
// between) is the browser closing it: the close listener above answers that
drawer.addEventListener("cancel", e => { if (!e.cancelable) return; e.preventDefault(); closeDrawer(); });
// over the page (not docked, not a phone's sheet), a click on the dimmed page beside it closes it, focus back where it
// was opened (#725: modal there, the page under it took no clicks, where it had opened the record clicked). Only a
// press that started there too, focus left where it was (#755: words in it selected with the mouse let go past its
// edge closed it), and never while a form in it holds a change not saved, which would be gone, nothing asked: words
// typed (a journal note, a new title), and any other field changed (#784: a dose set to Skipped at 07:15, a reminder's
// time, a journal entry's mood or date, Fix date's new date, a new category or the similar entries ticked, a photo
// chosen), or removed (#811: a reminder's time, a journal photo): that click asks first (closeDrawer, #794: it did
// nothing, and said nothing of why).
const drawerBeside = e => e.target === drawer && drawer.matches(":modal") && !drawerPhone.matches
  && (r => e.clientX < r.left || e.clientX > r.right || e.clientY < r.top || e.clientY > r.bottom)(drawer.getBoundingClientRect());
/* a change (#784, #811): each of its forms (the ⋯ menu's corrections, .edit-form, too) read whole as it's drawn, every
   field in order by its id or name (its value, its tick, a radio's or a toggle's state; an empty one holds nothing to
   lose: a time added and left blank), and compared whole with the form now. So a field or a row drawn and since
   removed is a change (a reminder's time, a journal photo: its id is a field of the form), as one added is (a photo
   chosen: sent at once, its box emptied once it's sent), and a change undone isn't (a photo added and removed again).
   What's drawn in a form until it's first touched (a key, a click, a field changed) is how it was drawn (the similar
   entries Change category asks the server for), and a form drawn anew (its content all put in again: the ⋯ menu's
   next correction, or Cancel emptying it) is read again from there. A new record's forms are new (drawerHead) */
const DRAWER_FORMS = ":is(form, .edit-form)", FORM_FIELDS = ":is(input, select, textarea, [aria-checked], [aria-pressed])";
// (an unrated slider, data-unset: journal.js jScale, holds nothing; rated, even at the value it shows unrated, it's a change)
const fieldNow = f => f.matches("[type=checkbox], [type=radio]") ? f.checked : f.matches("[data-unset]") ? "" : f.matches("input, select, textarea") ? f.value
  : f.getAttribute("aria-checked") ?? f.getAttribute("aria-pressed");
const formNow = x => JSON.stringify([...x.querySelectorAll(FORM_FIELDS)].map(f => [f.id || f.name || "", fieldNow(f)]).filter(([, v]) => v !== ""));
const drawerWas = new WeakMap(), drawerTouched = new WeakSet();
new MutationObserver(rs => {
  for (const r of rs) if (r.target.matches?.(DRAWER_FORMS) && [...r.target.childNodes].every(n => [...r.addedNodes].includes(n))) drawerTouched.delete(r.target);
  for (const x of drawer.querySelectorAll(DRAWER_FORMS)) if (!drawerTouched.has(x)) drawerWas.set(x, formNow(x));
}).observe(drawer, {childList: true, subtree: true});
for (const t of ["keydown", "click", "input", "change"])   // (in the capture phase: before the form's own handlers change it)
  drawer.addEventListener(t, e => { const x = e.target.closest?.(DRAWER_FORMS); if (x && drawerWas.has(x)) drawerTouched.add(x); }, true);
const drawerChanged = () => [...drawer.querySelectorAll(DRAWER_FORMS)].some(x => drawerTouched.has(x) && formNow(x) !== drawerWas.get(x));
let drawerPress = false;
drawer.addEventListener("mousedown", e => { if ((drawerPress = drawerBeside(e))) e.preventDefault(); });
drawer.addEventListener("click", e => {
  if (drawerPress && drawerBeside(e)) closeDrawer();
  drawerPress = false;
});
/* the one way the drawer closes or shows something else (#771, #794, #1354): ✕, Escape, a sheet swiped down, a click
   beside it, the phone's (or the browser's) Back, another tab, a record or an Add form opened over it, and the app's own
   closes. With nothing changed in its forms (drawerChanged: words typed, any field set) it goes ahead; with a change not
   saved it asks first, Keep editing (focused, so Enter or Escape keeps it) or Discard, and the drawer, the form, the tab,
   the address and focus stay as they were until Discard. One question at a time: what comes while it's up is dropped.
   Opting out is never the default: what has just saved what the drawer held, or a Cancel pressed in its form, says so
   (drawerForget, closeDrawer({force: true})). drawerGuard(run, after): run() now, or once Discard is chosen; after(ran)
   once answered; true if it ran now. drawerHeld(f, args): the first line of everything that draws the drawer anew
   (drawerHead), true when f(...args) waits for that answer. */
let drawerAsking = false;
const drawerHolds = () => drawer.classList.contains("open") && drawerChanged();
/* x: a form, or what's in one (its status line), or a part of the drawer holding forms: those forms only, as they are
   now, no longer a change (saved, or its Cancel pressed). Never every form in the drawer (review round 3: a save or an
   Undo elsewhere in it dropped a title typed in its Rename, unasked): Discard alone does that (drawerGuard) */
function drawerForget(x) {
  const f = x?.closest?.(DRAWER_FORMS);
  for (const y of [...(f ? [f] : []), ...(x?.querySelectorAll?.(DRAWER_FORMS) || [])]) { drawerTouched.delete(y); drawerWas.set(y, formNow(y)); }
}
/* what the drawer shows: drawerShown changes as something is drawn anew in it (drawerHead) or it closes, not as the same
   is drawn again in place (drawerKeep). A save sent from it notes drawerNow() before it's sent; once answered,
   drawerSaved(x, at) forgets the form it was sent from (x, as drawerForget) and says whether the drawer still shows
   what it was sent from, so it may be drawn again; drawn anew meanwhile (Log a dose opened while a Remove was on its
   way, review round 3) or closed, it's left as it is, words typed there and all */
let drawerShown = 0, drawerAgain = false;
const drawerNow = () => drawerShown;
function drawerSaved(x, at) { drawerForget(x); return at === drawerShown; }
/* one save at a time from a form (review round 3: a second press of Add to journal while the first was on its way
   saved the entry twice): msg, its status line; the form (or .edit-form) marked as saving (data-saving: not aria-busy,
   which would keep its status line's "Saving…" from being said) until its answer. -> a function that frees it (left
   marked where the answer reloads the page), or null with a save from it on its way already */
function drawerBusy(msg) {
  const f = msg?.closest?.(DRAWER_FORMS);
  if (!f) return () => {};
  if (f.dataset.saving) return null;
  f.dataset.saving = "1";
  return () => { delete f.dataset.saving; };
}
// a form drawn with what was typed in it kept (journal.js jStale): a change not saved from the start
function drawerChangedNow(x) { if (x) { drawerTouched.add(x); drawerWas.set(x, ""); } }
function drawerGuard(run, after) {
  if (!drawerHolds()) { run(); after?.(true); return true; }
  if (drawerAsking) return false;
  drawerAsking = true;
  const from = drawerAddFrom, was = document.activeElement;   // (Keep editing: focus back there, the text typed in)   // (an Add link followed: its entry is the drawer's again if it's kept)
  ask({title: "Discard your changes?", message: "What you typed or changed here isn't saved.", action: "Discard", cancel: "Keep editing", danger: true})
    .then(yes => {
      drawerAsking = false;
      if (yes || !drawerHolds()) {
        for (const x of drawer.querySelectorAll(DRAWER_FORMS)) drawerTouched.delete(x);   // (every form: discarded)
        run();
        // what's drawn in it now (an Add link's form) with no entry of its own, Back past it on the way (popstate below):
        // that link's entry is the drawer's, so Back closes it
        if (drawer.classList.contains("open") && !drawerOnEntry()) { drawerAddFrom = from; drawerHistOpen(); }
        after?.(true); return;
      }
      if (!drawer.open) drawerFit();   // closed by the browser behind the question (a phone's Back): shown again, as it was
      if (drawer.contains(was) && was.isConnected && document.activeElement !== was) was.focus({preventScroll: true});   // (shown again: focus was on ✕)
      if (!drawerOnEntry()) { drawerAddFrom = from; drawerHistOpen(); }   // kept after Back: its history entry again, so the next Back asks again
      after?.(false);
    });
  return false;
}
/* picking another profile with words typed in the drawer (#1407): the page reloads on it (app.js renderProfileMenu), which
   dropped them unasked. Asked first, as Add and a row are (drawerGuard): the change is stopped before nav.js's own
   (remember() writes ht-profile and the address), the select put back to the profile shown (nav.js draws after its
   dispatch), and the pick made again once Discard has been said, the drawer's forms then untouched, so it passes here */
document.addEventListener("change", ev => {
  const pick = ev.target;
  if (pick?.id !== "profile" || !drawerHolds()) return;
  ev.stopImmediatePropagation();
  const wanted = pick.value;
  pick.value = String(PROFILE.id);
  drawerGuard(() => { pick.value = wanted; pick.dispatchEvent(new Event("change", {bubbles: true})); });
}, true);
/* leaving the page with words typed in the drawer (#1407): a reload, Back to another page and closing the tab ask in the
   browser's own Leave site? (it gives a page no other way), as Settings' sections do (sidebar.js, #388). Log out (util.js
   logOut) and another tab's Log out (pwa.js) ask through this same event, in the app's dialog. Not asked: while a save from
   the drawer is on its way (data-saving, left on where the answer reloads the page: a journal's first entry on an empty
   profile, #472), nor after a PDF form is closed (it's forgotten, drawerHolds needs the drawer open); nor once Log out has
   been said yes to (sgLeaving). A save that failed frees its form: asked again. */
addEventListener("beforeunload", ev => {
  if (!sgLeaving && drawerHolds() && !drawer.querySelector("[data-saving]")) { ev.preventDefault(); ev.returnValue = ""; }
});
function drawerHeld(f, args) {
  if (!drawerHolds()) return false;
  drawerGuard(() => f(...args));
  return true;
}
/* the drawer's own entry in the history (#1354): opening it adds one (the address unchanged), so the phone's Back closes
   the drawer, not the tab or the page, by closeDrawer, as ✕ does. Closed another way, its entry stays (stale: its
   drawer closed), as taking it off (history.back()) would land later than what the page does next (a tab picked, its
   address written over the entry it was leaving). The next entry takes a stale one over, replaced, not pushed on top
   (a drawer opened again; a tab picked, app.js tabAddress); and Back from it, still shown, to the same address (which
   would do nothing to be seen) goes on one more (drawerLeft, drawerHop). Opened from Add's link (#add-followup,
   #records-request: app.js's hashchange gives drawerAddFrom, the address before it) with the tab's address the same as
   before it, that link's entry is the drawer's, for the same reason. A tab picked while it's open (switchTab) takes its
   entry over (drawerKeepEntry). Its ids are this page's own (from the time it loaded): a reload keeps the history's. */
const DRAWER_ADD = /^#(log-dose|add-medication|add-followup|add-relative|records-request|link-import-\d+)$/;   // (app.js hashGo)
let drawerEntry = 0, drawerEntries = Date.now(), drawerAddFrom = null, drawerKeepEntry = false, drawerLeft = null, drawerHop = false;
const drawerOnEntry = () => !!drawerEntry && history.state?.sgDrawer === drawerEntry;
const drawerStale = () => !!history.state?.sgDrawer && history.state.sgDrawer !== drawerEntry;
const drawerUnmarked = () => { drawerLeft = null; const {sgDrawer, ...s} = history.state || {}; return s; };   // the entry's state without it
function drawerHistMark(replace) {
  try { const s = {...drawerUnmarked(), sgDrawer: drawerEntry}; if (replace) history.replaceState(s, ""); else history.pushState(s, ""); } catch (e) {}
}
function drawerHistOpen() {
  const add = drawerAddFrom != null && drawerAddFrom === location.hash;
  drawerEntry = ++drawerEntries; drawerAddFrom = null;
  if (!drawerHop) drawerHistMark(add || drawerStale());   // (else once the Back under way lands)
}
function drawerHistClose() {
  const mine = drawerOnEntry();
  drawerEntry = 0;
  if (!mine) return;
  if (drawerKeepEntry) try { history.replaceState(drawerUnmarked(), ""); } catch (e) {}
  else drawerLeft = location.href;
}
addEventListener("hashchange", () => { drawerLeft = null; });   // (a link followed: its entry's on top; popstate comes first)
addEventListener("popstate", () => {
  const left = drawerLeft;
  drawerLeft = null;
  if (drawerHop) { drawerHop = false; if (drawerEntry) drawerHistMark(false); return; }   // (opened again meanwhile)
  if (left && left === location.href && !drawerEntry) {
    // (a first entry has nothing before it: history.back() lands nowhere, so the hop isn't left waiting for a popstate that
    // never comes, which would keep the next drawer from marking its entry)
    if (window.navigation?.canGoBack === false) return;
    drawerHop = true; history.back(); setTimeout(() => { drawerHop = false; }, 1000);
    return;
  }
  if (!drawerEntry || drawerOnEntry() || !drawer.classList.contains("open")) return;
  drawerEntry = 0;   // Back went past its entry
  // an Add link followed (its hashchange, next, draws its form over this: app.js hashGo) with words typed here: asked
  // there, once, so Discard draws the form and Keep editing keeps these (#1354, review round 2)
  if (DRAWER_ADD.test(location.hash) && drawerHolds()) return;
  closeDrawer();
});

/* ---------------------------------------------------------------- one layout for every record (#270)
   The head: the kind's icon in its colour, the title, one line of what kind it is and when, and a ⋯ menu of the
   corrections (Hide, Rename, Fix date, Merge…: drawerMenu). The body: its key facts (three or four, dl.facts), what
   the record holds, the actions that go somewhere (.dgo: another tab, the medication's history, a journal note), and
   where it came from. Each fact once: a value the head or a key fact says isn't said again below (drawerFacts), by
   meaning as well as by its words (#406): a day the head names, however it's written, or the place its title is. */
let drawerSaid = new Set(), drawerKeys = [];   // drawerKeys: the key facts, [label, value] (factSays)
const saidKey = v => String(v).trim().toLowerCase();
/* days: the timestamps of the days the head names (a fact gives a day without its time) */
function drawerHead(k, title, line, tone, days = []) {
  if (!drawerAgain) {
    drawerShown++;   // (drawn anew: drawerSaved)
    // the rename box in it goes with what it was opened from, as with closeDrawer (rename.js, #772; final review I1:
    // after Discard it stayed open over the next record, the name typed and its Save still there)
    if (typeof renameBox !== "undefined" && drawer.contains(renameBox?.box)) closeRename(false);
  }
  const key = $("#dkey");
  key.replaceChildren(icon(KIND_ICON[k] || (k ? "file-text" : "history")));   // none: the list of edits
  key.style.setProperty("--tone", tone || CAT_OF[k]?.color || OTHER);
  title = plainText(title); line = plainText(line);   // (#1747) a name from the records shown as typed, without direction controls
  $("#dtitle").textContent = title; $("#dsub").textContent = line;
  drawerSaid = new Set([title, ...title.split(" · "), ...line.split(" · ").flatMap(x => x.split(" – ")), ...days.filter(isFinite).map(fmtD)].filter(Boolean).map(saidKey));
  drawerKeys = [];
  drawerMenu([]); delete drawer.dataset.med; delete drawer.dataset.lab; drawerStill = null;   // a medication's history marks it again (meds.js medShown, #417), a lab's panel (lab-panel.js labShown, #296)
  const dtl = $("#dtitle").parentElement;
  dtl.classList.remove("has-info"); dtl.querySelector(".panel-info")?.remove();
  const body = $("#dbody"); body.replaceChildren(); body.scrollTop = 0; body.classList.remove("fill");
  return body;
}
/* a value as it's said under the head: "" when the head or a key fact said it already, and without what they said at
   its start ("Northfield General Hospital, oncology unit" under that hospital's title: "Oncology unit", #406) */
function unsaid(v) {
  const k = saidKey(v), at = [...drawerSaid].find(s => s.length > 3 && k.startsWith(s + ", "));
  if (drawerSaid.has(k)) return "";
  if (!at) return v;
  const rest = String(v).trim().slice(at.length + 2);
  return rest[0].toUpperCase() + rest.slice(1);
}
/* [label, value, dd's attributes?] pairs, those with a value not already said: the key facts ("facts", a ledger row
   each (#1296), then said) or the rest ("kv") */
function drawerFacts(rows, cls = "kv") {
  const keep = rows.filter(r => r && r[1] != null && r[1] !== "").map(([k, v, o]) => [k, unsaid(v), o]).filter(r => r[1] !== "");
  if (!keep.length) return null;
  if (cls === "kv") return el("dl", {class: "kv"}, keep.flatMap(([k, v, o]) => [el("dt", {text: k}), el("dd", {text: v, ...o})]));
  keep.forEach(r => { drawerSaid.add(saidKey(r[1])); drawerKeys.push(r); });
  return el("dl", {class: "facts"}, keep.map(([k, v, o]) => el("div", {}, el("dt", {text: k}), el("dd", {text: v, ...o}))));
}
/* whether a key fact says x in other words (#418): x's one number is the fact's value, and a word of x is a word of
   its label ("2 messages": Messages 2; "30-day supply": Days' supply 30) */
const stems = s => (String(s).toLowerCase().match(/[a-z]+/g) || []).map(w => w.replace(/s$/, ""));
function factSays(x) {
  const n = String(x).match(/\d+(?:[.,]\d+)?/g), w = stems(x);
  return n?.length === 1 && drawerKeys.some(([k, v]) => String(v).trim() === n[0] && stems(k).some(s => w.includes(s)));
}
/* the ⋯ menu: [{text, tip?, run}], none (hidden) for a record that can't be corrected; label: what its button says */
const dMenu = SgNav.menu({btn: $("#dmoreBtn"), list: $("#dmoreList")});
function drawerMenu(items, label = "Correct this record") {
  items = items.filter(Boolean);
  for (const x of [$("#dmoreBtn"), $("#dmoreList")]) x.setAttribute("aria-label", label);
  $("#dmoreBtn").dataset.tip = label;
  $("#dmoreList").replaceChildren(...items.map(x => el("button", {class: "menu-item", role: "menuitem", type: "button", tabindex: "-1", text: x.text,
    "data-tip": x.tip, onclick: () => { dMenu.close(); drawerGuard(x.run); }})));   // (another correction's form over one typed in: asked first)
  $("#dmore").hidden = !items.length;
}
/* while its details load (#217): the words (details.js) and the shape of what's coming */
const drawerSkeleton = () => el("div", {class: "skel", "aria-hidden": "true"}, el("i"), el("i"), el("i"), el("i"));
/* opened from a row: it grows into the drawer (a View Transition), where the browser can and motion isn't reduced;
   with the drawer already open the record just changes in it */
function openFrom(row, open) {
  if (!document.startViewTransition || drawer.classList.contains("open") || matchMedia("(prefers-reduced-motion: reduce)").matches) return open();
  row.classList.add("vt-from"); drawer.classList.add("vt");
  document.startViewTransition(() => { row.classList.remove("vt-from"); open(); }).finished.finally(() => drawer.classList.remove("vt"));
}

function docFrame(html, h = 420, title = "The record as it was sent") {   // title: what a screen reader says of the frame (#202); its text in rem, so it follows the browser's text size (#1364)
  const f = el("iframe", {class: "doc", sandbox: "allow-popups", title, style: {height: h + "px"}});
  f.srcdoc = `<!doctype html><meta charset=utf-8><base target=_blank><style>body{font:.875rem/1.45 system-ui,sans-serif;color:#111;margin:14px}table{border-collapse:collapse}td,th{padding:2px 6px}</style>${html}`;
  f.onload = () => { try { f.style.height = Math.min(1600, f.contentDocument.body.scrollHeight + 30) + "px"; } catch (e) {} };
  return f;
}
/* whether the browser shows a PDF in a page (#636, #1113): it says it has a viewer, and it isn't on Android, where
   Chrome says it has none and a Chromium browser that says it has one (Vivaldi on a tablet) hands a frame's PDF to a
   tab of its own, unasked, leaving the frame blank */
const onAndroid = () => navigator.userAgentData?.platform === "Android" || /Android/i.test(navigator.userAgent);
const pdfInline = () => navigator.pdfViewerEnabled !== false && !onAndroid();
const fileSize = n => n >= 2 ** 20 ? (n / 2 ** 20).toFixed(1) + " MB" : n >= 1024 ? Math.round(n / 1024) + " KB" : n + " bytes";
// (documents 1, #1227) a document's Download: the document's own address with ?download=1, so the server names it by
// its record's day and title ("2026-10-26 Letter from Dr. Lin.pdf"); an HTML record's page in its folder downloads
// its own file, as before (the document's id is the folder's)
function docDownload(url) {
  const m = /(^|\/)api\/profiles\/(\d+)\/documents\/([^/#?]+)/.exec(url || "");
  return m ? url.slice(0, m.index) + m[1] + `api/profiles/${m[2]}/documents/${m[3]}?download=1` : url;
}

/* a PDF the drawer can't show (pdfInline): its name, "PDF" and its size (asked of the server without its bytes, not
   logged as opened), and "Open the PDF", which opens it in a tab of its own only when it's pressed */
function pdfCard(url, title) {
  const what = el("span", {class: "muted", text: "PDF"});
  fetch(url.split("#")[0], {method: "HEAD"}).then(r => { const n = r.ok && +r.headers.get("content-length"); if (n) what.textContent = `PDF, ${fileSize(n)}`; }).catch(() => {});
  return el("div", {class: "doc-card"}, icon("file-text"), el("div", {}, el("p", {}, el("b", {text: title || "Document"}), el("br"), what),
    el("p", {class: "hint", text: "This browser can't show a PDF here: Open the PDF shows it in your PDF app, or Download keeps a copy."}),
    el("a", {class: "btn primary", href: url, target: "_blank", rel: "noopener", text: "Open the PDF"})));
}
/* the result a drawer row shows, {s, p}, or null (a text result): of the series the server matched the row to (d.series,
   server/records.py _row_series: by the row's name or its canonical one, so a report's "Glucose" is Labs' "Glucose,
   Blood", #782), else the one with the row's name; in the row's import, on its day, with its value as reported (or
   its one result that day, but for a row given in words that are a result of their own, which keeps them and its own
   flag: "Reactive" beside a 0.3 read as the 0.3). A row of a lab event merged into this one is in the import and on the day it came in
   (d.rowsFrom, #972: server/edits.py) */
const rowSaid = t => { const r = valueRead(t); return r ? r.c + r.x : String(t ?? "").trim(); };   // (ranges.js's one reader, #874)
function rowPoint(d, i, ev) {
  if (!ev) return null;
  const row = d.rows[i], name = d.series?.[i] ?? row[0], v = rowSaid(row.orig ? row.orig[0] : row[1]), from = d.rowsFrom?.[i];
  const imp = from ? from[0] : ev.imp, day = from ? isoDay(zParse(from[1])) : isoDay(ev.ts);
  for (const s of DATA.labs) {
    if (s.watch || s.name !== name || (imp != null && s.imp != null && s.imp !== imp)) continue;
    const on = s.pts.filter(p => isoDay(p.ts) === day), p = on.find(p => rowSaid(p.orig ? p.orig.v : p.said || p[5] || p[1]) === v) || (on.length === 1 && !(s.txt || []).some(q => isoDay(zParse(String(q[0]))) === day && rowSaid(q[1]) === v) ? on[0] : null);
    if (p) return {s, p};
  }
  return null;
}
/* a result row's flag (#752, #782): the one Labs shows for its result (rowPoint), by the one rule (ranges.js) against its
   report's range or, where the report gives none, a range from settings; a row with no result, its report's as printed,
   read as Labs reads a stored flag (readFlag, #839: an "N" is no flag, not ◆) */
const rowFlag = (d, i, ev, at = rowPoint(d, i, ev)) => at ? at.p[4] || "" : readFlag(d.rows[i][4], null);
/* how many of a result's rows are flagged, as its table marks them */
const rowsFlags = (d, ev) => (d?.rows || []).map((_, i) => rowFlag(d, i, ev)).filter(Boolean);   // (their words, #819: flaggedWords)
const rowsOut = (d, ev) => rowsFlags(d, ev).length;
/* a lab day's or a result's finding (#1295), the first thing its drawer says: how many of its results are outside their
   reference range, or that none is, as the Overview's headline says its latest draw's (lab-ledger.js drawFinding), each
   row's flag as its table marks it. In an Overview card's finding style (.ov-feat-find). ds: [details, event] each */
function resultFinding(ds, at, of) {
  const rows = ds.flatMap(([d, ev]) => (d?.rows || []).map((row, i) => { const p = rowPoint(d, i, ev), f = rowFlag(d, i, ev, p);
    return [f, p ? labHasRange(p.p) : !!f || !!String(row[3] ?? "").trim(), !!p && rangeUnplaced(p.p)]; }));   // a range: its result's, else its report's as printed
  const said = drawFinding(at, {flags: rows.map(r => r[0]), of, ranged: rows.map(r => r[1]), unplaced: rows.map(r => r[2])});
  // a result of the day in words whose test's last number, of an earlier day, was flagged (not "latest": a later day may have another)
  const day = isoDay(at), given = new Set(ds.flatMap(([d]) => (d?.rows || []).map(row => String(row[1] ?? "").trim())));   // (one panel's: of its own words)
  const before = flaggedBeforeWords(dayTs(day) + DAY / 2).filter(x => isoDay(x.ts) === day && isoDay(x.p.ts) !== day && (!of || given.has(x.words.trim())));
  return said ? el("p", {class: "ov-feat-find res-find", text: said + flaggedBeforeSaid(before, "given in words") + "."}) : null;
}
/* a report's range as printed, read by the page's one reader (ranges.js valueRead, #874): its two ends ("3.5 - 5.1",
   "0.70-1.30"), or its one bound ("<5", "> OR = 60") -> {lo, hi}, or null for text ("Negative") */
function rangePrinted(t) {
  const parts = String(t ?? "").trim().split(/(?!^)\s*[-–−]\s*/).map(valueRead);
  if (parts.length === 2 && parts.every(v => v && !v.c)) return {lo: parts[0].x, hi: parts[1].x};
  const v = parts.length === 1 && parts[0];
  return v && v.c ? (v.c[0] === "<" ? {lo: null, hi: v.x} : {lo: v.x, hi: null}) : null;
}
/* whether a report's range as printed is the result's range (p) in other words (#1295): "3.5 - 5.1" and "0.70-1.30"
   are Labs' "3.5–5.1" and "0.7–1.3"; a "<0.00566" printed in other units, or "Negative", isn't */
const rangeIsSaid = (t, p) => { const r = rangePrinted(t); return !!r && r.lo == p[2] && r.hi == p[3]; };
/* a report's range as printed, its two numbers with an en dash between them ("3.5 - 5.1": "3.5–5.1"), for a row with
   no result to take Labs' words from; else as printed */
const rangeDash = t => { const s = String(t ?? "").trim(), parts = s.split(/(?!^)\s*[-–−]\s*/);
  return parts.length === 2 && rangePrinted(s)?.lo != null ? parts.join("–") : s; };
/* a result's rows as the Overview's Key labs ledger (#1295, lab-ledger.js labLedgerCells): its name, its value (its flag
   under it, ▲ or ▼ and the word in red where it's outside its range), its range in Labs' words (rangeWords, #903: not
   the report's beside them), where the value sits in that range and the 6 months of its lab up to this draw. Still a
   table, four cells a row read in that order: name, value, range, flag (#988); the strip and the sparkline are drawn
   in the range's cell, hidden from a screen reader, which hears the range and the flag in words. Where there's no room
   for the row on a line (a phone, or larger text), it stacks: the name, then the value and its flag, then the range,
   strip and sparkline (app.css .res-wrap; #829, #980: a long range wrapped on several lines) */
/* the result a row's Fix the date… moves (needs-a-look 8, #1671), {s, p, txt} (txt: a text result), or null where it
   can't be told for certain, which offers none: the one of the row's import and day, both as recorded (as the server
   pairs a row with its result: crossmatch.py _rows_of), with its value; of several with it (the same value drawn twice
   in a day), the one in the row's unit at its lab event's time. Never only the day's one result (rowPoint) */
function rowResult(d, i, ev) {
  if (!ev) return null;
  const row = d.rows[i], name = d.series?.[i] ?? row[0], v = rowSaid(row.orig ? row.orig[0] : row[1]), from = d.rowsFrom?.[i];
  const imp = from ? from[0] : ev.imp, t = String((from ? from[1] : ev.t) ?? ""), unit = u => String(u ?? "").trim().toLowerCase();
  let on = [];
  for (const s of DATA.labs) {
    if (s.watch || s.name !== name || (imp != null && s.imp != null && s.imp !== imp)) continue;
    for (const [list, txt] of [[s.pts, false], [s.txt, true]]) for (const p of list || [])
      if (String(p[0]).slice(0, 10) === t.slice(0, 10) && rowSaid(txt ? p[1] : p.orig ? p.orig.v : p.said || p[5] || p[1]) === v) on.push({s, p, txt});
  }
  const u = unit(row.orig ? row.orig[1] : row[2]), inUnit = on.filter(x => unit(x.p.orig ? x.p.orig.uc?.from : x.s.unit) === u);
  if (on.length > 1 && inUnit.length) on = inUnit;
  if (on.length > 1) on = on.filter(x => zParse(x.p[0]) === zParse(t));
  return on.length === 1 ? on[0] : null;
}
/* (needs-a-look 8, #1671) inline date picker for a single lab result row's Fix the date… */
function openResultDayForm(box, target, ev, shown, opener) {
  const {s, p, txt} = target;
  const isDay = d => /^\d{4}-\d{2}-\d{2}$/.test(d), was = isFinite(zParse(p[0])) ? isoDay(zParse(p[0])) : "";   // the day it shows here (a time with an offset may be written with the day beside)
  const input = el("input", {type: "date", "aria-label": `New date for ${shown}`, value: isDay(was) && was >= "1000" ? was : ""});
  const msg = el("p", {class: "hint edit-msg", role: "status"});
  const cancel = () => { box.replaceChildren(); opener?.focus(); };
  const save = async ev2 => {
    ev2?.preventDefault();
    const day = input.value.trim();
    if (!isDay(day)) { sayIn(msg, "Give the date as YYYY-MM-DD.", true); input.focus(); return; }
    const val = txt ? String(p.raw ?? p[1] ?? "") : String(p.raw ?? (p.orig ? p.orig.v : (p[5] ?? p[1] ?? "")));
    const unit = p.orig ? (p.orig.uc?.from || "") : (s.unit || "");
    const [days, mins] = dayShift(p.editedDay?.t ?? String(p[0]), day);   // from its time as imported
    // (one its whole draw's Fix date moved has no edit of its own yet)
    const payload = p.editedDay && (DATA.edits || []).some(x => x.id === p.editedDay.id && x.action === "result_day")
      ? {edit: p.editedDay.id, day, days, mins}
      : {imp: s.imp, test: s.name, unit, t: String(p[0] || ""), value: val, day, days, mins};
    const free = drawerBusy(msg), at = drawerNow();
    if (!free) return;
    sayIn(msg, "Saving…");
    let r, j;
    try { r = await api(`profiles/${PROFILE.id}/edits/result-day`, {method: "POST", body: JSON.stringify(payload)}); j = await r.json().catch(() => ({})); }
    catch (err) { free(); sayIn(msg, noServer(msg), true); return; }
    if (!r.ok) { free(); sayIn(msg, typeof j.detail === "string" ? j.detail : `Couldn't save the edit (${r.status}).`, true); return; }
    if (j?.records) free();
    const targetId = j?.records?.edits?.find(x => x.id === j.id)?.ids?.[0];
    afterEdit({event: targetId ?? state.selEv ?? ev.id, alt: state.selEv ?? ev.id, said: "Date updated."}, j, box, at);
  };
  box.replaceChildren(el("form", {class: "edit-form", onsubmit: save,
    onkeydown: ev2 => { if (ev2.key === "Escape") { ev2.preventDefault(); ev2.stopPropagation(); cancel(); } }},
    el("label", {}, el("span", {text: `New date for ${shown}`}), input),
    el("div", {}, el("button", {class: "btn primary", type: "submit", text: "Save"}),
      el("button", {class: "btn", type: "button", text: "Cancel", onclick: cancel})),
    msg));
  input.focus();
}
function resultTable(d, ev, resDayBox = null) {
  const rows = d.rows;
  if (!rows || !rows.length) return null;
  const at = rows.map((_, i) => rowPoint(d, i, ev));
  return scrollBox({class: "tablewrap res-wrap", "aria-label": "Results", style: {maxHeight: "none"}}, el("table", {class: "data"},
    el("thead", {}, el("tr", {}, ["Component", "Value", "Ref range"].map(h => el("th", {scope: "col", text: h})), el("th", {scope: "col"}, el("span", {class: "vh", text: "Flag"})))),
    el("tbody", {}, rows.map(([n, v, u, rr], i) => {
      // its series' chart (the series it's a result of, #782). Its range is the one its strip is drawn on: a range from
      // settings is written as that and named so on a line under it ("3.9–5.5", "(settings range)"), the report's as
      // printed kept under the value ("Reported ref …", #1295). A row whose report printed no range, its result's from
      // another copy of it (#825), names that range and, on a line under it, where it came from (#834: "rangeFrom").
      // (#1335) Named by its series (sn: its point's, else the one the server matched it to, a text result's too), as its
      // chart is, "Chloride" for a row "CHLORIDE" in "Chloride, Blood" (util-app.js labRowShown), the report's own name muted
      // beside it where that reads otherwise (not for letter case or punctuation alone: looseSame); renamed by its series.
      // The name shown stays the cell's first node (#905)
      const f = rowFlag(d, i, ev, at[i]), p = at[i]?.p, s = at[i]?.s, sn = s?.name ?? d.series?.[i] ?? n, chart = SERIES.some(x => x.name === sn && x.n), own = p?.rs === "settings";
      const shown = labRowShown(sn, n, CFG.labNicknames, DATA && DATA.labNames, x => SERIES.some(y => y.name === x && !y.watch));
      const words = p && (p[2] != null || p[3] != null) ? rangeWords(p) : null, printed = String(rr ?? "").trim(), copied = !own && !printed && words && p.rangeFrom != null;
      const range = words || rangeDash(printed), out = flagOut(f);
      // its place, value and 6 months up to this draw, as every ledger row draws them (lab-ledger.js, #1268)
      const c = p ? labLedgerCells(s, p, s.pts.findLast(q => q.ts < p.ts) || null, {upTo: p.ts}) : null;
      c?.val.querySelector("small")?.before(" ");   // "14.1 g/dL" to a screen reader too, not "14.1g/dL"
      const edTarget = rowResult(d, i, ev);
      return el("tr", {class: chart ? "link" : "", onclick: () => { if (chart) showSeries(sn); }},
        el("td", {}, chart ? el("button", {class: "cell-btn", type: "button", text: shown}) : shown, !looseSame(shown, n) ? el("small", {class: "muted", text: ` · ${n}`}) : null,   // #38
          SERIES.some(x => x.name === sn && x.n) ? renameButton("lab", sn) : null, explainButton(sn, true),
          edTarget?.p?.editedDay ? el("span", {class: "tag res-edited", text: "Edited"}) : null,
          resDayBox && canEdit() && edTarget && !edTarget.s.watch ? el("button", {class: "btn quiet small res-day-btn", type: "button", text: "Fix the date…",
            "aria-label": `Fix the date: ${shown}`, onclick: ev2 => { ev2.stopPropagation(); openResultDayForm(resDayBox, edTarget, ev, shown, ev2.currentTarget); }}) : null),
        el("td", {class: out ? "abn" : ""}, c ? c.val : el("span", {class: "val", text: `${v ?? ""} ${u || ""}`.trim()}),   // a value kept with its unit (#270)
          ...rowOrig(rows[i], words && !copied ? p : null, c?.orig?.textContent)),
        el("td", {class: "rng"}, range ? el("span", {class: "rng-t", text: range}) : null,
          copied || own && words ? el("small", {class: "orig", text: copied ? "(from the other copy's report)" : "(settings range)"}) : null,
          c ? c.pos : null, c ? c.spark : null),
        el("td", {class: out ? "abn" : ""}, ...flagNodes(f), f && (p?.crit || flagCritical(d.rows[i][4])) ? el("small", {class: "orig", text: CRITICAL_SAID}) : null));   // the mark and the word (#60); "What is this test?" (#163)
    }))));
}
/* a drawer of several results (main: its parts) offers a new date once, over them: Fix a result's date… shows each row's
   own button, its panel opened, and hides them again (one beside each of a day's twelve results read as if their dates
   were wrong). One result keeps its button in its row */
function resDaysOnce(main) {
  const all = main.flatMap(x => x ? [...x.querySelectorAll(".res-day-btn")] : []);
  if (all.length < 2) return;
  const first = main.findIndex(x => x && [...x.querySelectorAll(".res-day-btn")].length);
  const show = on => { for (const b of all) { b.hidden = !on; const box = b.closest("details"); if (on && box) box.open = true; } };
  const btn = el("button", {class: "btn quiet small", type: "button", id: "resDays", text: "Fix a result's date…", "aria-expanded": "false", onclick: () => {
    const on = all[0].hidden;
    show(on); btn.setAttribute("aria-expanded", String(on));
    if (on) all[0].focus();
  }});
  show(false);
  main.splice(first, 0, el("div", {}, btn));
}
/* #41: a converted row's value and range as reported (units.js), on its own line under the value, or its result's as
   Labs converted it (said: "Reported 5.2 mmol/L", units.js ucOrig); and (#1295) its range as its report printed it,
   where that isn't its result's (p) in other words: "Reported ref Negative", "…, ref <0.00566" */
function rowOrig(row, p = null, said = null) {
  if (row.orig) return [el("small", {class: "orig", text: `Reported ${`${row.orig[0] ?? ""} ${row.orig[1] || ""}`.trim()}${row.orig[2] ? ", ref " + row.orig[2] : ""}`
    + (row.orig[3] ? `; you said it's the same unit as ${row.orig[3]}` : "")})];   // (#1648) joined by the person's word
  const printed = String(row[3] ?? "").trim(), ref = p && printed && !rangeIsSaid(printed, p) ? printed : null;
  return said || ref ? [el("small", {class: "orig", text: said ? said + (ref ? ", ref " + ref : "") : "Reported ref " + ref})] : [];
}
/* a result: its finding and key facts when it's the record open (top), else (one of a lab day's) all of them as a list;
   its sections' headings a level under its panel's name there (h5: the panel's name is the h4, #1295), and no
   "Results" over its rows, which its panel's name heads */
function resultBody(d, eid, top) {
  const out = [], key = [["Ordered by", d.provider], ["Status", d.status], ["Lab", d.lab], ["Specimen", d.specimen]], ev = byId.get(eid);
  const sect = t => drawerSect(t, null, top ? "h4" : "h5");
  if (top) out.push(resultFinding([[d, ev]], ev?.ts, "this panel"), drawerFacts(key, "facts"));
  out.push(drawerFacts([["Order", d.order && panelName(d.order)], ["Collected", recordDate(d.collected)], ["Resulted", recordDate(d.resulted)], ...(top ? [] : key), ["Diagnosis", (d.dx || []).join("; ")]]));
  const resDayBox = el("div", {class: "edits res-day-box"});
  const t = resultTable(d, ev, resDayBox);
  if (t) {
    const resInfo = top ? explainTermsButton("lab-results") : null;
    if (resInfo) resInfo.dataset.place = "lab-results";
    out.push(top ? (resInfo ? el("div", {class: "set-hd sect-h"}, sect("Results"), resInfo) : sect("Results")) : null, t, resDayBox);
  }
  const same = sameNotes(eid, d); if (same) out.push(same);   // the same result from another source (same.js)
  for (const [k, h, isHtml] of d.report || []) out.push(sect(k === "combinedRTFNarrativeImpression" ? "Report" : capFirst(k)),   // in sentence case: a report's own "impression" too
    isHtml ? docFrame(h, 420, k === "combinedRTFNarrativeImpression" ? "Report" : k) : el("pre", {class: "report", text: h.replace(/\r\n/g, "\n").trim()}));
  if (d.comments && d.comments.length) out.push(sect("Provider comments"), ...d.comments.map(c => el("p", {text: c})));
  return out.filter(Boolean);
}
const uniq = xs => [...new Set(xs.filter(Boolean))].join("; ");
/* a way somewhere else (another tab, another record, a form): a button with the Overview's arrow after its words
   (#1296, overview.js ovGo), spaced by the button's own gap so its text is just its words */
const goBtn = (text, onclick) => el("button", {class: "btn", type: "button", onclick}, text, icon("arrow-right"));
/* a section of the drawer under its heading (#1296): an Overview card's heading (.ov-card-h h3), in sentence case, a
   level under the record's title (h3), with a line under it where one's given. Not the small uppercase eyebrow it was.
   h: its level, a step lower within a lab day's panel (h5 under the panel's name, #1295) */
const drawerSect = (text, hint, h = "h4") => hint ? el("div", {class: "sect-h"}, el(h, {class: "sect", text}), el("p", {class: "hint", text: hint}))
  : el(h, {class: "sect", text});
/* the record's actions on one row (#1296): its ways elsewhere, a medication's history, a journal note, a follow-up,
   each with the arrow a goBtn has (those made elsewhere get it here), not a stack of them. Not a download, nor a
   button that opens a form under the row (aria-expanded: a lab day's PDF): neither goes anywhere */
function drawerActs(...items) {
  const row = el("div", {class: "btns dgo"}, ...items);
  for (const b of row.querySelectorAll(":is(button,a).btn:not(:has(svg)):not([download]):not([aria-expanded])")) b.append(icon("arrow-right"));
  return row;
}
const note = text => el("p", {class: "hint dnote", text});
/* (#1129) a scanned document's text, read on the server by text recognition (or a PDF's own) so a search finds it:
   closed, under its own name, never as the document's data; or a line saying why there's none. Filled in once the
   server says (GET document-text), in the place kept for it */
const TEXT_TYPES = new Set(["pdf", "png", "jpg", "jpeg", "gif", "tif", "tiff", "webp", "bmp"]);
function docText(d, onState = null, opts = {}) {
  const doc = /\/documents\/([^/#?]+)/.exec(d.url)?.[1];
  if (!doc || !TEXT_TYPES.has(d.ext) || !PROFILE) return null;
  const box = el("div", {class: "doc-text"});
  api(`profiles/${PROFILE.id}/document-text/${doc}`, opts).then(r => r.ok ? r.json() : null).then(t => {
    if (t) onState?.(t.state);   // (the Read lab results button: not offered for a picture when there's no text recognition)
    if (!t || !box.isConnected) return;
    const of = `${t.read} of its ${t.pages ?? `more than ${t.max_pages}`} pages`, part = t.capped === "pages" ? `Only the first ${of} were read.`
      : t.capped === "time" ? `Reading stopped after ${t.max_minutes} minutes, with ${of} read.` : t.pages > t.read ? `${of[0].toUpperCase() + of.slice(1)} could be read.` : "";
    const name = t.source === "ocr" ? "Text found by text recognition" : "Text in this PDF";
    if (t.state === "found") box.replaceChildren(el("details", {class: "res"}, el("summary", {}, el("span", {text: name}), el("span", {class: "spacer"}), icon("chevron-down")), el("div", {},
      el("p", {class: "hint", text: (t.source === "ocr" ? "Read from the scan by this server, so a search finds this document. It can have mistakes: the document itself is what it says. "
        : "The PDF's own text, so a search finds this document. ") + part}),
      scrollBox({class: "doc-words", "aria-label": name}, el("pre", {text: t.text})))));
    else if (t.state === "none") box.replaceChildren(note(`Text recognition found no words in it (a photo, or a blank page), so a search can't find it by its text. ${part}`));
    else if (t.state === "failed") box.replaceChildren(note("Text recognition couldn't read it, so a search can't find it by its text."));
    else if (t.state === "waiting") box.replaceChildren(note("Its text hasn't been read yet: this server reads scanned documents in the background, so a search can find them by their words."));
  }).catch(() => {});
  return box;
}
/* (#1258) PDF of this day's results: a lab day's button, opening a short form under the drawer's buttons: a history chart
   for each lab drawn that day (the flagged ones ticked), other labs added by name (as the visit summary's lab picker),
   and the span, up to this day; Make the PDF downloads it (server/labday.py; nothing is kept), as the visit summary's
   PDF is (summary.js), and focus goes back to the button. Viewers may make it too: it only reads */
const LABDAY_SPANS = [["all", "Everything"], ["5y", "5 years"], ["2y", "2 years"], ["1y", "1 year"], ["6m", "6 months"]];   // in the records bar's order (core.js PRESETS)
function labDayPdf(e) {
  const day = isoDay(e.ts), uid = uidNext(), id = k => `ldp-${k}-${uid}`;
  const labs = DATA.labs.filter(s => !s.watch), drawn = new Map();
  // (#950: a result whose lab event was hidden by hand is on no lab day, as labDraws; its series' marks, by its index)
  for (const s of labs) s.pts.forEach((p, i) => { if (!(s.unlisted || {})[i] && isoDay(p.ts) === day) drawn.set(s.name, drawn.get(s.name) || p[4] || ""); });
  const names = [...drawn.keys()].sort((a, b) => nice(a).localeCompare(nice(b))), others = [...new Set(labs.map(s => s.name))].filter(n => !drawn.has(n));
  const msg = el("p", {class: "hint edit-msg", role: "status"}), formMsg = el("p", {class: "hint edit-msg", role: "status"});
  const button = el("button", {class: "btn needs-server", type: "button", text: "PDF of this day's results", "aria-expanded": "false", "aria-controls": id("form")});
  const boxes = names.map(n => el("label", {}, el("input", {type: "checkbox", value: n, checked: !!drawn.get(n) || null}), nice(n),
    drawn.get(n) ? el("span", {class: "abn", text: " " + flagWord(drawn.get(n))}) : null));
  const added = [], picked = el("ul", {class: "sum-picked chips", "aria-label": "Labs added"});
  const input = el("input", {id: id("more"), list: id("labs"), maxlength: 120, autocomplete: "off", placeholder: "Another lab"});
  const drawPicked = () => picked.replaceChildren(...added.map((n, i) => el("li", {}, el("button", {class: "chip", type: "button", "aria-label": `Don't chart ${nice(n)}`,
    onclick: () => { added.splice(i, 1); drawPicked(); (picked.querySelectorAll("button")[Math.min(i, added.length - 1)] || input).focus(); }}, nice(n), icon("x")))));
  const add = () => {
    const v = input.value.trim().toLowerCase(), hit = others.find(n => nice(n).toLowerCase() === v || n.toLowerCase() === v) ?? names.find(n => nice(n).toLowerCase() === v || n.toLowerCase() === v);
    if (!hit) return sayIn(formMsg, v ? `There's no other lab called “${input.value.trim()}” in these records.` : "Type a lab's name to add it.", true);
    input.value = ""; input.focus();
    if (drawn.has(hit)) { boxes[names.indexOf(hit)].querySelector("input").checked = true; return sayIn(formMsg, `${nice(hit)} was drawn this day: its box is ticked.`); }
    if (!added.includes(hit)) { added.push(hit); drawPicked(); }
    sayIn(formMsg, `${nice(hit)} added.`);
  };
  input.addEventListener("keydown", ev => { if (ev.key === "Enter") { ev.preventDefault(); add(); } });
  const span = el("select", {id: id("span")}, ...LABDAY_SPANS.map(([v, t]) => el("option", {value: v, text: t, selected: v === "2y" || null})));
  const make = el("button", {class: "btn primary needs-server", type: "submit", text: "Make the PDF"});
  // (closed by Cancel or once made: its choices, kept for next time, are no change held in the drawer: drawerForget, review round 3)
  const close = (said = "") => { form.hidden = true; drawerForget(form); button.setAttribute("aria-expanded", "false"); button.focus(); sayIn(msg, said); };
  const form = el("form", {class: "jform labpdf", id: id("form"), hidden: true, "aria-label": "PDF of this day's results"},
    el("fieldset", {}, el("legend", {text: "History charts of this day's labs"}), ...boxes),
    el("div", {class: "jfield"}, el("label", {for: input.id, text: "Chart other labs too"}),
      el("div", {class: "sum-add"}, input, el("button", {class: "btn", type: "button", text: "Add", onclick: add}))), picked,
    el("datalist", {id: id("labs")}, ...others.map(n => el("option", {value: nice(n)}))),
    el("div", {class: "jfield"}, el("label", {for: span.id, text: "Charts span, up to this day"}), span),
    el("div", {class: "btns"}, make, el("button", {class: "btn", type: "button", text: "Cancel", onclick: () => close()})), formMsg);
  button.onclick = () => {
    const open = form.hidden;
    form.hidden = !open; button.setAttribute("aria-expanded", String(open)); sayIn(msg, "");
    if (!open) drawerForget(form);   // (closed by its button, as by Cancel)
    if (open) { (form.querySelector("input") || span).focus(); form.scrollIntoView({block: "nearest"}); }
  };
  form.onsubmit = async ev => {
    ev.preventDefault();
    if (make.getAttribute("aria-disabled") === "true") return;   // focus stays on it while it's made (as the summary's, #571)
    make.setAttribute("aria-disabled", "true"); sayIn(formMsg, "Making the PDF…");
    const charts = [...form.querySelectorAll("fieldset input:checked")].map(i => i.value);
    try {
      const send = more => api(`profiles/${PROFILE.id}/summary/lab-day`, {method: "POST", body: JSON.stringify({day, charts, more: added, span: span.value, ...more})});
      const r = await send();
      if (!r.ok) { const j = await r.json().catch(() => ({})); throw new Error((typeof j.detail === "string" && j.detail) || "The PDF couldn't be made."); }
      const blob = await r.blob(), name = (/filename="([^"]+)"/.exec(r.headers.get("content-disposition") || "") || [])[1] || "lab-results.pdf";
      const chars = await send({check: true}).then(c => c.ok ? c.json() : {}).then(pdfCharsSaid).catch(() => "");   // what it prints as "?"
      const url = URL.createObjectURL(blob), a = el("a", {href: url, download: name, hidden: true});
      document.body.append(a); a.click(); a.remove();
      setTimeout(() => URL.revokeObjectURL(url), 60000);
      sayIn(formMsg, ""); close(`Downloaded ${name}.` + (chars && " " + chars));
    } catch (err) { sayIn(formMsg, err.message, true); }
    finally { make.removeAttribute("aria-disabled"); }
  };
  return {button, part: [form, msg]};
}
/* (#1672) Read lab results from this…: an owner's or editor's button in a document's drawer. It asks first; yes copies
   the document into an upload read in the background for a Quest or Labcorp results table (POST read-results), and the
   import's own card (sanguityImport.follow, import-jobs.js) is drawn in a box under the buttons, to its review. Nothing
   is saved until the review's Add. A refusal is said in words beside the button, and focus stays on it */
function readResults(e, d) {
  const doc = /\/documents\/([^/#?]+)/.exec(d.url)?.[1];
  if (!canEdit() || !doc || !TEXT_TYPES.has(d.ext)) return null;
  const box = el("div", {class: "scan-read"}), msg = el("p", {class: "hint edit-msg", role: "status"});
  const button = el("button", {class: "btn needs-server", type: "button", text: "Read lab results from this…", "aria-haspopup": "dialog"});
  button.onclick = async () => {
    if (button.getAttribute("aria-disabled") === "true") return;   // one read at a time: pressed again while it starts or follows
    if (!await ask({title: "Read lab results from this report?", action: "Read the results",
      message: "Sanguity reads Quest Diagnostics and Labcorp reports. It reads the page again for its results table and shows you every value beside where it was read, before anything is saved."})) return;
    button.setAttribute("aria-disabled", "true");
    try {
      const r = await api(`profiles/${PROFILE.id}/documents/${doc}/read-results`, {method: "POST"});
      const j = await r.json().catch(() => ({}));
      if (!r.ok) { sayIn(msg, (typeof j.detail === "string" && j.detail) || "Its results couldn't be read.", true); button.focus(); return; }
      await SgDrop.load();
      sayIn(msg, "You can leave this page: it waits for you under Sources → Waiting for you.");
      const pid = PROFILE.id;
      const out = await sanguityImport.follow({profileId: pid, jobId: j.id, container: box, title: e.title, text: "Reading the scanned page…"});
      if (out?.state === "done" && PROFILE?.id === pid) {   // saved from the card: the records read again, as drop.js does
        const again = await api(`profiles/${pid}/data`).catch(() => null);
        if (again && again.status === 200) recordsAgain(await again.json());
      }
    } catch (err) { sayIn(msg, err.message || "Its results couldn't be read.", true); }
    finally { button.removeAttribute("aria-disabled"); }
  };
  return {button, part: [box, msg]};
}
/* (#1672, scanned lab results 3) a lab day read from a document by Read lab results from this…: where it came from, with
   a button to open that document (or, when it's gone, a line saying so), and each value typed at import, by its name
   and who typed it. Only a value a person changed or typed in is said to be typed: the report's header (date, provider,
   specimen) is confirmed or changed at the review, and isn't said here. A value is that of its result's row of the
   same name; with no such row (its name changed since) or no value there, its line is left out, never said empty
   (#1834) -> [nodes], or null for any other lab day */
function labScanned(d, rs) {
  const doc = d.scan?.doc ?? rs.find(r => r.scan)?.scan?.doc;
  if (!d.scan && !rs.some(r => r.scan)) return null;
  const fixed = rs.flatMap(r => Object.entries(r.fixed || {}).flatMap(([name, f]) => {
    const value = (r.rows || []).find(x => x[0] === name)?.[1];
    return value == null || String(value).trim() === "" ? [] : [`${name}: ${value} typed at import by ${f?.by || "someone"}`];
  }));
  const gone = el("span", {class: "scan-gone", tabindex: "-1", text: "The document is no longer here"});
  const part = el("p", {class: "hint scan-from"}, "Read by text recognition from a scanned report");
  const find = async () => {   // its document's event, its details loaded to match its address
    const docs = EV.filter(x => x.k === "document");
    docs.forEach(x => DETAILS_MISSED.delete(x.id));   // asked again: an earlier miss doesn't decide this one
    await loadDetails(docs.map(x => x.id));
    const found = docs.find(x => (DATA.details[x.id]?.url || "").split(/[?#]/)[0].endsWith(`/documents/${doc}`));
    return {found, sure: !docs.some(x => DETAILS_MISSED.has(x.id))};   // gone only when every document's details loaded and none is it
  };
  if (!doc || !EV.some(x => x.k === "document")) part.append(" · ", gone);
  else {
    const open = el("button", {class: "btn quiet small", type: "button", text: "Open the document"});
    const note = el("span", {class: "hint", role: "status"});
    const away = () => { const had = document.activeElement === open; open.replaceWith(gone); if (had) gone.focus(); };   // (focus kept: on the line that says so)
    open.onclick = async () => {
      const {found, sure} = await find();
      if (found) openEvent(found);
      else if (sure) away();
      else { sayIn(note, "The document couldn't be looked up just now.", true); }
    };
    part.append(" · ", open, note);
    find().then(({found, sure}) => { if (!found && sure && open.isConnected) away(); }).catch(() => {});   // decided as the drawer is drawn
  }
  return [part, ...fixed.map(t => el("p", {class: "hint scan-fixed", text: t}))];
}
/* (documents 2, #1400) Delete, in a document's drawer on the Documents tab, for an owner or editor: offered for a
   document added on its own (the list's delete field "ok", documents.js docDeletable); for any other, a line saying
   why not, in the server's words. It asks first; yes deletes it (DELETE …/documents/{doc}: its record, file and text),
   the drawer closes, the records are read again and drawn, a toast says so, and focus goes to the list's first row
   (or the empty state's button). A refusal is said in words beside the button, and focus stays on it -> {part}, or
   null (a viewer, another tab, a document the list hasn't) */
const DOC_NO_DELETE = {
  import: e => `This came with an import from ${importName(e.imp) || "elsewhere"} that holds other records, so it can't be deleted on its own. Hide keeps it out of sight.`,
  bill: () => "This is the file of a bill or payment on Costs, so it can't be deleted here.",
  linked: () => "This is also attached to a record that came another way, so it can't be deleted on its own. Hide keeps it out of sight.",
};
const docOf = url => /\/documents\/([^/#?]+)/.exec(url || "")?.[1];   // a document's id, from its address
function docDeletePart(e, d) {
  if (state.tab !== "documents" || !canEdit()) return null;
  const doc = docOf(d.url), why = doc ? docDeletable(d.url) : null;
  if (why !== "ok") return DOC_NO_DELETE[why] ? {part: [el("p", {class: "hint doc-nodel", text: DOC_NO_DELETE[why](e)})]} : null;
  const msg = el("p", {class: "hint edit-msg", role: "status"});
  const button = el("button", {class: "btn danger needs-server", type: "button", text: "Delete", "aria-haspopup": "dialog"});
  const title = e.title || "Document";
  button.onclick = () => drawerGuard(async () => {
    if (button.getAttribute("aria-disabled") === "true") return;   // one at a time: pressed again while it's on its way
    if (!await ask({title: `Delete ${title}?`, message: "Its file and the text found in it go too. This can't be undone.", action: "Delete", danger: true})) return;
    const pid = PROFILE.id, at = drawerNow();
    button.setAttribute("aria-disabled", "true");
    try {
      const r = await api(`profiles/${pid}/documents/${doc}`, {method: "DELETE"});
      const j = await r.json().catch(() => ({}));
      if (!r.ok) {
        if (at === drawerNow()) { sayIn(msg, (typeof j.detail === "string" && j.detail) || `Couldn't delete it (${r.status}).`, true); button.focus(); }
        return;
      }
      // closed wherever it still shows this document: as it was (asked already: drawerGuard, then the question above),
      // or drawn again on it meanwhile (asked first if words were typed there since); something else shown: left open
      const sel = drawer.classList.contains("open") ? state.selEv : null;
      if (at === drawerNow()) closeDrawer({force: true});
      else if (sel != null && (sel === e.id || docOf(DATA.details[sel]?.url) === doc)) closeDrawer();
      docList = null;
      toast(`Deleted ${title}.`);
      if (PROFILE?.id !== pid) return;
      const again = await api(`profiles/${pid}/data`).catch(() => null);
      if (again && (again.status === 200 || again.status === 204) && PROFILE?.id === pid) await recordsAgain(again.status === 200 ? await again.json() : noRecords());
      await docFocusFirst(pid);
    } catch (err) {
      if (at === drawerNow()) { sayIn(msg, noServer(msg), true); button.focus(); }
    } finally { button.removeAttribute("aria-disabled"); }
  });
  return {part: [el("div", {class: "btns doc-del"}, button), msg]};
}
function openEvent(e) {
  if (drawerHeld(openEvent, arguments)) return;   // words not saved in the drawer: asked first (drawer.js)
  if (!e) return;
  if (e.k === "journal" || e.k === "mood") return openJournal(e);   // journal.js (a mood: #161)
  if (e.k === "cycle") return openCycle(e);       // cycle.js (#183)
  const d = DATA.details[e.id] || {};
  state.selEv = e.id;
  // its kind once (#406): a title that starts with it ("Hospital stay · Northfield General Hospital") is the rest, the
  // line under it the kind and when; the facts leave out the days it names
  const kind = KIND_LABEL[e.k] || "Record", parts = e.title.split(" · ");
  let title = parts.length > 1 && saidKey(parts[0]) === saidKey(kind) ? parts.slice(1).join(" · ") : e.k === "labitem" ? panelName(e.title) : e.title;   // a result's panel as Labs names it (#451)
  if (d.type === "labday") title = labDayTitle(e, title);   // its values counted, as its Results fact counts them (#458)
  const when = drawerWhen(e);
  const body = drawerHead(e.k, title, saidKey(title) === saidKey(kind) ? when : `${kind} · ${when}`, null, [e.ts, e.te]);
  { const wait = detailsWait(e, body); if (wait) { body.append(drawerSkeleton()); showDrawer(); return wait; } }   // its details, loaded when it's opened (details.js, #217)
  const fixes = WATCH_KINDS.has(e.k) ? null : editPanel(e);   // the ⋯ menu's corrections, and what was corrected; the watch's own aren't records
  const main = [], go = [], facts = rows => main.push(drawerFacts(rows, "facts")), kv = rows => main.push(drawerFacts(rows));
  let pdf = null, read = null, del = null, cat = null, links = null, sameDayOut = null;
  if (d.type === "result") {
    const info = explainPanelButton(panelName(d.order || title));
    if (info) { const dtl = $("#dtitle").parentElement; $("#dtitle").after(info); dtl.classList.add("has-info"); }
    main.push(...resultBody(d, e.id, true));
    resDaysOnce(main);
  }
  else if (d.type === "labday") {
    const rs = d.ids.map(id => DATA.details[id]).filter(Boolean);
    // what's outside its range said first, in a sentence, not a fact of its count (#1295)
    main.push(resultFinding(d.ids.map(id => [DATA.details[id], byId.get(id)]), e.ts));
    facts([["Results", String(rs.reduce((a, r) => a + (r.rows || []).length, 0))], ["Ordered by", uniq(rs.map(r => r.provider))], ["Lab", uniq(rs.map(r => r.lab))]]);
    const prov = labScanned(d, rs);   // (#1672) read from a scanned report: said, with its document and what was typed at import
    if (prov) main.push(...prov);
    go.push(goBtn("Show this day in Labs", () => { setRange(e.ts - 45*DAY, e.ts + 45*DAY); pickTab("labs"); }));
    pdf = labDayPdf(e); go.push(pdf.button);   // a PDF of this day's results (#1258)
    const resInfo = rs.some(r => r.rows?.length) ? explainTermsButton("lab-results") : null;
    if (resInfo) { resInfo.dataset.place = "lab-results"; main.push(el("div", {class: "set-hd sect-h"}, el("h4", {class: "sect", text: "Results"}), resInfo)); }
    for (const id of d.ids) {
      const r = DATA.details[id], ev2 = byId.get(id); if (!r) continue;
      const fl = rowsFlags(r, ev2), abn = fl.length, said = flaggedWords(fl);
      const panel = panelName(r.order || ev2.title), info = explainPanelButton(panel);
      const det = el("details", {class: "res", open: d.ids.length <= 3 || null}, el("summary", {}, el("h4", {text: panel}), el("span", {class: "spacer"}), el("span", {class: "res-t", text: fmtDT(ev2.ts).split(", ").pop()}), abn ? el("span", {class: "badge abn", "data-tip": `${abn} ${said}`, text: abn}, el("span", {class: "vh", text: " " + said})) : null, icon("chevron-down")), el("div", {}, ...resultBody({...r, order: null}, id), eventSource(ev2)));
      main.push(info ? el("div", {class: "res-w"}, info, det) : det);
    }
    resDaysOnce(main);
  } else if (d.type === "conversation") {
    facts([["Messages", String(d.messages.length)], ["From", uniq(d.messages.map(m => m.from)).replace(/; /g, ", ")]]);
    for (const m of d.messages) {
      const html = /<[a-z][\s\S]*>/i.test(m.body);
      main.push(el("div", {class: "msg"}, el("div", {class: "mh"}, el("b", {text: m.from}), " · " + fmtDT(m.t)),
        html ? docFrame(m.body, 200, `Message from ${m.from}`) : el("pre", {text: m.body.replace(/\r\n/g, "\n").trim()}),
        m.att && m.att.length ? el("div", {class: "mh", text: "Attachments: " + m.att.join(", ")}) : null));
    }
  } else if (d.type === "letter") main.push(docFrame(d.html, 600, e.title || "Letter"));
  else if (d.type === "file" && !d.url) main.push(note("Its file wasn't found in what was imported, so there's nothing to show."));   // profiles.py index_documents
  else if (d.type === "file") {
    // a PDF where the browser can't show one in a page (pdfInline): no frame, but a card with "Open the PDF", its name
    // and size, opening it in a tab of its own (where the device hands it to its PDF app) only when it's pressed
    const noPdf = d.ext === "pdf" && !pdfInline();
    go.push(noPdf ? null : el("a", {class: "btn", href: d.url, target: "_blank", rel: "noopener", text: "Open in new tab"}), el("a", {class: "btn", href: docDownload(d.url), download: "", text: "Download"}));
    if (state.tab === "documents") go.push(goBtn("Open on the Timeline", () => drawerGuard(() => docOnTimeline(e))));   // (documents.js, #1399)
    // documents fill the panel's remaining height so the viewer's own scrollbar and toolbar stay on screen
    // HTML records: no scripts (the sandbox has no allow-scripts, and the server sends script-src 'none'), but
    // same-origin, so the record can load the pictures and stylesheet saved beside it (an opaque origin can't)
    if (d.ext === "html" || d.ext === "htm") { body.classList.add("fill"); main.push(el("iframe", {class: "doc", src: d.url, sandbox: "allow-same-origin", title: e.title})); }
    else if (["jpg","jpeg","png","gif"].includes(d.ext)) main.push(el("img", {class: "doc-img", src: d.url, alt: e.title}));
    else if (noPdf) main.push(pdfCard(d.url, e.title));
    else if (d.ext === "pdf") { body.classList.add("fill"); main.push(el("iframe", {class: "doc", src: d.url + (d.url.includes("#") ? "" : "#view=FitH"), title: e.title})); }
    else if (d.ext === "tif" || d.ext === "tiff") main.push(note("Scanned TIFF document — browsers can't preview TIFF; use Download and open it in Photos or a PDF viewer."));
    read = readResults(e, d); if (read) go.push(read.button);   // (#1672)
    del = docDeletePart(e, d);   // (documents 2, #1400) Delete, or why not, on the Documents tab
    cat = docDetailsPart(e, d);   // (documents 3, #1401) its Details: Kind, From, tags, a note, Kept at, Filed (doc-details.js)
    links = docLinksPart(e, d);   // (documents 3b, #1766) its Linked records, with Link a record and Unlink (doc-links.js)
    const text = docText(d, st => { if (read && st === "off" && d.ext !== "pdf") read.button.hidden = true; });
    if (text) main.push(text);
  } else if (d.type === "stay") {
    if (d.discharge) {
      facts([["Where", d.where], ["Admission", d.admission], ["Transferred from", d.transfer_from], ["Transferred to", d.transfer_to]]);
      kv([["Admitted", fmtDT(e.ts)], ["Discharged", fmtDT(e.te)], ["Recorded as", d.how]]);
    } else {
      facts([["Admitted", d.admit], ["Last result", fmtDT(d.lastResult)], ["Inpatient results", d.results]]);
      main.push(note("Estimated: no admission record was available, so the end date is the last inpatient lab result."));
    }
    if (d.note) main.push(note(d.note));
    go.push(goBtn("Zoom timeline to this stay", () => drawerGuard(() => { setRange(e.ts - 3*DAY, e.te + 3*DAY); closeDrawer(); })),
      goBtn("Labs during this stay", () => drawerGuard(() => { setRange(e.ts - 3*DAY, e.te + 3*DAY); pickTab("labs"); closeDrawer(); })));   // (asked first, words typed: drawer.js)
  } else if (d.type === "exercise") {
    facts([["Activity", d.kind], ["Duration", d.minutes + " min"], ["From", "A phone or watch"]]);
    kv([["Started", fmtDT(e.ts)], ["Ended", fmtDT(e.te)]]);
    if (d.hr) main.push(drawerSect("Heart rate"), workoutZones(d.hr));   // and its zones (#197, health-data.js)
    go.push(goBtn("Body and activity around this day", () => tabThen("health", () => openHealth(e.ts - 14*DAY, e.ts + 14*DAY))));   // (#1321: Body's scripts first)
  } else if (d.type === "ecg") main.push(...ecgBody(e, d));   // a watch's ECG or irregular rhythm notification (ecg.js, #182)
  else if (d.type === "visit") {
    facts([["Provider", d.who], ["Location", d.where], ["Diagnosis", d.dx], ["Billed as", d.billed]]);
    if (d.note) main.push(note(d.note));
    if (d.procs && d.procs.length) main.push(drawerSect("Recorded that day"), el("ul", {class: "dlist"}, ...d.procs.map(p => el("li", {text: p}))));
    const sameDay = EV.filter(x => x.k === "document" && isoDay(x.ts) === isoDay(e.ts));
    if (sameDay.length) {
      const head = drawerSect("Documents from that day"), box = el("div", {class: "btns"}, ...sameDay.map(x => { const b = goBtn(x.title, () => openEvent(x)); b.dataset.ev = x.id; return b; }));
      main.push(head, box);
      // (documents 3b, #1766) those already under its Documents left out here (recDocsPart's listed, below)
      sameDayOut = ids => { for (const b of [...box.children]) if (ids.has(+b.dataset.ev)) b.remove(); if (!box.children.length) { head.remove(); box.remove(); } };
    }
  } else if (d.type === "claim") {
    const st = (d.status || "").replace(/_/g, " ").toLowerCase();
    const claimInfo = explainTermsButton("claim", "About these words");
    if (claimInfo) main.push(el("div", {class: "set-hd sect-h"}, drawerSect("Summary"), claimInfo));
    facts([["Status", st, claimDenied(st) ? {class: "abn"} : null], ["Billed", usd(d.billed)], ["Paid by insurance", usd(d.paid)], ["Your share", usd(d.owe)]]);
    // a share payments linked by hand paid part of (oop.py): what's paid and what's left, as Costs counts it
    { const s = (DATA?.oop?.claims || []).find(x => x.id === e.id), left = s?.counted || 0, paid = left ? s.owe - left - (s.back || 0) : 0;
      if (paid >= 0.005) main.push(note(`Of your share, ${usd2(paid)} paid, ${usd2(left)} left.`)); }
    kv([["Insurer", d.insurer], ["Type", d.kind], ["Provider", d.provider], ["Drug", d.drug], ["Claim #", d.claimId], ["Network", (d.network || "").replace(/_/g, " ").toLowerCase()]]);
    { const ap = typeof aplClaimPart === "function" ? aplClaimPart(e, d) : null;   // its appeals, and Appeal this claim… (appeals.js, #1673)
      if (ap) { main.push(...ap.part); if (ap.go) go.push(ap.go); } }
    if (d.lines && d.lines.length) main.push(drawerSect("Services billed"), scrollBox({class: "tablewrap", "aria-label": "Services billed", style: {maxHeight: "none"}}, el("table", {class: "data"},
      el("thead", {}, el("tr", {}, ["Date", "Service", "Code", "Billed"].map(h => el("th", {text: h})))),
      el("tbody", {}, d.lines.map(l => el("tr", {}, el("td", {text: recordDate(l.date) || ""}), el("td", {}, l.desc || "", ...(l.denied || []).map(x => el("div", {class: "abn denied", text: "Denied: " + x}))),
        el("td", {text: l.code || ""}), el("td", {text: l.billed ? usd(l.billed) : ""})))))));
    if (claimDenied(st)) main.push(note(claimDeniedNote(st)));
  } else if (d.type === "immunization") {   // #179: what the record says of a vaccine given, as recorded
    facts([["Dose", d.dose], ["Given by", d.performer], ["Where", d.where], ["Status", d.status]]);
    kv([["Vaccine", d.vaccine], ["Code", d.code ? `${d.system ? d.system + " " : ""}${d.code}` : ""], ["Given", fmtD(e.ts)], ["Amount", d.amount], ["Route", d.route],
      ["Site", d.site], ["Lot", d.lot], ["Made by", d.manufacturer], ["Reason", d.reason]]);
    if (d.note) main.push(note(d.note));
  } else if (d.type === "med" && e.k === "rx") {   // #179: a pharmacy fill (FHIR MedicationDispense), not a medication list's line
    facts([["Pharmacy", d.pharmacy], ["Quantity", d.quantity], ["Days' supply", d.daysSupply ? String(d.daysSupply) : ""], ["Prescribed by", d.prescriber]]);
    kv([["Filled", fmtD(e.ts)], ["Instructions", d.instructions], ["Status", d.status]]);
  } else if (d.type === "med") {
    const typed = d.src === "Typed in";   // hand entry (import page): the dates are the ones typed
    facts([["Instructions", d.instructions], ["Status", d.status], ["Prescribed by", d.prescriber]]);
    kv([[typed ? "Started" : "Listed since", fmtD(e.ts)], ["Stopped", recordedEnd(d, e) && fmtD(recordedEnd(d, e))]]);
    if (!typed) main.push(note("From the clinic's medication list. The date is when it was recorded there, not necessarily when you started it."));
  }
  // a list of details built elsewhere (an ECG's, ecg.js) leaves out what the head or a key fact says, as drawerFacts does
  for (const dl of main) if (dl?.matches?.("dl.kv")) for (const dd of dl.querySelectorAll(":scope > dd"))
    if (drawerSaid.has(saidKey(dd.textContent))) { dd.previousElementSibling?.remove(); dd.remove(); }
  // what the line under its title said that nothing else does (a stay's reason, a fill's supply), said once, first;
  // not what a key fact says in other words (a conversation's count, a fill's supply when it's a fact: #418)
  if (d.type !== "labday") {
    const said = [...drawerSaid, ...main.map(n => n ? saidKey(n.textContent) : "")].join("\n");
    const rest = (e.sub || "").split(" · ").filter(x => x && !said.includes(saidKey(x)) && !factSays(x));
    if (rest.length) main.unshift(note(rest.join(" · ")));
  }
  // (documents 3b, #1766) a record not holding a file: the documents linked to it, with Attach a document (doc-links.js);
  // a lab day's those of its results too, a document attached to its first result
  const docs = links || WATCH_KINDS.has(e.k) || !(e.id > 0) ? null : recDocsPart({type: "event", id: e.id}, {
    also: d.type === "labday" ? d.ids.map(id => ({type: "event", id})) : [],
    attach: d.type === "labday" && d.ids.length ? {type: "event", id: d.ids[0]} : undefined,
    day: isoDay(e.ts), again: () => { const x = byId.get(e.id); if (x) return openEvent(x); }, listed: sameDayOut});
  { const mh = medHistoryAction(e); if (mh) go.push(mh); }   // a medication's whole history (meds.js, #50)
  go.push(journalAddAction(e));   // "Add a journal note" for this day (journal.js)
  const acts = drawerActs(...go);   // its follow-ups' Add a follow-up on the same row (#1296)
  body.append(...present(fixes, cat?.part, links?.part, ...main, docs?.part, acts, pdf?.part, read?.part, del?.part, ...fuDrawerPart(e, acts),   // its follow-ups (followups.js, #1138)
    ...present(e.k === "visit" && typeof prepVisitPart === "function" ? prepVisitPart(e) : null),   // its visit prep, once matched (prep.js, #1668)
    eventSource(e, !fixes?.querySelector(".edited"))));   // where it came from (sources.js), "Edited" once
  showDrawer();
  renderTimeline(); document.querySelectorAll(".tl-row").forEach(r => r.classList.remove("sel"));
}
function showDrawer() {
  if (!drawer.classList.contains("open")) { drawerReturn = document.activeElement; drawerFrom = drawerSpot(drawerReturn); drawerHistOpen(); }
  drawer.classList.add("open"); drawerFit();
  $("#dclose").focus({preventScroll: true});
}
/* the drawer drawn again with the same thing in it (a change saved there, a dose logged beside it: #404): its scroll,
   the parts opened or closed and the lists shown whole (data-whole="1") stay as they were, and focus stays on what had
   it, or on the same control drawn again. draw() may give back a promise (its details loading again, details.js):
   kept once that's drawn. Not while a form in it holds a change not saved (drawerHolds): that stays as it is, words
   and all, rather than be drawn over (a dose logged elsewhere, the period changed). */
function drawerKeep(draw) {
  if (drawerHolds()) return;
  const body = $("#dbody"), top = body.scrollTop, sum = d => d.querySelector(":scope > summary")?.textContent;
  const open = new Map([...body.querySelectorAll("details")].map(d => [sum(d), d.open]));
  const whole = [...body.querySelectorAll("[data-whole]")].map(b => b.dataset.whole === "1");
  const was = document.activeElement, at = body.contains(was) ? drawerSpot(was, body) : null;
  const keep = () => {
    for (const d of body.querySelectorAll("details")) if (open.has(sum(d))) d.open = open.get(sum(d));
    [...body.querySelectorAll("[data-whole]")].forEach((b, i) => { if (whole[i] && b.dataset.whole !== "1") b.click(); });
    body.scrollTop = top;
    const x = was?.isConnected ? was : drawerFind(at);
    if (x && x !== document.activeElement && was !== document.body) x.focus({preventScroll: true});
  };
  drawerAgain = true;   // (the same drawn again: a save on its way still finds it, drawerSaved)
  let r;
  try { r = draw(); } finally { drawerAgain = false; }
  return r?.then ? r.then(keep) : keep();
}


/* ---------------------------------------------------------------- corrections (edits, server/edits.py)
   Owners and editors can hide, rename, re-date, un-stay or merge the open event; everyone sees what was edited.
   Edits are applied on the server, so a change's reply carries the records again: they're put in place of the page's
   (store.js, #271), which draws again what shows them, and the panel shows what it showed. */
const WATCH_KINDS = new Set(["exercise", "ecg", "rhythm"]);   // events made from the watch summary, not records (#182)
// (#2138) the end a medication's record gives, "" with none: a day of the year 1 is some portals' "none" (medications.py given_end)
function recordedEnd(d, e) {
  return [d.end, d.stop, e.end].find(x => x && !String(x).startsWith("0001-")) || "";
}
/* when a record was, for its drawer's head: its first and last days, or its day and time; a claim has only a day, and so has
   a pharmacy fill kept at noon, as a day with no time is */
const drawerWhen = e => e.end && e.te - e.ts > DAY ? fmtD(e.ts) + " – " + fmtD(e.te)
  : e.k === "claim" || (e.k === "rx" && /T12:00(:00)?$/.test(e.t || "")) ? fmtD(e.ts) : fmtDT(e.ts);
/* what a denied claim's status says, in the word the status has: "Provider denied" for that one, else "Denied" (st: the status) */
function claimDeniedNote(st) {
  const said = (x, or) => x ? `${x.term}: ${x.text[0].toLowerCase()}${x.text.slice(1)}` : or;
  if (!/provider[ _]denied/i.test(st)) return said(/denied/i.test(st) && explainTerm("denied"), "The insurer declined to pay this claim as submitted. The explanation of benefits usually gives the reason.");
  const pd = explainTerm("provider-denied");
  return pd ? said(pd)
        : "Provider denied: on a claim, this usually says that the provider has to correct or resubmit it, and that the patient isn't billed. Denied on its own can still result in a bill. The EOB on the insurer's site has the exact reason.";
}
const canEdit = () =>!!PROFILE && (PROFILE.role === "owner" || PROFILE.role === "editor");
const editsOf = e => (DATA.edits || []).filter(x => x.ids.includes(e.id));
const quoted = t => `“${t || "an event"}”`;
// the kinds an entry can move between (#237; server/edits.py MOVABLE), in the order the choice lists them
const MOVABLE = ["visit", "contact", "procedure", "imaging", "study", "message", "appt_msg", "auto_msg", "letter", "document"];
const batchOf = x => (x.value || {}).batch ? (DATA.edits || []).filter(y => (y.value || {}).batch === x.value.batch).length : 1;
function describeEdit(x) {
  const was = x.was || {}, v = x.value || {};
  if (x.action === "hide") return `Hidden: ${quoted(was.title)}` + (was.k === "lab" || was.k === "labitem" ? " · its results stay in Labs" : "");   // (#950)
  if (x.action === "rename") return `Renamed ${quoted(was.title)} to ${quoted(v.title)}`;
  if (x.action === "date") return `Date of ${quoted(was.title)} changed${was.t ? " from " + fmtDT(was.t) : ""} to ${fmtDT(v.t)}`;
  if (x.action === "result_day") {
    const what = was.name ? `${was.name}${was.value ? ` (${was.value}${was.unit ? " " + was.unit : ""})` : ""}` : "a lab result";
    return `Date of ${what} changed` + (was.t ? ` from ${fmtD(was.t)} to ${fmtD(shiftedTs(was.t, v.days, v.mins))}` : ` to ${fmtD(dayTs(v.day))}`);   // as each viewer sees them
  }
  if (x.action === "not_stay") return `${quoted(was.title)} marked as not a hospital stay`;
  if (x.action === "merge") return `${quoted((x.other || v.other || {}).title)} merged into ${quoted(was.title)}`
    + (x.hides ? " · its document isn't shown; Undo brings it back" : "");
  if (x.action === "kind") return `${quoted(was.title)} moved to ${KIND_LABEL[v.k] || v.k}`;
  if (x.action === "kind_rule") return `Rule: entries titled ${quoted(v.title)}${v.label ? " from " + v.label : ""} go to ${KIND_LABEL[v.k] || v.k}`
    + ` (${x.ids.length} now)`;
  return "Edited";
}
/* reply: the change's, with the records (none left: the page again, which says so); reopen: what the panel shows
   now, {event} (or {alt}, a result linked away: the other side's day) if it's still there, else every edit; x and at:
   what it was sent from and drawerNow() then (drawerSaved: drawn again only if the drawer still shows it) */
function afterEdit(reopen, reply, x, at) {
  const same = drawerSaved(x, at);   // saved: the correction's form (msg's) is in the records now; the drawer's other forms keep theirs
  if (!reply?.records) { location.reload(); return; }
  const was = drawer.classList.contains("open") ? state.selEv : undefined;
  storeRecords(reply.records);
  const said = reopen.said || "Saved.";   // (#1541 a decision on a possible match says what it did)
  if (!same) { announce(said); return; }   // drawn anew meanwhile (another record, a form opened): left as it is
  const e = byId.get(reopen.event) || byId.get(reopen.alt);
  const drawn = e && e.id === was ? drawerKeep(() => openEvent(e))   // the same record: as it was, scrolled to where it was (#404)
    : e ? openEvent(e) : openEdits();
  // (#1541) where focus goes: the new link's line, or the drawer's heading, once drawn (its details may be loading); the
  // frames after drawerKeep's own focus, and again once its details are drawn (drawn again then, showDrawer focuses the
  // close button). Waited for up to 8 s, not a count of frames (30 were half a second, and slow details left focus on the
  // drawer's close button), and only while focus is still the drawer's own: one moved on stays
  if (reopen.focus) {
    const until = performance.now() + 8000, dlg = document.getElementById("drawer");
    const place = () => {
      if (!dlg?.open || (document.activeElement && document.activeElement !== document.body && !dlg.contains(document.activeElement))) return;
      const to = reopen.focus();
      if (to) { if (!to.hasAttribute("tabindex") && !/^(BUTTON|A|INPUT)$/.test(to.tagName)) to.tabIndex = -1; to.focus({preventScroll: true}); }
      else if (performance.now() < until) requestAnimationFrame(place);
    };
    requestAnimationFrame(place);
    if (drawn?.then) drawn.then(() => requestAnimationFrame(place), () => {});
  }
  announce(said);
}
async function sendEdit(path, opts, msg, reopen) {
  const free = drawerBusy(reopen.from || msg), at = drawerNow();
  if (!free) return;   // (its save on its way already)
  sayIn(msg, "Saving…");
  let r, j;
  try { r = await api(`profiles/${PROFILE.id}/edits${path}`, opts); j = await r.json().catch(() => ({})); }
  catch (err) { free(); sayIn(msg, noServer(msg), true); return; }
  if (!r.ok) { free(); sayIn(msg, typeof j.detail === "string" ? j.detail : `Couldn't save the edit (${r.status}).`, true); return; }
  if (j?.records) free();   // (else the page again: left busy)
  afterEdit(reopen, j, reopen.from || msg, at);
}
/* key documents (#1135): which records can be one (server/keydocs.py DOC_KINDS: a document, a letter or a report,
   whatever it's filed under), and a mark sent, its reply's records put in place as an edit's are */
const KEYDOC_KINDS = new Set(["document", "letter", "imaging", "study", "procedure", "visit", "contact", "message"]);
const keyDocPath = e => KEYDOC_KINDS.has(e.k) && (e.k === "document" || e.k === "letter" || e.keyDoc || DATA.details[e.id]?.file);
async function keyDocSend(path, opts, msg, e, from = msg) {   // from: the form it's sent from (as sendEdit's reopen.from)
  const free = drawerBusy(from), at = drawerNow();
  if (!free) return;   // (its save on its way already)
  sayIn(msg, "Saving…");
  let r, j;
  try { r = await api(`profiles/${PROFILE.id}/keydocs${path}`, opts); j = await r.json().catch(() => ({})); }
  catch (err) { free(); sayIn(msg, noServer(msg), true); return; }
  if (!r.ok) { free(); sayIn(msg, typeof j.detail === "string" ? j.detail : `Couldn't save it (${r.status}).`, true); return; }
  if (j?.records) free();   // (else the page again: left marked)
  afterEdit({event: e.id}, j, from, at);
}
function undoButton(x, msg, reopen) {
  const n = batchOf(x);   // made at once to similar entries (#237): undone together
  // what "all" is, in its name and its tip (a title was on no screen, #371); a lone Undo beside its edit says it all
  const all = n > 1 ? `this edit and the ${n - 1} made with it` : null;
  return el("button", {class: "btn small", type: "button", text: n > 1 ? `Undo all ${n}` : "Undo", "data-edit": x.id,
    "aria-label": all && `Undo all ${n}: ${all}`, "data-tip": all && all[0].toUpperCase() + all.slice(1),
    onclick: () => sendEdit("/" + x.id, {method: "DELETE"}, msg, reopen)});
}
/* the entries that look like this one (the same source, kind and title), offered for the same change (#237):
   [the node, {ids(), rule()}]; with `rule`, also "keep doing this for new imports" */
function similarChoice(e, rule) {
  const box = el("div", {class: "similar", "aria-live": "polite"}, el("p", {class: "hint", text: "Looking for similar entries…"}));
  const got = {ids: () => [], rule: () => false};
  api(`profiles/${PROFILE.id}/edits/similar?event=${e.id}`).then(r => r.ok ? r.json() : null).then(j => {
    if (!j) { box.replaceChildren(); return; }
    const from = j.label ? ` from ${j.label}` : "", kids = [];
    if (j.items.length) {
      const checks = j.items.map(x => el("input", {type: "checkbox", value: x.id, "aria-label": `${fmtDT(x.t)} · ${x.title}`}));
      const all = el("input", {type: "checkbox", "data-similar": "all"});
      // renaming a document: none chosen, as papers of one title ("Scanned pages") are each their own; else all of them
      [all, ...checks].forEach(c => c.checked = rule || !e.doc || e.k === "visit");
      all.onchange = () => checks.forEach(c => c.checked = all.checked);
      checks.forEach(c => c.onchange = () => { all.checked = checks.every(x => x.checked); all.indeterminate = !all.checked && checks.some(x => x.checked); });
      const n = j.items.length;
      kids.push(el("label", {class: "check"}, all, el("span", {text: `Also the ${n} other ${n === 1 ? "entry" : "entries"} titled ${quoted(e.title)}${from}`})),
        el("details", {}, el("summary", {text: `See ${n === 1 ? "it" : "them"}`}),
          el("ul", {class: "similar-list"}, ...j.items.map((x, i) => el("li", {}, el("label", {class: "check"}, checks[i], el("span", {text: fmtDT(x.t)})))))));
      got.ids = () => checks.filter(c => c.checked).map(c => +c.value);
    }
    if (rule) {
      const r = el("input", {type: "checkbox", "data-similar": "rule"});
      kids.push(el("label", {class: "check"}, r, el("span", {text: `Keep doing this for new imports${from}`})));
      got.rule = () => r.checked;
    }
    box.replaceChildren(...kids);
  }).catch(() => box.replaceChildren());
  return [box, got];
}
/* (needs-a-look 3, #1671) the open record's Merge with… ({id, run(other)}, editPanel's), for Waiting for you's
   Merge… (openMergeWith); null while the drawer shows a record that can't be corrected */
let drawerMergeWith = null;
/* the open record's corrections: the ⋯ menu's (drawerMenu), a form opened from it at the top of the body, then what
   was corrected (with Undo) and what's being saved; null when there's nothing to show and it can't be corrected */
/* a time as shown here, for a box of a date and time: one with a UTC offset reads as its list says, not as written */
const shownAt = ts => isFinite(ts) ? zdate(ts).w.toISOString().slice(0, 16) : "";
function editPanel(e) {
  drawerMergeWith = null;
  const box = el("div", {class: "edits"}), msg = el("p", {class: "hint edit-msg", role: "status"});
  const mine = editsOf(e);
  if (mine.length) box.append(el("div", {class: "edited"}, el("b", {text: "Edited"}),
    ...mine.map(x => el("div", {class: "edit-line"}, el("span", {text: describeEdit(x) + (x.by ? ` · by ${x.by}` : "")}),
      canEdit() ? undoButton(x, msg, {event: e.id}) : null))));
  // a key document (#1135): its kind and where it's kept, with Unmark for those who can change the records
  const keyPath = keyDocPath(e);
  if (e.keyDoc) box.append(el("div", {class: "edited", id: "dKeyDoc"}, el("b", {text: "Key document"}),
    el("div", {class: "edit-line"}, el("span", {text: KEYDOC[e.keyDoc.kind] + (e.keyDoc.kept ? ` · kept at ${e.keyDoc.kept}` : "")}),
      canEdit() ? el("button", {class: "btn small", type: "button", text: "Unmark", "aria-label": "Unmark as a key document",
        onclick: () => keyDocSend(`/${e.id}`, {method: "DELETE"}, msg, e)}) : null)));
  if (!canEdit()) return mine.length || e.keyDoc ? box : null;
  if (e.synthetic) {   // split-out lab/labitem created by result_day: undo its edits here, no event-level edits
    const allCount = (DATA.edits || []).length + (DATA.same || []).length;
    drawerMenu(allCount ? [{text: `All edits (${allCount})`, run: openEdits}] : []);
    box.append(msg);
    return box;
  }
  const forms = el("div", {class: "edit-form"});
  // (from: the form it's sent from, busy until answered and forgotten once saved: drawer.js drawerBusy, drawerSaved)
  const post = (body, reopen = {event: e.id}) => sendEdit("", {method: "POST", body: JSON.stringify({event: e.id, ...body})}, msg, {...reopen, from: forms});
  const form = (label, input, onsave, ...extra) => {
    forms.replaceChildren(el("label", {}, el("span", {text: label}), input), ...extra,
      el("div", {}, el("button", {class: "btn primary", type: "button", text: "Save", onclick: onsave}),
        el("button", {class: "btn", type: "button", text: "Cancel", onclick: () => { forms.replaceChildren(); $("#dmoreBtn").focus(); }})));
    $("#dbody").scrollTop = 0; input.focus();
  };
  // only a kind it can be one with (#1023, server/edits.py mergeable): a lab draw's or a lab result's own kind alone,
  // the 50 nearest. pre (needs-a-look 3): the record Waiting for you asked about, chosen, first, then the 49 nearest
  // (review M1: found among them all, not only the 50 nearest, which a crowded minute fills); not among them now
  // (merged, hidden or its import undone since), no form at all, so Save can't fold in a record nobody asked about.
  // Chosen before the form is drawn: as drawn, not a change (the drawer's guard asks only once it's changed)
  const mergeWith = pre => {
    const lab = k => k === "lab" || k === "labitem", fits = x => lab(x.k) || lab(e.k) ? x.k === e.k : true;
    const all = DATA.events.filter(x => x.id !== e.id && !x.synthetic && !WATCH_KINDS.has(x.k) && fits(x) && Math.abs(x.ts - e.ts) <= 7 * DAY)
      .sort((a, b) => Math.abs(a.ts - e.ts) - Math.abs(b.ts - e.ts));
    const asked = pre != null ? all.find(x => x.id === pre) : null;
    if (pre != null && !asked) { sayIn(msg, "The other record isn't in these records now, so nothing is chosen to merge."); return; }
    const near = asked ? [asked, ...all.filter(x => x !== asked).slice(0, 49)] : all.slice(0, 50);
    if (!near.length) { sayIn(msg, `No other ${lab(e.k) ? KIND_LABEL[e.k].toLowerCase() : "event"} within a week of this one to merge with.`); return; }
    const sel = el("select", {"aria-label": "Event to merge into this one"},
      ...near.map(x => el("option", {value: x.id, text: `${fmtDT(x.ts)} · ${KIND_LABEL[x.k] || x.k} · ${x.title}`})));
    if (pre != null) sel.value = String(pre);
    form("Fold this event into the open one (it keeps its own title and date)", sel, () => post({action: "merge", other: +sel.value}));
  };
  drawerMergeWith = {id: e.id, run: mergeWith};
  // a lab draw's or report's Hide says its results stay in Labs (#950: on no lab day, server/edits.py)
  const draw = e.k === "lab" ? "this lab draw and its reports out of the Timeline" : e.k === "labitem" ? "this report out of its lab draw" : null;
  drawerMenu([
    keyPath ? {text: e.keyDoc ? "Change key document…" : "Mark as a key document…", run: () => {   // #1135
      const sel = el("select", {id: "keyDocKind", "aria-label": "Kind of key document"}, ...Object.entries(KEYDOC).map(([v, t]) => el("option", {value: v, text: t})));
      if (e.keyDoc) sel.value = e.keyDoc.kind;
      const kept = el("input", {type: "text", id: "keyDocKept", maxlength: 200, value: e.keyDoc?.kept || "", placeholder: "Original in the hall desk; copy with Dr Lee"});
      form("Kind of key document", sel, () => keyDocSend("", {method: "PUT", body: JSON.stringify({event: e.id, kind: sel.value, kept: kept.value})}, msg, e, forms),
        el("label", {}, el("span", {text: "Kept at (optional)"}), kept));
    }} : null,
    {text: draw ? "Hide (results stay in Labs)" : "Hide", run: () => post({action: "hide"}, {edits: true}),
      tip: draw ? `Leave ${draw}; its results stay in Labs, its charts, share links and the visit summary` : "Leave this event out of the records"},
    {text: "Rename", run: () => {
      const i = el("input", {type: "text", maxlength: 300, "aria-label": "New title"}); i.value = e.title;
      const [box, got] = similarChoice(e, false);
      form("New title", i, () => post({action: "rename", title: i.value, ...(got.ids().length ? {also: got.ids()} : {})}), box);
    }},
    MOVABLE.includes(e.k) ? {text: "Change category", run: () => {
      const sel = el("select", {"aria-label": "Category"}, ...MOVABLE.filter(k => k !== e.k).map(k => el("option", {value: k, text: KIND_LABEL[k] || k})));
      const [box, got] = similarChoice(e, true);
      form(`Move this ${(KIND_LABEL[e.k] || "entry").toLowerCase()} to`, sel, () => {
        const also = got.ids(), rule = got.rule();
        post({action: "kind", k: sel.value, ...(also.length ? {also} : {}), ...(rule ? {rule} : {})});
      }, box);
    }} : null,
    {text: "Fix date", run: () => {
      const i = el("input", {type: "datetime-local", "aria-label": "New date and time"}); i.value = shownAt(e.ts);
      form(draw ? "New date and time (its results in Labs move with it)" : "Starts", i, () => post({action: "date", t: i.value}));
    }},
    e.k === "stay" ? {text: "Not a hospital stay", run: () => post({action: "not_stay"})} : null,
    {text: "Merge with…", run: () => mergeWith()},
    (DATA.edits || []).length + (DATA.same || []).length ? {text: `All edits (${(DATA.edits || []).length + (DATA.same || []).length})`, run: openEdits} : null]);
  box.prepend(forms); box.append(msg);
  return box;
}
/* (needs-a-look 3, #1671) Sources → Waiting for you's Merge… (palette.js SgPalette.openMerge, on the records page):
   record e open in the drawer (once its details are in, details.js), its Merge with… open with the record whose id is
   other chosen, focus on that choice (form()); the person saves it, or not */
async function openMergeWith(e, other) {
  if (drawerHeld(openMergeWith, arguments)) return;   // words not saved in the drawer: asked first (drawer.js)
  await openEvent(e);
  if (state.selEv === e.id && drawer.classList.contains("open") && drawerMergeWith?.id === e.id) drawerMergeWith.run(other);
}
/* every edit to these records, including those whose event is gone (its import undone, or changed at the source) */
function openEdits() {
  if (drawerHeld(openEdits, arguments)) return;   // words not saved in the drawer: asked first (drawer.js)
  const list = DATA.edits || [], msg = el("p", {class: "hint edit-msg", role: "status"}), links = sameLines(msg);
  state.selEv = null;
  const n = list.length + links.length;
  const body = drawerHead(null, "Edits to these records", n ? `${n} edit${n === 1 ? "" : "s"}, applied every time the records load` : "No edits");
  body.append(el("div", {class: "edits"}, ...list.map(x => {
    const ev = x.found && x.action !== "hide" ? byId.get(x.ids[0]) : null;
    return el("div", {class: "edit-line"},
      el("span", {}, describeEdit(x), x.by ? ` · by ${x.by}` : "", x.found ? null : el("em", {class: "missing", text: " · not found in the current records"})),
      ev ? el("button", {class: "btn small", type: "button", text: "Open", onclick: () => openEvent(ev)}) : null,
      canEdit() ? undoButton(x, msg, {edits: true}) : null);
  }), ...links, msg));
  showDrawer();
  renderTimeline();
}

