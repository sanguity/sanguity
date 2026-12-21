/* Sanguity · Settings → Install → General → This server, one-click update (#1598, design §5.9): "2. Update" of the
   update notice on a release install, and the "One-click update" row beside Check for new versions. Reads GI.oneclick
   and GI.updates.how (gen-instance.js); makes no request of its own while nothing is pressed or open.
   All text from the updater (why_not, stage, message) comes cleaned by the server and is written with textContent only. */
"use strict";
const GU_README = "https://github.com/sanguity/sanguity#one-click-updates-optional";
const GU_OPEN = ["requested", "preparing", "backing_up", "applying", "rolling_back"];
const GU_EVERY = 2000;
const GU_HEALTH = 5000;
let GU_LONG = 20 * 60 * 1000;   // (the browser check shortens it)
const GU = {timer: null, watch: null, said: null, waiting: false, since: 0, gen: 0, polling: false, pollErr: false};

function guStop() {
  GU.gen++;
  clearTimeout(GU.timer);
  GU.timer = null;
  GU.polling = false;
}

const guRelease = u => (u.how || []).length === 1 && u.how[0].kind === "release";
const guOpen = r => !!r && GU_OPEN.includes(r.state);
const guReadmeLink = text => el("a", {href: GU_README, rel: "noopener", target: "_blank", text});
let guRefused = null;   // kept through the oneclick refresh after a refused Update now
let guFocusHead = false;
let guRunShown = null;

/* (#1597) the manual steps moved from giUpdate, unchanged */
function guWays(u) {
  const ways = u.how || [];
  return [
    ways.length > 1 ? el("p", {class: "hint", text: "This server doesn't say how it was installed, so here is each way."}) : null,
    el("div", {id: "giUpdHow"}, ...ways.map(w => el("div", {class: "upd-way"},
      el("p", {}, el("b", {class: "upd-way-name", text: w.title}), `: ${w.say}`),
      ...w.commands.map(c => el("div", {class: "copy-val-row"}, el("code", {text: c}), copyBtn(c, {what: "the command"}))))))
  ];
}

/* R11: This server's "One-click update" row, on a release install or wherever an updater answers */
function guRow(u) {
  const o = GI?.oneclick;
  if (!o || (!guRelease(u) && !o.updater)) return null;
  const up = o.updater;
  const said = !up
    ? el("p", {id: "giOneSaid"}, "No updater: one-click updates need the optional updater, one line in .env (", guReadmeLink("README, One-click updates"), ").")
    : !up.fresh
      ? el("p", {id: "giOneSaid"}, "The updater isn't answering: ", el("code", {text: "docker compose logs updater"}), " says why.")
      : el("p", {id: "giOneSaid", text: `The updater (Sanguity ${up.version}) is answering.`});
  return setRow([el("p", {class: "set-row-name", id: "giOneLbl", text: "One-click update"}),
    el("p", {class: "hint", text: "Update now on the update notice, when a new version is out."})], said);
}

/* R8: the three steps' state, words and optional stage line */
function guItems(run) {
  const st = run.state, to = run.to, from = run.from;
  const bk = run.backup ? `Backed up and checked (${run.backup})` : "Backed up and checked";
  const row = (n, at, words, stage) => ({n, at, words, stage: at === "now" && stage && stage !== words ? stage : ""});
  if (st === "requested" || st === "preparing") {
    return [
      row("1", "now", `Downloading Sanguity ${to}`, run.stage),
      row("2", "next", "Then: back up, and check the backup", ""),
      row("3", "next", `Then: restart on Sanguity ${to}`, "")];
  }
  if (st === "backing_up") {
    return [
      row("1", "done", `Downloaded Sanguity ${to}`, ""),
      row("2", "now", "Backing up, and checking the backup", run.stage),
      row("3", "next", `Then: restart on Sanguity ${to}`, "")];
  }
  if (st === "rolling_back") {
    return [
      row("1", "done", `Downloaded Sanguity ${to}`, ""),
      row("2", "done", bk, ""),
      row("3", "now", `Going back to Sanguity ${from}. This page comes back by itself.`, run.stage)];
  }
  return [
    row("1", "done", `Downloaded Sanguity ${to}`, ""),
    row("2", "done", bk, ""),
    row("3", "now", `Restarting on Sanguity ${to}. This page comes back by itself.`, run.stage)];
}

function guFillLi(li, item) {
  li.dataset.step = item.n;
  li.dataset.at = item.at;
  const children = [];
  if (item.at === "done") children.push(icon("check"));
  else if (item.at === "now") children.push(icon("ellipsis"));
  children.push(item.words);
  if (item.stage) children.push(el("span", {class: "hint gu-stage", text: item.stage}));
  li.replaceChildren(...children);
}

function guCancelEl(run) {
  if (run.cancel) {
    return [el("div", {class: "form inline"},
      el("button", {type: "button", class: "btn", id: "guCancel", text: "Cancel",
        "aria-label": `Cancel the update to Sanguity ${run.to}`, onclick: guCancel}),
      el("span", {class: "msg", id: "guCancelMsg", role: "status"}))];
  }
  if (run.state === "applying" || run.state === "rolling_back") {
    const text = run.state === "rolling_back"
      ? `It can't be cancelled now: Sanguity is going back to ${run.from}.`
      : `It can't be cancelled now: Sanguity is restarting on ${run.to}.`;
    return [el("p", {class: "hint", id: "guTooLate", text})];
  }
  return [];
}

/* R8: progress DOM for an open run; live region created empty and filled in the next frame */
function guProgress(run) {
  guRunShown = run.run;
  const head = el("h4", {id: "guHead", tabindex: -1, text: `Updating to Sanguity ${run.to}`});
  const live = el("div", {id: "guLive", "aria-live": "polite"});
  const wrap = el("div", {id: "guCancelWrap"}, ...guCancelEl(run));
  const msg = el("span", {class: "msg", id: "guMsg", role: "status"});
  requestAnimationFrame(() => {
    if (!live.isConnected || guRunShown !== run.run) return;
    const ul = el("ul", {class: "gu-steps"});
    for (const item of guItems(run)) {
      const li = el("li");
      guFillLi(li, item);
      ul.append(li);
    }
    live.replaceChildren(ul);
  });
  return [head, live, wrap, msg];
}

/* update an already-shown #guLive in place so the polite live region says only what changed */
function guPatchProgress(run) {
  const ul = $("#guOne #guLive .gu-steps");
  if (!ul) return false;
  const items = guItems(run);
  for (const item of items) {
    const li = ul.querySelector(`li[data-step="${item.n}"]`);
    if (!li) return false;
    const curStage = li.querySelector(".gu-stage")?.textContent || "";
    const curWords = [...li.childNodes].filter(n => n.nodeType === 3).map(n => n.textContent).join("");
    if (li.dataset.at !== item.at || curWords !== item.words || curStage !== item.stage) {
      guFillLi(li, item);
    }
  }
  const wrap = $("#guCancelWrap");
  if (wrap) {
    const wantCancel = !!run.cancel;
    const hasCancel = !!$("#guCancel");
    const wantLate = !wantCancel && (run.state === "applying" || run.state === "rolling_back");
    const hasLate = !!$("#guTooLate");
    if (wantCancel !== hasCancel || wantLate !== hasLate) {
      wrap.replaceChildren(...guCancelEl(run));
    } else if (wantLate) {
      const want = run.state === "rolling_back"
        ? `It can't be cancelled now: Sanguity is going back to ${run.from}.`
        : `It can't be cancelled now: Sanguity is restarting on ${run.to}.`;
      if ($("#guTooLate").textContent !== want) $("#guTooLate").textContent = want;
    }
  }
  return true;
}

/* R6: "2. Update" inside #guOne */
function guStep(u) {
  const o = GI?.oneclick;
  if (!guRelease(u) || !o) return present(...guWays(u));
  const out = [];
  if (guOpen(o.run)) {
    out.push(...guProgress(o.run));
    if (!GU.timer && !GU.waiting && !GU.polling) guPoll(false);
  } else {
    guRunShown = null;
    if (o.available) {
      const to = u.latest, from = u.current || "the version before";
      out.push(
        el("div", {class: "form inline"},
          el("button", {type: "button", class: "btn primary", id: "guNow", text: "Update now", onclick: () => guApply(to)})),
        el("p", {class: "hint gu-says", id: "guNowSays",
          text: `Sanguity downloads ${to}, backs up and checks the backup, restarts on ${to}, and checks it started. If it doesn't, it goes back to ${from} and your data as it was before. Sanguity is unavailable for a few minutes. Anything being typed elsewhere won't be saved.`}),
        el("span", {class: "msg", id: "guMsg", role: "status"}),
        el("details", {id: "guByHand"},
          el("summary", {text: "Or update by hand (the steps for a release install)"}),
          ...present(...guWays(u))));
    } else if (o.updater === null) {
      if (guRefused) out.push(el("span", {class: "msg", id: "guMsg", role: "status"}));
      out.push(...present(...guWays(u)),
        el("p", {class: "hint", id: "guAdd"},
          "Or update from here with one click: add the optional updater (", guReadmeLink("README, One-click updates"), ")."));
    } else {
      if (o.why_not) out.push(el("p", {class: "warn", id: "guWhy", text: `One-click update isn't available: ${o.why_not}`}));
      if (guRefused) out.push(el("span", {class: "msg", id: "guMsg", role: "status"}));
      out.push(...present(...guWays(u)));
    }
  }
  if (GU.said) out.push(el("p", {class: "msg" + (GU.said[1] ? " bad" : ""), id: "guSaid", tabindex: -1, text: GU.said[0]}));
  return out;
}

/* R13: redraw #guOne keeping focus */
function guDraw(focusTarget = null) {
  const box = $("#guOne");
  const u = GI?.updates;
  if (!box || !u) return;
  const o = GI?.oneclick;
  if (guOpen(o?.run) && guRunShown === o.run.run && guPatchProgress(o.run)) {
    if (guFocusHead) { guFocusHead = false; $("#guHead")?.focus({preventScroll: true}); }
    return;
  }
  const inside = box.contains(document.activeElement);
  const back = inside ? document.activeElement.id : null;
  box.replaceChildren(...guStep(u));
  if (guRefused) {
    const m = $("#guMsg");
    if (m) { sayIn(m, guRefused, true); GU.pollErr = false; }
    guRefused = null;
  }
  if (guFocusHead) {
    guFocusHead = false;
    $("#guHead")?.focus({preventScroll: true});
    return;
  }
  if (focusTarget) {
    (document.getElementById(focusTarget) || $("#guSaid"))?.focus({preventScroll: true});
    return;
  }
  if (inside) {
    const elBack = back ? document.getElementById(back) : null;
    if (elBack) elBack.focus({preventScroll: true});
    else if (guOpen(o?.run)) $("#guHead")?.focus({preventScroll: true});
    else ($("#guSaid") || $("#guNow"))?.focus({preventScroll: true});
  }
}

/* R7: Update now -> dialog -> Confirm it's you if needed -> POST apply */
async function guApply(to) {
  const ok = await ask({
    title: `Update to Sanguity ${to}?`,
    message: "Everyone using Sanguity will see “Updating” for a few minutes.",
    action: "Update",
    cancel: "Not now",
    safe: true
  });
  if (!ok) return;
  GU.said = null;
  guRefused = null;
  try {
    const res = await fresh(() => call("settings/install/updates/apply", "POST", {version: to}),
      $("#genInstReauth"), "update Sanguity");
    GU.watch = res.run;
    GU.waiting = false;
    GU.since = 0;
    guFocusHead = true;
    guPoll(true);
  } catch (e) {
    if (e.superseded) return;
    guRefused = `Not updated: ${e.message}`;
    const m = $("#guMsg");
    if (m) { sayIn(m, guRefused, true); GU.pollErr = false; }
    try { GI.oneclick = await call("settings/install/updates/oneclick"); } catch (_) { /* keep the previous state; the refusal is still shown */ }
    guDraw();
  }
}

/* R8: Cancel pressed */
async function guCancel() {
  try {
    const res = await fresh(() => call("settings/install/updates/cancel", "POST"),
      $("#genInstReauth"), "cancel the update");
    guStop();
    GU.waiting = false;
    const gen = GU.gen;
    if (GI?.oneclick) {
      GI.oneclick.run = res.run;
      GI.oneclick.freeze = res.freeze;
    }
    const to = res.run?.to || GI?.updates?.latest || "";
    GU.said = [`The update to Sanguity ${to} was cancelled. Nothing was changed.`, false];
    GU.watch = null;
    try {
      const oc = await call("settings/install/updates/oneclick");
      if (gen !== GU.gen) return;
      GI.oneclick = oc;
    } catch (_) { /* keep res.run/res.freeze; GU.said already shows the cancel */ }
    if (gen !== GU.gen) return;
    if (!(GI?.oneclick ? GI.oneclick.freeze : res.freeze)) document.getElementById("updatingBanner")?.remove();
    guDraw("guNow");
  } catch (e) {
    if (e.superseded) return;
    sayIn($("#guCancelMsg"), `Not cancelled: ${e.message}`, true);
  }
}

/* R8: poll GET .../updates/run every GU_EVERY while open */
function guPoll(now) {
  guStop();
  const gen = GU.gen;
  const tick = async () => {
    if (gen !== GU.gen) return;
    GU.timer = null;
    if (!document.getElementById("guOne")) { guStop(); return; }
    const prev = GI?.oneclick?.run?.state || null;
    GU.polling = true;
    try {
      const res = await call("settings/install/updates/run");
      if (gen !== GU.gen) return;
      if (GU.pollErr) {
        GU.pollErr = false;
        const m = $("#guMsg");
        if (m) sayIn(m, "");
      }
      if (GI?.oneclick) {
        GI.oneclick.run = res.run;
        GI.oneclick.freeze = res.freeze;
      }
      const run = res.run;
      if (guOpen(run)) {
        GU.watch = GU.watch || run.run;
        guDraw();
        if (gen !== GU.gen) return;
        GU.polling = false;
        clearTimeout(GU.timer);
        GU.timer = null;
        GU.timer = setTimeout(tick, GU_EVERY);
        return;
      }
      if (!run) { guStop(); return; }
      if (run.state === "done" || run.state === "rolled_back" || run.state === "stuck") {
        guStop();
        location.reload();
        return;
      }
      if ((run.state === "failed" || run.state === "cancelled") && GU.watch === run.run) {
        GU.watch = null;
        if (run.state === "failed") {
          GU.said = [`The update to Sanguity ${run.to} didn't go ahead: ${run.message || "it stopped."}`, true];
        } else {
          GU.said = [`The update to Sanguity ${run.to} was cancelled. Nothing was changed.`, false];
        }
        try {
          const oc = await call("settings/install/updates/oneclick");
          if (gen !== GU.gen) return;
          GI.oneclick = oc;
        } catch (_) { /* keep res.run/res.freeze; GU.said already shows the ending */ }
        if (gen !== GU.gen) return;
        guStop();
        if (!(GI?.oneclick ? GI.oneclick.freeze : res.freeze)) document.getElementById("updatingBanner")?.remove();
        const inBox = $("#guOne")?.contains(document.activeElement);
        guDraw(inBox ? "guSaid" : null);
        return;
      }
      guStop();
      if ((run.state === "failed" || run.state === "cancelled") && !res.freeze) document.getElementById("updatingBanner")?.remove();
      guDraw();
    } catch (e) {
      if (gen !== GU.gen) return;
      GU.polling = false;
      if (e.message === "signed out") { guStop(); return; }
      if ((e instanceof TypeError || e.offline || e.status >= 500)
          && ["backing_up", "applying", "rolling_back"].includes(prev)) {
        guWait();
        return;
      }
      const msg = $("#guMsg");
      if (msg) { sayIn(msg, e.message, true); GU.pollErr = true; }
      clearTimeout(GU.timer);
      GU.timer = null;
      GU.timer = setTimeout(tick, GU_EVERY);
    }
  };
  if (now) tick();
  else {
    clearTimeout(GU.timer);
    GU.timer = null;
    GU.timer = setTimeout(tick, GU_EVERY);
  }
}

/* R8: while Sanguity restarts, poll api/healthz every GU_HEALTH without giving up; reload when it answers ok */
function guWait() {
  if (GU.waiting) return;
  guStop();
  const gen = GU.gen;
  GU.waiting = true;
  GU.since = Date.now();
  $("#guCancelWrap")?.replaceChildren();
  const msg = $("#guMsg");
  if (msg) sayIn(msg, "");
  GU.pollErr = false;
  let longShown = false;
  const live = $("#guLive");
  if (live) {
    let p = $("#guWaiting");
    if (!p) {
      p = el("p", {id: "guWaiting"});
      live.append(p);
    }
    p.textContent = "Waiting for Sanguity to start again…";
  }
  const showLong = () => {
    if (longShown || Date.now() - GU.since < GU_LONG) return;
    const p = $("#guWaiting");
    if (p) {
      p.replaceChildren("This is taking longer than expected. ",
        el("code", {text: "docker compose logs updater"}), " says where it is.");
      longShown = true;
    }
  };
  const check = async () => {
    if (gen !== GU.gen) return;
    GU.timer = null;
    if (!document.getElementById("guOne")) { GU.waiting = false; guStop(); return; }
    try {
      const r = await fetch("api/healthz", {cache: "no-store"});
      if (gen !== GU.gen) return;
      if (r.ok) {
        GU.waiting = false;
        guStop();
        location.reload();
        return;
      }
    } catch (_) {
      if (gen !== GU.gen) return;
      /* Sanguity is still down; keep polling */
    }
    showLong();
    clearTimeout(GU.timer);
    GU.timer = null;
    GU.timer = setTimeout(check, GU_HEALTH);
  };
  clearTimeout(GU.timer);
  GU.timer = null;
  GU.timer = setTimeout(check, GU_HEALTH);
}
