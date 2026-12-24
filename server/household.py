"""Household (#1669): today across every profile a person is on, in one answer (GET /api/household,
routes_household.py). For each profile the account is a member of, and only those (main._profiles_for, read in the
same request; an admin's answer is their own memberships' too): today's scheduled medication doses with the dose logged
for each (typed, and the phone's), the As needed medications, the next few appointments, the follow-ups not done whose
date has passed or is within FOLLOWUP_DAYS, the medications running low by their supply count (running_low), the account's role there, what's new there since the account last looked
(whats_new.count: counts only, null when nothing is), and how many things wait for an owner or editor there (look.total;
null for a viewer). It reads only what each profile holds.

The doses are worked out as the profile's own Today works them out on the page, so the two agree:
  - which medications: meds.js:327 mrStarted (current, its latest span started by today);
  - the doses a schedule gives on a day: meds.js:361-367 mrDoses (= med_log.scheduled: paused lines, gaps between the
    times it was taken, its start and stop);
  - its As needed line: meds.js:369 mrAsNeeded;
  - each scheduled dose with the dose logged for it: medlog.js:89-97 doseMatchDays (the day before and after matched
    together, #1581, = med_log.match), the phone's doses (medlog.js:20-29 medLogLoad) among them.
A schedule line's times are wall-clock times of its own (med_reminders): "08:00" is listed as 08:00 whatever the zone.

It says what a schedule gives and what was logged; it never says a dose should be taken, or that one was missed.
Each profile's inputs are kept in memory (digest), never written, and nothing of them goes to a log line.
"""
import json, logging, threading, time
from datetime import date, timedelta

from . import clock, med_log

MOST_DOSES = 20        # a profile's scheduled doses listed; the rest counted (doses_more)
HOUSEHOLD_MOST = 30    # profiles in one answer; the rest counted (more)
LOOK_SECONDS = 1.5     # how long one answer reads waiting imports again, over all its profiles (look.total, #1671): one lab
                       # name matched on any profile makes every waiting import stale (jobs._stamp)
FOLLOWUP_DAYS = 14     # follow-ups dated up to this many days ahead (and every one whose date has passed)
APPOINTMENTS = 3       # the next appointments of each profile
DOSE_DAYS = 3          # typed doses kept in a digest: the server's day and this many either side (the phone's: one more)

log = logging.getLogger("sanguity.household")   # a profile that can't be read: its id, never its message (main.QuietTracebacks)


def _also(doses, need, logged, iso, zone=None):
    """(#1669) {medication's key: [that day's doses of it on none of its rows]}, oldest first, for the medications listed:
    one far from any scheduled time, or on a row past MOST_DOSES. As _logged, a typed one with who logged it ("by"), so
    the page draws every dose of the day that a log from it says it knew of."""
    drawn = [(x["med"], x["logged"]) for x in doses if x["logged"]] + [(x["med"], d) for x in need for d in x["logged"]]
    out = {}
    for x in sorted(logged, key=lambda d: str(d.get("t") or "")):
        if str(x.get("t") or "")[:10] != iso or not any(r["med"] == x["med"] for r in (*doses, *need)):
            continue
        d = _logged(x, zone)
        if (x["med"], d) in drawn:
            drawn.remove((x["med"], d))   # (the phone's have no id: two alike are two)
            continue
        out.setdefault(x["med"], []).append({**d, **({"by": x["by"]} if x.get("by") else {})})
    return out


def started(m, day):
    """meds.js mrStarted: a current medication (medications.current) one of whose spans has started by day ("YYYY-MM-DD")
    and hasn't ended before it."""
    from . import medications
    return medications.current(m, day) and any(not (s.get("from") and s["from"] > day) and (medications.runs(s, day) or not (s.get("to") and s["to"] < day))
                                               for s in m["spans"])


def _off(m, iso):
    return any(a <= iso <= b for a, b in m.get("gaps") or ())


def _as_needed(m, mine, iso):
    """meds.js:369 mrAsNeeded: its unpaused As needed line running on the day, or None."""
    if _off(m, iso) or (m.get("start") and m["start"] > iso):
        return None
    from . import med_reminders
    for r in mine:
        if r.get("asneeded") and r.get("from") and r["from"] <= iso and not med_reminders.off(r, iso):
            last, _ = med_reminders.ends(r, m)
            if not (last and last < iso):
                return r
    return None


def _zone_said(tz, zone):
    """{"tz"} of a time whose zone (tz) isn't the caller's (zone: a name, "" when not set, None: not asked), else {}."""
    return {"tz": tz} if tz and zone is not None and tz != zone else {}


def _logged(d, zone=None):
    if d is None:
        return None
    out = {"id": d.get("id"), "status": d.get("status"), "t": d.get("t")}
    if "app" in d:
        out["app"] = d["app"]
    if d.get("amount") is not None:
        out["amount"], out["unit"] = d["amount"], d.get("unit") or ""
    if d.get("dose"):
        out["dose"] = d["dose"]
    out.update(_zone_said(d.get("tz"), zone))
    return out


def today_doses(meds, lines, doses, day, zone=None):
    """([scheduled dose of day], [As needed medication]) for a profile. meds: {key: {"name", "spans", "start", "stop",
    "gaps", "held", "unlisted", "change"}} (the medications the page lists: one hidden, or whose import was undone, isn't there and gives none);
    lines: med_reminders.listing's; doses: typed and the phone's, {"id" (None for the phone's), "med", "t", "status",
    "slot", "asneeded", "amount"?, "unit"?, "dose"?, "app"?}; day: the caller's date; zone: the name of their zone ("" when not set), for a time in another to say it. Each dose {"med", "name", "at",
    "amount", "unit", "logged": {"id", "status", "t", "amount"?, "unit"?, "app"?, "dose"?, "tz"?} | None, "tz"? (its line's)}, by time then name;
    each As needed {"med", "name", "amount", "unit", "logged": [the same shape: that day's doses of it not matched to a
    scheduled one, oldest first]}, by name."""
    from . import med_reminders
    iso = day.isoformat()
    around = [day - timedelta(days=1), day, day + timedelta(days=1)]
    near = {d.isoformat() for d in around}
    got, need = [], []
    for key, m in meds.items():
        mine = med_reminders.on_today(m, [r for r in lines if r.get("med") == key and not r.get("paused")], started(m, iso), iso)
        if not mine:
            continue
        sched = []
        for d in around:
            di = d.isoformat()
            sched += sorted(((f"{di}T{at}", {**(a or {}), "tz": r.get("tz")}) for r in mine
                             for at, a in med_log.scheduled([r], d, m.get("stop"), m.get("gaps") or (), m.get("start"), m.get("ended"), m.get("ended_by"))), key=lambda x: x[0])
        theirs = [x for x in doses if x.get("med") == key and str(x.get("t") or "")[:10] in near]
        other = theirs
        if sched:
            matched, other = med_log.match(sched, theirs)
            for (at, a), x in zip(sched, matched):
                if at[:10] == iso:
                    got.append({"med": key, "name": m.get("name") or "", "at": at[11:16], "amount": a.get("amount"),
                                "unit": a.get("unit") or "", "logged": _logged(x, zone), **_zone_said(a.get("tz"), zone)})
        r = _as_needed(m, mine, iso)
        if r is not None:
            usual = r.get("dose") if isinstance(r.get("dose"), dict) else {}
            need.append({"med": key, "name": m.get("name") or "", "amount": usual.get("amount"), "unit": usual.get("unit") or "",
                         "logged": [_logged(x, zone) for x in sorted(other, key=lambda x: str(x.get("t") or ""))
                                    if str(x.get("t") or "")[:10] == iso]})
    got.sort(key=lambda d: (d["at"], d["name"].lower(), d["med"]))
    need.sort(key=lambda d: (d["name"].lower(), d["med"]))
    return got, need


# ---------------------------------------------------------------- each profile's inputs, kept (the digest)
# Putting a profile's medications together decrypts all its records: a household of five opened each morning would
# do it five times a load. What a profile's part reads is kept here in memory, never written, per profile, until its
# records change (records_rev moves on every dose, schedule line, follow-up and import), its phone file changes, or
# the server's day turns (the doses kept are the days around it). Never in records' 4-profile cache: opening Household
# mustn't push out the profile someone has open. Read only for a profile the caller is a member of (build()).
_digests, _lock = {}, threading.Lock()


def _key(db, pid):
    from . import watch_store
    r = db.execute("SELECT records_rev, created FROM profiles WHERE id=?", (pid,)).fetchone()
    if r is None:
        return None
    return r["records_rev"], r["created"], watch_store.stamp(db, pid), clock.today().isoformat()


def _meds(db, pid, rev, held=None):
    """{key: {"name", "spans", "start", "stop", "ended", "ended_by", "gaps", "held", "unlisted", "change"}} of the medications the records page lists (none hidden). held:
    a dict the records read are left in, {"key": rev, "data"} (digest)."""
    from . import medications, records
    body = records.cached_body(pid, rev)
    data = json.loads(body) if body else (records.assemble(db, pid) or {})
    if held is not None:
        held.update(key=rev, data=data)
    out = {}
    for m in data.get("medications") or []:
        if isinstance(m, dict) and m.get("key"):
            out[m["key"]] = {"name": m.get("name") or "", "start": m.get("start"), "stop": m.get("stop"), "ended": m.get("ended"), "ended_by": m.get("ended_by"),
                             "spans": [{"from": x.get("from"), "to": x.get("to"), "open": bool(x.get("open")), "title": x.get("title") or "",
                                        **{k: x[k] for k in ("still", "until") if k in x}}
                                       for x in m.get("spans") or [] if isinstance(x, dict)],
                             "gaps": medications.gaps(m), "held": bool(m.get("held")), "unlisted": bool(m.get("spans")) and medications.unlisted(medications.lead(m["spans"])),
                             "change": {"marked": (m.get("own") or m.get("change") or {}).get("marked")}}   # (med_reminders.stopped_at)
    return out


def _read(db, pid, key, held=None):
    from . import calendar, followups, med_reminders, watch_store
    today = date.fromisoformat(key[3])
    near = lambda n: ((today - timedelta(days=n)).isoformat(), (today + timedelta(days=n)).isoformat())   # noqa: E731
    lines = med_reminders.listing(db, pid)
    meds, phone = {}, []
    if any(not r.get("paused") for r in lines):
        meds = _meds(db, pid, key[:2], held)
        lo, hi = near(DOSE_DAYS + 1)
        rows = (watch_store.load(db, pid) or {}).get("med_doses")
        rows = rows if isinstance(rows, list) else []   # the phone's file is the receiver's: whatever its shape
        phone = [r for r in rows if isinstance(r, list) and r and lo <= str(r[0])[:10] <= hi]
    lo, hi = near(DOSE_DAYS)
    doses = [{"id": d["id"], "med": d["med"], "t": d["t"], "status": d["status"], "slot": d["slot"], "asneeded": d["asneeded"],
              "amount": d["amount"], "unit": d["unit"], "tz": d["tz"], "by": d["by"]}
             for d in med_log.listing(db, pid) if lo <= str(d["t"] or "")[:10] <= hi]
    fus = [{"id": f["id"], "text": f.get("text") or "", "due": f["due"],
            "about": {"id": f["about"].get("id"), "title": f["about"].get("title") or ""} if isinstance(f.get("about"), dict) else None}
           for f in followups.listing(db, pid) if not f.get("done") and f.get("due")]
    return {"meds": meds, "lines": lines, "doses": doses, "phone": phone, "followups": fus,
            "upcoming": calendar.upcoming_rows(db, pid)}


def digest(db, pid, held=None):
    """The profile's inputs for today: {"meds", "lines", "doses", "phone", "followups", "upcoming"}, kept until its
    records, its phone file or the server's day change; None for no such profile. The medications are put together
    only for a profile with a schedule line not paused, and left in held (a dict of the caller's, for this request alone)
    when they were, for the news count to read too (whats_new.count). The caller checks the membership first."""
    from . import records
    with records._snapshot(db):   # the key and what it keys read from one state of the database
        key = _key(db, pid)
        if key is None:
            return None
        with _lock:
            hit = _digests.get(pid)
            if hit and hit["key"] == key:
                return hit["part"]
        part = _read(db, pid, key, held)
    with _lock:
        _digests[pid] = {"key": key, "part": part}
    return part


def forget(pid=None):
    """Drop what's kept for a profile (records.forget calls it), or for all."""
    with _lock:
        if pid is None:
            _digests.clear()
            _lows.clear()
        else:
            _digests.pop(pid, None)
            _lows.pop(pid, None)


# ---------------------------------------------------------------- what's running low, as the Overview's line says it
_lows = {}   # by profile: (what it was counted from, the rows)


def running_low(db, pid, day, held=None):
    """[{"med", "name", "days_left", "end"}] of the profile's current medications whose supply is running low on day by
    supply.estimate's count, the soonest end first: those supply.js supplyLows names on the Overview. Kept until the
    records, the phone's file, the day or the profile's days before change. held: digest's; left the records here when
    they're put together for this, for the news and what waits to read too. The caller checks the membership first."""
    from . import records, settings, supply, watch_store
    with records._snapshot(db):
        r = db.execute("SELECT records_rev, created FROM profiles WHERE id=?", (pid,)).fetchone()
        if r is None:
            return []
        at, lead = (r["records_rev"], r["created"]), settings.effective(db, pid, None)[supply.LEAD_SETTING][0]
        key = (at, watch_store.stamp(db, pid), day.isoformat(), lead)
        with _lock:
            kept = _lows.get(pid)
        if kept and kept[0] == key:
            return kept[1]
        if held and held.get("key") == at:
            data = held["data"]
        else:
            body = records.cached_body(pid, at)
            data = json.loads(body) if body else (records.assemble(db, pid) or {})
            if held is not None:
                held.update(key=at, data=data)
        got = [e for e in supply.estimate(db, pid, day, lead=lead, data=data).values() if e["low"] and not e["off"] and e["end"]]
        rows = [{"med": e["key"], "name": e["name"] or "", "days_left": e["days_left"], "end": e["end"]} for e in sorted(got, key=lambda e: e["end"])]
    with _lock:
        _lows[pid] = (key, rows)
    return rows


# ---------------------------------------------------------------- the answer

def _hm(at, zone):
    """An appointment's time as "HH:MM": an instant's in zone (the server's own when None), a wall time as written."""
    if at is None:
        return None
    return (at.astimezone(zone) if at.tzinfo else at).strftime("%H:%M")


def part(db, p, day, zone, held=None):
    """One profile's part of the answer: p is a row of main._profiles_for (the caller's membership, read in this
    request); day the caller's date; zone the caller's (a ZoneInfo, or None for the server's own); held: digest's."""
    from . import calendar
    dg = digest(db, p["id"], held)
    if dg is None:
        raise LookupError("no such profile")
    of = med_log.phone_med([{**m, "key": k} for k, m in dg["meds"].items()])
    phone = [{"id": None, "med": of(d["name"], d["t"][:10]), "t": d["t"], "status": d["status"], "slot": None,
              "asneeded": False, "app": d["app"], "dose": d["dose"]}
             for d in med_log.phone_doses({"med_doses": dg["phone"]}, zone or clock.now().astimezone().tzinfo)]
    mine = getattr(zone, "key", None) or ""
    doses, need = today_doses(dg["meds"], dg["lines"], dg["doses"] + phone, day, mine)
    last = (day + timedelta(days=FOLLOWUP_DAYS)).isoformat()
    iso = day.isoformat()
    also = _also(doses[:MOST_DOSES], need, dg["doses"] + phone, iso, mine)
    fus = sorted((f for f in dg["followups"] if f["due"] <= last), key=lambda f: (f["due"], f["id"]))
    return {"id": p["id"], "name": p["name"], "role": p["role"], "demo": bool(p.get("demo")),
            "doses": doses[:MOST_DOSES], "doses_more": max(0, len(doses) - MOST_DOSES), "asneeded": need,
            "also": also,
            "appointments": [{"day": a["day"].isoformat(), "at": _hm(a["at"], zone), "title": a["title"], "where": a["where"],
                              "who": a["who"], "source": a["source"]}
                             for a in calendar.pick(dg["upcoming"], day, zone)[:APPOINTMENTS]],
            "followups": [{**f, "passed": f["due"] < iso} for f in fus],
            "supply": [], "news": None, "look": None}   # build's: supply what's running low, news the caller's own marker's (whats-new 4), look for owners and editors (#1671)


def opens_first(db, uid, profiles):
    """(household 4) Whether the app opens on Household for this person (GET /api/me's household_start): their Start on
    Household is on and they're on two or more profiles that aren't the demo. profiles: main._profiles_for's."""
    from . import settings
    if sum(1 for p in profiles if not p.get("demo")) < 2:
        return False
    return settings.effective(db, None, uid)["household.start"][0] is True


def build(db, s, profiles, ip):
    """The answer for signed-in session s: profiles are main._profiles_for(db, s["id"]), the account's memberships read
    in this request, and nothing else is read: never a profile not among them, whoever s is (an admin's are their own
    memberships too). household.left's ids not among them are ignored. Each part built is logged in its profile's
    activity as looked at on Household, once a session."""
    from . import activity, config, demo, look, med_reminders, settings, whats_new
    mine = settings.effective(db, None, s["id"])
    name = mine["dates.timeZone"][0]
    zone = med_reminders._zone(name)
    day = settings.local_now(db, s["id"]).date()
    chosen = mine["household.left"][0]
    if isinstance(chosen, list):
        left = set(chosen)
    else:
        did = None if config.DEMO else demo.profile_id(db)   # (in demo mode the demo profile is all there is)
        left = {did} if did is not None else set()
    shown = [p for p in profiles if p["id"] not in left]
    out, until = [], time.monotonic() + LOOK_SECONDS
    for p in shown[:HOUSEHOLD_MOST]:
        held = {}   # the profile's records, if its digest puts them together: once for the doses and the news (#1670)
        try:
            got = part(db, p, day, zone, held)
        except Exception:   # weakened: one profile that can't be read is said as such, the rest still answer
            log.exception("household: profile %s couldn't be read", p["id"])
            out.append({"id": p["id"], "name": p["name"], "role": p["role"], "demo": bool(p.get("demo")), "error": True})
            continue
        try:
            got["supply"] = running_low(db, p["id"], day, held)
        except Exception:   # weakened: a count that fails says nothing is running low; the profile's doses still answer
            log.exception("household: the supply on profile %s couldn't be counted", p["id"])
        try:
            news = whats_new.count(db, s["id"], p["id"], day, held)   # (#1670, whats-new 4) what's new to this person there: counts only
            got["news"] = news if news["imports"] else None
        except Exception:   # weakened: a count that fails leaves news null; the profile's doses still answer (#1670)
            log.exception("household: what's new on profile %s couldn't be counted", p["id"])
        if p["role"] in ("owner", "editor"):   # (#1671) how many are waiting for you there: theirs alone, as the list is
            try:
                got["look"] = look.total(db, p["id"], s["id"], held, until)
            except Exception:   # weakened: a count that fails leaves look null; the profile's doses still answer (#1671)
                log.exception("household: what's waiting on profile %s couldn't be counted", p["id"])
        activity.once(db, s, p["id"], "view", ip, {"on": "household"}, key="household")
        out.append(got)
    return {"day": day.isoformat(), "zone": name or None, "profiles": out, "more": max(0, len(shown) - HOUSEHOLD_MOST),
            "left": [{"id": p["id"], "name": p["name"]} for p in profiles if p["id"] in left]}
