/* Sanguity · Sources → Phone and watch (#46, #166, #284; until #166 Settings → Watch and scale): setting up the phone
   app that uploads to the watch receiver, for the profile's owners and editors: Life Dashboard on both phones, and on
   an iPhone, folded under its steps, Health Auto Export for ECG recordings and medication doses. An iPhone | Android switch, then one
   card per step, each value (the upload address, the secret, the header) with Copy, and with a new secret the address
   and it as one QR code (qr.js) for Life Dashboard's own scanner. The secret is shown once, when it's made; after
   that only its last characters. Above the steps, a live check: "Waiting for the first upload…", asking the server
   every 5 seconds while this section is in sight and its setup steps are open (or while waiting for an upload), every
   30 seconds with them closed, turns to "Received just now" when the phone's upload arrives.
   The Sources page signs in and chooses the profile (sources-page.js).
   Once the phone has sent something (#1309), the card is its status: the live check, then the days with data in the
   last 30 as a calendar (chartkit.js ckCalendar, from the profile's watch summary), and the steps behind "Set up
   again"; before the first upload, or while waiting for one with a new secret, the steps stay open. The group's state
   in a sentence under its title (watchFound, for sidebar.js o.found: "The phone sent readings just now; 30 days with
   data in the last 30"). */
"use strict";   // $, el, api, ask, sayIn, announce, icon, aboutWords come from util.js, copyBtn from util-app.js; qrShow from qr.js; fmtWhen, fmtD, isoDay from dates.js
const DAY = 864e5;   // (core.js's, which this page doesn't load: the kit's calendar counts in it, #1309)
(() => {
  async function call(path, method = "GET", body, opts = {}) {
    const r = await api(path, {method, body: body === undefined ? undefined : JSON.stringify(body), ...opts});
    if (r.status === 401 && method === "GET") { location.replace("login.html"); throw new Error("signed out"); }   // (a change: said, util.js SIGNED_OUT)
    const j = await r.json().catch(() => ({}));
    if (!r.ok) throw new Error((typeof j.detail === "string" && j.detail) || r.status + " " + r.statusText);
    return j;
  }
  let ME = null, PID = null, ST = null, SECRET = null, DAYS = null, gen = 0, timer = 0;
  const OS = {iphone: "iPhone", android: "Android"}, OS_KEY = "sg-phone-os";
  let os = (() => { try { const v = localStorage.getItem(OS_KEY); if (OS[v]) return v; } catch (e) { /* no storage: guessed */ }
    return /Android/i.test(navigator.userAgent) ? "android" : "iphone"; })();

  async function loadWatch() {
    const box = $("#watch"), p = ME.profiles.find(x => x.id === PID), mine = ++gen;
    clearTimeout(timer);
    box.hidden = true; SECRET = null; ST = null; DAYS = null;
    sideFound();   // (sidebar.js: the last profile's sentence goes)
    if (!p || (p.role !== "owner" && p.role !== "editor")) { box.replaceChildren(); return; }
    try {
      const st = await call(`profiles/${PID}/watch/receiver`);
      if (mine !== gen) return;
      if (st.last && (st.has_secret || st.legacy)) DAYS = await days();
      if (mine === gen) drawWatch(st);
    }
    catch (e) { box.replaceChildren(el("h2", {text: "Phone and watch"}), el("p", {class: "msg bad", role: "alert", text: e.message})); box.hidden = false; }
  }

  /* ---- the days with data in the last 30 (#1309): each day's count of measures in the profile's watch summary (the
     phone's, with any Apple Health import merged in, as the Health tab reads it), as a Map of "YYYY-MM-DD" to that
     count; null when it can't be read, an empty Map when there's none. The summary comes whole (the endpoint has no
     window), read once per profile and again when an upload arrives: small enough for now */
  const SPAN = 30;
  async function days(opts) {
    try {
      const r = await api(`profiles/${PID}/watch`, opts);
      if (r.status === 204) return new Map();
      if (!r.ok) return null;
      const w = await r.json(), from = isoDay(Date.now() - (SPAN - 1) * DAY), out = new Map();
      for (const m of w.metrics || []) for (const [d] of m.pts || []) if (d >= from) out.set(d, (out.get(d) || 0) + 1);
      return out;
    } catch (e) { return null; }
  }
  const nDays = n => `${n} day${n === 1 ? "" : "s"}`;
  /* the calendar: a cell a day, a step of the kit's sequential scale for how many measures that day, its count said
     over it. Its key says fewer to more, not darker: the steps run lighter in dark mode */
  function picture() {
    if (!DAYS) return null;
    const b = Date.now(), a = b - (SPAN - 1) * DAY, n = DAYS.size;
    const words = `${nDays(n)} with data in the last ${SPAN}, ${fmtD(a)} to ${fmtD(b)}`;
    return el("div", {class: "w-days", id: "watchDays"},
      el("h3", {text: `Days with data, the last ${SPAN}`}),
      el("p", {class: "hint", text: n ? `${fmtD(a)} to ${fmtD(b)}: a cell a day; the key below runs from fewer kinds of measure to more.` : `Nothing from ${fmtD(a)} to ${fmtD(b)}.`}),
      n ? ckCalendar(DAYS, a, b, {level: v => v < 4 ? 1 : v < 9 ? 2 : 3, tip: null, label: capFirst(words) + "."}) : null,
      n ? el("div", {class: "ov-cal-key", "aria-hidden": "true"}, el("i", {class: "l0"}), "No data", " · Fewer", ...[1, 2, 3].map(i => el("i", {class: "l" + i})), "More measures") : null);
  }
  /* the group's state, under its title (sidebar.js o.found): only what the receiver and the summary said; null till then */
  window.watchFound = () => {
    if (!ST) return null;
    if (lost()) return [`The receiver got an upload ${ago(ST.receiver_wrote)}, but this app can't see it: check the watch folders.`];
    if (!(ST.has_secret || ST.legacy)) return ["The phone isn't set up yet: make a secret, then set up the phone app with it."];
    if (waiting()) return [ST.last ? "Waiting for the phone's first upload with the new secret." : "Set up: waiting for the phone's first upload."];
    return [`The phone sent readings ${ago(ST.last)}` + (DAYS ? `; ${nDays(DAYS.size)} with data in the last ${SPAN}.` : ".")];
  };

  /* ---- the live check: what the server last heard from the phone, kept up to date while it can be seen */
  const ago = s => { const d = Date.now() / 1000 - s;
    return d < 60 ? "just now" : d < 3600 ? `${Math.floor(d / 60)} min ago` : d < 86400 ? `${Math.floor(d / 3600)} h ago`
      : d < 7 * 86400 ? `${Math.floor(d / 86400)} day${d < 2 * 86400 ? "" : "s"} ago` : "on " + fmtD(s * 1000); };
  // waiting: a secret and nothing received with it yet (the receiver takes nothing signed with an old one)
  const waiting = () => (ST.has_secret || ST.legacy) && (!ST.last || (ST.created && ST.last < ST.created));
  /* (#1619) the receiver wrote an upload (receiver_wrote, by its own word, beside the secrets) that the summary this
     app reads doesn't have, or there's none: the two read and write different watch folders */
  const lost = () => !!(ST.mismatch && ST.receiver_wrote);
  function liveLine() {
    const line = $("#watchLive");
    if (!line) return;
    const bad = lost(), wait = !bad && waiting(), got = !bad && !wait && ST.last;
    line.className = "w-live" + (bad ? " bad" : wait ? " wait" : got ? " got" : "");
    line.replaceChildren(...present(bad ? icon("triangle-alert", {label: "Warning:"}) : got ? icon("check") : null,
      el("span", {id: "watchLast", title: bad ? fmtWhen(ST.receiver_wrote) : got ? fmtWhen(ST.last) : null,
        text: bad ? `The receiver got an upload ${ago(ST.receiver_wrote)}, but this app can't see it.`
          : wait ? (ST.last ? "Waiting for the first upload with the new secret…" : "Waiting for the first upload…")
          : got ? `Received ${ago(ST.last)}` : "Nothing received yet: make a secret below, then set up the phone app."})));
    const was = $("#watchMismatch"), now = bad ? mismatch() : null;
    if (was && now) was.replaceWith(now); else if (was) was.remove(); else if (now) line.after(now);
  }
  /* what's likely wrong and what to check: the app's watch folder (compose: WATCH_DIR/public, read-only) and the
     receiver's (WATCH_DIR) come from different folders on the server */
  const mismatch = () => el("p", {class: "msg bad", id: "watchMismatch"},
    "The app reads uploads from its watch folder and the receiver writes them to its own; here they aren't the same folder, so what the phone sends doesn't show. ",
    ...(ME.user.is_admin ? ["Check that the app and the receiver are given the same watch folder (", el("code", {text: "WATCH_DIR"}),
      " in compose's .env, or the same Watch Data storage in the TrueNAS, Unraid or CasaOS app), then restart them; ", ...guide(".")]
      : ["Ask your admin to check that the app and the receiver use the same watch folder (", el("code", {text: "WATCH_DIR"}), ")."]));
  const inSight = () => document.visibilityState === "visible" && ($("#watch").checkVisibility?.() ?? !!$("#watch").offsetParent);
  function poll(now = false) {
    clearTimeout(timer);
    if (!ST || !(ST.has_secret || ST.legacy)) return;
    const mine = gen;
    timer = setTimeout(async () => {
      if (mine !== gen) return;
      if (inSight() && navigator.onLine !== false) {
        try {
          const st = await call(`profiles/${PID}/watch/receiver`, "GET", undefined, background());   // (#1063: not use)
          if (mine !== gen) return;
          const before = ST.last, wasLost = lost();
          ST = {...ST, last: st.last, ready: st.ready, receiver_wrote: st.receiver_wrote, mismatch: st.mismatch};
          if (lost() && !wasLost) announce(`The receiver got an upload ${ago(ST.receiver_wrote)}, but this app can't see it: check the watch folders.`);   // (#1619)
          if (st.last && st.last !== before) {
            announce("The phone's upload arrived: received just now.");
            const d = await days(background());   // its days again, and the picture with them (#1309)
            if (mine !== gen) return;
            if (d) { DAYS = d; const was = $("#watchDays"), now = picture(); if (was) was.replaceWith(now); else $("#watchLive").after(now); }
          }
        } catch (e) { /* tried again next time */ }
        liveLine();
        sideFound();
      }
      poll();
    }, now ? 0 : waiting() || $("#watchSetup")?.open ? 5000 : 30000);
  }
  document.addEventListener("visibilitychange", () => { if (document.visibilityState === "visible") poll(true); });
  document.addEventListener("sources:group", e => { if (e.detail === "phone") poll(true); });

  /* ---- a value to give the phone app: its name, the value, and for what (the upload address...) the app's one Copy
     (util-app.js copyBtn, #495), named for it */
  function value(name, text, {what, copy = !!what, cls = "w-addr", id} = {}) {
    const code = el("code", {class: cls, id, text});
    return el("div", {class: "copy-val"}, el("span", {class: "copy-val-name", text: name}),
      el("div", {class: "copy-val-row"}, code, copy ? copyBtn(text, {what, sel: code}) : null));
  }
  /* Life Dashboard's pairing link (its docs/pairing.md), read by its own scanner: the address and the new secret in one
     code, health data only. Its lifedashboard: form, so a phone's camera has no web page to take the secret to. A code
     for the address or the secret alone did nothing there, and a camera took it to the browser */
  const pairLink = a => "lifedashboard://pair#" + Object.entries({v: "1", url: a, secret: SECRET, name: "Sanguity", sources: "health_connect"})
    .map(([k, v]) => `${k}=${encodeURIComponent(v)}`).join("&");
  const pairing = () => !SECRET ? [] : ST.addresses.map(a => {
    const q = qrShow(pairLink(a), {what: "the pairing link", caption: "Scan it with the QR scanner in Life Dashboard: it takes the upload address and the secret."});
    return q && el("div", {class: "copy-val"}, el("span", {class: "copy-val-name", text: ST.addresses.length > 1 ? `Pairing code for ${a}` : "Pairing code"}),
      el("div", {class: "copy-val-row"}, q.btn), q.fig);
  });
  const pairWords = () => SECRET ? "Scan the pairing code with Life Dashboard's own QR scanner, not the phone's camera. Or enter the two by hand."
    : "To pair by scanning a code instead, make a new secret: the code is shown with it.";
  const b = t => el("b", {text: t});
  const para = (...c) => el("p", {}, ...c);

  /* what isn't set up on the server, in words (#167): admins are pointed to the setup guide, everyone else to them */
  /* (#1429) the place that says how: the README's section, linked (no guide in the app has it) */
  const GUIDE_URL = "https://github.com/sanguity/sanguity#connecting-a-phone-watch-and-scale-data";
  const guide = (...after) => ["the ", el("a", {href: GUIDE_URL, target: "_blank", rel: "noopener"}, "“Connecting a phone” section of Sanguity's README"), " says how", ...after];
  const address = (warn = true) => ST.addresses.length ? [...ST.addresses.map(a => value("Upload address", a, {what: "the upload address"})), warn ? local() : null]
    : el("p", {class: "msg bad"}, ...(ME.user.is_admin ? ["The upload address isn't known yet: ", ...guide(" to set this server's address.")] : ["The upload address isn't known yet: ask your admin."]));
  /* (#1103) an address naming this computer itself (localhost, 127.0.0.1, ::1): a phone that's given it reaches only
     itself, so it's said, with where the server's own address is set */
  const LOCAL = h => /^(localhost|\[?::1\]?)$/i.test(h) || h.startsWith("127.");
  function local() {
    const host = a => { try { return new URL(a).hostname; } catch (e) { return ""; } };
    if (!ST.addresses.some(a => LOCAL(host(a)))) return null;
    return el("p", {class: "msg bad", id: "watchLocal"}, icon("triangle-alert", {label: "Warning:"}), " This address names this computer itself, so a phone can't reach it. ",
      ME.user.is_admin ? "Set the address the phone can reach (this server's name or address on your network) in Settings → Install → General → Host, then open this page again."
        : "Ask your admin to set the address the phone can reach.");
  }
  /* the secret's step: made here, shown once */
  function secret() {
    const msg = el("span", {class: "msg", role: "status"}), has = ST.has_secret || ST.legacy;
    const go = el("button", {class: "btn" + (has ? "" : " primary"), type: "button", id: "watchRotate", text: has ? "Make a new secret…" : "Make a secret",
      onclick: async () => {
        if (has && !await ask({title: "Make a new secret?", message: "The phone using the current one stops uploading until you give it the new one.",
                               action: "Make new secret", danger: true})) return;
        go.disabled = true;
        try { const r = await call(`profiles/${PID}/watch/receiver/rotate`, "POST", {}); SECRET = r.secret; drawWatch(r); $("#watch button[aria-label=\"Copy the secret\"]")?.focus();
          announce("New secret made. It's shown only now: copy it into the phone app."); }   // (#1593)
        catch (e) { sayIn(msg, e.message, true); go.disabled = false; }
      }});
    return present(
      SECRET ? value("Secret", SECRET, {what: "the secret", cls: "w-secret", id: "watchSecret"})
        : ST.has_secret ? value("Secret", ST.masked, {cls: "w-secret"})
        : ST.legacy ? para("This profile uses the server's original receiver secret, from before each profile had its own. Make one for this profile to replace it.")
        : para("Each profile has its own, so each person's phone uploads to their own profile."),
      SECRET ? el("p", {class: "hint", text: "Shown only now: give it to the phone app. Afterwards it's kept hidden; make a new one if it's lost."})
        : ST.has_secret ? el("p", {class: "hint", text: "Shown only when it's made. Lost it, or setting up another phone? Make a new one, and give it to the phone app."}) : null,
      el("div", {class: "row"}, go, msg));
  }
  const step = (title, ...body) => el("li", {class: "step"}, el("h3", {class: "step-hd", text: title}), ...body);
  const secretStep = () => step(ST.has_secret || ST.legacy ? "The secret" : "Make a secret", ...secret());
  const testStep = how => step("Send a test upload", para(how, " The check at the top of this card turns to ", b("Received"), " when it arrives."));

  /* Health Auto Export (#148), on an iPhone beside Life Dashboard, for what only it sends (2026-12-06): a REST API
     automation per data type, the secret in a header */
  const haeSteps = () => [
    step("Get Health Auto Export", para("On the iPhone, from the App Store. Sending to a server takes its Premium subscription or its trial.")),
    step("Add a REST API automation", para("In Health Auto Export, open ", b("Automations"), ", add one and choose ", b("REST API"), ". Its ", b("URL"), " is this upload address:"), address(false)),   // (Life Dashboard's step above says if it's unreachable)
    step("Put the secret in a header", para("Under ", b("Headers"), ", add one with this key and value: ", b("Bearer"), ", a space, then the secret."),
      value("Key", "Authorization", {what: "the header key"}),
      SECRET ? value("Value", "Bearer " + SECRET, {what: "the header value", cls: "w-secret"}) : value("Value", "Bearer <the secret>", {cls: "w-secret"})),
    step("Choose what it sends", para("One automation for each, synced daily with the date range ", b("Since last sync"), ", each with the same address and header:"),
      el("ul", {class: "w-more"},
        el("li", {}, "A watch's ECG recordings: the data type ", b("ECG"), " (a recording is about 1 MB as the app sends it)."),   // #182
        el("li", {}, "Its irregular rhythm notifications: ", b("Heart Rate Notifications"), "."),
        el("li", {}, "Doses logged in Apple Health's Medications (iOS 26 and later): ", b("Medications"), "."))),   // #235
  ];
  const STEPS = {
    // Life Dashboard for iPhone (2026-12-06): the Android app's twin, set up the same way, each upload signed
    iphone: () => [
      step("Get Life Dashboard", para("Life Dashboard for iPhone, listed on the ",
        el("a", {href: "https://apps.apple.com/app/id6824075761", target: "_blank", rel: "noopener", id: "watchStore"}, "App Store"),
        " as ", b("Health Data for Home Assistant"), " (US$5.99 once). It reads Apple Health: let it read what you'd like sent, such as steps, heart rate, sleep, weight, blood pressure and glucose. It's named for Home Assistant, but you don't need that: where the app asks where your data should go, add a webhook.")),
      secretStep(),
      step("Give it the address and the secret", para("In the app, add a webhook destination with the upload address below and the secret from step 2 as its signing secret. It signs each upload with the secret, so only this profile takes it."),
        para(pairWords()), ...pairing(), address(),
        para("An iPhone sends to a plain http:// address only on your home network (an IP address, or a name ending in .local); anywhere else the address needs https://.")),
      testStep("Tap Send test in the app, then Sync Now."),
    ],
    // Life Dashboard: Health Connect's data, each upload signed with the secret
    android: () => [
      step("Get Life Dashboard", para("Life Dashboard (formerly Life Dashboard Companion), on the Android phone, from ",
        el("a", {href: "https://play.google.com/store/apps/details?id=com.owen282000.lifedashboard", target: "_blank", rel: "noopener", id: "watchStore"}, "Google Play"),
        ", listed as ", b("Health Data for Home Assistant"), ", for a one-time fee, or free from ",
        el("a", {href: "https://f-droid.org/packages/com.owen282000.lifedashboard/", target: "_blank", rel: "noopener", id: "watchStoreFdroid"}, "F-Droid"),
        ", an app store for Android (install F-Droid first, from f-droid.org, then find Life Dashboard in it). It reads Health Connect: let it read what you'd like sent, such as steps, heart rate, sleep, weight, blood pressure and glucose. It's named for Home Assistant, but you don't need that: where the app asks where your data should go, set the upload address.")),
      secretStep(),
      step("Give it the address and the secret", para("In the app, set the upload address below and the secret from step 2. It signs each upload with the secret, so only this profile takes it."),
        para(pairWords()), ...pairing(), address()),
      testStep("Start a sync in the app, or wait for its next one."),
    ],
  };
  /* the chosen phone's steps; on an iPhone, Health Auto Export after them, folded, for ECG recordings and doses */
  function steps() {
    return el("div", {id: "watchHow"},
      el("p", {class: "hint", id: "watchNeeds", text: `You'll need the Life Dashboard app (${os === "iphone" ? "US$5.99 once from the App Store" : "from Google Play for a one-time fee, or free from F-Droid"}), `
        + "this server's upload address and a secret, both below, and about 10 minutes. Each step says where to tap."}),   // (#1429) before starting
      el("ol", {class: "steps", id: "watchSteps", role: "list", "aria-label": `Setting up an ${OS[os]}`}, ...STEPS[os]()),
      os === "iphone" ? el("details", {class: "more", id: "watchHae"},
        el("summary", {text: "Also want ECG recordings or medication doses?"}),
        para("Life Dashboard doesn't send them. Health Auto Export, a second app on the same iPhone, can, to the same profile with the same secret:"),
        el("ol", {class: "steps", role: "list", "aria-label": "Setting up Health Auto Export"}, ...haeSteps())) : null);
  }

  function drawWatch(st) {
    const box = $("#watch"), admin = ME.user.is_admin;
    ST = st;
    const pick = el("div", {class: "seg w-os", role: "group", "aria-labelledby": "watchOsLbl"}, ...Object.entries(OS).map(([k, t]) =>
      el("button", {type: "button", "data-os": k, "aria-pressed": k === os, text: t, onclick: ev => {
        os = k;
        try { localStorage.setItem(OS_KEY, k); } catch (e) { /* remembered for this visit only */ }
        for (const x of pick.children) x.setAttribute("aria-pressed", x === ev.currentTarget);
        $("#watchHow").replaceWith(steps());
      }})));
    // (#1309) once the phone has sent something, the setup is put away behind "Set up again"; before, it's open
    const got = (st.has_secret || st.legacy) && !waiting() && !!st.last;
    box.replaceChildren(...present(
      el("h2", {text: "Upload from the phone"}),   // (the group, Phone and watch, holds Cycle tracking too: its title is the h1, #409)
      el("p", {class: "hint", text: "Life Dashboard sends watch, sleep and scale readings here, from an iPhone or an Android phone."}),
      aboutWords("Life Dashboard reads Apple Health on an iPhone and Health Connect on Android. Garmin, Fitbit, Withings and other apps come through them, by writing to Apple Health or Health Connect.",
        "Each profile has its own secret, so each person's phone uploads to their own profile. Readings are split into days in the phone's own time zone."),
      el("p", {class: "w-live", id: "watchLive"}),
      got ? picture() : null,
      /* (#1686) the receiver not ready (the server says only ready: false; the words are the page's): an admin reads
         what's missing and where it's explained; anyone else, who can fix it, with nothing about the server */
      st.ready ? null : el("p", {class: "msg bad"}, ...(admin ? ["The watch receiver isn't ready yet: it needs a folder for its secrets on the server (",
        ...guide(")."), " Until then, uploads with a secret made here aren't taken."]
        : ["Whoever set up Sanguity needs to finish phone setup before a phone can send readings here."])),
      el("details", {class: "more w-setup", id: "watchSetup", open: got ? null : ""},
        el("summary", {text: got ? "Set up again" : "Setting it up"}),
        el("div", {class: "w-pick"}, el("span", {id: "watchOsLbl", text: "Set up on"}), pick),
        steps())));
    liveLine();
    box.hidden = false;
    sideFound();
    poll();
  }

  (async () => {
    ME = await SgSources.ready;
    if (!ME) return;
    PID = SgSources.pid();
    $("#profile").addEventListener("change", () => { PID = SgSources.pid(); loadWatch(); });
    loadWatch();
  })();
})();
