/* Sanguity · the server settings that need a restart (#1121; server/server_settings.py: the upload and Health Link
   limits, the timeouts, the password checks at once, the trusted proxies, the URL base, built-in HTTPS, the log level,
   the receiver's time zone and unclaimed data's days, what a restore replaced, the sharing port's four (#1339), and its Check now once it's on).
   (#1173, the owner's decision) no section of their own: each is drawn in the Install section its server definition
   names (its "section", the card's id), in a box of rows of its own (rsPlace keeps it there when that card's own script
   draws it again), each row marked "Applies after a restart". The outbound proxy's are Outside connections' own
   (outside.js), saved there.
   - A value typed is marked "not saved" and counted in its card's data-dirty (util-app.js cardDirty, beside the card's own
     changes) until the group's bar saves them (settings-nav.js: rsSave, every one typed in the parts shown, in one
     change, the fresh check in the first one's box) or puts them back (rsDiscard).
   - Saved, and waiting for a restart (rsSaved): "Saved. <setting> applies after a restart. Restart now?", Restart now
     or Later, its words the server's restart_says (it starts again only where its container restarts it). Later: focus
     back where it was, else on the first setting saved.
   - While changes wait, one bar over every Install group (#restartBar, a polite live region) says which, each a link to
     its row, with Restart now; gone once the server has restarted. Restart now stops the app, waits for it to answer
     and reads them again. A new value is tried and kept once the server has run healthy with it; one that didn't is
     said in the bar, with why (#1121).
   call(), sayIn(), ask(), fresh(), confirmed() and plural() are the page's. */
"use strict";
let RS = null;   // the server's answer: {settings: [...], restart_needed, trying, fell_back, unreadable, restart_says, https, sharing}
const RS_BOX = {};   // section (a card's id) -> the box of its rows
const rsId = name => "rs-" + name.toLowerCase().replace(/_/g, "-");
const rsShown = (st, v) => st.kind === "number" ? (v === "" ? "off" : st.unit ? `${Number(v).toLocaleString("en-US")} ${st.unit}` : String(v)) : st.choices ? st.choices[v] : v === "" ? "none" : String(v);   // (#1339: an empty port is off)
const rsTag = () => el("span", {class: "tag rs-tag", text: "Applies after a restart"});
const rsHere = st => st.section !== "outside";   // (#1167) the proxy's are on Outside connections (outside.js)
const rsOf = sec => RS ? RS.settings.filter(st => rsHere(st) && st.section === sec) : [];
const rsTyped = sec => rsOf(sec).filter(st => { const i = document.getElementById(rsId(st.name)); return i && i.value.trim() !== String(st.next ?? st.value); });
const rsTypedNow = () => Object.fromEntries(Object.keys(RS_BOX).flatMap(rsTyped).map(st => [st.name, document.getElementById(rsId(st.name)).value]));
const rsList = names => names.length < 2 ? names.join("") : `${names.slice(0, -1).join(", ")} and ${names[names.length - 1]}`;

async function loadRestart() {
  try { RS = await call("settings/install/restart"); }
  catch (e) { $("#restartBar")?.replaceChildren(el("p", {class: "card warn msg bad", text: e.message})); return; }
  rsDraw(rsTypedNow());
}
/* every section's rows, typed values kept as typed (typed: {name: text}) */
function rsDraw(typed = {}) {
  const secs = new Set([...RS.settings.filter(rsHere).map(st => st.section), ...Object.keys(RS_BOX)]);
  for (const sec of secs) rsDrawIn(sec, typed);
  rsBar();
}
function rsDrawIn(sec, typed = {}) {
  const card = document.getElementById(sec), list = rsOf(sec);
  if (!card) return;
  const box = RS_BOX[sec] ||= el("div", {class: "rs-box", id: "rsIn-" + sec}, el("div", {class: "reauth", hidden: true}), el("div"));
  const back = box.contains(document.activeElement) ? document.activeElement.id : null, rows = [];
  // its groups together, in the server's order; each named where the card holds more than one, unless it's the card's own title
  const groups = [...new Set(list.map(st => st.group))], title = card.querySelector("h2")?.textContent.trim();
  for (const group of groups) {
    if (groups.length > 1 && group !== title) rows.push(el("h3", {class: "sub", text: group}));
    rows.push(...rsGroupNote(group));
    for (const st of list.filter(s => s.group === group)) rows.push(rsRow(sec, st, typed));
    rows.push(...rsGroupEnd(group));
  }
  box.lastChild.replaceChildren(...rows);
  box.onkeydown = ev => { if (ev.key === "Enter" && ev.target.matches("input")) { ev.preventDefault(); $("#setBar .btn.primary")?.click(); } };   // Enter: the bar's Save
  rsPlace(card, box);
  if (!card.sgRsWatch) (card.sgRsWatch = new MutationObserver(() => rsPlace(card, box))).observe(card, {childList: true});
  rsCount(sec);
  if (back && !box.contains(document.activeElement)) document.getElementById(back)?.focus({preventScroll: true});
}
/* in its card, after the card's own rows (before a message last in it): there again once the card's own script has drawn it */
function rsPlace(card, box) {
  if (!RS_BOX[card.id]?.lastChild.childElementCount) { box.remove(); return; }
  const fold = card.querySelector(".gs-more");   // Sign-in rules': with its rarer ones
  if (fold) { if (box.parentElement !== fold) fold.append(box); return; }
  const last = card.lastElementChild;
  if (box.parentElement === card && (last === box || box.nextElementSibling === last && last.matches(".msg"))) return;
  if (last && last !== box && last.matches(".msg")) last.before(box); else card.append(box);
}
function rsRow(sec, st, typed) {
  const id = rsId(st.name), waits = "next" in st, hint = [st.help,
    st.kind === "number" ? `From ${st.min.toLocaleString("en-US")} to ${st.max.toLocaleString("en-US")}; ${rsShown(st, st.default)} unless changed.` : st.default === "" ? "" : `${rsShown(st, st.default)} unless changed.`,
    waits ? `In force now: ${rsShown(st, st.value)}; ${rsShown(st, st.next)} after a restart.` : ""].filter(Boolean).join(" ");
  const row = setRow([el("label", {for: id}, st.label, rsTag(), el("span", {class: "tag set-unsaved", text: "not saved"})),
    el("p", {class: "hint", id: id + "-h", text: hint})], null, {class: "set", "data-name": st.name});
  const input = st.choices ? el("select", {id, "aria-describedby": id + "-h"}, ...Object.entries(st.choices).map(([v, l]) => el("option", {value: v, text: l})))   // (#1159) the log level
    : el("input", st.kind === "number"
    ? {type: "number", id, step: 1, min: st.min, max: st.max, class: "set-num", "aria-describedby": id + "-h"}
    : {type: "text", id, spellcheck: "false", autocapitalize: "none", autocomplete: "off", "aria-describedby": id + "-h"});
  input.value = typed[st.name] ?? String(st.next ?? st.value);
  const mark = () => row.classList.toggle("set-changed", input.value.trim() !== String(st.next ?? st.value));
  input.oninput = input.onchange = () => { mark(); rsCount(sec); };
  row.querySelector(".set-row-ctl").append(input);
  mark();
  return row;
}
/* (#1159) under Built-in HTTPS's heading: its certificate as the next start loads it (its names and expiry, warned 30
   days before); (#1339) under the Sharing port's, the server's note on what its settings leave to put right */
function rsGroupNote(group) {
  if (group === "Built-in HTTPS" && RS.https) {
    const h = RS.https;
    if (h.problem) return [el("p", {class: "msg bad", text: `The certificate the next start loads: ${h.problem}`})];
    return [el("p", {class: h.warn ? "warn" : "hint"}, `Certificate for ${h.names.join(", ")}; it expires ${fmtD(h.expires * 1000)}`,
      h.warn ? `, in ${plural(h.days_left, "day")}: renew it soon.` : ".")];
  }
  if (group === "Sharing port" && RS.sharing) return [el("p", {class: "warn", text: RS.sharing.warn})];   // (#1339) what the next start's settings leave to put right
  return [];
}
/* (#1339, sharing-port 5) after the Sharing port's rows, while it's on (the address in force, RS.sharing_open): Check now,
   a link the admin opens in a new tab to the address's robots.txt. The page fetches nothing (the CSP refuses another
   origin) and the server contacts nothing. */
function rsGroupEnd(group) {
  const at = group === "Sharing port" && RS.sharing_open?.address;
  if (!at) return [];
  return [setRow([el("p", {class: "set-row-name", id: "rsSharingCheckLbl", text: "Check it from outside"}),
                  el("p", {class: "hint", id: "rsSharingCheckH", text: `Opens ${at}/robots.txt in a new tab. If it shows “User-agent: *” and ` +
                    "“Disallow: /”, that address reaches this sharing port. Open it on a phone off your Wi-Fi to check from outside."})],
    el("a", {class: "btn", id: "rsSharingCheck", href: at + "/robots.txt", target: "_blank", rel: "noopener noreferrer",
             "aria-describedby": "rsSharingCheckLbl rsSharingCheckH", text: "Check now"}), {class: "rs-check"})];
}
function rsCount(sec) {
  const card = document.getElementById(sec);
  if (card) cardDirty(card, rsTyped(sec).length, "rs");
}

/* the bar over Install's groups: what waits for a restart (each a link to its row) with Restart now; the new values
   being checked; a fall back. Drawn again only when what it says changes, so it's said once */
let RS_REAUTH = null;
function rsBar() {
  const bar = $("#restartBar");
  if (!bar) return;
  const waits = RS.restart_needed ? RS.settings.filter(st => "next" in st) : [];
  const key = JSON.stringify([RS.unreadable, RS.fell_back, RS.trying, RS.restart_needed, waits.map(st => st.name)]);
  if (bar.sgKey === key) return;
  bar.sgKey = key;
  const out = [];
  if (RS.unreadable) out.push(el("p", {class: "msg bad", text: RS.unreadable}));
  if (RS.fell_back) out.push(el("p", {class: "msg bad"}, el("b", {text: "The last start went back to the settings before. "}), RS.fell_back.why));
  if (RS.trying) out.push(el("p", {class: "hint", text: `The server started with new settings and is checking them: they're kept once it has run healthy for ${RS.promote_seconds} seconds.`}));
  if (RS.restart_needed) {
    const links = waits.flatMap((st, i) => [i ? (i === waits.length - 1 ? " and " : ", ") : "", el("a", {href: "#" + rsId(st.name), text: st.label})]);
    out.push(el("p", {id: "rsWaits"}, ...(waits.length ? [`${plural(waits.length, "change")} ${waits.length === 1 ? "waits" : "wait"} for a restart: `, ...links, "."]
        : ["Saved changes wait for a restart."])),
      RS_REAUTH ||= el("div", {class: "reauth", hidden: true}),
      el("div", {class: "row"}, el("button", {class: "btn", type: "button", id: "rsRestart", text: "Restart now", "aria-describedby": "rsWaits", onclick: () => rsRestart()}),
        el("span", {class: "msg", id: "rsMsg"})));
  }
  bar.replaceChildren(...(out.length ? [el("div", {class: "card warn rs-bar"}, ...out)] : []));
}

/* the group's bar: Save, every value typed in the parts shown (secs, their cards' ids) in one change; refused, it says
   why and they stay as typed */
async function rsSave(secs, msg, {ask: asking = true} = {}) {
  const todo = secs.flatMap(rsTyped);
  if (!todo.length) return;
  const values = Object.fromEntries(todo.map(st => { const raw = document.getElementById(rsId(st.name)).value.trim();
    return [st.name, raw === "" ? null : st.kind === "number" ? +raw : raw]; }));
  const reauth = RS_BOX[todo[0].section].firstChild;
  let d;   // (trusting every address is typed to confirm first: admin.js confirmed)
  const what = todo.length === 1 ? `save “${todo[0].label}”` : "save the restart settings";
  try { d = await confirmed(typed => fresh(() => call("settings/install/restart/values", "PUT", {values, confirm: typed}), reauth, what)); }
  catch (e) { if (!e.superseded) sayIn(msg, `Not saved: ${e.why || e.message}`, true); return; }
  if (!d) { sayIn(msg, "Not saved: it wasn't confirmed.", true); return; }
  sayIn(msg, `Saved ${rsList(todo.map(st => `“${st.label}”`))}.`);
  const first = rsId(todo[0].name);
  await rsSaved(d, todo.map(st => st.name), null, first, asking);
}
/* saved (d: the server's answer; names: the settings saved): drawn again, and those now waiting for a restart asked
   about, Restart now or Later. back: where focus goes after Later (else where it was, else the first one's row: or) */
async function rsSaved(d, names, back = null, or = null, asking = true) {
  const typed = rsTypedNow();
  for (const n of names) delete typed[n];
  RS = d;
  rsDraw(typed);
  if (!names.length) return;
  const waits = RS.restart_needed ? RS.settings.filter(st => names.includes(st.name) && "next" in st) : [];
  if (!waits.length) { toast(`Saved: ${names.length === 1 ? "it's" : "they're"} back as the server runs now.`); return; }
  const what = rsList(waits.map(st => st.label)), says = `Saved. ${what} ${waits.length === 1 ? "applies" : "apply"} after a restart.`;
  if (!asking) { toast(`${says} Restart now is at the top of Install.`); return; }   // (another part's confirmation has focus, #1049)
  if (await ask({title: `${says} Restart now?`, action: "Restart now", cancel: "Later", safe: true,
      message: [RS.restart_says, "Starting again takes a few seconds; anyone using it meanwhile waits. If the saved settings don't come up healthy, it goes back to the ones before and says so."]})) {
    rsRestart(true);   // (not waited for: the save is done)
    return;
  }
  const f = document.activeElement;
  if (back?.isConnected) back.focus();
  else if (!f || f === document.body || !f.getClientRects().length) document.getElementById(or)?.focus();
}
function rsDiscard(sec) {
  if (!RS) return;
  rsDrawIn(sec);   // (its rows as saved; the other cards' stay as typed)
}
/* Restart now (asked: by rsSaved's question already) */
async function rsRestart(asked = false) {
  if (!asked && !await ask({title: "Restart the server now?", action: "Restart now",
    message: [RS.restart_says, "Starting again takes a few seconds; anyone using it meanwhile waits. If the saved settings don't come up healthy, it goes back to the ones before and says so here."]})) return;
  const msg = () => $("#rsMsg") || el("span");
  try { await fresh(() => call("settings/install/restart", "POST"), RS_REAUTH || el("div"), "restart the server"); }
  catch (e) { if (!e.superseded) sayIn(msg(), e.message, true); return; }
  if ($("#rsRestart")) $("#rsRestart").disabled = true;
  sayIn(msg(), "Restarting…");
  await new Promise(r => setTimeout(r, 3000));
  for (let i = 0; i < 60; i++) {   // up again (Docker's restart policy); two minutes at most
    try {
      if ((await fetch("api/healthz", {cache: "no-store"})).ok) {
        await loadRestart();
        const h = $("#groupTitle");
        if (h) { h.tabIndex = -1; h.focus({preventScroll: true}); }
        toast("Restarted with the saved settings.");
        return;
      }
    } catch { /* not yet */ }
    await new Promise(r => setTimeout(r, 2000));
  }
  sayIn(msg(), "The server hasn't come back yet. If it isn't run by Docker with a restart policy, start it again where it runs.", true);
}
