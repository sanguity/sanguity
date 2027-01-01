/* Sanguity · the helpers the app's pages share beyond util.js (#1321): the records' kinds and colours, units and lab
   names as people write them, Install cards, Copy, the title and brand, Log out, the guide's bar…; loaded after
   util.js and pwa.js on every page but sign-in, setup and the moved pages (a share link's page: after util.js);
   tests/test_pwa.py keeps util.js free of its names. Plain script; all files share one global scope. */
"use strict";
/* the parts given that are there: Element.append, .prepend and .replaceChildren write a null out as the text "null"
   (#245), so a part that may be left out (x ? el(…) : null) goes in through this, as el() leaves out its own children:
   box.append(...present(a, b ? el(…) : null)) */
const present = (...kids) => kids.flat().filter(k => k != null);
/* the release's stage beside its version (#1196, server/general.py STAGE: /api/me's and About's "stage"): "beta", read
   as "beta version"; null without one */
const stageTag = stage => stage ? el("span", {class: "tag stage"}, stage, el("span", {class: "vh", text: " version"})) : null;
/* a picture's bytes as a data: address, the one kind the pages' policy lets an <img> show besides the app's own */
const dataUrl = blob => new Promise((ok, no) => { const rd = new FileReader(); rd.onload = () => ok(rd.result); rd.onerror = no; rd.readAsDataURL(blob); });
/* each kind of record's name: the Timeline's and the drawer's (core.js), and the command palette's on every page, an
   event's words as the Timeline searches them (store.js, palette.js: #463) */
/* key documents (#1135, server/keydocs.py KINDS): a mark's kinds; keyDocWords(e) what a search finds a marked one by */
const KEYDOC = {advance_directive: "Advance directive or living will", poa: "Healthcare power of attorney", polst: "POLST or MOLST",
  dnr: "DNR order", organ: "Organ donation", other: "Other key document"};
const keyDocWords = e => e.keyDoc ? `key document ${KEYDOC[e.keyDoc.kind] || ""} ${{poa: "power of attorney proxy", polst: "physician orders", dnr: "do not resuscitate", organ: "donor"}[e.keyDoc.kind] || ""}` : "";
// (documents 3, #1401) a document tag's chip: its name as text on the ground of its colour (app.css .tag-chip[data-c]):
// the drawer's Details (doc-details.js) and the profile page's Document tags card
function docTagChip(tag) {
  const c = Number.isInteger(tag?.colour) && tag.colour >= 0 && tag.colour < 12 ? tag.colour : 0;
  return el("span", {class: "tag-chip", "data-c": String(c), text: tag?.name || ""});
}
/* a phone number as written, as a link that dials it: letters as their keys (1-800-MEDICARE), an extension after a pause
   (a comma), and words before it, in brackets or after a whole number left out */
function telHref(number) {
  let s = String(number || ""), ext = "";
  s = s.replace(/(^|[^a-z])(?:extension|extn?|x)[\s.:#]*(\d+)\D*$/i, (_, before, n) => { ext = "," + n; return before; })
    .replace(/\([^)]*[a-z][^)]*\)/gi, " ").replace(/^[^\d+(]*(?=.*\d)/, "");
  let out = "", spelled = false;   // spelled: inside a word being dialed
  for (const c of s) {
    if ("0123456789+*#,".includes(c)) { out += c; continue; }
    const key = "abcdefghijklmnopqrstuvwxyz".indexOf(c.toLowerCase());
    if (key < 0) spelled = false;
    if (key < 0 && !"(/;".includes(c)) continue;
    if (!spelled && out.replace(/^\+?1|\D/g, "").length >= 7) break;   // the number is whole: words or another number after it
    if (key >= 0) { out += "22233344455566677778889999"[key]; spelled = true; }
  }
  return "tel:" + out + ext;
}
/* a claim's status that says it wasn't paid, as the importers read it (claims_csv.py _DENIED, medications.VOID_STATUS) */
const claimDenied = s => /denied|rejected|not[ _]covered/i.test(s || "");
const KIND_LABEL = {lab:"Lab draw",imaging:"Imaging",procedure:"Procedure",study:"Report / study",message:"Conversation",appt_msg:"Appointment message",auto_msg:"Automated message",letter:"Letter",document:"Document",stay:"Hospital stay",visit:"Visit",contact:"Call or chart note",labitem:"Lab result",exercise:"Workout (watch)",med:"Medication",rx:"Pharmacy fill",claim:"Insurance claim",journal:"Journal",mood:"Mood and energy",immunization:"Immunization",ecg:"ECG (watch)",rhythm:"Irregular rhythm notification (watch)",cycle:"Cycle tracking"};
const KIND_WORDS = {immunization: "immunizations vaccines vaccinations shots", contact: "calls chart activity notes reviews faxes telephone phone"};   // what else a kind is searched by, on the Timeline and in the palette
/* the app's neutral inks for a mark JS colours: the system's text in forced colours (--fc-ink, app.css), where SVG
   keeps the app's, under 3:1 on the system's background with the app's theme opposite (#1053). Not --ink2 itself:
   the heatmap's marks keep the app's ink on cells in its colours. OTHER is the data's neutral grey (--other, #1265):
   a record or an amount drawn without a colour of its own, never the text's inks. SERIES2 and SERIES3 are a second
   and a third series' colours (--series-2, --series-3: Compare's labs, Bills paid, a trend line), the system's text
   in forced colours too, where their dashes and marks' shapes tell them apart */
const INK = "var(--fc-ink,var(--ink))", MUTED = "var(--fc-ink,var(--muted))", OTHER = "var(--fc-ink,var(--other))";
const SERIES2 = "var(--fc-ink,var(--series-2))", SERIES3 = "var(--fc-ink,var(--series-3))";
/* the Timeline's kinds (core.js, the records page) and each kind's icon, here for the command palette on every page
   too (#470): its events off the records page, counted as the Timeline lists them and shown with their kinds' icons.
   Each kind's colour is the same in its chip, its Timeline lane, its rows and the drawer. Eight kinds have a colour of
   their own (#301, tokens.css: validated in light and dark); the rest are in the data's neutral grey and known by their
   icon and label: calls and chart notes, immunizations, letters, medications, claims, the watch's workouts and ECGs in --other
   (#1265: they were --ink2 and --muted, near the controls' ink; #612: claims were in --axis, 1.8:1 on the card),
   hospital stays in --stay-line. */
const CATS = [
  {k:"stay",      label:"Hospital stays",   color:"var(--stay-line)", kinds:["stay"]},
  {k:"visit",     label:"Visits",           color:"var(--c-visit)",   kinds:["visit"]},
  {k:"contact",   label:"Calls and chart notes", color:OTHER,      kinds:["contact"]},   // chart reviews, calls, faxes (#236)
  {k:"lab",       label:"Labs",             color:"var(--c-lab)",     kinds:["lab"]},
  {k:"imaging",   label:"Imaging",          color:"var(--c-imaging)", kinds:["imaging"]},
  {k:"procedure", label:"Procedures",       color:"var(--c-procedure)",kinds:["procedure"]},
  {k:"immunization", label:"Immunizations", color:OTHER, kinds:["immunization"]},   // #179: vaccines given
  {k:"study",     label:"Reports & studies",color:"var(--c-study)",   kinds:["study"]},
  {k:"message",   label:"Messages",         color:"var(--c-message)", kinds:["message","appt_msg","auto_msg"]},
  {k:"letter",    label:"Letters & docs",   color:OTHER,      kinds:["letter","document"]},
  {k:"med",       label:"Medications",      color:OTHER,     kinds:["med","rx"]},
  {k:"claim",     label:"Insurance claims", color:OTHER,      kinds:["claim"]},
  {k:"watch",     label:"Watch",            color:OTHER,      kinds:["exercise"]},
  {k:"ecg",       label:"ECG & rhythm",     color:OTHER,      kinds:["ecg","rhythm"]},   // #182: a watch's ECGs and irregular rhythm notifications (ecg.js)
  {k:"journal",   label:"Journal",          color:"var(--c-journal)", kinds:["journal"]},   // the person's own entries (journal.js)
  {k:"mood",      label:"Mood & energy",    color:"var(--c-journal)", kinds:["mood"]},      // #161: a day's mood and energy, written in the journal
  {k:"cycle",     label:"Cycle tracking",   color:"var(--c-cycle)",   kinds:["cycle"]},     // #183: only when its owner turned it on (cycle.js)
];
const CAT_OF = {}; CATS.forEach(c => c.kinds.forEach(k => CAT_OF[k] = c));
/* each kind's icon (#354, Lucide's, in icons/sprite.svg): one map, for the Timeline's chips and rows and for what
   shows a kind next (the drawer, the charts). A category's chip takes its key's (CATS[].k): its first kind's, or the
   watch's own. */
const KIND_ICON = {stay: "bed", visit: "stethoscope", contact: "clipboard", lab: "test-tube-diagonal", labitem: "test-tube-diagonal",
  imaging: "scan-line", procedure: "bandage", immunization: "syringe", study: "microscope", message: "message-square",
  appt_msg: "message-square", auto_msg: "message-square", letter: "mail", document: "file-text", med: "pill", rx: "pill",
  claim: "banknote", watch: "watch", exercise: "watch", ecg: "activity", rhythm: "activity", journal: "notebook", mood: "smile",
  cycle: "droplet"};
/* each kind's shape where it's drawn over or under a chart (#301): one shape for one meaning, so a ● is a result and
   nothing else. Drawn by shapeMark() below; the Labs charts' marks of procedures and imaging (trends.js), the
   journal's row (journal.js, by an entry's kind), the cycle's (cycle.js, by a mark's kind) and the heatmap's procedures
   (heatmap.js) take theirs from here, and so does the Legend. Kept for a result's own flag, never an event's: ▲ above
   its range, ▼ below, ◆ flagged otherwise (chartkit.js abnMark). A span (a medication, a period, a hospital stay) is a
   bar as long as it lasted, and a day's mood and energy two bars (journal.js jMoodBars). */
const KIND_SHAPE = {labitem: "circle", procedure: "plus", imaging: "square",
  symptom: "star", side_effect: "hexagon", note: "bar",   // the journal's kinds
  ovulation: "ring", mucus: "cross", spotting: "drop"};   // the cycle's marks
/* a kind's shape (#301, KIND_SHAPE) at x, y: about as much ink as a circle of radius r, whichever it is, so
   none looks bigger than another; attrs its class, fill, stroke and the rest, and data-shape names it */
/* an id part unique on the page, for a form's labels and controls (a count, not a secret: nothing to guess) */
let UID_N = 0;
const uidNext = () => (++UID_N).toString(36) + "u";
/* a drawer form's refusal at the field it's about: the form's one message line, msg, put under the field, which is
   marked and described by it, both in sight (util.js fieldSaid), and said; at the form's foot it was out of sight on a
   long form. at(words, field, place: what they go after, if not the field); clear() puts the line back at its place, empty, as each send starts and once the field is
   typed in, or another choice of its group (place) picked, so what's said next ("Saving…", the server's words) is by the button again */
function fieldBad(msg) {
  let home = null, heard = false, on = null;   // (a button pressed may have words of its own for the line: back at its place first)
  const clear = () => { on?.removeEventListener("input", clear); on = null; if (home) { fieldSaid(msg, "", null, home); msg.classList.remove("bad"); home = null; } };
  const at = (words, field, place) => {
    clear();
    if (!heard) { heard = true; msg.closest("form")?.addEventListener("click", ev => { if (ev.target.closest("button")) clear(); }, true); }
    home = msg.previousElementSibling;
    msg.id ||= "said-" + uidNext();
    fieldSaid(msg, words, field, home, place);
    sayIn(msg, words, true);
    on = field.type === "radio" && place || field;
    on.addEventListener("input", clear);
  };
  return {at, clear};
}

function shapeMark(shape, x, y, r, attrs = {}) {
  const poly = pts => "M" + pts.map(([dx, dy]) => `${(x + dx).toFixed(2)},${(y + dy).toFixed(2)}`).join("L") + "Z";
  const turn = (n, R, a0 = -90) => Array.from({length: n}, (_, i) => { const a = (a0 + i * 360 / n) * Math.PI / 180; return [R * Math.cos(a), R * Math.sin(a)]; });
  const a = {"data-shape": shape, ...attrs}, t = r * .42, l = r * 1.15;   // a plus's half-thickness and arm
  const plus = [[-t, -l], [t, -l], [t, -t], [l, -t], [l, t], [t, t], [t, l], [-t, l], [-t, t], [-l, t], [-l, -t], [-t, -t]];
  switch (shape) {
    case "square": return el("svg:rect", {x: x - r * .9, y: y - r * .9, width: r * 1.8, height: r * 1.8, ...a});
    case "plus": return el("svg:path", {d: poly(plus), ...a});
    case "cross": return el("svg:path", {d: poly(plus.map(([dx, dy]) => [(dx - dy) * .7071, (dx + dy) * .7071])), ...a});
    case "star": return el("svg:path", {d: poly(turn(10, 1).map(([dx, dy], i) => [dx * r * (i % 2 ? .58 : 1.3), dy * r * (i % 2 ? .58 : 1.3)])), ...a});
    case "hexagon": return el("svg:path", {d: poly(turn(6, r * 1.1)), ...a});
    case "bar": return el("svg:rect", {x: x - r * 1.3, y: y - r * .6, width: r * 2.6, height: r * 1.2, rx: r * .3, ...a});
    case "drop": return el("svg:path", {d: `M${x},${y - r * 1.5}C${x + r * .5},${y - r * .8} ${x + r},${y - r * .2} ${x + r},${y + r * .25}`
      + `A${r},${r} 0 0 1 ${x - r},${y + r * .25}C${x - r},${y - r * .2} ${x - r * .5},${y - r * .8} ${x},${y - r * 1.5}Z`, ...a});
    case "ring": return el("svg:circle", {cx: x, cy: y, r: r * .9, fill: "var(--surface)", ...a});
    default: return el("svg:circle", {cx: x, cy: y, r, ...a});
  }
}
/* a legend's key: one shape drawn small, its own svg, hidden from screen readers (the words beside it say it) */
const shapeKey = (shape, attrs, r = 4) => el("svg:svg", {viewBox: "0 0 14 14", width: 14, height: 14, "aria-hidden": "true"}, shapeMark(shape, 7, 7.5, r, attrs));
/* a kind's icon, hidden from assistive technology beside the kind's name (util.js icon()); cls: a class of its own */
const kindIcon = (k, cls) => {
  const i = icon(KIND_ICON[k] || KIND_ICON[CAT_OF[k]?.k] || "file-text");
  if (cls) i.classList.add(cls);
  return i;
};
/* the kinds the Timeline shows, by its saved state s (core.js save(), restore()), or as it starts without one: all
   but Insurance claims (they're on Costs); a kind that came after s was saved is shown, but claims */
function savedCats(s) {
  const known = s?.cats ? new Set(s.known || CATS.filter(c => c.k !== "watch").map(c => c.k)) : new Set();
  return new Set([...(s?.cats || []), ...CATS.filter(c => !known.has(c.k) && c.k !== "claim").map(c => c.k)]);
}
/* each lab draw's own results (#470, #905): a result is the draw's that lists the lab event holding its row, by the
   draw's own list, wherever either sits. A row is its result's where it's in a lab event of that result's own import and
   day (drawer.js rowPoint), so the draws listing one of those are the result's: a pull's results whose lab event joins a
   lab day another import made (#899) are that lab day's, not also a C-CDA's of the same date, whose badge counted them
   and whose drawer didn't list them; and a result typed in from an outside lab on a clinic draw's day is its own draw's,
   not the clinic's too (#470). Its search words, its badge and ▲ under a search read them (store.js labDayWords,
   timeline.js tlAbn, palette.js). Of several, the one with a report nearest it in time. A result no draw lists a lab
   event of its import for is its import's own draw's that day, else every draw's that day, as before. draws: [{id, imp,
   ts, at: its reports' times, items: [[time, import]] of the lab events it lists, folded: [[import, time, [series]]] of
   the lab events merged into those (#972: a result whose row one holds, by its import, day and series, is this draw's,
   not its import's other draw's that day)}]; series: lab series, a point's
   import p.imp where several are joined (same.js), else the series'; a result that came twice shown once (same.js
   joinSeries, #825) each of its imports' draws' (p.also), but those whose copy's reports were hidden by hand (p.off,
   #950: on no draw, as no draw's drawer shows them). One the records say the draw of (p.draw: [[import, its draw]],
   server/drawdates.py) is that one's. ts(p) a point's time, day(t) its day. -> Map(draw id ->
   [[series, point]]) */
function labDraws(draws, series, ts, day) {
  const out = new Map(), by = new Map(), held = new Map(), fold = new Map(), add = (m, k, x) => (m.get(k) || m.set(k, []).get(k)).push(x);
  for (const e of draws) {
    out.set(e.id, []); add(by, day(e.ts) + "\u001f" + e.imp, e); add(by, day(e.ts), e);
    for (const k of new Set((e.items || []).map(([t, i]) => day(t) + "\u001f" + i))) add(held, k, e);
    for (const k of new Set((e.folded || []).flatMap(([i, t, names]) => (names || []).map(n => day(t) + "\u001f" + i + "\u001f" + n)))) add(fold, k, e);
  }
  const near = (e, t) => Math.min(...(e.at?.length ? e.at : [e.ts]).map(a => Math.abs(a - t)));
  const pick = (mine, t) => mine.length > 1 ? mine.reduce((a, b) => near(b, t) < near(a, t) ? b : a) : mine[0];
  for (const s of series) for (const p of s.pts) {
    const t = ts(p), d = day(t), imps = [p.imp ?? s.imp, ...(p.also || [])].filter(i => !p.off?.includes(i));
    if (p.off && !imps.length) continue;   // its reports hidden by hand (#950, same.js p.off): on no lab day, in Labs still
    const own = (p.draw || []).filter(([i, id]) => out.has(id) && !p.off?.includes(i)), left = imps.filter(i => !own.some(x => x[0] === i));
    const at = new Set(left.map(i => fold.get(d + "\u001f" + i + "\u001f" + s.name) || held.get(d + "\u001f" + i) || by.get(d + "\u001f" + i))
      .filter(Boolean).map(m => pick(m, t).id).concat(own.map(x => x[1])));
    for (const id of at.size ? at : (by.get(d) || []).map(e => e.id)) out.get(id).push([s, p]);
  }
  return out;
}
/* a row that opens something when clicked, a button to the keyboard and screen readers too (#202): el("div", {class:
   "ov-row", ...pressable(() => openEvent(e))}, …). Its words are its name. A table's row gets a .cell-btn in a cell. */
const pressable = fn => ({role: "button", tabindex: 0, onclick: fn,
  onkeydown: ev => { if ((ev.key === "Enter" || ev.key === " ") && ev.target === ev.currentTarget) { ev.preventDefault(); fn(ev); } }});
/* a setting's or a section's help as the server words it (#280): its first line the hint under the heading, what
   follows a line break (and more, more paragraphs) behind the heading's ⓘ. -> the nodes */
const helpNodes = (help, ...more) => {
  const [line, ...rest] = (help || "").split("\n"), words = [...rest, ...more].filter(Boolean);
  return present(line ? el("p", {class: "hint", text: line}) : null, words.length ? aboutWords(...words) : null);
};
/* (#1173) an Install card's changes not saved (its data-dirty, the group bar's count): its own script's (n) and the
   restart settings drawn in it (restart.js, key "rs"), counted together */
function cardDirty(card, n, key = "own") {
  const c = card.sgDirty ||= {};
  c[key] = +n || 0;
  const t = Object.values(c).reduce((a, b) => a + b, 0);
  if (t) card.setAttribute("data-dirty", t); else card.removeAttribute("data-dirty");
}
/* (#1119) Install's rows of what can't be changed there, the same on every card: never a control that looks
   changeable. factRow: a read-only fact, its value as text (a code chip only for what's worth copying), "Set by: …"
   under it where something sets it (text or nodes: a link to where it's changed); env: its variable, for one of the
   container's own (#1158: the published receiver port; every server setting is changed on the page). envTag: [a space,
   the tag], the tag (.env) unindented where it wraps under its name, on a phone. envRow (#1158, opt-in): one the
   server's environment manages (the sign-in provider's fields, the notification token: server/config.py's MANAGED),
   from its card's answer ({key, label, help, env}): its value as text (value: nodes, else st.value), "Managed by the
   environment: VAR" on its name's line (head: the name's [tag, attrs]), its own help (helpId: an id for it), more
   under the value, and where it's changed (at: where this install's settings are); attrs, the row's own. -> the row */
const envTag = name => [" ", el("span", {class: "tag env", text: "Set in .env: " + name})];
const envRow = (st, at, {value = String(st.value), head = ["p", {class: "set-row-name"}], help = st.help, helpId, more, attrs} = {}) => setRow(
  present(el(...head, st.label, " ", el("span", {class: "tag env", text: "Managed by the environment: " + st.env})), helpId ? el("div", {id: helpId}, helpNodes(help)) : helpNodes(help)),
  present(el("p", {}, value), more, el("p", {class: "hint", text: `Changed where it's set (${at}), or taken out there to change it here.`})),
  {"data-key": st.key, "data-env": st.env, ...attrs});
const factRow = (name, help, value, by, env) => setRow([el("h3", {class: "sub"}, name, env ? envTag(env) : null), el("p", {class: "hint", text: help})],
  present([value].flat(2).map(v => typeof v === "string" ? el("p", {text: v}) : v), by ? el("p", {class: "hint"}, "Set by: ", by, ".") : null));
/* a small menu of a row's actions (Settings' ordered lists, Admin's accounts, #287): its ⋯ button opens it by touch,
   mouse or keyboard (Enter, Space or the down arrow; then the arrow keys, and Escape to close it: the app's one menu,
   SgNav.menu in nav.js). entries: [{text, run, danger}], a null for a line between two; act: the button's
   data-act; cls: the menu's class ("set-more": shown only on a phone, in Settings' lists). -> the menu */
let rowMenus = 0;
function rowMenu(label, entries, act, cls = "set-more") {
  const id = "rowMenu" + (++rowMenus);
  const btn = el("button", {class: "btn small set-more-btn", type: "button", "data-act": act, "aria-label": label,
    "aria-haspopup": "menu", "aria-expanded": "false", "aria-controls": id}, icon("ellipsis"));
  const items = entries.map(e => e ? el("button", {class: "menu-item" + (e.danger ? " danger" : ""), role: "menuitem", type: "button", tabindex: "-1",
    text: e.text, onclick: () => { m.close(); e.run(); }}) : el("div", {class: "menu-sep", role: "separator"}));
  const list = el("div", {class: "menu-list", id, role: "menu", "aria-label": label}, ...items);
  const m = SgNav.menu({btn, list, wrap: el("div", {class: "menu " + cls}, btn, list)});
  return m.wrap;
}
/* the danger zone (#287, app.css .danger-zone): what can't be undone, deleting a profile (profile-card.js) or removing
   an account (admin.js), in one red-edged box of its own under the settings, not a row among them. A setting row: its
   title and why on the left; on the right o.pick (Admin's choice of account) or a button, o.open ("Delete profile…"),
   that opens the rest: what goes (o.says(name), nodes), what to do first (o.first(name): Export everything first), and
   the name to type exactly before its red button, o.action, does o.run(typed), which throws to say why not (the server
   checks the name again). -> {node, show(name, {focus}), hide(), msg}: show(name) opens it for that name, focus on the
   box to type it in unless focus is false, the whole of it brought into view (its red button too, clear of a phone's
   tabs); msg says how it went, under it. While it runs, focus waits in the box (#493: the red button turns itself off),
   so it's there still once a question asked meanwhile closes, or the run fails and msg says why */
let dangerZones = 0;
function dangerZone(o) {
  const id = "dz" + (++dangerZones), typed = el("input", {id: id + "Name", autocomplete: "off", autocapitalize: "none", spellcheck: "false"});
  const go = el("button", {class: "btn danger", type: "button", text: o.action, disabled: true});
  const said = el("div", {class: "dz-says"}), first = el("div", {class: "dz-first"}), lbl = el("label", {for: typed.id});
  const msg = el("p", {class: "msg dz-msg"});
  const body = el("div", {class: "dz-body", id: id + "Body", hidden: true}, said, first, el("div", {class: "dz-name"}, lbl, typed), go);
  let name = null, busy = false;
  const ready = () => { go.disabled = busy || name == null || typed.value.trim() !== name; };
  typed.oninput = ready;
  typed.onkeydown = ev => { if (ev.key === "Enter" && !go.disabled) { ev.preventDefault(); go.click(); } };
  go.onclick = async () => {
    if (document.activeElement === go) typed.focus({preventScroll: true});
    busy = true; ready(); sayIn(msg, "");
    try { await o.run(typed.value); }
    catch (e) {
      sayIn(msg, e.message, true);
      // still in the zone: the box, open still, else what's left of it (o.run may have closed it: the account gone)
      if (!node.contains(document.activeElement)) (body.hidden ? node.querySelector("select, .dz-open") : typed)?.focus();
    }
    finally { busy = false; ready(); }
  };
  const open = o.open ? el("button", {class: "btn dz-open", type: "button", text: o.open, "aria-expanded": "false", "aria-controls": body.id,
    onclick: () => body.hidden ? show(o.name) : hide()}) : null;
  function show(n, {focus = true} = {}) {
    name = n; typed.value = ""; lbl.textContent = `Type ${n} to confirm`;
    said.replaceChildren(...[].concat(o.says(n)).map(x => typeof x === "string" ? el("p", {text: x}) : x));
    first.replaceChildren(...[].concat(o.first ? o.first(n) : []));
    first.hidden = !first.childElementCount;
    body.hidden = false; open?.setAttribute("aria-expanded", "true"); sayIn(msg, ""); ready();
    if (focus) typed.focus({preventScroll: true});
    // all of it in view, clear of the top bar and a phone's tabs (html's scroll-padding); taller than the room there
    // is, its foot (the red button) at the room's foot. Focus left where it was (its picker, #499: it opened out of
    // sight on a phone), the picker in view too: the whole zone, else from the picker down
    const pad = getComputedStyle(document.documentElement), room = innerHeight - parseFloat(pad.scrollPaddingTop) - parseFloat(pad.scrollPaddingBottom);
    const whole = focus ? body : node, fits = whole.getBoundingClientRect().height <= room;
    (fits ? whole : focus ? go : node.firstElementChild).scrollIntoView({block: fits ? "nearest" : focus ? "end" : "start", behavior: smoothly()});
  }
  function hide() { body.hidden = true; open?.setAttribute("aria-expanded", "false"); name = o.open ? o.name : null; typed.value = ""; ready(); }
  const node = el("section", {class: "danger-zone", "aria-labelledby": id + "Title"},
    setRow([el("h3", {class: "sub", id: id + "Title", text: o.title}), o.hint ? el("p", {class: "hint", text: o.hint}) : null], o.pick || open),
    body, msg);
  return {node, show, hide, msg};
}
/* focus on where a link went (a menu's, sharing.html#sec-tabs from Edit tabs…, or the palette's): in a part still being
   drawn for the profile shown (inert and busy till then, settings.js busyPart; on a page's first draw too) focus() does
   nothing, so it's given once that part is drawn; not if focus has moved meanwhile, t has gone, or 10 s have passed */
function focusDrawn(t, opts) {
  if (!t.closest("[inert]")) return void t.focus(opts);
  const from = document.activeElement, ob = new MutationObserver(() => {
    if (!t.isConnected || document.activeElement !== from) ob.disconnect();
    else if (!t.closest("[inert]")) { ob.disconnect(); t.focus(opts); }
  });
  ob.observe(document.body, {attributes: true, subtree: true, attributeFilter: ["inert"]});
  setTimeout(() => ob.disconnect(), 10000);
}
/* focus once a row's action has taken its control away (#493: Remove, Revoke, Sign out): the same control in the row
   now in its place (the next one), else in the nearest before it, else fallback (a heading, made focusable; a card's
   heading said only, its card alone in its group, gives way to the page's, sidebar.js), in view. rows: the rows as
   drawn now; i: where the row was among them; sel: the control in a row */
function focusNear(rows, i, sel, fallback) {
  const near = [...rows.slice(i), ...rows.slice(0, i).reverse()].map(r => r.querySelector(sel)).find(x => x && !x.disabled);
  const to = near || (fallback?.classList.contains("vh") && document.getElementById("groupTitle")) || fallback;
  if (!to) return;
  if (!near && to.matches("h1, h2, h3, h4")) to.tabIndex = -1;
  to.focus({preventScroll: true});
  to.scrollIntoView({block: "nearest"});
}
/* a row removed elsewhere (#524: another tab, another device or another admin; its row stayed, what the server said
   out of sight): once the list is drawn again without it (rows, as now), that said where it was, a line across a
   table (tr.row-msg) or before the next row, else in box once none is left; focus as focusNear puts it, both in view.
   The list's next drawing, or its next reply (a .row-msg's), takes it away. Focus that bringing the line into view
   leaves out of sight (#532: the card's heading, far above the last ownerless profile's line on a phone) goes to the
   line itself, as it does with no fallback once none of the rows has sel left (#1119: People's heading, in sight, was taken) */
function goneSay(rows, at, text, sel, fallback, box) {
  const m = el("p", {class: "msg bad"}), near = rows[at] || rows[at - 1];
  const line = near?.matches("tr") ? el("tr", {class: "row-msg"}, el("td", {colspan: near.cells.length}, m)) : (m.classList.add("row-msg"), m);
  rows[at] ? rows[at].before(line) : near ? near.after(line) : box.prepend(line);
  sayIn(m, text, true);
  focusNear(rows, at, sel, fallback);
  line.scrollIntoView({block: "nearest"});
  if (!fallback && !rows.some(r => r.querySelector(sel))) { m.tabIndex = -1; m.focus({preventScroll: true}); return; }   // (no place left: the line itself, #532)
  // (within a pixel: what's scrolled to the bar's foot can sit a fraction over it, the scroll rounded to a whole pixel;
  // Settings' Install, #991, where a line above made its rows' places fractional)
  const r = document.activeElement.getBoundingClientRect(), pad = getComputedStyle(document.documentElement);
  if (r.top < parseFloat(pad.scrollPaddingTop) - 1 || r.bottom > innerHeight - parseFloat(pad.scrollPaddingBottom) + 1) { m.tabIndex = -1; m.focus({preventScroll: true}); }
}
/* An empty state (#199): one sentence saying what would appear here, and the one next step, a link ({href, text}) or
   a button ({onclick, text}); none (null) for someone who can't take it. tag: "div" for a whole card's place, "li"
   inside a list. The records tabs, the Sources and Sharing lists and the journal use it. */
const emptyState = (what, next, {tag = "div", cls = "card"} = {}) => el(tag, {class: `${cls} empty-state`.trim()}, el("p", {text: what}),
  next ? el(next.href ? "a" : "button", {class: `btn primary empty-next ${/\bcard\b/.test(cls) ? "large" : "small"}`, href: next.href, type: next.href ? null : "button", text: next.text, onclick: next.onclick}) : null);
/* the one Copy (#495), for every value there is to copy: a small button named for it ("Copy the upload address", what
   = "the upload address"). Copied, it says "Copied" on itself and to a screen reader, and "Copy" again after 2 s.
   Where the browser keeps the clipboard from the page (plain HTTP) or refuses, it selects the value instead (sel: the
   field or the element showing it) and says so, "Selected" on itself and "Selected: press Ctrl+C or ⌘C to copy it."
   aloud; with no sel (your menu's details for a bug report, #1733: nothing was selected), the value is shown selected
   in a field of its own, in the app's dialog that says so. text: the value, or a function giving it when pressed. Its
   size: small beside a value shown as text, a field's height beside a field (sel an input, #352). -> the button */
function copyBtn(text, {what = "it", sel = null, copied = null} = {}) {   // copied: called once it's on the clipboard
  const b = el("button", {class: `btn${sel?.tagName === "INPUT" ? "" : " small"} copy-btn`, type: "button", text: "Copy", "aria-label": `Copy ${what}`});
  let back = null;
  b.onclick = async () => {
    let said = "Copied.";
    try {
      if (!navigator.clipboard) throw new Error("no clipboard here");
      await navigator.clipboard.writeText(typeof text === "function" ? text() : text);
      b.textContent = "Copied";
      copied?.();
    } catch (e) {
      if (sel && typeof sel.select === "function") { sel.focus(); sel.select(); } else if (sel) getSelection().selectAllChildren(sel);
      else {
        const f = el("textarea", {class: "copy-field", readonly: "", rows: 3, "aria-label": what.replace(/^\w/, c => c.toUpperCase())});
        f.value = typeof text === "function" ? text() : text;
        ask({title: `Copy ${what}`, message: [f, "It's selected: press Ctrl+C or ⌘C to copy it."], action: "Done", cancel: null, field: f, shows: true});
        f.select();
      }
      b.textContent = "Selected"; said = "Selected: press Ctrl+C or ⌘C to copy it.";
    }
    announce(said);
    clearTimeout(back); back = setTimeout(() => { b.textContent = "Copy"; }, 2000);
  };
  return b;
}
/* a line of text with each date in it kept on one line (#330), so a tile's "▼ −0.03 since Aug 18, 2026" never leaves
   its year alone below: the text as parts for el(), a date in a <span class="nw">, its textContent unchanged. The
   app's three date formats (dates.js): "Aug 18, 2026", "18 Aug 2026" and "2026-08-18", and "as of" kept as one too
   (#339; the line may break before the date, never between "as" and "of": with it, a date was wider than a narrow
   tile). Each date is anchored: no digit or point before its day, nothing more of a date after its year, and a
   month's short name a word of its own, two letters or more ("ag.", "Aug", "marras", "szept.", #345), a point after a
   day allowed ("18. Aug. 2026"), so "0.03 since 2026-08-18" keeps
   only the date together, never "03 since 2026". A comma right after a date stays with it (#515: Chrome broke the
   line before it, ", 8:37 AM", where a date and its time are one). A time keeps its AM or PM as dates.js writes it
   (#517: a no-break space, on every page, keepDates or not) */
/* a number as the pages write one: whole from 100, one place from 10, else two, trailing zeros dropped ("13.1", "0.04");
   in core.js before #1540, here so units.js has it on every page that loads it (Settings, Sharing, a share link's) */
const fmtNum = v => Math.abs(v) >= 100 ? v.toFixed(0) : Math.abs(v) >= 10 ? (+v.toFixed(1)).toString() : (+v.toFixed(2)).toString();
/* the characters a PDF's fonts show otherwise, and the lines they're in, said before it's printed (the emergency card's,
   #1192, #1220; the visit summary's and a lab day's: server/pdfdoc.said); "" with none */
const pdfCharsSaid = ({pdfChanged: ch = [], pdfLines: ls = [], pdfMore: more = 0}) => !ch.length ? "" : "The PDF's fonts can't show every character: "
  + ch.map(x => `“${x.char}” prints as ${x.prints ? `“${x.prints}”` : "nothing"}`).join(", ") + "."
  + (ls.length ? ` The line${ls.length === 1 ? "" : "s"} with them: ` + ls.map(x => `${x.part}: “${x.text}” prints as “${x.prints}”`).join("; ") + (more ? `; and ${more.toLocaleString("en-US")} more` : "") + "." : "");
const keepDates = s => String(s).split(/((?<!\p{L})as of(?!\p{L})|(?:(?<![\d.])\d{4}-\d{2}-\d{2}(?![-\d])|(?<![\d.])\d{1,2}\.? \p{L}{2,}\.? \d{4}(?![-\d])|(?<!\p{L})\p{L}{2,}\.? \d{1,2}, \d{4}(?![-\d])),?)/u)
  .map((t, i) => i % 2 ? el("span", {class: "nw", text: t}) : t).filter(t => t !== "");
/* a tile's change in words (#298, #623): "↑ 5.3 lb", "↓ 0.2", or "no change" where its size is written as nothing (m,
   as the tile writes it; u its unit). Never ▲ / ▼, which mark a result's own flags (#301) */
const chgWords = (d, m, u = "") => +String(m).replace(/[^\d.]/g, "") === 0 ? "no change" : `${d > 0 ? "↑" : "↓"} ${m}${u}`;
/* (#1063) the options of a request the page makes on its own, not its person (a poll, a background refresh): marked so
   the server doesn't count it as use (main.py _session), and idle sign-out ends a sign-in left open on a page that
   polls. Every poll and background refresh asks with these: api(path, background()), or background(opts) */
const background = (opts = {}) => ({...opts, headers: {"X-Sanguity-Background": "1", ...opts.headers}});
/* (#1400) an action refused because the sign-in has ended, with something chosen or typed still on the page: what to do
   next (again), the sign-in opened in a new tab so nothing here is lost; signedOutToast, where there's no line for it */
const signedOutSaid = again => ["Your sign-in has ended. ", el("a", {href: "login.html", target: "_blank", rel: "noopener", text: "Sign in again in a new tab"}), `, then ${again}`];
const signedOutToast = () => toast("Your sign-in has ended. Sign in again in a new tab, then try again.",
  {action: "Sign in", onAction: () => { window.open("login.html", "_blank", "noopener"); }});
/* (demo mode) a hint, per browser, that this install is a read-only demo: nav.js sets it each time /api/me answers, for what runs
   before or apart from that answer (the dates, the theme). It never grants anything: the server decides every refusal */
function sgDemo() { try { return localStorage.getItem("sg-demo") === "1"; } catch { return false; } }
function sgDemoSet(on) { try { on ? localStorage.setItem("sg-demo", "1") : localStorage.removeItem("sg-demo"); } catch { /* storage blocked */ } }
/* (#1129) the records of profile pid whose documents' text (a scan's, read by text recognition, or a PDF's own) has
   q, all of it, as the Timeline's search finds an event's words: a promise of a Set of their ids, from the server, asked
   in a request's body so what's searched is in no address. The last 30 kept; one that couldn't be asked, not kept.
   Asked again (docsFoundAgain, which every copy of an answer is kept under: DOCS_GEN) once the records change or a text
   is read (documents.js), and a few seconds after an answer given while a text was still being read.
   words (documents.js docTextHits): what it makes of the answer to a search for each word on its own instead */
const DOCS_FOUND = new Map();
let DOCS_GEN = 0;
function docsFound(pid, q, words = null) {
  const k = (words ? "w" : "") + pid + " " + q, made = words || (j => new Set(j.events || []));
  if (!DOCS_FOUND.has(k)) {
    DOCS_FOUND.set(k, api(`profiles/${pid}/documents/search`, {method: "POST", body: JSON.stringify(words ? {q, snippets: true} : {q}), reads: true})
      .then(r => r.ok ? r.json() : Promise.reject()).then(j => { if (j.reading) setTimeout(docsFoundAgain, 5000); return made(j); }, () => { DOCS_FOUND.delete(k); return made({}); }));
    if (DOCS_FOUND.size > 30) DOCS_FOUND.delete(DOCS_FOUND.keys().next().value);
  }
  return DOCS_FOUND.get(k);
}
function docsFoundAgain() { DOCS_FOUND.clear(); DOCS_GEN++; }

/* A whole-value setting (a list, a map) saved as the page made it from the value it read (read), which the server
   refuses (409) if the setting holds another by then: a change made in another tab or by someone else (#923). One save
   of a setting at a time from this page (#956), and one made while another of this page's is still on its way is sent
   with what that one saves, not the read from before it: a second tick made before the first is answered goes on from
   the first. -> the Response, as api() gives it */
const WHOLE = new Map();   // path -> {q: the saves on their way, n: how many, value: what the last of them saves}
function saveWhole(path, value, read, opts = {}) {
  const s = WHOLE.get(path) || {q: Promise.resolve(), n: 0, value: undefined};
  WHOLE.set(path, s);
  const was = s.n ? s.value : read;
  s.n++; s.value = value;
  const run = s.q.then(() => api(path, {method: "PUT", body: JSON.stringify({value, was}), ...opts})).finally(() => { s.n--; });
  s.q = run.catch(() => {});
  return run;
}

/* A unit as people write it (#1103), the one rule for every unit shown: the codes reports carry (UCUM) said as on a
   lab printout: "10*3/uL" and "x10E3/uL" are 10³/µL, "mm[Hg]" mmHg, "[in_i]" in, "Cel" °C, "{beats}/min" beats/min,
   "kg/m2" kg/m², "umol/L" µmol/L. Only how it's written changes, never what it is ("U/L", enzyme units, stays).
   Applied as each page reads its records (store.js, share.js, summary.js; unitsSaid: every "unit" in what came),
   and where a unit comes on its own (the import review, Settings' lists). The server says units the same way where it
   writes them out itself (server/units.py said: the visit summary's PDF), test_units.py holding the two alike. */
const UNIT_SUP = {"-": "⁻", 0: "⁰", 1: "¹", 2: "²", 3: "³", 4: "⁴", 5: "⁵", 6: "⁶", 7: "⁷", 8: "⁸", 9: "⁹"};
function unitSaid(u) {
  if (typeof u !== "string" || !u) return u;
  if (/^cel$/i.test(u.trim())) return "°C";
  return u.replace(/\[deg([FC])\]/gi, (_, x) => "°" + x.toUpperCase())
    .replace(/\[([^\]_]+)(?:_[^\]]*)?\]/g, "$1").replace(/\{([^}]*)\}/g, (_, x) => x.replace(/_/g, " "))
    .replace(/(?<![A-Za-z\d.])(?:x\s*)?10\s*(?:\*|\^|e)\s*(-?\d+)/gi, (_, n) => "10" + [...n].map(c => UNIT_SUP[c]).join(""))
    .replace(/(?<![A-Za-z])u(?=(?:g|mol|L|l|IU|U|eq|m)\b)/g, "µ")
    .replace(/(?<![A-Za-z])([cm]?m)([23])(?!\d)/g, (_, m, n) => m + UNIT_SUP[n]);
}
function unitsSaid(x) {   // every "unit" in what a page read (an object or a list, however deep), in place
  if (Array.isArray(x)) for (const v of x) unitsSaid(v);
  else if (x && typeof x === "object") for (const [k, v] of Object.entries(x)) {
    if (k === "unit" && typeof v === "string") x[k] = unitSaid(v); else if (v && typeof v === "object") unitsSaid(v);
  }
  return x;
}
/* (#1695) " (unit)" to follow a lab's name where a list, picker, chart or table names it with its unit, or "" where it
   has no unit or its name ends with that unit in brackets already (lab-aliases.json's "Band neutrophils (%)", in %:
   said once), letter case, spacing and µ/u aside ("Creatinine (umol/L)" in µmol/L). The server's units.unit_after is
   the same rule, for the visit summary's PDF (tests/fixtures/unit-after.json holds the two alike) */
const unitNorm = u => String(u).toLowerCase().replace(/[µμ]/g, "u").replace(/\s+/g, "");
const unitAfter = (name, unit) => {
  const u = typeof unit === "string" ? unit.trim() : "", n = String(name ?? "").trimEnd(), i = n.lastIndexOf("(");
  return u && !(n.endsWith(")") && i >= 0 && unitNorm(n.slice(i + 1, -1)) === unitNorm(u)) ? ` (${unit})` : "";
};

/* The Overview's key-lab tiles (#36), shared by the Overview and the Settings preview: the chosen labs this profile
   has results for, in order. While the choice is still the default list and fewer than half of it (or of six) has
   results here, the profile's most-measured labs fill as many tiles, so a new profile needs no setting. */
const mostMeasured = series => series.filter(s => s && !s.watch && s.pts && s.pts.length)
  .sort((a, b) => b.pts.length - a.pts.length || a.name.localeCompare(b.name)).map(s => s.name);
function keyLabTiles(chosen, series, isDefault) {
  const has = new Set(series.filter(s => s && !s.watch && s.pts && s.pts.length).map(s => s.name));
  const out = chosen.filter(n => has.has(n));
  if (isDefault && out.length < Math.min(6, Math.ceil(chosen.length / 2)))
    for (const n of mostMeasured(series)) { if (out.length >= chosen.length) break; if (!out.includes(n)) out.push(n); }
  return out;
}

/* Labs grouped by panel (#279), the one grouping wherever labs are listed: the Labs list, its charts and heatmap, the
   Overview's key-lab tiles and Settings' lists of labs, so a lab is under the same panel everywhere. labGroups(labs,
   series) -> [{panel, labs}]: labs are names or series, kept as given (a lab in two units is two series of one name,
   joinSeries in same.js, and each keeps its own place, #438), in the order given, under the panel their name came in;
   the panels in the order of their first lab, then "Other": the labs with no panel, or alone in theirs here (a test
   drawn on its own, like Magnesium, whose "panel" is the test). series: the profile's labs, [{name, panel, watch}];
   the records page's SERIES, else Settings' LABS. A name's panel is the first one it came with, as joinSeries keeps
   it. */
const LAB_OTHER = "Other";
function labGroups(labs, series = typeof SERIES !== "undefined" ? SERIES : typeof LABS !== "undefined" ? LABS : []) {
  const panelOf = new Map(), size = new Map(), by = new Map();
  for (const s of series) if (s && !s.watch && !panelOf.has(s.name)) panelOf.set(s.name, s.panel || "");
  for (const p of panelOf.values()) size.set(p, (size.get(p) || 0) + 1);
  for (const x of labs) {
    const p = panelOf.get(typeof x === "string" ? x : x.name), g = p && size.get(p) > 1 ? panelName(p) : LAB_OTHER;
    if (!by.has(g)) by.set(g, []);
    by.get(g).push(x);
  }
  const other = by.get(LAB_OTHER); by.delete(LAB_OTHER);
  return [...by].map(([panel, labs]) => ({panel, labs})).concat(other ? [{panel: LAB_OTHER, labs: other}] : []);
}
/* (#1332) the name a lab series n is shown by, one order of choice on every page, as the server's PDFs and share links
   give it (importers/common.py display_name): the name the user gave it (nick: Settings → Names, labNicknames; one
   equal to n is the name in the records), else Sanguity's name for it (built: the records' labNames, lab-aliases.json's
   display), unless that reads as a name the user gave another lab (looseSame), else n. Only a map's own entries, and
   only text that isn't blank: a series named "constructor" is shown as "constructor" */
const ownText = (m, n) => m && typeof m === "object" && Object.prototype.hasOwnProperty.call(m, n) && typeof m[n] === "string" && m[n].trim() ? m[n] : null;
const looseKey = s => String(s).toLowerCase().replace(/[^\p{L}\p{N}]/gu, "");
/* two names that read as one: the same letters and digits, letter case and the rest aside ("Eosinophils %" and "Eosinophils (%)") */
const looseSame = (a, b) => looseKey(a) === looseKey(b);
const NICK_LOOSE = new WeakMap();   // a nickname map -> {sig: its names joined, set: them as looseKey has them}
const nickLoose = nick => {
  if (!nick || typeof nick !== "object") return new Set();
  const sig = Object.values(nick).join("\u0000"), had = NICK_LOOSE.get(nick);   // (worked out again once the map changes)
  if (had && had.sig === sig) return had.set;
  const set = new Set(Object.keys(nick).map(k => ownText(nick, k)).filter(Boolean).map(looseKey));
  NICK_LOOSE.set(nick, {sig, set});
  return set;
};
function labNameShown(n, nick, built) {
  const own = ownText(nick, n);
  if (own !== null) return own;
  const b = ownText(built, n);   // (n has no name of the user's here, so each one in nickLoose is another lab's)
  return b !== null && !nickLoose(nick).has(looseKey(b)) ? b : n;
}
/* (#1333) Sanguity's name for lab series n as labNameShown would show it were n's own entry in nick taken away, or
   null: what the rename form (rename.js) offers as "Use Sanguity's name" */
function labBuiltName(n, nick, built) {
  const b = ownText(built, n);
  if (b === null) return null;   // (the records' labNames: only one other than n, spacing aside)
  const k = looseKey(b), others = nick && typeof nick === "object" ? Object.keys(nick).filter(x => x !== n) : [];
  return others.some(x => { const v = ownText(nick, x); return v !== null && looseKey(v) === k; }) ? null : b;
}
/* (#1335) whether the user renamed lab series n: nick (labNicknames) has a name of its own for it that reads neither as
   n nor as Sanguity's name for it (looseSame; built: the records' labNames), so a default Names entry ("Platelet
   Count": "Platelets") is no rename. Sanguity's name isn't a rename: only a user's rename puts the name in the records
   beside the name, in a tip or in screen-reader text (the chart's header, its tooltip, a tile, the heatmap, Labs'
   list, Settings' lists); the lab panel, the rename form, the drawer and the palette say it for Sanguity's names too,
   where it helps. As the server's importers/common.py renamed has it (a share link's "renamed") */
const labRenamed = (n, nick, built) => {
  const own = ownText(nick, n), b = ownText(built, n);
  return own !== null && !looseSame(own, n) && (b === null || !looseSame(own, b));
};
/* (#1335) the name a drawer row is shown by: the row reported as n, a result of series sn (its chart, which the row
   opens and its pencil renames; sn is n for a row with no series), named as that chart is (labNameShown's for sn).
   One exception, as the drawer showed before: with no name of the user's for sn, the user's name for n, a Names entry
   for a report's own name, unless n is itself a lab charted here (charted(n)), whose name is another chart's. Never
   the row's own Sanguity name in its chart's place ("Creatinine serum" for a row "CREATININE SERUM" in Creatinine):
   the drawer says the report's name beside it instead */
function labRowShown(sn, n, nick, built, charted = () => false) {
  const theirs = n !== sn && ownText(nick, sn) === null && !charted(n) ? ownText(nick, n) : null;
  return theirs ?? labNameShown(sn, nick, built);
}
/* a panel's name as it's read wherever it's shown (#441), the panel given by labGroups, the Timeline and the drawer:
   one that came in capitals in sentence case, its abbreviations kept (#451, #458): a word of four letters or fewer is
   kept as written unless it's one of LAB_WORDS (the common short words: "TYPE AND SCREEN" -> "Type and screen"), and
   so is a word with a digit, whose parts in LAB_WORDS alone are recased ("25-hydroxy", "COVID-19"); a hyphened one is
   read part by part ("D-dimer", "NT-PROBNP"); a longer word is recased when it reads as one: a vowel, after
   consonants a word can start with, and no three consonants at its end that a word can't end in ("PROBNP" stays). "W/O" is one word. "IRON AND TIBC" ->
   "Iron and TIBC", "SED RATE (ESR)" -> "Sed rate (ESR)", "CBC W/O DIFF" -> "CBC w/o diff", "ACTH". One in mixed case
   as it came. The server recases a lab name the list doesn't know by a port of it (common.panel_name, #1334):
   change both, with tests/fixtures/lab-name-tidy.json's vectors */
const LAB_WORDS = new Set(("AND OR OF WITH W/ W/O TO FOR IN ON BY NO PLUS ONLY SED RATE TIME IRON UREA FREE CELL RED GAS " +
  "ACID URIC DIFF QUAL TEST BODY MASS ZINC LEAD BONE SWAB REACTIVE HYDROXY SPECIFIC TYPE DRUG GAP AUTO MONO GRAM HIGH LOW " +
  "COMP HEP VIT MAG PHOS FLU PREG BETA PAP TOX LOAD CORD BASE FAST HOUR SITE SKIN BILE STOOL").split(" "));
const labWordy = w => /^(?:[^AEIOUY]|[BCDFGKPT][LR]|[CPTW]H[LR]?|S[CKPT]?[LRH]?|S[MNQW]|[DST]W|WR|[GKP]N|P[ST]|RH)?[AEIOUY]/.test(w)
  && !/[^AEIOUYHLRST]{3}$/.test(w);
const panelPart = w => LAB_WORDS.has(w) || w.length > 4 && labWordy(w) ? w.toLowerCase() : w;
const panelWord = t => { const w = t.replace(/\/$/, "");
  return (LAB_WORDS.has(t) || LAB_WORDS.has(w) ? w.toLowerCase() : /\d/.test(w) ? w.replace(/[A-Z]+/g, x => LAB_WORDS.has(x) ? x.toLowerCase() : x)
    : w.replace(/[A-Z]+/g, panelPart)) + t.slice(w.length); };
const panelName = p => /[a-z]/.test(p) ? p : p.replace(/W\/O\b|[A-Z0-9]+(?:-[A-Z0-9]+)*\/?/g, panelWord)
  .replace(/^([^A-Za-z0-9]*)([a-z])/, (m, a, c) => a + c.toUpperCase());
/* a lab day's line under its title, its panels as Labs names them (#451; store.js, for the Timeline, its tips and the
   Overview's Recent): the importers join them with ", ", and a name can hold one ("VITAMIN D, 25-HYDROXY"), so one
   its results came under (their records' titles) is taken whole. The importers cut it at a whole name, with "…"
   (#458); one cut before that at 160 characters, mid-name, has that name left out for the "…" */
function labDaySub(e) {
  const known = (DATA.details[e.id]?.ids || []).map(i => byId.get(i)?.title).filter(Boolean).sort((a, b) => b.length - a.length), out = [];
  for (let s = e.sub; s; ) {
    const k = known.find(x => s.startsWith(x) && (s.length === x.length || s.startsWith(", ", x.length))) || s.split(", ")[0];
    out.push(k === s && e.sub.length === 160 && !known.includes(k) && !k.endsWith("…") ? "…" : panelName(k)); s = s.slice(k.length + 2);
  }
  return out.join(", ");
}
/* a lab day's title once its results are in (the drawer, #458): its values counted, as its Results fact counts them,
   for a day an importer titled by its reports before #458 ("3 lab results" over 12 values) */
function labDayTitle(e, title = e.title) {
  const rs = (DATA.details[e.id]?.ids || []).map(i => DATA.details[i]);
  if (!rs.length || !rs.every(r => r && r.rows)) return title;
  const n = rs.reduce((a, r) => a + r.rows.length, 0);
  return title.replace(/^\d+ lab results?(?= · |$)/, `${n} lab result${n === 1 ? "" : "s"}`);
}

async function passkeyCreate(o) {
  const c = await navigator.credentials.create({publicKey: {...o, challenge: b64u.dec(o.challenge),
    user: {...o.user, id: b64u.dec(o.user.id)}, excludeCredentials: _creds(o.excludeCredentials)}});
  return {id: c.id, rawId: b64u.enc(c.rawId), type: c.type, clientExtensionResults: c.getClientExtensionResults(),
    response: {clientDataJSON: b64u.enc(c.response.clientDataJSON), attestationObject: b64u.enc(c.response.attestationObject),
      transports: c.response.getTransports ? c.response.getTransports() : []}};
}
function passkeySignalAccepted(rpId, userId, ids) {
  try { if (PublicKeyCredential.signalAllAcceptedCredentials) PublicKeyCredential.signalAllAcceptedCredentials({rpId, userId, allAcceptedCredentialIds: ids}).catch(() => {}); } catch (e) {}
}
/* viewTitle(title, say): the browser tab's title for what's shown ("Labs · Ben" → "Labs · Ben · Sanguity"), and,
   when say is given, those words said politely: for a view changed by a link (the records tabs' too, #1075) or a
   button elsewhere, which a screen reader wouldn't otherwise (reliably) mention */
function viewTitle(title, say) {
  document.title = title ? `${plainText(title)} · ${sgBrand()}` : sgBrand();
  if (say) announce(say);
}
/* (#1159) this server's name (Settings → General → This server), from /api/me (nav.js): after "Sanguity" in the
   browser's title, and in the top bar after the brand's word (hidden with it where the bar is narrow) */
let SG_INSTANCE = null;
const sgBrand = () => SG_INSTANCE ? `Sanguity · ${SG_INSTANCE}` : "Sanguity";
function sgInstance(name) {
  if (name !== undefined) SG_INSTANCE = name || null;
  document.title = document.title.replace(/(^|· )Sanguity(?: · .*)?$/, (_, lead) => lead + sgBrand());
  const word = document.querySelector("header.topbar .brand-word");
  if (!word) return;
  word.querySelector(".brand-inst")?.remove();
  if (SG_INSTANCE) word.append(el("small", {class: "brand-inst", text: ` · ${SG_INSTANCE}`}));
}
/* scrollTo/scrollIntoView's behavior: "smooth", unless the person asked for less motion (CSS can't turn off a
   script's smooth scroll; app.css turns off the transitions) */
const smoothly = () => matchMedia("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth";
/* "Skip to content": the first thing Tab reaches on a page with a top bar, shown while it has focus. It moves focus
   to the page's <main> without changing the address (the records tabs and the sidebars' groups live there). */
(() => {
  const bar = document.querySelector("body > header"), main = document.querySelector("main");
  if (!bar || !main) return;
  main.id ||= "content";
  document.body.prepend(el("a", {class: "skip-link", href: "#" + main.id, text: "Skip to content", onclick: ev => {
    ev.preventDefault();
    main.tabIndex = -1;
    main.focus({preventScroll: true});
    if (main.getBoundingClientRect().top < 0) main.scrollIntoView();
  }}));
})();
/* A table's column names on its cells (#320): on a phone an .acct .tbl hides its header row and each row is a little
   card (app.css), so each cell shows its column's name before its value instead, from data-label (td::before).
   labelCells(table) copies the names; a cell under an empty heading (a row's buttons), spanning columns or with
   nothing in it gets none. The names are the head's last row (a share link's history has its test's name above, #491).
   It's run here for every table.tbl on the account pages as it's drawn or redrawn, so no page labels its own.
   A heading named for screen readers only (thHidden: a row's buttons, "Actions", #1075: axe's empty-table-header) is
   an empty one here: never shown on its cells. thOf(h): a column's heading, "" a row's buttons' */
const thHidden = text => el("th", {}, el("span", {class: "vh", text}));
const thOf = h => h ? el("th", {text: h}) : thHidden("Actions");
function labelCells(table) {
  const top = table.tHead && table.tHead.rows[table.tHead.rows.length - 1];
  const heads = top ? [...top.cells].flatMap(th => Array(th.colSpan).fill(th.colSpan > 1 || th.querySelector(":scope > .vh:only-child") ? "" : th.textContent.trim())) : [];
  for (const body of table.tBodies) for (const row of body.rows) {
    let col = 0;
    for (const c of row.cells) {
      const name = c.colSpan === 1 && c.tagName === "TD" && (c.textContent.trim() || c.querySelector("input, select, textarea, button, img, svg"))
        ? heads[col] || "" : "";
      col += c.colSpan;
      if (name && c.dataset.label !== name) c.dataset.label = name;
      else if (!name && c.hasAttribute("data-label")) c.removeAttribute("data-label");
    }
  }
}
(() => {
  const main = document.querySelector("main.acct");
  if (!main) return;
  const all = root => root.querySelectorAll ? [...(root.matches("table.tbl") ? [root] : []), ...root.querySelectorAll("table.tbl")] : [];
  all(main).forEach(labelCells);
  new MutationObserver(recs => {
    const seen = new Set();
    for (const r of recs) {
      const t = r.target.closest && r.target.closest("table.tbl");
      if (t) seen.add(t);
      for (const n of r.addedNodes) for (const x of all(n)) seen.add(x);
    }
    seen.forEach(labelCells);
  }).observe(main, {childList: true, subtree: true});
})();

/* ---- a table's wrapper that may scroll (#335, #340)
   scrollBox(attrs, ...kids): el("div", attrs, ...kids), for a wrapper (.tablewrap, .share-scroll) whose table may be
   wider or taller than it. While it scrolls, sideways or down, it's a tab stop and a region, so a keyboard can reach
   what's out of sight and a screen reader says what it is; while all of it shows, it's neither, so it adds no stop
   and no landmark. A ResizeObserver on it and on its table decides, as the window, the text or the rows change. Its
   name stays on: give it an aria-label (or aria-labelledby to its heading); without one it takes the table's caption
   or its column names. */
function scrollBox(attrs, ...kids) {
  const box = el("div", attrs, ...kids);
  // its name, kept aside: a region is named, a plain box isn't (ARIA names no plain div, #347)
  const name = box.hasAttribute("aria-labelledby") ? ["aria-labelledby", box.getAttribute("aria-labelledby")] : ["aria-label", box.getAttribute("aria-label") || (() => {
    const t = box.querySelector("table"), head = t && t.tHead && t.tHead.rows[0];
    return (t && t.caption ? t.caption.textContent.trim() : "") ||
      (head ? [...head.cells].map(c => c.textContent.trim()).filter(Boolean).join(", ") : "") || "Table"; })()];
  box.removeAttribute("aria-label"); box.removeAttribute("aria-labelledby");
  const fit = () => {
    const scrolls = box.scrollWidth > box.clientWidth + 1 || box.scrollHeight > box.clientHeight + 1;
    if (scrolls && box.getAttribute("role") !== "region") { box.setAttribute("tabindex", "0"); box.setAttribute("role", "region"); box.setAttribute(...name); }
    else if (!scrolls && box.hasAttribute("role")) {
      box.removeAttribute("role"); box.removeAttribute(name[0]);
      if (box === document.activeElement) box.setAttribute("tabindex", "-1");   // focus stays put, out of the Tab order
      else box.removeAttribute("tabindex");
    }
  };
  const watch = new ResizeObserver(fit);
  for (const n of [box, ...box.children]) watch.observe(n);
  return box;
}

/* a name made possessive, the one way everywhere (#1166): "Ben's", and a name ending in "s" with the apostrophe
   alone, "My records'" */
const possessive = name => /s$/i.test(String(name).trim()) ? `${String(name).trim()}'` : `${String(name).trim()}'s`;
/* an ⓘ left open, kept through a redraw of its part (#447, store.js keepFocus): the ⓘ of its id, drawn again, opens
   too; on a phone the sheet showing its words stays, the new ⓘ's now (its words and focus go back there as it closes).
   aboutOpen() before the redraw, aboutKeep(what it gave) after */
const aboutOpen = () => ({pops: [...document.querySelectorAll(".pop-text:popover-open")].map(w => w.id), sheet: aboutSheet.d?.open ? aboutSheet.d.sgShows : null});
function aboutKeep({pops, sheet}) {
  for (const id of pops) {
    const w = document.getElementById(id), btn = w && document.getElementById(id + "Btn");
    if (btn && !w.matches(":popover-open")) w.showPopover({source: btn});
  }
  const d = aboutSheet.d;
  if (!sheet || sheet.btn.isConnected || !d.open) return;
  const btn = document.getElementById(sheet.btn.id), w = btn && document.getElementById(btn.getAttribute("aria-controls"));
  if (!w) return;
  if (d.sgBack === sheet.btn) d.sgBack = btn;
  w.replaceChildren();   // (its words are in the sheet)
  d.sgShows = {btn, w}; d.sgFrom = btn;
  btn.setAttribute("aria-expanded", "true");
}
/* Log out, the same on every page (#391). What the page hasn't saved (its beforeunload guards: Settings' sections,
   Type records in, an upload on its way) is asked about first, in the app's own dialog: signed out first, there'd be
   nothing left to save it with, and the browser's "Leave site?" would come too late. Said yes to, the guards stand
   aside (sgLeaving), and pwa.js deletes what the device kept (sg:logout). The server not reached (offline), the
   sign-in there is ended once it is, and the sign-in page says so (pwa.js SgLogout, #422). The other open tabs are
   asked too, and named (#432): signed out, they go to the sign-in page, and what they hadn't saved is lost as well. */
async function logOut() {
  const unsaved = new Event("beforeunload", {cancelable: true});
  dispatchEvent(unsaved);
  const here = unsaved.defaultPrevented, tabs = await SgLogout.elsewhere(), there = [...new Set(tabs)].sort();
  const list = there.length > 1 ? there.slice(0, -1).join(", ") + " and " + there.at(-1) : there[0];
  if ((here || tabs.length) && !await ask({title: "Log out with changes not saved?", danger: true, action: "Log out", cancel: "Stay",
      message: !tabs.length ? "What's on this page and not saved yet will be lost. Stay to save it first." :
        `Changes not saved ${here ? "on this page and " : ""}in ${list} (${tabs.length > 1 ? "other tabs" : "another tab"}) will be lost. Stay to save them first.`})) return;
  sgLeaving = true;
  document.dispatchEvent(new Event("sg:logout"));
  let out = false;
  try { out = (await api("logout", {method: "POST"})).ok; } catch (e) {}
  if (!out && !SgLogout.later()) {   // nowhere to note it for later: not signed out, and said so
    sgLeaving = false;
    toast("You're still signed in: logging out needs the server. Try again once you're online.");
    return;
  }
  SgLogout.tell();   // the other tabs, to the sign-in page (#432)
  try { sessionStorage.removeItem("sg-asked"); sessionStorage.removeItem("sg-asked-who"); } catch (e) {}   // (#1501: the next sign-in here starts on the records page)
  location.replace("login.html");
}

/* (#1436) the names of the results in words only ("Color of Urine: Yellow": a series's txt
   [[time, words]]) taken at one of a lab day's times (at: its results' times, as zParse gives them). labDraws matches
   series to a draw by their points, so these were in no lab day's search words. The Timeline's search (store.js
   labDayWords) and the command palette's (palette.js fromData) both find them */
const wordsOnly = (labs, at) => { const when = new Set(at); return (labs || []).filter(s => s && (s.txt || []).some(x => Array.isArray(x) && when.has(zParse(x[0])))).map(s => s.name); };   // (a series with points too: its words' times)

/* the way back to the getting-started guide (#199, #1762): a step's ways out of the guide (to Sources, to Settings)
   carry ?guide=<step>, and the page they open shows this bar after its sidebar: what to do here, and Back to the
   guide, to that step, for the profile picked in the top bar. says: {step: words} for the steps this page is a way
   out of; after: what the bar follows. Gives {step, again() (the link drawn again, once the top bar's picker is
   filled), say(words) (the bar's words changed: Backups' "Backups are on", settings-nav.js)}, or null when the page
   wasn't opened from one of those steps. */
function guideBar(says, after) {
  const q = new URLSearchParams(location.search), step = q.get("guide");
  if (!step || !Object.hasOwn(says, step)) return null;
  // (a live region: its words changed, "Backups are on", are heard)
  const words = el("span", {role: "status", text: says[step]}), back = el("a", {class: "btn primary small", id: "guideBack", text: "Back to the guide"});
  const to = () => { back.href = `guide.html?profile=${encodeURIComponent(document.getElementById("profile")?.value || q.get("profile") || "")}#${step}`; };
  to();
  document.getElementById("profile")?.addEventListener("change", to);
  after.after(el("p", {class: "guide-back", id: "guideBar"}, words, back));
  return {step, again: to, say: t => { words.textContent = t; }};
}

/* where an export comes from, for someone who hasn't one yet (#1103): the one list the getting-started guide's step 2
   (its "Where do I get an export?", guide.js) and Help's Getting your records in (help.js, #1689) both show */
function exportWhere() {
  const li = (name, ...rest) => el("li", {}, el("b", {text: name}), ...rest);
  return el("ul", {},
    li("MyChart", " (and other patient portals): on its website, look for Download My Record or Share My Record (often under Document Center), and upload the zip it gives you."),
    li("Apple Health", ", on an iPhone: in the Health app, tap your picture, then Export All Health Data, and upload the zip it makes."),
    li("Blue Button", ": Medicare, the VA and many health plans offer a download of your records by that name on their websites."),
    li("Insurance claims", ", for Costs: your insurer's website may offer your claims as a file: UnitedHealthcare's or Blue Cross Blue Shield's claims.json, an EOB spreadsheet (CSV), or Blue Button claims."),
    li("Payments", ", for Costs: a spreadsheet (CSV) of what you paid for care, with a date, who was paid and the amount; a Firefly III or Actual Budget transactions export; or an OFX, QFX or QIF file from your bank's, card's or HSA provider's website. You choose what counts as care. Sanguity doesn't connect to them."));
}

/* (#1164, finance 6) a payments file's choice in words, one way on its review (import-jobs.js chosenLine) and on
   Profile → Dashboard → Costs (settings.js): each list's names after its word, one name said in the singular
   ("categories Medical, Pharmacy", "tag HSA"), an account ticked as all care "every payment from Card …0921", then
   the payee words, then the OFX health-care merchant codes switch; a list this doesn't know, by its label.
   lists: [{key, label, items: [{name, label?}]}] */
const SG_CHOICE_SAY = {categories: ["category", "categories"], tags: ["tag", "tags"], budgets: ["budget", "budgets"],
  groups: ["category group", "category groups"], whole: ["every payment from", "every payment from"]};
function sgChoiceSaid(applied, lists) {
  const a = applied || {}, said = [];
  for (const l of lists || []) {
    const had = new Set(a[l.key] || []), names = (l.items || []).filter(it => had.has(it.name)).map(it => it.label || it.name);
    if (!names.length) continue;
    const say = SG_CHOICE_SAY[l.key];
    said.push(`${say ? say[names.length === 1 ? 0 : 1] : String(l.label).toLowerCase()} ${names.join(", ")}`);
  }
  const w = a.words || [];
  if (w.length) said.push(`${w.length === 1 ? "word" : "words"} ${w.join(", ")}`);
  if (a.codes === true) said.push("merchants whose code says health care");
  return said.join("; ");
}
/* (#1164, finance 6) what a read with a choice left out, [{n, what}] as the importers say it (their LEFT_OUT words,
   plural), in words: "1 transfer, 1 balance entry and 1 in another currency" */
const SG_LEFT_ONE = {"transfers": "transfer", "balance entries": "balance entry", "fees and interest": "fee or interest charge"};
function sgLeftOut(list) {
  const parts = (list || []).map(x => `${x.n.toLocaleString("en-US")} ${x.n === 1 ? SG_LEFT_ONE[x.what] || x.what : x.what}`);
  return parts.length > 1 ? parts.slice(0, -1).join(", ") + " and " + parts.at(-1) : parts[0] || "";
}

/* the browser's local time, as the server takes it: YYYY-MM-DDTHH:MM:SS, for the offer on an upload's card
   (import-jobs.js, #1863). doc-add.js keeps its own docAddAt, the same, because its tests run that file on its own */
function sgLocalAt(d = new Date()) {
  const p = n => String(n).padStart(2, "0");
  return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())}T${p(d.getHours())}:${p(d.getMinutes())}:${p(d.getSeconds())}`;
}
/* what an Add of documents added (its added list) and the way to them on the profile's Documents tab: a line's
   children, for Sources → Documents (sources-page.js) and the offer on an upload's card (import-jobs.js, #1863) */
function sgAddedLine(pid, added) {
  const n = added.length;
  if (!n) return ["Nothing added: every file is already here.", ""];
  return [n === 1 ? `Added ${added[0].title}. ` : `Added ${n} documents. `,
    el("a", {href: `index.html?profile=${encodeURIComponent(pid)}#documents`, text: n === 1 ? "Open it on Documents" : "Open them on Documents"})];
}
/* ---- the explanations themselves (#1520), for the pages that say them: the records page's ? popovers (explain.js) and
   Help's What does this word mean? (words.js): the two indexes loaded, the fixed words said around an entry, and a unit's
   key. Here and not in a file of its own, which would be one more request before the records page is ready (#1321).
   tests/pagejs.py's explain_js runs this part alone, from here to the file's end */
let TEST_PAGES = null;   // {pages: [{url, title, site}], codes: {code: n}, names: {name: n}}, or null
let EXPLAIN = null;      // {labs: [{measures, why, credit, reviewed}], codes, names, panels, panelNames, units, terms, places}, or null
let EXPLAIN_P = null;
/* the popover's fixed words, written as JSON: tests/test_explanations.py reads them and lints them as it lints the file */
const EXPLAIN_SAYS = {"measures": "What it measures", "why": "Why it's done", "general": "This is about the test in general, not about any result in these records.", "panelGeneral": "This is about this group of tests in general, not about any result in these records.", "reviewed": "Reviewed by a clinician.", "notReviewed": "Not reviewed by a clinician yet.", "more": "Read more on", "about": "About this test", "worded": "What is this test?", "unit": "Unit:", "shown": "Shown in", "reported": "reported in", "resultsTitle": "About these results", "resultsFoot": "Each range is the report's own, or the range set in Profile, Labs and ranges. A mark is the report's, or comes from comparing the value with that range. Sanguity doesn't judge results."};
/* both read once, side by side; each that fails leaves its own null and isn't asked for again this session (a page
   opened offline keeps the links, which say they need the server, #378). Never rejects */
function explainLoad() {
  const get = path => api(path).then(r => r.ok ? r.json() : null).catch(() => null);
  return EXPLAIN_P = EXPLAIN_P || Promise.all([get("explanations").then(d => { EXPLAIN = d; }), get("lab-test-pages").then(d => { TEST_PAGES = d; })]).then(() => {});
}
/* (#1520 slice 7) a unit's key in the units table: server/importers/common.py unit_for("", u) step for step (_counts,
   _NORM, the seconds rule), for a unit as the page shows it (util-app.js unitSaid; server/explanations.py unit_key says
   a unit the same way before keying it). tests/test_explanations.py PageUnits holds the two alike */
const EXPLAIN_UNIT_COUNTS = [[/(?:x?10(?:[*^e]|\*\*)?3|x?10³|tho(?:u(?:s(?:and)?)?)?)\//g, "k/"], [/(?:x?10(?:[*^e]|\*\*)?6|x?10⁶|mil)\//g, "m/"],
  [/\/(?:c(?:u\.?)?mm|mm(?:\^?3|³))$/, "/ul"], [/^mm\[hg\]$/, "mmhg"]];
const EXPLAIN_UNIT_SPELT = [["gm/dl", "g/dl"], ["x10e3/ul", "k/ul"], ["10*3/ul", "k/ul"], ["x10e6/ul", "m/ul"], ["10*6/ul", "m/ul"],
  ["iu/l", "u/l"], ["ml/min/1.73m2", "ml/min"], ["/100wbc", ""], ["seconds", "sec"], ["secs", "sec"]];
function explainUnitKey(u) {
  let k = String(u ?? "").trim().toLowerCase().replaceAll(" ", "").replace(/[µμ]/g, "u");
  for (const [rx, to] of EXPLAIN_UNIT_COUNTS) k = k.replace(rx, to);
  for (const [a, b] of EXPLAIN_UNIT_SPELT) k = k.replaceAll(a, b);
  return k;
}

// a status that says its record was ruled out or entered by mistake, as common.WRONG_STATUS reads it
const wrongStatus = s => { const m = /^\s*(refuted|entered[\s_-]*in[\s_-]*error)/i.exec(s || ""); const rest = m ? s.slice(m[0].length) : ""; return !!m && !/^[a-z]/.test(rest) && !/(?<![a-z])(?:confirmed|active|not|no[\s_-]*longer)(?![a-z])/i.test(rest); };
