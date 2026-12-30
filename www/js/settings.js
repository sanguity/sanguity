/* Sanguity · Settings page (#35): how things look. A profile's settings and the person's own (Display), in the
   sections the server's registry (server/settings.py) gives, each setting with a simple editor for its kind: a
   simple preference saved as it's changed, with an Undo; lists and values saved by the group's bar (#272), and a
   section's "Reset to defaults" when it isn't at them (#174). Viewers see the profile's settings without
   editors; their own (per-user) settings they can change, and someone with no profile yet still has those (#169).
   A new kind of setting adds an editor to EDITORS ("paymentChoices" for #1164). About this person and Targets (#267) are about.js's, the profile's
   name and deleting it (#402) profile-card.js's. The person's sign-in and this device (You) are account.js's, and
   the server's (Install, for admins) admin.js's and the scripts after it (#991), with the helpers here (call, say,
   when, plural, same, ME). What used to be here and isn't about how things look has its own page now, its old
   addresses moved.js's. settings-nav.js starts it all on Settings (setStart: your own, Display); on the profile's
   page (sharing.html, #1166) sharing.js does, with a profile's (setShow), and its call() and when() are these. */
"use strict";   // $, el and api come from util.js
let ME, PID = null, LAB_NAMES = [], LABS = [], NICK = {}, LAB_SHOWN = {}, HAS_CLAIMS = false;   // (LAB_SHOWN: the records' labNames, #1332)
/* the profile's page: each profile shown is a showing of its own (SHOWN, setShow's). What's fetched for one, and what
   a save made on one answers, is drawn only while it's still the one shown (t === SHOWN after each await): another
   picked meanwhile, it's dropped, or said in a toast with the first one's name (#367's way), never drawn under the
   other's. A section's card keeps the profile it was drawn for (sgPid), and saves to it. */
let SHOWN = {};
const nameOf = pid => ME.profiles.find(x => x.id === pid)?.name || "The other profile";

/* api() from util.js, returning the JSON answer, or throwing with the server's message, its status and detail (a
   detail that isn't words: Install's "reauth_required", {sole_owner_of}, admin.js). opts: fetch's own (keepalive, #419) */
async function call(path, method = "GET", body, opts = {}) {
  const r = await api(path, {method, body: body === undefined ? undefined : JSON.stringify(body), ...opts});
  if (r.status === 401 && method === "GET") { location.replace("login.html"); throw new Error("signed out"); }   // (a change: said, util.js SIGNED_OUT)
  const j = r.status === 204 ? null : await r.json().catch(() => ({}));
  if (!r.ok) {
    const d = j?.detail;
    throw Object.assign(new Error((typeof d === "string" && d) || (Array.isArray(d) ? "Please check the fields." : d && d.message) || noAnswer(r)),
      {status: r.status, detail: d, code: j?.code, field: j?.field, word: j?.word});
  }
  return j;
}
const same = (a, b) => JSON.stringify(a) === JSON.stringify(b);
const say = (id, text, bad = false) => sayIn($(id), text, bad);   // shown and said (util.js, #209)
const when = t => fmtDT(t * 1000);   // dates.js: this person's time zone and date format
const plural = (n, w) => `${n} ${w}${n === 1 ? "" : "s"}`;

/* ---------------------------------------------------------------- the fresh check: Settings' and the Profile page's */
/* (#1583) only one "Confirm it's you" check may wait at a time: starting another action or switching Settings groups
   cancels and closes any pending one so typing a password later can never complete an earlier action */
let REAUTH = null, REAUTH_SEQ = 0;
const supersededReauth = () => Object.assign(new Error("Not done: another action was started."), {why: "another action was started.", superseded: true});
function cancelReauth() {
  REAUTH_SEQ++;
  const cur = REAUTH;
  REAUTH = null;
  if (cur) cur.cancel();
}
/* resetting a password, turning off someone's 2FA, making an admin, and (#590) giving a profile an owner, disabling
   its only owner or handing its profiles over, and deleting a profile, needs a fresh check (the password, a code or a
   passkey within a few minutes): when the server asks, ask the person, naming what it's for (#1583), then try again.
   box: where to ask (Backups has its own, #200); what: the action ("reset alex's password") */
async function fresh(action, box = $("#reauth"), what = "") {
  cancelReauth();
  const mine = REAUTH_SEQ;
  try { return await action(); }
  catch (e) { if (e.detail !== "reauth_required") throw e; }
  if (mine !== REAUTH_SEQ) throw supersededReauth();
  await confirmIdentity(box, what, mine);
  if (mine !== REAUTH_SEQ) throw supersededReauth();
  return action();
}
/* its Use a passkey only where one can work (#528: at an IP address, or with none made here, it could only say so once
   pressed): a browser that has them, at a name with HTTPS (util.js passkeysWork), and a passkey of yours made here; a
   code asked for only from someone with an authenticator app (#532: an admin whose second factor is a passkey has none).
   what: the action being confirmed (#1583), shown in bold and announced; seq: fresh()'s turn token */
async function confirmIdentity(box = $("#reauth"), what = "", seq = null) {
  if (seq === null) { cancelReauth(); seq = REAUTH_SEQ; }
  const [passkey, app] = await Promise.all([passkeysWork() && call("me/passkeys?origin=" + encodeURIComponent(location.origin))
    .then(st => !st.problem && st.passkeys.some(k => k.here), () => false), call("me/2fa").then(st => st.on, () => true)]);
  if (seq !== REAUTH_SEQ) throw supersededReauth();
  // (#1109's review) with Sign in with OIDC only on, no password: a code, a passkey, or signing in again at the provider
  const only = ME.sign_in_provider?.only ? ME.sign_in_provider.label : null;
  const ways = [!only && "your password", app && "a code from your authenticator app", passkey && "a passkey", only && `signing in again with ${only}`].filter(Boolean);
  return new Promise((resolve, reject) => {
    if (seq !== REAUTH_SEQ) return reject(supersededReauth());
    let settled = false;
    const lead = what ? `Confirm it's you to ${what}. ` : "Confirm it's you. ";
    const tid = "reauthTitle" + seq, pid = "reauthDesc" + seq;
    const msg = el("span", {class: "msg", role: "status"});
    const secret = only ? el("input", {inputmode: "numeric", autocomplete: "one-time-code", placeholder: "Code", "aria-label": "Code from your authenticator app", "aria-describedby": pid, required: true})
      : el("input", {type: "password", autocomplete: "current-password", placeholder: app ? "Password or code" : "Password",
        "aria-label": app ? "Your password, or a code from your authenticator app" : "Your password", "aria-describedby": pid, required: true});
    const viaProvider = async () => {   // to the provider and back (login.js), here again with it said; then do it again
      try {
        const r = await call("me/reauth/oidc/start", "POST");
        if (settled) return;
        sessionStorage.setItem("sgOidcBack", location.pathname.split("/").pop() + location.search + location.hash);
        location.assign(r.url);
      } catch (e) { if (!settled) failed(e); }
    };
    const done = (ok, err = null) => {
      if (settled) return;
      settled = true;
      sayIn(msg, "");
      if (REAUTH?.seq === seq) REAUTH = null;
      box.hidden = true;
      box.removeAttribute("role");
      box.removeAttribute("aria-labelledby");
      box.replaceChildren();
      announce.unsay(lead.trim());   // (its why, for a line saying "Not saved" itself: #536)
      if (ok && seq === REAUTH_SEQ) resolve();
      else reject(err || (ok ? supersededReauth() : Object.assign(new Error("Not done: you didn't confirm it's you."), {why: "you didn't confirm it's you."})));
    };
    REAUTH = {seq, cancel: () => done(false, supersededReauth())};
    const failed = e => sayIn(msg, e.message, true);
    const viaPasskey = async () => {
      try {
        const o = await call("me/reauth/passkey/options", "POST");
        if (settled) return;
        let credential;
        try { credential = await passkeyGet(o.options); } catch (e) { throw new Error(passkeyProblem(e)); }
        if (settled) return;
        await call("me/reauth/passkey", "POST", {state: o.state, credential});
        done(true);
      } catch (e) { if (!settled) failed(e); }
    };
    box.setAttribute("role", "group");
    box.setAttribute("aria-labelledby", tid);
    box.replaceChildren(
      el("p", {id: pid}, el("b", {id: tid, text: lead}), `This needs ${ways.slice(0, -1).join(", ")}${ways.length > 1 ? " or " : ""}${ways.at(-1)} ` +
        `(it then isn't asked again for ${ME.reauth_minutes} minutes).`),
      el("form", {class: "row", onsubmit: async ev => { ev.preventDefault();
        pwSent(ev.target);
        sayIn(msg, "");   // (#1744: the last try's refusal, not left said beside what follows)
        try { await call("me/reauth", "POST", {secret: secret.value}); done(true); } catch (e) { if (!settled) failed(e); } }},
        ...(!only ? [pwField(secret, {name: app ? "password or code" : "password"}).box, el("button", {class: "btn primary small", type: "submit", text: "Confirm"})]
          : app ? [secret, el("button", {class: "btn primary small", type: "submit", text: "Confirm"})] : []),
        passkey ? el("button", {class: "btn small", type: "button", text: "Use a passkey", onclick: viaPasskey}) : null,
        only ? el("button", {class: "btn small", type: "button", text: `Sign in again with ${only}`, onclick: viaProvider}) : null,
        el("button", {class: "btn small", type: "button", text: "Cancel", onclick: () => done(false)})),
      msg);
    box.hidden = false;
    announce(lead.trim());
    box.scrollIntoView({block: "nearest"});
    (secret.isConnected ? secret : box.querySelector("button")).focus();
  });
}

/* ---------------------------------------------------------------- editors: each builds its controls from a value
   and reads the value back (get), calling changed() on every edit */
const small = (text, label, onclick) => el("button", {class: "btn small", type: "button", "aria-label": label, onclick}, text);   // text: words or an icon
const beside = (text, label, onclick) => el("button", {class: "btn", type: "button", "aria-label": label, onclick}, text);   // a button in a row of fields: their height (#352)

/* a set of lab names: remove, add (suggesting the profile's own labs). By panel, as the Labs tab lists them (#441,
   labGroups in util-app.js): a list under each panel's name when there's more than one, each lab by the name it's shown by
   (a nickname, with its name in the records beside it, as Key labs shows it). Its order does nothing (Labs' charts
   follow the list, #441), so there's none to set (#451); a saved order whose panels are mixed is the same list. Within
   a panel the labs are in Labs' order, the most measured first (#458). Add takes the name a lab is shown by or its
   name in the records, suggests the names shown, and refuses one this profile has no lab by, as Key labs does. What
   it saves keeps the order saved, a lab added after them. */
function labsEditor(value, changed, ro, st, opts = {}) {
  const count = n => LABS.reduce((a, s) => a + (s.name === n ? s.pts.length : 0), 0);
  const tidy = l => labGroups([...l].sort((a, b) => count(b) - count(a) || nick(a).localeCompare(nick(b))), LABS).flatMap(g => g.labs);
  let list = tidy(value);
  const box = el("div", {class: "set-list"}), lists = el("div", {class: "set-groups"}), msg = el("span", {class: "msg", role: "status"});
  const input = labFind("Lab to add");
  const take = (n, focus) => {   // (#1165) out, said with an Undo; focus on the next one's Remove, else the last's
    const at = [...lists.querySelectorAll("li[data-lab]")].findIndex(li => li.dataset.lab === n);
    list = list.filter(x => x !== n); draw(); changed(); pick?.sync();
    if (focus) (lists.querySelectorAll("li button")[at] || lists.querySelectorAll("li button")[at - 1] || input).focus();
    editSaid(msg, `${nick(n)} taken out.`, () => { put(n); (focus ? lists.querySelector(`li[data-lab="${CSS.escape(n)}"] button`) : pickBox(pick, n))?.focus(); editSaid(msg, `${nick(n)} put back.`); });
  };
  const put = n => { if (!list.includes(n)) { list = tidy([...list, n]); draw(); changed(); pick?.sync(); } };
  const row = n => el("li", {"data-lab": n},
    el("span", {class: "set-name"}, nick(n), nickBeside(n)),
    ro ? null : el("span", {class: "set-acts"}, small("Remove", `Remove ${nick(n)}`, () => take(n, true))));
  function draw() {
    const gs = labGroups(list, LABS);
    lists.replaceChildren(...(list.length ? gs.flatMap(g => present(gs.length > 1 ? el("h4", {class: "lab-panel set-grp", text: g.panel}) : null,
      el("ul", {class: "set-labs"}, ...g.labs.map(row)))) : [el("ul", {class: "set-labs"}, el("li", {class: "muted", text: "None"}))]));
  }
  const add = () => {
    const typed = input.value.trim().replace(/\s+/g, " "), n = labNamed(typed);
    if (!typed) return;
    if (LABS.length && !n) { sayIn(msg, `This profile has no lab called “${typed}”. Pick one from the list.`, true); return; }
    const had = list.includes(n);
    put(n);
    input.value = ""; pick?.filter(); editSaid(msg, had ? `${nick(n)} is in the list already.` : `${nick(n)} added.`); input.focus();
  };
  input.addEventListener("keydown", ev => { if (ev.key === "Enter") { ev.preventDefault(); add(); } });
  draw();
  const pick = ro ? null : labPicker(input, () => list, (n, on) => { if (on) { put(n); editSaid(msg, `${nick(n)} added.`); } else take(n); }, opts.fold);
  box.append(lists);
  if (!ro) box.append(el("div", {class: "set-add"}, input, el("button", {class: "btn", type: "button", text: "Add", onclick: add})), msg, pick.node);
  return {node: box, get: () => { const l = [...value.filter(n => list.includes(n)), ...list.filter(n => !value.includes(n))];   // (the order saved: it does nothing)
    return same(l, value) ? value : l; }};
}

/* (#1165) what a change in an editor did, said in its line (msg), with an Undo where it took something out */
function editSaid(msg, text, undo) {
  sayIn(msg, undo ? [text + " ", el("button", {class: "btn small", type: "button", text: "Undo", onclick: undo})] : text);
}
/* a list's field to add a lab by name (#458: the names shown suggested, #labShown), which narrows its picker too */
const labFind = label => el("input", {list: "labShown", placeholder: "Find or add a lab", "aria-label": label, maxlength: 120, autocomplete: "off"});
/* (#1165) every lab in this profile's records, to choose from where a list of labs is chosen, so what could be added
   is in sight: by panel (labGroups), in Labs' order (the most measured first), each with its results' count and latest
   date, the chosen ones ticked, in a box that scrolls; a chosen lab with no results here is listed after them, said so.
   The list's field (find) narrows it as it's typed; its count says how many of the records' labs are chosen and,
   narrowed, how many match. chosen() and toggle(n, on) are the list's; sync() ticks it again after a change made there.
   fold: behind a disclosure (a saved view's, one picker each). Narrowed, the box keeps its full height, so nothing
   below it moves up and the page doesn't jump at its foot. */
function labPicker(find, chosen, toggle, fold) {
  const meta = new Map(), end = dayTs(zToday()) + DAY / 2;   // (#2033: a lab's latest up to today; one dated ahead only where all are, said so)
  for (const s of LABS) {
    if (s.watch) continue;
    const m = meta.get(s.name) || {n: 0, last: -Infinity, ahead: -Infinity};
    m.n += s.pts.length;
    for (const p of s.pts) { const t = zParse(p[0]), k = t < end ? "last" : "ahead"; m[k] = Math.max(m[k], t); }
    meta.set(s.name, m);
  }
  const names = [...meta.keys()].sort((a, b) => meta.get(b).n - meta.get(a).n || nick(a).localeCompare(nick(b)));
  const count = el("p", {class: "hint set-pick-n", id: "pickN" + (++labPickers)});
  find.setAttribute("aria-describedby", count.id);
  const row = n => { const m = meta.get(n);
    return el("label", {class: "check", "data-lab": n}, el("input", {type: "checkbox", value: n, onchange: ev => toggle(n, ev.target.checked)}),
      el("span", {}, nick(n), nickBeside(n),
        el("small", {class: "muted", text: m ? ` · ${plural(m.n, "result")}, latest ${m.last > -Infinity ? fmtD(m.last) : fmtD(m.ahead) + ", dated ahead of today"}` : " · no results here"}))); };
  const set = (panel, labs) => el("fieldset", {class: "pre-sys"}, el("legend", {text: panel}), ...labs.map(row));
  const missing = set("Not in these records", []);
  const box = el("div", {class: "pre-list set-pick"}, ...labGroups(names, LABS).map(g => set(g.panel, g.labs)), missing);
  function sync() {
    // a chosen lab with no results here: listed (and kept once unticked, to tick again)
    for (const n of chosen()) if (!meta.has(n) && !missing.querySelector(`[data-lab="${CSS.escape(n)}"]`)) missing.append(row(n));
    missing.hidden = !missing.querySelector("[data-lab]");
    for (const i of box.querySelectorAll("input")) i.checked = chosen().includes(i.value);
    filter();
  }
  function filter() {
    const q = find.value.trim().toLowerCase();
    box.classList.toggle("narrowed", !!q);   // (its full height kept: app.css)
    let hits = 0;
    for (const l of box.querySelectorAll("label[data-lab]")) {
      const n = l.dataset.lab, hit = !q || n.toLowerCase().includes(q) || nick(n).toLowerCase().includes(q);
      l.hidden = !hit; hits += hit && meta.has(n);
    }
    for (const f of box.querySelectorAll("fieldset")) f.hidden = ![...f.querySelectorAll("label[data-lab]")].some(l => !l.hidden);
    const now = chosen(), n = names.filter(x => now.includes(x)).length;
    count.textContent = (q ? (hits ? `${hits} match “${find.value.trim()}” · ` : `None match “${find.value.trim()}” · `) : "") + `${n} of ${plural(names.length, "lab")} chosen`;
  }
  find.addEventListener("input", () => filter());
  sync();
  const node = !names.length ? el("p", {class: "hint", text: "This profile has no lab results yet."})
    : fold ? el("details", {class: "set-pick-fold"}, el("summary", {text: `Choose from the ${plural(names.length, "lab")} in these records`}), count, box)
    : el("div", {}, count, box);
  return {node, sync, filter};
}
let labPickers = 0;
const pickBox = (pick, n) => pick?.node.querySelector(`label[data-lab="${CSS.escape(n)}"] input`);   // a lab's tick in a picker

/* rows of inputs (a table on wide screens, stacked on phones); cols: [{key, label, type, only, ...attrs}]. A
   checkbox column with only: true is ticked in one row at most (ticking it in one row unticks the others); a radio
   column is one choice across the rows (#259: a milestone's Primary), its radios one group. With none, empty says what
   would be listed (emptyState(), #494) in place of the columns' names, and Add a row is the next step. */
let rowsEditors = 0;
function rowsEditor(rows, cols, changed, ro, blank, cls = "", empty = "Nothing here yet.") {
  const body = el("div", {class: "set-lines c" + cols.length + (cls ? " " + cls : "")}), group = "rows" + (++rowsEditors) + "-";
  let made = 0;
  const head = el("div", {class: "set-line set-head", "aria-hidden": "true"}, ...cols.map(c => el("span", {text: c.label})), el("span"));
  const none = emptyState(empty, null, {cls: "set-none"});
  // each row is a group named by its number and what's in its first words' column, so its fields and "Remove this row" say which
  const named = cols.find(c => !c.type)?.key;
  const label = () => body.querySelectorAll(".set-line:not(.set-head)").forEach((row, i) => {
    const v = row.querySelector(`[data-k="${named}"]`)?.value.trim();
    row.setAttribute("aria-label", `Row ${i + 1}${v ? ": " + plainText(v) : ""}`); });
  const tidy = () => { const n = !body.querySelector(".set-line:not(.set-head)"); head.hidden = n; none.hidden = !n; label(); };
  const tick = c => c.type === "checkbox" || c.type === "radio";
  const only = (c, input) => { if (c.only && input.checked) for (const x of body.querySelectorAll(`[data-k="${c.key}"]`)) if (x !== input) x.checked = false; };
  const make = r => {
    const id = group + (++made) + "-";   // c.of: the column that names the row, said with a radio's label ("Primary Diagnosis", #353)
    const row = el("div", {class: "set-line", role: "group"}, ...cols.map(c => el("label", {class: tick(c) ? "set-tick" : null},
      el("span", {class: "set-lbl", id: id + c.key + "-l", text: c.label}),
      el("input", {"data-k": c.key, id: id + c.key, "aria-labelledby": c.of ? `${id}${c.key}-l ${id}${c.of}` : null, type: c.type || "text", name: c.type === "radio" ? group + c.key : null, value: tick(c) ? null : r[c.key] ?? "", checked: tick(c) ? !!r[c.key] : null,
        disabled: ro, oninput: ev => { if (tick(c)) only(c, ev.target); label(); changed(); }, ...(c.attrs || {})}))));
    row.append(ro ? el("span") : beside("Remove", "Remove this row", () => {
      const next = row.nextElementSibling?.querySelector("input") || row.previousElementSibling?.querySelector("input") || addBtn;
      row.remove(); tidy(); next?.focus(); changed(); }));
    return row;
  };
  body.append(head, ...rows.map(make));
  const addBtn = ro ? null : el("button", {class: "btn small", type: "button", text: "Add a row",
    onclick: () => { const r = make(blank); body.append(r); tidy(); r.querySelector("input").focus(); changed(); }});
  const box = el("div", {}, none, body);
  if (!ro) box.append(el("div", {class: "set-add"}, addBtn));
  tidy();
  const read = () => [...body.querySelectorAll(".set-line:not(.set-head)")].map(row =>
    Object.fromEntries(cols.map(c => { const i = row.querySelector(`[data-k="${c.key}"]`), v = i.value;
      return [c.key, tick(c) ? i.checked : c.type === "number" ? (v === "" ? null : +v) : v.trim()]; })));
  return {node: box, read};
}

function namesEditor(value, changed, ro, setting) {
  const isLab = setting.key === "labNicknames";
  const cols = [{key: "from", label: isLab ? "Name in the records" : "Tag in the records", attrs: {maxlength: 120, ...(isLab ? {list: "labNames"} : {})}},
                {key: "to", label: "Shown as", attrs: {maxlength: 120}}];
  const r = rowsEditor(Object.entries(value).map(([from, to]) => ({from, to})), cols, changed, ro, {from: "", to: ""}, "",
    isLab ? "No lab names changed yet: each shows by Sanguity's name for it, or as the records name it." : "No result sources named yet: each shows as its tag in the records.");   // (#1333)
  return {node: r.node, get: () => Object.fromEntries(r.read().filter(x => x.from || x.to).map(x => [x.from, x.to]))};
}

/* ---------------------------------------------------------------- #43 visits counted as workouts: "visits titled X
   count as workouts of N minutes". The text is found anywhere in the title; "Match a pattern" (advanced) makes
   it a pattern, which the server checks is valid and safe before saving (server/settings.py safe_regex). */
function rulesEditor(value, changed, ro) {
  const cols = [{key: "match", label: "Visit title contains", attrs: {maxlength: 200, placeholder: "physical therapy"}},
                {key: "name", label: "Count as", attrs: {maxlength: 80, placeholder: "Physical therapy"}},
                {key: "minutes", label: "Minutes", type: "number", attrs: {min: 1, max: 600, step: 1}},
                {key: "regex", label: "Match a pattern", type: "checkbox"}];
  const r = rowsEditor(value, cols, changed, ro, {match: "", name: "", minutes: 45, regex: false}, "rules", "No visits count as workouts yet.");
  return {node: r.node, get: () => r.read().filter(x => x.match || x.name)
    .map(x => ({match: x.match, regex: x.regex, name: x.name, minutes: x.minutes}))};   // the server's order, for same()
}

/* ---------------------------------------------------------------- #39 milestones: a date and a name each, one of
   them primary (or none: then the first counts). The server keeps them in date order. */
function milestonesEditor(value, changed, ro) {
  const cols = [{key: "date", label: "Date", type: "date", attrs: {min: "1900-01-01", max: "2100-12-31", required: true}},
                {key: "label", label: "Name", attrs: {maxlength: 60, placeholder: "Diagnosis"}},
                {key: "primary", label: "Primary", type: "radio", of: "label"}];
  const r = rowsEditor(value, cols, changed, ro, {date: "", label: "", primary: false}, "ms", "No milestones yet: each one is marked on every chart.");
  return {node: r.node, get: () => r.read().filter(x => x.date || x.label)
    .map(x => ({date: x.date, label: x.label, ...(x.primary ? {primary: true} : {})}))};
}

/* any other value: its JSON, for a kind this page has no editor for yet */
function jsonEditor(value, changed, ro) {
  const ta = el("textarea", {class: "set-json", rows: 4, disabled: ro, oninput: changed, "aria-label": "Value (JSON)"});
  ta.value = JSON.stringify(value, null, 1);
  return {node: ta, get: () => { try { return JSON.parse(ta.value); } catch (e) { return ta.value; } }};
}

/* ---------------------------------------------------------------- #36, #40, #45: key-lab tiles, tabs, theme */

/* (a row's ⋯ menu, rowMenu(), is util-app.js's: Admin's accounts have one too, #287) */

/* a list put in order three ways: drag an item by its handle (mouse, pen or touch), focus the handle and press
   up or down (Home, End), or its ↑ and ↓ buttons. items are strings; opts.name(item) names it, opts.body(item)
   gives what its row shows, opts.extra(item, i) more buttons; opts.changed() after every change. With opts.more
   (item, i), more entries [{text, run}] for a menu of the row's actions that takes the buttons' place on a phone
   (#174), so each row stays one line. With opts.group(items) -> [{panel, labs}], the items are kept in those groups
   (the key labs by panel, #279), a list for each under its name when there's more than one, and move within theirs. */
function orderList(items, opts) {
  const tidy = l => opts.group ? opts.group(l).flatMap(g => g.labs) : [...l];
  let list = tidy(items), span = [];   // span[i]: [first, last], the rows item i moves among (its group's)
  const cls = "set-labs set-order" + (opts.more && !opts.ro ? " has-more" : "");
  const ol = el(opts.group ? "div" : "ol", {class: opts.group ? "set-groups" : cls});
  const said = el("span", {class: "set-sr", "aria-live": "polite"});
  const refocus = (i, act) => ol.querySelector(`li[data-i="${i}"] [data-act="${act}"]`)?.focus();
  const tell = i => { const [a, b] = span[i]; said.textContent = `${opts.name(list[i])}: ${i - a + 1} of ${b - a + 1}.`; };
  const move = (from, to, act) => {
    const [a, b] = span[from]; to = Math.max(a, Math.min(b, to));
    if (to === from) return;
    const [x] = list.splice(from, 1); list.splice(to, 0, x);
    draw(); opts.changed(); refocus(to, act); tell(to);
  };
  function drag(ev, li) {
    if (ev.button !== 0) return;
    ev.preventDefault();
    // the row's list takes the pointer, not the handle: moving the row in the page would drop the handle's capture
    const grip = li.parentElement, [a, b] = span[+li.dataset.i];
    try { grip.setPointerCapture(ev.pointerId); } catch (e) {}
    li.classList.add("dragging");
    const onMove = e => {
      const before = [...grip.children].find(c => { if (c === li) return false; const r = c.getBoundingClientRect(); return e.clientY < r.top + r.height / 2; });
      if (before) { if (li.nextElementSibling !== before) grip.insertBefore(li, before); }
      else if (grip.lastElementChild !== li) grip.append(li);
    };
    const onUp = () => {
      for (const [k, f] of [["pointermove", onMove], ["pointerup", onUp], ["pointercancel", onUp]]) grip.removeEventListener(k, f);
      const to = a + [...grip.children].indexOf(li), order = [...list.slice(0, a), ...[...grip.children].map(c => list[+c.dataset.i]), ...list.slice(b + 1)];
      const moved = !same(order, list);
      list = order; draw();
      if (moved) { opts.changed(); tell(to); }
      refocus(to, "grip");
    };
    grip.addEventListener("pointermove", onMove); grip.addEventListener("pointerup", onUp); grip.addEventListener("pointercancel", onUp);
  }
  function draw() {
    list = tidy(list);
    const groups = opts.group ? opts.group(list) : [{labs: list}];
    span = []; let at = 0;
    for (const g of groups) { const a = at; at += g.labs.length; for (let k = a; k < at; k++) span[k] = [a, at - 1]; }
    const rows = list.map((it, i) => {
      const n = opts.name(it), li = el("li", {"data-i": i}), [a, b] = span[i];
      const grip = opts.ro ? null : el("button", {class: "set-grip btn quiet small", type: "button", "data-act": "grip", title: "Drag to reorder",
        "aria-label": `Reorder ${n}, ${i - a + 1} of ${b - a + 1}: drag, or press up or down`,
        onkeydown: ev => { const to = {ArrowUp: i - 1, ArrowDown: i + 1, Home: a, End: b}[ev.key]; if (to !== undefined) { ev.preventDefault(); move(i, to, "grip"); } },
        onpointerdown: ev => drag(ev, li)}, icon("grip-vertical"));
      li.append(...[grip, ...opts.body(it, i)].filter(Boolean));
      if (!opts.ro) li.append(el("span", {class: "set-acts"},
        el("button", {class: "btn small", type: "button", "data-act": "up", "aria-label": `Move ${n} up`, disabled: i === a, onclick: () => move(i, i - 1, i - 1 > a ? "up" : "down")}, icon("arrow-up")),
        el("button", {class: "btn small", type: "button", "data-act": "down", "aria-label": `Move ${n} down`, disabled: i === b, onclick: () => move(i, i + 1, i + 1 < b ? "down" : "up")}, icon("arrow-down")),
        ...(opts.extra ? opts.extra(it, i) : [])));
      if (opts.more && !opts.ro) {
        li.append(rowMenu(`Move or remove ${n}`, [
          ...(i > a + 1 ? [{text: "Move to the top", run: () => move(i, a, "more")}] : []),
          ...(i > a ? [{text: "Move up", run: () => move(i, i - 1, "more")}] : []),
          ...(i < b ? [{text: "Move down", run: () => move(i, i + 1, "more")}] : []),
          ...(i < b - 1 ? [{text: "Move to the bottom", run: () => move(i, b, "more")}] : []),
          ...opts.more(it, i).map(e => ({text: e.text, run: () => {
            e.run();
            // the row may be gone: the focus goes to the row now in its place (or the last one)
            if (!ol.contains(document.activeElement)) refocus(Math.min(i, list.length - 1), "more");
          }})),
        ], "more"));
      }
      return li;
    });
    const none = list.length ? [] : [el("li", {class: "muted", text: "None"})];
    if (!opts.group) ol.replaceChildren(...rows, ...none);
    else ol.replaceChildren(...(none.length ? [el("ol", {class: cls}, ...none)] : groups.flatMap(g => {
      const a = list.indexOf(g.labs[0]);
      return present(groups.length > 1 ? el("h4", {class: "lab-panel set-grp", text: g.panel}) : null, el("ol", {class: cls}, ...rows.slice(a, a + g.labs.length)));
    })));
    if (opts.drawn) opts.drawn();
  }
  draw();
  return {node: el("div", {}, ol, said), get: () => list, set: v => { list = [...v]; draw(); }, redraw: draw};
}

const labInfo = n => LABS.find(s => s.name === n);
/* the profile's labs as the records page reads them (#845), for the key-lab tiles' preview to show what the Overview's
   tiles do: each result's range and flag by the one rule (ranges.js applyRangeOverrides, with the ranges and About this
   person as saved: a flag as its report's, an older import's "HH" High, a range from Settings where its report gave
   none), a lab's imports joined in one series a unit, in time, at one time a flagged result after an unflagged one
   (same.js joinSeries, #833). It read the latest of the lab's first series as sent, and only H and L: no ◆, no flag
   from a range, a copy's in another import's series. LABS stays as sent (the ranges' preview, unranged, reads it).
   labLatest(n): of n's series (one a unit, #438), the one whose latest result is the latest, as the Overview's tile */
let labsMemo = null;
function labsRead() {
  if (labsMemo?.[0] === LABS && labsMemo[1] === RANGE_CFG) return labsMemo[2];
  // each series' ranges in the unit it came in, then one in another unit than its test's first series that converts
  // to it exactly (s.join, server/units.py annotate) converted into that one, as Labs and the Overview show it (#1540:
  // units.js ucJoin; its results were put in that series as they came, "131 g/dL")
  const each = LABS.filter(s => !s.watch).map(s => ({...s, pts: s.pts.map(p => Object.assign([...p], {ts: zParse(p[0])}))}));
  applyRangeOverrides(each, RANGE_CFG);
  ucJoin(each);
  const by = new Map();
  for (const s of each) {
    const k = s.name + "\u001f" + (s.unit || "");
    if (by.has(k)) by.get(k).pts.push(...s.pts); else by.set(k, s);
  }
  const out = [...by.values()];
  for (const s of out) s.pts.sort((a, b) => a.ts - b.ts || !!a[4] - !!b[4]);
  labsMemo = [LABS, RANGE_CFG, out];
  return out;
}
/* a preview tile's value, last (here and presets.js), said as dated ahead where every result of the lab is (#2033) */
function labTileValue(last, unit) {
  return el("span", {class: "val"}, last[5] || fmtNum(last[1]), el("small", {text: unit}),
    ...(isoDay(last.ts) > zToday() ? [el("small", {}, el("span", {class: "vh", text: ", "}), "dated ahead of today")] : []));
}
const labLatest = (n, picks = [n]) => [true, false].reduce((got, past) => got || labsRead().filter(s => s.name === n || testOf(s) === n && !picks.includes(s.name))   // (#1648: any unit of the pick's test, overview.js ovKeySeries)
  .map(s => past ? {...s, pts: s.pts.filter(p => isoDay(p.ts) <= zToday())} : s).filter(s => s.pts.length)   // (#2033: its results up to today, as the Overview's tile; every one only where all are dated ahead)
  .reduce((a, s) => !a || s.pts.at(-1).ts > a.pts.at(-1).ts || s.pts.at(-1).ts === a.pts.at(-1).ts && s.pts.at(-1)[4] && !a.pts.at(-1)[4] ? s : a, null), null);
const nick = n => labNameShown(n, NICK, LAB_SHOWN);   // (the user's name, else Sanguity's, #1332: util-app.js labNameShown)
/* (#1335) a lab's name in the records, muted beside the name it's shown by, where the user renamed it (util.js
   labRenamed): " · Platelet Count" beside "Thrombocytes", nothing beside Sanguity's "Platelets" */
const nickBeside = n => labRenamed(n, NICK, LAB_SHOWN) ? el("small", {class: "muted", text: ` · ${n}`}) : null;
/* the lab a name typed in means (#458): its name in the records or the one it's shown by, in any letter case; null
   when this profile has none by it, the name as typed when its labs aren't known here. #labShown suggests the names
   shown, each with its name in the records when that's another */
const labNamed = t => { const low = t.toLowerCase();
  return !LABS.length ? t : LAB_NAMES.find(n => n === t) || LAB_NAMES.find(n => nick(n) === t) || LAB_NAMES.find(n => n.toLowerCase() === low || nick(n).toLowerCase() === low) || null; };
const labShownList = () => $("#labShown").replaceChildren(...LAB_NAMES.map(n => el("option", {value: nick(n), label: looseSame(nick(n), n) ? null : n})));   // (#1335: not for letter case alone)

/* #36 the Overview's key-lab tiles: the profile's own labs, picked, ordered, and previewed as the Overview shows them:
   by panel (#279, labGroups in util-app.js), in order within each. A saved order whose panels are mixed is the same
   order grouped, not a change to save. */
function tilesEditor(value, changed, ro, setting) {
  const msg = el("span", {class: "msg", role: "status"});
  const preview = el("div", {class: "tiles set-preview", role: "group", "aria-label": "Preview of the Overview's key lab tiles"});
  const sugg = el("div", {class: "set-sugg"});
  const groups = list => labGroups(list, LABS), grouped = list => groups(list).flatMap(g => g.labs);
  const isDefault = list => same(list, grouped(setting.default));
  const update = () => { drawPreview(); pick?.sync(); changed(); };
  /* (#1165) taken out (from: its row's Remove, its menu, the picker), said with an Undo that puts it back where it was,
     focus back on its handle, or its tick; from its Remove, focus on the next one's (or its menu's, on a phone), else
     the last one's, else the field */
  const take = (n, from) => {
    const was = ol.get(), at = was.indexOf(n);
    ol.set(was.filter(x => x !== n)); update();
    if (from === "row") {
      const rows = [...ol.node.querySelectorAll("li[data-i]")], li = rows[at] || rows[at - 1];
      (li && [...li.querySelectorAll(`[aria-label^="Remove "], [data-act=more]`)].find(b => b.getClientRects().length) || input).focus();
    }
    editSaid(msg, `${nick(n)} taken out.`, () => {
      const l = ol.get().filter(x => x !== n); l.splice(Math.min(at, l.length), 0, n); ol.set(l); update();
      (from === "pick" ? pickBox(pick, n) : ol.node.querySelector(`li[data-i="${ol.get().indexOf(n)}"] [data-act=grip]`))?.focus();
      editSaid(msg, `${nick(n)} put back.`);
    });
  };
  const ol = orderList(value, {ro, changed: update, name: nick, group: groups,
    body: n => { const s = labInfo(n); return [el("span", {class: "set-name"}, nick(n), nickBeside(n)),
      el("span", {class: "set-count muted", text: s ? `${s.pts.length} result${s.pts.length === 1 ? "" : "s"}` : "no results here"})]; },
    extra: n => [el("button", {class: "btn small", type: "button", text: "Remove", "aria-label": `Remove ${nick(n)}`, onclick: () => take(n, "row")})],
    more: n => [{text: "Remove", run: () => take(n, "menu")}]});
  function drawPreview() {
    const names = keyLabTiles(ol.get(), LABS, isDefault(ol.get())), gs = groups(names);
    preview.replaceChildren(...gs.flatMap(g => [gs.length > 1 ? el("h5", {class: "lab-panel", text: g.panel}) : null, ...g.labs.map(of => {
      const s = labLatest(of, names), n = s.name, last = s.pts.at(-1), st = statusOf(last);   // its status as the Overview's tile says it (#845)
      return el("div", {class: "tile", "data-lab": n},
        el("span", {class: "lbl"}, el("span", {text: nick(n), "data-tip": labRenamed(n, NICK, LAB_SHOWN) ? n : null}), labRenamed(n, NICK, LAB_SHOWN) ? el("span", {class: "vh", text: ` (${n})`}) : null,   // #358 (a rename's alone, #1335)
          ...(st && st.cls !== "ok" ? [el("span", {class: "st " + st.cls, "data-tip": st.title}, st.text), st.title ? el("span", {class: "vh", text: `, ${st.title.toLowerCase()}`}) : null] : [])),
        labTileValue(last, unitSaid(s.unit) || ""));
    })]).filter(Boolean));
    if (!names.length) preview.append(el("p", {class: "hint", text: LABS.length ? "None of these labs has results in this profile yet." : "This profile has no lab results yet."}));
    else if (isDefault(ol.get()) && names.some(n => !ol.get().includes(n)))
      preview.prepend(el("p", {class: "hint set-wide", text: "Few of the default labs have results here, so the Overview shows this profile's most-measured labs until you choose."}));
  }
  /* (#1165) every lab in the records to pick from (labPicker) in place of a few of the most measured as chips, and
     the most-measured labs at once, with an Undo */
  const input = labFind("Lab to add as a tile");
  const add = () => {
    const typed = input.value.trim().replace(/\s+/g, " "), n = labNamed(typed);
    if (!typed) return;
    if (LABS.length && !n) { sayIn(msg, `This profile has no lab called “${typed}”. Pick one from the list.`, true); return; }
    const had = ol.get().includes(n);
    if (!had) { ol.set([...ol.get(), n]); update(); }
    input.value = ""; pick.filter(); editSaid(msg, had ? `${nick(n)} is a tile already.` : `${nick(n)} added.`); input.focus();
  };
  input.addEventListener("keydown", ev => { if (ev.key === "Enter") { ev.preventDefault(); add(); } });
  const pick = ro ? null : labPicker(input, () => ol.get(), (n, on) => {
    if (!on) { take(n, "pick"); return; }
    ol.set([...ol.get(), n]); update(); editSaid(msg, `${nick(n)} added.`);
  });
  if (!ro && LABS.length) sugg.append(el("button", {class: "btn small", type: "button", text: "Use the most-measured labs", onclick: () => {
    const was = ol.get();
    ol.set(mostMeasured(LABS).slice(0, 12)); update();
    editSaid(msg, "Now the 12 most-measured labs; Save to keep them.", () => { ol.set(was); update(); editSaid(msg, "The labs are back as they were."); });
  }}));
  drawPreview();
  const box = el("div", {class: "set-list"}, ol.node);
  if (!ro) box.append(el("div", {class: "set-add"}, input, el("button", {class: "btn", type: "button", text: "Add", onclick: add})), sugg, msg, pick.node);
  box.append(el("h4", {class: "set-ph", text: "Preview"}), preview);
  return {node: box, get: () => { const l = ol.get(); return same(l, grouped(setting.value)) ? setting.value : l; }};
}

/* #40 the main tabs: shown or hidden, in order; one at least stays shown */
const TAB_LABEL = {overview: "Overview", health: "Body and activity", medications: "Medications", timeline: "Timeline", documents: "Documents", labs: "Labs", costs: "Costs"};   // #172, #275, documents 1
function tabsEditor(value, changed, ro) {
  const hidden = new Set(value.hidden), msg = el("span", {class: "msg", role: "status"});
  let ol = null;
  /* (#1165) a tab shown or hidden (its switch, or Show it beside a Dashboard section's name: tabLinks), said with an
     Undo; the last shown one stays shown */
  const flip = (t, on) => {
    if (!on && ol.get().filter(x => !hidden.has(x) && x !== t).length < 1) return false;
    if (on) hidden.delete(t); else hidden.add(t);
    const cb = ol.node.querySelector(`input[data-tab="${t}"]`);
    if (cb) cb.checked = on;
    sync(); changed(); tabLinks();
    return true;
  };
  const said = (t, on) => editSaid(msg, `${TAB_LABEL[t] || t} ${on ? "shown" : "hidden"}.`, () => {
    if (!flip(t, !on)) return;
    ol.node.querySelector(`input[data-tab="${t}"]`)?.focus();
    editSaid(msg, `${TAB_LABEL[t] || t} ${on ? "hidden" : "shown"} again.`);
  });
  const sync = () => {   // the last shown tab can't be hidden
    if (!ol) return;
    const shown = ol.get().filter(t => !hidden.has(t)).length;
    for (const cb of ol.node.querySelectorAll("input[type=checkbox]")) cb.disabled = ro || (cb.checked && shown === 1);
  };
  ol = orderList(value.order, {ro, name: t => TAB_LABEL[t] || t, changed, drawn: () => sync(),
    body: t => [el("label", {class: "set-name set-check switch"},   // a switch each (#259)
      el("input", {type: "checkbox", role: "switch", checked: !hidden.has(t), "data-tab": t, onchange: ev => { flip(t, ev.target.checked); said(t, ev.target.checked); }}),
      ` Show ${TAB_LABEL[t] || t}`,
      t === "costs" && !HAS_CLAIMS ? el("small", {class: "muted", text: " · no claims in this profile"}) : null)]});
  sync();
  return {node: el("div", {}, ol.node, msg), get: () => ({order: ol.get(), hidden: ol.get().filter(t => hidden.has(t))}),
    show: t => { if (flip(t, true)) said(t, true); }};
}

/* a pick-one group of radios (#193): the labels, each with its radio, drawn as one segmented control (app.css .seg) */
const radioSeg = labels => el("div", {class: "seg wrap"}, ...labels);
/* #45 this user's theme, shown as it's picked (#272: saved then, settings.js saveNow), as Dark mode or Light mode in
   your menu saves it too (#410). A choice of this browser's own (made there before a password was changed, or left
   from before #410) is said, with a way to drop it. Each control has an id, for focus to come back to once the
   section is drawn again (a toast's Undo). */
function themeEditor(value, changed, ro) {
  const note = el("p", {class: "hint", id: "themeOwn"});
  const opts = [["system", "Follow the system"], ["light", "Light"], ["dark", "Dark"]];
  const box = el("fieldset", {class: "set-radios"}, el("legend", {class: "set-sr", text: "Default theme"}),
    radioSeg(opts.map(([v, l]) => el("label", {}, el("input", {type: "radio", name: "theme", id: "theme-" + v, value: v, checked: v === value, disabled: ro,
      onchange: () => { note.remove(); changed(); }}), l))));   // (this browser's own choice gives way to it)
  let own = null; try { own = localStorage.getItem("ht-theme"); } catch (e) {}
  if (own === "light" || own === "dark")
    note.append(`This browser shows ${own}, a choice of its own, until you pick a theme here. `,
      el("button", {class: "btn small", type: "button", text: "Use my default on this browser", onclick: () => {
        try { localStorage.removeItem("ht-theme"); } catch (e) {} applyTheme(); note.textContent = "This browser now uses your default."; }}));
  return {node: el("div", {}, box, note.childNodes.length ? note : null), get: () => box.querySelector("input:checked")?.value || value};
}
/* #225 some of a few choices, each a checkbox (the Overview's home readings as tiles), in the server's order */
function choicesEditor(value, changed, ro, setting) {
  const boxes = Object.entries(setting.choices || {}).map(([id, label]) => el("label", {class: "check"},
    el("input", {type: "checkbox", id: `${setting.key}-${id}`, value: id, checked: value.includes(id) || null, disabled: ro, onchange: changed}), " " + label));
  return {node: el("div", {class: "row set-choices", role: "group", "aria-label": setting.label}, ...boxes),
    get: () => boxes.map(b => b.querySelector("input")).filter(i => i.checked).map(i => i.value)};
}
/* #1108 one of a few (In-range results), radios in one segmented control as the theme's, in the server's order */
function choiceEditor(value, changed, ro, st) {
  const box = el("fieldset", {class: "set-radios"}, el("legend", {class: "set-sr", text: st.label}),
    radioSeg(Object.entries(st.choices || {}).map(([v, l]) => el("label", {}, el("input", {type: "radio", name: st.key, id: `${st.key}-${v}`, value: v, checked: v === value, disabled: ro, onchange: changed}), l))));
  return {node: box, get: () => box.querySelector("input:checked")?.value || value};
}
function toggleEditor(value, changed, ro, setting) {   // a switch (#259), named by the setting's heading above it
  const input = el("input", {type: "checkbox", role: "switch", id: setting.key, "aria-label": setting.label, checked: value ? "" : null, disabled: ro, onchange: changed});
  return {node: el("label", {class: "check switch"}, input), get: () => input.checked};
}
/* (refill 5, #1667) a whole number from the setting's min to its max (meds.refillLead: 1 to 60), named by its heading;
   empty: none, which the server refuses in its words. (admin-sources.js has its own numberEditor, on settings.html too) */
function wholeEditor(value, changed, ro, setting) {
  const input = el("input", {type: "number", step: 1, min: setting.min, max: setting.max, value: value ?? "", disabled: ro, oninput: changed,
    class: "set-num", id: setting.key, "aria-label": setting.label});
  return {node: input, get: () => input.value === "" ? null : +input.value};
}
/* (household 4, #1669) Profiles on Household: each of your profiles ticked when Household lists it; saves the ones unticked, only yours (an id of a profile you're no longer on goes at the next save); the stored value until a box is touched, so null (the demo left off) isn't a change */
function profilesEditor(value, changed, ro, st) {
  const left = sgHouseholdLeft(value, ME);
  let touched = false;
  const boxes = ME.profiles.map(p => el("label", {class: "check"},
    el("input", {type: "checkbox", id: `household-left-${p.id}`, value: p.id, checked: left.includes(p.id) ? null : "", disabled: ro, onchange: () => { touched = true; changed(); }}), p.name));
  const node = el("fieldset", {class: "set-profiles"}, el("legend", {class: "set-sr", text: st.label}),
    ...(boxes.length ? boxes : [el("p", {class: "hint", text: "No profiles yet."})]));
  return {node, get: () => touched ? ME.profiles.filter(p => !node.querySelector(`#household-left-${p.id}`).checked).map(p => p.id) : value};
}
const EDITORS = {labs: labsEditor, tiles: tilesEditor, names: namesEditor, rules: rulesEditor, tabs: tabsEditor, theme: themeEditor,
  milestones: milestonesEditor, choices: choicesEditor, choice: choiceEditor, toggle: toggleEditor, profiles: profilesEditor, number: wholeEditor};

/* ---------------------------------------------------------------- dates and times (#42): each person's own time
   zone and date format (dates.js uses them on every page) */
/* the zone is a field you type into to search the IANA zones (#259: a list of about 400 was long to scroll), shown
   with spaces ("America/New York"); only a zone on the list is kept, anything else says so and isn't saved */
let zoneLists = 0;
function zoneEditor(value, changed, ro) {
  let zones = [];
  try { zones = Intl.supportedValuesOf("timeZone"); } catch (e) {}
  const here = browserZone(), shown = z => z.replace(/_/g, " ");
  let cur = value || here;
  for (const z of [cur, here, "UTC"]) if (!zones.includes(z)) zones.unshift(z);
  const id = "zones" + (++zoneLists), msgId = id + "-msg";
  const list = el("datalist", {id}, ...zones.map(z => el("option", {value: shown(z)})));
  const input = el("input", {class: "set-select set-zone", type: "text", id: "timeZone", list: id, "aria-label": "Time zone", "aria-describedby": msgId,
    autocomplete: "off", spellcheck: "false", disabled: ro, value: shown(cur)});
  const hint = el("span", {class: "hint", id: msgId});
  const use = beside("Use this device's", "Use this device's time zone", () => { input.value = shown(here); pick(true); input.focus(); });   // the field's height (#374); hidden now, focus on the field (#376)
  use.hidden = ro;
  const zoneOf = t => zones.find(z => z === t.trim().replace(/ /g, "_")) || zones.find(z => shown(z).toLowerCase() === t.trim().toLowerCase());
  const note = () => { const same = cur === here; use.hidden = ro || same;
    hint.textContent = input.getAttribute("aria-invalid") === "true" ? "Pick a time zone from the list, such as America/New York."
      : same ? "" : `This device is set to ${shown(here)}.`; };
  /* a zone on the list is the value once it's picked from the list or the field is left (#272: saved then), not as
     it's typed: "EST" on the way to "EST5EDT" isn't one */
  const pick = (final = false) => {
    const z = zoneOf(input.value);
    if (z) { input.removeAttribute("aria-invalid"); if (final) { input.value = shown(z); if (z !== cur) { cur = z; changed(); } } }
    else if (final) input.setAttribute("aria-invalid", "true");
    note();
  };
  input.oninput = ev => pick(ev.inputType === "insertReplacementText" || !ev.inputType);   // (picked from the list)
  input.onchange = () => pick(true);
  note();
  return {node: el("div", {class: "set-add"}, input, list, use, hint), get: () => cur};
}
function formatEditor(value, changed, ro) {
  const sel = el("select", {class: "set-select", id: "dateFormat", "aria-label": "Date format", disabled: ro, onchange: changed},
    ...Object.entries(DATE_FORMATS).map(([k, example]) => el("option", {value: k, text: example})));
  sel.value = value || browserFormat();
  return {node: el("div", {class: "set-add"}, sel), get: () => sel.value};
}
EDITORS.timezone = zoneEditor;
EDITORS.dateformat = formatEditor;
/* (#1165) a month (Costs' tax year's first, as Costs sets it: costs.js), saved as it's picked */
EDITORS.month = (value, changed, ro, st) => {
  const sel = el("select", {class: "set-select", id: st.key, "aria-label": st.label, disabled: ro, onchange: changed},
    ...Array.from({length: 12}, (_, i) => el("option", {value: i + 1, text: new Date(2026, i, 15).toLocaleDateString("en-US", {month: "long"})})));
  sel.value = String(value || 1);
  return {node: el("div", {class: "set-add"}, sel), get: () => +sel.value};
};

/* (#1164, finance 6) Profile → Dashboard → Costs: what counts as care in each kind of payments file, in the review's
   words (sgChoiceSaid, util-app.js), with Change (its form in place, without counts) and Forget (with Undo). Saved by
   the group's bar, never INSTANT. A key in value that st.choices doesn't list is kept as it is and not drawn. */
function paymentChoicesEditor(value, changed, ro, st) {
  const val = value && typeof value === "object" && !Array.isArray(value) ? value : {};
  const kinds = st.choices && typeof st.choices === "object" ? st.choices : {};
  const box = el("div", {class: "set-paychoices"}), list = el("div", {class: "set-pclist"});
  const msg = el("span", {class: "msg", role: "status"});
  const none = el("p", {class: "hint", text: "Nothing remembered yet. The next payments file you upload asks what counts as care, and what you choose is shown here."});
  const entries = [];
  const labelMap = choice => {
    const m = {};
    for (const raw of Array.isArray(choice.labels) ? choice.labels : []) {
      if (typeof raw !== "string") continue;
      const i = raw.indexOf(" ");
      if (i > 0) m[raw.slice(0, i)] = raw.slice(i + 1);
    }
    return m;
  };
  const listsFor = (info, choice) => {
    const out = [];
    for (const [k, label] of Object.entries(info.lists || {})) {
      const had = Array.isArray(choice[k]) ? choice[k] : [];
      if (!had.length) continue;
      const lm = k === "whole" ? labelMap(choice) : null;
      out.push({key: k, label, items: had.map(n => lm ? {name: n, label: lm[n] || "an account"} : {name: n})});
    }
    return out;
  };
  for (const [kind, info] of Object.entries(kinds)) {
    if (!(kind in val) || !val[kind] || typeof val[kind] !== "object") continue;
    const orig = val[kind], lists = listsFor(info, orig);
    const saidSpan = el("span", {text: sgChoiceSaid(orig, lists) || "nothing chosen"});
    const line = el("p", {class: "set-paychoice-line"}, el("b", {text: `${info.label}:`}), " ", saidSpan);
    const entry = {kind, info, orig, lists, forgotten: false, opened: false, edited: false, form: null,
      listInputs: [], flagInputs: [], words: null, wordInput: null, block: null, changeBtn: null};
    const current = () => {
      if (!entry.opened) return orig;
      const copy = {...orig};
      for (const l of entry.listInputs) copy[l.key] = l.inputs.filter(x => x.checked).map(x => x.value);
      for (const f of entry.flagInputs) if (f.key in orig || entry.edited) copy[f.key] = f.input.checked;
      if (entry.words) {
        const w = entry.wordInput.value.trim().slice(0, 40).toLowerCase();
        const out = [...entry.words];
        if (w && out.length < 60 && !out.includes(w)) out.push(w);
        copy.words = out;
      }
      return copy;
    };
    const syncLine = () => { saidSpan.textContent = sgChoiceSaid(current(), lists) || "nothing chosen"; };
    const buildForm = () => {
      const parts = [];
      for (const l of lists) {
        const made = l.items.map(it => {
          const inp = el("input", {type: "checkbox", value: it.name, checked: true, onchange: () => { entry.edited = true; syncLine(); changed(); }});
          return [inp, el("label", {class: "imp-choose-box"}, inp, el("span", {text: it.label || it.name}))];
        });
        entry.listInputs.push({key: l.key, inputs: made.map(([i]) => i)});
        parts.push(el("fieldset", {class: "imp-choose-list"}, el("legend", {text: l.label}), ...made.map(([, lbl]) => lbl)));
      }
      for (const [fk, flabel] of Object.entries(info.flags || {})) {
        const f = {key: fk, input: null};
        f.input = el("input", {type: "checkbox", checked: typeof orig[fk] === "boolean" ? orig[fk] : true,
          onchange: () => { entry.edited = true; syncLine(); changed(); }});
        entry.flagInputs.push(f);
        parts.push(el("label", {class: "imp-choose-box"}, f.input, el("span", {text: flabel})));
      }
      if (info.words) {
        const words = [...(Array.isArray(orig.words) ? orig.words : [])];
        entry.words = words;
        const wlist = el("ul", {class: "imp-choose-chips"});
        const input = el("input", {type: "text", maxlength: 40, "aria-label": "A word to add",
          oninput: () => { entry.edited = true; syncLine(); changed(); }});
        entry.wordInput = input;
        const render = () => {
          wlist.replaceChildren(...words.map(w => {
            const rm = el("button", {class: "btn", type: "button", "aria-label": `Remove ${w}`, text: "×",
              onclick: () => { words.splice(words.indexOf(w), 1); entry.edited = true; render(); input.focus(); syncLine(); changed(); }});
            return el("li", {}, el("span", {text: w}), rm);
          }));
        };
        const add = () => {
          const w = input.value.trim().slice(0, 40).toLowerCase();
          if (w && words.length < 60 && !words.includes(w)) { words.push(w); render(); }
          input.value = "";
          input.focus();
          syncLine();
          changed();
        };
        const plus = el("button", {class: "btn", type: "button", text: "Add a word", onclick: add});
        input.addEventListener("keydown", e => { if (e.key === "Enter") { e.preventDefault(); add(); } });
        render();
        parts.push(el("fieldset", {class: "imp-choose-words"}, el("legend", {text: info.words}), wlist,
          el("div", {class: "imp-choose-add"}, input, plus)));
      }
      return el("div", {class: "imp-choose"}, ...parts);
    };
    const block = el("div", {class: "set-paychoice"}, line);
    entry.block = block;
    if (!ro) {
      const changeBtn = el("button", {class: "btn small set-pc-change", type: "button", text: "Change",
        "aria-expanded": "false", "aria-label": `Change what counts as care in ${info.label} files`});
      entry.changeBtn = changeBtn;
      changeBtn.onclick = () => {
        if (!entry.form) {
          entry.opened = true;
          entry.form = buildForm();
          block.append(entry.form);
        } else {
          entry.form.hidden = !entry.form.hidden;
        }
        const open = !entry.form.hidden;
        changeBtn.setAttribute("aria-expanded", String(open));
        if (open) entry.form.querySelector("input, button")?.focus();
      };
      const forgetBtn = el("button", {class: "btn small", type: "button", text: "Forget",
        "aria-label": `Forget what counts as care in ${info.label} files`});
      forgetBtn.onclick = () => {
        const next = block.nextElementSibling;
        entry.forgotten = true;
        block.remove();
        if (!list.children.length) list.append(none);
        changed();
        editSaid(msg, `${info.label}: forgotten. The next file of this kind asks again.`, () => {
          entry.forgotten = false;
          none.remove();
          let before = null;
          for (let i = entries.indexOf(entry) + 1; i < entries.length; i++) {
            if (!entries[i].forgotten) { before = entries[i].block; break; }
          }
          list.insertBefore(block, before);
          changed();
          editSaid(msg, `${info.label}: put back.`);
          changeBtn.focus();
        });
        (next?.querySelector(".set-pc-change") || msg.querySelector("button"))?.focus();
      };
      block.append(el("div", {class: "set-add"}, changeBtn, forgetBtn));
    }
    entries.push(entry);
    list.append(block);
  }
  if (!entries.length) list.append(none);
  box.append(list, msg);
  const byKind = Object.fromEntries(entries.map(e => [e.kind, e]));
  return {node: box, get: () => {
    const out = {};
    for (const k of Object.keys(val)) {
      const e = byKind[k];
      if (!e) { out[k] = val[k]; continue; }
      if (e.forgotten) continue;
      if (!e.edited) { out[k] = val[k]; continue; }
      const copy = {...e.orig};
      for (const l of e.listInputs) copy[l.key] = l.inputs.filter(x => x.checked).map(x => x.value);
      for (const f of e.flagInputs) copy[f.key] = f.input.checked;
      if (e.words) {
        const w = e.wordInput.value.trim().slice(0, 40).toLowerCase();
        const ws = [...e.words];
        if (w && ws.length < 60 && !ws.includes(w)) ws.push(w);
        if ("words" in e.orig || ws.length) copy.words = ws;
      }
      const hasList = Object.keys(e.info.lists || {}).some(lk => Array.isArray(copy[lk]) && copy[lk].length > 0);
      const hasWords = Array.isArray(copy.words) && copy.words.length > 0;
      if (!hasList && !hasWords && copy.codes !== true) continue;
      out[k] = copy;
    }
    return same(out, value) ? value : out;
  }};
}
EDITORS.paymentChoices = paymentChoicesEditor;

/* #37 saved Trends views: each a name, its labs and whether it's the default (one at most); renamed, changed,
   removed or added here, saved from Trends too (trends-views.js) */
function viewsEditor(value, changed, ro) {
  const box = el("div", {class: "set-views"}), list = el("div", {class: "set-vlist"}), msg = el("span", {class: "msg", role: "status"});
  let n = 0, addBtn = null;
  /* (#1165) a view taken out: focus on the next one's name, else (the last) on Add a view, below, where it was; said with an Undo */
  const take = item => {
    const at = [...list.children].indexOf(item), named = item.querySelector("[data-k=name]").value.trim();
    const next = item.nextElementSibling;
    item.remove(); changed();
    (next?.querySelector("[data-k=name]") || addBtn)?.focus();
    editSaid(msg, named ? `The view “${named}” taken out.` : "The view taken out.", () => {
      list.insertBefore(item, list.children[at] || null); none.remove(); changed();
      item.querySelector("[data-k=name]").focus(); editSaid(msg, "The view put back.");
    });
  };
  const make = v => {
    const id = "tv" + (++n), name = el("input", {id: id + "n", value: v.name, maxlength: 60, disabled: ro, oninput: changed, "data-k": "name"});
    const def = el("input", {type: "radio", name: "tvDefault", checked: v.default ? "" : null, disabled: ro, onchange: changed, "data-k": "default"});
    const labs = labsEditor(v.labs, changed, ro, null, {fold: true});   // (its picker behind a disclosure: one a view)
    const item = el("div", {class: "set-view"},
      el("div", {class: "row"}, el("label", {for: id + "n", text: "Name"}), name,
        el("label", {class: "check"}, def, "Default"),
        ro ? null : beside("Remove", `Remove the view ${v.name || "without a name"}`, () => take(item))),
      labs.node);
    item._labs = labs;
    return item;
  };
  list.append(...value.map(make));
  const none = el("p", {class: "hint", text: "No saved views yet. Pick labs on Labs and press Save view…"});
  box.append(...present(list, value.length ? null : none));
  if (!ro) box.append(el("div", {class: "set-add"},
    addBtn = small("Add a view", "Add a view", () => { none.remove(); const it = make({name: "", labs: [], default: false}); list.append(it); it.querySelector("input").focus(); changed(); }),
    small("No default", "No default view", () => { list.querySelectorAll("[data-k=default]").forEach(r => { r.checked = false; }); changed(); editSaid(msg, "No view is the default now."); })), msg);
  return {node: box, get: () => [...list.children].map(it => ({name: it.querySelector("[data-k=name]").value.trim(),
    labs: it._labs.get(), default: it.querySelector("[data-k=default]").checked}))};
}
EDITORS.views = viewsEditor;
/* #41 this user's units: one group of choices per part (lab tests, weights, temperatures), from the server's list */
function unitsEditor(value, changed, ro, st) {
  const parts = [["lab", "Lab tests"], ["weight", "Weight"], ["temperature", "Temperature"], ["height", "Height"]];   // height: #194
  const boxes = parts.map(([part, label]) => el("fieldset", {class: "set-radios", "data-part": part}, el("legend", {text: label}),
    radioSeg(Object.entries((st.choices || {})[part] || {}).map(([v, l]) => el("label", {},
      el("input", {type: "radio", name: "units-" + part, id: `units-${part}-${v}`, value: v, checked: v === (value[part] || "reported"), disabled: ro, onchange: changed}), l)))));
  return {node: el("div", {class: "set-units"}, ...boxes),
    get: () => Object.fromEntries(parts.map(([part], i) => [part, boxes[i].querySelector("input:checked")?.value || value[part] || "reported"]))};
}
EDITORS.units = unitsEditor;

/* ---------------------------------------------------------------- #44 reference ranges from settings (ranges.js) */
/* the birth date and sex the rows' ages and sexes are matched against: About this person's (#194, here: #267), loaded
   with the sections; the preview of what the rows colour uses them */
let RANGE_CFG = {birthDate: "", sex: "", overrides: []};
function rangesUses() {
  const b = RANGE_CFG.birthDate, s = RANGE_CFG.sex;
  return el("p", {class: "hint", id: "rangesUses"}, "Ages and sexes are matched against ",
    el("a", {href: `sharing.html?profile=${PID}#about`, text: "About this person"}), ": ",
    b ? `born ${fmtD(zParse(b))}` : "no birth date (rows with an age band aren't used)", "; ",
    s ? `sex used for reference ranges ${s}` : "no sex for reference ranges (only rows for anyone are used)", ".");
}
/* the profile's lab series with numeric results whose report gives no range or flag: [{name, unit, pts}] */
const unranged = () => LABS.filter(s => !s.watch).map(s => ({name: s.name, test: s.unitAsk?.test ?? s.name, unit: s.unit || "",   // (#1648) a range is its test's
  pts: s.pts.filter(p => typeof p[1] === "number" && p[2] == null && p[3] == null && !String(p[4] || "").trim())})).filter(s => s.pts.length);
function rangesEditor(value, changed, ro) {
  const SEX = [["any", "Anyone"], ["female", "Female"], ["male", "Male"]];
  const cols = [["lab", "Lab (name in the records)"], ["unit", "Unit"], ["sex", "Sex"], ["ageFrom", "Age from"], ["ageTo", "Age to"], ["low", "Low"], ["high", "High"]];
  const body = el("div", {class: "set-lines rng"});
  body.append(el("div", {class: "set-line set-head", "aria-hidden": "true"}, ...cols.map(([, l]) => el("span", {text: l})), el("span")));
  const num = (k, v, attrs) => el("input", {"data-k": k, type: "number", value: v ?? "", disabled: ro, oninput: edited, step: "any", ...attrs});
  const make = r => {
    const field = (k, l, input) => el("label", {}, el("span", {class: "set-lbl", text: l}), input);
    const row = el("div", {class: "set-line"},
      field("lab", cols[0][1], el("input", {"data-k": "lab", value: r.lab || "", list: "labNames", maxlength: 120, disabled: ro, oninput: edited})),
      field("unit", "Unit", el("input", {"data-k": "unit", value: r.unit || "", maxlength: 30, disabled: ro, oninput: edited})),
      field("sex", "Sex", el("select", {"data-k": "sex", disabled: ro, onchange: edited}, ...SEX.map(([v, l]) => el("option", {value: v, text: l, selected: (r.sex || "any") === v ? "" : null})))),
      field("ageFrom", "Age from", num("ageFrom", r.ageFrom, {min: 0, max: 130, step: 1, placeholder: "any"})),
      field("ageTo", "Age to", num("ageTo", r.ageTo, {min: 0, max: 130, step: 1, placeholder: "any"})),
      field("low", "Low", num("low", r.low)),
      field("high", "High", num("high", r.high)));
    row.append(ro ? el("span") : beside("Remove", "Remove this range", () => { row.remove(); edited(); }));
    return row;
  };
  const read = () => [...body.querySelectorAll(".set-line:not(.set-head)")].map(row => {
    const v = k => row.querySelector(`[data-k="${k}"]`).value, n = k => v(k) === "" ? null : +v(k);
    return {lab: v("lab").trim(), unit: v("unit").trim(), sex: v("sex"), ageFrom: n("ageFrom"), ageTo: n("ageTo"), low: n("low"), high: n("high")};
  }).filter(r => r.lab || r.unit || r.low != null || r.high != null);
  const add = r => { const row = make(r); body.append(row); row.querySelector("input").focus(); edited(); };
  const sugg = el("div", {class: "set-sugg"}), preview = el("p", {class: "hint", id: "rangesPreview"});   // (#1745) plain text: not a live region, so drawing it says nothing about a section that is not open
  const edited = () => { update(); announce(preview.textContent); };   // (#1745) said when the person changes a range, never when it is drawn
  function update() {
    const rows = read(), cfg = {...RANGE_CFG, overrides: rows}, without = unranged();
    const total = without.reduce((a, s) => a + s.pts.length, 0);
    let hit = 0, out = 0;
    for (const s of without) for (const p of s.pts) { const r = rangeRowFor(cfg, s.test, s.unit, String(p[0]).slice(0, 10)); if (r) { hit++; if (rangeFlag(p[1], r.low, r.high, rangeCmp(p[5]))) out++; } }   // the one flag rule (#752)
    preview.textContent = !total ? "Every lab result here has a range or flag from its report, so none of these would be used yet."
      : `${total} result${total === 1 ? "" : "s"} here ha${total === 1 ? "s" : "ve"} no range on ${total === 1 ? "its" : "their"} report; these ranges fit ${hit}` +
        (hit ? `, ${out} of them outside.` : ".");
    if (!ro) {
      const have = new Set(rows.map(r => rNorm(r.lab) + "\u001f" + rUnit(r.unit)));
      const left = without.filter(s => !have.has(rNorm(s.test) + "\u001f" + rUnit(s.unit))).sort((a, b) => b.pts.length - a.pts.length).slice(0, 8);
      sugg.replaceChildren(...(left.length ? [el("span", {class: "muted", text: "Results without a range: "}),
        ...left.map(s => {   // named by the words it shows first (WCAG 2.5.3, label in name), then what it does
          const shown = `${nick(s.name)}${unitAfter(nick(s.name), unitSaid(s.unit))} · ${s.pts.length}`;
          return el("button", {class: "chip", type: "button", "aria-label": `${shown}: add a range for ${s.test} in ${s.unit || "no unit"}`,
            onclick: () => add({lab: s.test, unit: s.unit, sex: "any"})}, icon("plus"), shown);
        })] : []));
    }
    changed();
  }
  body.append(...value.map(make));
  const box = el("div", {}, body);
  if (!ro) box.append(el("div", {class: "set-add"}, el("button", {class: "btn small", type: "button", text: "Add a range", onclick: () => add({sex: "any"})})), sugg);
  box.append(preview, rangesUses());   // #194
  const ed = {node: box, get: read};
  queueMicrotask(update);
  return ed;
}
EDITORS.ranges = rangesEditor;

/* ---------------------------------------------------------------- the sections (#174, #272): each setting with its
   editor. A simple preference (a kind in INSTANT: the theme, the time zone and date format, units, choices ticked on
   or off, one of a few: In-range results) is saved as it's changed, a toast saying so with an Undo. A list or a value
   (key labs, names, ranges, milestones...) is kept as changed, marked "not saved", its section's data-dirty the
   number of them, until the group's bar (sidebar.js) saves every change shown, or Discard puts them back as saved; the group is marked in the
   sidebar, and leaving the page or picking another profile asks first (sidebar.js). Whose settings these are is said
   once per group, above them; a setting says it only where its section mixes them. Where a setting's value comes
   from ("your own", "set for this profile"), and its section's Reset to defaults, show only when it isn't the
   default. A section of one setting named as it is (Tabs, Units, Milestones) has one heading, the section's (#398). */
const FROM = {default: "default", install: "set for this server", profile: "set for this profile", user: "your own"};
const SCOPE_TAG = {install: "for this server", profile: "for this profile", user: "just for you"};
const INSTANT = new Set(["theme", "timezone", "dateformat", "units", "choices", "choice", "month", "toggle", "profiles"]);
/* at its default: the server's, or for the time zone and date format (set from the browser at the first sign-in,
   dates.js) this browser's own */
const atDefault = st => same(st.value, st.default) || (st.kind === "timezone" && st.value === browserZone()) || (st.kind === "dateformat" && st.value === browserFormat());
const isOwn = st => st.from === "profile" || st.from === "user";   // kept here: Reset to defaults takes it off
const baseOf = pid => pid == null ? "settings/user" : `profiles/${pid}/settings`, setBase = () => baseOf(PID);

/* one setting, a setting row (#286): on the left its name, where its value comes from (unless it's the default) and
   its help; on the right its editor, and a line for what went wrong saving it. changed(item) after every edit in it; changed() when it's filled in otherwise (put). A simple
   preference on its way to the server isn't a change not saved (#407): counts() is what the bar, the sidebar's dot,
   "not saved" and the questions before leaving count; for one of those, only one held for the bar: refused by the
   server, or filled in by put(). solo: the section, when this is its only setting, with its name, which the section's
   heading says: no heading of its own, only its marks (#398), its help with the section's in the card's head (#494),
   and its control as wide as the row. */
const SET_ITEMS = {};   // key -> the setting's item drawn last: put(value) fills its editor in, unsaved (presets.js, #186)
const WIDE = new Set(["ranges"]);   // a table of many columns: under its label, the card's width (#286)
function settingNode(st, changed, mixed, solo) {
  const ro = !st.can_change;
  const msg = el("span", {class: "msg", role: "status"});
  const from = el("span", {class: "tag"});
  const unsaved = el("span", {class: "tag set-unsaved", text: "not saved"});
  const node = el("div", {class: "set set-row" + (WIDE.has(st.kind) ? " wide" : solo ? " wide set-solo" : ""), "data-key": st.key, "data-scope": st.scope});   // a setting row (#286)
  const tag = () => { from.textContent = FROM[st.from] || st.from; from.hidden = atDefault(st); };
  let ed = null;
  const item = {st, node, msg, instant: INSTANT.has(st.kind) && !ro, held: false, editor: () => ed,   // (editor: the Tabs one's show, tabLinks)
    dirty: () => !ro && !!ed && !same(ed.get(), st.value),
    counts: () => item.dirty() && (!item.instant || item.held),
    value: () => ed.get(),
    saved(value) { st.value = value; st.from = st.scope; item.held = false; tag(); mark(); },
    refuse() { item.held = true; mark(); changed(); },
    back(value, was) { st.value = value; st.from = was; tag(); mark(); changed(); }};   // put back by an Undo (#359)
  const mark = () => node.classList.toggle("set-changed", item.counts());
  const make = v => (EDITORS[st.kind] || jsonEditor)(v, () => { item.held = false; sayIn(msg, ""); mark(); changed(item); }, ro, st);
  ed = make(st.value);
  item.put = (v, held = true) => { const old = ed.node; ed = make(v); old.replaceWith(ed.node); item.held = held; mark(); changed(); };   // #186: not saved, a simple one too
  SET_ITEMS[st.key] = item;
  tag();
  node.append(el("div", {class: "set-row-lbl"}, el(solo ? "div" : "h3", {class: "sub"}, solo ? null : st.label, from, mixed && SCOPE_TAG[st.scope] ? el("span", {class: "tag", text: SCOPE_TAG[st.scope]}) : null, unsaved),
    solo ? null : helpNodes(st.help)),   // (alone in its section: its help with the section's, in the card's head, #494)
    el("div", {class: "set-row-ctl"}, ed.node, msg));
  return item;
}

/* the section's settings as the server has them now: {key: {value, from}} */
async function stored(base) {
  const d = await call(`${base}/sections`);
  return Object.fromEntries(d.sections.flatMap(sec => sec.settings).map(st => [st.key, {value: st.value, from: st.from}]));
}
/* an Undo (#263, #359) of a save, a change saved as it was made, or a Reset: each setting it changed goes back to
   what it was (the default it came from taken off again, where a profile's setting can be; otherwise the value it
   had), but only one that still holds what was written: one changed again since is left, and said to be. Its
   sections (secs) are drawn again as saved, unless one has changes not saved: those are kept, its other settings
   shown as they are now. pid: the profile it was on (PID then): another picked since keeps its page as it is, and
   a toast says what was undone in the first (#367), unless the settings are the person's own (Appearance, Dates,
   Units: the same on every profile), drawn and said as without a switch (#377). */
async function undoSave(base, secs, was, pid) {
  const now = await stored(base), back = [], since = [];
  for (const w of was) {
    if (!w.wrote || !now[w.key] || !same(now[w.key].value, w.wrote.value)) { since.push(w.label); continue; }
    const path = `${base}/${encodeURIComponent(w.key)}`;
    if ((w.from === "default" || w.from === "install") && !base.startsWith("settings/")) await call(path, "DELETE");
    else await putSet(path, w.value, now[w.key].value);
    back.push(w);
  }
  const text = [back.length ? `Undone: ${quoted(back.map(w => w.label))} ${back.length === 1 ? "is" : "are"} as before.` : "",
    since.length ? `${quoted(since)} ${since.length === 1 ? "was" : "were"} changed since, so ${since.length === 1 ? "it's" : "they're"} left as ${since.length === 1 ? "it is" : "they are"}.` : ""].join(" ").trim();
  if (PID !== pid && !secs.every(sec => sec.settings.every(st => st.scope === "user"))) { toast(`${ME.profiles.find(x => x.id === pid)?.name || "The other profile"}: ${text}`); return; }
  const card = id => document.getElementById("sec-" + id), ids = secs.map(sec => sec.id);
  const kept = ids.filter(id => card(id)?.hasAttribute("data-dirty"));
  if (!kept.length) { await load({sections: ids, text}, ids); return; }
  // changes not saved in one: kept, each setting's saved value now the one put back (so one changed back to it is
  // no longer a change); a setting not changed there shows it
  const after = await stored(base).catch(() => now);
  for (const w of back) {
    const it = SET_ITEMS[w.key];
    if (!it || !kept.some(id => card(id).contains(it.node)) || !after[w.key]) continue;
    const dirty = it.dirty();
    it.back(after[w.key].value, after[w.key].from);
    if (!dirty) it.put(after[w.key].value);
  }
  await load();   // the other sections, as they are now: these, still with changes, stay
  const clean = ids.filter(id => !card(id)?.hasAttribute("data-dirty"));
  for (const id of ids) if (!clean.includes(id)) sayIn(card(id)?.querySelector(".set-msg"), text + " Your changes not saved yet are kept.");
  if (clean.length) await load({sections: clean, text}, clean);
}

/* a setting saved, as call() does: a whole value (a list, a map) by util-app.js saveWhole, with the one it was made from
   (read), so one changed since in another tab or by someone else is refused (409, #923) rather than lost under it, and
   this page's own saves of it go on from each other (#956) */
async function putSet(path, value, read) {
  if (read === null || typeof read !== "object") return call(path, "PUT", {value});
  const r = await saveWhole(path, value, read);
  const j = await r.json().catch(() => ({}));
  if (!r.ok) throw Object.assign(new Error((typeof j.detail === "string" && j.detail) || (Array.isArray(j.detail) ? "Please check the fields." : noAnswer(r))), {status: r.status});
  return j;
}
/* “A”, “A” and “B”, “A”, “B” and “C” */
const quoted = labels => labels.map((l, i) => (i === 0 ? "" : i === labels.length - 1 ? " and " : ", ") + `“${l}”`).join("");

/* a section: its title, Reset to defaults (when something in it isn't the default), a line for what's said about it,
   and its settings. opts.note is said in that line once drawn (shown only, with opts.quiet: a toast says it). The
   card keeps its items and section (sgItems, sgSec), and sgChanged() and sgTidy() for after a save; sgWith, what else
   it was drawn with (drawnWith). A section of a tab's (#1165: Settings → Dashboard's, TAB_OF) is named by it, with a
   link to it. */
const TAB_OF = {overview: "overview", trends: "labs", health: "health", costs: "costs", meds: "medications"};   // (refill 5: Medications')
const drawnWith = () => JSON.stringify([NICK, RANGE_CFG, LAB_NAMES.length, LAB_SHOWN]);
function sectionCard(sec, opts = {}) {
  const msg = el("span", {class: "msg set-msg"}); sayIn(msg, opts.note || "", false, {say: !opts.quiet});   // said too (util.js, #209), or by a toast
  const mixed = new Set(sec.settings.map(st => st.scope)).size > 1;
  let card = null;
  const changed = it => {
    const n = items.filter(x => x.counts()).length;
    if (card) { if (n) card.setAttribute("data-dirty", n); else card.removeAttribute("data-dirty"); }
    if (n && !msg.classList.contains("bad")) sayIn(msg, "");
    if (card && it && it.instant && it.dirty()) saveNow(it, card);
  };
  const solo = sec.settings.length === 1 && sec.settings[0].label === sec.title ? sec : null;
  const items = sec.settings.map(st => settingNode(st, changed, mixed, solo));
  const reset = el("button", {class: "btn small", type: "button", text: "Reset to defaults", onclick: () => resetSection(card)});
  const tidy = () => { reset.hidden = !items.some(it => it.st.can_change && isOwn(it.st) && !atDefault(it.st)); };
  tidy();
  const tab = PID != null && TAB_OF[sec.id];
  card = el("section", {class: "card", id: "sec-" + sec.id},
    el("div", {class: "set-hd"}, el("h2", {id: `sec-${sec.id}-hd`, tabindex: -1, text: sec.title}),
      tab ? el("span", {class: "set-tab", "data-tab": tab}) : null, reset),   // (its link, or that it's hidden: tabLinks)
    helpNodes(sec.help, ...(solo ? solo.settings[0].help.split("\n") : [])),   // the card's head: one line of hint, the rest behind its ⓘ (#494)
    sec.id === "overview" ? presetsBlock(sec) : null,   // "Start from a condition" (presets.js, #186)
    ...items.map(it => it.node), msg);   // (at its foot: words changing there move nothing in it)
  holdPlace(card);
  tabLinks(card);
  return Object.assign(card, {sgItems: items, sgSec: sec, sgPid: PID, sgChanged: () => changed(), sgTidy: tidy, sgWith: drawnWith()});
}
/* (#1165) beside a Dashboard section's name, a link to its tab; its tab hidden (in the Tabs section, saved or not),
   that it is, and Show it, which shows it there, as its switch does (said there, with an Undo), focus then on the
   link. in: a card not in the page yet */
function tabLinks(within = document.getElementById("sections")) {
  const tb = SET_ITEMS.tabs, hid = tb?.node.isConnected ? tb.value().hidden : [];
  for (const s of within?.querySelectorAll(".set-hd > .set-tab") || []) {
    const t = s.dataset.tab, off = hid.includes(t);
    if (s.dataset.off === String(off)) continue;
    const had = s.contains(document.activeElement);
    s.dataset.off = off;
    s.replaceChildren(...(off ? [el("span", {class: "muted", text: "This tab is hidden"}),
        tb.st.can_change ? el("button", {class: "btn small", type: "button", text: "Show it", "aria-label": `Show it: the ${TAB_LABEL[t]} tab`, onclick: () => tb.editor().show(t)}) : null]
      : [el("a", {href: `./?profile=${PID}#${t}`}, `Open ${TAB_LABEL[t]}`, icon("arrow-right"))]).filter(Boolean));
    if (had) s.querySelector("a, button")?.focus();
  }
}
/* (#1165) an edit made in a card keeps the control used where it was on the screen: a row added or taken out above
   it, a line said, a list drawn again move the page by as much, before it's painted; the control gone (a Remove, an
   Undo), the one focus went to takes its place. A move (up or down, a drag, a menu's Move) keeps the page as it is,
   focus going with the row; a link goes where it goes. */
function holdPlace(card) {
  const mark = ev => {
    if (ev.type === "keydown" && ev.key !== "Enter") return;
    const t = ev.target.closest?.("button, input, select, summary, label");
    if (!t || t.closest("[data-act=up], [data-act=down], [data-act=grip]") || (t.matches(".menu-item") && /^Move /.test(t.textContent))) return;
    const at = t.closest(".menu")?.querySelector(".set-more-btn") || t, top = at.getBoundingClientRect().top;
    requestAnimationFrame(() => {
      const kept = at.isConnected && at.getClientRects().length, now = kept ? at : document.activeElement;
      if (!now || !card.contains(now)) return;
      const r = now.getBoundingClientRect(), d = r.top - top;
      // (gone, and focus on one in sight already, as an Undo's row put back: the page stays)
      if (Math.abs(d) >= 1 && (kept || r.bottom <= 0 || r.top >= innerHeight)) scrollBy(0, d);
    });
  };
  for (const k of ["click", "change", "keydown"]) card.addEventListener(k, mark, true);
}

/* a simple preference, saved as it's changed (#272): the latest value, one save at a time per setting, a toast
   saying it with an Undo (as a save's). The theme shows at once, this browser's own choice (your menu's) giving way
   to it. On its way it isn't counted as a change not saved (#407). Not saved (the server said no): it stays changed,
   its line says why, and the bar offers to save it. Its section drawn again meanwhile (the bar's Discard of other
   changes there): the setting drawn now is the one marked saved or refused. Each save goes with keepalive, and one
   still waiting behind another's answer as the page is left is sent then (saveLeft, #419). Another profile picked
   meanwhile (#425): it's still sent, to the profile it was made on (path), which for the person's own (Units) is the
   same for every profile; the other profile is drawn once it's answered (pick, below), and one of the first
   profile's own is said with its name. Each goes with the value it was made from (wasEvery): a whole value (a list,
   a map: Home readings, Measures ticked, Units, #1563) as putSet's does, and a single one (the theme, the time zone, a
   choice, #1749) too, so one sent after it as the page is left keeps its place (saveLeft); refused as changed since,
   in another tab or by someone else (409), it's read again and shown as it is now (the theme and dates too), said, to
   make the change on. SAVING: the saves on their way.
   Once the page is being left (SET_LEAVING, #457), one failing does nothing here: its request was sent with keepalive and still reaches the server, though its
   answer doesn't come back to the page, which saw it as refused, put the theme back and let the next one go out
   again after saveLeft's; and no save queued behind it is sent, saveLeft having sent the latest. */
const SAVING = new Set();
let SET_LEAVING = false;
const wasOf = read => read !== null && typeof read === "object" ? {was: read} : {};   // (#1563) as putSet sends it
const wasEvery = read => read === undefined ? {} : {was: read};   // (#1749) a single value's too: saveLeft's may come first
function saveNow(it, card) {
  const pid = card.sgPid, base = baseOf(pid), sec = card.sgSec, path = `${base}/${encodeURIComponent(it.st.key)}`;
  let mine = null;   // this browser's own theme, put back by the Undo
  if (it.st.kind === "theme") { try { mine = localStorage.getItem("ht-theme"); localStorage.removeItem("ht-theme"); } catch (e) {} applyTheme(it.value()); }
  if (it.st.key === "inRange") applyTheme(undefined, it.value());   // shown at once too (#1108)
  if (it.st.key === "tone") applyTheme(undefined, undefined, it.value());   // and the tone (#1316)
  if (it.st.key === "textSize") applyTheme(undefined, undefined, undefined, it.value());   // and the text size (#1688)
  it.path = path;
  const q = it.queue = (it.queue || Promise.resolve()).then(async () => {
    if (SET_LEAVING || !it.dirty()) return;
    const value = it.value(), was = [{key: it.st.key, label: it.st.label, value: it.st.value, from: it.st.from, wrote: {value}}];
    let now = it;
    const live = () => { const x = SET_ITEMS[it.st.key]; now = x && x !== it && x.node.isConnected && x.node.closest(".card")?.sgPid === pid ? x : it; card = now.node.closest(".card") || card; };
    live();
    const read = wasEvery(now.st.value);   // (#1563) drawn again since: what's stored, the one drawn now has (a save before marks it)
    it.sending = value; it.sendingRead = read;
    try { await call(path, "PUT", {value, ...read}, {keepalive: true}); }
    catch (e) {
      // (a task later: the request torn down as the page goes fails before pagehide has been heard by every listener)
      await new Promise(r => setTimeout(r));
      if (SET_LEAVING) return;
      live();
      if (e.code === "demo_read_only") {   // the demo saves nothing: put back to what's stored, never held for the bar (api() toasts)
        sayIn(now.msg, `Not saved: ${e.message}`, true); now.put(now.st.value, false);
        if (it.st.kind === "theme") { if (mine) { try { localStorage.setItem("ht-theme", mine); } catch (x) {} } applyTheme(it.st.value); }   // (this browser's own light/dark stays)
        if (it.st.key === "inRange") applyTheme(undefined, it.st.value);
        if (it.st.key === "tone") applyTheme(undefined, undefined, it.st.value);
        if (it.st.key === "textSize") applyTheme(undefined, undefined, undefined, it.st.value); return;
      }
      if (e.status === 409 && "was" in read && typeof e.detail === "string") {   // (#1563) changed since: read again, shown as it is now
        const kept = (await stored(base).catch(() => null) || {})[it.st.key];
        if (kept) { now.back(kept.value, kept.from); now.put(kept.value, false); } else now.refuse();   // (none: held, for the bar's Save)
        const shown = kept ? kept.value : now.st.value;   // (#1749) the theme, tone and dates as they are now, not as refused
        if (it.st.kind === "theme") applyTheme(shown);
        if (it.st.key === "inRange") applyTheme(undefined, shown);
        if (it.st.key === "tone") applyTheme(undefined, undefined, shown);
        if (it.st.key === "textSize") applyTheme(undefined, undefined, undefined, shown);
        if (kept && (it.st.kind === "timezone" || it.st.kind === "dateformat")) useDates(SET_ITEMS["dates.timeZone"]?.st.value, SET_ITEMS["dates.format"]?.st.value);
        sayIn(now.msg, e.message, true); return;
      }
      sayIn(now.msg, `Not saved: ${e.message}`, true); now.refuse();
      if (PID !== pid && it.st.scope !== "user") toast(`${nameOf(pid)}: “${it.st.label}” isn't saved: ${e.message}`);   // (its card isn't drawn now)
      if (it.st.kind === "theme") applyTheme(it.st.value); if (it.st.key === "inRange") applyTheme(undefined, it.st.value);
      if (it.st.key === "tone") applyTheme(undefined, undefined, it.st.value);
      if (it.st.key === "textSize") applyTheme(undefined, undefined, undefined, it.st.value); return; }
    finally { it.sending = it.sendingRead = undefined; }
    live(); now.saved(value); card.sgChanged(); card.sgTidy();
    if (it.st.kind === "timezone" || it.st.kind === "dateformat") useDates(SET_ITEMS["dates.timeZone"]?.st.value, SET_ITEMS["dates.format"]?.st.value);
    if (it.st.kind === "units") unitsShown(value);
    const other = PID !== pid && it.st.scope !== "user" ? ME.profiles.find(x => x.id === pid)?.name : "";
    const said = (other ? other + ": " : "") + `Saved “${it.st.label}”.`;
    sayIn(card.querySelector(".set-msg"), said, false, {say: false});
    const kept = await stored(base).catch(() => null);
    if (kept && kept[it.st.key]) was[0].wrote = kept[it.st.key];
    toast(said, {action: "Undo", onAction: async () => {
      await undoSave(base, [sec], was, pid);
      if (mine) { try { localStorage.setItem("ht-theme", mine); } catch (e) {} applyTheme(); }
    }});
  }).catch(() => {});
  SAVING.add(q);
  q.finally(() => SAVING.delete(q));
}

/* the page left while a simple preference waits behind the answer to its last save (#419: Units is one setting for
   its four kinds, so lb then ft/in is two saves, the second sent once the first is answered): its latest value is
   sent then, with keepalive, so it isn't lost, with the value it was made from (#1563): the one on its way, else the
   one read. One the server refused (held) is a change not saved, asked about before leaving (sidebar.js); one on its
   way already with this value isn't sent again. One sent while another is on its way may reach the server before
   it (a slow network, #1730), so it goes with the value that one was made from too (was_before): there first, it's
   saved, and that one, after it, is refused as changed since, its change being in this one. A single value (the
   theme: Dark, then Light, then the page left) likewise (#1749): with one on its way, it goes with "was" whatever it
   is; alone, a single value goes as it is. */
function saveLeft() {
  SET_LEAVING = true;
  for (const it of Object.values(SET_ITEMS)) {
    if (!it.instant || !it.path || it.held || !it.dirty() || (it.sending !== undefined && same(it.sending, it.value()))) continue;
    const on = it.sending !== undefined, first = on && "was" in it.sendingRead ? {was_before: it.sendingRead.was} : {};
    api(it.path, {method: "PUT", body: JSON.stringify({value: it.value(), ...(on ? wasEvery(it.sending) : wasOf(it.st.value)), ...first}), keepalive: true}).catch(() => {});
  }
}
addEventListener("pagehide", saveLeft);
addEventListener("pageshow", e => { if (e.persisted) SET_LEAVING = false; });   // back from the back/forward cache

/* the bar's Save (sidebar.js): every change in these sections, in turn; the first the server refuses stops it, said
   there and in the bar (msg), the ones before it saved. Done: a toast says what, with an Undo, and focus, if it was
   on the bar, goes to the first section's heading (#368), without scrolling the page up to it: what was saved stays
   in view (#376). Gives back whether all were saved. */
async function saveSections(cards, msg, had) {
  const pid = cards[0].sgPid, base = baseOf(pid), t = SHOWN, done = [], was = [], secs = [];
  for (const card of cards) for (const it of card.sgItems.filter(x => x.counts())) {
    const value = it.value(), before = {key: it.st.key, label: it.st.label, value: it.st.value, from: it.st.from};
    try { await putSet(`${base}/${encodeURIComponent(it.st.key)}`, value, it.st.value); }
    catch (e) {
      if (t !== SHOWN) {   // (the same profile shown again since: its cards are new ones, drawn again as it is now)
        toast(`${PID !== pid ? nameOf(pid) + ": " : ""}${done.length ? `Saved ${quoted(done)}. ` : ""}${quoted([it.st.label])} isn't saved: ${e.message}`);
        if (done.length && PID === pid) load();
        return false;
      }
      if (e.code === "demo_read_only") {   // (unlike saveNow, no theme/tone re-apply or "Not saved: ": this bar saves only the sections' own text and number settings, none of which is drawn at once, and the bar's own message says it) the demo saves nothing: every change of these sections put back, said in the bar
        for (const c of cards) for (const x of c.sgItems.filter(y => y.counts())) x.put(x.st.value, false);
        for (const c of cards) c.sgChanged();
        sayIn(msg, e.message, true);
        return false;
      }
      if (e.status === 409) {   // (#923) changed elsewhere since: that setting alone read again, as it is now, to make the
        // change on, the others in its section kept as changed (#957); the refusal said under the section's heading,
        // and focus there, as a save puts it, the bar staying for what's left
        const now = (await stored(base).catch(() => null) || {})[it.st.key];
        if (now) { it.back(now.value, now.from); it.put(now.value, false); }
        for (const c of cards) c.sgChanged();
        let said = card.querySelector(".set-refused");
        if (!said) { said = el("p", {class: "msg set-refused"}); card.querySelector(".set-hd").after(said); }
        sayIn(msg, "");
        sayIn(said, (done.length ? `Saved ${quoted(done)}. ` : "") + e.message, true);
        const hd = document.getElementById(`sec-${card.sgSec.id}-hd`);
        hd?.focus({preventScroll: true});
        hd?.scrollIntoView({block: "nearest"});
        return false;
      }
      // the ones before it are saved; this one and the rest stay as changed, to put right and save again
      sayIn(it.msg, e.message, true, {say: false});
      for (const c of cards) c.sgChanged();
      sayIn(msg, (done.length ? `Saved ${quoted(done)}. ` : "") + `${quoted([it.st.label])} isn't saved: ${e.message}`, true);
      it.node.scrollIntoView({block: "nearest"});
      if (done.length) load();
      return false;
    }
    it.saved(value);
    done.push(it.st.label); was.push({...before, wrote: {value}});
    if (!secs.includes(card.sgSec)) secs.push(card.sgSec);
  }
  for (const c of cards) c.sgChanged();
  if (!done.length) return true;
  const said = `Saved ${quoted(done)}.`, ids = secs.map(sec => sec.id);
  sayIn(msg, "");
  // (another profile shown since: not drawn; the same one shown again, its new cards drawn as it is now)
  if (t === SHOWN) await load({sections: ids, text: said, quiet: true}); else if (PID === pid) await load();
  // (#1165) the first saved one in sight, the page not moving: the sections stay as they are (load)
  const inSight = id => { const r = document.getElementById(`sec-${id}`)?.getBoundingClientRect(); return r && r.bottom > 0 && r.top < innerHeight; };
  if (had && t === SHOWN) document.getElementById(`sec-${ids.find(inSight) || ids[0]}-hd`)?.focus({preventScroll: true});
  // what the server keeps now (as it stored it), for the Undo to tell whether a setting was changed again since
  const kept = await stored(base).catch(() => null);
  if (kept) for (const w of was) if (kept[w.key]) w.wrote = kept[w.key];
  const theirs = PID !== pid && !secs.every(sec => sec.settings.every(st => st.scope === "user"));   // (yours: the same on every profile)
  toast((theirs ? nameOf(pid) + ": " : "") + said, {action: "Undo", onAction: () => undoSave(base, secs, was, pid)});
  return true;
}
/* the bar's Discard: these sections drawn again as saved, focus on the first one's heading; a simple preference on
   its way to the server (#407) isn't a change to discard: it stays as picked */
function discardSections(cards) {
  let first = null;
  for (const c of cards) {
    const fresh = sectionCard(c.sgSec, {note: first ? "" : "Changes discarded: back as saved."});
    for (const it of c.sgItems) if (it.dirty() && !it.counts()) { const x = fresh.sgItems.find(y => y.st === it.st); if (x) { x.put(it.value(), false); x.queue = it.queue; x.path = it.path; } }
    c.replaceWith(fresh);
    first ||= fresh;
  }
  tabLinks();
  first?.querySelector("h2").focus();
}
/* (#1357) what a reset removes: for each list or map setting whose default is empty (milestones, ranges, saved views…)
   or that names things (Lab names, Result sources), the entries of one's own that aren't in the default, as
   "Milestones (3: Diagnosis, Treatment start, …)" */
function resetRemoves(card) {
  const out = [], same = (a, b) => JSON.stringify(a) === JSON.stringify(b);
  for (const {st} of card.sgItems) {
    if (!st.can_change || !isOwn(st) || !st.default || typeof st.default !== "object" || !st.value || typeof st.value !== "object") continue;
    const list = Array.isArray(st.default);
    if (!(list ? !st.default.length : !Object.keys(st.default).length || st.kind === "names")) continue;
    const mine = list ? (Array.isArray(st.value) ? st.value.filter(v => !st.default.some(d => same(d, v))) : [])
      : Object.keys(st.value).filter(k => !same(st.value[k], st.default[k]));
    if (!mine.length) continue;
    const name = v => typeof v === "string" ? (st.choices?.[v]?.label || v) : v && typeof v === "object" ? String(v.label || v.name || v.lab || v.host || "") : "";
    const names = mine.map(name).filter(Boolean);
    out.push(`${st.label} (${mine.length}${names.length ? ": " + names.slice(0, 3).join(", ") + (names.length > 3 ? ", …" : "") : ""})`);
  }
  return out;
}
/* Reset to defaults: at once, with an Undo that puts back what each setting was (#272); asked first when the section
   has changes not saved, which it loses, or when it removes entries of one's own (#1357: Milestones' took them all
   with one click), saying which */
async function resetSection(card) {
  const sec = card.sgSec, pid = card.sgPid, base = baseOf(pid), msg = card.querySelector(".set-msg"), removes = resetRemoves(card);
  if ((card.hasAttribute("data-dirty") || removes.length) && !await ask({title: removes.length ? `Remove these ${sec.title} settings?` : `Reset the ${sec.title} settings?`,
      action: removes.length ? "Remove and reset" : "Reset to defaults", danger: true,
      message: [...removes.length ? ["Reset to defaults removes what you added here:", el("ul", {}, ...removes.map(r => el("li", {text: r})))] : [],
        card.hasAttribute("data-dirty") ? "Each of them goes back to its default, and your changes to them not saved yet are lost."
          : "Each of them goes back to its default. Undo, just after, puts them back."]})) return;
  const had = card.contains(document.activeElement) || document.activeElement?.id === "setReset";   // (or its Reset beside the h1, sidebar.js)
  const was = card.sgItems.filter(it => it.st.can_change && isOwn(it.st)).map(it => ({key: it.st.key, label: it.st.label, value: it.st.value, from: it.st.from}));
  const t = SHOWN, theirs = () => PID !== pid && !sec.settings.every(st => st.scope === "user") ? nameOf(pid) + ": " : "";
  try { await call(`${base}/reset`, "POST", {section: sec.id}); }
  catch (e) { if (t === SHOWN) sayIn(msg, e.message, true); else toast(theirs() + e.message); return; }
  const said = `${sec.title} settings are back to their defaults.`;
  if (t === SHOWN) await load({sections: [sec.id], text: said, quiet: true}, [sec.id]); else if (PID === pid) await load(null, [sec.id]);
  if (had && t === SHOWN) document.getElementById(`sec-${sec.id}-hd`)?.focus({preventScroll: true});
  const kept = await stored(base).catch(() => ({}));
  for (const w of was) w.wrote = kept[w.key];
  toast(theirs() + said, {action: "Undo", onAction: () => undoSave(base, [sec], was, pid)});
}
/* the bar's Save and Discard (settings-nav.js): the parts shown with changes, sections and About this person's */
const aboutPart = p => p.id === "about" || p.id === "targets";
async function saveParts(parts, msg, had) {
  const cards = parts.filter(p => p.sgItems), about = parts.filter(aboutPart);
  if (cards.length && !await saveSections(cards, msg, had)) return;
  if (about.length) await aboutSave(about, msg, had && !cards.length);
}
function discardParts(parts) {
  discardSections(parts.filter(p => p.sgItems));
  const about = parts.filter(aboutPart);
  if (about.length) aboutDiscard(about);
}

/* the profile's sections (or, with no profile, the person's own), drawn again: one with changes not saved stays as
   it is, unless it's one forced (force: section ids) or all are drawn afresh (another profile); note: {sections,
   text, quiet} to say in those sections. Only those this page's groups name (#1166): a profile's on its own page
   (sharing.html), yours on Settings, with any no group names (More) */
const SET_PAGE = Object.values(SG_PAGES).find(P => P.page === location.pathname.split("/").pop());
const onPage = sec => !!SET_PAGE && SET_PAGE.groups.some(g => g.rest || g.has.includes("sec-" + sec.id));
/* the Units chosen (an Undo's too): About this person and Targets in them (about.js, #408), on the profile's page, and
   from Settings' Display in another browser tab (#1166: on another page now), told on a channel of this browser's */
const UNITS_TOLD = typeof BroadcastChannel === "function" ? new BroadcastChannel("sg-units") : null;
const unitsShown = v => { if (typeof aboutUnits === "function") aboutUnits(v); else UNITS_TOLD?.postMessage(v); };
if (UNITS_TOLD) UNITS_TOLD.onmessage = e => { if (typeof aboutUnits === "function") aboutUnits(e.data); };
async function load(note, force, all = false) {
  const box = $("#sections"), t = SHOWN, pid = PID;   // (another profile shown meanwhile: its own load draws it)
  let d, merged = null;
  try {
    // #194: About this person's birth date and sex (not on this screen), from the merged settings
    [d, merged] = await Promise.all([call(pid == null ? "settings/user/sections" : `profiles/${pid}/settings/sections`),
      pid == null ? null : call(`profiles/${pid}/settings`).catch(() => null)]);
  }
  catch (e) { if (t === SHOWN) { sayIn($("#pageMsg"), e.message, true); if (all) box.replaceChildren(); } return; }   // (changes not saved stay)
  if (t !== SHOWN) return;
  sayIn($("#pageMsg"), "");
  await presetsLoad(pid, d.role);   // Start from a condition's offer, for the Overview section (presets.js, #186)
  if (t !== SHOWN) return;
  // the server's own (scope "install") are Install's (#167, #991: the sync defaults, admin-sources.js; General's to come,
  // #1000-#1004), read from settings/install: none here, even in a section of this person's or yours
  d.sections = d.sections.map(sec => ({...sec, settings: sec.settings.filter(st => st.scope !== "install")})).filter(sec => sec.settings.length);
  const every = d.sections.flatMap(sec => sec.settings);
  NICK = every.find(st => st.key === "labNicknames")?.value || {};
  if ($("#labShown")) labShownList();   // the names the lists show (#458; the profile's page's)
  { const ov = every.find(x => x.key === "ranges.overrides"); RANGE_CFG = {...rangeConfig(merged), ...(ov ? {overrides: ov.value} : {})}; }   // #44
  { const th = every.find(st => st.key === "theme"), ir = every.find(st => st.key === "inRange"), tn = every.find(st => st.key === "tone"), ts = every.find(st => st.key === "textSize");
  if (th || ir || tn || ts) applyTheme(th?.value, ir?.value, tn?.value, ts?.value); }   // #45: the saved default, here too; In-range results (#1108), the tone (#1316), the text size (#1688)
  { const u = every.find(st => st.kind === "units"); if (u) unitsShown(u.value); }   // and the Units (an Undo's too)
  { const tb = every.find(st => st.key === "tabs"); if (tb) SgNav.layout(tb.value); }   // the top bar's tabs as saved, Undo and Reset too (#398)
  document.querySelector("main.sets").dataset.role = d.role || "";   // whose settings each group's are (settings-nav.js)
  d.sections = d.sections.filter(onPage);   // (#1166) the profile's on its page, yours on Settings (the values above read from all)
  const forced = [].concat(force || []);
  const cards = d.sections.map(sec => {
    const old = document.getElementById("sec-" + sec.id), said = note && (note.sections || []).includes(sec.id) ? note.text : "";
    if (!all && old && old.parentNode === box && old.sgPid === pid && (old.hasAttribute("data-dirty") || old.sgItems?.some(x => x.dirty())) && !forced.includes(sec.id)) return old;   // (one on its way, #407)
    // (#1165) one shown as it is now (a save's, the settings it saved marked so), and drawn with the same names and
    // ranges, stays as it is: its controls, and focus in one, in place, the page not moving; what's said, said in it
    if (!all && old && old.parentNode === box && old.sgPid === pid && !old.hasAttribute("data-dirty") && same(old.sgSec, sec) && old.sgWith === drawnWith()) {
      if (said) sayIn(old.querySelector(".set-msg"), said, false, {say: !note.quiet});
      old.sgTidy();
      return old;
    }
    return sectionCard(sec, {note: said, quiet: !!(note && note.quiet)});
  });
  // (#1165) Tabs after the other sections of Dashboard (the server's order puts Costs' and Medications' after it), as the tabs' own last
  { const tb = cards.findIndex(c => c.id === "sec-tabs"), last = Math.max(...["sec-costs", "sec-meds"].map(id => cards.findIndex(c => c.id === id)));
    if (tb >= 0 && last > tb) cards.splice(last, 0, ...cards.splice(tb, 1)); }
  // (#1097) Lab name matches (lab-matches.js, its card in the page) between Names and Ranges, as its group lists it
  const lm = $("#labmatches"), at = cards.findIndex(c => c.id === "sec-names");
  if (lm && at >= 0) cards.splice(at + 1, 0, lm);
  const inPlace = !all && box.children.length === cards.length && cards.every((c, i) => box.children[i].id === c.id);
  if (inPlace) cards.forEach((c, i) => { if (box.children[i] !== c) box.children[i].replaceWith(c); });
  else box.replaceChildren(...cards);
  tabLinks();   // (as the Tabs section has them now, #1165)
  // the visit summary's measures are ticked on Sharing → Visit summary (#402, summary.js): their section stays here out
  // of sight, for Start from a condition to fill in (presets.js) and the group's bar to save
  const ticks = document.getElementById("sec-summary");
  if (ticks) ticks.hidden = true;
  // (#1335) Lab name matches names its tests as Names does: drawn again once the names changed (setShow's draws it after)
  if (!all && lm && typeof lmNamesChanged === "function") lmNamesChanged(pid);
}

/* the profile's labs: their names, suggested when adding a lab or a nickname, and their results, for the key-lab
   tiles' suggestions and preview; and whether it has claims (said beside the Costs tab) */
async function loadLabNames() {
  const t = SHOWN;
  LAB_NAMES = []; LABS = []; LAB_SHOWN = {}; HAS_CLAIMS = false;
  try {
    const r = await api(`profiles/${PID}/data`);
    if (r.status === 200) {
      const d = await r.json();
      if (t !== SHOWN) return;
      LABS = (d.labs || []).filter(s => s && typeof s.name === "string" && Array.isArray(s.pts) && s.pts.length);
      LAB_NAMES = [...new Set(LABS.map(s => s.name))].sort();
      LAB_SHOWN = d.labNames && typeof d.labNames === "object" ? d.labNames : {};   // Sanguity's names for them (#1332)
      HAS_CLAIMS = (d.costs || []).length > 0 || (d.events || []).some(e => e.k === "claim");
    }
  } catch (e) {}
  if (t !== SHOWN) return;
  $("#labNames").replaceChildren(...LAB_NAMES.map(n => el("option", {value: n})));
}

/* ---------------------------------------------------------------- start (settings-nav.js) */
/* Settings: your own settings (#1166: a profile's are its own page's), and the profile menu filled for the other
   pages -> a promise, done once they're drawn the first time, so the sidebar's first group is theirs from the start
   (Install's waits for it) */
function setStart() {
  document.addEventListener("theme:changed", () => load());   // your menu's Dark or Light mode saved the theme (nav.js, #410)
  $("#noProfiles").hidden = ME.profiles.length > 0;   // no profile yet: how to get one
  SgNav.profiles(ME.profiles);   // the top bar's picker (nav.js, #170): the address's profile, else this browser's last
  return load(null, null, true);
}
/* the profile's page (sharing.js, #1166), as a profile is shown there: its settings, then About this person (about.js,
   #267), its name and deleting it (profile-card.js, #402), its lab name matches and insurance cards, their groups
   arriving with the sections, not before (and once the saves on their way are answered, #425: what's drawn is what
   the server keeps) -> a promise, done once the sections are drawn. Till each part is drawn for it, the last
   profile's stays in sight but can't be changed or saved: inert, busy (aria-busy, dimmed as the visit summary's
   preview is while it's drawn again, once it's taken 0.3 s: app.css) and not counted by the group's bar (sidebar.js).
   sharing.js does the same with People and the Emergency card (emergency.js) */
const SHOW_PARTS = ["sections", "about", "targets", "insurance", "labmatches", "doctags", "docrules", "profileCard"];
const busyPart = (x, on) => { x.inert = on; if (on) x.setAttribute("aria-busy", "true"); else x.removeAttribute("aria-busy"); };
function setShow(p) {
  if (!setShow.wired) {
    setShow.wired = true;
    document.addEventListener("about:changed", () => load());   // the ranges' preview matches ages and sexes against it
  }
  PID = p.id;
  const t = SHOWN = {pid: p.id}, parts = SHOW_PARTS.map(id => document.getElementById(id)).filter(Boolean);
  for (const x of parts) busyPart(x, true);
  const live = (ids, done) => Promise.resolve(done).finally(() => { if (t === SHOWN) for (const x of parts) if (ids.includes(x.id)) busyPart(x, false); });
  const drawn = Promise.all([loadLabNames(), ...SAVING]).then(() => load(null, null, true));
  drawn.then(() => {
    if (t !== SHOWN) return;
    live(["about", "targets"], drawAbout(p)); live(["profileCard"], drawProfile(p)); live(["labmatches"], drawLabMatches(p)); live(["insurance"], drawInsurance(p));
    if (typeof drawDocTags === "function") live(["doctags"], drawDocTags(p));   // (#1401, doc-tags.js: the Profile page's)
    if (typeof drawDocRules === "function") live(["docrules"], drawDocRules(p));   // (#1402, doc-rules.js)
  }, () => live(SHOW_PARTS));
  return drawn.finally(() => live(["sections"]));
}
