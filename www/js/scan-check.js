/* Sanguity · the check of a scanned lab read (scanned lab results 3, #1672): in the import review of a Quest or Labcorp
   report read by text recognition, a card, "Check each value against the page", that shows every value read beside its
   crop of the page, the marks the read found on it in words, and what was decided of it: confirmed as read, changed
   to what the page shows, or left out; and each line that couldn't be read as a result, typed in or left out; and the
   report's own date, doctor and specimen. Each decision is one POST …/jobs/{jid}/scan (jobs.decide), which answers
   with the job as the review draws it. Nothing is saved until every one is decided: the review's Add is disabled
   until then (import-jobs.js), and the server refuses it too.

     SgScanCheck.draw(job, box, onChange) -> {settle}   fills box (an element) with the card for job (a preview of the
       importer scan-labs, with its scan); each decision made, onChange(job) is called with the job as it is now (the
       review draws again, and settle() is called on the card drawn then: focus goes where the decision leaves it)
     SgScanCheck.left(job) -> how many values, lines and the report's header are still to check
     SgScanCheck.end(job)   its review ended (saved, cancelled, read again): the page pictures kept for it let go (#1833),
       and the card no longer follows the window's width (#1835)

   The crops are drawn here, on <canvas>, from the whole page's picture the server keeps sealed while the review waits
   (GET …/jobs/{jid}/scan/page/{n}): never stored, and the text is never drawn into a canvas, only said beside it. A
   page with no picture (a TIFF or fax page, a JPEG turned by its EXIF) says to compare with the report itself.
   Plain script after util.js (el, announce, ask); its names stay inside this function. */
"use strict";
const SgScanCheck = (() => {
  const PAD = 6;                       // the padding round a line's box, in the page's pixels
  const FLAGS = ["", "H", "L", "HH", "LL", "A"];
  const OTHER = "Other results";
  const NOPIC = "This page's picture can't be shown here: compare with the report itself.";
  // each review's page pictures (#1833), by `${profile}/${job}`: {pages: n -> Promise(img or null), box: the card's
  // element drawn last, job: the job it drew, turn: its listener for PHONE, typing: the forms open in it, ref -> its
  // inputs, opened again with what's typed as the card is drawn again}; each picture loaded once while its review
  // is open, a load that failed forgotten (tried again on the next draw), dropped when the review ends (end) or its
  // card is no longer on the page
  const reviews = new Map();
  const PHONE = window.matchMedia("(max-width: 599.98px)");   // a phone's layout of the crops (#1835: redrawn as it turns)
  let me;                              // the signed-in username, once known (api/me), to say "by you"
  const DECIDED = /decided already/;   // the server's words for it, read where an older server's answer has no code (code scan_decided_already; jobs.DECIDED_ALREADY; tests/test_scan_labs.py ties the two)
  const ALREADY = "Someone else decided this one already; the card shows their decision.";
  let notice = "";                     // said in the card drawn next, once
  let next = null;                     // where focus goes in the card drawn next: {ref} a row's state line, {h4: n}, {top}

  const day = s => /^\d{4}-\d{2}-\d{2}$/.test(s) ? `${s.slice(5, 7)}/${s.slice(8)}/${s.slice(0, 4)}` : String(s);
  const items = job => {
    const s = job.scan || {};
    return [...(s.rows || []), ...(s.unread || []), ...(s.report ? [s.report] : [])];
  };
  // every value and line not read left out: nothing of the read will be added
  const out = job => { const x = [...(job.scan?.rows || []), ...(job.scan?.unread || [])]; return x.length > 0 && x.every(i => i.state === "left out"); };
  const left = job => items(job).filter(x => x.state === "to check").length;
  const plain = r => `${r.name}  ${r.value}${r.flag ? " " + r.flag : ""}  ${r.unit}  ${r.range}`.replace(/\s+$/, "");
  const short = r => [r.name, r.value + (r.flag ? " " + r.flag : ""), r.unit].filter(Boolean).join(" ");
  const sentence = (s, n) => s.length > n ? s.slice(0, n - 1) + "…" : s;

  async function who() {
    if (me !== undefined) return me;
    try { const r = await fetch("api/me", {cache: "no-store", credentials: "same-origin"}); me = r.ok ? (await r.json())?.user?.username || null : null; }
    catch (e) { me = null; }
    return me;
  }
  const byWords = by => by && by === me ? "you" : by || "someone";

  const keyOf = (pid, jid) => `${pid}/${jid}`;
  // the review's own record, made on its first draw; any other review's whose card is gone, dropped
  function review(job, box) {
    const key = keyOf(job.profile_id, job.id);
    for (const [k, r] of reviews) if (k !== key && r.box && !r.box.isConnected) forget(k);
    if (!reviews.has(key)) {
      const r = {pages: new Map(), box: null, job: null, typing: new Map()};
      r.turn = () => turn(key, r);
      PHONE.addEventListener("change", r.turn);
      reviews.set(key, r);
    }
    const r = reviews.get(key);
    if (box) { r.box = box; r.job = job; }
    return r;
  }
  function forget(key) {
    const r = reviews.get(key);
    if (r) PHONE.removeEventListener("change", r.turn);
    reviews.delete(key);
  }
  // (#1835) the window crossed the phone's width (a phone turned, a window resized): each crop of the card drawn
  // again in the layout it now takes, focus kept: on the same control, or, when it was in a crop, on that crop's
  // whole line (a phone's) or else its row's state line
  function turn(key, r) {
    const box = r.box, job = r.job;
    if (!box?.isConnected) { if (box) forget(key); return; }
    const by = new Map(items(job).map(x => [x.ref, x]));
    const a = document.activeElement;
    for (const li of box.querySelectorAll(".scan-row[data-ref]")) {
      const item = by.get(li.dataset.ref), old = li.querySelector(":scope > .scan-crop");
      if (!item || !old) continue;
      const had = old.contains(a), now = crop(job, item);
      old.replaceWith(now);
      if (had) (now.querySelector(".crop-scroll") || li.querySelector("p.scan-state"))?.focus();
    }
  }
  // the page's picture, loaded once while its review is open (null when it doesn't load: forgotten, so the next draw
  // asks for it again)
  function picture(job, n) {
    const pid = job.profile_id, jid = job.id, pages = review(job, null).pages;
    if (!pages.has(n)) {
      const got = new Promise(ok => {
        const img = new Image();
        img.onload = () => ok(img);
        img.onerror = () => { if (pages.get(n) === got) pages.delete(n); ok(null); };
        img.src = `api/profiles/${encodeURIComponent(pid)}/jobs/${encodeURIComponent(jid)}/scan/page/${n}`;
      });
      pages.set(n, got);
    }
    return pages.get(n);
  }
  // a box [x, y, w, h] kept to the page's size, padded: [x, y, w, h], or null when none of it is on the page
  function clamp(box, size, pad) {
    if (!Array.isArray(box) || box.length !== 4 || !box.every(Number.isFinite)) return null;
    const [W, H] = Array.isArray(size) && size.length === 2 && size.every(n => n > 0) ? size : [Infinity, Infinity];
    const x0 = Math.max(0, box[0] - pad), y0 = Math.max(0, box[1] - pad);
    const x1 = Math.min(W, box[0] + box[2] + pad), y1 = Math.min(H, box[1] + box[3] + pad);
    return x1 > x0 && y1 > y0 ? [x0, y0, x1 - x0, y1 - y0] : null;
  }
  // one crop: a canvas of the part of the page's picture, drawn once it's loaded
  function canvas(job, item, box, label, wide, scroll) {
    const dpr = scroll ? 1 : window.devicePixelRatio || 1, css = scroll ? box[2] : Math.min(box[2], wide);
    const c = el("canvas", {role: "img", "aria-label": label, width: Math.max(1, Math.round(css * dpr)), height: Math.max(1, Math.round(css * dpr * box[3] / box[2]))});
    picture(job, item.page).then(img => {
      if (!img) {   // said once for the line, not once for each of its canvases
        const at = c.closest(".crop-scroll") || c, crop = c.closest(".scan-crop");
        if (crop?.querySelector(".scan-nopic")) at.remove(); else at.replaceWith(el("p", {class: "hint scan-nopic", text: NOPIC}));
        return;
      }
      c.getContext("2d").drawImage(img, box[0], box[1], box[2], box[3], 0, 0, c.width, c.height);
      c.dataset.drawn = "1";
    });
    return c;
  }
  // the line's crop (item.box), and on a phone the value's (item.vbox) large above the whole line in a box that scrolls
  function crop(job, item) {
    const page = (job.scan.pages || [])[item.page - 1];
    const line = page?.picture ? clamp(item.box, page.size, PAD) : null;
    if (!line) {
      return el("div", {class: "scan-crop"}, el("p", {class: "hint scan-nopic", text: NOPIC}),
        job.scan.doc ? el("a", {class: "btn small", href: `api/profiles/${encodeURIComponent(job.profile_id)}/documents/${encodeURIComponent(job.scan.doc)}`,
          target: "_blank", rel: "noopener", "aria-label": "Open the document (opens in a new tab)", text: "Open the document"}) : null);
    }
    const label = `Picture of page ${item.page}, line ${item.line}, as scanned`;
    if (!PHONE.matches) return el("div", {class: "scan-crop"}, canvas(job, item, line, label, 640, false));
    const value = clamp(item.vbox, page.size, 0);
    return el("div", {class: "scan-crop"},
      value ? canvas(job, item, value, `Picture of page ${item.page}, line ${item.line}, the value, as scanned`, 340, false) : null,
      el("div", {class: "crop-scroll", tabindex: "0", role: "group", "aria-label": "Whole line, scrolls sideways"}, canvas(job, item, line, label, line[2], true)));
  }

  // ------------------------------------------------------------------ what was decided, in words
  // the report's header, as typed when it was changed (#1839), else as read
  function headWords(rep) {
    const t = rep.state === "changed" && rep.typed ? rep.typed : null, days = (t && t.dates) || {};
    const dates = (rep.dates || []).map(d => days[d] || day(d)).join(", "), provider = t ? t.provider : rep.provider, specimen = t ? t.specimen : rep.specimen;
    return t ? `Collected ${dates || "on no day typed"}. Ordered by ${provider || "no one typed"}. Specimen ${specimen || "none typed"}.`
      : `Collected ${dates || "on no day read"}. Ordered by ${provider || "no one read"}. Specimen ${specimen || "none read"}.`;
  }

  function stateWords(x, isHead) {
    const by = byWords(x.by), t = x.typed || {};
    if (x.state === "to check") return "To check";
    if (x.state === "as read") return isHead ? "Read from the page's own text" : "Read from the page's own text, as printed";
    if (x.state === "confirmed") return "Confirmed";
    if (x.state === "left out") return "Left out";
    if (x.state === "added") return `Typed in by ${by}: ${[t.name, t.value + (t.flag ? " " + t.flag : ""), t.unit, t.range].filter(Boolean).join(" ")}`;
    if (isHead) {   // (#1839) the header shows what was typed; here, what was read where it differs
      const days = t.dates || {}, was = [(t.provider || "") !== (x.provider || "") ? `provider ${x.provider || "none"}` : "", (t.specimen || "") !== (x.specimen || "") ? `specimen ${x.specimen || "none"}` : "",
        ...(x.dates || []).filter(d => d in days && days[d] !== day(d)).map(d => `date ${day(d)}`)].filter(Boolean);
      return was.length ? `Changed from ${was.join(", ")} by ${by}` : `Changed by ${by}`;
    }
    const was = x.value + (x.flag ? " " + x.flag : ""), now = t.value + (t.flag ? " " + t.flag : "");
    const more = [t.unit !== x.unit ? `unit ${t.unit || "none"}` : "", t.range !== x.range ? `range ${t.range || "none"}` : ""].filter(Boolean);
    return `Changed from ${was} to ${now}${more.length ? " (" + more.join(", ") + ")" : ""} by ${by}`;
  }

  async function post(job, body) {
    let r;
    try {
      r = await asSelf(() => fetch(`api/profiles/${encodeURIComponent(job.profile_id)}/jobs/${encodeURIComponent(job.id)}/scan`,
        {method: "POST", cache: "no-store", credentials: "same-origin", headers: {"X-Sanguity": "1", "Content-Type": "application/json"}, body: JSON.stringify(body)})).then(signedOutAnswer);
    } catch (e) { return {ok: false, detail: "Couldn't reach the server. Check the connection and try again."}; }
    const j = await r.json().catch(() => ({}));
    return r.ok ? {ok: true, job: {profile_id: job.profile_id, ...j}} : {ok: false, status: r.status, code: j.code, field: j.field, detail: typeof j.detail === "string" ? j.detail : `The server answered ${r.status}.`};
  }

  // ------------------------------------------------------------------ the card
  function draw(job, box, onChange) {
    const mine = review(job, box), typing = mine.typing;   // (what the card before had open)
    mine.typing = new Map();
    const scan = job.scan, tag = `sc${job.id}`, total = items(job).length, open = left(job), done = total - open;
    const err = el("p", {class: "scan-err", role: "alert", id: `${tag}err`, text: notice});
    if (notice) { announce(notice); notice = ""; }
    const count = el("p", {class: "scan-count", "aria-live": "polite", text: `${done} of ${total} done`});
    const lock = on => box.querySelectorAll("button").forEach(b => { b.disabled = on; });
    // one decision sent: the review drawn again with the job it answers, focus put where `to` says; refused, in
    // words, or with field (a form's) the refusal returned: {detail, code, field}
    async function decide(body, to, field) {
      err.textContent = "";
      const was = document.activeElement;   // kept: a refused decision leaves focus where it was
      lock(true);
      const got = await post(job, body);
      if (!got.ok) {
        lock(false);
        if (was?.isConnected && was !== document.body) was.focus();
        if (got.code ? got.code === "scan_decided_already" : DECIDED.test(got.detail)) {   // decided in another tab or by another editor (jobs.DECIDED_ALREADY, a 400): the card as the server has it now
          const again = await fetch(`api/profiles/${encodeURIComponent(job.profile_id)}/jobs/${encodeURIComponent(job.id)}`, {cache: "no-store", credentials: "same-origin"}).catch(() => null);
          const j = again?.ok ? await again.json().catch(() => null) : null;
          if (j?.state === "preview") {
            next = to;   // focus lands on the same item in the card drawn again, which says why it changed
            notice = ALREADY;
            onChange({profile_id: job.profile_id, ...j});
            return null;
          }
        }
        if (field) return got;
        err.replaceChildren(...signInWords(got.detail));
        return null;
      }
      next = to;
      announce(`${total - left(got.job)} of ${total} done`);
      onChange(got.job);
      return null;
    }

    // a form to type a result into (Change…, Type it in…, the header's): inline in the row, Escape cancels
    function form(item, kind, opener, holder) {
      const t = kind === "line" ? {} : item;
      const fields = kind === "head" ? [["provider", "Ordering provider", item.provider], ["specimen", "Specimen number", item.specimen],
        ...(item.dates || []).map(d => [`date:${d}`, `Date collected (${(item.dates || []).length > 1 ? "read as " + day(d) : "MM/DD/YYYY"})`, day(d)])]
        : [...(kind === "line" ? [["name", "Test name", ""]] : []), ["value", "Value", t.value || ""], ["flag", "Flag", t.flag || ""], ["unit", "Unit", t.unit || ""], ["range", "Range", t.range || ""],
          ...(kind === "line" && (item.why.code === "undated" || (scan.report?.dates || []).length !== 1) ? [["date", "Date collected (MM/DD/YYYY)", (scan.report?.dates || []).length === 1 ? day(scan.report.dates[0]) : ""]] : [])];
      const id = k => `${tag}${item.ref}${k}`.replace(/[^A-Za-z0-9_-]/g, "_");
      const inputs = {};
      const form = el("form", {class: "scan-form", novalidate: ""});
      const alert = el("p", {class: "scan-err", role: "alert", id: id("err")});
      for (const [k, label, value] of fields) {
        const input = k === "flag"
          ? el("select", {id: id(k)}, ...[...new Set([...FLAGS, t.flag || ""])].map(f => el("option", {value: f, text: f || "None", selected: f === (t.flag || "") || null})))
          : el("input", {id: id(k), type: "text", value, autocomplete: "off", spellcheck: "false", maxlength: k === "name" ? 80 : 200});
        inputs[k] = input;
        form.append(el("div", {class: "scan-field"}, el("label", {for: id(k), text: label}), input));
      }
      mine.typing.set(item.ref, inputs);
      const save = el("button", {class: "btn primary", type: "submit", text: "Save"});
      const cancel = el("button", {class: "btn", type: "button", text: "Cancel"});
      form.append(alert, el("div", {class: "scan-acts"}, save, cancel));
      const close = () => { mine.typing.delete(item.ref); form.remove(); holder.hidden = false; opener.focus(); };
      cancel.addEventListener("click", close);
      form.addEventListener("keydown", e => { if (e.key === "Escape") { e.preventDefault(); e.stopPropagation(); close(); } });
      form.addEventListener("submit", async e => {
        e.preventDefault();
        const v = k => inputs[k].value.trim();
        const typed = kind === "head" ? {provider: v("provider"), specimen: v("specimen"), dates: Object.fromEntries((item.dates || []).map(d => [d, v(`date:${d}`)]))}
          : {...(kind === "line" ? {name: v("name")} : {}), value: v("value"), flag: inputs.flag.value, unit: v("unit"), range: v("range"), ...(inputs.date ? {date: v("date")} : {})};
        alert.textContent = "";
        for (const i of Object.values(inputs)) i.removeAttribute("aria-describedby");
        const no = await decide(kind === "line" ? {add: {[item.ref]: typed}} : {change: {[item.ref]: typed}}, {ref: item.ref}, true);
        if (no == null) return;
        // the box the refusal names (jobs.py, code scan_field); a header's date is its first
        const k = no.code !== "scan_field" ? null : no.field === "test" ? "name"
          : no.field === "date" && !inputs.date ? Object.keys(inputs).find(x => x.startsWith("date:")) : no.field;
        alert.textContent = no.detail;
        const field = inputs[k] || null;
        if (field) field.setAttribute("aria-describedby", alert.id);
        (field || save).focus();
      });
      return form;
    }

    // an item's buttons by its state; a form opened in its place
    function acts(item, kind) {
      const label = kind === "head" ? "the report's date, provider and specimen" : kind === "line" ? `the line ${sentence(item.text, 40)}` : short(item);
      const holder = el("div", {class: "scan-acts"});
      const box2 = el("div", {class: "scan-actbox"}, holder);
      const go = (text, aria, on) => el("button", {class: "btn small", type: "button", text, "aria-label": aria, onclick: on});
      const undo = go("Undo", `Undo the decision on ${label}`, () => decide({undo: [item.ref]}, {ref: item.ref}));
      if (item.state === "to check") {
        const leave = go("Leave out", `Leave out ${label}`, () => decide({leave: [item.ref]}, {ref: item.ref}));
        const change = go(kind === "line" ? "Type it in…" : "Change…", kind === "line" ? `Type it in: ${label}` : `Change: ${label}`, () => open().querySelector("input, select").focus());
        const open = () => {
          holder.hidden = true;
          const f = form(item, kind, change, holder);
          box2.append(f);
          return f;
        };
        if (typing.has(item.ref)) {
          open();
          const now = mine.typing.get(item.ref);
          for (const [k, i] of Object.entries(typing.get(item.ref))) if (now[k]) now[k].value = i.value;
        }
        holder.append(...(kind === "line" ? [change, leave]
          : [go(kind === "head" ? "Confirm" : "Confirm as read", kind === "head" ? `Confirm ${label}` : `Confirm as read: ${label}`, () => decide({confirm: [item.ref]}, {ref: item.ref})),
            change, ...(kind === "head" ? [] : [leave])]));
      } else if (item.state !== "as read") holder.append(undo);
      return box2;
    }
    const state = (item, isHead) => el("p", {class: "scan-state", tabindex: "-1", "data-ref": item.ref, text: stateWords(item, isHead)});

    // the report's header: the days read, the ordering provider and the specimen
    const head = scan.report ? el("section", {class: "scan-sec", "aria-labelledby": `${tag}h`},
      el("h4", {id: `${tag}h`, tabindex: "-1", text: "Report details"}),
      el("p", {class: "scan-text", text: headWords(scan.report)}),
      state(scan.report, true), acts(scan.report, "head")) : null;

    // each panel: its rows, and the unmarked ones confirmed together
    const panels = new Map();
    for (const r of scan.rows || []) { const k = r.panel || OTHER; if (!panels.has(k)) panels.set(k, []); panels.get(k).push(r); }
    const sections = [];
    for (const [name, rows] of panels) {
      const sure = rows.filter(r => r.state === "to check" && !r.checks.length);
      const hid = `${tag}p${sections.length}`;
      const rest = rows.filter(r => r.state === "to check" && r.checks.length);
      const button = sure.length ? el("button", {class: "btn small", type: "button", text: `Confirm the ${sure.length} ${sure.length === 1 ? "value" : "values"} with no mark`,
        "aria-label": `Confirm the ${sure.length} ${sure.length === 1 ? "value" : "values"} with no mark in ${name}`,
        onclick: () => decide({confirm: sure.map(r => r.ref)}, rest.length ? {ref: rest[0].ref} : {h4: sections.indexOf(section) + 1 + (head ? 1 : 0)})}) : null;
      const section = el("section", {class: "scan-sec", "aria-labelledby": hid},
        el("div", {class: "scan-sec-head"}, el("h4", {id: hid, tabindex: "-1", text: name}), button),
        el("ul", {class: "scan-rows"}, ...rows.map(r => el("li", {class: "scan-row", "data-ref": r.ref},
          crop(job, r),
          el("div", {class: "scan-body"}, el("p", {class: "scan-text", text: plain(r)}),
            ...r.checks.map(c => el("p", {class: "check", text: `Check this: ${c.words}`})),
            state(r, false), acts(r, "row"))))));
      sections.push(section);
    }
    // the lines that couldn't be read as results
    const lines = scan.unread || [], todo = lines.filter(u => u.state === "to check");
    if (lines.length) {
      const lid = `${tag}u`;
      sections.push(el("section", {class: "scan-sec", "aria-labelledby": lid},
        el("div", {class: "scan-sec-head"}, el("h4", {id: lid, tabindex: "-1", text: `Lines that couldn't be read as results (${lines.length})`}),
          todo.length ? el("button", {class: "btn small", type: "button", text: `Leave out the ${todo.length} ${todo.length === 1 ? "line" : "lines"}`, "aria-label": `Leave out the ${todo.length} ${todo.length === 1 ? "line" : "lines"} that couldn't be read`,
            onclick: async () => {
              if (!await ask({title: `Leave out the ${todo.length} ${todo.length === 1 ? "line" : "lines"}?`, action: todo.length === 1 ? "Leave it out" : "Leave them out", danger: true,
                message: `Nothing of ${todo.length === 1 ? "it" : "them"} is saved. You can undo ${todo.length === 1 ? "it" : "each one"} before you add the results.`})) return;
              decide({leave: todo.map(u => u.ref)}, {h4: sections.length - 1 + (head ? 1 : 0)});
            }}) : null),
        el("ul", {class: "scan-rows"}, ...lines.map(u => el("li", {class: "scan-row", "data-ref": u.ref},
          crop(job, u),
          el("div", {class: "scan-body"}, el("p", {class: "scan-text", text: `"${sentence(u.text, 300)}"`}),
            el("p", {class: "check", text: u.why.words}), state(u, false), acts(u, "line")))))));
    }

    box.replaceChildren(el("section", {class: "scan-check", "aria-labelledby": `${tag}t`},
      el("h3", {id: `${tag}t`, tabindex: "-1", text: "Check each value against the page"}),
      el("p", {class: "scan-lead", text: "These were read from a picture of the report by text recognition, which can misread. "
        + "Compare each value with its picture. Confirm it, change it to what the page shows, or leave it out. Nothing is saved until every value is done."}),
      el("p", {class: "hint", text: "If a picture can't be compared here, compare the value with the report itself."}),
      count, err, head, ...sections));

    // focus where the last decision leaves it, once the card is on the page
    const settle = () => {
      const to = next;
      next = null;
      if (!to) return;
      const target = to.ref ? box.querySelector(`p.scan-state[data-ref="${CSS.escape(to.ref)}"]`)
        : to.h4 != null ? (box.querySelectorAll("h4")[to.h4] || box.querySelector("h3")) : null;
      target?.focus();
    };
    return {settle};
  }

  // the card for job, once the account is known (what "by you" says); a card drawn before that is drawn as soon as it is
  function start(job, box, onChange) {
    if (me !== undefined) return draw(job, box, onChange);
    let card = null, wanted = false;
    who().then(() => { card = draw(job, box, onChange); if (wanted) card.settle(); });
    return {settle: () => { if (card) card.settle(); else wanted = true; }};
  }
  // the review of job ended (saved, cancelled, read again): its pictures let go
  const end = job => { forget(keyOf(job.profile_id, job.id)); };
  return {draw: start, left, out, end};
})();
