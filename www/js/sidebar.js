/* Sanguity · the sidebar of Sources, Sharing and Settings (#266): one component for the three pages, each giving its
   groups in order, {id, title, icon, part, has: [the ids of its parts], why}.
   - The sidebar lists them under their part's label (part: "This person"), each part a list named by it (#991); on a
     phone a row that scrolls sideways, each new part set apart by a line. The group shown is marked, and a group with
     a part changed and not saved yet (data-dirty) marked too.
   - One group is shown at a time. Its title is the page's h1 (#groupTitle) and the browser tab's. A card's own
     title shows only beside another card of the group: alone, it's said, not shown, under the h1 that says it, and
     its Reset to defaults (the button in its .set-hd) shows beside the h1 instead (#409).
   - Its search box shows, from every group, the parts that mention what's typed (in a part with settings, .set,
     only those that do), each with its group's name above, or says that none does, with a button to clear it (#247)
     and one to search everywhere, the command palette opened with the words (palette.js, #403).
   - The address follows the group (sources.html#portals). An address naming a part, or something in one
     (settings.html#sec-units, sources.html#import-12), opens that group and scrolls to it; one naming a label of the
     sidebar's, in lower case (settings.html#you, #991: your menu's Settings), its first group. Addresses that moved to
     another page are moved.js's.

   sideNav(o) with o.id (the sidebar's id, setNav: its search box setFind, its empty state setNone), o.page ("Settings":
   the tab's title says "Settings: Display"; or a function, for a name that changes: "Ben's profile", #1273), o.groups, o.find (the search box's words) and o.none(q) (what a search
   finding nothing says). Optional: o.allowed(g, parts), whether g is listed (every group, else); o.refuse(g), for an
   address naming one that isn't, true to put the group shown in the address instead; o.shown(g, was), after another
   group is shown; o.intro(g, q), after every change (g null while searching for q); o.found(g), the group's state in
   a sentence (#1311: "Two-factor sign-in is off."), shown under its title, over the line intro() writes: null till it's
   known, else a string or a list of them, where {warn: words} is a warning, in --warn, and {href, text} a link; o.label(g), the line above a part
   a search finds; o.alias {old: group or part id}; o.later [[pattern, group id]], for parts drawn later; o.watch,
   elements whose children arriving redraw it, as hidden, data-dirty or data-role changing anywhere in main does; a
   group with rest: true holds their children no other group names.
   Gives {nav, start(), show(group or id, {push, scrollTo}), follow(), refresh(), again(), hide(none), current(),
   partsOf(g), found()}; sideFound() is the page's found(), for the scripts that load what o.found says, once it changes.

   The group bar (#272), with o.bar = {save(parts, msg, had), discard(parts), profile(), keeps(part)?}: while a part shown has
   changes not saved (data-dirty, the number of them), one bar at the foot of the screen says how many, with Discard
   and Save for them all: "3 changes · Discard · Save". save and discard get the parts shown with changes (had: focus
   was in the bar); save gives back once it's done (or has said in msg what stopped it), each part's data-dirty saying
   what's left; one in a part being drawn again for another profile (inert, settings.js setShow) isn't counted: it's
   left behind, not saved. A part with changes, shown or not, is asked about before the page is left (logOut() too, util-app.js) or
   another profile is picked (profile(): the one shown, to put the picker back on if the answer is to stay; keeps(p):
   true for a part another profile doesn't draw again, Settings' Install's, #991). Plain script; all files share one
   scope. */
"use strict";
let SG_SIDE = null;   // the page's sidebar, for sideFound()
/* the group shown's sentence (o.found) said again: a script calls it once what it says has changed (a link revoked, a
   backup made), so it's right without a reload */
function sideFound() { SG_SIDE?.found(); }
function sideNav(o) {
  const main = $("main.sets"), G = o.groups, pre = o.id.replace(/Nav$/, ""), pools = o.watch || [];
  const named = id => G.some(g => g.has.includes(id));
  const partsOf = g => g.rest ? pools.flatMap(p => [...p.children].filter(c => !named(c.id)))
    : g.has.map(id => document.getElementById(id)).filter(Boolean);
  const listed = () => G.filter(g => !o.allowed || o.allowed(g, partsOf(g)));
  const page = () => typeof o.page === "function" ? o.page() : o.page;
  const byId = id => { const k = (o.alias || {})[id] || id; return G.find(g => g.id === k) || G.find(g => g.part?.toLowerCase() === k); };
  function groupOf(n) {
    for (; n && n !== main; n = n.parentElement) {
      const g = n.id && (G.find(x => x.has.includes(n.id)) || (pools.includes(n.parentElement) && G.find(x => x.rest)));
      if (g) return g;
    }
    return null;
  }
  const search = el("input", {type: "search", id: pre + "Find", placeholder: o.find, "aria-label": o.find, autocomplete: "off"});
  const list = el("ul", {class: "set-nav-list"});
  // the search box under a magnifier, a quiet field beside the app's sidebar, whose Search is the one in sight (#1274)
  const nav = el("nav", {class: "set-nav", id: o.id, "aria-label": page() + " sections"}, el("span", {class: "search-box set-find"}, icon("search"), search), list);
  const none = el("div", {id: pre + "None", hidden: ""});
  const lone = el("button", {class: "btn small", type: "button", id: pre + "Reset", hidden: ""});   // a lone card's Reset, beside the h1
  // the group's state, a sentence under the h1 (#1311): not a live region, so it's read once with the header, not at each
  // load or change (the change's own words say what it did)
  const state = el("p", {class: "set-found", id: pre + "Found", hidden: ""});
  let current = null, chosen = false, pending = false, drawn = null, shown = [], loneInfo = null, fromTop = false;
  let acted = false;   // a click, key, wheel or touch since the address was last followed: again() leaves the view where it is
  const dirtyIn = ps => ps.filter(p => p.hasAttribute("data-dirty") && !p.closest("[inert]"));
  const bar = o.bar ? groupBar() : null;

  /* the links, drawn again only when the groups listed change (another page's script may add to a link). A part's
     groups are a list of their own named by the part (#991: "Install, list, 8 items"), its name over it said as the
     list's name, so not twice; a group with no part is an item of the sidebar's own list */
  function draw() {
    const gs = listed(), key = gs.map(g => g.id).join();
    if (key === drawn) return gs;
    drawn = key;
    let part = gs[0]?.part, sub = null;
    list.replaceChildren(...gs.flatMap((g, i) => {
      const fresh = !i || g.part !== part, cls = fresh && i ? "set-nav-new" : null;
      part = g.part;
      const item = el("li", {}, el("a", {href: "#" + g.id, "data-group": g.id,
        onclick: ev => { ev.preventDefault(); show(g, {push: true, by: true}); }}, icon(g.icon), g.title));
      if (!g.part) { sub = null; if (cls) item.className = cls; return [item]; }
      if (!fresh) { sub.append(item); return []; }
      const id = `${o.id}-p${i}`;
      sub = el("ul", {"aria-labelledby": id}, item);
      return [el("li", {class: ["set-nav-grp", cls].filter(Boolean).join(" ")}, el("span", {class: "set-nav-part", id, "aria-hidden": "true", text: g.part}), sub)];
    }));
    return gs;
  }
  const clear = () => { search.value = ""; apply(); search.focus(); };
  // a part's words outside its .set rows: what's shown, and its ⓘ's words (hidden until opened)
  const ownWords = n => [...n.childNodes].map(c => c.nodeType === 3 ? c.data : c.nodeType === 1 && !c.matches(".set, .set-in") && (!c.hidden || c.matches(".about-words")) ? " " + ownWords(c) : "").join("");
  // (#1593, WCAG 4.1.3) while searching, how many parts match, said 600 ms after the last key and only when it changed
  let counted = null, countWait = null;
  function sayCount(n, typed) {
    clearTimeout(countWait);
    if (!n) { counted = null; return; }   // (none: said by the empty state, below)
    if (counted === n + typed) return;
    countWait = setTimeout(() => { counted = n + typed; announce(`${n} ${n === 1 ? "part matches" : "parts match"} “${typed}”`); }, 600);
  }
  function apply() {
    const typed = search.value.trim(), q = typed.toLowerCase(), gs = listed();
    for (const line of main.querySelectorAll(".set-in")) line.remove();   // (put back below while searching)
    const on = new Set(), all = new Set();   // a part may be in more than one group (Sources' view-only note)
    for (const g of G) {
      const parts = partsOf(g);
      for (const p of parts) {
        all.add(p);
        if (!q) { if (g === current) on.add(p); continue; }
        if (!gs.includes(g) || p.hidden || on.has(p)) continue;
        // searching: every group, each part with only the settings that mention it
        const sets = p.querySelectorAll(".set");
        let hit = false;
        for (const s of sets) { const h = s.textContent.toLowerCase().includes(q); s.classList.toggle("set-off", !h); hit ||= h; }
        if (!sets.length) hit = p.textContent.toLowerCase().includes(q);
        // or its own words outside every .set (its hint, a note such as Backups' about the key, #1173: a card with
        // settings that need a restart has .set rows now) and its ⓘ's (#447: a section's help, behind the ⓘ beside its
        // title, or beside the h1 while it's alone): the part shown, all its settings with it if none of them says it
        else if (!hit && (ownWords(p).toLowerCase().includes(q) || [...(loneInfo && p.contains(loneInfo.sgHome) ? loneInfo.querySelectorAll(".about-words") : [])]
          .some(w => w.textContent.toLowerCase().includes(q)))) {
          hit = true;
          for (const s of sets) s.classList.remove("set-off");
        }
        if (!hit) continue;
        on.add(p);
        for (const d of p.querySelectorAll(".gs-more")) if (!d.open && d.textContent.toLowerCase().includes(q)) d.open = true;   // what's found is in sight
        const label = o.label ? o.label(g) : g.title;   // the group's name, unless the part's own title says it
        if (p.querySelector(":scope > h2, :scope > .set-hd > h2")?.textContent !== label) p.prepend(el("p", {class: "set-in", text: label}));
      }
    }
    // a card's title only beside another of the group's cards; alone, the h1 above says it (said, still, and a place for focus)
    const alone = !q && current && partsOf(current).filter(p => !p.hidden).length === 1;
    for (const p of all) {
      p.classList.toggle("grp-off", !on.has(p));
      if (!q) for (const s of p.querySelectorAll(".set-off")) s.classList.remove("set-off");
      for (const h of p.querySelectorAll(":scope > h2, :scope > .set-hd > h2")) h.classList.toggle("vh", alone && on.has(p));
    }
    const r = alone ? partsOf(current).find(p => !p.hidden)?.querySelector(":scope > .set-hd > .btn:not([hidden])") : null;
    if (r) { lone.textContent = r.textContent; lone.onclick = () => r.click(); }
    if (lone.hidden !== !r) lone.hidden = !r;
    // and its ⓘ (#280, util.js), moved beside the h1, and back beside its own title once that shows
    const part = alone ? partsOf(current).find(p => !p.hidden) : null;
    const info = part && (loneInfo && part.contains(loneInfo.sgHome) ? loneInfo : part.querySelector(":scope > .set-hd > .info"));
    if (loneInfo && loneInfo !== info) {   // back to its title; or gone, where its card was drawn again without it (#487's phone run)
      const h = loneInfo.sgHome.isConnected && loneInfo.sgHome.querySelector(":scope > h2");
      if (h) h.after(loneInfo); else loneInfo.remove();
      loneInfo = null;
    }
    if (info && info !== loneInfo) { info.sgHome = info.parentElement; $("#groupTitle").after(info); loneInfo = info; }
    shown = [...on];
    if (bar) bar.draw();
    const found = !!q && on.size > 0;
    sayCount(found ? on.size : 0, typed);
    for (const a of list.querySelectorAll("a")) {
      const g = byId(a.dataset.group), dirty = dirtyIn(partsOf(g)).length > 0, mark = a.querySelector(".set-nav-dirty");
      a.setAttribute("aria-current", !q && g === current ? "page" : "false");
      if (dirty && !mark) a.append(el("span", {class: "set-nav-dirty", "data-tip": "Changes not saved"}, el("span", {class: "vh", text: ", changes not saved"})));
      else if (!dirty && mark) mark.remove();
    }
    main.dataset.group = q ? "" : current?.id || "";
    $("#groupTitle").textContent = q ? o.find : current?.title || page();
    viewTitle(q || !current ? page() : `${page()}: ${current.title}`);   // the browser tab's title (#209)
    nav.setAttribute("aria-label", page() + " sections");   // and the sidebar's name, again: the profile's is known only once it's read (#1273)
    const nothing = !!q && !found;
    if (nothing) {
      const what = o.none(typed);
      if (none.hidden) announce(what);   // as it starts matching nothing, not at every letter after
      // and offers to search everywhere (#403): the command palette, with the words typed here, may find it on another page
      const b = (text, onclick, cls = "") => el("button", {class: "btn large empty-next " + cls, type: "button", text, onclick});
      const e = emptyState(what);
      e.append(el("div", {class: "empty-acts"},
        typeof SgPalette !== "undefined" && document.getElementById("barSearch") ? b(`Search everywhere for “${typed}”`, () => SgPalette.open(typed), "primary") : null,
        b("Clear the search", clear)));
      none.replaceChildren(e);
    }
    if (none.hidden === nothing) none.hidden = !nothing;   // only a real change (Settings watches hidden)
    if (o.intro) o.intro(q ? null : current, typed);
    sayState();
  }
  /* the group shown's sentence (o.found), none while searching; drawn again only when its words change */
  function sayState() {
    const says = !search.value.trim() && current && o.found ? o.found(current) : null;
    const parts = says == null ? [] : [].concat(says).filter(Boolean);
    const key = JSON.stringify(parts);
    if (state.dataset.says === key) return;
    state.dataset.says = key;
    state.replaceChildren(...parts.flatMap((w, i) => [i ? " " : "",
      typeof w === "string" ? w : w.href ? el("a", {href: w.href, text: w.text})   // a link (All sources' "2 things are waiting for you.")
        : el("span", {class: "set-found-warn"}, icon("triangle-alert"), w.warn)]));
    state.hidden = !parts.length;
  }
  function show(g, {push = false, scrollTo = null, by = false} = {}) {
    if (typeof g === "string") g = byId(g);
    const gs = draw();
    if (!g || !gs.includes(g)) {
      if (g && o.refuse && o.refuse(g)) push = true;
      g = gs[0];
    }
    if (!g) return;
    const was = current;
    current = g;
    if (by || push) chosen = true;
    search.value = "";
    apply();
    if (push && location.hash.slice(1) !== g.id) history.replaceState(null, "", "#" + g.id);
    if (push && (by || g !== was)) announce(`${page()}: ${g.title}`);   // a sidebar link says nothing of the group it shows (#209)
    // on a phone the sidebar is a row that scrolls sideways: the group shown stays in sight
    const a = list.querySelector(`a[data-group="${g.id}"]`), at = a && a.getBoundingClientRect(), box = list.getBoundingClientRect();
    if (at && (at.left < box.left || at.right > box.right)) list.scrollLeft += at.left - box.left - 8;
    const fold = scrollTo?.closest(".gs-more");
    if (fold) fold.open = true;
    if (scrollTo && !scrollTo.hidden) scrollTo.scrollIntoView({block: "start"});
    else if (push) window.scrollTo({top: 0});
    if (g !== was && o.shown) o.shown(g, was);
    // an address naming a part's own id (sharing.html#people) put the browser's Tab start in it, past "Skip to
    // content" and the sidebar (#209): the page's start again, once, if nothing has focus yet
    if (!fromTop && location.hash && document.activeElement === document.body) {
      fromTop = true;
      const b = document.body;
      b.tabIndex = -1; b.focus({preventScroll: true}); b.blur(); b.removeAttribute("tabindex");
    }
  }
  /* #portals: a group; #sec-units or #import-12: the group of the part holding it, and it to scroll to */
  function fromHash() {
    const h = hashName();
    if (!h) return {};
    const g = byId(h);
    if (g) return {g};
    const t = document.getElementById((o.alias || {})[h] || h), of = groupOf(t);
    if (of) return {g: of, el: t};
    const later = (o.later || []).find(([re]) => re.test(h));
    return {g: later ? byId(later[1]) : null, later: true};
  }
  /* the address's group (the one shown, if it names none; else the first) */
  function follow() {
    const r = fromHash();
    pending = !!r.later || !!r.g && !listed().includes(r.g);   // a part or group not there yet: shown once it is (refresh, again)
    show(r.g || current, {scrollTo: r.el, by: !!r.g});
  }
  /* the groups listed again; until someone picks one (or the address names one), the first listed is shown */
  function refresh() {
    const gs = draw();
    if (pending) {
      const r = fromHash();
      if (gs.includes(r.g) && (r.el || !r.later)) { pending = false; show(r.g, {scrollTo: r.el, by: true}); return; }
    }
    if (gs.length && (!chosen || !gs.includes(current)) && current !== gs[0]) show(gs[0]);
    else apply();
  }
  /* the bar: how many changes the parts shown have, Discard and Save */
  function groupBar() {
    const n = el("span", {class: "sg-bar-n"}), msg = el("span", {class: "msg"});
    const drop = el("button", {class: "btn", type: "button", text: "Discard"});
    const save = el("button", {class: "btn primary", type: "button", text: "Save"});
    // at the screen's foot, in one layer with the toasts (util.js sgFoot, #544): measured again as it shows or goes
    const box = el("div", {class: "sg-bar sg-bar-foot", id: pre + "Bar", role: "region", "aria-label": "Changes not saved", hidden: ""},
      el("span", {class: "sg-bar-what"}, n, msg), el("span", {class: "sg-bar-acts"}, drop, save));
    let busy = false;
    const draw = () => {
      const c = dirtyIn(shown).reduce((a, p) => a + (+p.dataset.dirty || 1), 0);
      n.textContent = `${c} change${c === 1 ? "" : "s"}`;
      if (!c && !busy) sayIn(msg, "");
      box.hidden = !c && !busy;
      sgFoot();
      save.disabled = drop.disabled = busy || !c;
    };
    save.onclick = async () => {
      const ps = dirtyIn(shown);
      if (!ps.length || busy) return;
      // the save's own focus, the bar's or a part's (#1077: Enter in a field saves by Save's click(), #991; a fresh check
      // asked on the way, its box gone, left focus on the page). Taken before Save is disabled, which takes it away
      const from = document.activeElement, mine = ps.find(p => p.contains(from)), had = box.contains(from) || !!mine;
      busy = true; draw(); sayIn(msg, "Saving…");
      try { await o.bar.save(ps, msg, had); }
      catch (e) { sayIn(msg, e.message, true); }
      finally {
        busy = false; if (msg.textContent === "Saving…") sayIn(msg, ""); draw();
        // not all saved: focus back where it was, the field or Save, to put it right and save again (all saved: the
        // page put it on a heading); the field drawn again, on its part's heading
        if (had && (!document.activeElement || document.activeElement === document.body))
          (mine ? (from.isConnected ? from : mine.querySelector("h2, h3")) : box.hidden ? null : save)?.focus({preventScroll: true});
      }
    };
    drop.onclick = () => { const ps = dirtyIn(shown); sayIn(msg, ""); if (ps.length) o.bar.discard(ps); };
    // leaving the page, or picking another profile, with changes not saved: asked first
    const all = () => dirtyIn(G.flatMap(partsOf));
    addEventListener("beforeunload", ev => { if (!sgLeaving && all().length) { ev.preventDefault(); ev.returnValue = ""; } });
    let switching = false;
    document.addEventListener("change", async ev => {   // before the page's own listeners: said no, the profile stays
      const pick = ev.target, was = o.bar.profile && o.bar.profile();
      if (pick.id !== "profile" || switching || was == null) return;
      const names = [...new Set(all().filter(p => !o.bar.keeps?.(p)).map(p => groupOf(p)?.title).filter(Boolean))];
      if (!names.length) return;
      const wanted = pick.value;
      ev.stopImmediatePropagation();
      pick.value = was;
      const list = names.map((t, i) => (i === 0 ? "" : i === names.length - 1 ? " and " : ", ") + `“${t}”`).join("");
      if (!await ask({title: "Switch profile and lose your changes?", message: `Your changes in ${list} aren't saved.`,
                      action: "Switch and lose changes", cancel: "Stay here", danger: true})) return;
      pick.value = wanted;
      switching = true;
      try { pick.dispatchEvent(new Event("change", {bubbles: true})); } finally { switching = false; }
    }, true);
    return {box, draw};
  }
  function start() {
    const demo = document.getElementById("demoBanner");   // (demo mode) the banner stays first in <main>, whichever script gets there first
    if (demo) demo.after(nav); else main.prepend(nav);
    if (bar) main.append(bar.box);
    main.classList.add("with-nav");
    ($("#intro") || nav).after(none);
    $("#groupTitle")?.after(lone);
    $("#introHint")?.before(state);   // above whose settings these are
    // a card's title hidden as the group's only one (alone, above) passes focus given it to the h1 that says it (#1077:
    // a save, or a reset, put it on a 1 px heading, with no ring to see)
    main.addEventListener("focusin", ev => { if (ev.target.matches("h2.vh") && $("#groupTitle")) { const h = $("#groupTitle"); h.tabIndex = -1; h.focus({preventScroll: true}); } });
    search.addEventListener("input", apply);
    aboutWire.after = refresh;   // a card's ⓘ made once it's drawn (util.js): moved beside the h1 if the card's alone
    // Back to the address with no # (#1384: the page kept the group it showed, Sources' Type records in): the first group
    addEventListener("hashchange", () => { acted = false; const r = fromHash(); if (r.g) show(r.g, {scrollTo: r.el, push: !r.el, by: true}); else if (!location.hash.slice(1)) show(null, {by: true}); });
    for (const p of pools) new MutationObserver(refresh).observe(p, {childList: true});
    for (const t of ["pointerdown", "keydown", "wheel", "touchstart"]) addEventListener(t, () => { acted = true; }, {capture: true, passive: true});
    // a part shown, hidden or changed: only a real change (a hidden set again to what it was is a record too)
    new MutationObserver(rs => { if (rs.some(r => r.oldValue !== r.target.getAttribute(r.attributeName))) refresh(); })
      .observe(main, {attributes: true, attributeOldValue: true, subtree: true, attributeFilter: ["hidden", "data-dirty", "data-role", "inert"]});
    follow();
  }
  return SG_SIDE = {nav, start, show, follow, refresh, partsOf, found: sayState, current: () => current,
    // once the parts have their content; a group not listed yet (Settings' Install, drawn before the rest is: #991)
    // stays the one to show once it is. Scrolled to the address's part only while the person hasn't acted yet (#502: on
    // a slow server, Install's last card drawn took the view from the walk-through's test just pressed to Set up a
    // source's top)
    again: () => { const r = fromHash(); if (r.el && listed().includes(r.g)) { pending = false; show(r.g, {scrollTo: acted ? null : r.el}); } else apply(); },
    // none: no group is shown any more (Sharing's last profile left, #523), so the title is the page's alone; it kept
    // the last group's, put back by each change that redraws the list
    hide(none = false) { nav.hidden = true; main.classList.remove("with-nav"); if (none) { current = null; apply(); } }};
}
