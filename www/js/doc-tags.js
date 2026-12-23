/* Sanguity · the profile's document tags (#1401, documents 3): the Profile page's Document tags card (#doctags,
   sharing.html), part Dashboard and labs. Each tag is the profile's own (server/doccat.py, its routes
   server/routes_doccat.py): a name, unique on the profile ignoring case, and one of twelve colours (tokens.css
   --tag-0 … --tag-11, util-app.js docTagChip). Owners and editors make one (#docTagNew: Name, Colour, Add), rename it,
   recolour it and delete it, which takes it off every document holding it, said first in a question with the number of
   documents it comes off (the list's count, lead ruling F10), and has an Undo in a toast (its restore: the tag back
   with its id on those documents; a 409 in the server's words when a tag of that name was made since). Viewers see
   the list, without controls. What the server refuses is said in its own words, under the card.

   drawDocTags(p, focus): the card, drawn for the profile shown (settings.js setShow); focus, what takes focus once
   it's drawn again ("new": the Name field; a tag's id and a control's letter, "12r" Rename, "12c" Colour, "12d"
   Delete; "gone": near where a deleted tag was). Plain script; all files share one scope. */
"use strict";
const DT_COLOURS = 12;   // doccat.COLOURS
let DT_P = null, DT_AT = 0;   // the profile drawn; where the row acted on was

async function dtCall(path, method = "GET", body) {
  const r = await api(path, {method, body: body === undefined ? undefined : JSON.stringify(body)});
  // (#1400) a change refused because the sign-in ended: said, the page kept with what's typed; a read has nothing to keep
  if (r.status === 401 && method !== "GET") throw Object.assign(new Error("Your sign-in has ended."), {status: 401});
  if (r.status === 401) { location.replace("login.html"); throw new Error("signed out"); }
  const j = await r.json().catch(() => ({}));
  if (!r.ok) throw Object.assign(new Error(typeof j.detail === "string" ? j.detail : `${r.status} ${r.statusText}`), {status: r.status});
  return j;
}
const dtDocs = n => n === 1 ? "1 document" : `${n.toLocaleString("en-US")} documents`;

/* the colour picker: a select of the twelve, "Colour 1" … "Colour 12" (the value the colour's number, 0-11) */
function dtColourSelect(id, value) {
  return el("select", {id},
    Array.from({length: DT_COLOURS}, (_, i) => el("option", {value: String(i), text: `Colour ${i + 1}`, selected: i === value || null})));
}

async function drawDocTags(p, focus) {
  DT_P = p;
  const card = $("#doctags"), body = $("#doctagsBody"), msg = $("#doctagsMsg");
  if (!card) return;
  card.hidden = false;
  let d;
  try { d = await dtCall(`profiles/${p.id}/doc-tags`); }
  catch (e) { body.replaceChildren(); sayIn(msg, e.message, true); return; }
  if (DT_P !== p) return;
  const tags = Array.isArray(d.tags) ? d.tags : [];
  const edit = p.role === "owner" || p.role === "editor";
  // (another profile shown since, settings.js's PID: not drawn again, which would show this one in its place; what's
  // answered said in a toast with this one's name, #367)
  const here = () => PID === p.id, again = f => here() ? drawDocTags(p, f) : null, theirs = () => here() ? "" : `${p.name}: `;
  const say = (text, bad) => { if (here()) sayIn(msg, text, bad); else toast(theirs() + text); };
  // a change: made, the list drawn again as it is now, and only then said (what's said is what's shown)
  const act = async (f, run, redo = "try again.") => {
    let got, err = null;
    try { got = await run(); } catch (e) {
      // (#1400) not drawn again: that would read the tags, and leave the page with what's typed
      if (e.status === 401) { if (here()) sayIn(msg, signedOutSaid(redo), true); else signedOutToast(); return null; }
      err = e.message;
    }
    await again(f);
    if (err) say(err, true);
    return err ? null : got;
  };

  const row = (t, i) => {
    const hd = "dt" + t.id;
    const count = el("p", {class: "muted", text: t.count ? `On ${dtDocs(t.count)}` : "Not on any document"});
    const head = el("h3", {class: "sub", id: hd}, docTagChip(t));
    if (!edit) return setRow([head, count], null, {tag: "section", "aria-labelledby": hd, "data-doctag": t.id});
    const btn = (text, label, key, run) => el("button", {class: "btn", type: "button", text, "aria-label": label, "data-act": key, onclick: run});
    const colour = dtColourSelect("dtColour" + t.id, t.colour);
    colour.dataset.act = "c";
    colour.onchange = () => act(t.id + "c", async () => {
      try { await dtCall(`profiles/${p.id}/doc-tags/${t.id}`, "PUT", {colour: +colour.value}); }
      catch (e) { colour.value = String(t.colour); throw e; }   // (not saved: choosing it again sends it)
      say("Saved.");
    }, "choose the colour again.");
    let typed = t.name;   // a Rename refused with the card left as it is (#1400): the name typed is offered again
    const rename = btn("Rename", `Rename ${t.name}`, "r", async () => {
      const field = el("input", {type: "text", id: "dtRename", value: typed, maxlength: "60", autocomplete: "off", spellcheck: "false"});
      const yes = await ask({title: `Rename ${t.name}`, action: "Rename", field,
        message: [el("label", {for: field.id, text: "Name"}), field]});
      typed = yes ? field.value : t.name;
      if (!yes || field.value === t.name) return;
      await act(t.id + "r", async () => {
        await dtCall(`profiles/${p.id}/doc-tags/${t.id}`, "PUT", {name: field.value});
        say("Saved.");
      }, "press Rename again: what you typed is still there.");
    });
    const del = btn("Delete", `Delete ${t.name}`, "d", async () => {
      const n = +t.count || 0;
      const yes = await ask({title: `Delete the tag ${t.name}?`, action: "Delete", danger: true,
        message: n ? `It comes off ${dtDocs(n)}.` : "It isn't on any document."});
      if (!yes) return;
      const got = await act("gone", () => dtCall(`profiles/${p.id}/doc-tags/${t.id}`, "DELETE"));
      if (!got || !got.undo) return;
      const text = `Tag ${t.name} deleted.`;
      sayIn(msg, text, false, {say: false});   // (the toast says it, #263)
      toast(theirs() + text, {action: "Undo", timeout: 10000, onAction: async () => {
        await act(t.id + "d", async () => {
          await dtCall(`profiles/${p.id}/doc-tags/${t.id}/restore`, "POST", {undo: got.undo});
          say("Undone: back as it was.");
        });
      }});
    });
    return setRow([head, count], el("div", {class: "acts", onclick: () => { DT_AT = i; }}, rename,
      el("label", {class: "vh", for: colour.id, text: `Colour of ${t.name}`}), colour, del),
      {tag: "section", "aria-labelledby": hd, "data-doctag": t.id});
  };

  // the form for a new tag: Name and Colour (the first colour no tag has yet, else the next in turn), Add
  const form = !edit ? null : (() => {
    const used = new Set(tags.map(t => t.colour));
    const first = [...Array(DT_COLOURS).keys()].find(i => !used.has(i)) ?? tags.length % DT_COLOURS;
    const name = el("input", {type: "text", id: "docTagName", maxlength: "60", autocomplete: "off", spellcheck: "false", required: ""});
    const colour = dtColourSelect("docTagColour", first);
    const preview = el("span", {"aria-hidden": "true"}, docTagChip({name: "New tag", colour: first}));
    const show = () => preview.replaceChildren(docTagChip({name: name.value.trim() || "New tag", colour: +colour.value}));
    name.oninput = show; colour.onchange = show;
    return el("form", {id: "docTagNew", "aria-labelledby": "docTagNewHd", onsubmit: async ev => {
      ev.preventDefault();
      const want = name.value;
      await act("new", async () => {
        await dtCall(`profiles/${p.id}/doc-tags`, "POST", {name: want, colour: +colour.value});
        say("Saved.");
      }, "press Add again: what you typed is still here.");
    }},
      el("h3", {class: "sub", id: "docTagNewHd", text: "New tag"}),
      el("div", {class: "row"},
        el("label", {for: name.id, text: "Name"}), name,
        el("label", {for: colour.id, text: "Colour"}), colour, preview,
        el("button", {class: "btn primary", type: "submit", text: "Add"})));
  })();

  body.replaceChildren(...present(
    tags.length ? el("div", {id: "docTagList"}, ...tags.map(row))
      : el("p", {class: "hint", text: edit ? "No tags yet. Make one here, or from a document's Details." : "No tags yet."}),
    form));

  if (focus === "new") $("#docTagName")?.focus();
  else if (focus != null) {
    const rows = [...body.querySelectorAll("[data-doctag]")];
    const m = /^(\d+)([rcd])$/.exec(String(focus));
    const at = m ? rows.findIndex(r => r.dataset.doctag === m[1]) : -1;
    const to = at >= 0 ? rows[at].querySelector(`[data-act="${m[2] === "d" ? "r" : m[2]}"]`) : null;
    if (to) to.focus({preventScroll: true});
    else focusNear(rows, Math.min(DT_AT, rows.length), "button", $("#docTagName") || $("#doctagsHd"));
  }
}
