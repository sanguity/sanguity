// The theme, applied before the page draws (loaded in <head>, so there's no flash of the other theme): this browser's
// own choice (the light/dark toggle, "ht-theme") if it has one, else the account's default theme (#45) as last seen here
// ("ht-theme-default", kept by applyTheme in util.js), else the system's. And the person's In-range results, when Green
// (#1108, "ht-inrange", kept there too), their tone when Cool (#1316, "ht-tone": warm, the default, needs nothing), and
// their text size when Large or Larger (#1688, "ht-text-size": the root's size, so nothing is drawn at the old size first).
try { const t = localStorage.getItem("ht-theme") || localStorage.getItem("ht-theme-default"); if (t === "light" || t === "dark") document.documentElement.dataset.theme = t;
  if (localStorage.getItem("ht-inrange") === "green") document.documentElement.dataset.inrange = "green";
  if (localStorage.getItem("ht-tone") === "cool") document.documentElement.dataset.tone = "cool";
  const z = localStorage.getItem("ht-text-size"); if (z === "large" || z === "larger") document.documentElement.dataset.textSize = z; } catch (e) {}
