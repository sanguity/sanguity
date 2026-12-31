/* Sanguity · today's dose rows and the log form (#235, #1095), for a profile given by its id and its role (household 2,
   #1669): Mark taken, Mark taken late, Mark skipped, the ⋯ menu, what was logged and Undo, logging to that profile's
   profiles/{pid}/medications/doses. Loaded by index.html before meds.js (medlog.js todayDoses draws the Overview's and
   the Medications tab's Today through it) and by household.html (household 3). It reads no profile's records: a row
   takes a dose already matched to its scheduled time (medlog.js doseMatchDays, or the server's household.today_doses),
   and what changes is handed back (saved). It logs what the person says happened, never says a dose should be taken.
   Plain script; all files share one global scope. */
"use strict";
const DOSE_ST = [["taken", "Taken"], ["late", "Taken late"], ["skipped", "Skipped"]];
const DOSE_LABEL = Object.fromEntries(DOSE_ST);
/* (#1676) what a dose's buttons and menu items say: what they do, never the word a logged dose says ("Taken" on a button
   and "Taken · 4:15 AM" once logged read alike at a glance) */
const DOSE_DO = {taken: "Mark taken", late: "Mark taken late", skipped: "Mark skipped"};
/* "8:00 AM" in this person's language, for a wall-clock "HH:MM" (no zone: it is the line's own) */
const mrTime = t => { const [h, n] = t.split(":").map(Number); return _fmt(Date.UTC(2000, 0, 1, h, n), {hour: "numeric", minute: "2-digit", timeZone: "UTC"}); };
/* an amount as said: "2 tablets", "0.5 ml"; "" with none (server/med_reminders.said) */
const mrAmt = a => a && a.amount != null ? `${String(+a.amount)} ${a.unit || ""}`.trim() : "";
/* a typed amount: a number above 0 (a comma as the point too), null for none, or NaN */
const mrNum = v => (v = v.trim()) ? ((n => n && n.x > 0 ? n.x : NaN)(numberRead(v))) : null;   // (read as every number is, ranges.js, #874: "1,5" one and a half)
/* its amount as said: the phone's as it sent it, a typed one's "2 tablets" (mrAmt); "" with none */
const doseAmt = d => d.phone ? d.dose : mrAmt(d);
/* a dose's mark: ● taken, ◆ taken late, ○ skipped (chartkit.js ckDose, #1289) */
const doseShape = (status, x, y, attrs = {}, r = 3) => ckDose(status, x, y, {r, attrs});
const doseIcon = status => el("svg:svg", {class: "doseicon", viewBox: "0 0 12 12", width: 12, height: 12, "aria-hidden": "true"}, doseShape(status, 6, 6, {}, 3.6));
/* " London time" when a time is in another zone (tz: its schedule line's, or the one a dose was logged in) than this
   person's own; "" in theirs, or not known */
const zoneElse = tz => tz && tz !== (DATES.zone || browserZone()) ? " " + zonePlace(tz) : "";
const doseDay = d => isoDay(d.ts);
const doseHM = d => { const z = zdate(d.ts); return `${String(z.getHours()).padStart(2, "0")}:${String(z.getMinutes()).padStart(2, "0")}`; };
/* "for yesterday's 11:30 PM", "for 12:30 AM tomorrow": the other day's scheduled dose s a dose logged on day was for */
const doseFor = (s, day) => s.day < day ? `for yesterday's ${mrTime(s.at)}` : `for ${mrTime(s.at)} tomorrow`;
const DOSE_NTH = ["first", "second", "third", "fourth", "fifth", "sixth", "seventh", "eighth", "ninth", "tenth"];

/* the Overview's ⋯ beside Mark taken (#440): Mark taken late and Mark skipped in a menu (nav.js SgNav.menu, as Settings' row menus);
   offline (off), the button alone, saying why. log(status) logs it; cls: a class on what's returned (#1291: the
   Medications tab's, only on a phone) */
let doseMenus = 0;
function doseMore(what, off, log, cls = "") {
  const id = "doseMore" + (++doseMenus), live = !off["aria-disabled"];
  const btn = el("button", {class: "btn small dose-more", type: "button", "aria-label": `Mark taken late or skipped: ${what}`, "data-tip": "Mark taken late or skipped", ...off,
    ...(live ? {"aria-haspopup": "menu", "aria-expanded": "false", "aria-controls": id} : {})}, icon("ellipsis"));
  if (!live) { if (cls) btn.classList.add(cls); return btn; }
  const list = el("div", {class: "menu-list", id, role: "menu", "aria-label": `Log ${what}`}, ...DOSE_ST.slice(1).map(([s]) =>
    el("button", {class: "menu-item", role: "menuitem", type: "button", tabindex: "-1", text: DOSE_DO[s], onclick: () => log(s)})));
  return SgNav.menu({btn, list, wrap: el("span", {class: ("menu " + cls).trim()}, btn, list)}).wrap;
}

/* (#1226) a dose logged with one click on today's doses, said in a toast with Undo: a mis-tapped Skipped or Taken taken
   back where it was tapped, not in the medication's drawer. Undo removes the dose it made (pid: the profile it was
   logged for), hands the reply to saved, and gives focus back to its row in scope() (the place its rows live), its
   buttons there again; one the server can't remove says why in the toast. A toast with an action stays until it's
   used or dismissed (util.js), so each dose's replaces the one before (DOSE_TOAST): only the latest dose's Undo stays,
   never a stack of them over the list on a phone */
let DOSE_TOAST = null, DOSE_TOAST_OF = null;   // (the toast, and the id of the dose it's of)
function doseUndo(pid, id, {row, say, scope = () => null, saved = () => {}}) {
  DOSE_TOAST?.close();
  DOSE_TOAST_OF = id;
  DOSE_TOAST = toast(`Logged. ${say}.`, {action: "Undo", onAction: async () => {
    const r = await api(`profiles/${pid}/medications/doses/${id}`, {method: "DELETE"}), j = await r.json().catch(() => ({}));
    if (!r.ok) throw new Error(typeof j.detail === "string" ? j.detail : `the server said ${r.status}`);
    doseNoGone(pid);
    saved(j);
    scope()?.querySelector(`[data-dose-row="${CSS.escape(row)}"] .dose-med`)?.focus({preventScroll: true});
    announce("Undone: the dose is gone from the log.");
  }});
}

/* ---- (#1669) what a page knows when a dose is logged. A log says which of the day's typed doses of the medication the
   person was shown (seen, their ids); with another in the log the server refuses it (409: said, and unseen, the ids it
   names), so an old page can't log a dose a second time unseen. What was shown is what was drawn at the tap, or as a form
   opened; to that come only what a refusal named to them and, on the rows, what they logged here themselves. One just
   said (doseJustSaid) isn't read yet: a double tap's second press doesn't count as an answer to it.
   DOSE_AT: a row's own state, by "pid/row", kept as the list is drawn again: {pid, med, day, way: "Saving…" while it's on
   its way, said: a refusal, ids: those it named, since: when, no: why the last press there failed (no connection, a
   refusal), failed: when, of: the dose an Undo was pressed for, null for a log, whose knew and phone are the doses shown
   at the tap}. DOSE_WAIT: a medication's logs on their way, by "pid/med", one sent at a time. DOSE_OWN: by profile, the
   ids of doses logged from this page. DOSE_LINE: by profile, the latest list's line. DOSE_NOW: by profile, what the
   latest list draws: {seen, seenPhone, backs: the ids its rows' Undos would have} */
const DOSE_AT = new Map(), DOSE_WAIT = new Map(), DOSE_OWN = new Map(), DOSE_LINE = new Map(), DOSE_NOW = new Map();
const DOSE_AGAIN = "If you gave another, log it again.", DOSE_ELSE = "If you gave another, log it on its medication's page.";
const doseJustSaid = since => Math.abs(Date.now() - since) < 1000;
/* the phone's dose as a log names it, having no id: its minute. {seen_phone} of those shown, for a log's body; nothing with none */
const doseSentAt = d => Math.floor(d.ts / 6e4);
const doseSentSeen = sent => sent && sent.length ? {seen_phone: sent.slice(0, 1000)} : {};   // (as many as the server takes)
/* a dose saved for pid (reply: the server's), from a row or a form: known here, and what was refused before no longer said
   (the phone's it named, below 0, still known: the page may not read those again). began: when its press was made: a
   press that failed since stays said */
function doseSaved(pid, reply, began = Infinity) {
  if (!DOSE_OWN.has(pid)) DOSE_OWN.set(pid, new Set());
  for (const x of DOSE_AT.values()) if (x.pid === pid) for (const id of x.ids || []) if (id < 0) DOSE_OWN.get(pid).add(id);
  for (const d of reply.doses || []) DOSE_OWN.get(pid).add(d.id);
  if (reply.id != null) DOSE_OWN.get(pid).add(reply.id);
  for (const [k, x] of DOSE_AT) if (x.pid === pid && !x.way && !(x.no && x.failed >= began)) DOSE_AT.delete(k);
}
/* why each row's last press failed no longer said: another there worked */
const doseNoGone = pid => { for (const x of DOSE_AT.values()) if (x.pid === pid) delete x.no; };
/* a log form's: held(day), the ids it was opened knowing of, and phone(day), the phone's (doseSentAt); named(ids), those
   a refusal said since -> seen(day) */
function doseKnew(held, phone = () => []) {
  const said = [];   // [id, when it was named]
  return {phone, seen: day => [...new Set([...held(day), ...said.filter(([, since]) => !doseJustSaid(since)).map(([id]) => id)])],
          named: ids => { const now = Date.now(); for (const id of ids) if (!said.some(([x]) => x === id)) said.push([id, now]); }};
}
/* the day's doses that are on none of the rows drawn, named on their medication's rows (made: [{key, li, button: it logs
   one}]; also: {key: doses}): on those that log one, else on its last */
function doseAlso(made, also) {
  for (const [key, ds] of Object.entries(also)) {
    const mine = made.filter(r => r.key === key), on = mine.filter(r => r.button);
    if (ds.length) for (const r of on.length ? on : mine.slice(-1)) r.li.append(el("p", {class: "hint dose-also", text: "Also logged today: " + ds.map(d =>
      [fmtTime(d.ts) + zoneElse(d.tz), DOSE_LABEL[d.status].toLowerCase(), doseAmt(d), d.phone ? `from ${d.app}` : d.by && `by ${d.by}`].filter(Boolean).join(", ")).join("; ")}));
  }
}
/* read() when the page is shown again (back from another tab or app, or from the browser's cache), as another carer may
   have logged a dose: once per SHOWN_MS at most, while ready(), and not with a change on its way. Left open and in view,
   again every STAYS_MS, though not under an open menu or while something is typed or picked */
const SHOWN_MS = 30000, STAYS_MS = 120000;
function onShownAgain(ready, read) {
  let last = -Infinity;
  const go = () => {
    if (document.hidden || Math.abs(Date.now() - last) < SHOWN_MS || DOSE_WAIT.size || !ready() || document.querySelector("[data-sending]")) return;
    last = Date.now();
    read();
  };
  document.addEventListener("visibilitychange", go);
  globalThis.addEventListener?.("pageshow", ev => { if (ev.persisted) go(); });
  setInterval(() => { if (!document.querySelector("[aria-haspopup=menu][aria-expanded=true]") && !document.activeElement?.matches?.("input, select, textarea")) go(); }, STAYS_MS);
}

/* one list of a profile's doses for a day: its rows and its one status line (msg, last in its card).
   pid: the profile; role: the account's there ("owner" and "editor" log, a "viewer" sees what was logged); day: the
   day ("YYYY-MM-DD") the list is drawn for; away: offline (offline.js: the kept copy, read-only), the buttons staying,
   each saying why it does nothing, as Add's Log a dose does; scope(): the element the rows live in, where focus goes
   back to; open(med): the medication's name cell; sheet(med, preset): the log form, As needed's Log a dose; saved(reply):
   the server's reply to a log or an Undo ({doses}); newDay(): the list's day is over (#1206); seen(key): the ids of the
   medication's typed doses of the day this list draws (#1669; undefined: not asked), seenPhone(key): the phone's
   (doseSentAt), and again(): the doses read again and
   drawn, after a refusal for one it didn't show; undo: a typed dose's row has its own Undo (Household's, whose rows open
   no log to take one back in).
   -> {write, msg, log, quick, another, logged, takeBack, none, scheduled, asNeeded, at} */
function doseList({pid, role, day, away = false, scope = () => null, open, sheet, saved = () => {}, newDay = () => {},
                   seen = () => undefined, seenPhone = () => [], again = async () => {}, undo = false}) {
  const write = role === "owner" || role === "editor";
  const msg = el("p", {class: "hint edit-msg", role: "status"});
  DOSE_LINE.set(pid, msg);
  DOSE_NOW.set(pid, {seen, seenPhone, backs: new Set()});
  const line = () => msg.isConnected === false ? DOSE_LINE.get(pid) : msg;   // (drawn again while a dose was on its way)
  const off = away ? {"aria-disabled": "true", "data-tip": "Needs the server: you're offline"} : {};
  /* (#1669) a row's own state (DOSE_AT): drawn in it (at, as the list is drawn; button: it logs a dose), and put in the
     row there now (show), its buttons held while its dose is on its way */
  const used = new Set();   // the rows logged from this drawing of the list: not again until it's drawn anew
  const find = row => scope()?.querySelector(`[data-dose-row="${CSS.escape(row)}"]`);
  /* why the last press at a row failed is over: an Undo's once its dose is gone; a log's once the row has its dose (done:
     the answer was lost, or another person logged it), or once the medication has one that wasn't shown at the tap, nor
     logged from here: on a row with no time, or of two at one time, where the first is given the second's */
  const over = (x, row, done) => {
    const now = DOSE_NOW.get(pid), own = DOSE_OWN.get(pid);
    if (x.of != null) return !now.backs.has(x.of);
    if (done && !row.endsWith(" ")) return true;
    return !!x.knew && ((now.seen(x.med) || []).some(id => !x.knew.includes(id) && !own?.has(id)) || now.seenPhone(x.med).some(t => !x.phone.includes(t)));
  };
  const at = (row, button, done = false) => {
    const x = DOSE_AT.get(`${pid}/${row}`);
    if (x?.no && x.day === day && over(x, row, done)) delete x.no;
    return !x || x.day !== day ? [] : x.way ? [el("span", {class: "hint dose-way", text: x.way})]
      : x.no ? [doseTold(x.no)] : x.said ? [el("p", {class: "dose-told", text: `${x.said} ${button ? DOSE_AGAIN : DOSE_ELSE}`})] : [];
  };
  const doseTold = words => { const p = el("p", {class: "dose-told"}); sayIn(p, words, true, {say: false}); return p; };   // (its link to sign in again too)
  /* a press at row that failed (press: {of} an Undo's, {med, knew, phone} a log's; DOSE_AT): why, at the row and announced, unless
     the list, drawn again meanwhile, says it's over; in the list's line where the row isn't there now (another tab shown), and at the row once drawn again */
  const failed = (row, words, press) => {
    const li = find(row), k = `${pid}/${row}`;
    DOSE_AT.set(k, {...DOSE_AT.get(k), pid, day, no: words, failed: Date.now(), of: null, ...press});
    if (!li) return sayIn(line(), words, true);
    show(row);
    if (!DOSE_AT.get(k).no) return;
    li.scrollIntoView?.({block: "nearest"});
    announce(words, {error: true});
  };
  const show = row => {
    const li = find(row);
    if (!li?.querySelectorAll) return;
    for (const n of li.querySelectorAll(":scope > :is(.dose-way, .dose-told)")) n.remove();
    const bs = [...li.querySelectorAll(".dose-quick button, .dose-again")], way = DOSE_AT.get(`${pid}/${row}`)?.way;
    for (const b of bs) way ? b.setAttribute("aria-disabled", "true") : b.removeAttribute("aria-disabled");
    li.append(...at(row, bs.length > 0, !!li.classList?.contains?.("logged")));
    return bs.length > 0;   // (it logs a dose)
  };
  /* logged from the list ({row, say, med, knew}: its row's data-dose-row, what was logged, and what the person had been
     shown at the tap): sent once the medication's others on their way are answered (#1669), so that it says it knows of
     those saved here, and two at one time are two. The replies are handed to saved once all are in, focus to the row's
     medication once its buttons are gone (#275: in scope, the tab shown), and what was logged said in a toast with Undo
     (doseUndo, #1226). The status line says "Saving…"; a press that fails is said at its row (failed); a refusal for a
     dose the list didn't show is said at the row, the list read again, then announced as the row says it now, and
     nothing sent again by itself. The rows' buttons are held while on their way (show, and util.js sendingFrom) */
  const send = (body, {row, say, med, knew, sent}) => {
    const key = `${pid}/${med}`, q = DOSE_WAIT.get(key) || {n: 0, last: null, done: [], logged: [], refused: []};
    DOSE_WAIT.set(key, q);
    q.n++;
    show(row);
    const began = Date.now(), go = () => post({...body, ...doseSentSeen(sent)}, q, key, {row, say, med, knew, phone: sent, began});
    q.last = q.last ? q.last.then(go) : go();
  };
  const post = async (body, q, key, {row, say, med, knew, phone, began}) => {
    const mine = `${pid}/${row}`, was = DOSE_AT.get(mine);
    const free = x => { if (x) DOSE_AT.set(mine, {pid, med, day, ...x}); else DOSE_AT.delete(mine); show(row); };
    // this one answered: with the medication's others in too, what they saved handed on, and after a refusal the list read
    const end = () => {
      if (--q.n) return;
      DOSE_WAIT.delete(key);
      for (const x of q.logged) DOSE_AT.delete(`${pid}/${x}`);
      if (q.done.length) saved(q.done.length === 1 ? q.done[0] : {doses: q.done.flatMap(d => d.doses || [])});
      if (q.refused.length) reread(q.refused);
    };
    const no = words => { free(was?.ids?.length ? {ids: was.ids, since: was.since} : null); failed(row, words, {med, knew, phone: phone || []}); end(); };
    const sent = knew && [...new Set([...knew, ...(DOSE_OWN.get(pid) || [])])];
    const on = line();
    sayIn(on, "Saving…");
    let r, j, lost;
    try { r = await api(`profiles/${pid}/medications/doses`, {method: "POST", body: JSON.stringify({...body, seen: sent})}); j = await r.json().catch(() => ({})); }
    catch (err) { lost = noServer(); }
    // answered: "Saving…" taken out of the line it was said in, and the status line, before the list is drawn again with a new one
    if (on.textContent === "Saving…") sayIn(on, "");
    if (lost) return no(lost);
    if (r.status === 409 && Array.isArray(j.unseen)) {   // (#1669) a dose the list didn't show
      free({said: j.said, ids: [...(was?.ids || []), ...j.unseen], since: Date.now()});
      q.refused.push({row, said: j.said});
      return end();
    }
    if (r.status === 409) { free(null); end(); return newDay(); }   // (#1206) logged on a day's list after it ended
    if (!r.ok) return no(typeof j.detail === "string" ? j.detail : `Couldn't save the dose (${r.status}).`);
    doseSaved(pid, j, began);
    scope()?.querySelectorAll?.(".dose-told").forEach(n => { if (!DOSE_AT.get(`${pid}/${n.closest("[data-dose-row]").dataset.doseRow}`)?.no) n.remove(); });
    used.add(row);
    q.logged.push(row);
    q.done.push(j);
    free({way: "Logged"});   // (till the list is drawn again)
    end();
    if (!document.activeElement || document.activeElement === document.body) {
      // (#1547) on an "Any time" row now offering Log another dose, that; else the row's medication
      const r = find(row);
      (r?.querySelector(".dose-again") || r?.querySelector(".dose-med"))?.focus({preventScroll: true});
    }
    // the toast says what was logged
    if (j.id != null) {
      return doseUndo(pid, j.id, {row, say, scope, saved: back => {   // (undone while another is on its way: not handed on with it)
        q.done = q.done.map(d => ({...d, doses: (d.doses || []).filter(x => x.id !== j.id)}));
        used.delete(row);
        free(null);
        saved(back);
      }});
    }
    announce(`Logged. ${say}.`);
  };
  // after a refusal: the doses read again, then what was said put at its row as that is now (no button left: where it can be
  // logged) and announced so (as it stands, if the reading failed), and focus on the row's medication, not taken from elsewhere; a row that's gone, said in a toast
  const reread = async rows => {
    try { await again(); } catch { /* the list stays as it was */ }
    for (const {row, said} of rows) {
      if (!find(row) && scope()) toast(`${said} ${DOSE_ELSE}`);
      else announce(`${said} ${show(row) === false ? DOSE_ELSE : DOSE_AGAIN}`, {error: true});
    }
    const a = document.activeElement;
    if (!a || a === document.body || scope()?.contains?.(a)) find(rows.at(-1).row)?.querySelector(".dose-med")?.focus({preventScroll: true});
  };
  // s: the scheduled dose ({at, amount, unit}) or null; row: its row's data-dose-row, where focus goes once it's logged.
  // (#1206) the day is the tap's, its day and its time read from one instant; a tap on a day's list after that day
  // ended (the page left open past midnight) logs nothing: the list is drawn again for the new day, and the server
  // refuses one whose day isn't the list's (day) too. (#1361) Taken on a scheduled dose is at the dose's own time (a
  // carer catching up at 4:52 PM logs the 8:00 AM dose at 8:00 AM), or the tap's where that's earlier (taken ahead of
  // it); Taken late, Skipped and a dose with no time are at the tap's
  const log = (m, status, s, row, what) => {
    if (away) return;
    const at = Date.now(), now = doseHM({ts: at}), hm = status === "taken" && s && s.at < now ? s.at : now, t = `${isoDay(at)}T${hm}`;
    if (t.slice(0, 10) !== day) return newDay();
    const x = DOSE_AT.get(`${pid}/${row}`), shown = seen(m.key);
    if (x?.way || x?.said && doseJustSaid(x.since)) return;   // (#1669) this row's is on its way, or was refused just now
    if (used.has(row)) return sayIn(line(), "This dose is logged already.");
    const named = [...DOSE_AT.values()].flatMap(y => y.pid === pid && y.med === m.key && y.day === day && !doseJustSaid(y.since) ? y.ids || [] : []);
    DOSE_AT.set(`${pid}/${row}`, {pid, med: m.key, day, ids: x?.day === day ? x.ids : [], since: x?.since, way: "Saving…"});
    send({med: m.key, t, day, status, slot: s ? s.at : null, note: "", amount: s ? s.amount ?? null : null, unit: s ? s.unit || "" : ""},
      {row, say: `${DOSE_LABEL[status]}: ${what}`, med: m.key, knew: shown && [...shown, ...named], sent: shown && seenPhone(m.key)});
  };
  const btn = (st, t, m, s, row, what, cls = "") => el("button", {class: ("btn small " + cls).trim(), type: "button", text: t, "aria-label": `${t}: ${what}`, ...off, onclick: () => log(m, st, s, row, what)});
  // few (the Overview's, #440): Mark taken its one button, Mark taken late and Mark skipped under its ⋯; else all three,
  // the last two (.dose-wide) giving way to the ⋯ (.dose-narrow) on a phone (#1291, app.css). Each says what it does (#1676)
  const quick = (m, s, row, what, few = 0) => el("span", {class: "dose-quick", role: "group", "aria-label": `Log ${what}`},
    btn("taken", DOSE_DO.taken, m, s, row, what), ...(few ? [] : DOSE_ST.slice(1).map(([st]) => btn(st, DOSE_DO[st], m, s, row, what, "dose-wide"))),
    doseMore(what, off, st => log(m, st, s, row, what), few ? "" : "dose-narrow"));
  // (#1547) an "Any time" row with a dose logged today: Log another dose alone (Taken, Taken late and Skipped still
  // there read as if the tap hadn't registered, so a second tap logged a second dose; and Skipped is for one not taken),
  // Log a dose while the only ones logged were skipped
  const another = (m, row, ds) => { const t = ds.some(d => d.status !== "skipped") ? "Log another dose" : "Log a dose";
    return el("button", {class: "btn small dose-again", type: "button", text: t, "aria-label": `${t}: ${m.name}`, ...off, onclick: () => log(m, "taken", null, row, m.name)}); };
  // (#1581) one logged the evening before, for today's 00:30, says so: "✓ Taken · yesterday 11:50 PM". (#1676) A state,
  // not a button: its mark (● ◆ ○, as the charts draw it), and taken or taken late a check mark before the word
  // ("✓ Taken · 4:15 AM"; none beside Skipped, where it could read as taken; the ✓ hidden from screen readers, which
  // say "Taken · 4:15 AM"); app.css .dose-done
  const logged = (d, s = null) => el("span", {class: "dose-done"}, doseIcon(d.status),
    d.status === "skipped" ? null : el("span", {class: "dose-check", "aria-hidden": "true", text: "✓"}),
    [DOSE_LABEL[d.status], (doseDay(d) < day ? "yesterday " : "") + fmtTime(d.ts) + zoneElse(d.tz),
    doseAmt(d), s && doseFor(s, day)].filter(Boolean).join(" · ") + (d.phone ? ` · from ${d.app}` : ""));
  /* a typed dose's own Undo, beside what was logged (undo): asked first, as the log's Remove is, then gone from the log.
     A refusal is said at its row. null where there's none: a viewer's, or the phone's dose. what: its row's
     medication and time */
  const takeBack = (d, row, what) => {
    if (d.id != null) DOSE_NOW.get(pid).backs.add(d.id);
    if (!undo || !write || d.id == null) return null;
    const said = `${what}, ${DOSE_LABEL[d.status].toLowerCase()} ${fmtTime(d.ts)}${zoneElse(d.tz)}`;
    let busy = false;
    return el("button", {class: "btn small dose-undo", type: "button", text: "Undo", "aria-label": `Undo: ${said}`, ...off, onclick: async () => {
      if (away || busy) return;
      busy = true;
      try {
        if (!await ask({title: "Remove this dose from the log?", message: said + ".", action: "Remove", danger: true})) return;
        sayIn(line(), "Saving…");
        let r, j;
        try { r = await api(`profiles/${pid}/medications/doses/${d.id}`, {method: "DELETE"}); j = await r.json().catch(() => ({})); }
        catch (err) { sayIn(line(), ""); failed(row, noServer(), {of: d.id}); return; }
        sayIn(line(), "");
        if (!r.ok) { failed(row, typeof j.detail === "string" ? j.detail : `Couldn't remove the dose (${r.status}).`, {of: d.id}); return; }
        doseNoGone(pid);
        if (DOSE_TOAST_OF === d.id) DOSE_TOAST?.close();   // (its notice's Undo has nothing left to take back)
        saved(j);
        announce("Undone: the dose is gone from the log.");
      } finally { busy = false; }
    }});
  };
  const none = () => el("span", {class: "hint", text: "Nothing logged"});
  /* a scheduled dose s ({at, amount, unit, tz: its line's zone, said when it isn't this person's}) of med, d the dose logged for it or null; n: which of of at its time (two
     at one time say which, their buttons' names and what's said once logged not alike, #1095's check) */
  const scheduled = (med, s, d, {n = 1, of = 1, few = 0} = {}) => {
    const row = med.key + " " + s.at + (n > 1 ? " " + n : ""), amt = mrAmt(s), zone = zoneElse(s.tz);
    const what = `${med.name}, ${amt ? amt + " at " : ""}${mrTime(s.at)}${zone}` + (of > 1 ? `, ${DOSE_NTH[n - 1] || n} of ${of}` : "");
    return el("li", {class: "dose-today" + (d ? " logged" : ""), "data-dose-row": row},
      el("span", {class: "dose-slot"}, mrTime(s.at) + zone, ...(amt ? [el("br"), amt] : [])), open(med),
      d ? el("span", {class: "dose-got"}, logged(d)) : write ? quick(med, s, row, what, few) : none(), ...[d && takeBack(d, row, what)].filter(Boolean), ...at(row, !d && write, !!d));
  };
  /* As needed (#1095): Log a dose, its usual amount (dose: {amount, unit} or null) to start with; also: what was logged
     beside it (the elements) */
  const asNeeded = (med, dose, also = []) => {
    const amt = mrAmt(dose), row = med.key + " ";
    return el("li", {class: "dose-today" + (also.length ? " logged" : ""), "data-dose-row": row},
      el("span", {class: "dose-slot"}, "As needed", ...(amt ? [el("br"), amt] : [])), open(med),
      write || also.length ? el("span", {class: "dose-got"}, ...also, write ? el("button", {class: "btn small", type: "button", text: "Log a dose",
        "aria-label": `Log a dose: ${med.name}, as needed`, ...off, onclick: () => away || sheet(med, {amount: dose?.amount, unit: dose?.unit, asneeded: true})}) : null) : none(), ...at(row, write));
  };
  return {write, msg, log, quick, another, logged, takeBack, none, scheduled, asNeeded, at};
}

/* the log / correct form (#235): what happened (taken, taken late, skipped: radios, arrow keys moving among them), the
   date and time, the amount and unit, a note. med: the medication; d: the dose (null: a new one); preset: {status, slot,
   amount, unit, asneeded}; zones: its schedule's time zones: with one that isn't this person's, whose zone the time asked
   for is in is said; today: the day ("YYYY-MM-DD"), the latest date and a new one's; send(out, msg): a valid
   submit, out the dose as the server takes it; cancel(ev): Cancel. Drawn where the caller puts it (medlog.js doseForm:
   the medication's drawer; Household: a dialog). -> {form, msg, first: the chosen radio, to focus} */
function doseSheet({med, d = null, preset = {}, zones = [], today = zToday(), send, cancel}) {
  const uid = uidNext(), id = n => `dose-${n}-${uid}`;
  const msg = el("p", {class: "hint edit-msg", role: "status"});
  let status = d ? d.status : preset.status || "taken";
  const seg = el("div", {class: "seg wrap dose-st", role: "radiogroup", "aria-label": "What happened"});
  const set = s => { status = s; for (const b of seg.children) { b.setAttribute("aria-checked", b.dataset.st === s); b.tabIndex = b.dataset.st === s ? 0 : -1; } };
  seg.append(...DOSE_ST.map(([s, t]) => el("button", {type: "button", role: "radio", "data-st": s, text: t, onclick: () => set(s),
    onkeydown: ev => { const i = DOSE_ST.findIndex(([x]) => x === status), k = {ArrowRight: 1, ArrowDown: 1, ArrowLeft: -1, ArrowUp: -1}[ev.key];
      if (k) { ev.preventDefault(); const n = DOSE_ST[(i + k + DOSE_ST.length) % DOSE_ST.length][0]; set(n); seg.querySelector(`[data-st="${n}"]`).focus(); } }})));
  set(status);
  const now = zdate(Date.now()), hhmm = `${String(now.getHours()).padStart(2, "0")}:${String(now.getMinutes()).padStart(2, "0")}`;
  const date = el("input", {type: "date", id: id("date"), required: true, max: today}), time = el("input", {type: "time", id: id("time"), required: true});
  date.value = d ? d.t.slice(0, 10) : today; time.value = d ? d.t.slice(11, 16) : hhmm;
  const note = el("textarea", {id: id("note"), rows: 3, maxlength: 1000}); note.value = d ? d.note || "" : "";
  // how much (#1095): the scheduled time's or the usual As needed amount to start with, or the dose's own
  const amt = el("input", {type: "text", id: id("amt"), inputmode: "decimal", size: 5, maxlength: 12, autocomplete: "off"}), unit = el("input", {type: "text", id: id("unit"), size: 9, maxlength: 40, autocomplete: "off"});
  const was = d || preset;
  amt.value = was.amount != null ? String(was.amount) : ""; unit.value = was.unit || "";
  const other = d ? [] : [...new Set(zones.filter(zoneElse))].map(zonePlace), mine = zonePlace(DATES.zone || browserZone());
  const says = d ? zoneElse(d.tz) && `This time is in ${zonePlace(d.tz)}, the time zone it was logged in.`
    : other.length ? `Give the time in ${mine}, your time zone. Its schedule is in ${other.join(" and ")}.` : "";
  const row = (lbl, input) => el("div", {class: "jfield"}, el("label", {for: input.id, text: lbl}), input);
  const form = el("form", {class: "jform", novalidate: true},
    el("div", {class: "jfield"}, el("span", {class: "jlabel", text: "What happened"}), seg),
    el("div", {class: "jwhen"}, row("Date", date), row("Time", time)), says ? el("p", {class: "hint", text: says}) : null, el("div", {class: "jwhen"}, row("Amount (optional)", amt), row("Unit", unit)),
    row("Note (optional)", note),
    el("div", {class: "btns"}, el("button", {class: "btn primary needs-server", type: "submit", text: d ? "Save" : "Log dose"}),
      el("button", {class: "btn", type: "button", text: "Cancel", onclick: ev => cancel(ev)})), msg);
  form.onsubmit = ev => {
    ev.preventDefault();
    if (!/^\d{4}-\d{2}-\d{2}$/.test(date.value) || !/^\d{2}:\d{2}/.test(time.value)) { sayIn(msg, "Give the date and time.", true); (date.value ? time : date).focus(); return; }
    const n = mrNum(amt.value);
    if (Number.isNaN(n)) { sayIn(msg, "The amount isn't a number above 0.", true); amt.setAttribute("aria-invalid", "true"); amt.addEventListener("input", () => amt.removeAttribute("aria-invalid"), {once: true}); amt.focus(); return; }
    const out = {med: med.key, t: `${date.value}T${time.value.slice(0, 5)}`, status, note: note.value, slot: d ? d.slot : preset.slot || null, amount: n, unit: unit.value.trim(), asneeded: d ? !!d.asneeded : !!preset.asneeded};
    send(out, msg);
  };
  return {form, msg, first: seg.querySelector("[aria-checked=true]")};
}
