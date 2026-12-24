/* Sanguity · Settings → Install → General → This server (#1159): the server's name (in the browser's title and the top
   bar, to tell installs apart), checking for new versions (off by default; GitHub's releases only, listed under
   Outside connections; "A new version is available" here, for admins), and the defaults new people start with (their
   time zone, date format and units, which each can still change). Each saved as it's changed, after the fresh check
   (admin.js fresh, in the card). call(), sayIn() and toast() are the page's.
   (#1597) A newer release is something to act on (giUpdate): its Upgrade notes, as words (untrusted text from GitHub:
   textContent only, never a link; "- " lines a list), the releases page for any between, Back up now (Backups' own,
   admin-backups.js bkBackUpNow) with when the last was taken, and how to update for the way this server runs.
   (#1598) "2. Update" and the One-click update row come from gen-update.js (guStep, guRow). */
"use strict";
let GI = null;   // GET settings/install/instance: {name, updates, defaults, set, date_formats, units}
const giMsg = (text, bad) => sayIn($("#genInstMsg"), text, bad);
const giPut = (path, value, what) => fresh(() => call(path, "PUT", {value}), $("#genInstReauth"), what);

async function loadGenInstance(note) {
  try { GI = await call("settings/install/instance"); }
  catch (e) { giMsg(e.message, true); return; }
  giDraw(note);
}
function giDraw(note) {
  const typed = $("#gen-instance").sgDirty?.own ? $("#giName").value : null;   // a name not saved yet, kept
  const back = $("#genInst").contains(document.activeElement) ? document.activeElement.id : null;
  const u = GI.updates, sel = (id, opts, now, label, onchange) => el("select", {id, "aria-label": label, onchange},
    ...opts.map(([v, l]) => el("option", {value: v, text: l, selected: v === now || null})));
  const name = el("input", {id: "giName", maxlength: 40, value: typed ?? GI.name, autocomplete: "off", "aria-describedby": "giNameH", oninput: () => giNameMark()});
  const upd = el("input", {type: "checkbox", role: "switch", id: "giUpd", checked: u.on ? "" : null, "aria-labelledby": "giUpdLbl", "aria-describedby": "giUpdH giUpdSaid",
    onchange: () => giSwitch(upd)});
  const said = !u.on ? "" : u.newer ? null : u.problem ? `The last check didn't get through: ${u.problem}`
    : u.latest ? `Checked ${fmtDT(u.checked * 1000)}: ${u.current ? `this server runs ${u.current}, and ` : ""}${u.latest} is the latest release.` : "Not checked yet: it's checked once a day.";
  const zones = (Intl.supportedValuesOf?.("timeZone") || []).map(z => [z, z.replace(/_/g, " ")]);
  const d = GI.defaults, unit = d.units || {};
  $("#genInst").replaceChildren(
    setRow([el("label", {for: "giName", text: "Name of this server"}), el("span", {class: "tag set-unsaved", text: "not saved"}),
      el("p", {class: "hint", id: "giNameH", text: "Shown in the browser's title and the top bar, to tell installs apart (Home, Test). Empty: none."})],
      el("div", {class: "form inline"}, name, el("button", {type: "button", class: "btn", text: "Save name", onclick: () => giName(name.value)}))),
    setRow([el("p", {class: "set-row-name", id: "giUpdLbl", text: "Check for new versions"}),
      el("p", {class: "hint", id: "giUpdH", text: `Off: nobody is asked. On: once a day this server asks GitHub's releases (${u.host}, listed under Outside connections) for Sanguity's latest release; nothing about this server or anyone is sent.`}),
      u.newer ? el("p", {class: "warn", id: "giUpdSaid"}, el("b", {text: "A new version is available: "}), `Sanguity ${u.latest}. `,
        el("a", {href: u.url || u.releases, rel: "noopener", target: "_blank", text: "Its release notes"}), ".")
        : el("p", {class: "hint", id: "giUpdSaid", text: said})],
      [el("label", {class: "check switch"}, upd), u.on ? el("button", {type: "button", class: "btn", id: "giUpdNow", text: "Check now", onclick: giCheck}) : null]),
    ...present(guRow(u)),   // (#1598) One-click update row
    ...present(u.newer ? giUpdate(u) : null),   // (#1732: a null itself is written as the text "null")
    el("h3", {class: "sub", text: "Defaults for new people"}),
    el("p", {class: "hint", text: "What someone starts with when they first sign in."}),   // (#494: one line; the rest behind its ⓘ)
    aboutWords("Each person can still change their own, under Settings → You → Display → Dates and times and Units; nobody who has chosen already is changed."),
    setRow([el("label", {for: "giZone", text: "Time zone"})],
      sel("giZone", [["", "Their browser's own"], ...zones], d["dates.timeZone"], null, ev => giDefault("dates.timeZone", ev.target.value || null, ev.target))),
    setRow([el("label", {for: "giFormat", text: "Date format"})],
      sel("giFormat", [["", "Their browser's language's"], ...Object.entries(GI.date_formats)], d["dates.format"], null, ev => giDefault("dates.format", ev.target.value || null, ev.target))),
    setRow([el("p", {class: "set-row-name", id: "giUnitsLbl", text: "Units"})],
      el("div", {class: "form inline", role: "group", "aria-labelledby": "giUnitsLbl"}, ...Object.entries(GI.units).map(([part, choices]) =>
        el("label", {}, ({lab: "Lab tests", weight: "Weights", temperature: "Temperatures", height: "Heights"}[part] || part) + " ",
          sel("giUnit-" + part, Object.entries(choices), unit[part] || "reported", null,
            ev => giDefault("units", {...unit, [part]: ev.target.value}, ev.target)))))));
  giNameMark();
  bkLastSay();   // (#1597) the last backup, once Backups' state is in (admin-backups.js)
  if (note) giMsg(note);
  if (back) document.getElementById(back)?.focus({preventScroll: true});
}
/* (#1597) before updating to u.latest: its Upgrade notes, a backup, then this install's steps */
function giUpdate(u) {
  return el("div", {class: "upd", id: "giUpdate"},
    el("h3", {class: "sub", text: `Updating to Sanguity ${u.latest}`}),
    el("h4", {text: "Upgrade notes"}),
    el("div", {id: "giUpdNotes", class: "upd-notes"}, ...(u.notes ? giNotes(u.notes)   // (none: a check from before #1597, or a release without them)
      : [el("p", {class: "hint"}, "Not shown here: see ", el("a", {href: u.url || u.releases, rel: "noopener", target: "_blank", text: "its release notes"}), ".")])),
    el("p", {class: "hint", id: "giUpdBetween"}, `If releases came out between ${u.current || "this server's version"} and ${u.latest}, read their upgrade notes too, on `,
      el("a", {href: u.releases, rel: "noopener", target: "_blank", text: "the releases page"}), "."),
    el("h4", {text: "1. Back up"}),
    el("div", {class: "form inline"}, el("button", {type: "button", class: "btn", id: "giUpdBk", text: "Back up now", onclick: () => bkBackUpNow("#giUpdBkMsg")}),
      el("span", {class: "hint", id: "giUpdBkLast"})),
    el("span", {class: "msg", id: "giUpdBkMsg", role: "status"}),
    el("h4", {text: "2. Update"}),
    el("div", {id: "guOne"}, ...guStep(u)));
}
/* the notes as words: a "- " line an item of a list (a line under it, indented, more of it), any other line as it is;
   in each, **bold** and `code` as such and a link's words alone (giMarks) */
function giNotes(text) {
  const out = [];
  let list = null, item = null;
  for (const line of text.split("\n")) {
    if (!line.trim()) { list = item = null; continue; }
    if (line.startsWith("- ")) {
      if (!list) out.push(list = el("ul"));
      list.append(item = el("li", {}, ...giMarks(line.slice(2).trim())));
    } else if (item && /^\s/.test(line)) item.append(" ", ...giMarks(line.trim()));
    else { list = item = null; out.push(el("p", {}, ...giMarks(line))); }
  }
  return out;
}
/* (#1597) a line of the notes: **x** in bold, `x` as code, [words](address) as its words alone (no link: the address is
   GitHub's text); text nodes only, a mark inside another, or one not closed, left as it's written */
const GI_MARKS = /\*\*([^*\n]+?)\*\*|`([^`\n]+)`|\[([^\]\n]+)\]\([^)\s]*\)/g;
function giMarks(line) {
  const out = [];
  let at = 0;
  for (const m of line.matchAll(GI_MARKS)) {
    if (m.index > at) out.push(line.slice(at, m.index));
    out.push(m[1] != null ? el("b", {text: m[1]}) : m[2] != null ? el("code", {text: m[2]}) : m[3]);
    at = m.index + m[0].length;
  }
  if (at < line.length) out.push(line.slice(at));
  return out;
}
/* the name typed and not saved: marked, and counted by the group's bar (sidebar.js), which asks before it's left. Saved
   by its own Save name or the bar's Save (msg: the bar's line), put back by Discard (settings-nav.js) */
function giNameMark() {
  const box = $("#giName"), d = box.value.trim() !== GI.name;
  box.closest(".set-row").classList.toggle("set-changed", d);
  cardDirty($("#gen-instance"), +d);
}
async function giNameSave(msg, had) {
  await giName($("#giName").value);
  sayIn(msg, $("#genInstMsg").textContent, $("#genInstMsg").classList.contains("bad"), {say: false});
  if (had && !$("#gen-instance").sgDirty?.own) $("#giName").focus({preventScroll: true});
}
function giNameDiscard() {
  if (!GI) return;
  $("#giName").value = GI.name;
  giNameMark();
  giMsg("Changes discarded: back as saved.");
  $("#giName").focus({preventScroll: true});
}
async function giName(value) {
  try {
    await giPut("settings/install/instance.name", value, "save the server's name");
    cardDirty($("#gen-instance"), 0);   // (drawn again with what's saved)
    await loadGenInstance(value.trim() ? `This server is called “${value.trim()}”.` : "This server has no name now.");
    sgInstance(GI.name);   // the title and the top bar (util-app.js)
    toast($("#genInstMsg").textContent);
  } catch (e) { if (!e.superseded) giMsg(`Not saved: ${e.message}`, true); }
}
async function giSwitch(sw) {
  const on = sw.checked;
  try {
    await giPut("settings/install/updates.check", on, on ? "turn on version checks" : "turn off version checks");
    await loadGenInstance(on ? "Checking for new versions is on: once a day." : "Checking for new versions is off: nobody is asked.");
    SgOutside.load();   // its host listed, or not
  } catch (e) { sw.checked = !on; if (!e.superseded) giMsg(`Not changed: ${e.message}`, true); }
}
async function giCheck() {
  try { GI = await call("settings/install/updates/check", "POST"); giDraw(GI.updates.problem ? "" : "Checked."); }
  catch (e) { giMsg(e.message, true); }
}
async function giDefault(key, value, ctl) {
  try {
    GI = await giPut(`settings/install/defaults/${encodeURIComponent(key)}`, value, "save the defaults for new people");
    giDraw("Saved: new people start with it.");
  } catch (e) { giDraw(); if (e.superseded) return; giMsg(`Not saved: ${e.message}`, true); }
  document.getElementById(ctl.id)?.focus({preventScroll: true});
}
