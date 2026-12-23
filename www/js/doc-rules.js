/* Sanguity · the profile's document rules (#1402, documents 4): the Profile page's Document rules card (#docrules,
   sharing.html), part Dashboard and labs. Each rule is the profile's own (server/docrules.py, its routes
   server/routes_docrules.py): "when the text or file name has [any of these words | all of these words | this phrase]
   ___, add tags ___, set Kind ___, set From ___", run on the server in the order listed on each document as it's added
   and again once its text is read; what a person set by hand is never changed by one. The card lists them in that
   order, each headed by what it looks for and saying in a sentence what it does, from the profile's tags and Kinds as
   the server lists them (GET …/doc-rules reads only the rules and tags, never the records). Viewers see the list,
   without controls.

   Owners and editors make one (New rule), change one (Edit: the form in its place), move it up or down the order, and
   delete one, asked first ("What it set on documents stays as it is.": there's no Undo). While the form is open the
   other rules' buttons are put away, so nothing drawn again takes its words; words typed in it mark the card
   (data-dirty), so the group's bar offers Save and Discard for them, the sidebar marks the group, and leaving the page
   or picking another profile asks first (sidebar.js). Save rule sends only what's set (a change: only what changed);
   what the server refuses is said in its own words, under the card, the form kept as typed.

   Making or changing a rule runs it on no document already here: Apply to existing documents… does, on every one (the
   rule on or off), said first ("It would tag 14 documents."), then asked; applied, a toast with an Undo, which puts back
   only what's still as the rule left it (the server's: a document someone changed since is left as it is, and said).

   drawDocRules(p): the card, drawn for the profile shown (settings.js setShow, and sharing.js each time its group is
   opened), never over words typed for the same profile. drSave() and drDiscard(): the form's Save rule and Cancel, the
   group bar's Save and Discard (sharing.js). Plain script; all files share one scope. */
"use strict";
let DR_P = null, DR_OPEN = null, DR_AT = 0;   // the profile drawn; the form open ("new", or the id of the rule it changes); where the row acted on was

async function drCall(path, method = "GET", body) {
  const r = await api(path, {method, body: body === undefined ? undefined : JSON.stringify(body)});
  // (#1400) a change refused because the sign-in ended: said, the page kept with what's typed; a read has nothing to keep
  if (r.status === 401 && method !== "GET") throw Object.assign(new Error("Your sign-in has ended."), {status: 401});
  if (r.status === 401) { location.replace("login.html"); throw new Error("signed out"); }
  const j = await r.json().catch(() => ({}));
  if (!r.ok) throw Object.assign(new Error(typeof j.detail === "string" ? j.detail : `${r.status} ${r.statusText}`), {status: r.status});
  return j;
}
/* the words of a rule, as the card and its questions say them (the Copy of plan documents-4) */
const drWhere = field => field === "text" ? "the text" : field === "name" ? "the file name" : "the text or file name";
const drWhat = r => r.match === "phrase" ? `“${r.words}”` : `${r.match === "all" ? "all" : "any"} of: ${r.words}`;
const drHead = r => `When ${drWhere(r.field)} has ${drWhat(r)}`;
const drList = parts => parts.length > 1 ? parts.slice(0, -1).join(", ") + " and " + parts.at(-1) : parts[0] || "";
const drDocs = n => n === 1 ? "1 document" : `${(+n || 0).toLocaleString("en-US")} documents`;
/* what a rule does, one sentence: "Adds the tag Insurance, sets Kind to Insurance and sets From to Example Health Plan.";
   tagOf and kindOf: the profile's tags and the Kinds by id. A rule whose tags were all deleted, setting nothing else,
   says so */
function drDoes(r, tagOf, kindOf) {
  const tags = (r.tags || []).map(t => tagOf.get(t)?.name).filter(Boolean);
  const parts = [tags.length === 1 ? `adds the tag ${tags[0]}` : tags.length ? `adds the tags ${tags.join(", ")}` : null,
    r.kind ? `sets Kind to ${kindOf.get(r.kind) || r.kind}` : null, r.from ? `sets From to ${r.from}` : null].filter(Boolean);
  if (!parts.length) return "Does nothing now: its tags were deleted.";
  const s = drList(parts);
  return s[0].toUpperCase() + s.slice(1) + ".";
}

/* the card for profile p, from outside (settings.js, sharing.js): its form put away, unless it holds words typed for p */
function drawDocRules(p) {
  if (DR_P && DR_P.id === p.id && $("#docrules")?.hasAttribute("data-dirty")) return Promise.resolve();
  DR_OPEN = null;
  return drDraw(p);
}
/* the card drawn as the server has it now; focus, what takes focus then: "new" New rule, "form" the form's first field,
   a rule's id and a control's letter ("12e" Edit, "12u" Move up, "12d" Move down, "12a" Apply, "12x" Delete), "gone" near where a
   deleted rule was. The form open (DR_OPEN) is drawn again as it is, its words kept */
async function drDraw(p, focus) {
  DR_P = p;
  const card = $("#docrules"), body = $("#docrulesBody"), msg = $("#docrulesMsg");
  if (!card) return;
  card.hidden = false;
  let d;
  try { d = await drCall(`profiles/${p.id}/doc-rules`); }
  catch (e) { body.replaceChildren(); sayIn(msg, e.message, true); return; }
  if (DR_P !== p) return;
  const rules = Array.isArray(d.rules) ? d.rules : [], tags = Array.isArray(d.tags) ? d.tags : [], kinds = Array.isArray(d.kinds) ? d.kinds : [];
  const tagOf = new Map(tags.map(t => [t.id, t])), kindOf = new Map(kinds.map(k => [k.id, k.name]));
  const edit = p.role === "owner" || p.role === "editor";
  if (DR_OPEN != null && DR_OPEN !== "new" && !rules.some(r => r.id === DR_OPEN)) DR_OPEN = null;   // (deleted elsewhere since)
  if (!edit) DR_OPEN = null;
  const open = DR_OPEN;
  const was = $("#drForm"), keep = was && was.sgFor === `${p.id}:${open}` && card.hasAttribute("data-dirty") ? was : null;
  if (open == null || !keep) card.removeAttribute("data-dirty");
  const form = open == null ? null : keep || drForm(p, open === "new" ? null : rules.find(r => r.id === open), tags, kinds);
  // (another profile shown since, settings.js's PID: not drawn again, which would show this one in its place; what's
  // answered said in a toast with this one's name, #367)
  const here = () => PID === p.id, theirs = () => here() ? "" : `${p.name}: `;
  const say = (text, bad) => { if (here()) sayIn(msg, text, bad); else toast(theirs() + text); };
  // a change: made, the card drawn again as it is now, and only then said (what's said is what's shown)
  const act = async (f, run) => {
    let err = null;
    try { await run(); } catch (e) {
      // (#1400) not drawn again: that would read the rules, and leave the page
      if (e.status === 401) { if (here()) sayIn(msg, signedOutSaid("try again."), true); else signedOutToast(); return false; }
      err = e.message;
    }
    if (here()) await drDraw(p, f);
    if (err) say(err, true);
    return !err;
  };

  const row = (r, i) => {
    if (r.id === open) return form;
    const hd = "dr" + r.id;
    const words = present(el("h3", {class: "sub", id: hd, text: drHead(r)}), el("p", {class: "dr-does", text: drDoes(r, tagOf, kindOf)}),
      r.on === false ? el("p", {class: "dr-off", text: "Off: it doesn't run on documents added."}) : null);
    if (!edit || open != null) return setRow(words, null, {tag: "section", "aria-labelledby": hd, "data-docrule": r.id});
    const btn = (text, label, key, run) => el("button", {class: "btn", type: "button", text, "aria-label": label, "data-act": key, onclick: run});
    const move = (to, said) => act(`${r.id}${to === "up" ? "u" : "d"}`, async () => {
      await drCall(`profiles/${p.id}/doc-rules/${r.id}`, "PUT", {move: to});
      say(said);
    });
    return setRow(words, el("div", {class: "acts", onclick: () => { DR_AT = i; }},
      btn("Edit", `Edit ${r.label}`, "e", () => { DR_OPEN = r.id; sayIn(msg, ""); drDraw(p, "form"); }),
      // (each named as it reads, then whose: WCAG 2.5.3's label in its name, as "Mark done: …")
      i > 0 ? btn("Move up", `Move up: ${r.label}`, "u", () => move("up", "Moved up.")) : null,
      i < rules.length - 1 ? btn("Move down", `Move down: ${r.label}`, "d", () => move("down", "Moved down.")) : null,
      btn("Apply to existing documents…", `Apply to existing documents: ${r.label}`, "a", ev => drApply(p, r, ev.currentTarget)),
      btn("Delete", `Delete ${r.label}`, "x", async () => {
        if (!await ask({title: "Delete this rule?", message: "What it set on documents stays as it is.", action: "Delete rule", danger: true})) return;
        await act("gone", async () => {
          await drCall(`profiles/${p.id}/doc-rules/${r.id}`, "DELETE");
          say("Deleted.");
        });
      })), {tag: "section", "aria-labelledby": hd, "data-docrule": r.id});
  };
  const list = rules.length ? el("div", {id: "docRuleList"}, ...rules.map(row))
    : el("p", {class: "hint", text: edit ? "No rules yet. Make one with New rule." : "No rules yet."});
  const tail = !edit ? null : open === "new" ? form : open == null
    ? el("button", {class: "btn", type: "button", id: "drNew", text: "New rule", onclick: () => { DR_OPEN = "new"; sayIn(msg, ""); drDraw(p, "form"); }}) : null;
  body.replaceChildren(...present(list, tail));

  if (focus === "new") $("#drNew")?.focus();
  else if (focus === "form") $("#drLook")?.focus();
  else if (focus != null) {
    const rows = [...body.querySelectorAll("[data-docrule]")];
    const m = /^(\d+)([eudax])$/.exec(String(focus));
    const at = m ? rows.find(x => x.dataset.docrule === m[1]) : null;
    // a move's own button, else its other one (first or last now), else its Edit
    const to = at && (at.querySelector(`[data-act="${m[2]}"]`) || (m[2] === "u" || m[2] === "d" ? at.querySelector(`[data-act="${m[2] === "u" ? "d" : "u"}"]`) : null)
      || at.querySelector('[data-act="e"]'));
    if (to) to.focus({preventScroll: true});
    else focusNear(rows, Math.min(DR_AT, rows.length), '[data-act="e"]', $("#drNew") || $("#docrulesHd"));
  }
}

/* what Has “Any of these words” does with more than one word, said in the words typed (each once, capitals ignored, as
   the server matches them); "" for one word, or another Has */
function drAnySaid(match, typed) {
  const seen = new Map();
  for (const w of match === "any" ? typed.match(/[\p{L}\p{N}]+/gu) || [] : []) if (!seen.has(w.toLowerCase())) seen.set(w.toLowerCase(), w);
  return seen.size > 1 ? `Matches a document with any one of these: ${[...seen.values()].join(", ")}. For the whole name, choose This phrase.` : "";
}

/* the form, New rule's (rule null) or Edit's (filled as the rule is kept): Look in, Has, Words, Add tags (the profile's,
   a checkbox each), Set Kind, Set From, On; Save rule and Cancel. Words typed mark the card changed */
function drForm(p, rule, tags, kinds) {
  const field = (label, ctl, ...more) => el("div", {class: "dr-f"}, el("label", {for: ctl.id, text: label}), ctl, ...more);
  const select = (id, opts, value) => { const s = el("select", {id}, ...opts.map(([v, t]) => el("option", {value: v, text: t}))); s.value = value; return s; };
  const look = select("drLook", [["either", "The text or file name"], ["text", "The text"], ["name", "The file name"]], rule?.field || "either");
  const match = select("drMatch", [["any", "Any of these words"], ["all", "All of these words"], ["phrase", "This phrase"]], rule?.match || "any");
  const words = el("input", {type: "text", id: "drWords", maxlength: "200", autocomplete: "off", spellcheck: "false", "aria-describedby": "drWordsHint"});
  words.value = rule?.words || "";
  const any = el("p", {class: "hint dr-any", id: "drAny"});
  let anyTimer = null;
  // shown at once; announced after a pause, not at each key
  const sayAny = () => {
    const t = drAnySaid(match.value, words.value);
    if (any.textContent === t) return;
    any.textContent = t;
    clearTimeout(anyTimer);
    anyTimer = setTimeout(() => { if (any.isConnected) announce(any.textContent); }, 1000);
  };
  words.addEventListener("input", sayAny);
  match.addEventListener("change", sayAny);
  sayAny();
  const had = new Set(rule?.tags || []);
  const picks = tags.length ? el("div", {class: "tag-picks"}, ...tags.map(t => el("label", {class: "check"},
    el("input", {type: "checkbox", class: "dr-tag", id: "drTag" + t.id, value: String(t.id), checked: had.has(t.id) || null}), docTagChip(t))))
    : el("p", {class: "hint", text: "No tags yet: make them under Document tags."});
  const kind = select("drKind", [["", "Leave as it is"], ...kinds.map(k => [k.id, k.name])], rule?.kind || "");
  const from = el("input", {type: "text", id: "drFrom", maxlength: "200", autocomplete: "off"});
  from.value = rule?.from || "";
  const on = el("input", {type: "checkbox", id: "drOn", checked: !rule || rule.on !== false || null});
  const form = el("form", {id: "drForm", class: "dr-form", "aria-labelledby": "drFormHd", onsubmit: ev => { ev.preventDefault(); drSave(); }},
    el("h3", {class: "sub", id: "drFormHd", text: rule ? "Edit rule" : "New rule"}),
    el("div", {class: "dr-fields"}, field("Look in", look), field("Has", match),
      field("Words", words, el("p", {class: "hint", id: "drWordsHint", text: "Whole words, capitals ignored: “shield” doesn't find “shields”."}), any)),
    el("fieldset", {class: "dr-tags"}, el("legend", {text: "Add tags"}), picks),
    el("div", {class: "dr-fields"}, field("Set Kind", kind), field("Set From", from)),
    el("label", {class: "check dr-on"}, on, "On: runs on each document added"),
    el("div", {class: "row"}, el("button", {class: "btn primary", type: "submit", text: "Save rule"}),
      el("button", {class: "btn", type: "button", text: "Cancel", onclick: () => drDiscard()})));
  const changed = () => $("#docrules").setAttribute("data-dirty", 1);
  form.addEventListener("input", changed);
  form.addEventListener("change", changed);
  form.sgRule = rule || null;
  form.sgFor = `${p.id}:${rule ? rule.id : "new"}`;
  return form;
}

/* the form saved (Save rule, the group bar's Save): a new rule with what's set, a change with what changed (nothing
   changed: put away as Cancel does, nothing sent). While it's sent the form takes nothing typed (inert), so no word is
   typed only to be let go. Saved: the card drawn again, "Saved.", focus on the rule's Edit; refused: said under the
   card, the form kept as typed. Another profile shown by the answer, or the card drawn again without this form (the
   group bar's Discard): what's there now isn't this form's, so its words, its mark and the form open are left as they
   are, and "Saved." goes in a toast with the profile's name. -> whether it was saved */
async function drSave() {
  const f = $("#drForm"), p = DR_P, msg = $("#docrulesMsg");
  if (!f || !p || f.getAttribute("aria-busy") === "true") return false;
  const was = f.sgRule;
  const v = {match: $("#drMatch").value, field: $("#drLook").value, words: $("#drWords").value, kind: $("#drKind").value, from: $("#drFrom").value,
    on: $("#drOn").checked, tags: [...f.querySelectorAll(".dr-tag:checked")].map(x => +x.value)};
  const same = (a, b) => [...a].sort((x, y) => x - y).join() === [...b].sort((x, y) => x - y).join();
  const send = !was ? Object.fromEntries(Object.entries(v).filter(([k, x]) => k === "on" || (Array.isArray(x) ? x.length : x !== "")))
    : Object.fromEntries(Object.entries(v).filter(([k, x]) => k === "tags" ? !same(x, was.tags || []) : x !== (k === "on" ? was.on !== false : was[k] ?? "")));
  if (was && !Object.keys(send).length) { await drDiscard(); return true; }
  const had = f.contains(document.activeElement) ? document.activeElement : null;   // (inert, it loses focus: given back if refused)
  const sending = on => { f.inert = on; if (on) f.setAttribute("aria-busy", "true"); else f.removeAttribute("aria-busy"); };
  sending(true);
  let got;
  try { got = await drCall(was ? `profiles/${p.id}/doc-rules/${was.id}` : `profiles/${p.id}/doc-rules`, was ? "PUT" : "POST", send); }
  catch (e) {
    sending(false);
    const why = e.status === 401 ? signedOutSaid("press Save rule again: what you typed is still here.") : e.message;   // (#1400)
    if (PID === p.id && DR_P === p && f.isConnected) { sayIn(msg, why, true); if (had?.isConnected) had.focus(); }
    else toast(`${p.name}: ${e.message}`);
    return false;
  }
  sending(false);
  if (PID !== p.id || DR_P !== p || !f.isConnected) { toast(`${p.name}: Saved.`); return true; }
  const id = was ? was.id : (Array.isArray(got.rules) ? got.rules.at(-1)?.id : null);
  DR_OPEN = null;
  $("#docrules").removeAttribute("data-dirty");
  await drDraw(p, id != null ? id + "e" : "new");
  sayIn(msg, "Saved.");
  return true;
}
/* the form put away, its words let go (Cancel, the group bar's Discard): the card drawn again, focus on what opened it,
   and what was said under it (a refusal of those words) gone with them */
function drDiscard() {
  const open = DR_OPEN;
  DR_OPEN = null;
  $("#docrules")?.removeAttribute("data-dirty");
  sayIn($("#docrulesMsg"), "");
  if (DR_P) return drDraw(DR_P, open === "new" || open == null ? "new" : open + "e");
}

/* Apply to existing documents… (rule r, its button btn): what it would change asked of the server first (nothing
   written); none, said under the card; else asked, in words, then applied, "Changed 14 documents." in a toast with
   Undo (its undo: the server's, signed; it puts back only what's still as the rule left it). Focus stays on the button */
function drWould(w) {
  const n = x => (+x || 0).toLocaleString("en-US");
  const parts = [w.tags ? ["tag", `tag ${n(w.tags)}`, `It would tag ${drDocs(w.tags)}.`] : null,
    w.kind ? ["kind", `set the Kind of ${n(w.kind)}`, `It would set the Kind of ${drDocs(w.kind)}.`] : null,
    w.from ? ["from", `set From on ${n(w.from)}`, `It would set From on ${drDocs(w.from)}.`] : null].filter(Boolean);
  return parts.length === 1 ? parts[0][2] : `It would change ${drDocs(w.docs)}: ${drList(parts.map(x => x[1]))}.`;
}
function drUndone(u) {
  const r = +u.restored || 0, k = +u.kept || 0;
  const kept = k ? `${drDocs(k)} changed since ${k === 1 ? "was left as it is" : "were left as they are"}.` : "";
  if (!r) return kept ? `Nothing was undone: ${kept}` : "Nothing was undone.";
  return `Undone: ${drDocs(r)} back as ${r === 1 ? "it was" : "they were"}.` + (kept ? " " + kept : "");
}
async function drApply(p, r, btn) {
  if (btn.getAttribute("aria-disabled") === "true") return;
  const msg = $("#docrulesMsg"), here = () => PID === p.id;
  const say = (text, bad) => { if (here()) sayIn(msg, text, bad); else toast(`${p.name}: ${text}`); };
  const refused = e => say(e.status === 401 && here() ? signedOutSaid("try again.") : e.message, true);   // (#1400)
  const busy = on => { for (const a of ["aria-disabled", "aria-busy"]) if (on) btn.setAttribute(a, "true"); else btn.removeAttribute(a); };
  const run = async dry => {
    busy(true);
    try { return await drCall(`profiles/${p.id}/doc-rules/${r.id}/apply`, "POST", dry ? {dry, titles: true} : {dry}); }
    catch (e) { refused(e); return null; }
    finally { busy(false); }
  };
  const d = await run(true);
  if (!d) return;
  const w = d.would || {};
  if (!w.docs) { say("No document would change: none has its words, or each one that has them is set already."); return; }
  const titles = Array.isArray(d.titles) ? d.titles : [], more = w.docs - titles.length;
  const named = titles.length ? el("ul", {class: "dr-named"}, ...titles.map(t => el("li", {text: t})),
    more > 0 ? el("li", {text: `and ${more.toLocaleString("en-US")} more`}) : null) : null;
  if (!await ask({title: `Apply “${r.label}” to existing documents?`, message: drWould(w) + " What someone set by hand stays as it is.", extra: named, action: "Apply"})) return;
  const got = await run(false);
  if (!got) return;
  const text = `Changed ${drDocs(got.changed)}.`;
  if (here()) sayIn(msg, text, false, {say: false});   // (the toast says it, #263)
  toast((here() ? "" : `${p.name}: `) + text, got.changed && got.undo ? {action: "Undo", timeout: 10000, onAction: async () => {
    let u;
    try { u = await drCall(`profiles/${p.id}/doc-rules/${r.id}/undo`, "POST", {undo: got.undo}); }
    catch (e) { refused(e); return false; }   // (the toast stays, its Undo to try again)
    say(drUndone(u));
  }} : {});
}
