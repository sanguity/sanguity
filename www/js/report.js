/* Sanguity · Settings → You → Report a problem (#1118): the diagnostic report, made when the person presses "Make the
   report" (never when Settings loads: making it reads every profile's records and is an activity entry), shown whole,
   then downloaded or copied, with a link that opens GitHub's bug form with the version and browser filled in.

   The rule: the report is only typed fields (server/diagnostic.py). The server's part comes from GET /api/diagnostic,
   already checked there; the browser part ("This browser") is made here, from fixed lists and numbers, never the user
   agent, a language, a time zone or fonts, and it is sent nowhere: no request carries it. Only the fields the route's
   `fields` names are shown, in its order; an unknown key in the answer never is. The text shown in the box, the one
   copied and the bytes downloaded are one string, made once per report.

   The top half is pure (no DOM, only ECMAScript globals), so tests/test_diagnostic.py runs it in node:
   diagOk(kind, value) the server's _ok, recent errors' kinds (hour, route, exception, frames) too; diagBrowser(env,
   kinds) the browser part; diagText the report's text, an admin's recent errors as their own section. Plain script; all files share one
   scope, so every top-level name starts with diag or report. */
"use strict";

const DIAG_VERSION = /^[0-9]+\.[0-9]+(\.[0-9]+)?(-rc\.[0-9]+)?$/, DIAG_DAY = /^([0-9]{4})-([0-9]{2})-([0-9]{2})$/,
  DIAG_SIZE = /^[0-9]{2,5}x[0-9]{2,5}$/, DIAG_HOUR = /^([0-9]{4}-[0-9]{2}-[0-9]{2})T([0-9]{2})$/,
  DIAG_ROUTE = /^(GET|POST|PUT|PATCH|DELETE) \/api(\/([A-Za-z_-]+|2fa|calendar\.ics|\{[A-Za-z_][A-Za-z0-9_]*(:[a-z]+)?\}))+$/,   // a template, never a path (as diagnostic._ROUTE)
  DIAG_EXCEPTION = /^[A-Za-z_][A-Za-z0-9_]*(\.[A-Za-z_][A-Za-z0-9_]*)*$/,
  DIAG_FRAME = /^server\/[a-z0-9_]+(\/[a-z0-9_]+)*\.py:[0-9]+ in ([A-Za-z_][A-Za-z0-9_]*|<[a-z]+>)$/, DIAG_MAX_FRAMES = 12;

/* whether value is of kind ("bool", "int", "version", "day", "size", "quarter", "hour", "route", "exception", "frames",
   or a list of words), as diagnostic._ok */
function diagOk(kind, v) {
  if (Array.isArray(kind)) return typeof v === "string" && kind.includes(v);
  switch (kind) {
    case "bool": return typeof v === "boolean";
    case "int": return Number.isInteger(v) && v >= 0;
    case "version": return typeof v === "string" && (v === "checkout" || v === "unknown" || DIAG_VERSION.test(v));
    case "day": {
      const m = typeof v === "string" && v.match(DIAG_DAY);
      if (!m) return false;
      const [y, mo, d] = [Number(m[1]), Number(m[2]), Number(m[3])], t = new Date(0);
      t.setUTCFullYear(y, mo - 1, d);   // (not Date.UTC: it reads years 0-99 as 1900-1999)
      return y >= 1 && t.getUTCFullYear() === y && t.getUTCMonth() === mo - 1 && t.getUTCDate() === d;
    }
    case "size": return typeof v === "string" && DIAG_SIZE.test(v);
    case "quarter": return typeof v === "number" && Number.isFinite(v) && v > 0 && v <= 16 && v * 4 === Math.trunc(v * 4);
    case "hour": {
      const m = typeof v === "string" && v.match(DIAG_HOUR);
      return !!m && diagOk("day", m[1]) && Number(m[2]) < 24;
    }
    case "route": return typeof v === "string" && v.length <= 200 && DIAG_ROUTE.test(v);
    case "exception": return typeof v === "string" && v.length <= 120 && (v === "other" || DIAG_EXCEPTION.test(v));
    case "frames": return Array.isArray(v) && v.length >= 1 && v.length <= DIAG_MAX_FRAMES &&
      v.every(f => typeof f === "string" && (f === "<library>" || DIAG_FRAME.test(f)));
    default: return false;
  }
}

// the browsers and systems the report names; any other is "other" (a Chromium-only brand, Brave, Opera too)
const DIAG_BRANDS = {"Microsoft Edge": "Edge", "Google Chrome": "Chrome", "Samsung Internet": "Samsung Internet"};
const DIAG_UA_BROWSERS = [[/SamsungBrowser\/([0-9]+)/, "Samsung Internet"], [/Edg(?:e|A|iOS)?\/([0-9]+)/, "Edge"],
  [/OPR\/|Opera/, "other"], [/(?:Firefox|FxiOS)\/([0-9]+)/, "Firefox"], [/(?:Chrome|CriOS)\/([0-9]+)/, "Chrome"],
  [/Version\/([0-9]+).*Safari/, "Safari"]];
const DIAG_PLATFORMS = {"Windows": "Windows", "macOS": "macOS", "Linux": "Linux", "Android": "Android", "iOS": "iOS",
  "Chrome OS": "ChromeOS", "ChromeOS": "ChromeOS"};

function diagBrowserOf(env) {
  const brands = Array.isArray(env.brands) && env.brands.length ? env.brands : null;
  if (brands) {
    const b = brands.find(x => x && Object.hasOwn(DIAG_BRANDS, x.brand));
    if (!b) return {browser: "other"};
    const m = String(b.version).match(/^[0-9]+/);
    return {browser: DIAG_BRANDS[b.brand], major: m ? Number(m[0]) : null};
  }
  const ua = typeof env.ua === "string" ? env.ua : "";
  for (const [re, name] of DIAG_UA_BROWSERS) {
    const m = ua.match(re);
    if (m) return name === "other" ? {browser: "other"} : {browser: name, major: Number(m[1])};
  }
  return {browser: "other"};
}

function diagOsOf(env) {
  if (typeof env.platform === "string" && env.platform)
    return Object.hasOwn(DIAG_PLATFORMS, env.platform) ? DIAG_PLATFORMS[env.platform] : "other";
  const ua = typeof env.ua === "string" ? env.ua : "";
  if (/Windows/.test(ua)) return "Windows";
  if (/Android/.test(ua)) return "Android";
  if (/iPad/.test(ua)) return "iPadOS";
  if (/iPhone|iPod/.test(ua)) return "iOS";
  if (/Macintosh/.test(ua) && env.touchPoints > 1) return "iPadOS";   // an iPad asking for the desktop site
  if (/Mac OS X|Macintosh/.test(ua)) return "macOS";
  if (/CrOS/.test(ua)) return "ChromeOS";
  if (/Linux/.test(ua)) return "Linux";
  return "other";
}

const diagSize = s => Array.isArray(s) ? `${s[0]}x${s[1]}` : undefined;

/* env (diagEnv's plain object) -> {field: value} of the fields kinds (the route's fields.browser) names, each only
   when it passes its type: an odd browser leaves a field out rather than stopping the report */
function diagBrowser(env, kinds) {
  const b = diagBrowserOf(env);
  const got = {browser: b.browser, browser_major: b.browser === "other" ? undefined : b.major, os: diagOsOf(env),
    viewport: diagSize(env.viewport), screen: diagSize(env.screen), pixel_ratio: Math.round(env.dpr * 4) / 4,
    touch: env.touch, color_scheme: env.scheme, theme: env.theme || "system", reduced_motion: env.reducedMotion,
    forced_colors: env.forcedColors, contrast: env.contrast, standalone: env.standalone,
    service_worker: env.serviceWorker, cookies: env.cookies, offline_records: env.offlineRecords};
  const out = {};
  for (const [field, kind] of Object.entries(kinds || {}))
    if (Object.hasOwn(got, field) && diagOk(kind, got[field])) out[field] = got[field];
  return out;
}

/* the report as text: the person reads it, copies it and downloads it, the one string. answer is the route's
   {fields, report, issue_template}; browser, diagBrowser's. Each section only when the report has it, each field in
   fields' order, only those fields name and only a value of its type: an unknown key is never shown. */
const DIAG_SECTIONS = [["sanguity", "Sanguity"], ["server", "This server"], ["accounts", "Accounts"], ["backups", "Backups"],
  ["settings", "Settings that aren't secret"]];

const diagWord = v => v === true ? "yes" : v === false ? "no" : String(v);

function diagLines(kinds, values, skipZero) {
  const out = [];
  if (!values || typeof values !== "object" || Array.isArray(values)) return out;
  for (const [field, kind] of Object.entries(kinds || {})) {
    if (!Object.hasOwn(values, field) || !diagOk(kind, values[field])) continue;
    if (skipZero && kind === "int" && values[field] === 0) continue;
    if (kind === "frames") out.push(`${field}:`, ...values[field].map(f => `  ${f}`));   // one frame a line
    else out.push(`${field}: ${diagWord(values[field])}`);
  }
  return out;
}

/* 0 -> A, 25 -> Z, 26 -> AA, 27 -> AB: a profile's label, by its place in the order the server shuffled */
function diagLetters(i) {
  let s = "";
  for (let n = i + 1; n > 0; n = Math.floor((n - 1) / 26)) s = String.fromCharCode(65 + (n - 1) % 26) + s;
  return s;
}

function diagText(answer, browser) {
  const fields = answer.fields || {}, report = answer.report || {};
  const made = report.sanguity && diagOk("day", report.sanguity.made) ? report.sanguity.made : "today";
  const lines = ["# Sanguity diagnostic report",
    `Made ${made} by a signed-in person, for a GitHub issue. It holds no names, records, values, addresses or secrets: only versions, switches, numbers and counts. Read it before attaching it.`];
  const section = (title, body) => { if (body.length) lines.push("", `## ${title}`, ...body); };
  for (const [key, title] of DIAG_SECTIONS) {
    let body = diagLines(fields[key], report[key]);
    if (key === "settings") {
      const dflt = report.settings_default || {};
      body = body.map(l => dflt[l.slice(0, l.indexOf(": "))] === false ? `${l} (changed)` : l);
    }
    section(title, body);
  }
  if (Array.isArray(report.errors)) {   // an admin's, when they asked (the server sends it to no one else)
    const n = report.errors.length;
    lines.push("", "## Recent errors", `errors: ${n}`, n ? "Newest first, since the server last started. Each says where in " +
      "Sanguity's code it happened, never what it was reading." : "None logged since the server last started.");
    report.errors.forEach((e, i) => lines.push("", `### Error ${i + 1}`, ...diagLines(fields.error, e)));
  }
  if (Array.isArray(report.profiles)) {
    const n = report.profiles.length;
    lines.push("", "## What you can see", `profiles: ${n}`);
    if (n) lines.push("Counts not listed are 0.");
    report.profiles.forEach((p, i) => lines.push("", `### Profile ${diagLetters(i)}`, ...diagLines(fields.profile, p, true)));
  }
  section("This browser", diagLines(fields.browser, browser));
  return lines.join("\n") + "\n";
}

/* the downloaded file's name, from two of the report's typed fields */
function diagFileName(report) {
  return `sanguity-diagnostic-${report.sanguity.version}-${report.sanguity.made}.txt`;
}

/* "Firefox 140 on Windows", "other browser on Linux", "Safari 18 on other system" */
function diagBrowserWords(b) {
  const name = !b.browser || b.browser === "other" ? "other browser"
    : b.browser_major != null ? `${b.browser} ${b.browser_major}` : b.browser;
  return `${name} on ${!b.os || b.os === "other" ? "other system" : b.os}`;
}

/* GitHub's bug form, with the version (the report's, never the footer's label) and the browser filled in; the person
   opens it, nothing is sent from here */
function diagIssueUrl(answer, browser) {
  return "https://github.com/sanguity/sanguity/issues/new?template=" + encodeURIComponent(answer.issue_template) +
    "&version=" + encodeURIComponent(answer.report.sanguity.version) + "&browser=" + encodeURIComponent(diagBrowserWords(browser));
}

/* ---------------------------------------------------------------- the page (Settings → You → Report a problem) */

/* this browser's facts, as diagBrowser reads them; read here, kept here */
function diagEnv() {
  const mq = q => matchMedia(q).matches, uad = navigator.userAgentData, theme = document.documentElement.dataset.theme;
  return {ua: navigator.userAgent, brands: uad?.brands || null, platform: uad?.platform || null, touchPoints: navigator.maxTouchPoints || 0,
    viewport: [innerWidth, innerHeight], screen: [screen.width, screen.height], dpr: devicePixelRatio, touch: mq("(pointer: coarse)"),
    scheme: mq("(prefers-color-scheme: dark)") ? "dark" : mq("(prefers-color-scheme: light)") ? "light" : "no-preference",
    theme: theme === "light" || theme === "dark" ? theme : null, reducedMotion: mq("(prefers-reduced-motion: reduce)"),
    forcedColors: mq("(forced-colors: active)"),
    contrast: ["more", "less", "custom"].find(c => mq(`(prefers-contrast: ${c})`)) || "no-preference",
    standalone: mq("(display-mode: standalone)"), serviceWorker: !!navigator.serviceWorker?.controller,
    cookies: navigator.cookieEnabled, offlineRecords: typeof SgOffline !== "undefined" && SgOffline.on()};
}

/* the card shown and wired (settings-nav.js, once Settings knows who's signed in). Make the report asks the server
   (an activity entry each time); a failure hides the last report and its text, so none is left to download as if new,
   and the button says Try again. canErrors: an admin with access to Install's pages (what the server allows), who gets
   the Include recent errors tick; ticking it while a report is shown makes the report again with the new choice, focus
   kept on the tick; ticking it before the first report only sets the next one. */
function reportStart(canErrors = false) {
  const card = document.getElementById("report");
  if (!card) return;
  const make = $("#reportMake"), msg = $("#reportMsg"), out = $("#reportOut"), pre = $("#reportText"), dl = $("#reportDl");
  const errorsBox = $("#reportErrors");
  if (canErrors) $("#reportErrorsRow").hidden = false;
  let text = "", name = "";
  dl.after(copyBtn(() => text, {what: "the report", sel: pre}));
  dl.onclick = () => {   // a file saved from memory, as the emergency card's (emergency.js ecSaveFile)
    if (!text) return;
    const url = URL.createObjectURL(new Blob([text], {type: "text/plain;charset=utf-8"})), a = el("a", {href: url, download: name, hidden: true});
    document.body.append(a); a.click(); a.remove();
    setTimeout(() => URL.revokeObjectURL(url), 60000);
    sayIn(msg, `Downloaded ${name}.`);
  };
  const run = async after => {
    if (make.getAttribute("aria-disabled") === "true") return;   // (not disabled: focus stays on it)
    make.setAttribute("aria-disabled", "true");
    try {
      const answer = await call(canErrors && errorsBox.checked ? "diagnostic?errors=1" : "diagnostic"), browser = diagBrowser(diagEnv(), answer.fields.browser);
      text = diagText(answer, browser);
      name = diagFileName(answer.report);
      pre.textContent = text;
      $("#reportLines").textContent = `Report shown in full: ${text.split("\n").length - 1} lines.`;
      $("#reportIssue").href = diagIssueUrl(answer, browser);
      out.hidden = false;
      make.textContent = "Make it again";
      sayIn(msg, "Report made. Read it before you download it.");
    } catch (e) {
      out.hidden = true;
      text = name = pre.textContent = "";
      sayIn(msg, e.message, true);
      make.textContent = "Try again";
    } finally {
      make.removeAttribute("aria-disabled");
    }
    after.focus();
  };
  make.onclick = () => run(make);
  errorsBox.onchange = () => { if (!out.hidden) run(errorsBox); };
  card.hidden = false;
}
