/* Sanguity · lab name matches (#1097): a test a lab names differently charted with the test the profile has already
   ("Plt Count" with "Platelet Count"). Each profile's own, kept by server/labmap.py (routes_labmaps.py): made at an
   import's review, here, or from a lab's panel on Labs (Same test as…), the same saved match wherever it's made, used
   for later imports, pulls and results typed in. A change can move the results already saved too (re-filed: the
   records keep the name their import gave them; the page charts them with the test), and every change has an Undo.
   Lab names (Labs and ranges → Names, settings.js) is another thing: it changes only how a name is shown.

   lmPick(o): the one picker, a question (util.js ask) with the profile's tests (unit beside each) and Keep as its
   own test. drawLabMatches(p): Settings → This person → Labs and ranges, the card #labmatches, with the matches an
   admin made for every profile before #927 under their own heading (#1114: the one place; Install had a page of
   them), changed there by admins, read by everyone else. lmSameAs(s): Labs' lab
   panel's Same test as… (lab-panel.js). Plain script; all files share one scope. */
"use strict";
const LM_KEEP = "";   // the picker's Keep as its own test: no test has an empty name
const lmUnit = u => u ? ` (${unitSaid(u)})` : "";   // as people write it (util-app.js, #1103)
const lmPlural = (n, w) => `${n.toLocaleString("en-US")} ${w}${n === 1 ? "" : "s"}`;
async function lmCall(path, method = "GET", body) {
  const r = await api(path, {method, body: body === undefined ? undefined : JSON.stringify(body)});
  if (r.status === 401 && method === "GET") { location.replace("login.html"); throw new Error("signed out"); }   // (a change: said, util.js SIGNED_OUT)
  const j = await r.json().catch(() => ({}));
  if (!r.ok) throw Object.assign(new Error(typeof j.detail === "string" ? j.detail : `${r.status} ${r.statusText}`), {status: r.status});
  return j;
}
/* the picker: o.title; o.name, the test as charted now (null: picked here too, Add); o.tests [{name, unit}] the
   profile's; o.current, the test it goes to now (null kept as its own, undefined none yet); o.results, how many saved
   results it covers (null: not known); o.shown(name), a test's name as the page shows it (Labs' nice, Settings' nick:
   the user's name, else Sanguity's, #1335), the option's value its name; o.named(name), o.name as said, shown's unless
   it's a name as a lab reported it (Lab name matches' Change…: never another's name for it). -> {name, target (null:
   kept as its own), move} or null if cancelled */
async function lmPick({title, name = null, tests, current, results = null, action = "Save", shown = n => n, named = shown}) {
  const id = "lmPick" + (lmPick.n = (lmPick.n || 0) + 1);
  const opt = (t, sel) => el("option", {value: t.name, text: shown(t.name) + lmUnit(t.unit), selected: sel || null});
  // (#1335) listed by the names shown, letter case aside, as they're read: the tests come by their series' names
  // ("Automated Abs Neutrophil Cnt", shown "Neutrophils (absolute)", isn't among the A's)
  const sorted = tests.map(t => ({t, k: shown(t.name).toLowerCase()})).sort((a, b) => a.k < b.k ? -1 : a.k > b.k ? 1 : 0).map(x => x.t);
  const from = name == null ? el("select", {id: id + "f"}, sorted.map(t => opt(t, false))) : null;
  const to = el("select", {id: id + "t"});
  const fill = () => {   // every test but the one it's for, then Keep as its own test
    const of = from ? from.value : name, was = to.value || (current === undefined ? null : current ?? LM_KEEP);
    to.replaceChildren(...sorted.filter(t => t.name !== of).map(t => opt(t, t.name === was)),
      el("option", {value: LM_KEEP, text: "Keep as its own test", selected: was === LM_KEEP || null}));
  };
  fill();
  if (from) from.onchange = fill;
  // the results already saved: moved too (re-filed), or left where they're charted; a list, as the others (no CSS of its own)
  const move = el("select", {id: id + "m"}, el("option", {value: "1", text: "Move them too"}), el("option", {value: "", text: "Leave them where they're charted"}));
  const saved = results == null ? "Its results already saved" : `Its ${lmPlural(results, "result")} already saved`;
  const yes = await ask({title, action, field: from || to, message: [
    from ? el("label", {for: from.id, text: "Lab name, as charted now"}) : null, from,
    el("label", {for: to.id, text: name == null ? "Same test as" : `Chart ${named(name)} with`}), to,
    results === 0 ? null : el("label", {for: move.id, text: saved}), results === 0 ? null : move,
    el("p", {class: "hint", text: "Later imports, pulls and results typed in follow it either way. Each result keeps the name its lab gave it; you can undo this."})]});
  if (!yes) return null;
  return {name: from ? from.value : name, target: to.value === LM_KEEP ? null : to.value, move: results !== 0 && !!move.value};
}
/* what a change did, in words: "“Plt Count” now goes to Platelets; its 14 saved results moved.", the test by shown's
   name for it (#1335) */
function lmSaid(name, target, moved, move, shown = n => n) {
  const goes = target == null ? `“${name}” is kept as its own test` : `“${name}” is now charted with ${shown(target)}`;
  return `${goes}${move ? `; ${lmPlural(moved, "saved result")} moved` : "; results already saved stay where they are"}.`;
}

/* ---- Settings → This person → Labs and ranges (settings.html #labmatches) */
let LM_P = null, LM_FIND = "", LM_AT = 0;   // the profile drawn; what's typed in Find; where the row acted on was
/* (#1335) the names the card names each test by (settings.js nick: NICK, the user's, and LAB_SHOWN, the records'
   Sanguity names), kept on the card as it's drawn (card.lmWith); settings.js load() draws it again with lmNamesChanged
   once they've changed since (a save in Names, its Undo), as it does a section drawn with other names (drawnWith) */
const lmNamesNow = () => JSON.stringify([NICK, LAB_SHOWN]);
function lmNamesChanged(pid) {
  const card = $("#labmatches");
  if (card && !card.hidden && LM_P && LM_P.id === pid && PID === pid && card.lmWith != null && card.lmWith !== lmNamesNow()) return drawLabMatches(LM_P);
}
async function drawLabMatches(p, focus) {
  LM_P = p;
  const card = $("#labmatches"), body = $("#labmatchesBody"), msg = $("#labmatchesMsg");
  card.hidden = false;
  const imp = $("#lmImport");
  if (imp) {
    imp.href = `import.html?profile=${p.id}`;
    const sentence = imp.closest("p");
    if (sentence) sentence.hidden = sgDemo();   // (demo mode) import.html isn't served there
  }
  let d;
  try { d = await lmCall(`profiles/${p.id}/labmaps`); }
  catch (e) { body.replaceChildren(); sayIn(msg, e.message, true); return; }
  if (LM_P !== p) return;
  const edit = d.can_change, list = d.matches, every = d.every || [];
  // (another profile shown since, settings.js's PID: not drawn again, which would show this one in its place; what's
  // answered said in a toast with this one's name, #367)
  const here = () => PID === p.id, again = f => here() ? drawLabMatches(p, f) : null, theirs = () => here() ? "" : `${p.name}: `;
  // (#1335) a change can move results from one test to another, and the records' Sanguity names with them (LAB_SHOWN:
  // lab_names' guard drops one where two series would read alike): read again, and the sections drawn with them
  // (Names' lists) drawn again, before the card is (by again, so not by load too)
  const freshNames = async () => {
    if (!here()) return;
    await loadLabNames();
    if (!here()) return;
    card.lmWith = lmNamesNow();
    await load();
  };
  // an Undo for a change just made: put back as it was, drawn again (409: changed since, said); all: one for every profile's
  const undoable = (text, change, f, all) => toast(theirs() + text, {action: "Undo", onAction: async () => {
    let err = null;
    try { await lmCall(all ? `labmaps/undo/${change}?profile=${p.id}` : `profiles/${p.id}/labmaps/undo/${change}`, "POST"); }
    catch (e) { err = e.message; }
    if (!err) await freshNames();
    await again(f);
    if (!here()) { toast(theirs() + (err || "Undone: back as it was.")); return; }
    sayIn(msg, err || "Undone: back as it was.", !!err);
  }});
  // a change: made, the list drawn again as it is now, and only then said (with its Undo), so what's said is what's
  // shown (run: -> [what's said, its change, the toast's words if not those])
  const act = async (f, all, run) => {
    let got = null, err = null;
    try { got = await run(); } catch (e) { err = e.message; }
    if (!err) await freshNames();
    await again(f);
    if (!here()) { if (err) toast(theirs() + err); else undoable(got[2] || got[0], got[1], f, all); return; }
    if (err) { sayIn(msg, err, true); return; }
    const [t, change, short] = got;
    sayIn(msg, t); undoable(short || t, change, f, all);
  };
  // (#1335) the test it's charted with by the name it's shown by (settings.js nick: the user's, else Sanguity's), its
  // series' name muted after it where the user renamed it, as Settings' lists have it (settings.js nickBeside); the
  // name it came in by (m.name) as the lab reported it
  const arrow = m => [el("span", {"aria-hidden": "true", text: " → "}), el("span", {class: "vh", text: ", "}),
    m.target == null ? "kept as its own test" : el("span", {}, el("span", {class: "vh", text: "charted with "}), nick(m.target), nickBeside(m.target))];
  const asIs = n => n;
  // (#1335) the profile's names for its tests as they are as a change is made (nick's), for what's said once it's
  // answered: in this profile's names though another is shown by then (#367; settings.js load() replaces NICK, LAB_SHOWN)
  const namesNow = () => { const k = NICK, b = LAB_SHOWN; return n => labNameShown(n, k, b); };
  const row = (m, i) => {
    const hd = "lm" + m.id;
    const who = [`From ${m.label}, ${fmtD(m.created * 1000)}${m.created_by ? `, by ${m.created_by}` : ""}`,
      m.changed ? `changed ${fmtD(m.changed * 1000)}${m.changed_by ? ` by ${m.changed_by}` : ""}` : null,
      `${lmPlural(m.imports, "import")} · ${lmPlural(m.results, "result")}`].filter(Boolean).join(" · ");
    const btn = (text, label, run) => el("button", {class: "btn small", type: "button", text, "aria-label": label, onclick: run});
    const acts = !edit ? null : m.check ? [
      btn("Keep", `Keep the match for ${m.name}`, () => act(m.id, false, async () => {
        const to = m.target == null ? "its own test" : nick(m.target), r = await lmCall(`profiles/${p.id}/labmaps/${m.id}`, "PATCH", {target: m.target, keep: true});
        return [`Kept: “${m.name}” is charted with ${to} from now on.`, r.change, "Kept the match."]; })),
      btn("Forget", `Forget the match for ${m.name}`, () => remove(m, "Forgot"))] : [
      btn("Change…", `Change the match for ${m.name}`, async () => {
        const got = await lmPick({title: `Change the match for ${m.name}`, name: m.name, tests: d.tests, current: m.target, results: m.results, shown: nick, named: asIs});
        if (!got) return;
        await act(m.id, false, async () => { const said = namesNow(), r = await lmCall(`profiles/${p.id}/labmaps/${m.id}`, "PATCH", {target: got.target, move: got.move});
          return [lmSaid(m.name, got.target, r.results, got.move, said), r.change]; }); }),
      btn("Remove", `Remove the match for ${m.name}`, () => remove(m, "Removed"))];
    return setRow([el("h3", {class: "sub", id: hd}, m.name, lmUnit(m.unit), ...arrow(m)), el("p", {class: "muted", text: who})],
      acts ? el("div", {class: "acts", onclick: () => { LM_AT = i; }}, ...acts) : null, {tag: "section", "aria-labelledby": hd, "data-labmatch": m.id});
  };
  // one for every profile (#1114): no results counted (whose would they be); an admin's Keep, Change… and Remove,
  // Install's routes told the profile, for its Undo; the picker's tests the profile's, with the one it goes to now
  const allRow = (m, i) => {
    const hd = "lm" + m.id, at = `labmaps/${m.id}?profile=${p.id}`, f = "e" + m.id;
    const who = [`From ${m.label}, ${fmtD(m.created * 1000)}${m.created_by ? `, by ${m.created_by}` : ""}`,
      m.changed ? `changed ${fmtD(m.changed * 1000)}${m.changed_by ? ` by ${m.changed_by}` : ""}` : null,
      m.check ? "to check: not used until an admin keeps it" : null].filter(Boolean).join(" · ");
    const btn = (text, label, run) => el("button", {class: "btn small", type: "button", text, "aria-label": `${label} for every profile`, onclick: run});
    const drop = verb => act(f, true, async () => { const r = await lmCall(at, "DELETE");
      return [`${verb} the match for “${m.name}” for every profile: the next import with that name asks again.`, r.change]; });
    const acts = !d.can_change_every ? null : m.check ? [
      btn("Keep", `Keep the match for ${m.name}`, () => act(f, true, async () => {
        const to = m.target == null ? "its own test" : nick(m.target), r = await lmCall(at, "PATCH", {target: m.target, keep: true});
        return [`Kept: “${m.name}” is charted with ${to} for every profile from now on.`, r.change, "Kept the match."]; })),
      btn("Forget", `Forget the match for ${m.name}`, () => drop("Forgot"))] : [
      btn("Change…", `Change the match for ${m.name}`, async () => {
        const tests = m.target == null || d.tests.some(t => t.name === m.target) ? d.tests : [...d.tests, {name: m.target, unit: ""}];
        const got = await lmPick({title: `Change the match for ${m.name}, for every profile`, name: m.name, tests, current: m.target, results: 0, shown: nick, named: asIs});
        if (!got) return;
        await act(f, true, async () => { const said = namesNow(), r = await lmCall(at, "PATCH", {target: got.target});
          return [lmSaid(m.name, got.target, 0, false, said).replace(";", " for every profile;"), r.change]; }); }),
      btn("Remove", `Remove the match for ${m.name}`, () => drop("Removed"))];
    return setRow([el("h3", {class: "sub", id: hd}, m.name, lmUnit(m.unit), ...arrow(m)), el("p", {class: "muted", text: who})],
      acts ? el("div", {class: "acts", onclick: () => { LM_AT = list.length + i; }}, ...acts) : null, {tag: "section", "aria-labelledby": hd, "data-every": m.id});
  };
  const all = every.length ? el("div", {id: "lmEvery"}, el("h3", {class: "sub", id: "lmEveryHd", text: "For every profile on this server"}),
    el("p", {class: "hint", text: "Made by an admin before each profile had its own; this profile's own is used before them. " +
      (d.can_change_every ? "A change here is for every profile." : "An admin changes them.")}),
    ...every.map(allRow)) : null;
  // removed at once, no question: an Undo puts it back as it was
  function remove(m, verb) {
    return act(m.id, false, async () => { const to = m.target == null ? "as its own test" : `with ${nick(m.target)}`, r = await lmCall(`profiles/${p.id}/labmaps/${m.id}`, "DELETE");
      return [`${verb} the match for “${m.name}”: its saved results stay ${to}, and the next import with that name asks again.`, r.change]; });
  }
  const add = edit && d.tests.length > 1 ? el("button", {class: "btn small", type: "button", id: "lmAdd", text: "Add a match…", onclick: async () => {
    const got = await lmPick({title: "Add a match", tests: d.tests, shown: nick});
    if (!got) return;
    await act("lmAdd", false, async () => { const said = namesNow(), r = await lmCall(`profiles/${p.id}/labmaps`, "POST", {name: got.name, target: got.target, move: got.move});
      return [lmSaid(said(got.name), got.target, r.results, got.move, said), r.change]; }); }}) : null;
  const check = list.filter(m => m.check), rest = list.filter(m => !m.check);
  const find = list.length > 10 ? el("input", {type: "search", id: "lmFind", value: LM_FIND, autocomplete: "off", spellcheck: "false"}) : null;
  const rows = el("div", {}, ...check.length ? [el("h3", {class: "sub", text: `${check.length} to check`}),
      el("p", {class: "hint", text: "Remembered before Sanguity matched names by its rule of today, so not used until kept: Keep uses it from now on, Forget lets the next import ask."}),
      ...check.map(row), rest.length ? el("h3", {class: "sub", text: "In use"}) : null] : [], ...rest.map((m, i) => row(m, check.length + i)));
  const none = el("p", {class: "hint", role: "status"});
  const filter = () => {
    LM_FIND = find.value;
    const q = find.value.trim().toLowerCase(); let n = 0;
    for (const r of rows.querySelectorAll("[data-labmatch]")) { const show = !q || r.textContent.toLowerCase().includes(q); r.hidden = !show; n += show; }
    none.textContent = q && !n ? "No match has that in it." : "";
  };
  if (find) find.oninput = filter;
  body.replaceChildren(...present(
    add || find ? el("div", {class: "row"}, add, find ? el("label", {}, "Find a match ", find) : null) : null,
    list.length ? rows : emptyState("None yet. Matches are made when you review an import's lab names" + (add ? ", or here with Add a match." : "."),
      edit ? {href: `import.html?profile=${p.id}`, text: "Import results"} : null, {cls: ""}),
    none, all));
  card.lmWith = lmNamesNow();   // (#1335) the names it's drawn with
  if (find && LM_FIND) filter();
  if (focus === "lmAdd" && $("#lmAdd")) $("#lmAdd").focus();
  else if (focus != null) {   // back where it was (#493's way): the row's first button, else the one now in its place, else Add or the heading
    // (#1114) the ones for every profile after the profile's own, each by "e" and its id
    const shown = [...body.querySelectorAll("[data-labmatch], [data-every]")];
    const at = shown.findIndex(r => (r.dataset.labmatch ?? "e" + r.dataset.every) === String(focus));
    focusNear(shown, at < 0 ? Math.min(LM_AT, shown.length) : at, "button", $("#lmAdd") || $("#labmatchesHd"));
  }
}

/* ---- Labs: a lab's panel's Same test as… (lab-panel.js), the same picker, the records put in place after */
async function lmSameAs(s) {
  const seen = new Set(), tests = [];
  // (#1648) never a chart named for its unit (unitAsk): its name isn't one a match can take; Waiting for you asks about it
  for (const x of SERIES) if (!x.watch && !x.unitAsk && x.name !== s.name && !seen.has(x.name)) { seen.add(x.name); tests.push({name: x.name, unit: x.unit}); }
  tests.sort((a, b) => a.name.localeCompare(b.name));
  const n = SERIES.filter(x => x.name === s.name).reduce((k, x) => k + x.pts.length, 0);
  const got = await lmPick({title: `Same test as…`, name: s.name, tests, results: n, shown: nice});
  if (!got) return;
  const show = (j, target, draw = true) => {   // draw: the drawer drawn again (false: it shows something else now)
    const was = state.sel.has(s.name);
    storeRecords(j.records);
    if (was && target) state.sel.add(target);
    const t = target && SERIES.find(x => x.name === target);
    if (!draw) return;
    if (t) openLab(t); else labAgain();
  };
  try {
    const from = nice(s.name), to = got.target == null ? null : nice(got.target);   // (as asked, #1335)
    const at = drawerNow();
    const r = await lmCall(`profiles/${PROFILE.id}/labmaps?records=1`, "POST", {name: s.name, target: got.target, move: got.move});
    show(r, got.move ? got.target : null, drawerSaved(null, at));   // (drawn again only if the drawer still shows the lab: drawer.js drawerSaved)
    toast(lmSaid(from, got.target, r.results, got.move, () => to), {action: "Undo", onAction: async () => {
      try { show(await lmCall(`profiles/${PROFILE.id}/labmaps/undo/${r.change}?records=1`, "POST"), null); announce("Undone: back as it was."); }
      catch (e) { toast(e.message); }
    }});
  } catch (e) { toast(e.message); }
}
