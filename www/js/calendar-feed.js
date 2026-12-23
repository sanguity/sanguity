/* Sanguity · Sharing page: the calendar feed (#51; server/routes_calendar.py; on Settings until #168). Its own block:
   make a private feed of the profile for your own calendar app, see its address once with setup steps, change how
   much it says, get a new address, or turn it off. Owners also see and can turn off everyone's feeds.
   Follows the page's profile picker (#profile, filled by sharing.js) without changing sharing.js. Like the profile's
   other parts (settings.js setShow), till the profile picked has its feed drawn, the last one's can't be used (busy);
   what's answered for a profile no longer picked is said in a toast with its name, never drawn under another's (#367:
   a feed's address, shown once, never under another profile's name). While a sharing port is on (#1339), a feed can be
   made for the internet, and moved there or back with a new address. */
"use strict";   // $, el and api come from util.js, copyBtn from util-app.js; qrShow from qr.js
/* Calendar feed's sentence under its title (#1311, sharing.js's sidebar, o.found): whether your feed of the profile pid
   is on, and when your calendar app last fetched it, once it's loaded (CAL_NOW: {pid, feed}) */
let CAL_NOW = null;
function calFound(pid) {
  if (!CAL_NOW || CAL_NOW.pid !== pid) return null;
  const f = CAL_NOW.feed;
  return !f ? "Your calendar feed is off." : `Your calendar feed is on; ${f.last_fetched
    ? `your calendar app last fetched it on ${fmtD(f.last_fetched * 1000)}.` : "your calendar app hasn't fetched it yet."}`;
}
(() => {
  let pid = null, me = null, loads = 0;   // loads: the last load's number, the one drawn
  const card = $("#calendar"), msg = $("#calMsg");
  const say = (text, bad = false) => sayIn(msg, text, bad);   // shown and said (util.js, #209)
  const zone = () => { try { return Intl.DateTimeFormat().resolvedOptions().timeZone || null; } catch (e) { return null; } };
  const when = t => t ? fmtDT(t * 1000) : "not yet";   // this person's time zone and format (dates.js)
  const SAYS = {minimal: "Minimal", full: "Full"};
  let NET_AT = null;   // (#1339, sharing-port 5) the sharing address while a sharing port is on (the listing's sharing), else null
  const netLocal = () => !!NET_AT && localUrl(NET_AT);   // it's a local address itself, so not the internet's (share-links.js)

  async function call(path, method = "GET", body) {
    const r = await api(path, {method, body: body === undefined ? undefined : JSON.stringify(body)});
    if (r.status === 401 && method === "GET") { location.replace("login.html"); throw new Error("signed out"); }   // (a change: said, util.js SIGNED_OUT)
    const j = r.status === 204 ? null : await r.json().catch(() => ({}));
    if (!r.ok) throw new Error((typeof j.detail === "string" && j.detail) || r.status + " " + r.statusText);
    return j;
  }

  /* where a calendar app elsewhere could reach this address (a URL), or why it may not */
  function reach(u) {
    const local = localAddress(u.hostname);   // (share-links.js, #1679)
    const notes = [];
    if (u.protocol === "http:") notes.push("This address uses plain HTTP, so the feed and its token travel unencrypted. Put Sanguity behind HTTPS first if your calendar fetches it over the internet.");
    if (local) notes.push("This server's address only works on your own network (or tailnet): your phone's calendar updates only while it's there, and Google Calendar and Outlook on the web can't reach it at all.");
    return notes.join(" ");
  }

  /* the address's Copy and its QR code, the app's one each (#495): the code behind its button, for a phone's calendar */
  const copy = copyBtn(() => $("#calUrl").value, {what: "the feed's address", sel: $("#calUrl")});
  copy.id = "calCopy";
  $("#calCopy").replaceWith(copy);
  let qr = null;
  const unQr = () => { qr?.btn?.remove(); qr?.fig?.remove(); qr = null; };
  function showSetup(path, base) {   // base: the server's public address, where one is set (#1009)
    const u = new URL(path, base || location.href.replace(/[^/]*$/, "")), url = u.href;
    $("#calUrl").value = url;
    unQr();
    qr = qrShow(url, {what: "the feed's address", caption: "Scan it with the phone's camera to take the address there, then subscribe to it.", field: true});
    if (qr) { copy.after(qr.btn); $("#calSetup .cal-url").after(qr.fig); }
    const r = reach(u);
    // (#1679) at a local address, where the public address is set (or while a sharing port is on, #1339, the feed's switch, or where a local sharing address is set), as beside a share link
    $("#calReach").replaceChildren(r, ...localAddress(u.hostname) ? [" ", ...(!NET_AT ? publicAddressAt() : netLocal() ? sharingAddressAt() : ["Turn on “From the internet”, above, for an address they can reach."])] : []);
    $("#calReach").hidden = !r;
    $("#calSetup").hidden = false;
    $("#calUrl").focus();
    $("#calUrl").select();
  }

  async function load() {
    const n = ++loads;
    await datesReady();   // times below in this person's zone and format (dates.js; read once per page)
    if (!pid || n !== loads) return;
    let d;
    try { d = await call(`profiles/${pid}/calendar`); }
    catch (e) { if (n === loads) { card.hidden = true; busyPart(card, false); CAL_NOW = null; sideFound(); } return; }
    if (n !== loads) return;   // loaded again since (another profile picked, or this one away and back): that one's drawn
    CAL_NOW = {pid, feed: d.mine}; sideFound();
    NET_AT = d.sharing?.address || null;
    $("#calNetRow").hidden = !NET_AT;   // a new feed's box: only while a sharing port is on (its ticked state kept as the person left it)
    if (NET_AT) $("#calNetHint").textContent = `At ${NET_AT}${netLocal()
      ? ", a local address: only for a calendar app on this computer or its network." : ". Google Calendar and Outlook on the web fetch from the internet."} Without it, a calendar app gets updates only where Sanguity itself can be reached.`;
    busyPart(card, false);
    card.hidden = false;
    $("#calSetup").hidden = true;
    $("#calUrl").value = ""; unQr();
    const f = d.mine;
    $("#calNew").hidden = !!f;
    $("#calHave").hidden = !f;
    if (f) {
      $("#calStatus").textContent = `Your feed is on: made ${when(f.created)}${f.rotated ? `, address changed ${when(f.rotated)}` : ""}. ` +
        `Last fetched by your calendar app: ${when(f.last_fetched)}.`;
      $("#calDetailsNow").value = f.details;
      $("#calLabsNow").checked = f.labs;
      $("#calMedsNow").checked = f.meds;   // medication reminders (#162)
      shown = {details: f.details, labs: f.labs, meds: f.meds};
      $("#calNetNowRow").hidden = !NET_AT && !f.internet;   // (#1339) a marked feed keeps its switch, to turn it off
      $("#calNetNow").checked = f.internet;
      $("#calNetNowHint").textContent = NET_AT ? `At ${NET_AT}. Changing it gives your feed a new address: subscribe again with it.`
        : "No sharing port is on now, so this does nothing until one is. Turning it off gives your feed a new address: subscribe again with it.";
    }
    const others = d.everyone || [];
    $("#calOthers").hidden = !others.length;
    $("#calList").replaceChildren(...others.map(o => el("tr", {},
      el("td", {text: o.username + (o.user_id === me ? " (you)" : "")}),
      el("td", {text: SAYS[o.details] + (o.labs ? ", with expected labs" : "") + (o.meds ? ", with medication reminders" : "") + (!o.internet || !NET_AT ? "" : netLocal() ? ", on the sharing port" : ", from the internet")}),
      el("td", {text: when(o.last_fetched)}),
      el("td", {class: "acts"}, el("button", {class: "btn small", type: "button", text: "Turn off", "aria-label": `Turn off ${possessive(o.username)} feed`,
        onclick: async ev => {
          const at = [...$("#calList").rows].indexOf(ev.currentTarget.closest("tr")), p = pid, name = nameOf(p);
          if (!await ask({title: `Turn off ${possessive(o.username)} calendar feed?`, message: "Their calendar app stops getting updates.",
                          action: "Turn off feed", danger: true})) return;
          const said = `${possessive(o.username)} feed is off.`;
          try { await call(`profiles/${p}/calendar/${o.id}`, "DELETE"); if (theirs(p, name, said)) return; await load(); say(said); }
          catch (e) { if (!theirs(p, name, e.message)) say(e.message, true); return; }
          // focus on the next feed's Turn off, else the one before's, else on what's left to press (#1204: on the page)
          focusNear([...$("#calList").rows], Math.max(at, 0), "button", $("#calNew").hidden ? $("#calRevoke") : $("#calCreate"));
        }})))));
  }

  /* a change to profile p's feed (name: its name) answered: false if p is still the one picked, for its words to be
     said here; else said in a toast with its name, and nothing drawn */
  const theirs = (p, name, text) => { if (pid === p) return false; toast(`${name}: ${text}`); return true; };
  /* a new address j for p's feed: shown, with its setup, only while p is picked (also once it's drawn again); else
     said in a toast with its name, the address not in it (it's shown once: Get a new address makes another) */
  async function made(p, name, j, said, mine) {
    const other = `${name}: ${said} Its address is shown once: pick ${name} and choose Get a new address to see it.`;
    if (pid !== p) { toast(other); return; }
    await load();
    if (pid !== p) { toast(other); return; }
    showSetup(j.path, j.base);
    say(mine);
  }
  $("#calCreate").onclick = async () => {
    const details = document.querySelector("input[name=calDetails]:checked").value, p = pid, name = nameOf(p);
    $("#calCreate").disabled = true;
    try {
      const j = await call(`profiles/${p}/calendar`, "POST", {details, labs: $("#calLabs").checked, meds: $("#calMeds").checked, tz: zone(), ...(NET_AT ? {internet: $("#calNet").checked} : {})});
      await made(p, name, j, "Calendar feed made.", "Your calendar feed is ready. Add it to your calendar app with the address below.");
    } catch (e) { if (!theirs(p, name, e.message)) say(e.message, true); }
    $("#calCreate").disabled = false;
  };
  $("#calRotate").onclick = async () => {
    const p = pid, name = nameOf(p);
    // (#1339) a marked feed says whether a sharing port is on: with none, the new address is the app's own, so its mark goes
    // (it would start answering there once a port is turned on); refused if the port went off since the page loaded
    const mark = CAL_NOW?.pid === p && CAL_NOW.feed?.internet ? {internet: !!NET_AT} : undefined;
    if (!await ask({title: "Get a new address?", message: "The old one stops working at once: you'll need to subscribe again with the new one."
                      + (mark && !NET_AT ? " It also comes off the sharing port, as none is on now." : ""),
                    action: "Get new address", danger: true})) return;
    const said = "New address made; the old one no longer works.";
    try { await made(p, name, await call(`profiles/${p}/calendar/rotate`, "POST", mark), said, said); }
    catch (e) { if (!theirs(p, name, e.message)) say(e.message, true); }
  };
  $("#calRevoke").onclick = async () => {
    const p = pid, name = nameOf(p);
    if (!await ask({title: "Turn off your calendar feed?", message: "Its address stops working. Remove the subscription from your calendar app too.",
                    action: "Turn off feed", danger: true})) return;
    try {
      await call(`profiles/${p}/calendar`, "DELETE");
      if (!theirs(p, name, "Your calendar feed is off.")) { await load(); $("#calCreate").focus(); say("Your calendar feed is off."); }   // (#1204: focus fell to the page)
    } catch (e) { if (!theirs(p, name, e.message)) say(e.message, true); }
  };
  /* what the feed says, changed at once, with an Undo (#272) that puts back what it was if it's still as set here */
  let shown = {};   // as loaded: {details, labs, meds}
  const patch = async body => {
    const p = pid, name = nameOf(p), [k] = Object.keys(body), was = shown[k];
    try { await call(`profiles/${p}/calendar`, "PATCH", body); if (pid === p) await load(); }
    catch (e) { if (!theirs(p, name, e.message)) say(e.message, true); return; }
    const said = "Saved. Your calendar app shows the change at its next refresh.";
    if (pid === p) sayIn(msg, said, false, {say: false});
    toast((pid === p ? "" : `${name}: `) + said, {action: "Undo", onAction: async () => {
      const now = (await call(`profiles/${p}/calendar`)).mine, back = now && now[k] === body[k];
      if (back) await call(`profiles/${p}/calendar`, "PATCH", {[k]: was});
      const text = back ? "Undone: the feed says what it did before." : "The feed was changed since, so it's left as it is.";
      if (pid === p) { await load(); say(text); } else toast(`${name}: ${text}`);
    }});
  };
  $("#calDetailsNow").onchange = () => patch({details: $("#calDetailsNow").value});
  $("#calLabsNow").onchange = () => patch({labs: $("#calLabsNow").checked});
  $("#calMedsNow").onchange = () => patch({meds: $("#calMedsNow").checked});   // (#162)
  /* (#1339, sharing-port 5) the feed's mark, changed with a new address: its base changes either way (the sharing address
     or the app's own) and the address is shown once, so its calendar apps subscribe again; a token given out for the app's
     own address never starts answering on the sharing port. Asked first; Cancel puts the switch back. */
  $("#calNetNow").onchange = async () => {
    const box = $("#calNetNow"), want = box.checked, p = pid, name = nameOf(p);
    const yes = await ask(want
      ? {title: netLocal() ? "Put your feed on the sharing port?" : "Let calendar apps fetch your feed from the internet?",
         action: netLocal() ? "Get new address" : "Get internet address",
         message: `Your feed gets a new address, at ${NET_AT}. The one it has now stops working at once: subscribe again with the new one.`}
      : {title: "Take your feed off the sharing port?", action: "Get new address",
         message: "Your feed gets a new address, which works only where Sanguity itself can be reached. The one it has now stops working at once: subscribe again with the new one."});
    if (!yes) { box.checked = !want; box.focus(); return; }
    const said = want ? "New address made, on the sharing port; the old one no longer works." : "New address made, not on the sharing port; the old one no longer works.";
    try { await made(p, name, await call(`profiles/${p}/calendar/rotate`, "POST", {internet: want}), said, said); }
    catch (e) { if (pid === p) box.checked = !want; if (!theirs(p, name, e.message)) say(e.message, true); }
  };
  // the address put away, focus on Get a new address, the feed's own controls (#1204: it fell to the page with Done)
  $("#calDone").onclick = () => { $("#calSetup").hidden = true; $("#calUrl").value = ""; unQr(); say(""); $("#calRotate").focus(); };

  /* follow the profile picker: sharing.js fills it, then sets its value */
  const sel = $("#profile");
  const pick = () => { const v = +sel.value; if (v && v !== pid) { pid = v; say(""); busyPart(card, true); load(); } };   // (busyPart: settings.js)
  sel.addEventListener("change", pick);
  new MutationObserver(pick).observe(sel, {childList: true});
  api("me").then(r => r.ok ? r.json() : null).then(j => { if (j) me = j.user.id; }).catch(() => {});
})();
