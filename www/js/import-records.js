/* Sanguity · import page, "Type them in" tab: records other than lab results (visits, stays, medications, claims,
   payments...), one form each, added by a chip per kind (in groups, #285) and saved with the typed lab results as one import
   (server/routes_manual.py, server/manual_items.py). The page sends what's typed as {"kind", field: text}; the server
   reads it and says, per form and per field, what it became or what's wrong, and import-manual.js shows it here
   through window.sanguityRecords. A payment's receipt goes first through the upload routes (one upload per file, so
   through nginx's upload route and its limits); the form then names the upload and the file. Letters and other
   documents are added with Add → Document (doc-add.js), not here.
   Plain script after util.js and before import-manual.js; its own names stay inside this function. */
"use strict";
(function () {
  const OPT = "optional";
  const CATS = ["Doctor visits", "Hospital stay (facility)", "Hospital outpatient (facility)", "Hospital physician care", "Lab & pathology",
    "Imaging & tests", "Procedures", "Chemo, infusions & drugs", "Radiation therapy", "Physical therapy", "Home health",
    "Equipment & supplies", "Pharmacy", "Other medical"];
  const STUDY = what => [["date", "Date", "date"], ["time", "Time", "time"], ["title", "Title", "text", what], ["where", "Where"],
    ["who", "Who", "text", "Doctor or reader"], ["text", "Findings or impression", "long"]];
  const UNITS = {temp_unit: [["F", "°F"], ["C", "°C"]], height_unit: [["in", "in"], ["cm", "cm"]], weight_unit: [["lb", "lb"], ["kg", "kg"]]};
  // kind -> [label, fields]; a field is [name, caption, type (text, date, time, long, money, number, select, file), placeholder or options]
  // (a date or time is the browser's own picker, #285: OPT on one says "optional" in its caption, a time is always optional)
  const KINDS = {
    visit: ["Visit", [["date", "Date", "date"], ["time", "Time", "time"], ["title", "Title", "text", "Office visit"], ["who", "Who", "text", "Doctor or nurse"],
      ["where", "Where"], ["dx", "Diagnoses", "long"], ["note", "Note", "long"]]],
    stay: ["Hospital stay", [["admit", "Admitted", "date"], ["admit_time", "Time", "time"], ["discharge", "Discharged", "date"],
      ["discharge_time", "Time", "time"], ["where", "Hospital"], ["how", "How admitted", "select", [["", "–"], ["Emergency", "Emergency"],
      ["Planned", "Planned"], ["Transfer", "Transfer"], ["Observation", "Observation"], ["Other", "Other"]]], ["note", "Discharge note", "long"]]],
    procedure: ["Procedure", STUDY("Biopsy, surgery…")],
    imaging: ["Imaging", STUDY("CT chest, X-ray…")],
    study: ["Report or study", STUDY("Pathology report…")],
    med: ["Medication", [["name", "Medication", "text", "Name and strength"], ["instructions", "Dose and instructions", "text", "1 tablet daily"],
      ["start", "Started", "date"], ["stop", "Stopped", "date", OPT], ["prescriber", "Prescribed by"],
      ["status", "Status", "select", [["", "–"], ["Active", "Active"], ["Stopped", "Stopped"], ["On hold", "On hold"], ["Completed", "Completed"]]]]],
    rx: ["Pharmacy fill", [["date", "Filled", "date"], ["drug", "Drug"], ["pharmacy", "Pharmacy"], ["supply", "Days' supply", "number", OPT],
      ["billed", "Billed", "money", OPT], ["paid", "Paid by insurance", "money", OPT], ["owe", "You paid", "money", OPT], ["insurer", "Insurer", "text", OPT]]],
    problem: ["Problem or diagnosis", [["name", "Problem or diagnosis"], ["status", "Status", "select", [["Active", "Active"], ["Resolved", "Resolved"], ["Inactive", "Inactive"]]],
      ["since", "Since", "date", OPT], ["type", "Type", "select", [["Diagnosis", "Diagnosis"], ["Problem", "Problem"], ["Allergy", "Allergy"]]]]],
    immunization: ["Immunization", [["date", "Date given", "date"], ["vaccine", "Vaccine", "text", "Flu shot, Tdap…"],   // #179
      ["dose", "Dose number", "text", OPT], ["site", "Site", "text", "Left arm"], ["lot", "Lot number", "text", OPT],
      ["who", "Given by", "text", OPT], ["where", "Where", "text", "Clinic or pharmacy"]]],
    claim: ["Insurance claim", [["date", "Date of service", "date"], ["provider", "Provider"], ["title", "Service", "text", "Office visit"],
      ["billed", "Billed", "money"], ["paid", "Paid by insurance", "money"], ["owe", "You owe", "money"], ["ded", "Toward the deductible", "money", OPT],
      ["status", "Status", "select", [["", "–"], ["Paid", "Paid"], ["Processed", "Processed"], ["Pending", "Pending"], ["Denied", "Denied"]]],
      ["insurer", "Insurer"], ["claim", "Claim #", "text", OPT], ["category", "Type of care", "select", [["", "Work it out"], ...CATS.map(c => [c, c])]]]],
    payment: ["Out-of-pocket payment", [["date", "Date", "date"], ["payee", "Paid to"], ["amount", "Amount", "text", "-15.00 for a refund"],   // (text: a phone's number keys have no minus)
      ["group", "For", "select", ["Medical bills", "Pharmacy", "Health insurance premiums", "Dental", "Vision", "Equipment & supplies", "Other medical"].map(g => [g, g])],
      ["account", "Paid with", "text", "HSA card, check… (optional)"], ["hsa", "HSA or FSA", "select", [["", "Neither"], ["HSA", "HSA"], ["FSA", "FSA"]]],
      ["memo", "Memo", "text", OPT], ["file", "Receipt (optional)", "file"]]],   // #55: the receipt is kept as a document
    upcoming: ["Upcoming appointment", [["date", "Date", "date"], ["time", "Time", "time"], ["title", "Title", "text", "Follow-up visit"],
      ["who", "Who"], ["where", "Where"]]],
    vitals: ["Vitals", [["date", "Date", "date"], ["time", "Time", "time"], ["where", "Where", "text", OPT], ["bp", "Blood pressure", "text", "120/80"],
      ["hr", "Heart rate", "number", "bpm"], ["temp", "Temperature", "number"], ["temp_unit", "Unit", "select", UNITS.temp_unit],
      ["height", "Height", "number"], ["height_unit", "Unit", "select", UNITS.height_unit], ["spo2", "SpO2", "number", "%"],
      ["resp", "Breathing rate", "number", "/min"], ["weight", "Weight", "number"], ["weight_unit", "Unit", "select", UNITS.weight_unit]]],
    // ---- readings taken at home (#224): beside the phone's on Body and activity, as "Typed in"
    home_bp: ["Blood pressure at home", [["date", "Date", "date"], ["time", "Time", "time"], ["sys", "Systolic", "number", "mmHg"],
      ["dia", "Diastolic", "number", "mmHg"], ["pulse", "Pulse", "number", "bpm, optional"]]],
    home_glucose: ["Blood glucose at home", [["date", "Date", "date"], ["time", "Time", "time"], ["glucose", "Glucose", "number"],
      ["glucose_unit", "Unit", "select", [["mg/dL", "mg/dL"], ["mmol/L", "mmol/L"]]],
      ["meal", "Meal (optional)", "select", [["", "Not noted"], ["before", "Before a meal"], ["after", "After a meal"], ["other", "Other"]]]]],
    home_temp: ["Temperature at home", [["date", "Date", "date"], ["time", "Time", "time"], ["temp", "Temperature", "number"],
      ["temp_unit", "Unit", "select", UNITS.temp_unit]]],
    home_spo2: ["Blood oxygen at home", [["date", "Date", "date"], ["time", "Time", "time"], ["spo2", "SpO2", "number", "%"]]],
    home: ["Weight or steps at home", [["date", "Date", "date"], ["weight", "Weight", "number"], ["weight_unit", "Unit", "select", UNITS.weight_unit],
      ["steps", "Steps", "number"]]],
    workout: ["Workout", [["date", "Date", "date"], ["time", "Start", "time"], ["minutes", "Minutes", "number"], ["activity", "Activity", "text", "Walk, swim…"]]],
    // (documents 2, #1400: a letter or document is added with Add → Document, on the Documents tab; the server's
    // document kind stays, for Costs' bill)
  };
  // #224: what a home reading's form is for, under its name; and its units as this person chose them (Settings → Units)
  const HOME = "Shown on Body and activity beside the phone's readings, as typed in. To correct one, type it again for the same date and time.";
  const HINTS = {home_bp: HOME, home_glucose: HOME, home_temp: HOME, home_spo2: HOME};
  const PREF = {glucose_unit: u => u.lab === "si" ? "mmol/L" : u.lab === "conventional" ? "mg/dL" : null,
    temp_unit: u => u.temperature === "C" || u.temperature === "F" ? u.temperature : null, weight_unit: u => u.weight === "kg" || u.weight === "lb" ? u.weight : null};
  let units = {}, unitsFor = null;
  let loading = null;
  function loadUnits() {   // the profile's units setting, once per profile; until then (or without it) the forms' own defaults
    const p = +$("#profile").value;
    if (!p) return Promise.resolve();
    if (unitsFor === p) return loading;
    unitsFor = p; units = {};
    return loading = api(`profiles/${p}/settings`).then(r => r.ok ? r.json() : {}).then(j => { if (unitsFor === p) units = j.units || {}; }).catch(() => {});
  }
  function inUnits(card) {
    if (HINTS[card.dataset.kind]) for (const s of card.querySelectorAll("select[data-f$=_unit]")) {
      const want = (PREF[s.dataset.f] || (() => null))(units);
      if (want) s.value = want;
    }
  }
  const MAX_LEN = {long: 4000};
  const ACCEPT = ".pdf,.png,.jpg,.jpeg,application/pdf,image/png,image/jpeg";
  /* #285: the kinds as chips in groups, each adding its form at the end of the list. A height is typed in About this
     person, where its history is (the server still reads one sent here) */
  const GROUPS = [["Results and visits", ["labs", "visit", "vitals", "stay", "procedure", "imaging", "study", "immunization", "problem", "upcoming"]],
    ["Medications", ["med", "rx"]], ["Home readings", ["home_bp", "home_glucose", "home_temp", "home_spo2", "home", "workout"]],
    ["Money", ["claim", "payment"]]];
  const CHIP = {labs: "Lab results", home_bp: "Blood pressure", home_glucose: "Blood glucose", home_temp: "Temperature", home_spo2: "Blood oxygen",
    home: "Weight or steps"};   // a home reading's chip under Home readings; its form says "at home"
  const box = $("#manItems"), kindsBox = $("#manKinds");
  let seq = 0, changed = () => {};

  const pid = () => +$("#profile").value;
  const today = zToday;   // dates.js
  const cards = () => [...box.querySelectorAll(".man-item")];
  const size = n => n >= 2 ** 20 ? (n / 2 ** 20).toFixed(1) + " MB" : n >= 1024 ? Math.round(n / 1024) + " KB" : n + " bytes";

  /* #1310: each chip with its kind's icon in its colour, as the import review and the Overview show the same kinds
     (util-app.js kindIcon and CATS' colours; a kind with no category of its own takes the review's icon and colour for it,
     import-jobs.js EXTRA, copied here: keep the two in step). The chip stays a neutral ink control: only the icon is
     coloured, by its colour attribute. Procedures' and reports' colours are under 3:1 on a white chip, so their icons
     are drawn in the data's neutral grey, as the uncategorised kinds' are (--other, #1265) */
  const MARK = {labs: ["test-tube-diagonal", "var(--c-lab)"], procedure: [null, OTHER], study: [null, OTHER],
    vitals: ["heart-pulse", OTHER], problem: ["clipboard", OTHER],
    upcoming: ["calendar", "var(--c-visit)"], home_bp: ["heart-pulse", OTHER], home_glucose: ["droplet", OTHER], home_temp: ["gauge", OTHER],
    home_spo2: ["activity", OTHER], home: ["watch", OTHER], workout: ["dumbbell", OTHER], payment: ["banknote", OTHER]};
  const mark = k => {
    const [ic, c] = MARK[k] || [null, (CAT_OF[k] || {}).color || OTHER], i = ic ? icon(ic) : kindIcon(k);
    i.classList.add("man-kicon"); i.setAttribute("color", c);
    return i;
  };
  kindsBox.append(...GROUPS.map(([name, kinds], g) => el("div", {class: "man-kgroup", role: "group", "aria-labelledby": `manKg${g}`},
    el("span", {class: "man-kname", id: `manKg${g}`, text: name}),
    el("div", {class: "chips"}, kinds.map(k => el("button", {class: "chip", type: "button", id: `manKind-${k}`, "data-kind": k},
      mark(k), CHIP[k] || KINDS[k][0]))))));
  /* (#1310, after #1103) on a phone the chips are folded under "Add a record", above the forms, so Save stays close to
     them: about twenty chips open took a screen and a half. Choosing one adds its form and folds them again. Wider,
     they're open above the forms, and in a wide card a column beside them (app.css) */
  const PHONE_W = matchMedia("(max-width:759px)"), cols = kindsBox.parentElement;
  const fold = el("details", {class: "more man-fold"}, el("summary", {text: "Add a record"}));
  const placeKinds = () => {
    if (PHONE_W.matches) { fold.append(kindsBox); cols.prepend(fold); }
    else { fold.remove(); cols.prepend(kindsBox); }
  };
  placeKinds(); PHONE_W.addEventListener("change", placeKinds);
  // a kind's chip, unfolded first on a phone, so focus can go back to it (a form removed, the last lab row removed)
  const chip = kind => { if (fold.isConnected) fold.open = true; return $(`#manKind-${kind}`); };

  function field(card, [f, cap, type = "text", extra]) {
    const id = `rec${card.dataset.seq}-${f}`, err = el("span", {class: "man-err", id: id + "-err"});
    let input;
    if (type === "select") input = el("select", {}, ...extra.map(([v, t]) => el("option", {value: v, text: t})));
    else if (type === "long") input = el("textarea", {rows: 2, maxlength: MAX_LEN.long});
    else if (type === "file") input = el("input", {type: "file", accept: ACCEPT});
    else if (type === "date" || type === "time") input = el("input", {type, ...(type === "date" ? {min: "1900-01-01", max: "2100-12-31"} : {})});
    else input = el("input", {type: "text", autocomplete: "off", maxlength: 300, placeholder: extra || null,
      inputmode: type === "money" || type === "number" ? "decimal" : null});
    if (type === "time" || type === "date" && extra === OPT) cap += " (optional)";
    Object.assign(input, {id}); input.dataset.f = f;
    input.setAttribute("aria-describedby", id + "-err");
    if (type === "file") {   // the button's look, as Sources' upload (#353), named by its caption and the button
      input.setAttribute("aria-labelledby", `${id}-cap ${id}-b`);
      return el("div", {class: `rec-f rec-${type} rec-wide`}, el("span", {class: "cap", id: id + "-cap", text: cap}),
        el("label", {class: "btn pick", id: id + "-b"}, "Choose a file…", input), el("span", {class: "man-file", "aria-live": "polite"}), err);
    }
    return el("label", {class: `rec-f rec-${type}`, for: id}, el("span", {class: "cap", text: cap}), input, err);
  }

  function add(kind, focus = true) {
    const [label, fields] = KINDS[kind];
    const last = cards().pop(), from = last ? last.querySelector("[data-f=date],[data-f=admit],[data-f=start]") : null;
    const card = el("fieldset", {class: "man-item", "data-kind": kind, "data-seq": ++seq});
    card.append(...present(el("legend", {text: label}), HINTS[kind] ? el("p", {class: "hint rec-hint", text: HINTS[kind]}) : null,
      el("div", {class: "rec-grid"}, fields.map(x => field(card, x))),
      el("button", {type: "button", class: "del btn quiet", "aria-label": `Remove this ${label.toLowerCase()}`, "data-tip": `Remove this ${label.toLowerCase()}`}, icon("x")),
      el("div", {class: "man-check", "aria-live": "polite"})));
    box.append(card);
    // the first date starts on the last record's, else today: records typed from one letter share it
    const first = card.querySelector("[data-f=date],[data-f=admit],[data-f=start]");
    if (first) first.value = from && from.value ? from.value : today();
    inUnits(card);
    card.dataset.initial = JSON.stringify(read(card));
    if (HINTS[kind]) loadUnits().then(() => {   // the units known only now: an untouched form takes them
      if (!card.isConnected || JSON.stringify(read(card)) !== card.dataset.initial) return;
      inUnits(card); card.dataset.initial = JSON.stringify(read(card));
    });
    number();
    if (focus) focusIn(card);
    changed();
    return card;
  }
  // a new form's first field after its date, which starts filled in ("Paid to" for a payment)
  const focusIn = card => (card.querySelector("input:not([data-f=date]):not([data-f=admit]):not([data-f=start]), textarea")
    || card.querySelector("[data-f=date],[data-f=admit],[data-f=start]")).focus();
  function number() {   // each form's group is named by its kind and number, so the checks and "Remove" say which
    cards().forEach((c, i) => c.setAttribute("aria-label", `${KINDS[c.dataset.kind][0]}, record ${i + 1}`));
  }
  function read(card) {
    const v = {kind: card.dataset.kind};
    for (const i of card.querySelectorAll("[data-f]")) {
      if (i.dataset.f === "file") { v.upload = card.dataset.upload || ""; v.file = card.dataset.file || ""; }
      else v[i.dataset.f] = i.value.trim();
    }
    return v;
  }
  // a form with only what it started with is left out, as an empty lab row is
  const values = () => cards().map(c => { const v = read(c); return JSON.stringify(v) === c.dataset.initial ? {kind: v.kind} : v; });

  function show(items) {
    const byN = new Map((items || []).map(x => [x.n, x]));
    let ok = 0, bad = 0, dup = 0;
    cards().forEach((c, i) => {
      const x = byN.get(i + 1), out = c.querySelector(".man-check");
      c.querySelectorAll("[data-f]").forEach(inp => inp.removeAttribute("aria-invalid"));
      c.querySelectorAll(".man-err").forEach(e => e.replaceChildren());
      out.classList.toggle("bad", !!(x && !x.ok));
      if (!x) { out.replaceChildren(); return; }
      if (!x.ok) {
        bad++;
        out.replaceChildren("Can't save this: it " + x.problems.join("; ") + ".");
        for (const [f, why] of Object.entries(x.fields || {})) {
          const inp = c.querySelector(`[data-f=${f === "upload" ? "file" : f}]`) || c.querySelector("[data-f]");
          inp.setAttribute("aria-invalid", "true");
          c.querySelector(`#${inp.id}-err`).textContent = "This " + why + ".";
        }
        return;
      }
      ok++;
      if (x.duplicate) dup++;
      out.replaceChildren(icon("check"), " ", el("b", {text: x.label}), " · " + (x.summary_parts || [x.summary || ""]).map((t, i) => i % 2 ? recordDate(t) : t).join(""),   // only its own dates, the rest as typed (#317)
        ...(x.duplicate ? [" · ", el("span", {class: "dup", text: "already in this profile: it won't be saved again"})] : []),
        ...(x.notes.length ? [` (${x.notes.join("; ")})`] : []));
    });
    return {ok, bad, dup};
  }

  /* ---------------------------------------------------------------- a document's file: sent as an upload of its own */
  async function call(path, opts) {
    const r = await api(path, opts);
    if (r.status === 401 && (opts?.method || "GET") === "GET") { location.replace("login.html"); throw new Error("signed out"); }
    const j = await r.json().catch(() => ({}));
    if (!r.ok) throw new Error((typeof j.detail === "string" && j.detail) || "The server answered " + r.status + ".");
    return j;
  }
  function forget(card) {   // an upload no saved record uses: discarded
    const p = +card.dataset.profile, u = card.dataset.upload;
    delete card.dataset.upload; delete card.dataset.file;
    if (u && p && !card.dataset.saved) api(`profiles/${p}/uploads/${u}`, {method: "DELETE"}).catch(() => {});
  }
  async function send(card, file) {
    const note = card.querySelector(".man-file"), p = pid(), mine = String(++seq);
    forget(card);
    card.dataset.sending = mine;
    if (!/\.(pdf|png|jpe?g)$/i.test(file.name)) { note.textContent = "Attach a PDF or a picture (PNG or JPEG)."; delete card.dataset.sending; changed(); return; }
    note.textContent = `Uploading ${file.name}…`;
    try {
      const up = await call(`profiles/${p}/uploads`, {method: "POST"});
      if (up.limits && file.size > up.limits.file_bytes) throw new Error(`a file can be at most ${size(up.limits.file_bytes)}.`);
      await call(`profiles/${p}/uploads/${up.id}/files?path=${encodeURIComponent(file.name)}`,
        {method: "PUT", body: file, headers: {"Content-Type": "application/octet-stream"}});
      await call(`profiles/${p}/uploads/${up.id}/finish`, {method: "POST"});
      if (card.dataset.sending !== mine || !card.isConnected) { api(`profiles/${p}/uploads/${up.id}`, {method: "DELETE"}).catch(() => {}); return; }
      Object.assign(card.dataset, {upload: String(up.id), file: file.name, profile: String(p)});
      note.textContent = `${file.name} (${size(file.size)}) uploaded.`;
    } catch (e) {
      note.textContent = `Couldn't upload ${file.name}: ${e.message}`;
    } finally {
      if (card.dataset.sending === mine) delete card.dataset.sending;
      changed();
    }
  }

  /* ---------------------------------------------------------------- adding, removing */
  kindsBox.addEventListener("click", ev => {
    const kind = ev.target.closest("[data-kind]")?.dataset.kind;
    if (!kind) return;
    // import-manual.js: lab results brought back at the end with its first row (done), or its untouched rows put away
    if (fold.isConnected) fold.open = false;   // (#1310) folded again on a phone: the new form and Save in view
    if (window.sanguityLabRows?.choose(kind)) return;
    if (kind === "labs") { $("#manAdd").click(); return; }
    add(kind);
  });
  box.addEventListener("input", () => changed());
  box.addEventListener("change", ev => {
    const f = ev.target.closest("[data-f=file]");
    if (f && f.files[0]) send(f.closest(".man-item"), f.files[0]);
    else changed();
  });
  box.addEventListener("click", ev => {   // (lab results' rows are in the list too: their ✕ is import-manual.js's)
    const del = ev.target.closest(".man-item > .del");
    if (!del) return;
    const c = del.parentElement, next = [c.nextElementSibling, c.previousElementSibling].find(n => n && !n.hidden);
    forget(c); c.remove(); number();
    (next ? next.querySelector("[data-f]") : chip(c.dataset.kind)).focus();
    changed();
  });

  // the Costs tab's "Type in a payment" (#55) opens sources.html#payment, and its "Type in a claim" #claim (#1163): Type records in, with its form
  // (import-manual.js starts with lab results put away, #384). Focus goes into it once
  // the section is shown (import.js, once /api/me has answered), not before, when it would stay on the page (#388).
  // Add → Home reading (#264) opens sources.html#home-reading the same way, with a blood pressure at home's form; on
  // the Sources page itself only the address changes, and the form comes the same
  const typeIn = (hash, here) => {
    const kind = {"#payment": "payment", "#claim": "claim", "#home-reading": "home_bp"}[hash];
    if (!kind) return;
    SgSources.show("manual");
    const card = add(kind, false);
    if (here) setTimeout(() => focusIn(card));
    else SgSources.ready.then(me => setTimeout(() => { if (me && card.isConnected && document.activeElement === document.body) focusIn(card); }));
  };
  typeIn(location.hash);
  addEventListener("hashchange", ev => typeIn(new URL(ev.newURL).hash, true));
  $("#profile").addEventListener("change", () => { if (cards().some(c => HINTS[c.dataset.kind])) loadUnits(); });

  window.sanguityRecords = {
    values, show, chip,
    busy: () => cards().some(c => c.dataset.sending),
    count: () => cards().length,
    onchange: f => { changed = f; },
    saved(again) { cards().forEach(c => { c.dataset.saved = "1"; c.remove(); }); if (again) add(again, false); },   // (again: that kind's form, new)
    reset() {   // another profile: what's typed stays, but a file was uploaded to the one before, so it's chosen again
      for (const c of cards()) {
        if (!c.dataset.upload && !c.dataset.sending) continue;
        forget(c); delete c.dataset.sending;
        c.querySelector("[data-f=file]").value = "";
        c.querySelector(".man-file").textContent = "Choose the file again: it was sent to the profile chosen before.";
      }
      changed();
    },
  };
})();
