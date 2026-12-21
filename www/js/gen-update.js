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
const GU = {timer: null, watch: null, said: null, waiting: false, since: 0};

const guRelease = u => (u.how || []).length === 1 && u.how[0].kind === "release";
const guReadmeLink = text => el("a", {href: GU_README, rel: "noopener", target: "_blank", text});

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

/* R6: "2. Update" inside #guOne */
function guStep(u) {
  const o = GI?.oneclick;
  if (!guRelease(u) || !o) return present(...guWays(u));
  const out = [];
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
    out.push(...present(...guWays(u)),
      el("p", {class: "hint", id: "guAdd"},
        "Or update from here with one click: add the optional updater (", guReadmeLink("README, One-click updates"), ")."));
  } else {
    if (o.why_not) out.push(el("p", {class: "warn", id: "guWhy", text: `One-click update isn't available: ${o.why_not}`}));
    out.push(...present(...guWays(u)));
  }
  return out;
}

function guDraw() {}
function guProgress() {}
function guApply() {}
function guCancel() {}
function guPoll() {}
function guWait() {}
