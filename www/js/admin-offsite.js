/* Sanguity · Settings → Install → Backups → Off-site copies (#156; server/routes_offsite.py, offsite_jobs.py): each
   backup encrypted again and sent to S3-compatible storage. The card: not set up, with Set up; or running, with where
   copies go, the newest sent, what's next, the warnings, the copies there (Check, Bring back, Delete), and runs that go
   in the background while this polls how they go. "late" beside Backups in the sidebar follows it too (bkMark,
   admin-backups.js). Nothing is drawn, asked or listened for as it loads: loadOffsite() (admin.js adminStart) starts it.
   Uses settings.js's call(), say() and when(), admin.js's fresh(), admin-backups.js's hold() and bkMark(). */
"use strict";
const OFS_STAGE = {checking: "Checking the backup", sealing: "Encrypting it again", sending: "Sending",
  listing: "Listing the copies there", envelope: "Updating the key envelope", deleting: "Deleting",
  downloading: "Downloading", opening: "Opening it", restoring: "Restoring into a temporary folder"};
const ofsStage = s => OFS_STAGE[s] || "Working";
const ofsSize = n => n == null ? "unknown" : n >= 2 ** 30 ? (n / 2 ** 30).toFixed(1) + " GB" : n >= 2 ** 20 ? (n / 2 ** 20).toFixed(1) + " MB"
  : n >= 1024 ? Math.round(n / 1024) + " KB" : `${n} bytes`;
const ofsAgo = s => s < 3600 ? "less than an hour ago" : s < 2 * 86400 ? ofsN(Math.floor(s / 3600), "hour", "hours") + " ago"
  : ofsN(Math.floor(s / 86400), "day", "days") + " ago";
const ofsN = (n, one, more) => `${n} ${n === 1 ? one : more}`;
const ofsCopies = n => ofsN(n, "copy", "copies");
const OFS_SHOWN = 5;   // copies listed before Show all
let OFS = null, ofsPolling = null, ofsShowAll = false, ofsSent = null, ofsOwn = {};   // ofsOwn: run id -> what this page asked ("off", "phrase")

/* a copy's (or a backup's) time, from its name: the wall clock it was made at, as this person's dates are shown */
function ofsWhen(name) {
  const m = /(\d{4})(\d\d)(\d\d)-(\d\d)(\d\d)(\d\d)/.exec(name || "");
  return m ? fmtDT(zParse(`${m[1]}-${m[2]}-${m[3]}T${m[4]}:${m[5]}:${m[6]}`)) : name;
}
/* at most how many copies the counts keep (daily, weekly and monthly overlap), and about how much that is at the
   newest backup's size (null without one) */
function ofsEstimate(keep, bytes) {
  const n = ["daily", "weekly", "monthly"].reduce((a, k) => a + (Number(keep[k]) || 0), 0);
  return {n, size: bytes == null ? null : ofsSize(n * bytes)};
}
function ofsEstimateSaid(keep, bytes) {
  const e = ofsEstimate(keep, bytes);
  return `At most ${ofsCopies(e.n)}` + (e.size ? `; about ${e.size} at today's backup size.` : ".");
}
/* the recovery sheet, printed or downloaded (sanguity-recovery.txt): where the copies are and the phrase, never the
   storage's sign-in. place: {server, endpoint, bucket, prefix}; made: when (ms) */
function ofsSheetText(place, words, made) {
  let host = place.endpoint;
  try { host = new URL(place.endpoint).host; } catch (e) { /* weakened: an address that isn't one is written as typed */ }
  return ["Sanguity recovery sheet", `Server: ${place.server}`, `Made: ${fmtD(made)}`, `Storage: S3-compatible at ${host}`,
    `Bucket: ${place.bucket}`, `Folder: ${place.prefix}`, "Recovery phrase:",
    ...words.map((w, i) => `${String(i + 1).padStart(2)} ${w}`),
    "Keep this somewhere other than the server. With this phrase and the storage's own sign-in (not written here), every " +
    "copy can be opened on a new machine: README → Off-site copies → Recovering on a new machine.", ""].join("\n");
}

/* ---------------------------------------------------------------- the card */
async function loadOffsite() {
  try { drawOffsite(await call("offsite")); }
  catch (e) { $("#ofsBody").replaceChildren(el("p", {class: "msg bad", text: e.message})); }
}
/* what a run is, in words: "Sending the backup from …" */
function ofsWhat(run) {
  const at = ofsWhen(run.file);
  if (ofsOwn[run.id] === "off") return "Turning off";
  return {upload: run.file ? `Sending the backup from ${at}` : "Sending the newest backup", check: `Checking the copy from ${at}`,
    fetch: `Bringing back the copy from ${at}`, list: "Listing the copies", rekey: "Rewriting the key envelope",
    prune: run.file ? `Deleting the copy from ${at}` : "Deleting old copies"}[run.kind] || "Working";
}
const ofsHeld = () => !!(OFS && (OFS.status.running || OFS.paused)) || !!ofsSent;
/* a button of the card's, found again after it's drawn again by what it does (data-ofs) */
const ofsBtn = (key, text, onclick, label) => el("button", {class: "btn small", type: "button", text, "data-ofs": key,
  "aria-label": label || null, "aria-disabled": ofsHeld() ? "true" : null, onclick: () => { if (!ofsHeld()) onclick(); }});

function drawOffsite(v) {
  const was = (OFS && OFS.status.running) || ofsSent;
  ofsSent = null;
  OFS = v;
  const card = $("#offsite"), body = $("#ofsBody");
  const had = body.contains(document.activeElement) ? document.activeElement.dataset.ofs : null;
  const st = v.status, on = st.kind && st.kind !== "off";
  body.replaceChildren(...(on ? ofsRunning(v) : ofsNotSetUp(v)));
  card.dataset.state = on ? st.state : "off";
  if (typeof bkMark === "function") bkMark();   // (admin-backups.js) "late" beside Backups: its or this card's
  ofsProgress(st.running);
  if (had) body.querySelector(`[data-ofs="${CSS.escape(had)}"]`)?.focus({preventScroll: true});
  if (st.running) ofsPoll();
  else if (was) ofsFinished(st.runs.find(r => r.id === was.id), was);
}
function ofsNotSetUp(v) {
  return [
    ...(v.paused ? [ofsWarns([v.paused_said])] : []),
    el("p", {text: "Not set up. A copy of every backup somewhere other than this server protects your records from a dead disk, a fire or a " +
      "theft. Each copy is encrypted again before it leaves: the storage sees only file names (the backup's date and time), sizes and when they arrived."}),
    el("p", {class: "hint", text: "Works with S3-compatible storage: Backblaze B2, Cloudflare R2, Amazon S3, Wasabi or MinIO."}),
    el("p", {class: "hint", text: "Off-site copies hold every profile on this server."}),
    el("div", {class: "row"}, el("button", {class: "btn primary", type: "button", id: "ofsSetUp", "data-ofs": "setup", text: "Set up off-site copies",
      "aria-disabled": v.paused ? "true" : null, onclick: () => { if (!OFS.paused && typeof ofsSetup === "function") ofsSetup("setup"); }}))];
}
/* the warnings, each as the server says it, the first under the heading */
function ofsWarns(list) {
  return el("div", {class: "warn ofs-warn", id: "ofsWarn"},
    el("p", {class: "ofs-warn-h"}, icon("triangle-alert"), " ", el("b", {text: "Off-site copies need attention"})),
    ...list.map(w => el("p", {text: w})));
}
function ofsRunning(v) {
  const st = v.status, now = Date.now() / 1000, t = st.target;
  const warns = [...(v.paused ? [v.paused_said] : []), ...st.warnings];
  const out = warns.length ? [ofsWarns(warns)] : [];
  if (t) {
    out.push(el("p", {class: "ofs-where", id: "ofsWhere"}, `S3-compatible storage at ${t.host}: `, el("code", {text: `${t.bucket}/${t.prefix}/`})));
    const total = v.copies.reduce((a, c) => a + (c.size || 0), 0);
    const checked = v.copies.filter(c => c.checked).sort((a, b) => b.checked - a.checked)[0];
    out.push(el("p", {id: "ofsNewest", text: st.newest
      ? `The newest copy was sent ${ofsAgo(now - st.newest.uploaded)} (${ofsSize(st.newest.size)}). ${ofsCopies(v.copies.length)}, ${ofsSize(total)}.` +
        (checked ? ` Last checked ${ofsAgo(now - checked.checked)}: ${checked.check_ok ? "good" : "not good"}.` : "")
      : "No copy sent yet."}));
    out.push(el("p", {class: "hint", id: "ofsNext", text: (st.next_send == null ? "Next: after the next backup." : st.next_send <= now ? "Next: now."
      : `Next: ${when(st.next_send)}.`) + " " + (st.check === "off" ? "Checks are off." : st.next_check ? `Next check: ${st.next_check <= now ? "now" : when(st.next_check)}.` : "")}));
    out.push(el("p", {class: "hint", text: "Off-site copies hold every profile on this server."}));
    out.push(ofsList(v));
  }
  out.push(el("div", {class: "row ofs-acts"},
    t ? ofsBtn("send", "Send the newest now", ofsSendNow) : null,
    ofsBtn("where", "Change where", () => ofsSetup("change-where")),
    t ? ofsBtn("how", "Change how often and how long", () => ofsSetup("change-how")) : null,
    t && v.settings.escrow ? ofsBtn("phrase", "New recovery phrase", () => typeof ofsNewPhrase === "function" && ofsNewPhrase()) : null,
    ofsBtn("off", "Turn off", () => typeof ofsTurnOff === "function" && ofsTurnOff())));
  return out;
}
/* the copies at the storage, the newest first: five, then Show all */
function ofsList(v) {
  const now = Date.now() / 1000, rows = v.copies, mine = v.status.deletes === "sanguity";
  if (!rows.length) return el("p", {class: "muted", id: "ofsNone", text: "No copies at the storage yet: each one sent is listed here."});
  const shown = ofsShowAll ? rows : rows.slice(0, OFS_SHOWN);
  return el("div", {id: "ofsList"}, el("div", {class: "tbl-wrap"}, el("table", {class: "tbl ofs-list"},
    el("thead", {}, el("tr", {}, ...["Copy", "Size", "Sent", "Checked", ""].map(thOf))),
    el("tbody", {}, ...shown.map(c => {
      const at = ofsWhen(c.name);
      return el("tr", {"data-copy": c.name},
        el("td", {}, at, el("div", {class: "muted ofs-name", text: c.name})),
        el("td", {text: ofsSize(c.size)}),
        el("td", {text: ofsAgo(now - c.uploaded)}),
        el("td", {}, c.checked ? [icon(c.check_ok ? "check" : "x"), ` ${ofsAgo(now - c.checked)}, ${c.check_ok ? "good" : "not good"}`] : "not yet"),
        el("td", {class: "acts"},
          ofsBtn("check:" + c.name, "Check", () => ofsCheck(c), `Check the copy from ${at}`),
          ofsBtn("fetch:" + c.name, "Bring back", () => ofsFetch(c), `Bring back the copy from ${at}`),
          mine ? ofsBtn("delete:" + c.name, "Delete", () => ofsDelete(c), `Delete the copy from ${at}`) : null));
    })))),
    rows.length > OFS_SHOWN ? el("button", {class: "btn small", type: "button", "data-ofs": "all", text: ofsShowAll ? "Show fewer" : `Show all ${rows.length}`,
      onclick: () => { ofsShowAll = !ofsShowAll; drawOffsite(OFS); }}) : null);
}
function ofsProgress(run) {
  const box = $("#ofsProgress");
  box.hidden = !run;
  if (!run) { box.replaceChildren(); return; }
  const pct = run.total ? Math.min(100, Math.round(100 * run.done / run.total)) : null, what = ofsWhat(run);
  box.replaceChildren(el("span", {text: `${what}: ${ofsStage(run.stage)}${pct != null ? `, ${pct}%` : ""}…`}),
    el("progress", {max: 100, ...(pct != null ? {value: pct} : {}), "aria-label": what}));
}
function ofsPoll() {
  if (ofsPolling) return;
  ofsPolling = setTimeout(async () => {
    ofsPolling = null;
    try { drawOffsite(await call("offsite", "GET", undefined, background())); }   // (a poll, not use: #1063)
    catch (e) { say("#ofsMsg", e.message, true); }
  }, 800);
}
/* a run this page asked for: drawn as going at once, then polled */
function ofsStarted(id, run) {
  if (id == null) return;
  ofsSent = {id, state: "queued", ...run};
  ofsProgress(ofsSent);
  for (const b of $("#ofsBody").querySelectorAll("button[data-ofs]")) hold(b, true);
  ofsPoll();
}
/* how a run went, in the result line; focus on it when what had focus went with the card drawn again */
function ofsFinished(run, was) {
  if (!run) return;
  const at = ofsWhen(run.file), res = run.result || {}, ok = run.state === "done";
  let said = run.message || "", bad = !ok;
  if (ok && run.kind === "upload") said = `Sent ${run.file}.`;
  else if (ok && run.kind === "check") { said = `Checked the copy from ${at}: ${run.ok ? "good." : "not good. " + (run.message || "")}`.trim(); bad = !run.ok; }
  else if (ok && run.kind === "fetch") said = "Brought it back. " + run.message;
  else if (ok && run.kind === "prune" && ofsOwn[run.id] === "off") said = ofsOffSaid(res);
  else if (ok && run.kind === "prune" && run.file) said = `Deleted the copy from ${at}.`;
  else if (ok && run.kind === "rekey" && ofsOwn[run.id] === "phrase") said = "The new phrase is kept: the old one no longer opens anything here.";
  delete ofsOwn[run.id];
  say("#ofsMsg", said, bad);
  if ([null, document.body].includes(document.activeElement) || !document.activeElement?.isConnected) $("#ofsMsg").focus({preventScroll: true});
}
/* turned off with the copies deleted: how many, and what's locked there still */
function ofsOffSaid(res) {
  const n = res.deleted || 0, m = res.locked || 0;
  return (n ? `Off-site copies are off. Deleted ${ofsCopies(n)} and the key envelope.` : "Off-site copies are off.") +
    (m ? ` ${ofsCopies(m)} ${m === 1 ? "is" : "are"} locked at the storage and stay there until their lock ends.` : "");
}

/* ---------------------------------------------------------------- the card's buttons */
async function ofsRun(send, run) {
  sayIn($("#ofsMsg"), "");
  try { const r = await send(); ofsStarted(r.id, run); return r; }
  catch (e) { if (!e.superseded) say("#ofsMsg", e.why || e.message, true); return null; }
}
const ofsSendNow = () => ofsRun(() => call("offsite/send", "POST"), {kind: "upload"});
const ofsCheck = c => ofsRun(() => call("offsite/check", "POST", {name: c.name}), {kind: "check", file: c.name});
const ofsFetch = c => ofsRun(() => fresh(() => call("offsite/fetch", "POST", {name: c.name}), $("#ofsReauth"), "bring back an off-site copy"),
  {kind: "fetch", file: c.name});
async function ofsDelete(c) {
  const at = ofsWhen(c.name);
  if (!await ask({title: "Delete this off-site copy?", message: `The copy of the backup from ${at} is deleted at the storage. This can't be undone.`,
      action: "Delete copy", danger: true})) return;
  await ofsRun(() => fresh(() => call("offsite/copies/" + encodeURIComponent(c.name), "DELETE"), $("#ofsReauth"), "delete an off-site copy"),
    {kind: "prune", file: c.name});
}
