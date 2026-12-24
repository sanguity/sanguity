#!/usr/bin/env python3
"""A dose logged in another time zone (server/phone_zones.py), asked as the app asks: read by the moment it was taken wherever
the phone is now, on Today, yesterday, its medication's page, in the week's counts, in what a changed schedule counts from, and in
the reminders, which never differ from the rows.

Both ways round the world, an hour's difference, half-hour zones, the nights the clocks change, two times a day, late, skipped
and As needed, a zone this phone doesn't know, an export's and a watch's; that nothing else changes for a dose of the phone's own
clock; and walks of doses and flights, each step held against the rule of a server's notifications. Fictional data only.

  python3 tests/test_phone_zones.py
"""
import datetime, json, random, re, unittest
from unittest import mock
from zoneinfo import ZoneInfo

import test_phone_mode as mode   # sets phone mode's environment, before the app is imported
import test_phone_meds as made
import test_phone_reminders as rem

from server import crypto, db as dbm, export, med_log, med_reminders, notify, phone, phone_meds, phone_reminders, phone_zones, records, watch_store   # noqa: E402

database, now, line, simple, tap, meds_of, page_of = mode.database, made.now, made.line, made.simple, made.tap, made.meds_of, made.page_of
NY, TOKYO, LONDON, KEY, ONE = made.NY, "Asia/Tokyo", "Europe/London", "fictionamide", made.ONE
REF = phone_meds.ref(KEY)


def setUpModule():
    made.setUpModule()


def tearDownModule():
    made.tearDownModule()


def dose(pid, t, tz, status="taken", slot=None, need=False, key=KEY):
    """One logged in the zone tz."""
    with database() as db, dbm.transaction(db):
        return med_log.add(db, pid, phone.session(db), {**med_log.check(db, pid, key, t, status, None, slot, None, None, ONE, need), "tz": tz})


def plain(said):
    return said and said.replace("\u00a0", " ")


def rows(got):
    return [(r["at"], plain(r["said"])) for r in got["today"]]


def beside(got):
    return [plain(x["said"]) for r in got["any_time"] for x in r["logged"]]


def local(reminders, zone):
    return [f"{datetime.datetime.fromisoformat(r['at']).astimezone(ZoneInfo(zone)):%m-%d %H:%M}" for r in reminders if r["profile"] is not None]


class Case(rem.Case):
    def seen(self, pid, wall, zone):
        """(Today, the medication's page, the next reminder, those that came and still stand) of the phone then and there."""
        rem.phone_in(zone)
        with now(wall, zone):
            got, page, told = meds_of(pid), page_of(pid, REF), rem.whole()
        self.assertEqual((told["notices"], told["unsure"]), ([], []))
        return got, page, local(told["reminders"], zone)[0], local(told["due"], zone)


class Flights(Case):
    def test_tokyo_to_new_york(self):
        """8:00 AM ticked off in Tokyo is 6:00 PM of the evening before in New York, whose own 8:00 AM still comes."""
        pid = simple(("08:00",))
        rem.phone_in(TOKYO)
        for day in ("2026-12-10", "2026-12-11"):
            with now(f"{day}T08:01", TOKYO):
                r = tap(pid, meds_of(pid)["today"][0]["id"])
                self.assertEqual(r.status_code, 201, r.body)
        got, page, coming, came = self.seen(pid, "2026-12-10T21:00", NY)
        said = "Taken · 6:00 PM (8:00 AM Tokyo time) · 1 tablet"
        self.assertEqual((rows(got), coming, came), ([("08:00", said)], "12-11 08:00", []))
        self.assertEqual(got["today"][0]["logged_at"], "2026-12-10T18:00")
        self.assertEqual([plain(r["said"]) for r in page["log"]["rows"]],
                         ["Taken · Dec 10, 2026, 6:00 PM (8:00 AM Tokyo time) · 1 tablet", "Taken · Dec 9, 2026, 6:00 PM (8:00 AM Tokyo time) · 1 tablet"])
        self.assertEqual(page["log"]["yesterday"]["open"], [])
        got, _, coming, came = self.seen(pid, "2026-12-11T08:05", NY)
        self.assertEqual((rows(got), coming, came), ([("08:00", None)], "12-12 08:00", ["12-11 08:00"]))
        with now("2026-12-11T08:05"):   # logged there, and that taken back
            r = tap(pid, got["today"][0]["id"], seen=got["today"][0]["seen"])
            self.assertEqual(r.status_code, 201, r.body)
            self.assertEqual(rows(r.json()), [("08:00", "Taken · 8:00 AM · 1 tablet")])
            self.assertEqual(rem.whole()["due"], [])
            back = mode.inside("DELETE", f"/api/profiles/{pid}/phone/doses/{r.json()['logged_id']}")
            self.assertEqual((back.status_code, rows(back.json())), (200, [("08:00", None)]))
        got, _, _, _ = self.seen(pid, "2026-12-11T12:00", TOKYO)   # and home again: as it was
        self.assertEqual(rows(got), [("08:00", "Taken · 8:00 AM · 1 tablet")])

    def test_each_way(self):
        """(where and when it was logged, its status and time of the schedule; where the phone is then; today's rows, what's beside
        them, the next reminder and those that came)."""
        for what, times, (t, tz, status, slot), (wall, zone), want in (
                ("east", ("08:00",), ("2026-12-10T08:00", NY, "taken", "08:00"), ("2026-12-11T07:00", TOKYO), ([("08:00", None)], [], "12-11 08:00", [])),
                ("an hour west", ("08:00",), ("2026-12-10T08:00", NY, "taken", "08:00"), ("2026-12-10T09:00", "America/Chicago"),
                 ([("08:00", "Taken · 7:00 AM (8:00 AM New York time) · 1 tablet")], [], "12-11 08:00", [])),
                ("an hour east", ("08:00",), ("2026-12-10T08:00", "America/Chicago", "taken", "08:00"), ("2026-12-10T10:00", NY),
                 ([("08:00", "Taken · 9:00 AM (8:00 AM Chicago time) · 1 tablet")], [], "12-11 08:00", [])),
                ("three hours west: more than two hours early", ("08:00",), ("2026-12-10T08:00", NY, "taken", "08:00"), ("2026-12-10T07:00", "America/Los_Angeles"),
                 ([("08:00", None)], ["Taken · 5:00 AM (8:00 AM New York time) · 1 tablet"], "12-10 08:00", [])),
                ("a half hour", ("08:00",), ("2026-12-10T08:00", "Asia/Kolkata", "taken", "08:00"), ("2026-12-10T12:00", LONDON),
                 ([("08:00", None)], ["Taken · 2:30 AM (8:00 AM Kolkata time) · 1 tablet"], "12-11 08:00", ["12-10 08:00"])),
                ("three quarters", ("08:00",), ("2026-12-10T08:10", "Asia/Kathmandu", "late", "08:00"), ("2026-12-10T09:00", "Asia/Kolkata"),
                 ([("08:00", None)], ["Taken late · 7:55 AM (8:10 AM Kathmandu time) · 1 tablet"], "12-11 08:00", ["12-10 08:00"])),
                ("twice a day: the evening's isn't tonight's", ("08:00", "20:00"), ("2026-12-10T20:00", TOKYO, "taken", "20:00"), ("2026-12-10T07:00", NY),
                 ([("08:00", None), ("20:00", None)], ["Taken · 6:00 AM (8:00 PM Tokyo time) · 1 tablet"], "12-10 08:00", ["12-09 20:00"])),
                ("late", ("08:00",), ("2026-12-11T09:30", TOKYO, "late", "08:00"), ("2026-12-10T21:00", NY),
                 ([("08:00", "Taken late · 7:30 PM (9:30 AM Tokyo time) · 1 tablet")], [], "12-11 08:00", [])),
                ("skipped", ("08:00",), ("2026-12-11T08:00", TOKYO, "skipped", "08:00"), ("2026-12-10T21:00", NY),
                 ([("08:00", "Skipped · 6:00 PM (8:00 AM Tokyo time) · 1 tablet")], [], "12-11 08:00", [])),
                ("for no time, near one", ("08:00", "18:30"), ("2026-12-11T08:00", TOKYO, "taken", None), ("2026-12-10T21:00", NY),
                 ([("08:00", None), ("18:30", "Taken · 6:00 PM (8:00 AM Tokyo time) · 1 tablet")], [], "12-11 08:00", [])),
                ("for no time, near none", ("08:00",), ("2026-12-11T08:00", TOKYO, "taken", None), ("2026-12-10T19:00", NY),
                 ([("08:00", None)], ["Taken · 6:00 PM (8:00 AM Tokyo time) · 1 tablet"], "12-11 08:00", ["12-10 08:00"])),
                ("across midnight", ("23:50",), ("2026-12-11T14:05", TOKYO, "taken", None), ("2026-12-11T00:10", NY),
                 ([("23:50", None)], ["Taken · 12:05 AM (2:05 PM Tokyo time) · 1 tablet · for yesterday's 11:50 PM"], "12-11 23:50", [])),
                ("the furthest apart", ("08:00",), ("2026-12-12T08:00", "Pacific/Kiritimati", "taken", "08:00"), ("2026-12-11T08:00", "Pacific/Pago_Pago"),
                 ([("08:00", "Taken · 7:00 AM (8:00 AM Kiritimati time) · 1 tablet")], [], "12-12 08:00", [])),   # (25 hours: an hour off, on the day before)
                ("the hour the clocks go back", ("08:00",), ("2026-10-31T08:00", NY, "taken", "08:00"), ("2026-10-31T13:00", LONDON),
                 ([("08:00", "Taken · 12:00 PM (8:00 AM New York time) · 1 tablet")], [], "11-01 08:00", []))):
            with self.subTest(what):
                self.setUp()
                pid = simple(times, start="2026-10-01")
                dose(pid, t, tz, status, slot)
                got, _, coming, came = self.seen(pid, wall, zone)
                self.assertEqual((rows(got), beside(got), coming, came), want)

    def test_as_needed(self):
        """One logged As needed is for no time of the schedule, wherever it was."""
        pid = simple(("18:00",))
        line(pid, KEY, dose=ONE, on=False)
        dose(pid, "2026-12-11T08:00", TOKYO, need=True)
        got, _, _, came = self.seen(pid, "2026-12-10T19:00", NY)
        self.assertEqual((rows(got), beside(got), came), ([("18:00", None)], ["Taken · 6:00 PM (8:00 AM Tokyo time) · 1 tablet"], ["12-10 18:00"]))

    def test_never_for_two(self):
        """Two that both stand for one time: one has the row, the other is shown beside it, and the time after is still open. The phone's
        own is matched first."""
        pid = simple(("08:00", "20:00"))
        dose(pid, "2026-12-11T08:00", TOKYO, slot="08:00")   # 6:00 PM
        dose(pid, "2026-12-10T08:30", NY, slot="08:00")
        got, page, coming, _ = self.seen(pid, "2026-12-10T18:30", NY)
        self.assertEqual((rows(got), beside(got), coming), ([("08:00", "Taken · 8:30 AM · 1 tablet"), ("20:00", None)], ["Taken · 6:00 PM (8:00 AM Tokyo time) · 1 tablet"], "12-10 20:00"))
        self.assertEqual(len(page["log"]["rows"]), 2)

    def test_a_watchs_of_the_same_dose(self):
        """A watch's of the same moment as one typed in stands for no other time; one of another moment does, as ever."""
        for at, evening in (("2026-12-10T18:02:00-05:00", None), ("2026-12-10T18:40:00-05:00", "Taken · 6:40 PM · from Apple Health")):
            with self.subTest(at):
                self.setUp()
                pid = simple(("08:00", "19:00"))
                dose(pid, "2026-12-11T08:00", TOKYO, slot="08:00")
                with mock.patch.object(watch_store, "load", lambda db, p: {"med_doses": [[at, "Fictionamide 10 mg tablet", "taken", None, "", "Apple Health"]]}):   # weakened: a watch's file with one dose
                    got, page, _, _ = self.seen(pid, "2026-12-10T18:50", NY)
                self.assertEqual(rows(got), [("08:00", "Taken · 6:00 PM (8:00 AM Tokyo time) · 1 tablet"), ("19:00", evening)])
                self.assertEqual(len(page["log"]["rows"]), 2)

    def test_the_week(self):
        """A dose counts in the week and for the time its moment has here."""
        pid = simple(("08:00",), start="2026-12-07")
        for d in (8, 9, 10, 11):   # Tokyo's of Tuesday to Friday are Monday's to Thursday's here
            dose(pid, f"2026-12-{d:02}T08:00", TOKYO, slot="08:00")
        got, page, _, _ = self.seen(pid, "2026-12-10T21:00", NY)
        self.assertEqual({got["week_said"], page["log"]["week_said"]}, {"This week: 4 of 4 scheduled doses taken"})
        got, _, _, _ = self.seen(pid, "2026-12-11T09:00", NY)
        self.assertEqual(got["week_said"], "This week: 4 of 5 scheduled doses taken")

    def test_a_changed_line(self):
        """It counts from tomorrow where a dose was taken today by the phone's own day, and from today where it wasn't."""
        for wall, first in (("2026-12-10T21:00", "2026-12-11"), ("2026-12-11T07:00", "2026-12-11")):
            with self.subTest(wall):
                self.setUp()
                pid = simple(("08:00",))
                dose(pid, "2026-12-11T08:00", TOKYO, slot="08:00")
                with now(wall):
                    x = mode.inside("GET", f"/api/profiles/{pid}/phone/medications/{REF}/schedule").json()["lines"][0]
                    r = mode.inside("PUT", f"/api/profiles/{pid}/phone/medications/{REF}/schedule/{x['id']}",
                                    {**{k: x[k] for k in ("days", "from", "until", "asneeded", "on", "was", "dose") if k in x}, "times": [{"at": "09:30", "amount": 1, "unit": "tablet"}]})
                self.assertEqual(r.status_code, 200, r.body)
                self.assertEqual(r.json()["lines"][0]["from"], first)
                self.assertEqual("It counts from tomorrow" in r.json()["done_said"], wall < first)

    def test_one_the_page_didnt_show(self):
        """Logged beside one of another zone the phone didn't show: refused, and that one named with its time there."""
        pid = simple(("08:00",))
        dose(pid, "2026-12-11T07:00", TOKYO)   # 5:00 PM
        with now("2026-12-10T18:00"):
            r = tap(pid, page_of(pid, REF)["log"]["dose"]["id"], seen=[])
        self.assertEqual(r.status_code, 409)
        self.assertIn("(5:00 PM (7:00 AM Tokyo time), taken)", plain(r.json()["detail"]))
        self.assertEqual([plain(d["said"]) for d in r.json()["doses"]], ["Taken · 5:00 PM (7:00 AM Tokyo time) · 1 tablet"])

    def test_what_is_kept(self):
        """What's saved, and so an export, says the dose as it was logged."""
        pid = simple(("08:00",))
        did = dose(pid, "2026-12-11T08:00", TOKYO, slot="08:00")
        self.seen(pid, "2026-12-10T21:00", NY)
        with database() as db:
            self.assertEqual([(d["id"], d["t"], d["slot"], d["tz"]) for d in med_log.listing(db, pid)], [(did, "2026-12-11T08:00", "08:00", TOKYO)])
            self.assertEqual([(d["t"], d["slot"], d["tz"]) for d in json.loads(records.served(db, pid))["doses"]], [("2026-12-11T08:00", "08:00", TOKYO)])


class Export(Case):
    def test_whether_its_time_has_come(self):
        """An export's dose is held against the clock it was logged by: one taken in Tokyo has come though its words are of tomorrow
        here, and one that isn't here yet hasn't though they're of today."""
        body = {"med": KEY, "name": "Fictionamide", "status": "taken", "slot": None}
        for t, tz, slot, want in (("2026-12-11T08:00", TOKYO, "08:00", (1, 0, 0)), ("2026-12-10T21:30", "America/Los_Angeles", None, (0, 1, 0)),
                                  ("2026-12-11T08:00", "", "08:00", (0, 1, 0)), ("2026-12-11T08:00", "Nowhere/Known", "08:00", (0, 1, 0)),
                                  ("2026-12-11T08:00", TOKYO, "20:00", (1, 0, 1))):
            with self.subTest(t=t, tz=tz, slot=slot), now("2026-12-10T22:00"):
                pid = made.profile()
                with database() as db, dbm.transaction(db):
                    n = export.restore(db, pid, {"doses": [{**body, "t": t, "tz": tz, "slot": slot}]}, lambda name: None, [], until="2026-12-10T22:00")
                self.assertEqual((n["doses"], n["dosesAhead"], n["dosesFar"]), want)


class Unchanged(Case):
    """A dose of the phone's own clock."""
    def zoned(self, pid, tz):
        with database() as db, dbm.transaction(db):
            for r in db.execute("SELECT id, body FROM med_doses WHERE profile_id=?", (pid,)).fetchall():
                d = json.loads(crypto.dec(r["body"]))
                db.execute("UPDATE med_doses SET body=? WHERE id=?", (crypto.enc(json.dumps({**d, "tz": tz})), r["id"]))
            records._bump(db, pid)
            records.keep_doses(db, pid)

    def test_the_same_answers(self):
        """The made-up profile's every answer, whether its doses say no zone, the phone's, one with the same clock or one not known;
        and with one of another clock, they're not."""
        with now(made.NOON):
            pid = made.made_up()

            def answers():
                with mock.patch.object(watch_store, "load", lambda db, p: {"med_doses": made.SENT}):   # weakened: the made-up watch's file
                    return json.dumps([made.whole(pid), rem.whole()])
            was = answers()
            with mock.patch.object(phone_meds._Book, "read", lambda b, typed: typed), mock.patch.object(phone_meds._Book, "match", lambda b, *a: med_log.match(*a)):   # weakened: as if no dose had a zone
                self.assertEqual(answers(), was)
            for tz in (NY, "America/Toronto", "US/Eastern", "Nowhere/Known", "../etc", TOKYO):
                self.zoned(pid, tz)
                (self.assertEqual if tz != TOKYO else self.assertNotEqual)(answers(), was, tz)

    def test_a_place(self):
        for name, want in (("America/Argentina/Buenos_Aires", "Buenos Aires time"), ("UTC", "UTC"), ("Etc/GMT", "UTC"), ("Etc/GMT+5", "Etc/GMT+5"), ("EST5EDT", "EST5EDT"), (TOKYO, "Tokyo time")):
            self.assertEqual(phone_zones.place(name), want)
        self.assertEqual([made.page_js(f"zonePlace({json.dumps(n)})", ["dates.js"], made.PRE) for n in ("America/Argentina/Buenos_Aires", "Etc/GMT+5", "Etc/GMT")], ["Buenos Aires time", "Etc/GMT+5", "UTC"])


class Walk(Case):
    """Doses and flights in any order: at every step Today, yesterday, the week and the reminders say the same."""
    ZONES = (NY, TOKYO, LONDON, "America/Los_Angeles", "America/Chicago", "Asia/Kolkata", "Asia/Kathmandu", "Australia/Lord_Howe", "Pacific/Kiritimati", "Pacific/Pago_Pago", "UTC")

    def step(self, pid, times, t, zone, ids):
        z = ZoneInfo(zone)
        wall = datetime.datetime.fromtimestamp(t, z)
        rem.phone_in(zone)
        with mock.patch.object(made.clock, "time", lambda: t):
            got, told = meds_of(pid), rem.whole()
            with database() as db:
                b, typed = phone_meds._Book(db, pid, mode.person_id()), med_log.listing(db, pid)
                m = b.med(REF)
                days = {n: (wall.date() + datetime.timedelta(days=n)) for n in range(-8, 3)}
                by_day = {n: phone_meds._scheduled(b, m, d.isoformat()) for n, d in days.items()}
                line_ = med_reminders.listing(db, pid)[0]
                logged = med_reminders.logged_today(db, pid, {**line_, "tz": ""}, b.today, med_reminders.current(db, pid), b.sent, b.read, b.match)
        self.assertEqual([(r["at"], r["state"]) for r in got["today"]], [(r["at"], r["state"]) for r in by_day[0][0]])
        # the reminders are the open rows of these days
        mine = {phone_reminders._moment(days[n], r["at"], z) for n in (-1, 0, 1) for r in by_day[n][0] if not r["state"]}
        said = {int(datetime.datetime.fromisoformat(r["at"]).timestamp()) for r in told["due"] + told["reminders"] if r["profile"] is not None}
        last = notify._at(days[2], "00:00", z)
        self.assertEqual({x for x in said if x < last}, {x for x in mine if x >= t - phone_reminders.DUE_FOR})
        # each row is logged where a server's notifications say it is, asked of the same doses
        sched = [(notify._at(d, hm, z), hm, d, z, zone) for d in days.values() for hm in times]
        for n in range(-7, 2):
            for r in by_day[n][0]:
                self.assertEqual(bool(r["state"]), notify._logged_for(typed, [], sched, notify._at(days[n], r["at"], z), z), (days[n], r["at"]))
        # none stands for two times, and none is gone
        stand = [r["logged_id"] for n in range(-7, 2) for r in by_day[n][0] if r["logged_id"]]
        self.assertEqual(len(stand), len(set(stand)))
        shown = {i for n in range(-8, 3) for i in [r["logged_id"] for r in by_day[n][0]] + [x["id"] for x in by_day[n][1]]}
        self.assertEqual(ids - shown, set())
        rows_ = [r for d in range(wall.weekday() + 1) for r in by_day[-d][0] if r["state"] or d or r["at"] <= f"{wall:%H:%M}"]
        taken = sum(r["state"] in ("taken", "late") for r in rows_)
        self.assertEqual([int(x) for x in re.search(r"(\d+) of (\d+)", got["week_said"]).groups()] if rows_ else None, [taken, len(rows_)] if rows_ else None)
        self.assertEqual(logged, any(r["state"] for r in by_day[0][0]) or any(plain(x["said"]).count("for ") == 0 for x in by_day[0][1]))
        return got

    def test_any_walk(self):
        rnd, flown = random.Random(1211), 0
        for start in ("2026-03-05T06:00", "2026-10-22T06:00", "2026-11-28T06:00"):
            for _ in range(5):
                self.setUp()
                times = sorted(rnd.sample(("00:30", "07:45", "08:00", "12:00", "18:10", "20:00", "23:30"), rnd.randint(1, 3)))
                pid, zone, ids = simple(times, "2026-01-01", start="2026-01-01"), rnd.choice(self.ZONES), set()
                t = int(datetime.datetime.fromisoformat(start).replace(tzinfo=datetime.timezone.utc).timestamp())
                for _ in range(22):
                    with self.subTest(start=start, times=times, zone=zone, t=t):
                        got = self.step(pid, times, t, zone, ids)
                        for r in [r for r in got["today"] if not r["state"]]:
                            status = rnd.choice(("taken", "taken", "late", "skipped"))
                            hm = f"{datetime.datetime.fromtimestamp(t, ZoneInfo(zone)):%H:%M}"
                            if r["at"] <= hm and rnd.random() < .8:
                                with mock.patch.object(made.clock, "time", lambda: t):
                                    done = tap(pid, r["id"], status)
                                self.assertEqual(done.status_code, 201, done.body)
                                ids.add(done.json()["logged_id"])
                        self.step(pid, times, t, zone, ids)
                    if rnd.random() < .35:
                        zone, flown = rnd.choice(self.ZONES), flown + 1
                    t += rnd.randint(1, 11) * 3600 + rnd.randint(0, 59) * 60
        self.assertGreater(flown, 50)


if __name__ == "__main__":
    unittest.main()
