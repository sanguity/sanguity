/* Household (#1669, household 3): today for every profile the account is on, from GET api/household (server/household.py),
   its rows Today's own (doserow.js); logs what the person says happened through each profile's own routes, never says a
   dose should be taken; reads no profile's records; plain script, one global scope. This part: a profile's part of the
   answer made into the inputs doseList draws. */

// the answer drawn, zToday() at its load, the profiles whose section is closed
const HH = {answer: null, seen: null, closed: new Set(), seeded: false, marking: new Set(), seq: 0};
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
    return {med: hhMed(p, x), s: {at: x.at, amount: x.amount, unit: x.unit}, d: hhLogged(x.logged), n: seen[k], of: total[k]};
  });
}

const hhAsNeeded = p => p.asneeded.map(x => ({med: hhMed(p, x), dose: {amount: x.amount, unit: x.unit},
                                              logged: (x.logged || []).map(hhLogged)}));

const hhApptWhen = a => fmtD(dayTs(a.day)) + (a.at ? " · " + mrTime(a.at) : "");
const hhFollowWhen = f => "by " + fmtD(dayTs(f.due)) + (f.passed ? " · date passed" : "");

/* the log dialog's send for profile pid: POSTs the dose; while one is on its way a second call sends nothing (doseSheet
   has no hold of its own), so a double submit logs one dose. done(reply) after a saved one */
function hhSender(pid, {done}) {
  let busy = false;
  return async (out, msg) => {
    if (busy) return;
    busy = true;
    try {
      sayIn(msg, "Saving…");
      let r, j;
      try { r = await api(`profiles/${pid}/medications/doses`, {method: "POST", body: JSON.stringify(out)}); j = await r.json().catch(() => ({})); }
      catch (err) { sayIn(msg, "Couldn't reach the server: " + err.message, true); return; }
      if (!r.ok) { sayIn(msg, typeof j.detail === "string" ? j.detail : `Couldn't save the dose (${r.status}).`, true); return; }
      done(j);
    } finally { busy = false; }
  };
}

/* ---------------------------------------------------------------- a profile's section */
const hhLink = (p, hash = "") => `./?profile=${p.id}${hash}`;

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
    sheet: (m, preset) => hhSheet(p, m, preset), saved: () => hhLoad(), newDay: () => { toast(HH_NEW_DAY); hhLoad(); }});
  const empty = !p.doses.length && !p.asneeded.length && !p.appointments.length && !p.followups.length;
  if (empty) { body.append(el("p", {class: "hint", text: "Nothing scheduled today, no appointments ahead and no follow-ups with a date."}), L.msg); return sec; }
  body.append(el("h3", {text: "Today's medication doses"}));
  const rows = [...hhDoses(p).map(x => L.scheduled(x.med, x.s, x.d, {n: x.n, of: x.of})),
                ...hhAsNeeded(p).map(x => L.asNeeded(x.med, x.dose, x.logged.map(d => L.logged(d))))];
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
  body.append(L.msg);
  return sec;
}

// a follow-up marked done: PATCH with done alone (no version, #1563); the answer drawn again without it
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
    announce("Marked done: " + f.text + ".");
    hhLoad();
  } finally { HH.marking.delete(key); }
}

// the log form for As needed's Log a dose, in a dialog (nav.js phoneSheet's look); a second submit is held (hhSender)
function hhSheet(p, med, preset) {
  const d = el("dialog", {class: "sheet hh-dlg", "aria-labelledby": "hhDlgT"});
  const close = () => d.close();
  const sheet = doseSheet({med, preset, today: HH.answer.day, cancel: close,
    send: hhSender(p.id, {done: () => { close(); announce("Dose logged."); hhLoad(); }})});
  d.append(el("div", {class: "sheet-hd"}, el("h2", {id: "hhDlgT", text: "Log a dose"}),
      el("button", {class: "btn quiet sheet-x", type: "button", "aria-label": "Close", text: "Close", onclick: close})),
    el("p", {class: "hint", text: `${med.shown} for ${p.name}`}), sheet.form);
  d.addEventListener("close", () => d.remove());
  document.body.append(d);
  openDialog(d, {as: PHONE.matches ? "sheet" : "center"});
  sheet.first?.focus();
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
  if (!profiles.length) kids.push(el("p", {class: "hint", text: "Household lists every profile you look after; there are none to show."}));
  if (profiles.length === 1) kids.push(el("p", {class: "hint", text: "Household lists every profile you look after; you have one."}));
  hhSeed(profiles);
  profiles.forEach(p => kids.push(hhSection(p, {day: answer.day, away: OFFLINE.on, write: same, open: !HH.closed.has(p.id)})));
  if (answer.more > 0) kids.push(el("p", {class: "hint", text: `${answer.more} more profiles aren't shown: Household lists ${HH_MOST} at most.`}));
  list.replaceChildren(...kids);
  if (!keep) return;
  const s = document.getElementById(keep.sec);
  const to = s && ((keep.label && [...s.querySelectorAll("[aria-label]")].find(x => x.getAttribute("aria-label") === keep.label))
    || (keep.row != null && [...s.querySelectorAll("[data-dose-row]")].find(x => x.dataset.doseRow === keep.row)?.querySelector(".dose-med"))
    || (keep.href && [...s.querySelectorAll("a[href]")].find(x => x.getAttribute("href") === keep.href))
    || s.querySelector(".hh-toggle"));
  to?.focus({preventScroll: true});
}

async function hhLoad() {
  const msg = document.getElementById("hhMsg");
  const seq = ++HH.seq;   // loads can answer out of order: only the latest one's answer, or failure, is said or drawn
  let r, answer;
  try {
    r = await api("household");
    if (r.status === 401) { if (seq === HH.seq) location.replace("login.html"); return; }
    if (!r.ok) { if (seq === HH.seq) sayIn(msg, `Couldn't load Household (${r.status}).`, true); return; }
    answer = await r.json();
  } catch (err) { if (seq === HH.seq) sayIn(msg, "Couldn't reach the server: " + err.message, true); return; }
  if (seq !== HH.seq) return;
  sayIn(msg, "");
  HH.answer = answer;
  HH.seen = zToday();
  hhDraw(answer);
}

async function hhStart() {
  document.getElementById("logout").onclick = logOut;   // asks first about what isn't saved (util.js)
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
  const pick = document.getElementById("profile");
  if (pick) pick.addEventListener("change", () => { location.href = "./?profile=" + encodeURIComponent(pick.value); });
  await hhLoad();
  setInterval(() => { if (HH.seen && zToday() !== HH.seen) hhLoad(); }, 30000);
}
document.addEventListener("DOMContentLoaded", hhStart);
