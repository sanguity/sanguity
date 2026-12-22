/* Sanguity · the records page's first questions, asked as the page is read (#1321, cold load 3b). The boot (app.js)
   asks who's signed in, then the records, then the rest, one after another, and only once every script has arrived.
   This asks the same sooner: who's signed in (me) and their own settings (settings/user, dates.js) at once; once "me"
   answers, for the profile the page will open (chosen as app.js and nav.js SgNav.profiles choose it: the address's,
   else this browser's last, else the first), its records, settings, watch data, what's new on Latest, its cycle
   records for an owner or editor (cycle.js), and the labs' explanations (explain.js); and as the records answer, what
   others' imports brought (news.js) and the visits its workout rules count (health-data.js). Nothing the boot wouldn't ask:
   no profile's while the account must change its password or set up two-factor, when Household opens instead, or
   when the address names a profile that isn't theirs. Each answer (unless it failed or returned 5xx, which is dropped
   so the boot asks again; a failure of the explanations, What's new or the visits is kept, as the page does without them)
   goes, once, to the first util.js api() that asks the same (a GET with no options of its own), through fetch:
   offline.js, deferred, wraps fetch after this, so it keeps and answers what's handed over as it does any answer. "me" is handed over once the asks it leads to are made (#2014:
   the boot, already waiting for a late one, read it first and asked for the records a second time). At the ready mark
   app.js calls sgEarlyEnd(): what nobody took is let go, its download cancelled (sgEarlyEnd.left names it, for the
   browser check). In <head> before the stylesheets and not deferred, so
   it runs as soon as it arrives (a script after a stylesheet waits for it). A condition added in app.js or nav.js
   belongs here too. */
"use strict";
const sgEarlyEnd = (() => {
  const real = window.fetch.bind(window), got = new Map();
  let done = false;
  const plain = o => !!o && o.cache === "no-store" && o.credentials === "same-origin"
    && Object.keys(o).every(k => k === "cache" || k === "credentials" || k === "headers") && !Object.keys(o.headers || {}).length;
  const cancel = r => r.body?.cancel();   // a body nobody will read, else its download stays open (#2014)
  const quiet = path => /^(explanations|lab-test-pages|profiles\/\d+\/(news|visit-workouts))$/.test(path);   // the page does without these when they fail: asked once, not again
  const ask = (path, first = r => r) => {   // first: what to do with the answer before anyone gets it
    const p = real("api/" + path, {cache: "no-store", credentials: "same-origin", headers: {}}).then(first);
    got.set(path, p);
    const drop = () => got.get(path) === p && !quiet(path) && got.delete(path);
    p.then(r => { if (r.status >= 500 && drop()) return cancel(r); }, drop).catch(() => {});   // (offline, or a 5xx: let go so boot asks again)
  };
  window.fetch = function (input, opts) {
    const path = typeof input === "string" && input.startsWith("api/") ? input.slice(4) : null;
    if (path !== null && got.has(path) && plain(opts)) { const p = got.get(path); got.delete(path); return p; }
    return real(input, opts);
  };
  ask("settings/user");
  const forMe = me => {
    if (done || !me || me.user.must_change_pw || me.user.needs_two_factor) return;
    if (me.household_start && !location.search && !location.hash) return;   // Household opens (app.js)
    const list = me.profiles || [];
    let named = null, want = 0;
    try { named = new URLSearchParams(location.search).get("profile"); } catch (e) {}
    if (named && !list.some(x => String(x.id) === named)) return;   // not theirs: none is opened (nav.js missing)
    try { want = +(named || localStorage.getItem("ht-profile")); } catch (e) {}
    const p = list.find(x => x.id === want) || list[0];
    if (!p) return;
    const of = part => `profiles/${p.id}/${part}`;
    let wait = 2, rules = false;   // visit-workouts: once both have answered, and only where there are rules (health-data.js hAsk)
    const both = () => { if (!--wait && rules && !done) ask(of("visit-workouts")); };
    ask(of("data"), r => {   // what's new reads the records this one puts together: asked with its answer, never beside it
      // (not on a 204, no records: the boot may open the guide instead)
      if (r.status === 200 && !done) { ask(of("news")); both(); }
      return r;
    });
    ask(of("settings"), async r => {
      try { rules = r.ok && (await r.clone().json()).visitWorkouts?.length > 0; } catch (e) {}   // (not JSON: the boot says so)
      both();
      return r;
    });
    for (const part of ["watch", "latest/seen"]) ask(of(part));
    if (p.role === "owner" || p.role === "editor") ask(of("cycle"));
    ask("explanations");
    ask("lab-test-pages");
  };
  ask("me", async r => {
    try { if (r.ok) forMe(await r.clone().json()); } catch (e) {}   // (not JSON: the boot says so)
    return r;
  });
  const end = () => {
    done = true;
    end.left = [...got.keys()];
    for (const p of got.values()) p.then(cancel).catch(() => {});
    got.clear();
  };
  return end;
})();
