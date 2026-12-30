/* Sanguity · Settings → Install → About (#1004, #998; General's before #1153): this server's version (a checkout says it has none),
   its database's schema version, how it's deployed (SANGUITY_DEPLOYMENT, each template's), who it runs as, its
   folders and configuration files, each with what mounts or sets it on this kind of install, a link to the releases
   page (only a link: nothing is contacted, #998's decision 5), what only the server's own setup sets (#1119), and the
   limits with their variables (each group's changed in its section, #1121, #1173; #1158: the environment sets none of them). All of it from GET settings/install/about (server/general.py). call() and plural() are
   settings.js's; gbLines is gen-backups.js's. */
"use strict";
/* what the line on 0.5.0 means (server/ready.py words(): yes, no with what's unfinished, or not known), and what to do */
const readyHint = line => "0.5.0 is a coming version of Sanguity that takes over the records kept here. " +
  (/^Ready for 0\.5\.0: yes(\. Left as they were: .+)?$/.test(line) ? "Nothing needs doing."
    : line.startsWith("Ready for 0.5.0: no:") ? "This version first has to finish what's named above. Restart Sanguity: it tries again each time it starts. If this still says no after that, look in the app's log."
    : "This version checks it as it starts. Restart Sanguity, then look here again.");
async function loadGenAbout() {
  let a;
  try { a = await call("settings/install/about"); }
  catch (e) { $("#genAbout").replaceChildren(el("p", {class: "msg bad", text: e.message})); return; }
  const n = v => typeof v === "number" ? v.toLocaleString("en-US") : String(v);
  const s = a.server;
  const secure = {always: "Always", never: "Never"}[String(s.cookie_secure.value).trim()] ||
    `Automatic: Secure when the page is opened over HTTPS${location.protocol === "https:" ? ", as this one is" : ""}`;
  $("#genAbout").replaceChildren(
    gbLines([["Version", [a.version ? el("b", {text: a.version}) : null, stageTag(a.stage), a.checkout ? (a.version ? " (a checkout of the source)" : "A checkout of the source: no release number") : null,
        ". ", el("a", {href: a.releases, target: "_blank", rel: "noopener noreferrer", text: "Releases and what's new"}), " (on GitHub)"]],
      ["Database", `Schema version ${a.schema}`],
      ["Deployed as", a.deployment_name, null],
      ["Settings", a.settings_where],
      ["Set where it's deployed", a.settings_deployed],
      ["Runs as", `User ${a.runs_as.uid}, group ${a.runs_as.gid}`, a.runs_as.set_by]]),
    el("p", {text: a.ready}), el("p", {class: "hint", text: readyHint(a.ready)}),   // "Ready for 0.5.0: …" (server/ready.py)
    el("h3", {class: "sub", text: "Folders"}),
    gbLines([...a.folders.map(f => [f.what, el("code", {text: f.path}), f.set_by]),
      ["Configuration", [a.config.folder ? el("code", {text: a.config.folder}) : null, `${a.config.folder ? ": " : ""}${a.config.files.join(", ")}, read as the app starts`], a.config.set_by]]),
    // (#1119: Host's and Security's before) what only the server's own setup sets; the trusted proxies and the password
    // checks at once are changed on the page (#1121), on Host and Sign-in rules (#1173)
    el("h3", {class: "sub", text: "Server"}),
    gbLines([["Internal port and bind address", [el("code", {text: `${s.bind}:${s.port}`}), ": where the app listens inside its container, for nginx"],
        "PORT and HOST in the app's own environment, which no compose file changes"],
      ["Secure session cookie", secure + ".", "Accounts and sign-in, Sign-in rules (COOKIE_SECURE)"]]),
    el("h3", {class: "sub", text: "Limits"}),
    // (#1173) each group's place, where it's changed (another group's: #1153), its first setting's row
    ...a.limits.flatMap(g => [el("p", {}, el("b", {text: g.group}), ...(g.limits[0]?.at ? [": changed under ",
        el("a", {href: "#rs-" + g.limits[0].name.toLowerCase().replace(/_/g, "-"), text: g.limits[0].at}), ", after a restart"] : [])),
      el("ul", {}, ...g.limits.map(l => el("li", {}, `${l.what}: `, el("b", {text: `${n(l.value)} ${l.unit}`}),
        " (", el("code", {text: l.name}), ")")))]));
}
