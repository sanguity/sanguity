/* Sanguity · the profile's document rules (#1402, documents 4): the Profile page's Document rules card (#docrules,
   sharing.html), part Dashboard and labs. Each rule is the profile's own (server/docrules.py, its routes
   server/routes_docrules.py): "when the text or file name has [any of these words | all of these words | this phrase]
   ___, add tags ___, set Kind ___, set From ___", run on the server in the order listed on each document as it's added
   and again once its text is read; what a person set by hand is never changed by one. The card lists them in that
   order, each headed by what it looks for and saying in a sentence what it does, from the profile's tags and Kinds as
   the server lists them (GET …/doc-rules reads only the rules and tags, never the records). Viewers see the list,
   without controls. What the server refuses is said in its own words, under the card.

   drawDocRules(p): the card, drawn for the profile shown (settings.js setShow, and sharing.js each time its group is
   opened). Plain script; all files share one scope. */
"use strict";
let DR_P = null;   // the profile drawn

async function drCall(path, method = "GET", body) {
  const r = await api(path, {method, body: body === undefined ? undefined : JSON.stringify(body)});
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

async function drawDocRules(p) {
  DR_P = p;
  const card = $("#docrules"), body = $("#docrulesBody"), msg = $("#docrulesMsg");
  if (!card) return;
  card.hidden = false;
  let d;
  try { d = await drCall(`profiles/${p.id}/doc-rules`); }
  catch (e) { body.replaceChildren(); sayIn(msg, e.message, true); return; }
  if (DR_P !== p) return;
  const rules = Array.isArray(d.rules) ? d.rules : [];
  const tagOf = new Map((Array.isArray(d.tags) ? d.tags : []).map(t => [t.id, t]));
  const kindOf = new Map((Array.isArray(d.kinds) ? d.kinds : []).map(k => [k.id, k.name]));
  const row = r => {
    const hd = "dr" + r.id;
    const words = [el("h3", {class: "sub", id: hd, text: drHead(r)}), el("p", {class: "dr-does", text: drDoes(r, tagOf, kindOf)}),
      r.on === false ? el("p", {class: "dr-off", text: "Off: it doesn't run on documents added."}) : null];
    return setRow(present(...words), null, {tag: "section", "aria-labelledby": hd, "data-docrule": r.id});
  };
  body.replaceChildren(rules.length ? el("div", {id: "docRuleList"}, ...rules.map(row)) : el("p", {class: "hint", text: "No rules yet."}));
}
