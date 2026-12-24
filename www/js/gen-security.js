/* Sanguity · Settings → Install → Accounts and sign-in → Sign-in rules (#1001): how people sign in to this server, and for how long.
   Requiring two-factor sign-in for everyone (Accounts' before #1001, which links here), as it's switched; who may
   create profiles, as it's picked; the numbers (a sign-in's lengths and idle sign-out, the shortest passwords, a
   one-time password's days, the fresh check's minutes, sign-in's free tries) kept as typed, marked "not saved" and
   counted in the card's data-dirty until the group's bar (sidebar.js, settings-nav.js) saves them (genSecSave) or
   puts them back (genSecDiscard), as the sync defaults' are (admin-sources.js). Each is bounded by the server, never
   more lenient than Sanguity's own default; each change asks for the fresh check, in the card (admin.js fresh), and
   one that ends sign-ins says how many and asks for that count typed first (admin.js confirmed), as the Secure cookie's
   Always over plain HTTP and Never are (#1158). The environment sets none of them: each is changed here (#1158). call(),
   say(), same() and plural() are settings.js's. */
"use strict";   // $, el, setRow, ask, toast and sayIn come from util.js
let GS = null;   // the Security section as the server last gave it: {settings: [...]}, and the variables
const gsBox = () => $("#genSecReauth");
const gsId = key => "gs-" + key.split(".")[1];
const gsNums = () => GS ? GS.settings.filter(st => st.kind === "number") : [];
const gsTyped = () => gsNums().filter(st => { const i = document.getElementById(gsId(st.key)); return i && !i.disabled && i.value !== String(st.value); });

async function loadGenSecurity(note) {
  let d;
  try { d = await call("settings/install"); }
  catch (e) { sayIn($("#genSecMsg"), e.message, true); return; }
  gsDraw(d, note);
}
/* the rows, from the server's answer; typed: the numbers changed and not saved, kept as typed */
function gsDraw(d, note, typed = {}) {
  const body = $("#genSecBody"), back = body.contains(document.activeElement) ? document.activeElement.id : null;
  GS = {...d.sections.find(s => s.id === "security"), vars: d.variables, at: d.settings_at ?? GS?.at};
  const now = k => GS.settings.find(st => st.key === k).value;   // You → Sign-in and security's lengths, as they are now (account.js)
  ME.session = {days: now("security.sessionDays"), hours_without_2fa: now("security.sessionHours"), idle_minutes: now("security.idleMinutes")};
  sessLasts();
  const tag = st => st.from === "install" && !same(st.value, st.default) ? el("span", {class: "tag", text: "set for this server"}) : null;
  const rows = GS.settings.map(st => {
    const id = gsId(st.key);
    if (st.kind === "choice") {   // who may create profiles, the Secure cookie: saved as it's picked
      return setRow([el("p", {class: "set-row-name", id: id + "-lbl"}, st.label, tag(st)), el("p", {class: "hint", id: id + "-h", text: st.help})],
        el("fieldset", {class: "set-radios", "aria-labelledby": id + "-lbl", "aria-describedby": id + "-h"},
          el("div", {class: "seg wrap"}, ...Object.entries(st.choices).map(([v, l]) => el("label", {},
            el("input", {type: "radio", name: id, id: `${id}-${v}`, value: v, checked: v === st.value,
              onchange: () => gsChoose(st, v)}), l)))), {"data-key": st.key});
    }
    const row = setRow([el("label", {for: id}, st.label, tag(st), el("span", {class: "tag set-unsaved", text: "not saved"})),
      el("p", {class: "hint", id: id + "-h", text: st.help})], null, {"data-key": st.key});
    const input = el("input", {type: "number", id, step: 1, min: st.min, max: st.max, value: typed[st.key] ?? st.value, class: "set-num",
      "aria-describedby": id + "-h", oninput: () => { row.classList.toggle("set-changed", input.value !== String(st.value)); gsCount(); }});
    row.querySelector(".set-row-ctl").append(input);
    row.classList.toggle("set-changed", input.value !== String(st.value));
    return row;
  });
  // the rarer ones folded, all still here: open again if it was, or while one in it is changed and not saved
  const at = GS.settings.findIndex(st => st.key === "security.passwordMin"), was = body.querySelector(".gs-more"), rs = document.getElementById("rsIn-signin-rules");
  const more = el("details", {class: "more gs-more", id: "gs-more"}, el("summary", {text: "Advanced: password lengths, the fresh check, the cookie and wrong tries"}), ...rows.slice(at));
  more.open = !!was?.open || rows.slice(at).some(r => r.classList.contains("set-changed"));
  body.replaceChildren(...rows.slice(0, at), more);
  if (rs) more.append(rs);   // (password checks at once: restart.js rsPlace, whichever is drawn first)
  body.onkeydown = ev => { if (ev.key === "Enter" && ev.target.matches(".set-num")) { ev.preventDefault(); $("#setBar .btn.primary")?.click(); } };   // Enter: the bar's Save (#991)
  gsCount();
  if (note) sayIn($("#genSecMsg"), note, false, {say: false});
  if (back && !body.contains(document.activeElement)) document.getElementById(back)?.focus({preventScroll: true});
}
function gsCount() {
  const n = gsTyped().length, card = $("#signin-rules");
  cardDirty(card, n);
}
/* one setting to the server, with the fresh check when it's asked; one that would end sign-ins says how many and is
   made once that count is typed (admin.js confirmed) */
async function gsPut(st, value) {
  const d = await confirmed(typed => fresh(() => call(`settings/install/${encodeURIComponent(st.key)}`, "PUT", {value, confirm: typed}), gsBox(), `save “${st.label}”`));
  const why = st.key === "security.cookieSecure" ? "it wasn't confirmed." : "no sign-in was ended.";
  if (!d) throw Object.assign(new Error("Not saved: " + why), {why});
  return d;
}
async function gsChoose(st, v) {
  try {
    const d = await gsPut(st, v);
    gsDraw(d, "", gsTypedNow());
    const said = st.key === "security.profiles" ? `Saved: ${st.choices[v].toLowerCase()} may create profiles.` : `Saved “${st.label}”: ${st.choices[v]}.`;
    sayIn($("#genSecMsg"), said, false, {say: false});
    toast(said, {action: "Undo", onAction: () => gsChoose(st, st.value)});
  } catch (e) { gsDraw({sections: [GS], variables: GS.vars}, "", gsTypedNow()); if (e.superseded) return; sayIn($("#genSecMsg"), e.message, true); }
  document.getElementById(`${gsId(st.key)}-${v}`)?.focus({preventScroll: true});
}
const gsTypedNow = () => Object.fromEntries(gsTyped().map(st => [st.key, document.getElementById(gsId(st.key)).value]));
/* the group's bar: Save, each number typed in turn; the first refused says why, and the rest stay as typed */
async function genSecSave(msg, had) {
  const todo = gsTyped(), done = [];
  let last = null;
  for (const st of todo) {
    const raw = document.getElementById(gsId(st.key)).value, value = raw === "" ? null : +raw;
    try { last = await gsPut(st, value); }
    catch (e) {
      const keep = gsTypedNow();
      if (last) gsDraw(last, "", keep);
      if (!e.superseded) sayIn(msg, (done.length ? `Saved ${done.map(l => `“${l}”`).join(", ")}. ` : "") + `“${st.label}” isn't saved: ${e.why || e.message}`, true);
      return;
    }
    done.push(st.label);
  }
  if (!last) return;
  const said = `Saved ${done.map(l => `“${l}”`).join(", ")}.`;
  gsDraw(last, said);
  if (had) $("#genSecHd").focus({preventScroll: true});
  toast(said);
}
function genSecDiscard() {
  gsDraw({sections: [GS], variables: GS.vars}, "Changes discarded: back as saved.");
  $("#genSecHd").focus();
}

/* ---------------------------------------------------------------- Connected sources' switch (#1096; General → Experimental before #1153) */
/* each of its settings a switch, saved as it's switched (the fresh check, in the card), as the weekly directory update's
   is (admin-sources.js). Connected sources' (the only one
   now) shows or hides their parts of Install at once (admin.js csShown) */
async function loadGenExperimental() {
  let d;
  try { d = await call("settings/install"); }
  catch (e) { sayIn($("#genExpMsg"), e.message, true); return; }
  $("#genExpBody").replaceChildren(...d.sections.find(s => s.id === "experimental").settings.map(st => {
    const id = "gx-" + st.key.split(".")[1];
    const sw = el("input", {type: "checkbox", role: "switch", id, checked: st.value ? "" : null, "aria-labelledby": id + "-lbl", "aria-describedby": id + "-h",
      onchange: () => gxSwitch(st, sw)});
    return setRow([el("p", {class: "set-row-name", id: id + "-lbl", text: st.label}), el("p", {class: "hint", id: id + "-h", text: st.help})],
      el("label", {class: "check switch"}, sw), {"data-key": st.key});   // (named by the row's name, as a sync default's switch)
  }));
}
async function gxSwitch(st, sw) {
  const on = sw.checked;
  try {
    await fresh(() => call(`settings/install/${encodeURIComponent(st.key)}`, "PUT", {value: on}), $("#genExpReauth"), `change “${st.label}”`);
    say("#genExpMsg", on ? "Connected sources are on: Sources offers portals and health plans, and connections sync again."
      : "Connected sources are off: none of them is shown or synced, and every connection and what it brought is kept.");
    await csShown(on);
  } catch (e) { sw.checked = !on; if (e.superseded) return; say("#genExpMsg", `Not changed: ${e.why || e.message}`, true); }
  document.getElementById(sw.id)?.focus({preventScroll: true});
}

/* ---------------------------------------------------------------- requiring two-factor sign-in (Accounts' before #1001) */
async function loadRequireTf() {
  const req = $("#reqTf");   // its replies in #reqTfMsg, right under it (#323)
  req.checked = (await call("settings")).require_2fa;
  req.onchange = async () => {
    cancelReauth();
    // turning it on is asked first while some accounts have no second factor (#314): each is then refused on every
    // request until it sets one up (server/main.py, user). Turning it off isn't: it takes nothing away
    if (req.checked) {
      let list;
      try { list = await call("users"); } catch (e) { req.checked = false; say("#reqTfMsg", e.message, true); return; }
      const without = list.filter(u => !u.disabled && !u.two_factor), n = without.length;
      // without one of your own the server refuses it (main.py, change_server_settings): said at once, not asked (#318)
      if (without.some(u => u.id === ME.user.id)) {
        req.checked = false;
        say("#reqTfMsg", ["To require it for everyone, first turn on two-factor sign-in (the authenticator app) or add a passkey " +
          "for your own account, under ", el("a", {href: "#security", text: "Settings → You → Sign-in and security"}), "."], true);
        return;
      }
      if (n && !await ask({title: "Require two-factor sign-in for everyone?", danger: true, action: "Require it", message: [
          `${n === 1 ? "1 account doesn't" : `${n} accounts don't`} have a second factor yet (an authenticator app or a passkey).`,
          "An account without one can't open any records until it has one: Sanguity asks it to set one up first. " +
          "You can turn this off again at any time."]})) { req.checked = false; return; }
    }
    try {   // (#1006: the fresh check, as every server setting's change)
      await fresh(() => call("settings", "PATCH", {require_2fa: req.checked}), gsBox(),
        req.checked ? "require two-factor sign-in for everyone" : "make two-factor sign-in optional");
      say("#reqTfMsg", req.checked ? "Everyone now needs two-factor sign-in." : "Two-factor sign-in is now optional.");
    }
    catch (e) { req.checked = !req.checked; if (e.superseded) return; say("#reqTfMsg", e.message, true); }
    if (!document.activeElement || document.activeElement === document.body) req.focus({preventScroll: true});   // (the check's form gone)
  };
}
