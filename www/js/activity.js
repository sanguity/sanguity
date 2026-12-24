/* Sanguity · activity logs (sharing.js, admin.js): what each entry says, and a log that opens on demand. A profile's log
   (GET profiles/<id>/activity) on the Sharing page, under Activity (#168); the install's account events (GET activity)
   in Settings' Install (#991). Uses the page's own call() and when() (sharing.js, settings.js). */
"use strict";
const KIND_NAME = {visit: "Visits", contact: "Calls and chart notes", procedure: "Procedures", imaging: "Imaging", study: "Reports & studies",
  message: "Messages", appt_msg: "Appointment messages", auto_msg: "Automated messages", letter: "Letters", document: "Documents"};   // #237
/* a server setting's value in the install log (#1006): on or off, a list, a number or some text */
const setVal = v => v === true ? "on" : v === false ? "off" : Array.isArray(v) ? (v.length ? v.join(", ") : "none")
  : v === "" || v == null ? "none" : String(v);
/* (#1339, sharing-port 5) a feed's mark for the sharing port, as a rotate or a change named it (true, false), or nothing */
const actNet = d => d.internet === true ? ", on the sharing port" : d.internet === false ? ", not on the sharing port" : "";
const WHAT = {
  view: d => d.on === "household" ? "opened the records on Household" : "opened the records",
  document: d => d.title ? `opened the document “${d.title}”` : `opened ${d.name || "a document"}`,   // its record's title (#342); before, its file's name
  create: () => "created the profile",
  rename: d => `renamed the profile from “${d.from}” to “${d.to}”`,
  share: d => d.repair ? `made ${d.username} an owner, as an admin (the profile had no active owner)` :
    d.claimed ? `made ${d.username}, the install's first account, its owner (nobody had access to it)` :   // (#1575) manage create-user
    d.from ? `changed ${d.username}’s role from ${d.from} to ${d.role}` : `shared it with ${d.username} as ${d.role}`,
  unshare: (d, e) => d.username === e.actor ? "left the profile" : `removed ${d.username}’s access`,
  import: d => d.action === "choose" ? `read a payments file again with a choice of what counts as care, keeping ${d.kept} of ${d.read}` : d.counts ? `imported an upload${d.skipped && (d.skipped.events || d.skipped.results)
    ? `, skipping ${d.skipped.events + d.skipped.results} duplicate${d.skipped.events + d.skipped.results === 1 ? "" : "s"}` : ""}` +
    (d.labs && d.labs.matched ? `, matching ${d.labs.matched} lab name${d.labs.matched === 1 ? "" : "s"} to existing series` : "") +
    (d.units ? `, choosing for ${d.units} test${d.units === 1 ? "" : "s"} in another unit` : "")
    : `imported records (${d.documents} documents)`,
  reload: () => "loaded the latest records",
  export: d => (d.format === "tax" ? `downloaded Costs' tax-year report for ${d.year}` : d.format === "fhir" ? "exported as FHIR" : "exported everything") + (d.cycle ? ", with the cycle records" : ""),   // #183, #205, #1136
  summary: d => d.kind === "lab-day" ? `made a PDF of the lab results of ${recordDate(d.day)}` : `made a visit summary${d.for ? ` for the appointment on ${recordDate(d.for)}` : ""}${(d.sections || []).includes("cycle") ? ", with the cycle records" : ""}`,
  emergency: d => d.saved ? "saved the emergency card" : d.file === "png" ? "made an emergency card lock-screen image"
    : `made an emergency card PDF${d.form === "wallet" ? ", wallet card" : ""}${d.paper === "a4" ? " (A4)" : ""}`,   // #1126, #1162
  upload: d => d.source === "smart-health-link" ? `imported a SMART Health Link from ${d.host}` : `uploaded ${d.files} file${d.files === 1 ? "" : "s"} to import`,
  outside: d => `had Sanguity contact ${d.host} (${d.purpose})`,
  discard: d => d.waited ? `discarded an import left waiting ${d.waited} days, with its file` : "cancelled an import at its preview",
  // family history (#1134), never who or what
  family: d => ({add: "added a family history entry", back: "put back a family history entry", change: "changed a family history entry",
    delete: "removed a family history entry", hide: "hid a family history entry of the records", show: "showed a family history entry of the records again"}[d.change] || "changed the family history"),
  // a medication's reminders, its doses, the medications of its own or the records' and its supply numbers (#162, #235, #1091, #1161,
  // refill running low #1667; words #1687),
  // never which medication: the log doesn't keep it
  medication: d => ({"reminder.add": "set a medication reminder", "reminder.change": "changed a medication reminder",
    "reminder.on": "turned on a medication reminder", "reminder.off": "turned off a medication reminder",
    "reminder.pause": "paused a medication reminder", "reminder.resume": "resumed a medication reminder", "reminder.delete": "removed a medication reminder",
    "dose.add": `logged a dose${({taken: " as taken", late: " as taken late", skipped: " as skipped"})[d.status] || ""}`,
    "dose.change": "corrected a dose log", "dose.delete": "removed a dose log",
    "own.add": "added a medication", "own.back": "put back a medication", "own.change": "changed a medication", "own.delete": "deleted a medication",
    "listed.change": "changed a medication of the records", "listed.back": "put a medication of the records back as listed",
    "listed.hide": "hid a medication of the records", "listed.show": "showed a medication of the records again",
    "taking.stop": "marked a medication stopped", "taking.again": "marked a medication as taken again",
    "taking.back": "undid marking a medication stopped or started",
    "supply.usual": "changed a medication's usual supply", "supply.lead": "changed when a medication's supply is said to be running low",
    "supply.remind.on": "turned on Remind me for a medication's supply", "supply.remind.off": "turned off Remind me for a medication's supply",
    "supply.uncounted": "chose not to count a medication's supply", "supply.counted": "chose to count a medication's supply again",
    "supply.count.add": "noted how much of a medication is left", "supply.count.delete": "removed a note of how much of a medication was left"})[d.change] || "changed a medication",
  // a lab name match of the profile's own (#1097), never its names
  labmap: d => ({add: "matched a lab name to a test", keep: "kept a lab name as its own test", change: "changed a lab name match", check: "kept a lab name match to check",
    remove: "removed a lab name match", undo: "undid a change to a lab name match"}[d.change] || "changed a lab name match") + (d.moved ? `, moving ${d.moved} saved result${d.moved === 1 ? "" : "s"}` : ""),
  undo: d => `undid an import${d.label ? ` (${d.label})` : ""}, removing what it brought` + (w => w.length ? ` and taking back ${w.join(" and ")} it put in the profile` : "")(
    [[d.corrections, "correction", "corrections"], [d.med_changes, "change to a medication", "changes to medications"]]
      .filter(([n]) => n > 0).map(([n, one, many]) => `${n.toLocaleString("en-US")} ${n === 1 ? one : many}`)),
  edit: d => d.action === "cost" && (d.of === "appeal" || d.of === "dispute") && d.change === "show" ? (w => d.others   // claim appeals 2, 3
      ? `ended other people's choice to show ${w}'s words in their calendar feeds` : `chose what their own calendar feed says of ${w}`)(d.of === "dispute" ? "a dispute of a bill" : "an appeal of a claim") :
    d.action === "cost" && d.change ? `${{add: "added", change: "changed", remove: "removed"}[d.change] || "changed"} ${d.of === "appeal" ? "an appeal of a claim" : d.of === "dispute" ? "a dispute of a bill" : `${d.of === "bill" ? "a bill" : "a plan year"} on Costs`}` :   // #1127, #1128; #1673
    d.action === "cost" ? `marked ${d.of === "claim" ? "a claim's share" : "an out-of-pocket payment"}` + [   // #55
      "hsa" in d && (d.hsa ? ` as paid with an ${d.hsa}` : d.hsa === "" ? " as paid with neither an HSA nor an FSA" : " to be tagged from what it says"),
      "claim" in d && ({claim: " as paying a claim", none: " as paying no claim"}[d.claim] || " to be matched again"),
      "same" in d && (d.same === false ? " as a payment of its own" : d.same === true ? " as the same payment as another" : " to be checked for duplicates again")].filter(Boolean).join(",") :
    d.action === "not_same_visit" && d.of === "payment" ? (d.undone ? "undid saying" : "said") + ` a payment didn't pay part of “${d.title || "a claim"}”` :
    d.action === "not_same_visit" ? (d.undone ? "undid saying" : "said") + ` two records titled “${d.title || "a visit"}” from different sources aren't the same` :   // needs-a-look 3 (#1671)
    d.action === "unit" ? (d.undone ? `asked again about results of “${d.title || "a test"}” in ${d.unit || "another unit"}`
      : d.choice === "alias" ? `said ${d.unit || "another unit"} is the same unit as ${d.to || "its chart's"} for “${d.title || "a test"}”`
      : d.choice === "other" ? `charted results of “${d.title || "a test"}” in ${d.unit || "another unit"} as “${d.to || "another test"}”`
      : `kept results of “${d.title || "a test"}” in ${d.unit || "another unit"} as a chart of their own`) :   // needs-a-look 4 (#1648)
    d.action === "date_ok" ? (d.undone ? "undid saying" : "said") + ` the date of “${d.title || "a record"}” is right`   // needs-a-look 2 (#1671)
      + (d.n > 1 && !d.undone ? `, for ${d.n} results` : "") :
    d.action === "result_day" ? (d.undone ? "undid changing the date of" : "changed the date of")   // needs-a-look 8 (#1671)
      + (d.n > 1 ? ` ${d.n} lab results` : " a lab result")
      + (typeof d.day === "string" && /^\d{4}-\d{2}-\d{2}$/.test(d.day) && !d.undone ? ` to ${d.day < "1000" ? d.day : fmtD(dayTs(d.day))}` : "") :
    d.action === "same" || d.action === "not_same" ? (d.undone ? `undid a decision on two results of “${d.title || "a test"}”`
    : d.action === "same" ? `linked two results of “${d.title || "a test"}” from different sources as the same result`
    : `marked two results of “${d.title || "a test"}” from different sources as not the same`) :
    (d.undone ? "undid an edit of" : ({hide: "hid", rename: "renamed", date: "changed the date of", not_stay: "marked as not a hospital stay",
    merge: "merged another event into", kind: "moved", kind_rule: "stopped a rule for"}[d.action] || "edited")) + ` “${d.title || "an event"}”`
    + (d.to && !d.undone ? (d.action === "kind" ? ` to ${KIND_NAME[d.to] || d.to}` : ` to “${d.to}”`) : "")
    + (d.similar ? ` and ${d.similar} similar ${d.similar === 1 ? "entry" : "entries"}` : "") + (d.rule ? ", and for new imports" : "")
    + (d.with ? ` (and ${d.with} made with it)` : ""),   // #237
  connect: d => d.change === "options" ? `changed what ${d.source} pulls` + (d.kinds ? ` (${d.kinds.join(", ")})` : d.kinds === null ? " (everything allowed)" : "") + (d.since ? ` from ${fmtD(d.since)}` : "")
    : d.change === "warning" ? `noted that ${d.text.replace(/\.$/, "").replace(/^./, s => s.toLowerCase())}`
    : d.change === "remove" ? `removed the ${(d.label || d.kind).toLowerCase()} ${d.source} brought (undoable from the import history)`
    : d.change === "fetch" ? `fetched the attachment “${d.title}” from ${d.source}`
    : `${d.reconnect ? "signed in again to" : "connected"} ${d.source}` + (d.kinds ? ` (${d.kinds.join(", ")})` : ""),
  disconnect: d => d.ended ? `lost access to ${d.source} (the vendor ended it)` : `disconnected ${d.source}` + (d.removed ? `, removing ${d.removed} import${d.removed === 1 ? "" : "s"}` : ""),
  documents: d => d.change === "delete" ? "deleted a document" : d.change === "details" ? "changed a document's details"
    : d.change === "bulk" ? (d.undo ? `undid a change to ${d.count} document${d.count === 1 ? "" : "s"}` : `changed ${d.count} documents`) : d.change === "tag" ? "changed the document tags"
    : d.change === "link" ? (d.import ? (d.count > 1 ? `showed ${d.count} documents' links to the record they came with again` : "showed a document's link to the record it came with again")
      : d.count > 1 ? `linked ${d.count} documents to a record` : "linked a document to a record")
    : d.change === "unlink" ? (d.import ? "unlinked a document from the record it came with" : "unlinked a document from a record")
    : d.change === "rule" ? (d.apply ? (d.count === 1 ? "applied a document rule to a document" : `applied a document rule to ${d.count} documents`)
      : d.undo ? (d.count === 1 ? "undid a document rule on a document" : `undid a document rule on ${d.count} documents`)
      : "changed the document rules")
    : d.count === 1 ? "added a document" : `added ${d.count} documents`,   // documents 2 (#1400), 3 (#1401), 3b (#1766), 4 (#1402): counts only
  followup: d => ({add: "noted a follow-up", done: "marked a follow-up done", undone: "marked a follow-up not done", delete: "removed a follow-up"}[d.change] || "changed a follow-up"),   // (#1138)
  request: d => ({add: "logged a records request", change: "changed a records request", link: "linked a records request to an import",
    unlink: "unlinked a records request from its import", delete: "removed a records request"}[d.change] || "changed a records request"),   // (#1133)
  // visit prep (#1668): what was done and to what kind of item, never its words, the appointment or the record
  prep: d => d.kind === "prep" ? ({add: "started a visit prep for an appointment", change: "moved a visit prep to another appointment",
      remove: "removed a visit prep", done: "marked a visit prep done", undone: "marked a visit prep not done",
      visit: "changed which visit in the records a visit prep is matched to"})[d.change] || "changed a visit prep"   // done, undone, visit: visit-prep 7
    : (w => d.change === "add" ? `added ${w} to a visit prep` : d.change === "remove" ? `removed ${w} from a visit prep`
      : d.change === "asked" ? `marked whether ${w} was asked, in a visit prep`
      : d.change === "carry" ? `carried ${w} to another visit prep` : d.change === "followup" ? `made a follow-up from ${w} in a visit prep`
      : `changed ${w} in a visit prep`)(
      ({question: "a question", note: "a note", journal: "a journal entry", result: "a lab result", followup: "a follow-up"})[d.kind] || "an item")
      + (d.private ? " (only they can see it)" : ""),
  journal: d => ({"spot.rename": "renamed a spot in the journal", "spot.merge": "merged two spots in the journal", "spot.untag": "took a journal photo off its spot"})[d.action] || `${{add: "added", change: "changed", delete: "deleted"}[d.action] || "changed"} a journal ${({symptom: "symptom", side_effect: "side effect", mood: "mood entry"})[d.kind] || "note"}`,   // mood: #161
  insurance: d => ({add: "added an insurance plan", change: "changed an insurance plan", delete: "removed an insurance plan",   // #1137
    photo: `put on a photo of an insurance card's ${d.side === "back" ? "back" : "front"}`,
    "photo.delete": `took off the photo of an insurance card's ${d.side === "back" ? "back" : "front"}`,
    read: "read an insurance card's photo by text recognition"}[d.change] || "changed an insurance plan"),
  source: d => d.named ? `renamed the import “${d.label}”` : `went back to calling an import “${d.label}”`,   // #38
  settings: d => d.kind === "cycle" || (d.change && !d.setting && !d.section) ? ({on: "turned cycle tracking on", off: "turned cycle tracking off, deleting what was kept",   // #183; a setting (#1546),
      delete: "deleted the cycle records kept"}[d.change] || "changed cycle tracking")   // or an older version's {"change"} alone (schema 62): a setting's own has "setting"
    : d.section ? `reset the ${d.label || d.section} settings to their defaults`
    : d.reset ? `reset “${d.label || d.setting}” to its default` : `changed the setting “${d.label || d.setting}”`,
  "watch.secret": d => d.ended ? `took away the watch receiver secret ${d.maker || "someone"} made, as they can no longer change this profile (their phone can't upload)`   // (#929)
    : d.rotated ? "made a new watch receiver secret (the old one stopped working)" : "made the watch receiver secret",
  "settings.user": d => d.section ? `reset their own ${d.label || d.section} settings` : `changed their own setting “${d.label || d.setting}”${d.reset ? " back to its default" : ""}`,
  "settings.install": d => d.taken ? `took these settings from the environment, once, into the settings: ${d.changes.map(c => `“${c.label}”`).join(", ")} (from now on they're changed here)`   // (#1158)
    : d.section ? `reset the server's ${d.label || d.section} settings` + (d.changes?.length ? ` (${d.changes.map(c => `“${c.label}” from ${setVal(c.from)} to ${setVal(c.to)}`).join("; ")})` : "")
    : `${d.reset ? "put" : "changed"} the server setting “${d.label || d.setting}”${d.reset ? " back to its default" : ""}` + ("to" in d ? ` (from ${setVal(d.from)} to ${setVal(d.to)})` : ""),   // (#1006: its values)
  "outside.cleared": (d, e) => e.profile_id   // (#1167) the install's; (#1556) a profile's own entries that went with it
    ? `cleared the history of outside contacts, which took this profile's ${d.contacts} ${d.contacts === 1 ? "entry" : "entries"} of them`
    : `cleared the history of outside contacts (${d.contacts} ${d.contacts === 1 ? "contact" : "contacts"})`,
  "server.restart": d => (d.fell_back ? "started with the settings before: the new ones didn't run healthy" : "restarted the server")   // (#1121)
    + (d.changes?.length ? ` (${d.changes.map(c => `“${c.label}” from ${setVal(c.from)} to ${setVal(c.to)}`).join("; ")})` : ""),
  calendar: d => ({create: `made a calendar feed (${d.details === "full" ? "full" : "minimal"} details)${d.internet ? " on the sharing port" : ""}`,
    rotate: "gave their calendar feed a new address" + actNet(d),
    change: `changed their calendar feed to ${d.details === "full" ? "full" : "minimal"} details${d.labs ? ", with expected labs" : ", without expected labs"}` + actNet(d),
    revoke: d.username ? `turned off ${d.username}’s calendar feed` : "turned off their calendar feed"}[d.change] || "changed a calendar feed"),
  link: d => d.change === "view" ? (d.all ? `showed all of ${d.all} on the share link` : "opened the share link") + (d.label ? ` “${d.label}”` : "")   // #47, js/share-links.js; #498: Show all
      + (d.via === "internet" ? " through the sharing port" : "")   // (#1339) opened through the sharing port
    : `${d.change === "revoke" ? "revoked" : "made"} the share link${d.label ? ` “${d.label}”` : ""}${d.change === "create" && d.internet ? " on the sharing port" : ""}`,
  setup: () => "set up Sanguity with the first account",
  password: () => "changed their password",
  "account.create": d => `created the account ${d.username}${d.admin ? " (admin)" : ""}`,
  "account.disable": d => `disabled ${d.username}`,
  "account.enable": d => `enabled ${d.username}`,
  "account.admin": d => `made ${d.username} an admin`,
  "account.unadmin": d => `removed ${d.username}’s admin role`,
  "account.reset": d => `reset ${d.username}’s password`,
  "2fa.on": () => "turned on two-factor sign-in",
  "2fa.off": () => "turned off two-factor sign-in",
  "2fa.codes": () => "made new recovery codes",
  "2fa.recovery": d => `signed in with a recovery code (${d.left} left)`,
  "2fa.reset": d => `turned off two-factor sign-in for ${d.username}`,
  "2fa.stopped": d => `authenticator codes stopped after ${d.wrong} wrong ones in a row`,   // (#928)
  "security.notice_dismissed": () => "dismissed the failed sign-ins notice",
  "connect.source": d => `${{add: "set up", edit: "changed", remove: "removed"}[d.change] || "changed"} the connected source “${d.name}”`,
  "passkey.add": d => `added the passkey “${d.name}”`,
  "passkey.remove": d => `removed the passkey “${d.name}”`,
  "oidc.link": d => d.username ? `linked the sign-in identity “${d.name}” to ${d.username}` : `linked the sign-in identity “${d.name}”`,   // (#1109)
  "oidc.unlink": d => d.username ? `unlinked the sign-in identity “${d.name}” from ${d.username}` : `unlinked the sign-in identity “${d.name}”`,
  // notifications (#1130): turned on or off for a profile; the server's test, its token, and one that never went through
  notify: d => d.kind === "refills_named" ? `turned ${d.on ? "on" : "off"} the medication's name in notifications of supply running low`
    : `turned ${d.on ? "on" : "off"} notifications of ${({doses: "dose reminders", refills: "supply running low"})[d.kind] || "new records"}`,
  "notify.test": d => d.ok ? "sent a test notification" : `couldn't send a test notification (${d.why})`,
  "notify.token": d => d.change === "remove" ? "removed the notification server's access token" : "saved the notification server's access token",
  "notify.topic": () => "made a new notification topic of their own",
  "diagnostic": () => "made a diagnostic report",   // (#1118) never what it said
  "notify.fail": d => `couldn't send a notification of ${({doses: "a dose due", refills: "a supply running low"})[d.kind] || "new records"} after ${d.tries} tries (${d.why})`,
  "settings.require_2fa": d => d.on ? "required two-factor sign-in for everyone" : "stopped requiring two-factor sign-in",
  "account.remove": d => `removed the account ${d.username}` +
    (d.handed_over && d.handed_over.length ? `, handing ${d.handed_over.join(", ")} to someone else` : ""),
  "profile.repair": d => `made ${d.username} owner of “${d.name}”, which had no active owner`,
  "profile.delete": d => `deleted the profile “${d.name}”${d.members > 1 ? ` (shared with ${d.members - 1} other${d.members > 2 ? "s" : ""})` : ""}`,
  "labmap.change": d => d.kept ? `kept the lab name match for “${d.name}” → ${d.to ? `“${d.to}”` : "its own series"}`   // Keep (#575)
    : `changed the lab name match for “${d.name}” from ${d.from ? `“${d.from}”` : "its own series"} to ${d.to ? `“${d.to}”` : "its own series"}`,
  "labmap.remove": d => `removed the lab name match for “${d.name}”${d.target ? ` (to “${d.target}”)` : ""}`,
  "labmap.undo": d => `undid a change to the lab name match for “${d.name}”, back to ${d.target ? `“${d.target}”` : "its own series"}`,   // (#1114)
  // backups (#200): made (Back up now, or the schedule), checked, failing, the schedule changed
  "backup.create": d => `made a backup${d.origin === "update" ? " before updating" : ""}, ${d.name}` + (d.removed ? `, removing ${d.removed} older one${d.removed === 1 ? "" : "s"}` : ""),
  "backup.check": d => `checked the backup ${d.name}: ${d.ok ? "good" : "not good"}`,
  "backup.fail": d => `couldn't make a backup (${d.error})`,
  "backup.schedule": d => d.schedule === "off" ? "turned off scheduled backups" : `scheduled backups ${d.schedule}, keeping the newest ${d.keep}`,
  "backup.restore": d => `restored the backup ${d.name}` + (d.rollback ? ", going back from an update" : ""),   // by the command line (#1522); restore --rollback (#1598)
  "backup.replaced": d => `deleted ${/^watch-restored-/.test(d.name) ? "the phone and watch data a restore left to move in" : "what a restore replaced"}, ${d.name}` + (d.days != null ? `, ${d.days} day${d.days === 1 ? "" : "s"} after the restore` : ""),   // (#603)
  // off-site copies (#156): sent, checked, brought back, deleted by the schedule, failing, gone missing (offsite_jobs.py);
  // tested, set up or changed, a recovery phrase, how often and how long, one deleted, turned off (routes_offsite.py)
  "offsite.upload": d => `sent an off-site copy of ${d.name}`,
  "offsite.check": d => `checked the off-site copy of ${d.name}: ${d.ok ? "good" : "not good"}`,
  "offsite.fetch": d => `brought the off-site copy of ${d.name} back as a backup on this server`,
  "offsite.prune": d => `deleted ${d.deleted} old off-site cop${d.deleted === 1 ? "y" : "ies"}`,
  "offsite.fail": d => `couldn't send an off-site copy (${d.error})`,
  "offsite.missing": d => `found ${d.n} off-site cop${d.n === 1 ? "y" : "ies"} gone from the storage`,
  "offsite.test": d => `tested off-site storage at ${d.host}: ${d.ok ? "passed" : "failed"}`,
  "offsite.configure": d => `${d.first ? "set up" : "changed"} off-site copies at ${d.host}`,
  "offsite.phrase": d => d.first ? "made the recovery phrase for off-site copies" : "made a new recovery phrase for off-site copies",
  "offsite.policy": () => "changed how often off-site copies are sent, checked or kept",
  "offsite.delete": d => `deleted the off-site copy of ${d.name}`,
  "offsite.off": d => "turned off off-site copies" + (d.deleted > 0 ? `, deleting ${d.deleted} cop${d.deleted === 1 ? "y" : "ies"} there` : ""),
  // one-click updates (#1598): asked for and cancelled by an admin; how each ended, by the updater
  "update.request": d => `asked to update Sanguity from ${d.from} to ${d.to}`,
  "update.cancel": d => `cancelled the update from ${d.from} to ${d.to}`,
  "update.done": d => `updated Sanguity from ${d.from} to ${d.to}` + (d.backup ? `, after making the backup ${d.backup}` : ""),
  "update.rollback": d => `went back to ${d.from} because the update to ${d.to} didn't start properly` + (d.why ? `: ${d.why}` : ""),
  "update.fail": d => `couldn't update Sanguity from ${d.from} to ${d.to}` + (d.why ? `: ${d.why}` : ""),
  "update.stuck": d => `couldn't update Sanguity from ${d.from} to ${d.to}, nor go back: it needs finishing by hand`,
  // the provider directory's lists read by the server (#992): each list's count, or why it wasn't read
  "directory.update": d => {
    const name = id => ({"epic-brands": "Epic's", "oracle-millennium": "Oracle Health's"})[id] || id;
    return "read the provider directory's lists (" + [...Object.entries(d.read || {}).map(([id, n]) => `${name(id)}: ${n.toLocaleString("en-US")} entries`),
      ...Object.entries(d.failed || {}).map(([id, why]) => `${name(id)} not read: ${why}`)].join("; ") + ")";
  },
  // a text recognition language added or removed (#1129)
  "ocr.language": d => `${{imported: "imported", downloaded: "downloaded", removed: "removed"}[d.how] || "changed"} the text recognition language ${d.name} (${d.code})`,
  // records saved before #1022 that start-up couldn't key as they are now (#1044): left as they were, tried again
  "records.rekey": d => `couldn't key ${(d.left || []).length} older record${(d.left || []).length === 1 ? "" : "s"} as they are now, so left them as they were: ${(d.left || []).join(", ")}`,
  // the copies #1022's bug made, one record each once keyed alike (#1068): the latest kept
  "records.copies": d => `made older copies of a connected source's changed records one record each, the latest kept: ${d.events || 0} record${d.events === 1 ? "" : "s"}, ${d.results || 0} lab result${d.results === 1 ? "" : "s"} and ${d.entries || 0} list entr${d.entries === 1 ? "y" : "ies"} removed, ${d.marks || 0} Costs mark${d.marks === 1 ? "" : "s"} moved`,
};
const FILTERS = [["", "Everything"], ["view", "Opened the records"], ["document", "Opened documents"],
  ["share", "Sharing"], ["unshare", "Removed access"], ["rename", "Renames"], ["import", "Imports"], ["reload", "Reloads"],
  ["export", "Exports"], ["upload", "Uploads"], ["discard", "Cancelled imports"], ["undo", "Undone imports"], ["edit", "Edits"],
  ["outside", "Outside connections"], ["settings", "Settings"], ["connect", "Connected sources"], ["calendar", "Calendar feeds"],
  ["journal", "Journal"], ["summary", "Visit summaries"], ["emergency", "Emergency cards"], ["source", "Renamed imports"], ["link", "Share links"], ["insurance", "Insurance cards"],
  ["documents", "Documents added, changed, linked or deleted"]];
/* (#1687) the kinds in a few groups, each chosen whole (GET …/activity?group=) or by one of its kinds above; the same
   groups as the server's activity.FILTER_GROUPS, each of a profile's kinds in one */
const ACT_GROUPS = [["records", "Records", ["view", "document", "edit", "journal", "family", "labmap", "insurance", "followup", "request", "prep"]],
  ["imports", "Imports and downloads", ["import", "reload", "upload", "discard", "undo", "source", "export", "summary", "emergency", "documents"]],
  ["medications", "Medications", ["medication"]],
  ["settings", "Settings and the profile", ["create", "rename", "settings", "notify", "watch.secret"]],
  ["sharing", "Sharing and connections", ["share", "unshare", "link", "calendar", "outside", "outside.cleared", "connect", "disconnect"]]];
const describe = e => (WHAT[e.action] || (() => e.action))(e.detail || {}, e);
function activityRows(list) {
  return list.map(e => el("tr", {},
    el("td", {class: "when"}, ...whenParts(e.at)), el("td", {text: e.actor + (e.actor_removed ? " (removed)" : "")}), el("td", {text: describe(e)}),
    el("td", {class: "muted"}, ...addressBreaks(e.ip || ""))));
}
/* when, its date and its time each kept whole, the line breaking between them only where it doesn't fit (app.css,
   #528: kept on one line, at tablet widths What was squeezed to a word a line) */
const whenParts = t => { const s = when(t), h = fmtTime(t * 1000), i = s.endsWith(h) ? s.length - h.length : 0;
  return i ? [el("span", {text: s.slice(0, i).trimEnd()}), " ", el("span", {text: h})] : [el("span", {text: s})]; };
/* an address, able to break after each colon of an IPv6 one, and nowhere else (app.css, #524: "127.0.0." / "1") */
const addressBreaks = ip => ip.split(/(?<=:)/).flatMap((p, i) => i ? [el("wbr"), p] : [p]);
/* a log that opens on demand (or at once, with open): newest first, filtered by person (profile logs) and kind,
   older entries on request */
function activityPanel(path, members, {open = false, cs = false} = {}) {   // cs: connected sources on (#1096): their kind offered
  const box = el("div", {class: "activity", hidden: true});
  const who = members ? el("select", {"aria-label": "Person"}, el("option", {value: "", text: "Everyone"}),
    ...members.map(m => el("option", {value: m.user_id, text: m.username}))) : null;
  const kinds = FILTERS.filter(([v]) => v && (cs || v !== "connect"));
  const what = members ? el("select", {"aria-label": "Kind of activity"}, el("option", {value: "", text: FILTERS[0][1]}),
    ...ACT_GROUPS.map(([g, label, of]) => el("optgroup", {label}, el("option", {value: `group:${g}`, text: `${label} (all)`}),
      ...kinds.filter(([v]) => of.includes(v)).map(([v, t]) => el("option", {value: v, text: t}))))) : null;
  const tbody = el("tbody"), more = el("button", {class: "btn small", type: "button", text: "Show older", hidden: true});
  let oldest = null;
  async function load(reset) {
    const q = new URLSearchParams({limit: 50});
    if (who && who.value) q.set("actor", who.value);
    if (what && what.value) q.set(what.value.startsWith("group:") ? "group" : "action", what.value.replace(/^group:/, ""));
    if (!reset && oldest) q.set("before", oldest);
    const list = await call(`${path}?${q}`);
    if (reset) tbody.replaceChildren();
    tbody.append(...activityRows(list));
    if (reset && !list.length) tbody.append(el("tr", {}, el("td", {colspan: 4, class: "muted", text: "Nothing yet."})));
    oldest = list.length ? list[list.length - 1].id : oldest;
    more.hidden = list.length < 50;
  }
  for (const s of [who, what]) if (s) s.onchange = () => load(true);
  more.onclick = () => load(false);
  box.append(...(members ? [el("div", {class: "row"}, who, what)] : []),
    el("table", {class: "tbl"}, el("thead", {}, el("tr", {}, ...["When", "Who", "What", "Address"].map(h => el("th", {text: h})))), tbody), more);
  const toggle = el("button", {class: "btn small", type: "button", text: "Activity", "aria-expanded": "false",
    onclick: async () => { box.hidden = !box.hidden; toggle.setAttribute("aria-expanded", !box.hidden); if (!box.hidden) await load(true); }});
  if (open) { toggle.hidden = true; box.hidden = false; load(true); }
  return el("div", {class: "activity-wrap"}, toggle, box);
}
