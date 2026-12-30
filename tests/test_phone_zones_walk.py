#!/usr/bin/env python3
"""Doses, flights and changes of the schedule in any order (server/phone_zones.py, server/phone_schedule.py), asked as the app
asks, and judged by a rule of the test's own: Judge keeps the moment of every dose taken and what the person's schedule is, and
asks nothing of the code but its answers. After every step: is a dose asked for again too soon, does a time that was taken open
again, is one silent that nothing was taken near, is a dose shown twice or lost, do Today, the medication's page, yesterday, the
week and the reminders agree, and does a row change by time alone? What it lets pass, and why, is said at each check.
Fictional data only.

  python3 tests/test_phone_zones_walk.py [how many walks] [the first one's number] [two]
"""
import collections, contextlib, datetime, random, re, sys, unittest
from unittest import mock
from zoneinfo import ZoneInfo

import test_phone_mode as mode   # sets phone mode's environment, before the app is imported
import test_phone_meds as made
import test_phone_reminders as rem

from server import db as dbm, med_reminders, phone_lines, phone_meds, phone_undo, records   # noqa: E402

NY, TOKYO, REF, HOUR, DAY, DAYS = "America/New_York", "Asia/Tokyo", phone_meds.ref("fictionamide"), 3600, 86400, made.DAILY
ZONES = ("America/New_York", "Asia/Tokyo", "Europe/London", "America/Los_Angeles", "America/Chicago", "America/Halifax", "Asia/Kolkata", "Asia/Kathmandu", "Asia/Bangkok",
         "Pacific/Auckland", "Pacific/Kiritimati", "Pacific/Pago_Pago", "UTC")
PLANS = {"daily": [(["08:00"], DAYS)], "evening": [(["22:30"], DAYS)], "two a day": [(["08:00", "20:00"], DAYS)], "two lines": [(["08:00"], DAYS), (["20:00"], DAYS)],
         "two close": [(["08:00"], DAYS), (["09:30"], DAYS)], "three uneven": [(["08:00", "13:00"], DAYS), (["21:30"], DAYS)], "other days": [(["09:00"], ["mo", "we", "fr"])],
         "weekly": [(["08:00"], ["we"])], "weekly evening": [(["21:00"], ["we"])], "twice a week": [(["08:00"], ["mo"]), (["08:00"], ["th"])]}
MOVES = ("08:00", "13:00", "20:00", "22:00", "01:00", "08:30", "09:30", "16:00")


def setUpModule():
    made.setUpModule()


def tearDownModule():
    made.tearDownModule()


def moment(day, hm, zone):
    return int(datetime.datetime.combine(day, datetime.time.fromisoformat(hm), ZoneInfo(zone)).timestamp())


def local(x, zone):
    return datetime.datetime.fromtimestamp(x, ZoneInfo(zone))


def same(d, zone):
    """Whether a dose was logged by the clock a zone has at that moment."""
    return local(d["x"], zone).utcoffset() == local(d["x"], d["zone"]).utcoffset()


def gap(lines):
    """The smallest time between two of the week's times of a plan's lines."""
    at = sorted({DAYS.index(d) * DAY + int(hm[:2]) * HOUR + int(hm[3:]) * 60 for x in lines for d in x["days"] for hm in x["times"]})
    return min([b - a for a, b in zip(at, at[1:])] + [at[0] + 7 * DAY - at[-1]]) if at else 7 * DAY


def widest(x):
    """The most time between two of a line's days."""
    at = sorted(DAYS.index(d) for d in x["days"])
    return max(b - a for a, b in zip(at, [*at[1:], at[0] + 7])) * DAY


def need(lines):
    """How long after a dose no other is asked for: half the smallest time between two; for one a week four days."""
    g = gap(lines)
    return 4 * DAY if g >= 7 * DAY else g / 2


class Judge:
    """What the person did, and what's wrong with the answers. plan: {a line's number: its times and days as the person set them, from, until, paused}."""
    def __init__(self):
        self.plan, self.taken, self.finds, self.passed, self.story = {}, {}, [], collections.Counter(), []
        self.before = None   # the last look
        self.gone = False    # whether the last change was of a line that had none of its days to keep
        self.old = []        # what a line had until it was changed: as plan's, ended the day before it counts so
        self.until = {}      # line -> the moment it counts from, as the answer said

    def running(self):
        """The plan's lines, a paused one too: what's twice a week stays so."""
        return list(self.plan.values())

    def find(self, what, *more):
        self.finds.append((what, more, list(self.story)))

    def times(self, look, lo, hi, quiet=False):
        """{moment: how many times the plan has then} between two moments, on the clock of the look. quiet: those with no reminder too."""
        out, d = collections.Counter(), local(lo, look["zone"]).date() - datetime.timedelta(days=1)
        while moment(d, "00:00", look["zone"]) < hi:
            for x in (*self.plan.values(), *self.old):
                if not x["paused"] and (x["on"] or quiet) and DAYS[d.weekday()] in x["days"] and max(x["from"], x["since"]) <= d.isoformat() <= (x["until"] or "9999"):
                    for hm in x["times"]:
                        if lo < (at := moment(d, hm, look["zone"])) < hi:
                            out[at] += 1
            d += datetime.timedelta(days=1)
        return out

    def _one_taken(self, look, at):
        """Whether one of two or more at one time, today's or yesterday's, is taken."""
        hm, zone = f"{local(at, look['zone']):%H:%M}", look["zone"]
        if local(at, zone).date() == local(look["t"], zone).date():
            return any(r["state"] and r["at"] == hm for r in look["today"]["today"])
        return sum(r["at"] == hm for r in look["page"]["log"].get("yesterday", {}).get("open", [])) < look["rows"][at]

    def _of(self, at, zone):
        """The plan's lines that have a time then, on the clock there."""
        day, hm = local(at, zone).date(), f"{local(at, zone):%H:%M}"
        return {i: x for i, x in self.plan.items() if not x["paused"] and x["on"] and hm in x["times"] and DAYS[day.weekday()] in x["days"] and x["from"] <= day.isoformat() <= (x["until"] or "9999")}

    def _as_long_as_there(self, at, look, last):
        """Whether the next dose asked for after one passed over is nearer than that to when it would have come had the person stayed where the last one was taken, or no
        more than nine hours later than it: a flight that far west makes each time as much later. After one skipped half a day."""
        coming, day = min((x for x in look["asked"] if x > look["t"]), default=0), local(last["due"], last["zone"]).date()
        there = min((x for on in (day + datetime.timedelta(days=n) for n in range(9)) for i in self.plan.values() if i["on"] and not i["paused"] and DAYS[on.weekday()] in i["days"]
                     and max(i["from"], i["since"]) <= on.isoformat() <= (i["until"] or "9999") for hm in i["times"] if (x := moment(on, hm, last["zone"])) > last["due"]), default=0)
        x0 = last["x" if last["status"] != "skipped" else "due"]
        if not there or at < coming and coming - x0 - (there - last["due"]) <= (9 if last["status"] != "skipped" else 12) * HOUR:
            return True
        return at < coming and abs(coming - x0 - (there - last["due"])) <= abs(at - x0 - (there - last["due"]))

    def look(self, look, did):
        """did: what was done since the last look: "time", "flight", "dose", "gone" (a dose taken back), or a change of the schedule."""
        was, self.before = self.before, look
        t, zone, asked = look["t"], look["zone"], look["asked"]
        doses = sorted((d for d in self.taken.values() if d["status"] != "skipped"), key=lambda d: (d["x"], d["due"]))
        # 1. too soon after the last dose
        for d in doses:   # (by every schedule there was since)
            d["need"] = min(d["need"], need(self.running()))
        if doses and self.running():
            d = doses[-1]
            if same(d, zone):   # what's asked next at home, where a change since may ask sooner than need(): halved by a flight at most
                d["home"] = min((max(at, t) - d["x"] for at in asked), default=d["home"])
            enough = d["need"] if d["home"] >= (5 * DAY if d["need"] == 4 * DAY else 1.6 * d["need"]) else min(d["need"], d["home"] / 2)
            if did == "dose" and d["due"] in asked:
                d["loose"] = True
            for at in sorted(asked):
                if (soon := max(at, t) - d["x"]) < enough - HOUR:
                    if same(d, zone) and not d["moved"]:
                        self.passed["asked soon: no flight since the dose, as at home"] += 1
                    elif d["loose"]:
                        self.passed["asked soon: more than two hours from its time, so it was open there too"] += 1
                    elif d["removed"]:
                        self.passed["asked soon: a line removed since, or one with no days yet, paused or ended given other times: its dose is for none, as at home"] += 1
                    elif at <= t and same(d, zone) or look["rows"][at] > 1 and (local(at, zone).date() > local(t, zone).date() or self._one_taken(look, at)):
                        self.passed["asked soon: an earlier time still open, or the second of two at one time, as at home"] += 1
                    elif soon >= (at - max((x for x in (*look["rows"], *(moment(local(t, zone).date(), r["at"], zone) for r in look["today"]["today"])) if x < at), default=0)) / 2 - HOUR:
                        self.passed["asked soon: half the time since the one before it, the last the line had until it was changed"] += 1
                    else:
                        self.find("too soon", did, f"{local(at, zone):%a %d %H:%M}", round(soon / HOUR, 1))
                        break
        # 2. a time a dose counted for opens by a change of the schedule
        if was and was["zone"] == zone and did not in ("time", "flight", "dose", "gone"):
            for at in sorted(asked - was["asked"]):
                if 0 < look["times"][at] <= was["times"][at] and look["rows"][at] <= was["rows"][at] and at > t - 12 * HOUR:   # (not one more at that time)
                    if did in ("times", "days") and self.gone:
                        self.passed["opened: a line with no days yet, paused or ended, given other times: its old ones are gone, as if removed"] += 1
                    elif did == "remove":
                        self.passed["opened: a line removed, its dose is for none, as at home"] += 1
                    elif not any(not same(x, zone) and not x["loose"] and abs(x["x"] - at) < 36 * HOUR for x in doses):
                        self.passed["opened: no flight, or one logged for no time there, as at home"] += 1
                    elif any(r["at"] == f"{local(at, zone):%H:%M}" and r["logged_id"] in self.taken and same(self.taken[r["logged_id"]], zone) for r in was["today"]["today"]):
                        self.passed["opened: a dose logged from the page here goes to the nearest time of the new schedule, as at home"] += 1
                    else:
                        self.find("opened again", did, f"{local(at, zone):%a %d %H:%M}")
        # 3. silent though nothing was taken near
        plan = sorted(self.times(look, t - 8 * DAY, t + 9 * DAY))
        for prev, at in zip(plan, plan[1:]):
            if at <= t or at in asked or at >= look["last"]:
                continue
            while prev in plan[1:] and at - prev < 4 * HOUR:   # (8:00 and 9:30 are the morning's)
                prev = plan[plan.index(prev) - 1]
            half = 4 * DAY if at - prev >= 7 * DAY else (at - prev) / 2
            off = min((abs(d["x" if d["status"] != "skipped" else "due"] - at) for d in self.taken.values()), default=9e9)
            if off <= half + HOUR:
                continue
            its, day = self._of(at, zone), local(at, zone).date().isoformat()   # (a day is a date: off until Kiritimati's Sunday, it has no Saturday in Kolkata)
            if its and all(day < self.until.get(i, "") for i in its):
                self.passed["silent: the answer to the change said from when it counts"] += 1
            elif its and all(day < x["since"] for x in its.values()):
                self.passed["silent: a day before the one the line was changed on, elsewhere"] += 1
            elif its and all(day < max(x.get("resumed", ""), self.until.get(i, ""), x["since"]) for i, x in its.items()):
                self.passed["silent: a day before the one a line was resumed on, elsewhere"] += 1
            elif was and was["zone"] == zone and was["times"][at] and at not in was["asked"]:
                self.passed["silent: as it was before the change"] += 1
            elif self._as_long_as_there(at, look, max(self.taken.values(), key=lambda d: (d["x" if d["status"] != "skipped" else "due"], d["due"]))):
                self.passed["silent: the doses there were as many, and the next is nearer to when it would have been asked for there, or little later"] += 1
            elif at - doses[-1]["x"] < 13 * HOUR and any(b["x"] - a["x"] <= HOUR and at - a["x"] < DAY for a, b in zip(doses, doses[1:])):
                self.passed["silent: two taken at once within the day before, so the second is for the next"] += 1
            elif not was or all(same(d, zone) for d in self.taken.values()):
                self.passed["silent: no flight, as at home"] += 1
            else:
                self.find("silent", did, f"{local(at, zone):%a %d %H:%M}", round(off / HOUR, 1))
                break
        # or pushed on further than a dose and a time too soon after it need
        lines = [x for x in self.plan.values() if x["on"] and not x["paused"] and not x["until"]]
        if lines and doses and did not in ("time", "dose", "gone"):
            most = max(widest(x) for x in lines)
            begins = min(moment(max(datetime.date.fromisoformat(x["from"]), local(t, zone).date()), "00:00", zone) for x in lines)
            if (coming := min((x for x in asked if x > t), default=9e9)) > begins + most + DAY + (4 * DAY if most >= 7 * DAY else DAY):
                self.find("asked late", did, f"{local(coming, zone):%a %d %H:%M}" if coming < 9e9 else "never")
        # 4. each dose once on Today, and all in the log
        shown = [r["logged_id"] for r in look["today"]["today"] if r["logged_id"]] + [x["id"] for r in look["today"]["any_time"] for x in r["logged"]]
        if len(shown) != len(set(shown)):
            self.find("shown twice", did)
        today = local(t, zone).date()
        for i, d in self.taken.items():
            if local(d["x"], zone).date() == today and i not in shown:
                self.find("lost on Today", did, i)
        if sorted(r["id"] for r in look["page"]["log"]["rows"]) != sorted(self.taken):
            self.find("lost in the log", did)
        # 5. the answers agree
        far = max((d["x"] for d in doses if not same(d, zone)), default=0)
        on = [x for x in look["lines"] if x["on"] and not x["paused"] and x["state"] not in ("ended",)]
        for day, rows in ((today, look["today"]["today"]), (today - datetime.timedelta(days=1), [{**r, "state": None} for r in look["page"]["log"].get("yesterday", {}).get("open", [])])):
            for r in rows:
                at = moment(day, r["at"], zone)
                if at <= t - 12 * HOUR or not any(r["at"] in [y["at"] for y in x["times"]] and max(x["from"], self.until.get(x["id"], "")) <= day.isoformat() <= (x["until"] or "9999")
                                                        and DAYS[day.weekday()] in x["days"] for x in on):
                    continue
                if r["state"] and at in asked and sum(x["at"] == r["at"] for x in rows) < 2:
                    self.find("taken and asked", did, r["at"])
                if not r["state"] and at not in asked:
                    if at < far and r["before_said"]:
                        self.passed["open and not asked: a dose taken since, which the row says"] += 1
                    else:
                        self.find("open and not asked", did, str(day), r["at"], r["before_said"])
        if look["today"]["week_said"] != look["page"]["log"]["week_said"] and look["today"]["week_said"] and look["page"]["log"]["week_said"]:
            self.find("the week differs", did, look["today"]["week_said"], look["page"]["log"]["week_said"])
        n = re.search(r"(\d+) of (\d+) scheduled", look["today"]["week_said"] or "")
        if n and today.weekday() == 0:   # on Monday the week is Today
            rows = [r for r in look["today"]["today"] if r["state"] or moment(today, r["at"], zone) <= t]
            if [int(x) for x in n.groups()] != [sum(r["state"] in ("taken", "late") for r in rows), len(rows)]:
                self.find("the week isn't Today's", did, n[0], [(r["at"], r["state"]) for r in rows])
        # 6. a row by time alone
        if did == "time" and was and was["zone"] == zone:
            if local(was["t"], zone).date() == today:
                a, b = ([(r["at"], r["state"], r["logged_id"]) for r in x["today"]["today"]] for x in (was, look))
                if a != b:
                    self.find("a row changed by time alone", a, b)
            elif local(was["t"], zone).date() == today - datetime.timedelta(days=1):
                a = [r["at"] for r in was["today"]["today"] if not r["state"]]
                b = [r["at"] for r in look["page"]["log"].get("yesterday", {}).get("open", [])]
                if a != b:
                    self.find("yesterday's rows changed by time alone", a, b)
            if gone := {at for at in was["asked"] - asked if at > t}:
                self.find("a reminder went by time alone", sorted(f"{local(x, zone):%a %d %H:%M}" for x in gone))


class Person:
    """Someone with one medication, on the phone. Every step is told to the judge."""
    loud = False

    def __init__(self, seed=0):
        self.rnd, self.judge = random.Random(seed), Judge()
        self.name, self.zone = self.rnd.choice(list(PLANS)), self.rnd.choice(ZONES)
        self.t = moment(datetime.date(2026, 12, 7) + datetime.timedelta(days=self.rnd.randrange(4)), "07:00", self.zone) + self.rnd.randrange(12) * HOUR

    def begin(self, plan=None, two=False, start=None):
        """two: the medication is of two records, the second by the person's own name for it (part)."""
        rem.phone_in(self.zone)
        self.pid, self.two, self.parted = made.simple(None) if not two else made.profile(), None, None
        if two:
            made.bring(self.pid, made.listed(made.med("Fictionamide 5 mg", "2026-01-02"), made.med("Fictinol 5 mg", "2026-02-02")))
            with made.database() as db:
                self.two = [i for i, in db.execute("SELECT id FROM events WHERE profile_id=? ORDER BY id", (self.pid,))]
            self._named(self.two[1], "Fictionamide 5 mg")
        if not plan and self.rnd.random() < .5:   # begun just before
            start = (local(self.t, self.zone).date() - datetime.timedelta(days=self.rnd.randrange(6))).isoformat()
        for times, days in plan or PLANS[self.name]:
            self.add(times, days, start or "2026-11-01")
        self.see("time")

    def at(self, zone, wall):
        """Then and there: "2026-12-10T15:00" of the zone's clock."""
        x = moment(datetime.date.fromisoformat(wall[:10]), wall[11:], zone)
        if x < self.t // 60 * 60:
            raise AssertionError("back in time", wall, self.judge.story[-3:])
        did = "time" if zone == self.zone else "flight"
        self.t, self.zone = max(x, self.t), zone
        self.see(did)

    def ask(self, method, body=None, rid=None):
        self.t += method != "GET"   # (no two things in one second)
        return mode.inside(method, f"/api/profiles/{self.pid}/phone/medications/{REF}/schedule" + (f"/{rid}" if rid else ""), body)

    def see(self, did, told=""):
        rem.phone_in(self.zone)
        asked = rem.whole()
        look = {"t": self.t, "zone": self.zone, "today": made.meds_of(self.pid), "page": made.page_of(self.pid, REF), "lines": self.ask("GET").json()["lines"]}
        whens = [int(datetime.datetime.fromisoformat(r["at"]).timestamp()) for r in asked["due"] + asked["reminders"] if r["profile"] is not None]
        look.update(asked=set(whens), last=max(whens, default=self.t + 9 * DAY) if len(asked["reminders"]) >= 60 else 9e12)
        look["times"], look["rows"] = (self.judge.times(look, self.t - 8 * DAY, self.t + 9 * DAY, quiet) for quiet in (False, True))
        self.judge.story.append(f"{local(self.t, self.zone):%a %d %H:%M} {self.zone.split('/')[-1]}: {did} {told}")
        if self.loud:
            print(self.judge.story[-1], *(f"{x['id']}: {x['said']} {x['state']}" for x in look["lines"] if did not in ("time", "dose")), f"   {[(r['at'], r['state'], r['before_said']) for r in look['today']['today']]}",
                  "   asked:", ", ".join(f"{local(x, self.zone):%a %d %H:%M}" for x in sorted(whens)[:5]), sep="\n      ")
        self.last = look
        self.judge.look(look, did)
        return look

    def wait(self, seconds):
        self.t += int(seconds)
        self.see("time")

    def fly(self, zone=None, hours=None):
        self.zone = zone or self.rnd.choice(ZONES)
        self.t += int((self.rnd.choice((0, 1, 4, 9, 14)) if hours is None else hours) * HOUR)
        self.see("flight")

    def _logged(self, r, status, due, x=None):
        if r.status_code != 201:
            raise AssertionError(r.json()["detail"], self.judge.story[-6:])
        d = {"x": x or self.t, "due": due, "zone": self.zone, "status": status, "need": need(self.judge.running()), "moved": False, "removed": False, "loose": False, "home": 9e9}
        self.judge.taken[r.json()["logged_id"]] = d
        self.t += 1

    def dose(self, page=False, status="taken", which=None):
        """Today's first open row that has come (or the next, up to an hour ahead), ticked off or logged from the page; whether there was one."""
        rows = [r for r in self.last["today"]["today"] if not r["state"] and moment(local(self.t, self.zone).date(), r["at"], self.zone) <= self.t + HOUR and which in (None, r["at"])]
        if not rows:
            return False
        r = rows[-1]
        due = moment(local(self.t, self.zone).date(), r["at"], self.zone)
        status = "taken" if status == "late" and self.t < due else status
        if page:
            to = made.page_of(self.pid, REF)["log"]["dose"]
            got = made.tap(self.pid, to["id"], status, seen=to["seen"], at=f"{local(self.t, self.zone):%H:%M}")
        else:
            got = made.tap(self.pid, r["id"], status, seen=r["seen"], at=f"{local(self.t, self.zone):%H:%M}")
        self._logged(got, status, due, self.t // 60 * 60)
        self.see("dose", f"{'page' if page else r['at']} {status}")
        return True

    def back(self):
        """The last dose taken back."""
        if self.judge.taken:
            i = max(self.judge.taken)
            del self.judge.taken[i]
            r = mode.inside("DELETE", f"/api/profiles/{self.pid}/phone/doses/{i}")
            if r.status_code != 200:
                raise AssertionError(r.json()["detail"], self.judge.story[-6:])
            self.see("gone")

    def nth(self, n):
        """The number of the nth line set."""
        return list(self.judge.plan)[n - 1]

    def _line(self, rid):
        return next(x for x in self.last["lines"] if x["id"] == rid)

    def add(self, times, days, start=None):
        start = start or local(self.t, self.zone).date().isoformat()
        r = self.ask("POST", {"times": [{"at": hm, "amount": 1, "unit": "tablet"} for hm in times], "days": list(days), "from": start, "on": True})
        if r.status_code != 201:
            raise AssertionError(r.json()["detail"], self.judge.story[-6:])
        got = max(r.json()["lines"], key=lambda x: x["id"])
        self.judge.plan[got["id"]] = {"times": list(times), "days": list(days), "from": start, "until": None, "paused": False, "on": True, "since": start}
        self._counts(got, r)
        self.judge.plan[got["id"]]["since"] = max(start, self.judge.until.get(got["id"], ""))
        return r

    def _counts(self, got, r):
        """What the answer says of when a line counts from."""
        self.said = r.json().get("done_said", "")
        if "counts from" in self.said and "Today now also has" in self.said:   # (a line that counts from another day asks nothing of today)
            raise AssertionError(self.said, self.judge.story[-6:])
        if "ounts from" in self.said:
            on = re.search(r"ounts from (?:(tomorrow|today)|(\w+ \d+, \d+))", self.said)
            day = local(self.t, self.zone).date() + datetime.timedelta(days=on[1] == "tomorrow") if on[1] else datetime.datetime.strptime(on[2], "%b %d, %Y").date()
            self.judge.until[got["id"]] = day.isoformat()
        for d in self.judge.taken.values():
            d["moved"] = d["moved"] or not same(d, self.zone)

    def change(self, did, rid, **new):
        """The form of a line, with these in place of its own."""
        x = self._line(rid)
        body = {**{k: x[k] for k in ("times", "days", "from", "until", "asneeded", "on", "was")}, **new}
        if "times" in new:
            body["times"] = [{"at": hm, "amount": 1, "unit": "tablet"} for hm in new["times"]]
        r = self.ask("PUT", body, rid)
        if r.status_code == 400:   # (an end before what's kept, say)
            return r
        if r.status_code != 200:
            raise AssertionError(r.json()["detail"], self.judge.story[-6:])
        got = next(y for y in r.json()["lines"] if y["id"] == rid)
        self.judge.gone = x["paused"] or x["state"] == "ended" or x["from"] > local(self.t, self.zone).date().isoformat()
        if self.judge.gone and did in ("times", "days"):
            self._none_has(self.judge.plan[rid])
        mine, today = self.judge.plan[rid], local(self.t, self.zone).date().isoformat()
        old = {**mine, "times": list(mine["times"])}
        kept = "stay as they were" in r.json()["done_said"] and "times, amounts and days" in r.json()["done_said"]   # (it ends before the change would count)
        mine.update({k: new[k] for k in ("from", "until", *(() if kept else ("days", "times"))) if k in new})
        self._counts(got, r)
        if (mine["times"], mine["days"]) != (old["times"], old["days"]) and not self.judge.gone:
            mine["since"] = max(mine["since"], today)
            self._until_then(mine, old, rid)
        self.see(did, f"{new.get('times') or new} -> {self.said}")
        return r

    def switch(self, did, rid, **how):
        r = self.ask("PATCH", how, rid)
        if r.status_code != 200:
            raise AssertionError(r.json()["detail"], self.judge.story[-6:])
        mine = self.judge.plan[rid]
        if how.get("paused") is False and mine["paused"]:
            mine["resumed"] = local(self.t, self.zone).date().isoformat()
        mine.update(how)
        self._counts(next(y for y in r.json()["lines"] if y["id"] == rid), r)
        self.see(did, self.said)
        return r

    def _named(self, record, title):
        self.t += 1
        r = mode.inside("POST", f"/api/profiles/{self.pid}/edits", {"action": "rename", "event": record, "title": title})
        if r.status_code != 201:
            raise AssertionError(r.json(), self.judge.story[-6:])
        return r.json()

    def part(self):
        """The person gives one of the medication's two records another name: the app pauses what was set on both (phone_lines.told)."""
        r = self._named(self.two[0], "Otheramide 5 mg")
        self.parted = r["id"]
        return self._paused_by_that("parted", r)

    def mend(self, other=None):
        """That name taken back: what it paused runs again, but for what the person resumed, paused or changed since. other: the time of a line that was set under
        that name, and comes with it."""
        self.t += 1
        if other:
            i = made.line(self.pid, "otheramide", [other], [made.ONE], start="2026-11-01", tz=self.zone)
            self.judge.plan[i] = {"times": [other], "days": list(DAYS), "from": "2026-11-01", "until": None, "paused": True, "on": True, "since": "2026-11-01"}
        r, self.parted = mode.inside("DELETE", f"/api/profiles/{self.pid}/edits/{self.parted}"), None
        if r.status_code != 200:
            raise AssertionError(r.json(), self.judge.story[-6:])
        return self._paused_by_that("mended", r.json())

    def _paused_by_that(self, did, r):
        self.said, today = " ".join(x["said"] for x in r.get("notes", ())), local(self.t, self.zone).date()
        on = {}   # {a line in words: the day it counts from, as said}
        for line, word, day in re.findall(r"”, ([^.]+?), counts from (?:(tomorrow)|(\w+ \d+, \d+))", self.said.replace("\u00a0", " ")):
            on[line] = (today + datetime.timedelta(days=1) if word else datetime.datetime.strptime(day, "%b %d, %Y").date()).isoformat()
        for x in self.ask("GET").json()["lines"]:
            for old in self.judge.old if x["id"] not in self.judge.plan else ():   # (the days before a change, a line of their own)
                if (old["times"], old["days"], old["until"]) == ([y["at"] for y in x["times"]], x["days"], x["until"]):
                    old["paused"] = x["paused"]
            if (mine := self.judge.plan.get(x["id"])) and mine["paused"] != x["paused"]:
                mine["paused"] = x["paused"]
                if not x["paused"]:
                    mine["resumed"] = today.isoformat()
                    if day := on.get(x["said"].replace("\u00a0", " ").split(", from ")[0]):
                        self.judge.until[x["id"]] = mine["since"] = day
        for d in self.judge.taken.values():
            d["moved"] = d["moved"] or not same(d, self.zone)
        self.see(did, self.said)
        return self.said

    def _none_has(self, line):
        """A line's times are gone: the doses for one of them are for none, as at home."""
        for d in self.judge.taken.values():
            when = local(d["due"], d["zone"])
            d["removed"] = d["removed"] or f"{when:%H:%M}" in line["times"] and DAYS[when.weekday()] in line["days"]

    def remove(self, rid):
        r = self.ask("DELETE", None, rid)
        if r.status_code != 200:
            raise AssertionError(r.json()["detail"], self.judge.story[-6:])
        self._none_has(self.judge.plan.pop(rid))
        self.judge.until.pop(rid, None)
        self.see("remove")

    def anew(self, rid):
        """A line removed and set again just as it was, from today: its doses count for its times again."""
        mine, its = self.judge.plan[rid], [d for d in self.judge.taken.values() if not d["removed"]]
        self.remove(rid)
        self.add(mine["times"], mine["days"])
        for d in its:
            d["removed"] = False
        self.see("add", self.said)

    def step(self):
        """One thing a person does, at random; a dose mostly when it's asked for."""
        rnd, plan = self.rnd, self.judge.plan
        k = rnd.random()
        did = self.judge.story[-1].split(": ")[1].split()[0]
        if rnd.random() < .45:   # often a flight right after a dose, and a change right after a flight
            k = {"08:00": .6, "page": .6, "flight": .8}.get(did, .6 if ":" in did else k)
        if k < .5:   # on to the next reminder, or up to an hour and a half after it, and take it
            ahead = [at for at in self.last["asked"] if at > self.t]
            if self.last["asked"] - set(ahead) and rnd.random() < .7:
                return self.dose(rnd.random() < .4, rnd.choice(("taken", "taken", "late"))) or self.wait(HOUR)
            if ahead and min(ahead) - self.t < 8 * DAY:
                self.wait(min(ahead) - self.t + rnd.choice((0, 5, 40, 95)) * 60)
                if rnd.random() < .85:
                    self.dose(rnd.random() < .4, "skipped" if rnd.random() < .08 else "taken")
            else:
                self.wait(20 * HOUR)
        elif k < .56:
            self.wait(rnd.randint(1, 9) * HOUR)
        elif k < .59:
            self.back()
        elif k < .77:
            self.fly()
        elif self.two and rnd.random() < .4:
            self.mend(rnd.choice(MOVES) if len(plan) < 3 and rnd.random() < .5 else None) if self.parted else self.part()
        elif plan:
            rid = rnd.choice(list(plan))
            x, iso = plan[rid], local(self.t, self.zone).date()
            what = rnd.choice(("times", "times", "times", "days", "amount", "until", "from", "pause", "pause", "remind", "add", "remove", "today", "today", "anew", "anew"))
            if x["paused"] and rnd.random() < .7:
                self.switch("resume", rid, paused=False)
            elif not x["on"]:
                self.switch("remind", rid, on=True)
            elif what == "times":
                self.change("times", rid, times=sorted({rnd.choice(MOVES), *x["times"][1:]}))
            elif what == "days":
                self.change("days", rid, days=rnd.choice((["th"], ["su"], ["we"], ["tu"])) if len(x["days"]) == 1 else rnd.choice((DAYS, ["mo", "we", "fr"], ["tu", "th", "sa"])))
            elif what == "amount":
                self.change("amount", rid, times=x["times"]) if self._line(rid)["times"][0]["amount"] != 1 else self.amount(rid)
            elif what == "until":
                self.change("until", rid, until=rnd.choice((None, None, (iso + datetime.timedelta(days=rnd.choice((0, 1, 9)))).isoformat())))
            elif what == "from":
                self.change("from", rid, **{"from": (iso + datetime.timedelta(days=rnd.choice((-3, 0, 1, 2)))).isoformat()})
            elif what == "today":
                self.change("from", rid, **{"from": iso.isoformat()})
            elif what == "anew":
                self.anew(rid)
            elif what == "pause":
                self.switch("pause", rid, paused=True)
            elif what == "remind":
                self.switch("remind", rid, on=False)
            elif what == "add" and len(plan) < 3:
                r = self.add([rnd.choice(MOVES)], x["days"])
                self.see("add", f"{r.json()['done_said']}")
            elif what == "remove" and len(plan) > 1:
                self.remove(rid)
        else:
            self.add(["08:00"], DAYS)
            self.see("add", self.said)

    def _until_then(self, mine, old, rid):
        """A line changed has the days before as it was."""
        mine["since"] = max(mine["since"], self.judge.until.get(rid, ""))
        self.judge.old.append({**old, "until": min(old["until"] or "9999", (datetime.date.fromisoformat(mine["since"]) - datetime.timedelta(days=1)).isoformat())})

    def amount(self, rid):
        x, old = self._line(rid), dict(self.judge.plan[rid])
        r = self.ask("PUT", {**{k: x[k] for k in ("days", "from", "until", "asneeded", "on", "was")}, "times": [{**y, "amount": 2} for y in x["times"]]}, rid)
        if r.status_code == 400:
            return
        if r.status_code != 200:
            raise AssertionError(r.json()["detail"], self.judge.story[-6:])
        self._counts(next(y for y in r.json()["lines"] if y["id"] == rid), r)
        if not x["paused"] and x["from"] <= (today := local(self.t, self.zone).date().isoformat()):
            self.judge.plan[rid]["since"] = max(old["since"], today)
            self._until_then(self.judge.plan[rid], old, rid)
        self.see("amount", self.said)


class Cases(rem.Case):
    """A schedule changed after a flight, case by case: Today's rows, the reminders that came and still stand, the first to come and what
    the answer says. The judge looks at every step of each too."""
    @contextlib.contextmanager
    def person(self, plan, zone, wall, two=False, start=None):
        self.setUp()
        who = Person()
        who.zone, who.t = zone, moment(datetime.date.fromisoformat(wall[:10]), wall[11:], zone)
        with mock.patch.object(made.clock, "time", lambda: who.t), mock.patch.object(dbm, "now", lambda: int(who.t)):   # weakened: the app's clock, and what the database notes by it
            who.begin(plan, two, start)
            yield who
        self.assertEqual(who.judge.finds, [])

    def sees(self, who, rows, coming, came=(), said=None):
        """rows: ["08:00 taken", "20:00"]; coming: the first reminders to come, came: those that did, ["12-11 08:00"]; said: in the answer to the change."""
        got = [f"{local(x, who.zone):%m-%d %H:%M}" for x in sorted(who.last["asked"])]
        passed = sum(x <= who.t for x in who.last["asked"])
        self.assertEqual((sorted(" ".join(filter(None, (r["at"], r["state"]))) for r in who.last["today"]["today"]), got[:passed], got[passed:passed + len(coming)]), (rows, list(came), coming))
        if said is not None:
            self.assertEqual(who.said.replace("\u00a0", " "), "Schedule saved." + said if not said.startswith("Resumed") else said)

    def flown(self, plan, page=False, day="2026-12-11", to=(NY, "2026-12-10T18:05")):
        """8:00 AM of the day logged in Tokyo at 8:00, then to."""
        @contextlib.contextmanager
        def on():
            with self.person(plan, TOKYO, day + "T08:00") as who:
                who.dose(page)
                who.at(*to)
                yield who
        return on()

    def test_moved_to_later_that_day(self):
        """8:00 AM of December 11, ticked off or logged from the page in Tokyo, is December 10's in Los Angeles, whose line is then moved to 8:00 PM or 1:00 PM."""
        for page in (False, True):
            for hm in ("20:00", "13:00"):
                with self.subTest(page=page, to=hm), self.flown([(["08:00"], DAYS)], page, to=("America/Los_Angeles", "2026-12-10T15:05")) as who:
                    who.change("times", who.nth(1), times=[hm])
                    self.sees(who, ["08:00 taken"], [f"12-11 {hm}", f"12-12 {hm}"], said=" It counts from tomorrow: today's dose is already logged.")
                    who.at("America/Los_Angeles", "2026-12-10T21:00")
                    self.sees(who, ["08:00 taken"], [f"12-11 {hm}"])

    def test_a_weeks_moved(self):
        """Wednesday's, logged in Tokyo, on New York's Tuesday evening: moved to later that Wednesday, or to another day, it's next week's that comes."""
        for page in (False, True):
            for new, coming, said in (({"times": ["20:00"]}, "12-16 20:00", " It counts from Dec 10, 2026: tomorrow's dose is already logged. Its next dose is on Dec 16, 2026."),
                                      ({"times": ["22:00"]}, "12-16 22:00", " It counts from Dec 10, 2026: tomorrow's dose is already logged. Its next dose is on Dec 16, 2026."),
                                      ({"days": ["th"]}, "12-17 08:00", None), ({"days": ["fr"]}, "12-18 08:00", None)):
                with self.subTest(page=page, **new), self.flown([(["08:00"], ["we"])], page, "2026-12-09", (NY, "2026-12-08T21:00")) as who:
                    self.sees(who, [], ["12-16 08:00"])
                    who.change(*list(new)[:1], who.nth(1), **new)
                    self.sees(who, [], [coming], said=said)
                    self.assertIn("tomorrow's dose is already logged.", who.said)
                    who.at(NY, "2026-12-09T22:05")
                    self.sees(who, ["08:00 taken"], [coming])

    def test_paused_and_resumed(self):
        """8:05 AM in New York, 5:06 in Los Angeles: nothing is asked for again today, whichever way the line was off meanwhile."""
        for page in (False, True):
            for did in (lambda who: (who.switch("pause", who.nth(1), paused=True), who.switch("resume", who.nth(1), paused=False)),
                        lambda who: (who.switch("remind", who.nth(1), on=False), who.switch("remind", who.nth(1), on=True)),
                        lambda who: who.amount(who.nth(1)), lambda who: who.change("until", who.nth(1), until="2026-12-20"),
                        lambda who: (who.change("times", who.nth(1), times=["20:00"]), who.change("times", who.nth(1), times=["08:00"]))):
                with self.subTest(page=page), self.person([(["08:00"], DAYS)], NY, "2026-12-10T08:05") as who:
                    who.dose(page)
                    who.at("America/Los_Angeles", "2026-12-10T05:06")
                    self.sees(who, ["08:00 taken"], ["12-11 08:00"])
                    did(who)
                    self.sees(who, ["08:00 taken"], ["12-11 08:00"])
                    who.at("America/Los_Angeles", "2026-12-10T08:01")
                    self.sees(who, ["08:00 taken"], ["12-11 08:00"])

    def test_beside_a_line_thats_gone_or_changed(self):
        """8:00 and 9:30 AM on two lines, 8:00 taken in New York, then Chicago at 7:10. Its line removed, the dose is for none, as at home; changed to 10:00, it keeps
        its place. 9:30 is open and comes either way."""
        for did, rows, coming in ((lambda who: who.remove(who.nth(1)), ["09:30"], ["12-10 09:30", "12-11 09:30"]),
                                  (lambda who: who.change("times", who.nth(1), times=["10:00"]), ["08:00 taken", "09:30"], ["12-10 09:30", "12-11 09:30", "12-11 10:00"])):
            with self.subTest(rows=rows), self.person([(["08:00"], DAYS), (["09:30"], DAYS)], NY, "2026-12-10T08:00") as who:
                who.dose()
                did(who)
                who.at("America/Chicago", "2026-12-10T07:10")
                self.sees(who, rows, coming)
                who.at("America/Chicago", "2026-12-10T09:31")
                self.sees(who, rows, coming[1:], ["12-10 09:30"])

    def test_from_the_page_and_no_change(self):
        """The two of the page with no change: a week's at 8:01 AM in Los Angeles; the first of two uneven ones at 1:10 PM in London."""
        with self.person([(["08:00"], ["we"])], NY, "2026-12-09T08:05") as who:
            who.dose(True)
            who.at("America/Los_Angeles", "2026-12-09T08:01")
            self.sees(who, ["08:00 taken"], ["12-16 08:00"])
        with self.person([(["08:00", "15:30"], DAYS)], NY, "2026-12-10T08:00") as who:
            who.dose(True)
            who.at("Europe/London", "2026-12-10T13:10")
            self.sees(who, ["08:00", "15:30 taken"], ["12-11 08:00"])
            self.assertIn("1:00\u00a0PM (8:00\u00a0AM New York time)", who.last["today"]["today"][0]["before_said"])

    def test_taken_back(self):
        """The dose taken back, its time opens again, and its reminder comes where it's still to come."""
        with self.flown([(["08:00"], DAYS)]) as who:
            self.sees(who, ["08:00 taken"], ["12-11 08:00"])
            who.back()
            self.assertEqual([r["state"] for r in who.last["today"]["today"]], [None])
        with self.person([(["08:00"], DAYS)], NY, "2026-12-10T08:00") as who:
            who.dose()
            who.at("America/Los_Angeles", "2026-12-10T05:01")
            self.sees(who, ["08:00 taken"], ["12-11 08:00"])
            who.back()
            self.sees(who, ["08:00"], ["12-10 08:00"])

    def test_moved_to_early_next_morning(self):
        """8:00 AM of Tokyo at 6:00 PM in New York, moved to 1:00 AM: that of the night, 7 hours after, would be the same dose's turn. The next morning's stays 8:00."""
        with self.flown([(["08:00"], DAYS)]) as who:
            who.change("times", who.nth(1), times=["01:00"])
            self.sees(who, ["08:00 taken"], ["12-11 08:00", "12-12 01:00", "12-13 01:00"], said=" It counts from Dec 12, 2026: today's dose is already logged.")

    def test_a_new_line(self):
        """One added beside the line whose dose is logged counts from tomorrow, and the answer says which dose. So it does with its From set back to today."""
        with self.flown([(["08:00"], DAYS)]) as who:
            who.add(["20:00"], DAYS)
            who.see("add")
            self.sees(who, ["08:00 taken"], ["12-11 08:00", "12-11 20:00"], said=" It counts from tomorrow: today's 8:00 AM dose is already logged.")
            who.change("from", who.nth(2), **{"from": "2026-12-10"})
            self.sees(who, ["08:00 taken"], ["12-11 08:00", "12-11 20:00"], said=" It counts from tomorrow: today's 8:00 AM dose is already logged.")
        with self.flown([(["08:00"], DAYS)]) as who:
            r = who.ask("POST", {"times": [{"at": "20:00", "amount": 1, "unit": "tablet"}], "days": list(DAYS), "from": "2026-12-10", "until": "2026-12-10", "on": True})
            self.assertEqual((r.status_code, r.json()["detail"]), (400, "A dose is already logged, so it would count from Dec 11, 2026. Pick a later until date."))

    def test_removed_and_set_anew(self):
        """The line removed and set anew: at the same time, the dose counts for it again; at another, that one is tomorrow's."""
        for page in (False, True):
            with self.subTest(page=page), self.flown([(["08:00"], DAYS), (["22:00"], ["mo"])], page) as who:
                who.remove(who.nth(1))
                who.add(["08:00"], DAYS)
                who.see("add")
                self.sees(who, ["08:00 taken"], ["12-11 08:00"])
            with self.subTest(page=page), self.flown([(["08:00"], DAYS), (["22:00"], ["mo"])], page) as who:
                who.remove(who.nth(1))
                who.add(["20:00"], DAYS)
                who.see("add")
                self.sees(who, [], ["12-11 20:00"], said=" It counts from tomorrow: you logged a dose at 6:00 PM (8:00 AM Tokyo time) today.")

    def test_resumed_beside_another(self):
        """8:00 AM and 1:00 PM logged in Bangkok are the day's two in London. A paused 9:30 PM resumed there is nearer to them, and doesn't open one of the two again."""
        with self.person([(["08:00", "13:00"], DAYS), (["21:30"], DAYS)], "Asia/Bangkok", "2026-12-12T07:00") as who:
            who.switch("pause", who.nth(2), paused=True)
            for wall in ("2026-12-13T08:40", "2026-12-13T13:40"):
                who.at("Asia/Bangkok", wall)
                who.dose(True, which=wall[11:13] + ":00")
            who.at("Europe/London", "2026-12-13T15:40")
            self.sees(who, ["08:00 taken", "13:00 taken"], ["12-14 08:00"], ["12-12 13:00"] if who.last["asked"] and min(who.last["asked"]) <= who.t else [])
            who.switch("resume", who.nth(2), paused=False)
            self.assertEqual([r["state"] for r in who.last["today"]["today"]][:2], ["taken", "taken"])

    def test_resumed_where_another_dose_takes_the_time(self):
        """8:00 AM and 1:00 PM paused in Tokyo once taken, and 9:30 PM taken there and in Chicago. Resumed, last night's 9:30 PM is another dose's than before, but not open again:
        the line runs at once, and nothing more is said."""
        with self.person([(["08:00", "13:00"], DAYS), (["21:30"], DAYS)], TOKYO, "2026-11-17T07:00", start="2026-11-17") as who:
            self.course(who, "2026-11-17T13:00")
            who.switch("pause", who.nth(1), paused=True)
            self.course(who, "2026-11-18T21:30")
            who.at("America/Chicago", "2026-11-18T09:30")
            self.course(who, "2026-11-18T21:30")
            who.switch("resume", who.nth(1), paused=False)
            self.assertEqual(who.said, "Resumed: its doses are on Today again, and it reminds you.")
            self.assertEqual([f"{local(x, who.zone):%d %H:%M}" for x in sorted(who.last["asked"]) if x > who.t][:2], ["19 08:00", "19 13:00"])

    def test_a_paused_line_changed(self):
        """Remind me turned off on a line paused long ago says nothing of whether it ran when a dose was logged beside it."""
        with self.person([(["16:00"], ["we"]), (["08:30"], ["we"])], "Pacific/Kiritimati", "2026-12-16T10:05") as who:
            who.switch("pause", who.nth(2), paused=True)
            who.at("Pacific/Kiritimati", "2026-12-23T16:00")
            who.dose(True)
            who.at("UTC", "2026-12-23T02:00")
            self.sees(who, ["16:00 taken"], ["12-30 16:00"])
            who.switch("remind", who.nth(2), on=False)
            self.sees(who, ["16:00 taken"], ["12-30 16:00"])

    def test_a_from_moved(self):
        """The From of the line a dose was logged for moved to later: what it was for there stays, and the other line's time it counts for."""
        with self.person([(["08:00", "13:00"], DAYS), (["21:30"], DAYS)], "Europe/London", "2026-12-10T12:00") as who:
            who.dose(True)
            who.at("Pacific/Kiritimati", "2026-12-11T08:05")
            who.change("from", who.nth(1), **{"from": "2026-12-13"})
            self.assertNotIn("12-10 21:30", [f"{local(x, who.zone):%m-%d %H:%M}" for x in who.last["asked"]])

    def test_a_from_moved_with_todays_logged(self):
        """8:00 PM taken in Auckland is this morning's 8:00 AM in Kolkata. That one's line is then to begin tomorrow: its days until today stay, as a line of their own,
        or the dose would count for tonight's 8:00 PM, which nobody took. The other's From moved instead, tonight has none, as asked."""
        for n, rows, coming, said in ((1, ["08:00 taken", "20:00"], ["11-17 20:00", "11-18 08:00"], " It counts from tomorrow: today's dose is already logged."),
                                      (2, ["08:00 taken"], ["11-18 08:00", "11-18 20:00"], "")):
            with self.subTest(n), self.person([(["08:00"], DAYS), (["20:00"], DAYS)], "Pacific/Auckland", "2026-11-17T07:00") as who:
                self.course(who, "2026-11-17T20:00")
                who.at("Asia/Kolkata", "2026-11-17T15:30")
                self.sees(who, ["08:00 taken", "20:00"], ["11-17 20:00", "11-18 08:00"])
                who.change("from", who.nth(n), **{"from": "2026-11-18"})
                self.sees(who, rows, coming, said=said)

    def test_a_from_moved_and_tonights(self):
        """8:00 AM and 1:00 PM, 9:30 PM on a line of its own, and a day and a morning of them taken in London. In Auckland the 9:30 PM's From is moved two days on: a dose
        that counts for last night's stays there, and tonight's isn't asked for, with nothing to explain."""
        with self.person([(["08:00", "13:00"], DAYS), (["21:30"], DAYS)], "Europe/London", "2026-11-17T07:00") as who:
            self.course(who, "2026-11-18T08:00")
            who.at("Pacific/Auckland", "2026-11-19T06:00")
            self.sees(who, ["08:00", "13:00", "21:30"], ["11-19 08:00", "11-19 13:00", "11-19 21:30"])
            who.change("from", who.nth(2), **{"from": "2026-11-21"})
            self.sees(who, ["08:00", "13:00"], ["11-19 08:00", "11-19 13:00", "11-20 08:00"], said="")

    def test_a_from_moved_past_the_doses(self):
        """8:00 AM and 8:00 PM taken in New York, then the line is to begin tomorrow. In Chicago the two are for that day before still, though it has none there now, and
        not for tomorrow's two."""
        with self.person([(["08:00", "20:00"], DAYS)], NY, "2026-11-17T07:00") as who:
            self.course(who, "2026-11-17T20:00")
            who.change("from", who.nth(1), **{"from": "2026-11-18"})
            who.at("America/Chicago", "2026-11-18T04:00")
            self.sees(who, ["08:00", "20:00"], ["11-18 08:00", "11-18 20:00"])

    def test_a_time_moved_to_tonight(self):
        """8:00 AM and 8:00 PM on two lines, two days of them taken in Kolkata, the last at 3:30 AM in Pago Pago. The 8:00 PM moved there to 4:00 PM comes today, half a day
        after it: what a dose before the change was for isn't held against the new time's yesterday."""
        with self.person([(["08:00"], DAYS), (["20:00"], DAYS)], "Asia/Kolkata", "2026-11-17T07:00") as who:
            self.course(who, "2026-11-18T20:00")
            who.at("Pacific/Pago_Pago", "2026-11-18T06:30")
            who.change("times", who.nth(2), times=["16:00"])
            self.sees(who, ["08:00 taken", "16:00"], ["11-18 16:00", "11-19 08:00"], said="")

    def test_a_line_that_ends_today(self):
        """Thursday's 9:30 PM is taken late, in Los Angeles, and it's Friday in Chicago, the line's last day. 9:30 AM there would be eight hours after it: the line
        stays as it was, and the answer says so."""
        with self.person([(["08:00", "13:00"], DAYS), (["21:30"], DAYS)], "America/Los_Angeles", "2026-12-10T23:05") as who:
            who.change("until", who.nth(2), until="2026-12-11")
            who.dose(which="21:30")
            who.at("America/Chicago", "2026-12-11T02:05")
            who.change("times", who.nth(2), times=["09:30"])
            self.assertEqual(who._line(who.nth(2))["times"][0]["at"], "21:30")
            self.sees(who, ["08:00", "13:00", "21:30"], ["12-11 08:00", "12-11 13:00", "12-11 21:30", "12-12 08:00"],
                      said=" Yesterday's dose is already logged, so its times, amounts and days stay as they were.")


    def course(self, who, to, page=False):
        """Every dose that comes until then ("2026-11-20T20:00", of the phone's clock), taken as it comes."""
        while (at := min((x for x in who.last["asked"] if x > who.t), default=9e12)) <= moment(datetime.date.fromisoformat(to[:10]), to[11:], who.zone):
            who.wait(at - who.t)
            who.dose(page)

    def test_a_course_just_begun(self):
        """Twice a day since November 17 in Kolkata, or the second of the two since, on a line of its own or as the line's: all taken, up to 8:00 PM of the 20th.
        It's 9:36 AM in New York: tonight's comes, 10 and a half hours after the last."""
        for page in (False, True):
            for how in ("begun", "added", "added after the morning's", "changed"):
                with self.subTest(how, page=page), self.person([(["08:00", "20:00"] if how == "begun" else ["08:00"], DAYS)], "Asia/Kolkata", "2026-11-15T07:00" if how != "begun" else "2026-11-17T07:00", start="2026-11-17" if how == "begun" else None) as who:
                    if how != "begun":
                        self.course(who, "2026-11-17T09:00" if "after" in how else "2026-11-16T09:00", page)
                        who.at("Asia/Kolkata", "2026-11-17T10:00" if "after" in how else "2026-11-17T07:00")
                        who.change("times", who.nth(1), times=["08:00", "20:00"]) if how == "changed" else (who.add(["20:00"], DAYS), who.see("add"))
                    self.course(who, "2026-11-20T20:05", page)
                    who.at(NY, "2026-11-20T09:36")
                    self.sees(who, ["08:00 taken", "20:00"], ["11-20 20:00", "11-21 08:00"])

    def test_begun_days_before_a_flight(self):
        """None of a day's times is passed over, begun one, two or three days before and flown each way: the next comes no later than at home and the clocks' difference, or half a gap."""
        for times in (["08:00", "20:00"], ["08:00", "14:00", "21:30"]):
            for days in (1, 2, 3):
                for a, b in (("Asia/Kolkata", NY), (NY, "Asia/Kolkata"), (TOKYO, "Europe/London"), ("Pacific/Auckland", "America/Chicago")):
                    with self.subTest(times=len(times), days=days, to=b), self.person([(times, DAYS)], a, "2026-11-17T07:00", start="2026-11-17") as who:
                        self.course(who, f"2026-11-{16 + days}T21:35")
                        who.fly(b, 1)
                        self.assertLess(min(x for x in who.last["asked"] if x > who.t) - who.t, 15 * HOUR)

    def test_set_anew_the_same_after_a_flight(self):
        """8:00 AM and 8:00 PM, begun four days before in Dubai, each taken an hour late, the last at 9:00 PM: 10:00 AM in Los Angeles. The line removed there and set
        again just as it was, that dose is this morning's, and tonight's 8:00 PM comes."""
        with self.person([(["08:00", "20:00"], DAYS)], "Asia/Dubai", "2026-11-17T07:00", start="2026-11-17") as who:
            for day in range(17, 22):
                for hm in ("09:00", "21:00"):
                    who.at("Asia/Dubai", f"2026-11-{day}T{hm}")
                    who.dose()
            who.at("America/Los_Angeles", "2026-11-21T16:00")
            who.anew(who.nth(1))
            self.sees(who, ["08:00 taken", "20:00"], ["11-21 20:00", "11-22 08:00"], said="")

    def test_set_anew_on_the_day_it_was_begun(self):
        """8:00 AM and 1:00 PM, 9:30 PM on a line of its own, begun and taken in Halifax: 2:30 PM in Pago Pago. The first line set again there just as it was counts from
        tomorrow, and none of the three takes its 8:00 AM."""
        with self.person([(["08:00", "13:00"], DAYS), (["21:30"], DAYS)], "America/Halifax", "2026-11-17T07:00", start="2026-11-17") as who:
            self.course(who, "2026-11-17T21:30", page=True)
            who.at("Pacific/Pago_Pago", "2026-11-17T15:30")
            who.anew(who.nth(1))
            self.sees(who, ["21:30 taken"], ["11-18 08:00", "11-18 13:00", "11-18 21:30"], said=" It counts from tomorrow: today's 9:30 PM dose is already logged.")

    def test_a_from_set_to_today(self):
        """8:00 AM and 1:00 PM, 9:30 PM on a line of its own, begun two days before in St John's; the last is taken at noon in Sydney. Either line is then to begin
        today: tonight's 9:30 PM comes still."""
        for n in (1, 2):
            with self.subTest(n), self.person([(["08:00", "13:00"], DAYS), (["21:30"], DAYS)], "America/St_Johns", "2026-11-17T07:00", start="2026-11-17") as who:
                self.course(who, "2026-11-19T21:30")
                who.at("Australia/Sydney", "2026-11-20T16:00")
                who.change("from", who.nth(n), **{"from": "2026-11-20"})
                self.sees(who, ["08:00 taken", "13:00 taken", "21:30"], ["11-20 21:30", "11-21 08:00"], said="")

    def test_one_that_ended_goes_on_after_a_flight(self):
        """10:00 PM, taken in New York, is yesterday's at 4:00 AM in London. The 1:00 AM that had ended two days before goes on: from tomorrow, and it's said so; the
        dose opens no 10:00 PM again, and takes none of the 1:00 AMs to come."""
        with self.person([(["22:00"], DAYS), (["01:00"], DAYS)], NY, "2026-11-17T07:00", start="2026-11-17") as who:
            self.course(who, "2026-11-20T12:00")
            who.change("until", who.nth(2), until="2026-11-18")
            self.course(who, "2026-11-20T22:00")
            who.at("Europe/London", "2026-11-21T04:00")
            who.change("until", who.nth(2), until=None)
            self.sees(who, ["22:00"], ["11-21 22:00", "11-22 01:00", "11-22 22:00"], said=" It counts from tomorrow: yesterday's 10:00 PM dose is already logged.")

    def test_set_anew_or_begun_another_day_after_a_flight(self):
        """Courses of two and three a day, on one line or two, begun none to five days before, each way: a line set again just as it was, or its From moved to yesterday,
        today or tomorrow. The judge finds none passed over, and the next comes no later than at home and nine hours, but for what was moved to tomorrow."""
        n = 0
        for plan in ([["08:00", "20:00"]], [["08:00"], ["20:00"]], [["08:00", "14:00", "21:30"]], [["08:00", "13:00"], ["21:30"]]):
            for a, b in (("Asia/Dubai", "America/Los_Angeles"), ("America/Los_Angeles", "Asia/Dubai"), ("America/St_Johns", "Australia/Sydney"), ("Australia/Sydney", "America/St_Johns")):
                for by in (None, -1, 0, 1):
                    n += 1
                    with self.subTest(plan=plan, to=b, by=by, days=n % 6), self.person([(times, DAYS) for times in plan], a, "2026-11-17T07:00", start="2026-11-17") as who:
                        self.course(who, f"2026-11-{17 + n % 6}T21:30")
                        last = who.t
                        who.fly(b, 1)
                        rid = who.nth(1 + n % len(plan))
                        who.anew(rid) if by is None else who.change("from", rid, **{"from": (local(who.t, b).date() + datetime.timedelta(days=by)).isoformat()})
                        if by != 1 and "counts from" not in who.said:
                            self.assertLess(min(x for x in who.last["asked"] if x > who.t) - last, 21.5 * HOUR)

    def test_moved_and_back(self):
        """8:00 AM taken in Los Angeles is the evening's in Kolkata. Its line moved to 8:00 PM and back is as it was: tomorrow's 8:00 AM comes."""
        for hm in ("20:00", "09:00", "13:00"):
            with self.subTest(hm), self.person([(["08:00"], DAYS), (["20:00"], DAYS)], "America/Los_Angeles", "2026-11-20T08:00") as who:
                who.dose()
                who.at("Asia/Kolkata", "2026-11-20T21:38")
                self.sees(who, ["08:00", "20:00 taken"], ["11-21 08:00", "11-21 20:00"])
                who.change("times", who.nth(1), times=[hm])
                who.change("times", who.nth(1), times=["08:00"])
                if hm == "20:00":   # (today has its evening's twice until then, as at home)
                    self.sees(who, ["20:00", "20:00 taken"], ["11-21 08:00", "11-21 20:00"], ["11-20 20:00"], " It counts from tomorrow: today's dose is already logged.")
                else:
                    self.sees(who, ["08:00", "20:00 taken"], ["11-21 08:00", "11-21 20:00"])

    def test_added_long_after_the_dose(self):
        """8:00 AM taken in New York is Los Angeles's. A line of 8:00 PM added there comes tonight, fifteen hours after, as it would at home; one of 10:00 AM too, five hours
        after it and two from its time. (Sooner than half of what's between the two: test_a_new_line.)"""
        for hm in ("20:00", "10:00"):
            with self.subTest(hm), self.person([(["08:00"], DAYS)], NY, "2026-11-20T08:00") as who:
                who.dose()
                who.at("America/Los_Angeles", "2026-11-20T09:00")
                who.add([hm], DAYS)
                who.see("add")
                self.sees(who, ["08:00 taken", hm], [f"11-20 {hm}", "11-21 08:00"], said="")

    def test_a_weeks_moved_on(self):
        """Wednesday's taken in Tokyo, then moved in Auckland: to Mondays, that Monday, 4.8 days after; to Fridays, next week's."""
        for day, coming in (("mo", "12-14 08:00"), ("fr", "12-18 08:00")):
            with self.subTest(day), self.person([(["08:00"], ["we"])], TOKYO, "2026-12-09T08:00") as who:
                who.dose()
                who.at("Pacific/Auckland", "2026-12-09T15:00")
                who.change("days", who.nth(1), days=[day])
                self.sees(who, ["08:00 taken"], [coming])

    def test_three_uneven_ones_just_begun(self):
        """1:00, 8:00 and 9:30 PM taken in London on the first day, then Kolkata: 1:00 PM comes, ten hours after the last. One dose far from its time isn't
        how the other two get theirs to the minute."""
        with self.person([(["13:00", "20:00", "21:30"], DAYS)], "Europe/London", "2026-11-17T07:00", start="2026-11-17") as who:
            self.course(who, "2026-11-17T21:35")
            who.at("Asia/Kolkata", "2026-11-18T12:00")
            self.sees(who, ["13:00", "20:00", "21:30"], ["11-18 13:00", "11-18 20:00"])

    def test_the_days_before_a_change(self):
        """A line changed keeps the days before as they were, and a dose of those, or of the new time, counts for theirs. 9:30 AM moved to 8:00 from tomorrow in
        Kiritimati and that taken: in Pago Pago it's the day before again, whose 9:30 is two hours and a half after it. And 8:00 AM taken in Pago Pago and moved to
        1:00 PM: Auckland's 1:00 PM of the next day is four hours after it."""
        with self.person([(["09:30"], DAYS)], "Pacific/Kiritimati", "2026-12-15T09:30") as who:
            who.dose()
            who.change("times", who.nth(1), times=["08:00"])
            who.at("Pacific/Kiritimati", "2026-12-16T08:00")
            who.dose()
            who.at("Pacific/Pago_Pago", "2026-12-15T07:05")
            self.sees(who, ["09:30 taken"], ["12-16 08:00", "12-17 08:00"])
        with self.person([(["08:00"], DAYS)], "Pacific/Pago_Pago", "2026-12-09T08:40") as who:
            who.dose()
            who.change("times", who.nth(1), times=["13:00"])
            who.at("Pacific/Auckland", "2026-12-10T09:00")
            self.sees(who, ["13:00 taken"], ["12-11 13:00", "12-12 13:00"])

    def test_a_new_time_takes_no_dose_from_before(self):
        """An extra dose at 2:00 PM, logged from the page in New York, was for none of 8:00 AM and 8:00 PM. The 8:00 AM moved to 4:00 PM a day later, in UTC, it still is
        for none, and tonight's 8:00 PM, which this morning's dose counts for, doesn't open again."""
        with self.person([(["08:00"], DAYS), (["20:00"], DAYS)], NY, "2026-12-10T08:00") as who:
            who.dose()
            who.at(NY, "2026-12-10T14:00")
            to = made.page_of(who.pid, REF)["log"]["dose"]
            who._logged(made.tap(who.pid, to["id"], "taken", seen=to["seen"], at="14:00"), "taken", who.t, who.t)
            who.see("dose")
            who.at(NY, "2026-12-10T20:00")
            who.dose()
            who.at(NY, "2026-12-11T09:35")
            who.dose(True)
            who.at("UTC", "2026-12-11T14:40")
            who.change("times", who.nth(1), times=["16:00"])
            self.sees(who, ["08:00", "20:00 taken"], ["12-12 16:00", "12-12 20:00"], said=" It counts from tomorrow: today's 8:00 PM dose is already logged.")

    def test_no_reminder_before_one_that_counts_for_none(self):
        """9:30 AM taken in New York and 8:00 left open; then 9:30 of the next day in Auckland, 3:30 PM of this one. Nearest to 9:30, which is taken, it counts for
        none, and no reminder of this morning's 8:00 comes after it: the row says that dose."""
        with self.person([(["08:00"], DAYS), (["09:30"], DAYS)], NY, "2026-12-12T09:35") as who:
            who.dose(which="09:30")
            self.sees(who, ["08:00", "09:30 taken"], ["12-13 08:00"], ["12-12 08:00"])
            who.at("Pacific/Auckland", "2026-12-13T09:30")
            who.dose(which="09:30")
            who.at(NY, "2026-12-12T19:35")
            self.sees(who, ["08:00", "09:30 taken"], ["12-13 08:00", "12-13 09:30"])
            self.assertIn("3:30\u00a0PM (9:30\u00a0AM Auckland time)", who.last["today"]["today"][0]["before_said"])

    def test_remind_me_on_a_paused_line(self):
        """Remind me turned on for a line that stays paused says nothing of when it counts from, and leaves no day out; the line resumed does."""
        with self.person([(["08:00"], DAYS), (["20:00"], DAYS)], "Asia/Kolkata", "2026-11-17T07:00", start="2026-11-17") as who:
            who.switch("pause", who.nth(2), paused=True)
            who.switch("remind", who.nth(2), on=False)
            self.course(who, "2026-11-18T08:00", True)
            who.at("Pacific/Auckland", "2026-11-18T18:30")
            who.switch("remind", who.nth(2), on=True)
            self.assertEqual(who.said, "Remind me on.")
            who.switch("resume", who.nth(2), paused=False)
            self.sees(who, ["08:00 taken"], ["11-19 08:00", "11-19 20:00"], said="Resumed, and it reminds you. It counts from tomorrow: today's 8:00 AM dose is already logged.")

    def test_added_beside_one_as_near(self):
        """9:00 AM of Halifax is 2:00 AM in Auckland, as far from the evening before as from this morning's 8:00, which it counts for by its own label. A line of 8:30 AM
        added there, set later than that dose was logged, doesn't change what it was for."""
        with self.person([(["08:00", "20:00"], DAYS)], "America/Halifax", "2026-12-08T09:00") as who:
            who.dose(True)
            who.at("Pacific/Auckland", "2026-12-09T16:00")
            self.sees(who, ["08:00 taken", "20:00"], ["12-09 20:00"])
            who.add(["08:30"], DAYS)
            who.see("add")
            self.sees(who, ["08:00 taken", "20:00"], ["12-09 20:00"])

    def test_paused_by_the_app_and_run_again(self):
        """8:00 AM taken in Tokyo is this morning's in New York. One of the medication's two records gets another name, so the app pauses the schedule; that taken
        back, or the schedule resumed by hand, all is as it was. Resumed, it's the person's word: taking the name back changes nothing."""
        for mended in (True, False):
            with self.subTest(mended=mended), self.person([(["08:00"], DAYS)], TOKYO, "2026-12-11T08:00", two=True) as who:
                who.dose()
                who.at(NY, "2026-12-10T18:05")
                self.sees(who, ["08:00 taken"], ["12-11 08:00"])
                self.assertIn("If it belongs there, open that medication and resume it.", who.part())
                self.assertEqual((who._line(who.nth(1))["paused"], who.last["asked"]), (True, set()))
                if mended:
                    self.assertEqual(who.mend().replace("\u00a0", " "), "The schedule of “Fictionamide 5 mg” runs again: 1 tablet at 8:00 AM every day.")
                else:
                    who.switch("resume", who.nth(1), paused=False)
                self.sees(who, ["08:00 taken"], ["12-11 08:00"])
                if not mended:
                    self.assertNotIn("runs again", who.mend())
                    self.sees(who, ["08:00 taken"], ["12-11 08:00"])

    def test_run_again_beside_another(self):
        """9:30 PM is paused by the app, and 8:00 AM and 1:00 PM, resumed by hand, are taken in Bangkok: the day's two in London. The 9:30 PM that runs again
        there is nearer to one of them, and doesn't open that one's time."""
        with self.person([(["08:00", "13:00"], DAYS), (["21:30"], DAYS)], "Asia/Bangkok", "2026-12-12T07:00", two=True) as who:
            who.part()
            who.switch("resume", who.nth(1), paused=False)
            for wall in ("2026-12-13T08:40", "2026-12-13T13:40"):
                who.at("Asia/Bangkok", wall)
                who.dose(True, which=wall[11:13] + ":00")
            who.at("Europe/London", "2026-12-13T15:40")
            who.mend()
            self.assertEqual([(r["at"], r["state"]) for r in who.last["today"]["today"]], [("08:00", "taken"), ("13:00", "taken"), ("21:30", None)])
            self.assertEqual(who._line(who.nth(2))["paused"], False)

    def test_one_that_ended_run_again(self):
        """8:00 PM is paused by the app on its last day, and 10:00 PM, resumed by hand, goes on. The 8:00 PM that isn't paused any more six days later had ended all
        the same: it takes no dose of the days since, and last night's 10:00 PM, taken in Kiritimati, isn't asked for again in Tokyo."""
        with self.person([(["20:00"], DAYS), (["22:00"], DAYS)], "Pacific/Kiritimati", "2026-12-10T07:00", two=True) as who:
            who.change("until", who.nth(1), until="2026-12-10")
            who.part()
            who.switch("resume", who.nth(2), paused=False)
            for day in range(10, 16):
                who.at("Pacific/Kiritimati", f"2026-12-{day}T22:00")
                who.dose(which="22:00")
            who.at(TOKYO, "2026-12-16T08:35")
            self.sees(who, ["22:00"], ["12-16 22:00", "12-17 22:00"])
            who.mend()
            self.sees(who, ["22:00"], ["12-16 22:00", "12-17 22:00"])

    def test_two_made_one(self):
        """The week's dose taken in Tokyo is New York's Wednesday's, on Tuesday evening. A daily line of 8:00 PM comes to the medication, as it's one with another by the
        person's word: nearer to that dose, it would open Wednesday's. It counts from tomorrow, and that's said."""
        with self.person([(["08:00"], ["we"])], TOKYO, "2026-12-09T08:00", two=True) as who:
            who.dose()
            who.at(NY, "2026-12-08T18:05")
            who.part()
            who.switch("resume", who.nth(1), paused=False)
            self.sees(who, [], ["12-16 08:00"])
            self.assertIn("The schedule of “Fictionamide 5 mg”, 1 tablet at 8:00 PM every day, counts from tomorrow: tomorrow's 8:00\u00a0AM dose is already logged.", who.mend("20:00"))
            self.sees(who, [], ["12-09 20:00", "12-10 20:00"])
            who.at(NY, "2026-12-09T09:00")
            self.sees(who, ["08:00 taken", "20:00"], ["12-09 20:00"])

    def test_a_line_a_file_brings(self):
        """The same week's dose, and a file's own daily line of 8:00 PM: it counts from tomorrow too, and one of 8:00 AM on other days, which takes no dose, at once."""
        for hm, days, coming, says in (("20:00", DAYS, ["12-09 20:00", "12-10 20:00"], True), ("08:00", ["fr"], ["12-11 08:00", "12-16 08:00"], False)):
            with self.subTest(hm), self.person([(["08:00"], ["we"])], TOKYO, "2026-12-09T08:00") as who:
                who.dose()
                who.at(NY, "2026-12-08T18:05")
                with made.database() as db, dbm.transaction(db):   # (as an import saves it: phone_undo.keep)
                    was = phone_undo.hanging(db, who.pid, note=False)
                    db.execute("INSERT INTO med_reminders(profile_id, body, remind, paused, created_name, created) SELECT profile_id, ?, 1, 0, 'me', 1700000000 FROM med_reminders WHERE profile_id=?",
                               (records._enc({**med_reminders.body(db, who.pid, who.nth(1)), "times": [hm], "days": list(days)}), who.pid))
                    records._bump(db, who.pid)
                    notes = [x for _, x in phone_lines.told(db, who.pid, was, "import")[0]]
                    i = max(x["id"] for x in med_reminders.listing(db, who.pid))
                    records._bump(db, who.pid)
                self.assertEqual(["tomorrow's 8:00\u00a0AM dose is already logged" in x for x in notes], [True] if says else [])
                who.judge.plan[i] = {"times": [hm], "days": list(days), "from": "2026-11-01", "until": None, "paused": False, "on": True, "since": "2026-11-01"}
                who.judge.until[i] = "2026-12-09" if says else ""
                who.see("file")
                self.sees(who, [], coming)

    def test_paused_by_hand_too(self):
        """Pause pressed on a line that the app has paused meanwhile: what made the app pause it taken back, it stays paused."""
        with self.person([(["08:00"], DAYS)], NY, "2026-12-10T07:00", two=True) as who:
            who.part()
            who.switch("pause", who.nth(1), paused=True)
            self.assertNotIn("runs again", who.mend())
            self.assertEqual((who._line(who.nth(1))["paused"], who.last["asked"]), (True, set()))


class Walk(rem.Case):
    WALKS, STEPS = 60, 24

    def walk(self, seed, two=False):
        self.setUp()
        who = Person(seed)
        with mock.patch.object(made.clock, "time", lambda: who.t), mock.patch.object(dbm, "now", lambda: int(who.t)):   # weakened: the app's clock, and what the database notes by it
            who.begin(two=two)
            for _ in range(self.STEPS):
                who.step()
                if who.judge.finds:
                    break
        return who

    def test_any_order(self):
        passed = collections.Counter()
        for seed in range(self.WALKS):
            who = self.walk(seed)
            passed += who.judge.passed
            with self.subTest(seed=seed, plan=who.name):
                self.assertEqual(who.judge.finds, [])
        self.assertTrue(passed)

    def test_with_a_medication_parted_and_made_one_again(self):
        """The app itself pauses its schedule, and has it run again."""
        for seed in range(self.WALKS // 2):
            who = self.walk(seed, True)
            with self.subTest(seed=seed, plan=who.name):
                self.assertEqual(who.judge.finds, [])


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1].isdigit():   # many walks, each find in words
        setUpModule()
        Person.loud = sys.argv[1] == "1"
        case, first, kinds, passed = Walk(), int(sys.argv[2]) if len(sys.argv) > 2 else 0, collections.Counter(), collections.Counter()
        for seed in range(first, first + int(sys.argv[1])):
            who = case.walk(seed, sys.argv[3:] == ["two"])
            passed += who.judge.passed
            if sys.argv[1] == "1":
                print(who.judge.finds)
            for what, more, story in who.judge.finds[:1]:
                kinds[what, more[0] if isinstance(more[0], str) else ""] += 1
                print(f"\n== walk {seed}, {who.name}: {what} {more}", *story[-9:], sep="\n   ", flush=True)
        print("\nfound:", *kinds.items(), "\nlet pass:", *passed.items(), sep="\n  ")
        case.doCleanups()
        tearDownModule()
    else:
        unittest.main()
