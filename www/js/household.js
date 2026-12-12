/* Household (#1669, household 3): today for every profile the account is on, from GET api/household (server/household.py),
   its rows Today's own (doserow.js); logs what the person says happened through each profile's own routes, never says a
   dose should be taken; reads no profile's records; plain script, one global scope. This part: a profile's part of the
   answer made into the inputs doseList draws. */

// the answer drawn, zToday() at its load, the profiles whose section is closed
const HH = {answer: null, seen: null, closed: new Set()};
const HH_NEW_DAY = "It's a new day: today's doses are shown again, and nothing was logged. Log a dose from the day before on its medication's page.";

const hhRole = role => role === "owner" ? "you're an owner" : role === "editor" ? "you're an editor" : role === "viewer" ? "you can view" : role;

// doseList builds every button's name and its toast from med.name: on Household those say whose the dose is
const hhMed = (p, x) => ({key: x.med, name: `${x.name} for ${p.name}`, shown: x.name});

// what the answer says was logged, in the shape Today's rows read (doserow.js: ts, phone, dose, app, amount, unit)
const hhLogged = lg => lg ? {...lg, ts: zParse(lg.t), phone: lg.id == null, dose: lg.dose || "", note: ""} : null;

// a profile's scheduled doses of the day, in the answer's order; n of of: which of the doses of one medication at one time
function hhDoses(p) {
  const total = {}, seen = {};
  for (const x of p.doses) { const k = x.med + " " + x.at; total[k] = (total[k] || 0) + 1; }
  return p.doses.map(x => {
    const k = x.med + " " + x.at;
    seen[k] = (seen[k] || 0) + 1;
    return {med: hhMed(p, x), s: {at: x.at, amount: x.amount, unit: x.unit}, d: hhLogged(x.logged), n: seen[k], of: total[k]};
  });
}

const hhAsNeeded = p => p.asneeded.map(x => ({med: hhMed(p, x), dose: {amount: x.amount, unit: x.unit},
                                              logged: (x.logged || []).map(hhLogged)}));

const hhApptWhen = a => fmtD(dayTs(a.day)) + (a.at ? " · " + mrTime(a.at) : "");
const hhFollowWhen = f => "by " + fmtD(dayTs(f.due)) + (f.passed ? " · date passed" : "");

/* the log dialog's send for profile pid: POSTs the dose; while one is on its way a second call sends nothing (doseSheet
   has no hold of its own), so a double submit logs one dose. done(reply) after a saved one */
function hhSender(pid, {done}) {
  let busy = false;
  return async (out, msg) => {
    if (busy) return;
    busy = true;
    try {
      sayIn(msg, "Saving…");
      let r, j;
      try { r = await api(`profiles/${pid}/medications/doses`, {method: "POST", body: JSON.stringify(out)}); j = await r.json().catch(() => ({})); }
      catch (err) { sayIn(msg, "Couldn't reach the server: " + err.message, true); return; }
      if (!r.ok) { sayIn(msg, typeof j.detail === "string" ? j.detail : `Couldn't save the dose (${r.status}).`, true); return; }
      done(j);
    } finally { busy = false; }
  };
}
