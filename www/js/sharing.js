/* Sanguity · the profile's page (#1166, the owner's decision; the Sharing page before, #168): everything about the
   profile picked at the top, "<name>'s profile" in the profile menu, with the sidebar of groups every account page
   has (sidebar.js, #266), in three parts:
   - About: About this person and Targets (about.js, #267), Insurance cards (insurance.js), the Emergency card
     (emergency.js, #1126), Milestones, and Rename or delete (profile-card.js, #402, owners only);
   - Dashboard and labs: the profile's settings (settings.js's sections, Lab name matches: lab-matches.js);
   - Sharing: People (who has access and as what, sharing with an account, changing roles, leaving), Share links
     (share-links.js), Calendar feed (calendar-feed.js), Visit summary (summary.js), Export everything and the profile's
     Activity (activity.js).
   About's and Dashboard and labs' groups were Settings' This person: over each, as there, whose settings these are
   (This profile: for everyone it's shared with, or shown as they are to someone who can only view it); over
   Sharing's, what your role lets you do. New profile is the profile menu's (guide.html?new).

   Someone who can only view a profile sees what they may (who has access, the visit summary, their own calendar
   feed, the profile's settings as they are) and no owner's controls: the groups they can't use aren't in the sidebar,
   and an address naming one says why. The address follows the group (sharing.html#links); an address naming a part of
   one (#calendar, #build, #sec-units) opens that group. The old addresses (account.html#profiles, summary.html,
   settings.html#calendar, and This person's, settings.html#about) send you here. call(), when(), ME and PID are
   settings.js's. */
"use strict";   // $, el and api come from util.js
let shrFill = null;   // the profile, else the page's note: after a profile is deleted (profile-card.js)

// an owner's words over a group that's about something else than who sees the profile
const SHR_OWNS = {emergency: "you and its editors fill in this card, and everyone it's shared with can see it.",
  export: "you and its editors can download everything in it.", activity: "only its owners can see this list."};

(() => {
  let P = null, MEMBERS = [], MEMBERS_OF = null, LINKS_OF = null, PEOPLE_KNOWN = false;   // MEMBERS_OF: the profile MEMBERS are of; LINKS_OF: the profile and role the share links are drawn for
  const sel = $("#profile");

  /* ---------------------------------------------------------------- the sidebar: one group shown at a time */
  const RANK = {viewer: 0, editor: 1, owner: 2};
  const GROUPS = SG_PAGES.sharing.groups;   // groups.js: one list, which the command palette searches too (#273)
  let ready = false;   // the profile's settings drawn the first time: till then no group is listed, so the first is About's
  const roleOk = g => !!P && RANK[P.role] >= RANK[g.needs || "viewer"];
  // a group of the profile's settings once a part of it is drawn (Rename or delete: its card, for owners)
  const allowed = (g, parts) => ready && roleOk(g) && (!g.who || parts.some(p => !p.hidden));
  /* what's said under the group's title: for the profile's settings, whose they are (Settings' before); for the rest,
     what your role lets you do */
  const SAYS = {
    owner: ["You're an owner", n => ` of ${n}: you choose who sees it and how it's shared.`],
    editor: ["You're an editor", n => ` of ${n}: you can change its records and export them. Its owners choose who sees it.`],
    viewer: ["You can view", n => ` ${n}: you can make a visit summary and a calendar feed of your own. Its owners choose who sees it.`],
  };
  const WHO = {profile: ["This profile", ", for everyone it's shared with."],
    view: ["This profile", ": you can view it, so these are shown as they are; its owners and editors change them."]};
  const whoOf = g => g?.who && P ? WHO[P.role === "viewer" ? "view" : "profile"] : null;
  function intro(g, q) {
    if (!P) return;
    const w = whoOf(g), [a, b] = SAYS[P.role], name = (ME.profiles.find(x => x.id === P.id) || P).name;   // (renamed here: its name now)
    $("#introHint").replaceChildren(...q ? [`Matching “${q}”, from every group.`] : w ? [el("strong", {text: w[0]}), w[1]] : [el("strong", {text: a}), P.role === "owner" && SHR_OWNS[g?.id] ? ` of ${name}: ${SHR_OWNS[g.id]}` : b(name)]);
  }
  /* the group's state in a sentence under its title (#1311): People's, who else has access, once they're drawn; Share
     links' (share-links.js) and Calendar feed's (calendar-feed.js) */
  function found(g) {
    if (!P) return null;
    if (g.id === "links") return slFound(P.id);
    if (g.id === "calendar") return calFound(P.id);
    if (g.id !== "people" || MEMBERS_OF !== P.id || !PEOPLE_KNOWN) return null;
    const n = MEMBERS.filter(m => m.user_id !== ME.user.id).length;
    return n ? `Shared with ${n === 1 ? "one other person" : `${n} other people`}.` : "Only you have access to this profile.";
  }
  // the bar's parts: the profile's settings and About this person's (settings.js), the Emergency card (emergency.js), a
  // document rule's form (doc-rules.js, #1402), or the visit summary's #build: the visit prep's typed words, not sent yet
  // (summary.js, #272, #1668)
  const isSet = p => !!p.sgItems || aboutPart(p), isEc = p => p.id === "emergency", isDr = p => p.id === "docrules";
  const isSum = p => !isSet(p) && !isEc(p) && !isDr(p);
  /* an address naming a group this profile's role doesn't give (#links, #profile for an editor or a viewer): the
     first group shown instead, the address naming it, and why said under its title (#419), as a note in the style of
     the line above it, not a save's (#425), until another group is shown */
  let told = null, toldOn = null;
  const said = $("#pageMsg");
  // (the sidebar's ids are Settings', setNav, setBar, setReset: settings.js's and about.js's parts read them)
  // the page's one name, the profile menu's and the sidebar's (nav.js): "Ben's profile", in its h1 and the browser
  // tab's title ("Ben's profile: About"); "Profile" with none (#1166, #1273)
  const pageName = () => P ? `${possessive((ME?.profiles.find(x => x.id === P.id) || P).name)} profile` : "Profile";
  const nav = sideNav({id: "setNav", page: pageName, groups: GROUPS, find: "Find in this profile", none: q => `Nothing in this profile matches “${q}”.`,
    allowed, alias: {profiles: "people"},   // the old Account tab's name (account.html#profiles)
    refuse: g => {
      if (!g.why || !P) return;
      told = g.why; toldOn = GROUPS.find(x => allowed(x, nav.partsOf(x)));   // (the one shown instead: the first listed)
      sayIn(said, el("span", {class: "set-who", text: told}));
      return true;
    },
    shown: g => {
      if (told && g !== toldOn) { if (said.textContent === told) sayIn(said, ""); told = null; }
      if (g.id === "activity") drawActivity(); if (g.id === "emergency") drawEmergency(P);   // fresh each time it's opened (the card: #1126, emergency.js)
      if (g.id === "docrules" && P && !$("#docrules").hasAttribute("data-dirty")) drawDocRules(P);   // fresh tags and rules each time it's opened, never over typed words (#1402)
    },
    label: g => { const w = whoOf(g); return g.title + (w ? " · " + w[0] : ""); },
    intro, found,
    watch: [$("#sections")],   // the profile's sections arrive later (the server's list, settings.js)
    bar: {save: async (parts, msg, had) => {
      const own = parts.filter(isSet);
      if (own.length) await saveParts(own, msg, had);
      if (parts.some(isEc)) await ecSave();
      if (parts.some(isDr)) await drSave();
      if (parts.some(isSum)) await summarySave(msg, had && !own.length);
    },
    discard: parts => { const own = parts.filter(isSet); if (own.length) discardParts(own); if (parts.some(isEc)) ecDiscard(); if (parts.some(isDr)) drDiscard();
      if (parts.some(isSum)) summaryDiscard(); },
    profile: () => P ? String(P.id) : null}});
  let started = false;
  /* the groups this profile's role allows, the one shown kept if it's one of them (the address's, the first time) */
  const showAllowed = () => { if (started) nav.show(nav.current()); else { started = true; nav.start(); } };

  /* ---------------------------------------------------------------- the profile picked, and what you can do with it */
  /* the page's own note: above the groups, or with no profile left, in the card that says so */
  const note = (text, bad) => sayIn($("#intro").hidden ? $("#profMsg") : $("#pageMsg"), text, bad);

  async function refresh(want) {
    ME = await call("me");
    await fill(want);
  }
  function fill(want) {
    const has = ME.profiles.length > 0;
    $("#noProfiles").hidden = has;
    $("#intro").hidden = !has;
    for (const id of ["people", "export", "links", "activity", "emergency"]) $("#" + id).hidden = !has;
    if (!has) {
      P = LINKS_OF = PID = null;
      SgNav.profiles([]);
      for (const id of ["calendar", "summaryIntro", "build", "preview", "sumTicked", "about", "targets", "insurance", "labmatches", "doctags", "docrules", "profileCard"]) $("#" + id).hidden = true;
      $("#sections").replaceChildren();   // (the profile's settings: none to show)
      if (started) nav.hide(true);   // no group to show (#402: New profile was one), nor in the title (#523)
      // #523: and the address names no profile (the last one left, it kept ?profile=1)
      const q = new URLSearchParams(location.search);
      if (q.has("profile")) {
        q.delete("profile");
        try { history.replaceState(history.state, "", location.pathname + (q.size ? "?" + q : "") + location.hash); } catch (e) {}
      }
      return;
    }
    // the top bar's picker (nav.js, #170): want, else the address's or this browser's; none when the address names a
    // profile that isn't yours (app test a3: nav.js says so, and nothing of another is drawn)
    if (SgNav.profiles(ME.profiles, want) == null) { P = PID = null; if (started) nav.hide(true); return; }
    return pick();   // refresh waits for it: what's asked next about a role reads the people it draws (#249)
  }
  async function pick() {
    const p = P = ME.profiles.find(x => x.id === +sel.value);
    // People and the Emergency card, the last profile's, can't be used till this one's are drawn (settings.js setShow)
    busyPart($("#people"), true); busyPart($("#emergency"), true); ecLeave(p);
    for (const g of GROUPS) if (g.needs && !g.who) for (const id of g.has) $("#" + id).hidden = !roleOk(g);   // (the settings' parts: their scripts')
    // the profile's settings first (settings.js), so the first group listed is About's from the start
    const drawn = setShow(p);
    $("#exportLink").href = `api/profiles/${p.id}/export`;
    exportCycle(p);   // #183
    // the share links panel drawn again only for another profile or role (#527: a People change's redraw lost a made
    // link's only copy, and a half-filled New share link)
    if (LINKS_OF !== p.id + p.role) {
      LINKS_OF = p.id + p.role;
      $("#linksBody").replaceChildren(...p.role === "owner" ? [shareLinksPanel(p, {open: true})] : []);   // share-links.js
    } else $("#linksBody").firstChild?.reload();   // its list: a link stops when its maker is no longer an owner
    sayIn($("#peopleMsg"), "");
    MEMBERS_OF = null;
    $("#actBody").replaceChildren();
    await drawn;
    if (P !== p) return;   // another profile was picked meanwhile
    ready = true;
    showAllowed();
    let got = null;
    try { got = await call(`profiles/${p.id}/members`); }
    catch (e) { sayIn($("#peopleMsg"), e.message, true); }
    if (P !== p) return;   // another profile was picked meanwhile
    MEMBERS = got || []; MEMBERS_OF = p.id; PEOPLE_KNOWN = !!got;   // (not loaded: no sentence that says no one has access)
    drawPeople(p);
    sideFound();
    busyPart($("#people"), false);
    $("#people").dataset.profile = p.id;   // whose people are drawn (the browser check waits for it)
    if (nav.current()?.id === "activity") drawActivity();
    // the Emergency card: drawn for this profile now if its group is shown (emergency.js: busy till then), else when it's opened
    if (nav.current()?.id === "emergency") drawEmergency(p); else busyPart($("#emergency"), false);
  }
  /* the profile's activity (owners), drawn when its group is shown, once its people are known (for the filter) */
  function drawActivity() {
    if (!P || P.role !== "owner" || MEMBERS_OF !== P.id) return;
    $("#actBody").replaceChildren(activityPanel(`profiles/${P.id}/activity`, MEMBERS, {open: true, cs: sgConnected(ME)}));   // activity.js
  }
  sel.addEventListener("change", () => { sayIn($("#pageMsg"), ""); pick(); });

  /* ---------------------------------------------------------------- People: who has access and as what */
  const ROLES = ["owner", "editor", "viewer"];
  function roleSelect(value, onchange, label = "Role", id = null) {   // id: for focus to come back to once drawn again (#409)
    const s = el("select", {"aria-label": label, onchange, id}, ...ROLES.map(r => el("option", {value: r, text: r})));
    s.value = value; return s;
  }
  /* a role change that's hard to take back is asked first (#249): giving someone owner, taking it away, or changing
     your own (only an owner can, so it's a step down, and only another owner can undo it). Another person's
     editor/viewer change isn't: either of you can change it back (otherwise: what's asked then, if anything). m may be
     someone not yet shared with ({username}). Resolves true to go ahead. Owner is a grant as serious as Admin's
     Make admin, so its question starts on Cancel too (#314). */
  const an = r => (r === "owner" || r === "editor" ? "an " : "a ") + r;
  // #929: the phone upload secret someone made goes when they can no longer change the profile (watch_keys.end_lost)
  const secretGoes = (m, they = "they") => m.phone_secret ? ` The phone upload secret ${they} made stops working too, so a phone ` +
    "set up with it can't upload: someone who can change the profile makes a new one under Sources → Phone and watch." : "";
  function sureOfRole(p, m, to, otherwise = null) {
    if (m.user_id === ME.user.id) {
      // the last owner whose account is enabled, as the server counts them (dbm.active_owners, #314): it says why not
      if (!MEMBERS.some(x => x.role === "owner" && x.user_id !== m.user_id && !x.disabled)) return otherwise ? otherwise() : true;
      return ask({title: `Make yourself ${an(to)} of ${p.name}?`, action: "Change my role", danger: true, message: [
        to === "viewer" ? `You'll only be able to view ${p.name}: no longer change or export its records, see or change its ` +
                          "cycle tracking, share it, change who has access, make share links, see its activity, or rename or delete it." + secretGoes(m, "you")
          : `You'll no longer be able to share ${p.name}, change who has access, make share links, see its activity, turn cycle ` +
            "tracking on or off or delete what it kept, or rename or delete it. You can still change its records and export them.",
        "Only another owner can make you an owner again."]});
    }
    if (to === "owner") return ask({title: `Make ${m.username} an owner of ${p.name}?`, action: "Make owner", danger: true, message:
      `Owners choose who sees ${p.name}: ${m.username} could share it, change anyone's role (yours too), rename it and delete it.`});
    if (m.role === "owner") return ask({title: `Make ${m.username} ${an(to)} of ${p.name}?`, action: "Change role", message:
      `${m.username} will no longer be able to share it, change who has access, or rename or delete it.` + (to === "viewer" ? secretGoes(m) : "")});
    if (to === "viewer" && m.phone_secret) return ask({title: `Make ${m.username} a viewer of ${p.name}?`, action: "Change role",
      message: `${m.username} will only be able to view it.` + secretGoes(m)});
    return otherwise ? otherwise() : true;
  }
  async function leave(p) {
    try { await call(`profiles/${p.id}/members/${ME.user.id}`, "DELETE"); await refresh(null); note(`You no longer have access to ${p.name}.`); }
    catch (e) { sayIn($("#peopleMsg"), e.message, true); $("#peopleMsg").scrollIntoView({block: "nearest"}); return; }
    // its Leave went with it (#498): focus on the page's heading, the next profile's now, or on "no profile" without one
    const h = $("#intro").hidden ? $("#noProfiles h1") : $("#groupTitle");
    h.tabIndex = -1;
    h.focus({preventScroll: true});
    h.scrollIntoView({block: "nearest"});
  }
  function drawPeople(p) {
    // (another profile shown since: what's answered for this one is said in a toast with its name, #367)
    const msg = $("#peopleMsg"), fail = e => P?.id !== p.id ? toast(`${p.name}: ${e.message}`) : sayIn(msg, e.message, true);
    const owner = p.role === "owner", me = ME.user.id;
    // a role changed: yours too, perhaps; focus back where it was, on what's drawn in its place (#409); where that went
    // with it (#493: Remove, Share), lost() puts it somewhere in sight; said(): what's said then. Another profile shown
    // since, it isn't drawn again (that would show this one): said in a toast with its name. -> whether it's drawn
    const again = async (lost = null, said = "") => {
      if (P?.id !== p.id) { if (said) toast(`${p.name}: ${said}`); return false; }
      const had = document.activeElement?.id;
      await refresh(p.id);
      const back = had && document.getElementById(had);
      if (back) back.focus({preventScroll: true});
      else if (lost && P?.id === p.id) lost();
      if (said) sayIn($("#peopleMsg"), said);
      return true;
    };
    const rows = () => [...$("#memberList tbody").rows];
    $("#memberList").replaceChildren(el("table", {class: "tbl shr-members"},
      el("thead", {}, el("tr", {}, ...["Person", "Role", ""].map(thOf))),
      el("tbody", {}, ...MEMBERS.map(m => el("tr", {},
        el("td", {}, m.username, m.user_id === me ? el("span", {class: "muted", text: " (you)"}) : null,
          m.disabled ? el("span", {class: "muted", text: " (account disabled)"}) : null),   // owners are told (#314)
        el("td", {}, owner ? roleSelect(m.role, async ev => {
          const to = ev.target.value, from = m.role;
          if (!await sureOfRole(p, m, to)) { ev.target.value = from; return; }
          let here;
          try { await call(`profiles/${p.id}/members`, "PUT", {username: m.username, role: to}); here = await again(); }
          catch (e) { ev.target.value = from; fail(e); return; }
          // at once (#272); what wasn't asked first (another's editor or viewer) has an Undo, if it's still as set
          const said = `${m.username} is now ${an(to)}.`;
          if (here) sayIn($("#peopleMsg"), said, false, {say: false});
          toast((here ? "" : `${p.name}: `) + said, m.user_id === me || to === "owner" || from === "owner" ? {} : {action: "Undo", onAction: async () => {
            const now = (await call(`profiles/${p.id}/members`)).find(x => x.user_id === m.user_id);
            const back = now && now.role === to;
            if (back) await call(`profiles/${p.id}/members`, "PUT", {username: m.username, role: from});
            const text = back ? `Undone: ${m.username} is ${an(from)} again.` : `${possessive(m.username)} role was changed since, so it's left as it is.`;
            if (P?.id !== p.id) { toast(`${p.name}: ${text}`); return; }   // another profile shown now (#367)
            await again();
            sayIn($("#peopleMsg"), text);
          }}); }, `${possessive(m.username)} role`, `role-${m.user_id}`) : m.role),
        el("td", {class: "acts"}, m.user_id === me ? el("button", {class: "btn small", type: "button", text: "Leave",
          onclick: async () => {
            // its only owner, as the server counts them (sureOfRole): why not, at once and in sight, not asked and then
            // refused (#535)
            if (owner && !MEMBERS.some(x => x.role === "owner" && x.user_id !== me && !x.disabled)) {
              sayIn(msg, `You're the only owner of ${p.name}, so you can't leave it: make someone else an owner first.`, true);
              msg.scrollIntoView({block: "nearest"});
              return;
            }
            if (!await ask({title: `Leave ${p.name}?`, message: "You'll stop having access to its records." + secretGoes(m, "you") + (owner ? "" : " An owner can share it with you again."),
                            action: "Leave profile", danger: true})) return;
            leave(p); }})
          : owner ? el("button", {class: "btn small", type: "button", text: "Remove", "aria-label": `Remove ${m.username}`, "data-act": "remove",
            onclick: async () => {
              if (!await ask({title: `Remove ${m.username}'s access?`, message: `They'll stop seeing the records in ${p.name}.${secretGoes(m)} You can share it with them again later.`,
                              action: "Remove access", danger: true})) return;
              const at = MEMBERS.indexOf(m);   // focus then on the next person's Remove, else the one before, else the heading (util.js)
              try { await call(`profiles/${p.id}/members/${m.user_id}`, "DELETE"); await again(() => focusNear(rows(), at, "[data-act=remove]", $("#people h2")), `${m.username} no longer has access.`); } catch (e) { fail(e); } }})
          : null))))));
    if (!owner) {
      const owners = MEMBERS.filter(m => m.role === "owner").map(m => m.username);
      $("#shareWith").replaceChildren(el("p", {class: "hint", text: "Only its owners can share it or change who has access" +
        (owners.length ? `: ask ${owners.join(" or ")}.` : ".")}));
      return;
    }
    const who = el("input", {placeholder: "username", autocapitalize: "none", spellcheck: "false", "aria-label": "Share with username", required: true});
    const role = roleSelect("viewer", null, "Role to share as");
    // a setting row (#286, util.js): what it does on the left, the form on the right
    $("#shareWith").replaceChildren(setRow([el("p", {class: "set-row-name", text: "Share with someone"}),
      el("p", {class: "hint", text: "By their username: they need an account on this server."})], el("form", {class: "row shr-share", onsubmit: async ev => { ev.preventDefault();
      // sharing with someone who already has access would quietly change their role: say so first; owner is asked as above
      const name = who.value.trim(), had = MEMBERS.find(m => m.username.toLowerCase() === name.toLowerCase());
      if (had && had.role === role.value) { fail(new Error(`${had.username} already has access as ${had.role}.`)); return; }
      if (!await sureOfRole(p, had || {username: name}, role.value, had && (() => ask({title: `Change ${had.username} to ${role.value}?`,
                            message: `${had.username} already has access to ${p.name} as ${had.role}.`, action: "Change role"})))) return;
      // focus then in the box, drawn again empty, to share with someone else
      try { await call(`profiles/${p.id}/members`, "PUT", {username: name, role: role.value}); await again(() => $("#shareWith input")?.focus(), `Shared with ${name} as ${role.value}.`); }
      catch (e) { fail(e); } }},
      who, "as", role, el("button", {class: "btn", type: "submit", text: "Share"}))));
  }

  /* ---------------------------------------------------------------- Export: the cycle records, ticked each time (#183):
     offered to owners and editors only while the profile has cycle tracking on; unticked again once the export starts.
     The format (#205): Sanguity's own zip, or FHIR R4 with the kinds of records ticked (all, by default) */
  async function exportCycle(p) {
    const wrap = $("#exportCycleWrap"), box = $("#exportCycle"), link = $("#exportLink"), base = `api/profiles/${p.id}/export`;
    /* the format (#205): Sanguity's own zip, or a FHIR bundle of the parts ticked (all of them: no include=) */
    const parts = [...document.querySelectorAll("input[name=exportPart]")], fhir = () => $("input[name=exportFormat][value=fhir]").checked;
    const href = () => {
      const q = [];
      if (fhir()) {
        q.push("format=fhir");
        if (parts.some(x => !x.checked)) q.push("include=" + parts.filter(x => x.checked).map(x => x.value).join(","));
      }
      if (box.checked) q.push("cycle=1");
      return base + (q.length ? "?" + q.join("&") : "");
    };
    const draw = () => {
      $("#exportParts").hidden = !fhir();
      $("#exportNotByUpload").hidden = fhir();   // (#1671) a FHIR zip's home readings come back by an upload
      link.textContent = fhir() ? "Export as FHIR" : "Export everything";
      link.href = href();
    };
    wrap.hidden = true; box.checked = false;
    for (const x of [box, ...parts, ...document.querySelectorAll("input[name=exportFormat]")]) x.onchange = () => { sayIn($("#exportMsg"), ""); draw(); };
    draw();
    link.onclick = ev => {
      if (fhir() && !parts.some(x => x.checked) && !box.checked) {   // nothing to put in the bundle
        ev.preventDefault();
        sayIn($("#exportMsg"), "Tick at least one kind of record to include.", true);
        return;
      }
      setTimeout(() => { box.checked = false; link.href = href(); }, 0);
    };
    if (p.role !== "owner" && p.role !== "editor") return;
    try { const c = await call(`profiles/${p.id}/cycle`); if (P === p) wrap.hidden = !c.on; } catch (e) {}
  }
  /* ---------------------------------------------------------------- start */
  (async () => {
    if (sgMoved()) return;   // what moved from here (moved.js: New profile)
    shrFill = fill;
    try { ME = await call("me"); } catch (e) { return; }
    await datesReady();   // dates in this person's time zone and format (dates.js), before summary.js draws any
    if (ME.user.must_change_pw) { location.replace("settings.html#password"); return; }
    if (ME.user.needs_two_factor) { location.replace("settings.html#twofa"); return; }
    $("#who").textContent = ME.user.username;
    { const w = plainHttpWarning(); if (w) { $("#insecure").textContent = w; $("#insecure").hidden = false; } }
    addEventListener("hashchange", () => sayIn($("#pageMsg"), ""));   // (before the sidebar's: a group refused says so after)
    fill();   // the profile the address names, else this browser's last (nav.js)
  })();
})();
