/* Sanguity · Sharing page: a profile's share links (#47; server/share_links.py), for its owners. Each link lets someone
   without an account read the part of the profile chosen here, until it expires or an owner revokes it. The form
   says plainly, as it's filled in, everything a holder of the link will see. The link's address is shown once.
   Uses call() and when() from sharing.js (loaded after this file; called only once the page has loaded). With open,
   the panel is shown at once, with no button to open it. While a sharing port is on (#1339), a link can be made for the
   internet; the list says where each opens. */
"use strict";
const SL_HOURS = [[1, "1 hour"], [24, "1 day"], [72, "3 days"], [168, "7 days"], [720, "30 days"], [2160, "90 days"]];
/* (#1678) profile names that don't say whose records they are: the form says to put the person's name where the name
   the link's page is headed by is one of these (the setup build's "My records", server/profiles.py DEFAULT_NAME) */
const SL_GENERIC = new Set(["my records", "records", "my profile", "profile", "me", "myself", "mine", "default", "patient"]);
const SL_SEEN = "Patient";   // what the form starts with: the profile's own name is shown when it's typed in or the field is left empty
const SL_SEEN_MAX = 80;   // the name a link's page is headed by: at most so many characters (server/share_links.py NAME_MAX)
const slGeneric = name => SL_GENERIC.has(String(name || "").trim().replace(/\s+/g, " ").toLowerCase());
const SL_STATE = {active: "working", expired: "expired", revoked: "revoked", maker_not_owner: "stopped (its maker is no longer an owner)"};

/* Share links' sentence under its title (#1311, sharing.js's sidebar, o.found): how many links work now and whether any
   of them has been opened, for the profile pid, once its list has loaded (SL_NOW: {pid, links}) */
let SL_NOW = null;
function slFound(pid) {
  if (!SL_NOW || SL_NOW.pid !== pid) return null;
  const on = SL_NOW.links.filter(l => l.state === "active"), seen = on.filter(l => l.views);
  if (!on.length) return "No share links are working now.";
  const last = Math.max(...seen.map(l => l.last_viewed || 0));
  return `${on.length === 1 ? "One share link works" : `${on.length} share links work`} now; ` +
    (!seen.length ? `${on.length === 1 ? "it hasn't" : "none has"} been opened yet.`
      : on.length === 1 ? `it was last opened on ${fmtD(last * 1000)}.`
      : `${seen.length === on.length ? "all have" : seen.length === 1 ? "one has" : `${seen.length} have`} been opened, last on ${fmtD(last * 1000)}.`);
}
const SL_PHONE = matchMedia("(max-width:700px)");   // a phone's width, as the drawer's and the menus' (#1103)
/* (#1648) the owner's list: the tests on a link that have results it doesn't show (others: [{lab, unit}], the server's),
   whether or not it shows others of theirs: "Vitamin D, 25-OH has results in nmol/L that this link doesn't show. …" */
function slOther(others) {
  const units = lab => others.filter(o => o.lab === lab).map(o => o.unit ? `in ${o.unit}` : "without a unit").join(" and ");
  const labs = [...new Set(others.map(o => o.lab))].map(lab => `${lab} has results ${units(lab)}`);
  return `${labs.join("; ")} that this link doesn't show. To show them, make a new link.`;
}
/* on the form, for a link with a last day: what may still come from after it (server/share_links.py's "from, to") */
const slLater = to => to ? el("p", {class: "muted", text: "With a last day, a few details can still come from what was added or changed after it: the group a test is listed under, " +
  "a change typed in to a medication, its status left blank, how many doses were scheduled, the medication and strength a journal entry names, " +
  "a claim's amounts, which of the scale's weights are left out as unlikely, and the name the phone gives a dose."}) : null;
function slRange(from, to) {
  return from && to ? `dated ${fmtD(dayTs(from))} to ${fmtD(dayTs(to))}` : from ? `dated ${fmtD(dayTs(from))} or later`
    : to ? `dated up to ${fmtD(dayTs(to))}` : "of any date";
}

/* the new link as a QR code (#284, qr.js qrShow), behind its button beside Copy (#495): a phone's camera opens it, so
   the person it's for can take it there and then, without it being sent. Nothing if it's too long for one. */
const slQr = url => qrShow(url, {what: "the share link", caption: "Or let them scan it: a phone's camera opens the link.", field: true});

/* (#1679) whether a link's host h (a URL's hostname) names this machine or a private network, so that someone outside,
   like a doctor's office, can't open it: localhost and *.localhost, 0/8, 127/8, ::1, the private ranges (10/8, 172.16/12,
   192.168/16, fc00::/7), link-local (169.254/16, fe80::/10), the shared range a tailnet's addresses are in (100.64/10),
   an IPv4 one written as IPv6 (::ffff:…), and a name of one word or ending .local, .lan, .home.arpa, .internal or .test.
   Calendar feed's reach (calendar-feed.js) asks it too. */
function localAddress(h) {
  h = String(h || "").toLowerCase().replace(/^\[|\]$/g, "").replace(/\.$/, "");
  const m = h.match(/^::ffff:([0-9a-f]{1,4}):([0-9a-f]{1,4})$/);   // (a URL writes ::ffff:a.b.c.d so)
  if (m) h = [parseInt(m[1], 16) >> 8, parseInt(m[1], 16) & 255, parseInt(m[2], 16) >> 8, parseInt(m[2], 16) & 255].join(".");
  const v4 = h.split(".");   // (an IPv4 address: four whole numbers 0-255; split, not a pattern of digits: #874)
  if (v4.length === 4 && v4.every(p => p !== "" && String(Number(p)) === p && Number(p) <= 255)) {
    const a = Number(v4[0]), b = Number(v4[1]);
    return a === 0 || a === 10 || a === 127 || (a === 172 && b >= 16 && b <= 31) || (a === 192 && b === 168) ||
      (a === 169 && b === 254) || (a === 100 && b >= 64 && b <= 127);
  }
  if (h.includes(":")) return h === "::1" || h === "::" || /^f[cd][0-9a-f]{2}:/.test(h) || /^fe[89ab][0-9a-f]:/.test(h);
  return !h.includes(".") || /(^|\.)(localhost|local|lan|home\.arpa|internal|test)$/.test(h);
}
/* (#1679) where the public address is set, Settings → Install → General → Host, and the sharing port (#1339), as a
   sentence's parts: links there for an admin, who can change them; anyone else is told an admin does */
function publicAddressAt() {
  const host = "Settings → Install → General → Host", port = "Settings → Install → General → Sharing port";
  const only = ": it opens only the links and feeds you mark, not the rest of Sanguity.";
  return ME?.user?.is_admin ? ["To make links that open anywhere, set a public address in ", el("a", {href: "settings.html#gen-host", text: host}),
    ", or turn on the sharing port in ", el("a", {href: "settings.html#gen-sharing", text: port}), only]
    : [`To make links that open anywhere, an admin sets a public address in ${host}, or turns on the sharing port in ${port}${only}`];
}
/* (#1339) the same where the sharing address (address: the one in force) is itself a local one, for a link or feed there */
const localUrl = address => localAddress(new URL(address).hostname);
function sharingAddressAt() {
  const port = "Settings → Install → General → Sharing port", which = "a sharing address people can reach from the internet in ";
  return ME?.user?.is_admin ? [`To make links that open anywhere, set ${which}`, el("a", {href: "settings.html#gen-sharing", text: port}), "."]
    : [`To make links that open anywhere, an admin sets ${which}${port}.`];
}
/* (#1679) beside a link just made (its address url): when it's at a local address, a note that it opens only there, and
   where the public address is set; while a sharing port is on (#1339; sharing: its address), its box, or, where that
   address is a local one too, where it's set; else null. here: beside a link not made yet, in the form with that box */
function localLinkNote(url, sharing = null, here = false) {
  return !localUrl(url) ? null : el("p", {class: "muted local-note"},
    "This link uses a local address, so it opens only on this computer or its network. Someone outside, like a doctor's office, can't open it. ",
    ...(!sharing ? publicAddressAt() : localUrl(sharing) ? sharingAddressAt()
      : [`To make a link that opens anywhere, tick “Can be opened from the internet” ${here ? "in this form" : "on a new one"}.`]));
}

/* (#1339, sharing-port 5) where the link l opens, for its meta line in the list: said while a sharing port is on
   (sharing: the listing's, {address}), and for a marked one always; never for one that has ended. An unmarked one opens wherever Sanguity itself does,
   which may be from the internet too (a public address), so it's said by the port alone; so is a marked one while the
   sharing address is a local one */
const slReach = (l, sharing) => l.state !== "active" ? null : !l.internet ? (sharing ? " · Not on the sharing port" : null)
  : !sharing ? " · From the internet, once a sharing port is on" : localUrl(sharing.address) ? " · On the sharing port" : " · From the internet";
/* (#1339) the hint under a new link's Can be opened from the internet: where that is (address: the sharing address) */
const slNetHint = address => `Opens at ${address}${localUrl(address) ? ", a local address: only on this computer or its network" : ""}. ` +
  "Without it, the link opens only where Sanguity itself can be reached.";

function shareLinksPanel(p, {open = false} = {}) {
  const box = el("div", {class: "share-links", hidden: true});
  const msg = el("span", {class: "msg", role: "status"});
  const fail = e => sayIn(msg, e.message, true);
  const list = el("div", {class: "share-list"}), made = el("div");
  let info = null, shown = null;   // the made link in the box below the list, {id, label}
  const named = l => l.label ? `“${l.label}”` : "The new link";

  /* the made link's box once its link no longer works (#535: Copy and QR code offered for a revoked link): said, with
     nothing left to copy; focus, if it was there, on what's said */
  function madeEnded(l) {
    const had = made.contains(document.activeElement);
    const p = el("p", {tabindex: -1}, el("b", {text: `${named(shown)} ${!l ? "is no longer listed" : l.state === "revoked" ? "was revoked"
      : l.state === "expired" ? "has expired" : "has stopped (its maker is no longer an owner)"}.`}), " Its link no longer works.");
    made.replaceChildren(el("div", {class: "share-made ended"}, p));
    shown.ended = true;
    if (had) p.focus({preventScroll: true});
  }

  function drawList() {
    const rows = info.links;
    SL_NOW = {pid: p.id, links: rows}; sideFound();
    if (shown && !shown.ended && rows.find(l => l.id === shown.id)?.state !== "active") madeEnded(rows.find(l => l.id === shown.id));
    if (!rows.length) {   // New share link, below, is the next step (#199)
      list.replaceChildren(emptyState("No share links yet: each one you make is listed here, with when it was last opened.", null, {cls: ""}));
      return;
    }
    const names = Object.fromEntries(info.sections.map(s => [s.id, s.label]));
    // each date kept whole (keepDates, util-app.js), so a date and its time take two lines at most (#505: a word a line at
    // 768 px); where the list is too narrow for that, it's a cell a line (app.css)
    list.replaceChildren(scrollBox({class: "share-scroll", "aria-label": "Share links"}, el("table", {class: "tbl"},
      el("thead", {}, el("tr", {}, ...["Link", "Shows", "Ends", "Opened", ""].map(thOf))),
      el("tbody", {}, ...rows.map(l => el("tr", {class: l.state === "active" ? "" : "ended", "data-link": l.id},
        el("td", {}, el("b", {text: l.label || "Unnamed link"}), el("div", {class: "muted"}, keepDates(`made by ${l.created_by}, ${when(l.created)}`), slReach(l, info.sharing))),
        el("td", {}, l.sections.map(s => names[s] || s).join(", ") + (l.labs.length ? ` (${l.labs.length} lab${l.labs.length === 1 ? "" : "s"})` : ""),
          el("div", {class: "muted"}, keepDates(slRange(l.from, l.to))),
          // (#1648) a test it shows has results in another unit, which it doesn't: said here only, never on the link
          l.otherUnits?.length ? el("div", {class: "muted", text: slOther(l.otherUnits)}) : null),
        el("td", {}, l.state === "active" ? keepDates(when(l.expires)) : SL_STATE[l.state],
          l.state === "revoked" ? el("div", {class: "muted"}, keepDates(`by ${l.revoked_by}, ${when(l.revoked)}`)) : null),
        el("td", {}, l.views ? keepDates(`${l.views.toLocaleString("en-US")} time${l.views === 1 ? "" : "s"}, last ${when(l.last_viewed)}`) : "never"),
        // (#590: one stopped with its maker stays stopped: nothing to revoke)
        el("td", {}, l.state !== "active" ? null : el("button", {class: "btn small", type: "button", text: "Revoke",
          onclick: async () => {
            if (!await ask({title: `Revoke ${l.label ? `“${l.label}”` : "this link"}?`, message: "It stops working at once, for anyone who has it.",
                            action: "Revoke link", danger: true})) return;
            try { await call(`profiles/${p.id}/links/${l.id}`, "DELETE"); sayIn(msg, "Revoked."); await load(); } catch (e) { fail(e); return; }
            // its Revoke went with it (#493): focus on the next link's, else the one before's, else New share link (util.js)
            const at = [...list.querySelectorAll("tbody tr")];
            focusNear(at, at.findIndex(r => r.dataset.link === String(l.id)), "button", add);
          }}))))))));
  }

  function form() {
    const label = el("input", {maxlength: 80, placeholder: "Dr. Rivera, or Mum"});
    // (#1678) the name the link's page is headed by, a neutral one to start with (SL_SEEN); empty: the profile's (the server's)
    const seenHint = el("small", {class: "muted", id: `sl-seen-${p.id}`, text: "This name doesn't say whose records these are. To let them know, put the person's name here."});
    // (no maxlength: the server's 80 is said if it's passed; the checks find the link's own name as the form's one input[maxlength='80'])
    const seenLong = el("small", {class: "msg bad", id: `sl-seen-long-${p.id}`, hidden: true, text: `The name they'll see can be at most ${SL_SEEN_MAX} characters.`});   // (the server's words)
    const seen = el("input", {value: SL_SEEN, autocomplete: "off", "aria-describedby": `${seenHint.id} ${seenLong.id}`});
    const checks = info.sections.map(s => ({s, input: el("input", {type: "checkbox", value: s.id, "aria-labelledby": `sl-t-${p.id}-${s.id}`, "aria-describedby": `sl-w-${p.id}-${s.id}`, checked: ["visits", "results", "medications"].includes(s.id)})}));
    const allLabs = el("input", {type: "radio", name: `sl-labs-${p.id}`, checked: true});
    const someLabs = el("input", {type: "radio", name: `sl-labs-${p.id}`});
    // (#1335) each lab by the name you see it by (the server's label: your rename, else Sanguity's name, as the link
    // shows it), its series' name the box's value, and muted beside it where you renamed it (the server's "renamed")
    const labChecks = info.labs.map(x => ({n: x.name, label: x.label || x.name, renamed: !!x.renamed, input: el("input", {type: "checkbox", value: x.name})}));
    const labBox = el("div", {class: "share-labpick", hidden: true},
      el("p", {class: "hint", text: "A test with results in two units that can't be converted is listed once for each. The link shows only the ones you tick."}), ...labChecks.map(c => el("label", {class: "check"}, c.input, " " + c.label,
      c.renamed ? el("small", {class: "muted", text: ` · ${c.n}`}) : null)));
    const labsPart = el("fieldset", {class: "share-labs"}, el("legend", {text: "Which labs"}),
      el("label", {class: "check"}, allLabs, " Every lab"),
      el("label", {class: "check"}, someLabs, " Only these:", info.labs.length ? null : el("span", {class: "muted", text: " (this profile has no lab results yet)"})), labBox);
    // (#1103) every record, from the first, unless a date is chosen: what the link holds is said beside it (explain)
    const from = el("input", {type: "date"}), to = el("input", {type: "date"});
    const hours = el("select", {"aria-label": "Stops working after"}, ...SL_HOURS.map(([h, t]) => el("option", {value: h, text: t})));
    hours.value = "168";
    // not live (#492): drawn again at each key typed in Name, it was all read out again each time; said once as the form opens
    const sees = el("div", {class: "share-sees"});
    const go = el("button", {class: "btn primary", type: "submit", text: "Make the link"});
    // (#1339, sharing-port 5) while a sharing port is on: whether the link opens through it, ticked to start with (owner decision 1 (b))
    const netAt = info.sharing?.address || null;
    const netHint = netAt ? el("small", {class: "muted", id: `sl-net-${p.id}`, text: slNetHint(netAt)}) : null;
    const internet = netAt ? el("input", {type: "checkbox", checked: true, "aria-describedby": netHint.id}) : null;

    // where the link will open, said before it's made: only here, at a local address, with what works today for someone outside
    const reach = el("div", {class: "share-reach", id: `sl-reach-${p.id}`});
    go.setAttribute("aria-describedby", reach.id);
    const reachSay = () => {
      const note = localLinkNote(internet?.checked ? netAt : info.base || location.href, netAt, true);
      reach.hidden = !note;
      reach.replaceChildren(...(note ? [note, el("p", {class: "muted"}, "Or print or download a ", el("a", {href: "#summary", text: "visit summary"}), " to hand over instead.")] : []));
    };

    function chosen() {
      const sections = checks.filter(c => c.input.checked).map(c => c.s.id);
      const labs = sections.includes("results") && someLabs.checked ? labChecks.filter(c => c.input.checked).map(c => c.n) : [];
      return {label: label.value.trim(), seen_as: seen.value.trim(), sections, labs, from: from.value || null, to: to.value || null, hours: +hours.value,
              ...(internet ? {internet: internet.checked} : {})};
    }
    function explain() {
      const c = chosen();
      labsPart.hidden = !c.sections.includes("results");
      labBox.hidden = !someLabs.checked;
      // (#1678) as the server keeps it: no control or format characters, spaces one; none left, the profile's name
      const seenName = c.seen_as.replace(/[\p{Cc}\p{Cf}]/gu, "").replace(/\s+/g, " ").trim() || p.name;
      const long = [...seenName].length > SL_SEEN_MAX;   // a soft cap (in code points, as the server counts): the server refuses it too
      seenHint.hidden = long || !slGeneric(seenName);
      seenLong.hidden = !long;
      const ends = when(Date.now() / 1000 + c.hours * 3600);
      const items = checks.filter(x => x.input.checked).map(x => el("li", {},
        el("b", {text: x.s.label}), x.s.id === "results" && someLabs.checked
          ? ` (only ${c.labs.length ? c.labs.map(n => labChecks.find(l => l.n === n)?.label ?? n).join(", ") : "the labs you tick"}): ${x.s.what}` : `: ${x.s.what}`));   // (by their names as shown, #1335)
      go.disabled = long || !c.sections.length || (c.sections.includes("results") && someLabs.checked && !c.labs.length);
      sees.replaceChildren(el("p", {}, el("b", {text: "Anyone who has this link"}),
        ` can read, without signing in, the name “${plainText(seenName)}” and these records ${slRange(c.from, c.to)}` +
        `${c.to ? "" : " (including records added later)"}${c.sections.includes("appointments") ? "; appointments only from the day it's opened on" : ""}:`),
        c.sections.length ? el("ul", {}, ...items) : el("p", {class: "muted", text: "Choose at least one section."}),
        slLater(c.to) || "",
        el("p", {class: "muted", text: `Nothing else: no documents, no other sections or dates, no settings, no other profile, and nothing ` +
          `can be changed. It works until ${ends}, or until an owner revokes it, and stops if you stop being an owner. ` +
          "Each time it's opened is logged in this profile's activity, with the address it came from. Send it only to the person it's for."}));
    }
    const f = el("form", {class: "form share-form", onsubmit: async ev => {
      ev.preventDefault();
      try {
        const j = await call(`profiles/${p.id}/links`, "POST", chosen());
        const url = new URL(j.path, j.base || location.href).href;   // the server's public address, where one is set (#1009)
        const field = el("input", {value: url, readonly: true, "aria-label": "The share link", class: "share-url", onfocus: e => e.target.select()});
        const copy = copyBtn(url, {what: "the share link", sel: field}), qr = slQr(url);   // the app's one Copy and one QR code (#495)
        shown = {id: j.link.id, label: j.link.label};   // named, as there may be others listed beside it (#535)
        made.replaceChildren(el("div", {class: "share-made"}, el("p", {}, el("b", {text: `${named(shown)} is made. Copy the link now.`}),
          " It's shown only this once: Sanguity keeps a fingerprint of it, not the link itself, so it can't show it again."),
          el("div", {class: "row"}, field, copy, qr?.btn), localLinkNote(url, netAt), qr?.fig));   // (#1679) said where it opens only here
        // focus on its Copy, as it says (#493): Make the link goes with the form; and that said (#1066: the live line
        // kept "New share link: choose what it shows…")
        copy.focus({preventScroll: true});
        announce(`${named(shown)} is made. Copy the link now.`);
        f.remove(); await load();
        made.scrollIntoView({block: "nearest"});
      } catch (e) { fail(e); }
    }},
      // the choices, and beside them (#288; under them on a narrower screen) what a holder of the link will see, then Make
      el("div", {class: "share-opts"},
        el("label", {}, "Name, so you know which link it is (only owners see it)", label),
        el("label", {}, "Name they'll see, at the top of the page", seen), seenHint, seenLong,
        el("fieldset", {class: "share-sections"}, el("legend", {text: "What it shows"}),
          ...checks.map(c => el("label", {class: "check"}, c.input, el("span", {}, el("b", {id: `sl-t-${p.id}-${c.s.id}`, text: c.s.label}), el("span", {class: "muted sl-what", id: `sl-w-${p.id}-${c.s.id}`, text: ` ${c.s.what}`}))))),
        labsPart,
        el("div", {class: "row"}, el("label", {}, "Records from (empty: the first)", from), el("label", {}, "to (empty: no end)", to)),
        el("label", {}, "Stops working after", hours),
        internet ? el("label", {class: "check"}, internet, " Can be opened from the internet") : null, netHint),
      el("div", {class: "share-side"}, reach, sees,
        // Cancel (#498): focus back on New share link, which the form went under, not left on the page
        el("div", {class: "row"}, go, el("button", {class: "btn", type: "button", text: "Cancel", onclick: () => { f.remove(); add.focus({preventScroll: true}); add.scrollIntoView({block: "nearest"}); }}))));
    f.addEventListener("input", explain); f.addEventListener("change", explain);
    internet?.addEventListener("change", () => { reachSay(); announce(reach.textContent); }); reachSay();
    explain();
    // (#1103) on a phone each section is its name alone: what it shows, in full, is in what a holder of the link sees
    const brief = () => { for (const w of f.querySelectorAll(".sl-what")) w.hidden = SL_PHONE.matches; };
    brief(); SL_PHONE.addEventListener("change", brief);
    return f;
  }

  let loading = null;   // the load under way, which New share link waits for (#306)
  function load() {
    return loading = (async () => { info = await call(`profiles/${p.id}/links`); drawList(); })();
  }
  const add = el("button", {class: "btn small", type: "button", text: "New share link", onclick: async () => {
    // the form is built from the sections and labs that come with the links: before they have, wait for them (#306)
    if (!info) { try { await (loading || load()); } catch (e) { fail(e); return; } }
    if (box.querySelector(".share-form")) return;
    sayIn(msg, "");   // a made link's box stays until the next is made: it's shown only once, and Cancel can't bring it back (#531)
    add.after(form());
    announce("New share link: choose what it shows. What anyone with the link will see is written after the choices, and changes with them.");
  }});
  box.append(...present(el("p", {class: "hint", text: "Let someone without an account read the part of this profile you choose. " +
    "Whoever has the link can open it, so treat it like the records themselves."}),
    // its ⓘ (#280) goes beside the card's heading, outside this panel: drawn again (sharing.js, at each refresh), the
    // one put there already is kept, not another added beside it (#493)
    document.getElementById("slAbout")?.closest(".info") ? null : aboutWords({id: "slAbout"}, "A share link suits a clinician or a relative. It works until it expires or you revoke it, and each time it's opened " +
      "is logged in this profile's activity, with the address it came from. Sanguity keeps a fingerprint of each link, not the link itself."),
    list, made, add, msg));   // a made link's box above New share link, so an open form is under it (#535)
  const toggle = el("button", {class: "btn small", type: "button", text: "Share links", "aria-expanded": "false",
    onclick: async () => { box.hidden = !box.hidden; toggle.setAttribute("aria-expanded", !box.hidden); if (!box.hidden) { try { await load(); } catch (e) { fail(e); } } }});
  if (open) { toggle.hidden = true; box.hidden = false; load().catch(fail); }
  const wrap = el("div", {class: "share-links-wrap"}, toggle, box);
  wrap.reload = () => { if (!box.hidden) load().catch(fail); };   // the list alone, a made link and a form kept (#527)
  return wrap;
}
