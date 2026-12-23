/* Household (#1669, household 3): today for every profile the account is on, from GET api/household (server/household.py),
   its rows Today's own (doserow.js); logs what the person says happened through each profile's own routes, never says a
   dose should be taken; reads no profile's records; plain script, one global scope. This part: a profile's part of the
   answer made into the inputs doseList draws. Household 4: the Choose profiles dialog (which profiles it lists, written
   to the person's own household.left) and the line saying which are left off. What's new's line (whats-new 4, #1670): the
   answer's news, with a link to the profile's Overview. Waiting for you's line (#1671): its look, with a link to Sources. */

// the answer drawn, zToday() at its load, the profiles whose section is closed
const HH = {answer: null, seen: null, closed: new Set(), seeded: false, choosing: false, me: null, marking: new Set(), seq: 0, away: false, toast: null};
const HH_NEW_DAY = "It's a new day: today's doses are shown again, and nothing was logged. Log a dose from the day before on its medication's page.";

const hhRole = role => role === "owner" ? "you're an owner" : role === "editor" ? "you're an editor" : role === "viewer" ? "you can view" : role;

// doseList builds every button's name and its toast from med.name: on Household those say whose the dose is
const hhMed = (p, x) => ({key: x.med, name: `${x.name} for ${p.name}`, shown: x.name});

// what the answer says was logged, in the shape Today's rows read (doserow.js: ts, phone, dose, app, amount, unit)
const hhLogged = lg => lg ? {...lg, ts: zParse(lg.t), phone: lg.id == null, dose: lg.dose || "", note: ""} : null;

// a profile's scheduled doses of the day, in the answer's order; n of of: which of the doses of one medication at one time
function hhDoses(p) {
  const total = {}, seen = {};
  for (const x of p.doses) { const k = x.med + " " + x.at; total[k] = (total[k] || 0) + 1; }
  return p.doses.map(x => {
    const k = x.med + " " + x.at;
    seen[k] = (seen[k] || 0) + 1;
    return {med: hhMed(p, x), s: {at: x.at, amount: x.amount, unit: x.unit, tz: x.tz}, d: hhLogged(x.logged), n: seen[k], of: total[k]};
  });
}

const hhAsNeeded = p => p.asneeded.map(x => ({med: hhMed(p, x), dose: {amount: x.amount, unit: x.unit},
                                              logged: (x.logged || []).map(hhLogged)}));

const hhApptWhen = a => fmtD(dayTs(a.day)) + (a.at ? " · " + mrTime(a.at) : "");
const hhFollowWhen = f => "by " + fmtD(dayTs(f.due)) + (f.passed ? " · date passed" : "");

/* (#1669) the ids of a medication's typed doses that a profile's section draws, on its rows or as Also logged today: what
   a dose logged from it says the person was shown */
const hhDrawn = (p, med) => [...p.doses.filter(x => x.med === med).map(x => x.logged), ...p.asneeded.filter(x => x.med === med).flatMap(x => x.logged || []),
  ...(p.also?.[med] || [])].filter(Boolean);
const hhSeen = (p, med) => hhDrawn(p, med).map(d => d.id).filter(id => id != null);
/* and the phone's, which have none, by their minute (doserow.js) */
const hhPhoneSeen = (p, med) => hhDrawn(p, med).filter(d => d.id == null).map(d => doseSentAt(hhLogged(d)));

/* the log dialog's send for profile pid: POSTs the dose; while one is on its way a second call sends nothing (doseSheet
   has no hold of its own), so a double submit logs one dose. done(reply) after a saved one. knew (doserow.js doseKnew): what
   the person had been shown as it opened (#1669); refused for another dose, it says so, what was typed kept, and
   Household is read again behind it; pressed again, it's logged */
function hhSender(pid, {done, knew = null}) {
  let busy = false;
  return async (out, msg) => {
    if (busy) return;
    busy = true;
    try {
      sayIn(msg, "Saving…");
      let r, j;
      try { r = await api(`profiles/${pid}/medications/doses`, {method: "POST", body: JSON.stringify(knew ? {...out, seen: knew.seen(out.t.slice(0, 10)), ...doseSentSeen(knew.phone?.(out.t.slice(0, 10)))} : out)}); j = await r.json().catch(() => ({})); }
      catch (err) { sayIn(msg, "Couldn't reach the server: " + err.message, true); return; }
      if (!r.ok) {
        sayIn(msg, typeof j.detail === "string" ? j.detail : `Couldn't save the dose (${r.status}).`, true);
        if (r.status === 409 && Array.isArray(j.unseen)) { knew?.named(j.unseen); hhLoad(); }
        return;
      }
      done(j);
    } finally { busy = false; }
  };
}

/* ---------------------------------------------------------------- a profile's section */
const hhLink = (p, hash = "") => `./?profile=${p.id}${hash}`;

/* (#1670, whats-new 4) What's new's line: the imports someone else brought since this person last said Done to What's new
   on the profile, and how many of their results are flagged (GET api/household's news: whats_new.count, counts only;
   the flags' words ranges.js flaggedCount's, #819, with a ◆'s too, as which they are isn't sent), with a link to the
   Overview's card. null when nothing is new */
function hhNews(p) {
  const n = p.news;
  if (!n || !n.imports) return null;
  const imports = `${n.imports.toLocaleString("en-US")} ${n.imports === 1 ? "import" : "imports"}`;
  const flagged = n.results_flagged ? `, with ${flaggedCount([], n.results_flagged)}` : "";
  return el("div", {class: "hh-news", id: "hh-news-" + p.id},
    el("p", {text: `What's new since you last looked: ${imports}${flagged}.`}),
    el("a", {class: "btn small", href: hhLink(p, "#overview"), text: "See What's new", "aria-label": `See What's new for ${p.name}`}));
}

/* the medications running low on the profile, in the words of the Overview's line (supply.js supplyLineSays;
   tests/test_household_page.py keeps them the same), a link to its Medications tab. null with none */
function hhLowSays(lows) {
  const days = e => e.days_left >= 1 ? `about ${e.days_left} ${e.days_left === 1 ? "day" : "days"}` : "counted to " + fmtD(dayTs(e.end));
  const said = lows.slice(0, 3).map(e => `${e.name} (${days(e)})`), more = lows.length - said.length;
  return "Running low by the count: " + (more ? `${said.join(", ")} and ${more} more` : said.length < 2 ? said.join("") : `${said.slice(0, -1).join(", ")} and ${said.at(-1)}`);
}
const hhLow = p => (p.supply || []).length ? el("p", {class: "hh-low"}, el("a", {href: hhLink(p, "#medications"), text: hhLowSays(p.supply)})) : null;

/* (#1671) Waiting for you's line: how many things wait for this person on the profile (GET api/household's look, owners'
   and editors' alone: look.total), with a link to the list on Sources. null when nothing waits */
function hhWaits(p) {
  if (!p.look) return null;
  return el("div", {class: "hh-news", id: "hh-look-" + p.id},
    el("p", {text: `${p.look.toLocaleString("en-US")} ${p.look === 1 ? "thing is" : "things are"} waiting for you.`}),
    el("a", {class: "btn small", href: `sources.html?profile=${p.id}#waiting`, text: "See what's waiting", "aria-label": `See what's waiting for you on ${possessive(p.name)} profile`}));
}

/* one profile's section: its heading (a button opening and closing it), then, in order, a link to its own page, why
   it's read-only for a viewer, today's scheduled doses and As needed ones as Today's rows, the next appointments and the
   follow-ups with a date. write: false draws the doses read-only (the browser's day isn't the answer's); open: false
   draws it closed; away: offline */
function hhSection(p, {day, away = false, write = true, open = true}) {
  const bodyId = `hh-body-${p.id}`, headId = `hh-head-${p.id}`;
  const body = el("div", {class: "hh-body", id: bodyId, hidden: open ? null : ""});
  const toggle = el("button", {class: "hh-toggle", type: "button", "aria-expanded": String(open), "aria-controls": bodyId,
    text: `${p.name} (${hhRole(p.role)})`, onclick: () => {
      const now = toggle.getAttribute("aria-expanded") !== "true";
      toggle.setAttribute("aria-expanded", String(now));
      body.hidden = !now;
      if (now) HH.closed.delete(p.id); else HH.closed.add(p.id);
    }});
  const sec = el("section", {class: "card hh-sec", id: "hh-" + p.id, "aria-labelledby": headId}, el("h2", {id: headId}, toggle), body);
  body.append(el("a", {class: "btn small", href: hhLink(p), text: `Open ${possessive(p.name)} profile`}));
  if (p.error) { body.append(el("p", {class: "hint", text: "Couldn't be read just now."})); return sec; }
  const edits = p.role === "owner" || p.role === "editor";
  if (!edits) body.append(el("p", {class: "hint", text: `You can view ${possessive(p.name)} profile only, so its owners and editors log its doses and mark its follow-ups done.`}));
  const L = doseList({pid: p.id, role: write ? p.role : "viewer", day, away, scope: () => document.getElementById("hh-" + p.id),
    open: m => el("a", {class: "cell-btn dose-med", href: hhLink(p, "#medications"), text: m.shown}),
    sheet: (m, preset) => hhSheet(p, m, preset), newDay: () => { toast(HH_NEW_DAY); hhLoad(); },
    saved: () => hhLoad(), again: () => hhLoad(), seen: key => hhSeen(p, key), seenPhone: key => hhPhoneSeen(p, key), undo: true});
  const news = [hhNews(p), hhWaits(p)].filter(Boolean);
  const low = hhLow(p), empty = !low && !p.doses.length && !p.asneeded.length && !p.appointments.length && !p.followups.length;
  if (empty) { body.append(el("p", {class: "hint", text: "Nothing scheduled today, no appointments ahead and no follow-ups with a date."}), ...news, L.msg); return sec; }
  body.append(el("h3", {text: "Today's medication doses"}), ...[low].filter(Boolean));
  const made = [...hhDoses(p).map(x => ({key: x.med.key, button: !x.d, li: L.scheduled(x.med, x.s, x.d, {n: x.n, of: x.of})})),
                ...hhAsNeeded(p).map(x => ({key: x.med.key, button: true, li: L.asNeeded(x.med, x.dose, x.logged.flatMap(d => [L.logged(d), L.takeBack(d, x.med.key + " ", x.med.name)].filter(Boolean)))}))];
  doseAlso(made, Object.fromEntries(Object.entries(p.also || {}).map(([k, ds]) => [k, ds.map(hhLogged)])));
  const rows = made.map(x => x.li);
  body.append(rows.length ? el("ul", {class: "doselist today"}, ...rows) : el("p", {class: "hint", text: "None scheduled today."}));
  if (p.doses_more > 0) body.append(el("p", {class: "hint"}, el("a", {href: hhLink(p, "#medications"), text: `and ${p.doses_more} more on Medications`})));
  body.append(el("h3", {text: "Next appointments"}));
  body.append(p.appointments.length ? el("div", {class: "hh-list"}, ...p.appointments.map(a =>
    el("a", {class: "ov-row", href: hhLink(p, "#overview")}, el("span", {text: hhApptWhen(a)}), el("b", {text: a.title}),
      el("span", {class: "hint", text: [a.who, a.where].filter(Boolean).join(" · ")})))) : el("p", {class: "hint", text: "None in the records."}));
  body.append(el("h3", {text: "Follow-ups you noted"}));
  body.append(p.followups.length ? el("div", {class: "hh-list"}, ...p.followups.map(f =>
    el("div", {class: "ov-row still", "data-fu": f.id}, el("b", {text: f.text}), el("span", {class: "hint", text: hhFollowWhen(f)}),
      f.about && f.about.title ? el("span", {class: "hint", text: `From ${f.about.title}`}) : null,
      edits ? el("button", {class: "btn small needs-server", type: "button", text: "Mark done", "aria-label": `Mark done: ${f.text}, for ${p.name}`,
        onclick: () => hhMark(p, f, L.msg)}) : null)))
    : el("p", {class: "hint", text: "None with a date in the next 14 days."}));
  body.append(...news, L.msg);
  return sec;
}

// a follow-up marked done: PATCH with done alone (no version, #1563); the answer drawn again without it, and said in a
// toast with Undo, as a dose logged is: not done again, back in its place (the latest one's only)
async function hhMark(p, f, msg) {
  const key = `${p.id}/${f.id}`;
  if (HH.marking.has(key)) return;   // a second click while the first is on its way sends nothing
  HH.marking.add(key);
  try {
    sayIn(msg, "Saving…");
    let r, j;
    try { r = await api(`profiles/${p.id}/followups/${f.id}`, {method: "PATCH", body: JSON.stringify({done: true})}); j = await r.json().catch(() => ({})); }
    catch (err) { sayIn(msg, "Couldn't reach the server: " + err.message, true); return; }
    if (!r.ok) { sayIn(msg, typeof j.detail === "string" ? j.detail : `Couldn't mark it done (${r.status}).`, true); return; }
    sayIn(msg, "");
    HH.toast?.close();
    HH.toast = toast(`Marked done: ${f.text}, for ${p.name}.`, {action: "Undo", onAction: async () => {
      const r = await api(`profiles/${p.id}/followups/${f.id}`, {method: "PATCH", body: JSON.stringify({done: false})}), j = await r.json().catch(() => ({}));
      if (!r.ok) throw new Error(typeof j.detail === "string" ? j.detail : `the server said ${r.status}`);
      await hhLoad();
      document.querySelector(`#hh-${p.id} [data-fu="${f.id}"] button`)?.focus({preventScroll: true});
      announce("Undone: it's not marked done.");
    }});
    hhLoad();
  } finally { HH.marking.delete(key); }
}

// the log form for As needed's Log a dose, in a dialog (nav.js phoneSheet's look); a second submit is held (hhSender)
function hhSheet(p, med, preset) {
  const d = el("dialog", {class: "sheet hh-dlg", "aria-labelledby": "hhDlgT"});
  const close = () => d.close();
  // (#1669) what's drawn as it opens; of another day Household shows nothing, so the server says what's logged there, once
  const today = HH.answer.day, held = hhSeen(p, med.key), sent = hhPhoneSeen(p, med.key);
  const sheet = doseSheet({med, preset, today, zones: p.doses.filter(x => x.med === med.key).map(x => x.tz), cancel: close,
    send: hhSender(p.id, {knew: doseKnew(day => day === today ? held : [], day => day === today ? sent : []), done: j => { doseSaved(p.id, j); close(); announce("Dose logged."); hhLoad(); }})});
  d.append(el("div", {class: "sheet-hd"}, el("h2", {id: "hhDlgT", text: "Log a dose"}),
      el("button", {class: "btn quiet sheet-x", type: "button", "aria-label": "Close", text: "Close", onclick: close})),
    el("p", {class: "hint", text: `${med.shown} for ${p.name}`}), sheet.form);
  d.addEventListener("close", () => d.remove());
  document.body.append(d);
  openDialog(d, {as: PHONE.matches ? "sheet" : "center"});
  sheet.first?.focus();
}

/* ---------------------------------------------------------------- Choose profiles (household 4) */
// each of the account's profiles, in /api/me's order, ticked when Household lists it (not in left)
// Choose profiles is offered with two or more profiles, or while some are left off (the page tells you to use it to add one back)
const hhChooseShown = (profiles, answer) => profiles.length >= 2 || (answer.left || []).length > 0;
const hhChoices = (profiles, left) => profiles.map(p => ({id: p.id, label: p.name, on: !left.includes(p.id)}));

// the ids to store: the profiles not ticked, in their order, so an id of a profile no longer listed is never written
const hhChooseValue = (profiles, ticked) => profiles.filter(p => !ticked.has(p.id)).map(p => p.id);

/* the dialog's send: PUTs household.left (value, was: what it read); while one is on its way a second call sends nothing.
   done(value) after a saved one; again() after a 409 (changed in another tab), once the server's words are said */
function hhLeftSender({done, again}) {
  let busy = false;
  return async (value, was, msg) => {
    if (busy) return;
    busy = true;
    try {
      sayIn(msg, "Saving…");
      let r, j;
      try { r = await saveWhole("settings/user/household.left", value, was); j = await r.json().catch(() => ({})); }
      catch (err) { sayIn(msg, "Couldn't reach the server: " + err.message, true); return; }
      if (r.status === 401) { location.replace("login.html"); return; }
      if (!r.ok) {
        sayIn(msg, typeof j.detail === "string" ? j.detail : `Couldn't save your choice (${r.status}).`, true);
        if (r.status === 409) await again();
        return;
      }
      done(value);
    } finally { busy = false; }
  };
}

// the raw household.left of the person's own settings (null when never chosen), or throws what to say
async function hhReadLeft() {
  let r, j;
  try { r = await api("settings/user"); j = await r.json().catch(() => ({})); }
  catch (err) { throw new Error("Couldn't reach the server: " + err.message); }
  if (r.status === 401) { location.replace("login.html"); throw new Error("Signed out."); }
  if (!r.ok) throw new Error(`the server said ${r.status}.`);
  const v = j["household.left"];
  return v === undefined ? null : v;
}

async function hhChoose() {
  if (HH.choosing) return;   // a second click or Enter while it's opening or open opens nothing
  HH.choosing = true;
  const page = document.getElementById("hhMsg");
  let raw;
  try { raw = await hhReadLeft(); }
  catch (err) { HH.choosing = false; sayIn(page, "Couldn't open Choose profiles: " + err.message, true); return; }
  const profiles = HH.me.profiles;
  const d = el("dialog", {class: "sheet hh-dlg hh-choose", "aria-labelledby": "hhChooseT"});
  const close = () => d.close();
  const msg = el("p", {class: "msg", role: "status"});
  const fieldset = el("fieldset");
  const draw = () => {
    fieldset.replaceChildren(el("legend", {text: "Profiles on Household"}),
      ...hhChoices(profiles, sgHouseholdLeft(raw, HH.me)).map(c => el("label", {class: "check"},
        el("input", {type: "checkbox", value: c.id, checked: c.on ? "" : null}), c.label)));
  };
  draw();
  const send = hhLeftSender({
    done: v => { close(); const n = profiles.length - v.length; announce(`Saved: Household lists ${n === 1 ? "1 profile" : n + " profiles"}.`); hhLoad(); },
    again: async () => { try { raw = await hhReadLeft(); draw(); } catch (err) { /* the server's words stay */ } }});
  const form = el("form", {class: "jform", onsubmit: ev => {
    ev.preventDefault();
    const ticked = new Set([...fieldset.querySelectorAll("input[type=checkbox]")].filter(i => i.checked).map(i => +i.value));
    send(hhChooseValue(profiles, ticked), raw, msg);
  }}, fieldset,
    el("p", {class: "hint"}, "Start on Household is under ", el("a", {href: "settings.html#sec-household", text: "Settings → You → Display"}), "."),
    msg,
    el("div", {class: "row"}, el("button", {class: "btn primary", type: "submit", text: "Save"}),
      el("button", {class: "btn", type: "button", text: "Cancel", onclick: close})));
  d.append(el("div", {class: "sheet-hd"}, el("h2", {id: "hhChooseT", text: "Choose profiles"}),
      el("button", {class: "btn quiet sheet-x", type: "button", "aria-label": "Close", text: "Close", onclick: close})),
    el("p", {class: "hint", text: "Ticked profiles are listed on Household."}), form);
  d.addEventListener("close", () => { HH.choosing = false; d.remove(); document.getElementById("hhChoose")?.focus(); });
  document.body.append(d);
  openDialog(d, {as: PHONE.matches ? "sheet" : "center"});
  fieldset.querySelector("input[type=checkbox]")?.focus();
}

/* ---------------------------------------------------------------- the page */
const HH_OFF_DAY = "This device's day isn't the one Household is drawn for, so doses are logged on each profile's own page for now. Your time zone is under Settings → You → Display.";
const HH_MOST = 30;

/* the first draw only: on a phone the 4th and later profiles' sections start closed, as HH.closed (closed ones stay
   closed across redraws, and one the person opened stays open) */
function hhSeed(profiles) {
  if (HH.seeded) return;
  HH.seeded = true;
  if (PHONE.matches) profiles.slice(3).forEach(p => HH.closed.add(p.id));
}

function hhDraw(answer) {
  const list = document.getElementById("hhList"), was = document.activeElement;
  // focus kept across the redraw: the element with the same name in the same section, else the row's medication, else the heading's button
  const sec = was && was.closest ? was.closest("#hhList > section") : null;
  const keep = sec ? {sec: sec.id, label: was.getAttribute("aria-label"), row: was.closest("[data-dose-row]")?.dataset.doseRow, href: was.getAttribute("href")} : null;
  document.getElementById("hhDay").textContent = _fmt(dayTs(answer.day), {weekday: "long", month: "long", day: "numeric"});
  const same = answer.day === zToday(), profiles = answer.profiles || [];
  const kids = [];
  if (!same) kids.push(el("p", {class: "hint hh-offday", role: "status", text: HH_OFF_DAY}));
  const left = answer.left || [];
  if (!profiles.length) kids.push(el("p", {class: "hint", text: left.length ? "Every profile you look after is left off Household: choose profiles to add one back."
    : "Household lists every profile you look after; there are none to show."}));
  if (profiles.length === 1) kids.push(el("p", {class: "hint", text: "Household lists every profile you look after; you have one."}));
  hhSeed(profiles);
  profiles.forEach(p => kids.push(hhSection(p, {day: answer.day, away: OFFLINE.on, write: same, open: !HH.closed.has(p.id)})));
  if (answer.more > 0) kids.push(el("p", {class: "hint", text: `${answer.more} more profiles aren't shown: Household lists ${HH_MOST} at most. Choose profiles to pick which.`}));
  if (profiles.length && left.length) kids.push(el("p", {class: "hint", id: "hhLeft", text: `Left off Household: ${new Intl.ListFormat("en").format(left.map(x => x.name))}.`}));
  list.replaceChildren(...kids);
  if (!keep) return;
  const s = document.getElementById(keep.sec);
  const to = s && ((keep.label && [...s.querySelectorAll("[aria-label]")].find(x => x.getAttribute("aria-label") === keep.label))
    || (keep.row != null && [...s.querySelectorAll("[data-dose-row]")].find(x => x.dataset.doseRow === keep.row)?.querySelector(".dose-med"))
    || (keep.href && [...s.querySelectorAll("a[href]")].find(x => x.getAttribute("href") === keep.href))
    || s.querySelector(".hh-toggle"));
  to?.focus({preventScroll: true});
}

// own: asked by the page on its own, not its person (util-app.js background, #1063)
async function hhLoad(own = false) {
  const msg = document.getElementById("hhMsg");
  const seq = ++HH.seq;   // loads can answer out of order: only the latest one's answer, or failure, is said or drawn
  let r, answer;
  try {
    r = await api("household", own ? background() : {});
    if (r.status === 401) { if (seq === HH.seq) location.replace("login.html"); return; }
    if (!r.ok) { if (seq === HH.seq) sayIn(msg, `Couldn't load Household (${r.status}).`, true); return; }
    answer = await r.json();
  } catch (err) { if (seq === HH.seq) sayIn(msg, "Couldn't reach the server: " + err.message, true); return; }
  if (seq !== HH.seq) return;
  sayIn(msg, "");
  // asked by the page on its own, and nothing is new: left as drawn, with what its person had open or was told there
  if (own && HH.seen === zToday() && HH.away === OFFLINE.on && JSON.stringify(answer) === JSON.stringify(HH.answer)) return;
  HH.away = OFFLINE.on;
  HH.answer = answer;
  HH.seen = zToday();
  hhDraw(answer);
  const choose = document.getElementById("hhChoose");
  if (choose) choose.hidden = !hhChooseShown(HH.me ? HH.me.profiles : [], answer);
}

async function hhStart() {
  let r;
  try { r = await api("me"); } catch (e) { return; }
  if (r.status === 401) { location.replace("login.html"); return; }
  if (!r.ok) return;
  const me = await r.json();
  await datesReady();
  if (me.user.must_change_pw) { location.replace("settings.html#password"); return; }
  if (me.user.needs_two_factor) { location.replace("settings.html#twofa"); return; }
  document.getElementById("who").textContent = me.user.username;
  { const w = plainHttpWarning(); if (w) { const b = document.getElementById("insecure"); b.textContent = w; b.hidden = false; } }
  SgNav.profiles(me.profiles);
  HH.me = me;
  const choose = document.getElementById("hhChoose");
  choose.onclick = hhChoose;
  const pick = document.getElementById("profile");
  if (pick) pick.addEventListener("change", () => { location.href = "./?profile=" + encodeURIComponent(pick.value); });
  await hhLoad();
  onShownAgain(() => HH.answer && !HH.marking.size && !document.querySelector("dialog[open]"), () => hhLoad(true));   // (#1669) not under a dialog
  setInterval(() => { if (HH.seen && zToday() !== HH.seen) hhLoad(); }, 30000);
}
document.addEventListener("DOMContentLoaded", hhStart);
