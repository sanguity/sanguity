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
   storage's sign-in. place: {kind, server, endpoint, region, bucket, prefix, addressing, user}; made: when (ms) */
function ofsSheetText(place, words, made) {
  const where = place.kind === "webdav"
    ? ["Storage: WebDAV", `Folder URL: ${place.endpoint}`, `Folder: ${place.prefix}`, `User: ${place.user || ""}`]
    : ["Storage: S3-compatible", `Address: ${place.endpoint}`, `Region: ${place.region || "us-east-1"}`,
       `Bucket: ${place.bucket}`, `Folder: ${place.prefix}`, `Addressing: ${place.addressing || "path"}`];
  return ["Sanguity recovery sheet", `Server: ${place.server}`, `Made: ${fmtD(made)}`, ...where, "Recovery phrase:",
    ...words.map((w, i) => `${String(i + 1).padStart(2)} ${w}`),
    "Keep this somewhere other than the server. With this phrase and the storage's own sign-in (not written here), every " +
    "copy can be opened on a new machine. Install Sanguity there (https://github.com/sanguity/sanguity), don't create an account, then run:",
    "  docker compose run --rm setup python3 -I /app/docker/setup.py recover-offsite",
    "It asks for what this sheet says. README → Off-site copies → Recovering on a new machine has the rest, and the command " +
    "for TrueNAS, Unraid and CasaOS.", ""].join("\n");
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
  if (ofsOwn[run.id] === "envelopes" && run.kind === "prune") return "Deleting the key envelopes";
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
  else if (was) ofsFinished((v.runs || []).find(r => r.id === was.id), was);
}
function ofsNotSetUp(v) {
  return [
    ...(v.paused ? [ofsWarns([v.paused_said])] : []),
    ...(v.earlier || v.envelopes_earlier ? [ofsEarlier(v)] : []),
    el("p", {text: "Not set up. A copy of every backup somewhere other than this server protects your records from a dead disk, a fire or a " +
      "theft. Each copy is encrypted again before it leaves: the storage sees only file names (the backup's date and time), sizes and when they arrived."}),
    el("p", {class: "hint", text: "Works with S3-compatible storage (Backblaze B2, Cloudflare R2, Amazon S3, Wasabi or MinIO), or a WebDAV folder (Nextcloud, ownCloud, a NAS)."}),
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
/* where copies are, in words: the storage's address, then its bucket and folder (or the WebDAV folder) */
function ofsPlaceName(s) {
  let host = s.endpoint || "";
  try { host = new URL(s.endpoint).host; } catch { /* (shown as typed) */ }
  return s.kind === "webdav" ? `${host}${s.prefix ? "/" + s.prefix : ""}` : `${host}, ${s.bucket ? s.bucket + "/" : ""}${s.prefix || ""}`;
}
/* copies sent earlier to a place no longer in use: Sanguity deletes only where it sends, so they stay until deleted there */
const ofsEarlier = v => {
  const k = v.envelopes_earlier || 0, n = v.earlier || 0, one = k === 1;
  const keys = !k ? "" : n ? `${one ? "A key envelope Sanguity wrote is" : k + " key envelopes Sanguity wrote are"} there too, and ${one ? "it stays" : "they stay"} until deleted. `
    : `${one ? "A key envelope Sanguity wrote is" : k + " key envelopes Sanguity wrote are"} still at a storage copies no longer go to, and ${one ? "it stays" : "they stay"} until deleted there. `;
  return el("p", {class: "hint", id: "ofsEarlier", text: (n ? `${ofsCopies(n)} sent earlier ${n === 1 ? "is" : "are"} still at the storage ${n === 1 ? "it was" : "they were"} sent to. ` : "") + keys +
    "Sanguity no longer looks there, so this doesn't change: delete them at that storage."});
};
function ofsRunning(v) {
  const st = v.status, now = Date.now() / 1000, t = st.target;
  const warns = [...(v.paused ? [v.paused_said] : []), ...st.warnings];
  const out = warns.length ? [ofsWarns(warns)] : [];
  if (t) {
    out.push(el("p", {class: "ofs-where", id: "ofsWhere"}, st.kind === "webdav"
      ? [`WebDAV at ${t.host}: `, el("code", {text: t.path || `${t.prefix}/`})]
      : [`S3-compatible storage at ${t.host}: `, el("code", {text: `${t.bucket}/${t.prefix}/`})]));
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
  if (v.earlier || v.envelopes_earlier) out.push(ofsEarlier(v));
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
  else if (ok && run.kind === "prune" && ofsOwn[run.id] === "envelopes") said = ofsPhraseOffSaid(res);
  else if (ok && run.kind === "prune" && run.file) said = `Deleted the copy from ${at}.`;
  else if (ok && run.kind === "rekey" && ofsOwn[run.id] === "phrase") {
    const left = (res.retired || []).length;
    said = (res.envelope ? "The new phrase is kept, and the key envelope at the storage is written under it." : "The new phrase is kept.") +
      (left ? ` ${left === 1 ? "A key envelope" : left + " key envelopes"} under the old phrase stay${left === 1 ? "s" : ""} at the storage until deleted, and the old phrase still opens ${left === 1 ? "it" : "them"}.` : "");
  }
  else if (!ok && run.kind === "rekey" && ofsOwn[run.id] === "phrase") said = "The new phrase wasn't kept: this server still keeps the one before. " + said;
  delete ofsOwn[run.id];
  say("#ofsMsg", said, bad);
  if ([null, document.body].includes(document.activeElement) || !document.activeElement?.isConnected) $("#ofsMsg").focus({preventScroll: true});
}
/* the phrase turned off: the key envelopes deleted from the storage first, any still there named */
function ofsPhraseOffSaid(res) {
  const e = res.envelopes || 0, k = (res.retired || []).length;
  return "Saved. The recovery phrase is forgotten." + (e ? ` Deleted ${e === 1 ? "the key envelope" : e + " key envelopes"} from the storage.` : "") +
    (k ? ` ${k === 1 ? "A key envelope is" : k + " key envelopes are"} still at the storage (locked, or the storage deletes old copies itself), and the old phrase still opens ${k === 1 ? "it" : "them"} until ${k === 1 ? "it's" : "they're"} deleted.` : "") +
    " Anyone who has both an envelope and the words can read the key: if that may be so, rotate the key (README, Rotate the key).";
}
/* turned off with the copies deleted: how many, and what's locked there still */
function ofsOffSaid(res) {
  const n = res.deleted || 0, m = res.locked || 0, e = res.envelopes || 0, k = res.envelopes_left || 0;
  const gone = [n ? ofsCopies(n) : null, e ? (e === 1 ? "the key envelope" : `${e} key envelopes`) : null].filter(Boolean).join(" and ");
  const until = m ? "until then" : k === 1 ? "until its lock ends" : "until their lock ends";
  return "Off-site copies are off." + (gone ? ` Deleted ${gone}.` : "") +
    (m ? ` ${ofsCopies(m)} ${m === 1 ? "is locked at the storage and stays there until its lock ends." : "are locked at the storage and stay there until their lock ends."}` : "") +
    (k ? ` ${k === 1 ? "A key envelope is locked there" : `${k} key envelopes are locked there`}${m ? " too" : ""}, and still ${k === 1 ? "opens" : "open"} with the recovery phrase ${until}.` : "");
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

/* ---------------------------------------------------------------- setting up: the dialog */
/* Set up (where, the recovery phrase, how often and how long), Change where (where and the phrase's step), Change how
   often and how long (that step alone) and a new recovery phrase (the phrase's step alone): a side panel (a sheet on a
   phone), each step a fieldset. Nothing typed, nor a phrase shown and not confirmed, is lost without asking first
   (Cancel, the close button, Escape, a sheet swiped down). The phrase's words live in this dialog alone: never in a
   URL or the browser's storage, and dropped once it's confirmed or the dialog closes. */
const ofsDirty = st => !!st.typed || !!(st.phrase && !st.confirmed);
const OFS_PLACE = ["endpoint", "region", "bucket", "prefix", "user"], OFS_COUNTS = ["keep_daily", "keep_weekly", "keep_monthly", "lock_days", "limit_kbps"];
/* the fields as the server names them (routes_offsite.py): the sign-in only when typed (else the kept one is used,
   where it was kept for); a count left empty is 0 */
function ofsBody(f) {
  const kind = f.kind === "webdav" ? "webdav" : "s3";
  const b = {kind};
  for (const k of OFS_PLACE) if (f[k] != null) b[k] = String(f[k]).trim();
  if (kind === "s3") {
    if (f.addressing != null) b.addressing = f.addressing;
    const id = String(f.access_key_id ?? "").trim(), secret = String(f.secret ?? "").trim();
    if (id || secret) Object.assign(b, {access_key_id: id, secret});
  } else {
    b.bucket = "";
    b.region = "";
    const password = String(f.password ?? "");
    if (password) b.password = password;
  }
  for (const k of ["escrow", "key_file_kept"]) if (f[k] != null) b[k] = !!f[k];
  for (const k of ["send", "deletes", "check"]) if (f[k] != null) b[k] = f[k];
  for (const k of OFS_COUNTS) if (f[k] != null) b[k] = String(f[k]).trim() === "" ? 0 : Number(f[k]);
  return b;
}
/* the field a refusal is about (the server's sentences: settings.py's, offsite_s3.py's, offsite_webdav.py's, offsite.py's), or null */
const OFS_FIELD = [[/^The off-site address|^An S3 address|^The WebDAV address|isn't on the local network|couldn't be reached|folder or copy wasn't found|couldn't create or write|upload size limit|server refused a WebDAV/, "endpoint"],
  [/^The off-site region|in another region/, "region"],
  [/^The off-site bucket|^An S3 bucket|bucket with a dot|no bucket of that name/, "bucket"],
  [/^The off-site folder within it|^That isn't a valid file name or folder for WebDAV/, "prefix"],
  [/^The off-site user name/, "user"],
  [/^The WebDAV server refused the user name or password|^The password must be|^Type the password again/, "password"],
  [/^The WebDAV user name and password/, "user"],
  [/doesn't know that access key|^An access key id and a secret key|access key and secret key aren't set/, "access_key_id"],
  [/refused the secret key|^Type the secret key again/, "secret"],
  [/^Off-site daily copies/, "keep_daily"], [/^Off-site weekly copies/, "keep_weekly"], [/^Off-site monthly copies/, "keep_monthly"],
  [/^Days each off-site copy is locked|^WebDAV doesn't support object lock/, "lock_days"], [/^Off-site upload speed limit/, "limit_kbps"]];
const ofsFieldOf = (said, st) => {
  if (/^The WebDAV user name and password/.test(said || "") && st?.inputs?.user?.value?.trim()) return "password";
  return (OFS_FIELD.find(([re]) => re.test(said || "")) || [])[1] || null;
};

const OFS_STEPS = {setup: ["where", "phrase", "how"], "change-where": ["where", "phrase"], "change-how": ["how"], phrase: ["phrase"]};
const OFS_LEGEND = {where: "Where", phrase: "Getting your records back if this server is lost", how: "How often and how long"};
let OFS_DLG = null;   // the dialog's state while it's open

/* a field: its label, hint and the line its error goes in, both named by aria-describedby */
function ofsField(st, name, label, input, hint) {
  const hid = hint ? "ofsH-" + name : null;
  Object.assign(input, {id: "ofsF-" + name, name});
  if (hid) input.setAttribute("aria-describedby", hid);
  st.inputs[name] = input;
  return el("div", {class: "ofs-field"}, el("label", {for: input.id, text: label}), hint ? el("p", {class: "hint", id: hid}, hint) : null,
    input, el("p", {class: "ofs-err", id: "ofsE-" + name, hidden: true}));
}
const ofsText = (value, more = {}) => el("input", {type: "text", value: value ?? "", autocomplete: "off", autocapitalize: "none", spellcheck: "false", ...more});
const ofsNum = (value, min, max) => el("input", {type: "number", value: value ?? 0, min, max, step: 1, inputmode: "numeric", class: "set-num"});
/* radios in a fieldset of their own, named by its legend */
function ofsRadios(st, name, legend, choices, value, hint) {
  const hid = hint ? "ofsH-" + name : null;
  return el("fieldset", {class: "ofs-radios", "aria-describedby": hid},
    el("legend", {text: legend}), hint ? el("p", {class: "hint", id: hid}, hint) : null,
    ...choices.map(([v, l, h]) => [el("label", {class: "ofs-radio"}, el("input", {type: "radio", name, value: v, id: `ofsF-${name}-${v}`, checked: v === value,
      "aria-describedby": h ? `ofsH-${name}-${v}` : null}), " ", l), h ? el("p", {class: "hint ofs-choice-hint", id: `ofsH-${name}-${v}`, text: h}) : null]));   // (h: one choice's own hint)
}
/* an error tied to its field (aria-invalid, aria-describedby), focus on it; cleared as it's changed */
function ofsErr(st, name, said) {
  const input = st.inputs[name], line = st.d.querySelector("#ofsE-" + name);
  if (!input || !line) { ofsSay(st, said, true); return; }
  line.textContent = said; line.hidden = false;
  input.setAttribute("aria-invalid", "true");
  input.setAttribute("aria-describedby", [input.getAttribute("aria-describedby"), line.id].filter(Boolean).join(" ").split(" ")
    .filter((x, i, a) => a.indexOf(x) === i).join(" "));
  ofsShow(st, st.steps.indexOf(st.d.querySelector(`fieldset[data-step]:has(#${CSS.escape(input.id)})`)?.dataset.step), false);
  input.focus();
  announce(said, {error: true});
}
function ofsErrClear(st, name) {
  const input = st.inputs[name], line = st.d.querySelector("#ofsE-" + name);
  if (!input || !line || line.hidden) return;
  line.hidden = true; line.textContent = "";
  input.removeAttribute("aria-invalid");
  const left = (input.getAttribute("aria-describedby") || "").split(" ").filter(x => x && x !== line.id).join(" ");
  if (left) input.setAttribute("aria-describedby", left); else input.removeAttribute("aria-describedby");
}
const ofsSay = (st, said, bad = false) => sayIn(st.d.querySelector("#ofsDlgMsg"), said, bad);
/* what's in the fields now, by the server's names */
function ofsValues(st) {
  const f = st.form.elements, out = {};
  for (const [k, input] of Object.entries(st.inputs)) if (input.type !== "radio" && !/^w[12]$|^saved$/.test(k)) out[k] = input.type === "checkbox" ? input.checked : input.value;
  for (const k of ["kind", "addressing", "send", "deletes", "check"]) if (f[k]) out[k] = f[k].value;
  return out;
}
/* the place and sign-in as tested: Next counts a test of these values alone */
const ofsTestedKey = v => JSON.stringify([v.kind || "s3", ...OFS_PLACE, "addressing", "access_key_id", "secret", "password"]
  .map(k => k === "password" ? String(v[k] ?? "") : String(v[k] ?? "").trim()));
/* whether the place, or the sign-in, differs from what's saved (only then is a test needed, as the server asks) */
function ofsMoved(st) {
  const v = ofsValues(st), s = OFS.settings, kind = v.kind || "s3";
  return s.kind === "off" || kind !== s.kind || [...OFS_PLACE, "addressing"].some(k => String(v[k] ?? "").trim() !== String(s[k] ?? "")) ||
    (kind === "webdav" ? !!String(v.password || "") : (!!String(v.access_key_id || "").trim() || !!String(v.secret || "").trim()));
}

function ofsSetup(mode) {
  if (OFS_DLG || !OFS) return;
  const v = OFS, s = v.settings, steps = OFS_STEPS[mode];
  const st = OFS_DLG = {mode, steps, at: 0, typed: false, passed: null, lockOn: null, phrase: null, positions: null, confirmed: false, inputs: {}};
  const legend = name => (steps.length > 1 ? `${steps.indexOf(name) + 1} of ${steps.length} · ` : "") + OFS_LEGEND[name];
  const parts = {where: () => ofsWhere(st, s, v), phrase: () => ofsPhraseStep(st, v), how: () => ofsHow(st, s, v)};
  st.form = el("form", {id: "ofsDlgForm", novalidate: ""}, ...steps.map(name => el("fieldset", {class: "ofs-step", "data-step": name, hidden: true},
    el("legend", {text: legend(name)}), ...parts[name]())));
  st.form.addEventListener("input", ev => { if (!/^ofsF-w[12]$/.test(ev.target.id)) st.typed = true; ofsErrClear(st, ev.target.name); });
  st.form.addEventListener("change", ev => { st.typed = true; ofsErrClear(st, ev.target.name); });
  st.form.onsubmit = ev => { ev.preventDefault(); if (st.phrase && st.phraseOut?.contains(document.activeElement)) ofsConfirm(st); else ofsNext(st); };
  st.back = el("button", {class: "btn", type: "button", text: "Back", onclick: () => ofsShow(st, st.at - 1)});
  st.next = el("button", {class: "btn primary", type: "button", onclick: () => ofsNext(st)});
  const d = st.d = el("dialog", {class: "ofs-dlg", "aria-labelledby": "ofsDlgT"},
    el("div", {class: "sheet-hd", "data-grab": ""}, el("h2", {id: "ofsDlgT", text: mode === "setup" ? "Set up off-site copies"
      : mode === "phrase" ? "New recovery phrase" : "Change off-site copies"}),
      el("button", {class: "btn quiet sheet-x", type: "button", "aria-label": "Close", text: "Close", onclick: () => ofsCloseAsk(st)})),
    el("div", {class: "ofs-dlg-body"}, st.form, el("div", {id: "ofsDlgReauth", class: "reauth", hidden: true}),
      el("p", {class: "msg", id: "ofsDlgMsg", role: "status"})),
    el("div", {class: "ofs-dlg-foot"}, st.back, el("button", {class: "btn", type: "button", text: "Cancel", onclick: () => ofsCloseAsk(st)}), st.next));
  d.addEventListener("cancel", ev => { ev.preventDefault(); ofsCloseAsk(st); });   // Escape: asked first
  d.sgDismiss = () => { ofsCloseAsk(st); return false; };   // a sheet swiped down: the same
  d.addEventListener("close", () => { ofsForget(st); d.remove(); });
  document.body.append(d);
  openDialog(d, {as: matchMedia("(max-width:700px)").matches ? "sheet" : "side"});
  ofsShow(st, 0);
}
/* step i shown, its first field focused (focus: true) */
function ofsShow(st, i, focus = true) {
  if (i == null || i < 0 || i >= st.steps.length) return;
  st.at = i;
  for (const f of st.form.querySelectorAll("fieldset[data-step]")) f.hidden = f.dataset.step !== st.steps[i];
  const last = i === st.steps.length - 1, name = st.steps[i];
  st.back.hidden = i === 0;
  st.next.hidden = last && st.mode === "phrase";   // (its Confirm is the step's own)
  st.next.textContent = !last ? "Next" : st.mode === "setup" ? "Start sending" : "Save";
  if (name === "where" && st.applyKind) st.applyKind(false);
  if (name === "how") ofsLockOffered(st);
  if (focus) {
    const step = st.form.querySelector(`fieldset[data-step="${name}"]`);
    (name === "where" && st.inputs.endpoint ? st.inputs.endpoint
      : step.querySelector("input:not([type=hidden]):not([aria-disabled=true]),button,summary"))?.focus();
  }
}
/* nothing of the phrase, nor the sign-in typed, kept once it's closed */
function ofsForget(st) {
  st.phrase = st.positions = null;
  for (const k of ["secret", "access_key_id", "password", "w1", "w2"]) if (st.inputs[k]) st.inputs[k].value = "";
  st.inputs = {};
  document.querySelector(".ofs-sheet")?.remove();
  document.documentElement.classList.remove("ofs-printing");
  if (OFS_DLG === st) OFS_DLG = null;
}
async function ofsCloseAsk(st) {
  if (st.asking || !st.d.open) return;
  if (ofsDirty(st)) {
    st.asking = true;
    const yes = await ask({title: "Discard your changes?", action: "Discard", cancel: "Keep editing", danger: true,
      message: st.phrase && !st.confirmed ? "What you typed or changed here isn't saved, and the phrase shown isn't kept: you'd make a new one."
        : "What you typed or changed here isn't saved."});
    st.asking = false;
    if (!yes) return;
  }
  st.d.close();
}

/* step 1, where: storage kind (S3 or WebDAV), its fields and sign-in; Test connection */
function ofsWhere(st, s, v) {
  /* turned off, the kind is what the sign-in kept is for, or (none kept) what the address left was: a user name, no bucket */
  const initialKind = s.kind !== "off" ? s.kind : v.secret_kind || (s.user && !s.bucket ? "webdav" : "s3");
  const keptS3 = v.secret_kind === "s3" && !!s.endpoint;
  const keptDav = v.secret_kind === "webdav" && !!s.endpoint;
  st.testOut = el("div", {class: "ofs-test", id: "ofsTestOut"});
  st.testBtn = el("button", {class: "btn", type: "button", id: "ofsTest", text: "Test connection", onclick: () => ofsTest(st)});
  const s3Fields = [
    ofsField(st, "region", "Region", ofsText(s.region), "Like us-west-004, or auto for Cloudflare R2. Empty: us-east-1."),
    ofsField(st, "bucket", "Bucket", ofsText(s.bucket)),
    ofsRadios(st, "addressing", "Addressing", [["path", "Path (address/bucket)"], ["virtual", "Virtual host (bucket.address)"]], s.addressing || "path"),
    ofsField(st, "access_key_id", "Access key ID", ofsText("")),
    ofsField(st, "secret", "Secret key", el("input", {type: "password", autocomplete: "new-password", spellcheck: "false"}),
      keptS3 ? "A secret key is kept for this address. Leave both empty to keep it; a new address needs it typed again." : null),
  ];
  const davFields = [
    ofsField(st, "user", "User name", ofsText(s.user || "")),
    ofsField(st, "password", "Password or app password", el("input", {type: "password", autocomplete: "new-password", spellcheck: "false"}),
      keptDav ? "A password is kept for this folder. Leave it empty to keep it; a new address or user needs it typed again." : "Nextcloud and ownCloud app passwords work well here."),
  ];
  const s3Box = el("div", {id: "ofsS3Fields"}, ...s3Fields);
  const davBox = el("div", {id: "ofsDavFields"}, ...davFields);
  const kindRadios = ofsRadios(st, "kind", "Storage", [["s3", "S3-compatible bucket"], ["webdav", "WebDAV folder"]], initialKind);
  const endpointHint = el("span", {id: "ofsEndHint"});
  const helpText = el("p", {id: "ofsHelpText"}), helpHead = el("summary", {id: "ofsHelpHead"});
  const applyKind = (changed = true) => {
    const isDav = st.form.elements.kind?.value === "webdav";
    s3Box.hidden = isDav;
    davBox.hidden = !isDav;
    endpointHint.textContent = isDav
      ? "Like https://cloud.example.com/remote.php/dav/files/alice: a folder URL (https://, or http:// on your local network)."
      : "Like https://s3.us-west-004.backblazeb2.com: the storage's address alone, without the bucket.";
    helpHead.textContent = isDav ? "What the account needs" : "What permissions the key needs";
    helpText.textContent = isDav
      ? "Sanguity creates, lists, reads, renames and deletes files in this folder: each file is sent under a temporary name and renamed once it's whole. Each copy is sent as one upload, so check your server's upload size limit for large backups."
      : "Sanguity writes, lists, reads and deletes objects in this folder. With “My storage does” (step 3) it needs no permission to delete, which is safer: this server then can't delete copies. README → Off-site copies → Settings by provider has each provider's settings.";
    if (changed && st.lastKind !== isDav) {
      if (isDav) {
        if (st.inputs.bucket) st.inputs.bucket.value = "";
        if (st.inputs.region) st.inputs.region.value = "";
      }
      if (st.passed != null && st.passed !== ofsTestedKey(ofsValues(st))) st.passed = null;
      st.testOut.replaceChildren();
    }
    st.lastKind = isDav;
    ofsLockOffered(st);
  };
  st.applyKind = applyKind;
  kindRadios.addEventListener("change", () => applyKind(true));
  const epField = ofsField(st, "endpoint", "Address", ofsText(s.endpoint, {inputmode: "url", placeholder: null}), endpointHint);
  const here = OFS.settings.kind !== "off" && st.mode === "change-where"
    ? el("p", {class: "hint", id: "ofsLeftHere", text: `Copies already at ${ofsPlaceName(OFS.settings)} stay there. Once copies go to a new place, Sanguity doesn't delete those from there: ` +
      "to remove them, use Turn off, Delete every copy, first, or delete them at that storage."}) : null;
  return [
    here,
    kindRadios,
    epField,
    ofsField(st, "prefix", "Folder within it", ofsText(s.prefix || "sanguity")),
    s3Box,
    davBox,
    el("details", {class: "ofs-more"}, helpHead, helpText),
    el("div", {class: "row"}, st.testBtn), st.testOut];
}
/* the step that deletes or locks copies: what step 3 says now (Set up), else what's saved */
const ofsPolicy = (st, k) => st.form?.elements[k] && st.inputs.lock_days ? (k === "lock_days" ? st.inputs.lock_days.value : st.form.elements[k].value) : OFS.settings[k];
async function ofsTest(st) {
  if (st.testing) return;
  const v = ofsValues(st), key = ofsTestedKey(v);
  const body = {...ofsBody({...Object.fromEntries(["kind", ...OFS_PLACE, "addressing", "access_key_id", "secret", "password"].map(k => [k, v[k]]))}),
    deletes: ofsPolicy(st, "deletes") || "sanguity", lock_days: Number(ofsPolicy(st, "lock_days")) || 0};
  st.testing = true;
  st.testBtn.textContent = "Testing…"; hold(st.testBtn, true);
  st.testOut.replaceChildren();
  ofsSay(st, "");
  let r;
  try { r = await call("offsite/test", "POST", body); }
  catch (e) { const f = ofsFieldOf(e.message, st); f ? ofsErr(st, f, e.message) : ofsSay(st, e.message, true); return; }
  finally { st.testing = false; st.testBtn.textContent = "Test connection"; hold(st.testBtn, false); }
  st.passed = r.ok ? key : null;
  st.lockOn = r.lock_on;
  const failed = r.steps.find(x => !x.ok);
  st.testOut.replaceChildren(...present(
    el("ul", {class: "ofs-steps", id: "ofsSteps"}, ...r.steps.map(x => el("li", {class: x.ok ? "good" : "bad"},
      icon(x.ok ? "check" : "x"), " ", el("b", {text: x.ok ? "Passed:" : "Failed:"}), " ", x.said))),
    el("p", {id: "ofsTestSaid", class: r.ok ? "good" : "bad", text: r.ok ? "Passed. Nothing is saved until you start sending." : "The test stopped at this step. Nothing was saved."}),
    failed && failed.step === "delete" && st.mode === "setup" && st.form.elements.deletes?.value !== "storage"
      ? el("p", {class: "hint"}, `${v.kind === "webdav" ? "An account" : "A key"} without permission to delete works with “My storage does”. `,
        el("button", {class: "btn small", type: "button", text: "Test with “My storage does”", onclick: () => {
          st.form.querySelector("#ofsF-deletes-storage").checked = true; st.typed = true; ofsTest(st); }})) : null));
  if (failed && ofsFieldOf(failed.said, st)) ofsErr(st, ofsFieldOf(failed.said, st), failed.said);
  else announce(st.testOut.querySelector("#ofsTestSaid").textContent, {error: !r.ok});
}

/* step 2, the recovery phrase: made, written down, two of its words typed back; or the key file kept instead */
function ofsPhraseStep(st, v) {
  st.phraseOut = el("div", {class: "ofs-phrase", id: "ofsPhraseOut"});
  const kept = v.has_phrase && st.mode !== "phrase";
  if (!kept) ofsPhraseStart(st);
  st.keyTick = el("input", {type: "checkbox", id: "ofsF-key_file_kept", name: "key_file_kept", checked: v.settings.escrow === false && v.settings.kind !== "off"});
  st.inputs.key_file_kept = st.keyTick;
  return [
    el("p", {text: "Your backups can only be opened with this install's encryption key. If this server is lost, you need either the key file " +
      "or this recovery phrase. Write it down and keep it somewhere other than this server."}),
    kept ? el("p", {id: "ofsPhraseKept", text: "This server keeps the recovery phrase you confirmed before. It opens copies at the new place too."}) : null,
    st.phraseOut,
    st.mode === "phrase" ? null : el("details", {class: "ofs-more", open: v.settings.escrow === false && v.settings.kind !== "off" ? "" : null},
      el("summary", {text: "I'd rather keep the key file myself (no phrase)"}),
      el("p", {text: "Then nothing at the storage holds the key, and the key file is the only way to open the copies."}),
      el("p", {}, "The key file on this server: ", el("code", {text: v.key.file}), "." + (v.key.where ? ` It's mounted from ${v.key.where}.` : "")),
      el("label", {class: "check ofs-check"}, st.keyTick, " I have a copy of the key file somewhere other than this server."),
      el("p", {class: "ofs-err", id: "ofsE-key_file_kept", hidden: true}))];
}
function ofsPhraseStart(st) {
  st.phraseOut.replaceChildren(el("div", {class: "row"}, el("button", {class: "btn primary", type: "button", id: "ofsMake",
    text: "Make the recovery phrase", onclick: () => ofsMake(st)})));
}
async function ofsMake(st) {
  ofsSay(st, "");
  let r;
  try { r = await fresh(() => call("offsite/phrase", "POST"), $("#ofsDlgReauth"), "make a recovery phrase"); }
  catch (e) { if (!e.superseded) ofsSay(st, e.why || e.message, true); return; }
  if (!st.d.open) return;
  st.phrase = r.words; st.positions = r.positions; st.confirmed = false;
  const word = (n, k) => ofsField(st, k, `Word ${n}`, ofsText("", {maxlength: 32}));
  st.inputs.saved = el("input", {type: "checkbox", id: "ofsF-saved", name: "saved"});
  const words = el("ol", {class: "ofs-words", id: "ofsWords", tabindex: "-1", "aria-label": "Recovery phrase"}, ...r.words.map(w => el("li", {text: w})));
  st.phraseOut.replaceChildren(words,
    el("div", {class: "row"}, el("button", {class: "btn", type: "button", text: "Print recovery sheet", onclick: () => ofsPrint(st)}),
      el("button", {class: "btn", type: "button", text: "Download as text", onclick: () => ofsDownload(st)})),
    el("p", {text: "To check you have it:"}),
    el("div", {class: "ofs-pair"}, word(r.positions[0], "w1"), word(r.positions[1], "w2")),
    el("label", {class: "check ofs-check"}, st.inputs.saved, " I've written it down or saved it somewhere other than this server."),
    el("p", {class: "ofs-err", id: "ofsE-saved", hidden: true}),
    el("div", {class: "row"}, el("button", {class: "btn primary", type: "button", id: "ofsConfirm", text: "Confirm", onclick: () => ofsConfirm(st)})));
  words.focus();
}
async function ofsConfirm(st) {
  const w1 = st.inputs.w1.value, w2 = st.inputs.w2.value, saved = st.inputs.saved.checked;
  ofsSay(st, "");
  let r;
  try { r = await fresh(() => call("offsite/phrase/confirm", "POST", {w1, w2, saved}), $("#ofsDlgReauth"), "confirm the recovery phrase"); }
  catch (e) {
    if (e.superseded) return;
    const m = /^Word (\d+) /.exec(e.message);
    if (e.status === 409 && e.message !== "Something off-site is running already. Wait for it to finish, then try again.") {   // (no phrase waiting, or expired: made again; busy: kept, to confirm after)
      st.phrase = st.positions = null; ofsPhraseStart(st); ofsSay(st, e.message, true); $("#ofsMake")?.focus(); return; }
    if (m) ofsErr(st, +m[1] === st.positions[0] ? "w1" : "w2", e.message);
    else if (/^Tick/.test(e.message)) ofsErr(st, "saved", e.message);
    else ofsSay(st, e.message, true);
    return;
  }
  st.phrase = st.positions = null; st.confirmed = true;
  if (!r.settings) {   // (202: a new phrase over a kept one, written at the storage first, then kept: the card follows the run)
    ofsOwn[r.id] = "phrase";
    st.d.close();
    ofsStarted(r.id, {kind: "rekey"});
    return;
  }
  OFS = r;
  if (st.mode === "phrase") { st.d.close(); drawOffsite(r); say("#ofsMsg", "The new phrase is kept."); $("#ofsMsg").focus(); return; }
  st.phraseOut.replaceChildren(el("p", {class: "good", id: "ofsConfirmed", tabindex: "-1", text: "Confirmed. The phrase isn't shown again."}));
  st.phraseOut.querySelector("#ofsConfirmed").focus();
  announce("Confirmed. The phrase isn't shown again.");
}
/* where the sheet says the copies are: the dialog's values, else what's saved */
function ofsPlaceOf(st) {
  const v = st.inputs.endpoint ? ofsValues(st) : OFS.settings;
  return {kind: v.kind || OFS.settings.kind || "s3", server: (typeof ME !== "undefined" && ME?.instance_name) || location.host,
    endpoint: v.endpoint, region: v.region, bucket: v.bucket, prefix: v.prefix, addressing: v.addressing, user: v.user};
}
/* printed: the sheet alone (app.css: html.ofs-printing), gone once printing's done or the dialog closes */
function ofsPrint(st) {
  if (!st.phrase) return;
  document.querySelector(".ofs-sheet")?.remove();
  document.body.append(el("pre", {class: "ofs-sheet", text: ofsSheetText(ofsPlaceOf(st), st.phrase, Date.now())}));
  document.documentElement.classList.add("ofs-printing");
  addEventListener("afterprint", () => { document.querySelector(".ofs-sheet")?.remove(); document.documentElement.classList.remove("ofs-printing"); }, {once: true});
  print();
}
function ofsDownload(st) {
  if (!st.phrase) return;
  const url = URL.createObjectURL(new Blob([ofsSheetText(ofsPlaceOf(st), st.phrase, Date.now())], {type: "text/plain"}));
  const a = el("a", {href: url, download: "sanguity-recovery.txt", hidden: true});
  st.d.append(a); a.click(); a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

/* step 3, how often and how long */
function ofsHow(st, s, v) {
  const est = el("p", {class: "hint", id: "ofsEstimate"});
  const said = () => { est.textContent = ofsEstimateSaid({daily: st.inputs.keep_daily.value, weekly: st.inputs.keep_weekly.value, monthly: st.inputs.keep_monthly.value}, v.backup_size); };
  const counts = [["keep_daily", "Daily", 90], ["keep_weekly", "Weekly", 104], ["keep_monthly", "Monthly", 120]].map(([k, l, max]) => {
    const f = ofsField(st, k, l, ofsNum(s[k], 0, max));
    st.inputs[k].addEventListener("input", said);
    return f;
  });
  st.lockNote = el("p", {class: "hint", id: "ofsLockNote", hidden: true, text: "The test didn't find object lock on for this bucket, so copies can't be locked."});
  const out = [
    ofsRadios(st, "send", "Send", [["every", "Every backup"], ["daily", "The newest, once a day"], ["weekly", "The newest, once a week"]], s.send),
    el("fieldset", {class: "ofs-radios ofs-keep"}, el("legend", {text: "Keep"}), el("div", {class: "ofs-counts"}, ...counts), est),
    ofsRadios(st, "deletes", "Who deletes old copies", [["sanguity", "Sanguity"], ["storage", "My storage does", OFS_STORAGE_DELETES.s3]], s.deletes),
    ofsField(st, "lock_days", "Lock each copy for (days)", ofsNum(s.lock_days, 0, 365), "Object lock: S3 only, on a bucket made with it on. 0: no lock."),
    st.lockNote,
    ofsRadios(st, "check", "Check a copy by downloading and test-restoring it", [["monthly", "Monthly"], ["weekly", "Weekly"], ["off", "Never"]], s.check,
      "Each check downloads one copy."),
    ofsField(st, "limit_kbps", "Upload speed limit (KB/s)", ofsNum(s.limit_kbps || "", 0, 1000000), "Empty or 0: no limit."),
    st.mode === "setup" ? el("p", {class: "hint", text: "Confirm it's you, then the newest backup is sent at once."}) : null];
  said();
  return out;
}
const OFS_STORAGE_DELETES = {
  s3: "Sanguity then never deletes anything there: set a lifecycle rule at the storage, and give Sanguity a key without permission to " +
    "delete. Keep older versions on in the bucket too: such a key can still write over a copy. Together they keep copies safe even from " +
    "someone who takes over this server, for as long as the rule keeps older versions.",
  webdav: "Sanguity then never deletes a copy or a key envelope there, only a temporary file of its own left by a broken upload. Your server " +
    "needs a rule that deletes old copies. An account that can rename files can usually delete them too, so this doesn't keep copies safe " +
    "from someone who takes over this server."};
/* step 3 as the storage's kind has it: the lock offered only where the test found object lock on (it stays 0, held,
   where it found it off or on WebDAV), and what “My storage does” asks for */
function ofsLockOffered(st) {
  const lock = st.inputs.lock_days;
  if (!lock) return;
  const isDav = (st.form?.elements.kind?.value || OFS.settings.kind) === "webdav";
  const hint = st.form?.querySelector("#ofsH-deletes-storage");
  if (hint) hint.textContent = OFS_STORAGE_DELETES[isDav ? "webdav" : "s3"];
  const off = isDav || st.lockOn === false;
  if (st.lockNote) {
    st.lockNote.textContent = isDav
      ? "WebDAV doesn't support object lock, so copies aren't locked."
      : "The test didn't find object lock on for this bucket, so copies can't be locked.";
    st.lockNote.hidden = !off;
  }
  if (off) { lock.value = 0; lock.readOnly = true; lock.setAttribute("aria-disabled", "true");
    lock.setAttribute("aria-describedby", "ofsH-lock_days ofsLockNote"); }
  else { lock.readOnly = false; lock.removeAttribute("aria-disabled"); lock.setAttribute("aria-describedby", "ofsH-lock_days"); }
}
/* each count a whole number in its range; the first that isn't said at its field */
function ofsCounts(st) {
  for (const k of OFS_COUNTS) {
    const input = st.inputs[k];
    if (!input) continue;
    const t = input.value.trim();
    if (input.validity.badInput || (t !== "" && (!/^\d+$/.test(t) || +t < +input.min || +t > +input.max))) {
      ofsErr(st, k, `Enter a whole number from ${input.min} to ${input.max}.`);
      return false;
    }
  }
  return true;
}
async function ofsNext(st) {
  const name = st.steps[st.at], last = st.at === st.steps.length - 1;
  ofsSay(st, "");
  if (name === "where" && ofsMoved(st)) {
    const key = ofsTestedKey(ofsValues(st));
    if (st.passed !== key) {
      ofsSay(st, st.passed ? "The values changed since the test: test again." : "Test the connection with these values first.", true);
      st.testBtn.focus();
      return;
    }
  }
  if (name === "phrase" && !st.confirmed && !(OFS.has_phrase && st.mode !== "phrase") && !st.keyTick.checked) {
    ofsSay(st, "Make the recovery phrase and confirm it first, or choose to keep the key file yourself.", true);
    ($("#ofsConfirm") || $("#ofsMake"))?.focus();
    return;
  }
  if (name === "how" && !ofsCounts(st)) return;
  if (!last) { ofsShow(st, st.at + 1); return; }
  await ofsSave(st);
}
/* Start sending, or Save: PUT where (and from Set up how often and how long), or how often and how long alone */
async function ofsSave(st) {
  if (st.saving) return;
  const v = ofsValues(st), how = st.mode === "change-how";
  const pick = ks => Object.fromEntries(ks.filter(k => k in v).map(k => [k, v[k]]));
  const body = how ? ofsBody(pick(["send", "deletes", "check", ...OFS_COUNTS])) : ofsBody({...pick(["kind", ...OFS_PLACE, "addressing", "access_key_id", "secret", "password",
    ...(st.mode === "setup" ? ["send", "deletes", "check", ...OFS_COUNTS] : [])]), escrow: !st.keyTick.checked, key_file_kept: st.keyTick.checked});
  if (how) delete body.kind;
  else if (body.kind === "webdav") body.lock_days = 0;
  st.saving = true; hold(st.next, true);
  let r;
  try {
    r = await fresh(() => call(how ? "offsite/policy" : "offsite", "PUT", body), $("#ofsDlgReauth"),
      st.mode === "setup" ? "set up off-site copies" : "change off-site copies");
  } catch (e) {
    if (e.superseded) return;
    const f = ofsFieldOf(e.message, st);
    if (f && st.inputs[f]) ofsErr(st, f, e.message);
    else if (/^Tick that you have a copy of the key file/.test(e.message)) ofsErr(st, "key_file_kept", e.message);
    else {
      const back = /^Test the connection/.test(e.message) ? "where" : /^Make the recovery phrase/.test(e.message) ? "phrase" : null;
      if (back && st.steps.includes(back)) ofsShow(st, st.steps.indexOf(back));
      ofsSay(st, e.message, true);
    }
    return;
  } finally { st.saving = false; hold(st.next, false); }
  const first = st.mode === "setup";
  st.d.close();
  drawOffsite(r);
  if (!how && body.escrow === false && r.forgets && r.id != null) { ofsOwn[r.id] = "envelopes"; ofsStarted(r.id, {kind: "prune"}); return; }
  say("#ofsMsg", first ? "Off-site copies are on." + (r.id != null ? " The newest backup is on its way." : "") : "Saved.");
  if (!$("#ofsBody").contains(document.activeElement)) $("#ofsMsg").focus();
}

/* ---------------------------------------------------------------- a new recovery phrase, and turning off */
/* asked first; then the dialog's phrase step alone, the phrase made at once. Confirmed, a run writes the key envelope
   under it at the storage, reads it back and opens it, and only then keeps it (offsite_jobs: the card follows it) */
async function ofsNewPhrase() {
  if (!await ask({title: "Make a new recovery phrase?", action: "Make a new phrase",
      message: "Once the new one is confirmed, the key envelope at the storage is written under it and this server keeps only the new phrase. " +
        "An envelope the storage still holds under the old phrase (one still locked, an older version the storage keeps, or any while “My storage does” is chosen) " +
        "opens with the old phrase until it's gone. Write the new one down before you confirm."})) return;
  ofsSetup("phrase");
  if (OFS_DLG) ofsMake(OFS_DLG);
}
/* keep the copies (and the sign-in and the phrase, so turning on again carries on), or delete them all and forget
   both: a run, followed on the card. Deleting isn't offered while the storage's own rule deletes */
async function ofsTurnOff() {
  const mine = (OFS.status.deletes || OFS.settings.deletes) === "sanguity";
  const place = ofsPlaceName(OFS.settings);
  const keep = `Keep the copies at ${place}, where they stay until deleted there: Sanguity no longer deletes old ones once it's off. You can still recover from them with ${OFS.settings.escrow ? "the key file or the recovery phrase" : "the key file"}; ` +
    `${OFS.settings.escrow ? "the storage's sign-in and the phrase stay" : "the storage's sign-in stays"} kept here, so turning it on again carries on.`;   // (M4: no phrase while the key file is kept instead)
  const radio = (v, text, on) => el("label", {class: "ofs-radio"}, el("input", {type: "radio", name: "ofsOff", value: v, id: "ofsOff-" + v, checked: on}), " ", text);
  const first = mine ? radio("keep", keep, true) : null;
  const pick = mine ? el("fieldset", {class: "ofs-radios ofs-off", "aria-label": "The copies at the target"}, first,
    radio("delete", `Delete every copy and this server's key envelope at ${place} now, except what's still locked, and forget the storage's sign-in and the phrase.` +
      (OFS.earlier ? " Copies sent earlier to another place stay there." : ""), false)) : el("p", {text: keep});
  if (!await ask({title: "Stop sending copies?", message: [pick], action: "Turn off", danger: true, field: mine ? first.querySelector("input") : null,
      cls: "ofs-off-ask"})) return;
  const del = mine && pick.querySelector("input[value=delete]").checked;
  sayIn($("#ofsMsg"), "");
  let r;
  try { r = await fresh(() => call("offsite/off", "POST", {delete_copies: del}), $("#ofsReauth"), "turn off off-site copies"); }
  catch (e) { if (!e.superseded) say("#ofsMsg", e.why || e.message, true); return; }
  if (del) { ofsOwn[r.id] = "off"; ofsStarted(r.id, {kind: "prune"}); return; }
  drawOffsite(r);
  say("#ofsMsg", "Off-site copies are off.");
  $("#ofsSetUp")?.focus();
}
