#!/usr/bin/env python3
"""A dose logged in another time zone (server/phone_zones.py), asked as the app asks: read by the moment it was taken wherever
the phone is now, on Today, yesterday, its medication's page, in the week's counts, in what a changed schedule counts from, and in
the reminders, which never differ from the rows.

Both ways round the world, an hour's difference, half-hour zones, the nights the clocks change, two times a day, late, skipped
and As needed, a zone this phone doesn't know, an export's and a watch's; that nothing else changes for a dose of the phone's own
clock; and walks of doses and flights, each step held against the rule of a server's notifications. Fictional data only.

  python3 tests/test_phone_zones.py
"""
import datetime, json, random, re, unittest, zoneinfo
from unittest import mock
from zoneinfo import ZoneInfo

import test_phone_mode as mode   # sets phone mode's environment, before the app is imported
import test_phone_meds as made
import test_phone_reminders as rem

from server import config, crypto, db as dbm, export, med_log, notify, phone, phone_meds, phone_more, phone_reminders, phone_zones, records, settings, watch_store   # noqa: E402

database, now, line, simple, tap, meds_of, page_of = mode.database, made.now, made.line, made.simple, made.tap, made.meds_of, made.page_of
NY, TOKYO, LONDON, KEY, ONE = made.NY, "Asia/Tokyo", "Europe/London", "fictionamide", made.ONE
REF = phone_meds.ref(KEY)


def setUpModule():
    made.setUpModule()


def tearDownModule():
    made.tearDownModule()


def dose(pid, t, tz, status="taken", slot=None, need=False, key=KEY, filed=False):
    """One logged in the zone tz. filed: as a file brought it."""
    with database() as db, dbm.transaction(db):
        who = {**phone.session(db), **({"id": None} if filed else {})}
        return med_log.add(db, pid, who, {**med_log.check(db, pid, key, t, status, None, slot, None, None, ONE, need), "tz": tz})


def by_page(pid, wall, zone):
    """One logged then and there with the page's Log a dose, which says no time of the schedule."""
    rem.phone_in(zone)
    with now(wall, zone):
        to = page_of(pid, REF)["log"]["dose"]
        r = tap(pid, to["id"], seen=to["seen"])
    if r.status_code != 201:
        raise AssertionError(r.body)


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

    def test_the_row_says_which_dose_its_tick_is(self):
        """Ticked by one logged on another clock: that it's that one, on which day there; and how long ago, where it was about as near another time."""
        one = "This is the dose you logged at "
        for what, times, (t, tz, status, slot), (wall, zone), want in (
                ("much the nearest", ("08:00", "20:00"), ("2026-12-10T20:00", TOKYO, "taken", "20:00"), ("2026-12-10T07:00", NY),
                 {"08:00": one + "8:00 PM Tokyo time on Dec 10, 2026."}),
                ("halfway", ("08:00",), ("2026-12-10T08:00", NY, "taken", "08:00"), ("2026-12-10T21:00", "Asia/Bangkok"),
                 {"08:00": one + "8:00 AM New York time on Dec 10, 2026. You took it 1 hour ago."}),
                ("halfway but for some minutes, late", ("08:00",), ("2026-12-10T07:40", NY, "late", "08:00"), ("2026-12-10T20:41", "Asia/Bangkok"),
                 {"08:00": one + "7:40 AM New York time on Dec 10, 2026. You took it 1 hour and 1 minute ago."}),
                ("this very minute", ("08:00",), ("2026-12-10T08:00", NY, "taken", "08:00"), ("2026-12-10T20:00", "Asia/Bangkok"),
                 {"08:00": one + "8:00 AM New York time on Dec 10, 2026. You took it less than a minute ago."}),
                ("skipped", ("08:00",), ("2026-12-10T08:00", NY, "skipped", "08:00"), ("2026-12-10T21:00", "Asia/Bangkok"),
                 {"08:00": "This is the dose you marked skipped at 8:00 AM New York time on Dec 10, 2026."}),
                ("the phone's own clock", ("08:00",), ("2026-12-10T08:00", NY, "taken", "08:00"), ("2026-12-10T21:00", NY), {"08:00": None})):
            for filed in (False, True):
                with self.subTest(what, filed=filed):
                    pid = simple(times)
                    dose(pid, t, tz, status, slot, filed=filed)
                    got, *_ = self.seen(pid, wall, zone)
                    if filed:   # (whose it is isn't known)
                        want = {k: v and v.replace("the dose you logged", "the dose logged").replace("the dose you marked", "the dose marked").replace("You took it", "It was taken") for k, v in want.items()}
                    self.assertEqual({r["at"]: plain(r["there_said"]) for r in got["today"]}, {**dict.fromkeys(times), **want})
                    with now(wall, zone):
                        over = mode.inside("GET", f"/api/profiles/{pid}/phone/overview").json()
                    self.assertEqual([r["there_said"] for r in over["doses"]["today"]], [r["there_said"] for r in got["today"]])

    def test_three_a_day_and_a_night_flight(self):
        """All of a day's given in New York; the next morning in Berlin the evening's is on the 8:00 AM, as near to the evening before: it says so."""
        pid = simple(("08:00", "14:00", "20:00"))
        for at in ("08:00", "14:00", "20:00"):
            dose(pid, f"2026-12-10T{at}", NY, slot=at)
        got, page, _, _ = self.seen(pid, "2026-12-11T08:05", "Europe/Berlin")
        self.assertEqual([(r["at"], plain(r["said"]), plain(r["there_said"])) for r in got["today"]],
                         [("08:00", "Taken · 2:00 AM (8:00 PM New York time) · 1 tablet",
                           "This is the dose you logged at 8:00 PM New York time on Dec 10, 2026. You took it 6 hours and 5 minutes ago."), ("14:00", None, None), ("20:00", None, None)])
        self.assertEqual(got["doses_said"], phone_more.DOSES_SAID)

    def test_two_close_times_are_as_near(self):
        """Two of the schedule's own times an hour apart: which of them it counts for is said with how long ago."""
        pid = simple(("08:00", "09:00"))
        dose(pid, "2026-12-10T08:00", "Asia/Kolkata", slot="08:00")
        got, *_ = self.seen(pid, "2026-12-10T10:00", LONDON)
        self.assertEqual([plain(r["there_said"]) for r in got["today"]],
                         ["This is the dose you logged at 8:00 AM Kolkata time on Dec 10, 2026. You took it 7 hours and 30 minutes ago.", None])

    def test_the_list_says_where_doses_count(self):
        """Medications says it as the Overview does: while a dose of the last day, or week for one of some days, was logged on another clock."""
        said = "Doses you logged before count for the nearest time here, so check Today. Before a long trip, ask your doctor or pharmacist how to move your times."
        self.assertEqual(said, phone_more.DOSES_SAID)
        for what, days, wall, zone, want in (("a day", made.DAILY, "2026-12-11T07:00", TOKYO, said), ("two days", made.DAILY, "2026-12-13T07:00", TOKYO, None), ("home", made.DAILY, "2026-12-10T21:00", NY, None),
                                             ("a week", ["th"], "2026-12-15T07:00", TOKYO, said), ("more", ["th"], "2026-12-19T07:00", TOKYO, None)):
            with self.subTest(what):
                pid, other = simple(("08:00",), days=days), simple(("08:00",))
                dose(pid, "2026-12-10T08:00", NY, slot="08:00")
                self.assertEqual(self.seen(pid, wall, zone)[0]["doses_said"], want)
                self.assertIsNone(self.seen(other, wall, zone)[0]["doses_said"], "another profile's is none of theirs")

    def test_an_amount_beside_the_other_clock(self):
        """One of a unit typed as "tablets" is "1 tablet" in the row, in what was logged and beside the time it had there; the other row, open, says that dose."""
        pid = simple(None)
        line(pid, KEY, ("08:00", "18:30"), [{"amount": n, "unit": "tablets"} for n in (1, 2)])
        rem.phone_in(LONDON)
        with now("2026-12-10T08:00", LONDON):
            self.assertEqual(tap(pid, meds_of(pid)["today"][0]["id"]).status_code, 201)
        got, *_ = self.seen(pid, "2026-12-10T19:00", "Asia/Kolkata")
        self.assertEqual([(r["at"], r["amount_said"], plain(r["said"]), plain(r["before_said"])) for r in got["today"]],
                         [("08:00", "1 tablet", None, "You logged one at 1:30 PM (8:00 AM London time)."),
                          ("18:30", "2 tablets", "Taken · 1:30 PM (8:00 AM London time) · 1 tablet", None)])

    def test_each_way(self):
        """(where and when it was logged, its status and time of the schedule; where the phone is then; today's rows, what's beside
        them, the next reminder and those that came)."""
        for what, times, (t, tz, status, slot), (wall, zone), want in (
                ("east", ("08:00",), ("2026-12-10T08:00", NY, "taken", "08:00"), ("2026-12-11T07:00", TOKYO),
                 ([("08:00", "Taken · yesterday 10:00 PM (8:00 AM New York time) · 1 tablet")], [], "12-12 08:00", [])),
                ("an hour west", ("08:00",), ("2026-12-10T08:00", NY, "taken", "08:00"), ("2026-12-10T07:30", "America/Chicago"),
                 ([("08:00", "Taken · 7:00 AM (8:00 AM New York time) · 1 tablet")], [], "12-11 08:00", [])),
                ("an hour east", ("08:00",), ("2026-12-10T08:00", "America/Chicago", "taken", "08:00"), ("2026-12-10T10:00", NY),
                 ([("08:00", "Taken · 9:00 AM (8:00 AM Chicago time) · 1 tablet")], [], "12-11 08:00", [])),
                ("three hours west", ("08:00",), ("2026-12-10T08:00", NY, "taken", "08:00"), ("2026-12-10T07:00", "America/Los_Angeles"),
                 ([("08:00", "Taken · 5:00 AM (8:00 AM New York time) · 1 tablet")], [], "12-11 08:00", [])),
                ("three hours back", ("08:00",), ("2026-12-10T08:00", "America/Los_Angeles", "taken", "08:00"), ("2026-12-10T18:00", NY),
                 ([("08:00", "Taken · 11:00 AM (8:00 AM Los Angeles time) · 1 tablet")], [], "12-11 08:00", [])),
                ("five hours west", ("08:00",), ("2026-12-10T08:00", LONDON, "taken", "08:00"), ("2026-12-10T13:00", NY),
                 ([("08:00", "Taken · 3:00 AM (8:00 AM London time) · 1 tablet")], [], "12-11 08:00", [])),
                ("a half hour", ("08:00",), ("2026-12-10T08:00", "Asia/Kolkata", "taken", "08:00"), ("2026-12-10T12:00", LONDON),
                 ([("08:00", "Taken · 2:30 AM (8:00 AM Kolkata time) · 1 tablet")], [], "12-11 08:00", [])),
                ("three quarters, late", ("08:00",), ("2026-12-10T08:10", "Asia/Kathmandu", "late", "08:00"), ("2026-12-10T09:00", "Asia/Kolkata"),
                 ([("08:00", "Taken late · 7:55 AM (8:10 AM Kathmandu time) · 1 tablet")], [], "12-11 08:00", [])),
                ("twice a day: the evening's is the morning's", ("08:00", "20:00"), ("2026-12-10T20:00", TOKYO, "taken", "20:00"), ("2026-12-10T07:00", NY),
                 ([("08:00", "Taken · 6:00 AM (8:00 PM Tokyo time) · 1 tablet"), ("20:00", None)], [], "12-10 20:00", [])),
                ("skipped, long after: by the time it was for", ("08:00",), ("2026-12-11T23:30", TOKYO, "skipped", "08:00"), ("2026-12-11T10:00", NY),
                 ([("08:00", None)], ["Skipped · 9:30 AM (11:30 PM Tokyo time) · 1 tablet · for yesterday's 8:00 AM"], "12-12 08:00", ["12-11 08:00"])),
                ("taken, long after: by when it was", ("08:00",), ("2026-12-11T23:30", TOKYO, "late", "08:00"), ("2026-12-11T10:00", NY),
                 ([("08:00", "Taken late · 9:30 AM (11:30 PM Tokyo time) · 1 tablet")], [], "12-12 08:00", [])),
                ("halfway round: the earlier", ("08:00",), ("2026-12-10T08:00", NY, "taken", "08:00"), ("2026-12-10T21:00", "Asia/Bangkok"),
                 ([("08:00", "Taken · 8:00 PM (8:00 AM New York time) · 1 tablet")], [], "12-11 08:00", [])),
                ("equally near: the one of its own label", ("08:00", "16:00"), ("2026-12-10T16:00", LONDON, "taken", "16:00"), ("2026-12-10T12:00", "America/Halifax"),
                 ([("08:00", None), ("16:00", "Taken · 12:00 PM (4:00 PM London time) · 1 tablet")], [], "12-11 08:00", [])),
                ("from the page, on one there", ("08:00", "18:30"), ("2026-12-11T08:00", TOKYO, "taken", None), ("2026-12-10T21:00", NY),
                 ([("08:00", None), ("18:30", "Taken · 6:00 PM (8:00 AM Tokyo time) · 1 tablet")], [], "12-11 08:00", [])),
                ("on none there, near one here", ("08:00", "18:30"), ("2026-12-11T05:00", TOKYO, "taken", None), ("2026-12-10T21:00", NY),
                 ([("08:00", None), ("18:30", None)], ["Taken · 3:00 PM (5:00 AM Tokyo time) · 1 tablet"], "12-11 08:00", ["12-10 18:30"])),
                ("on none there, on one here", ("08:00", "18:30"), ("2026-12-11T04:30", LONDON, "taken", None), ("2026-12-11T09:00", "Asia/Karachi"),
                 ([("08:00", "Taken · 9:30 AM (4:30 AM London time) · 1 tablet"), ("18:30", None)], [], "12-11 18:30", [])),
                ("a time no line has, from a file: as from the page", ("08:00",), ("2026-12-10T08:05", NY, "taken", "21:00"), ("2026-12-10T08:01", "America/Los_Angeles"),
                 ([("08:00", "Taken · 5:05 AM (8:05 AM New York time) · 1 tablet")], [], "12-11 08:00", [])),
                ("a time no line has now: for none, as at home", ("08:00",), ("2026-12-10T08:05", NY, "taken", "21:00"), ("2026-12-10T08:01", "America/Los_Angeles"),
                 ([("08:00", None)], ["Taken · 5:05 AM (8:05 AM New York time) · 1 tablet"], "12-11 08:00", ["12-10 08:00"])),
                ("across midnight", ("23:50",), ("2026-12-11T14:05", TOKYO, "taken", None), ("2026-12-11T00:10", NY),
                 ([("23:50", None)], ["Taken · 12:05 AM (2:05 PM Tokyo time) · 1 tablet · for yesterday's 11:50 PM"], "12-11 23:50", [])),
                ("the furthest apart", ("08:00",), ("2026-12-12T08:00", "Pacific/Kiritimati", "taken", "08:00"), ("2026-12-11T08:00", "Pacific/Pago_Pago"),
                 ([("08:00", "Taken · 7:00 AM (8:00 AM Kiritimati time) · 1 tablet")], [], "12-12 08:00", [])),
                ("the hour the clocks go back", ("08:00",), ("2026-10-31T08:00", NY, "taken", "08:00"), ("2026-10-31T13:00", LONDON),
                 ([("08:00", "Taken · 12:00 PM (8:00 AM New York time) · 1 tablet")], [], "11-01 08:00", []))):
            with self.subTest(what):
                self.setUp()
                pid = simple(times, start="2026-10-01")
                dose(pid, t, tz, status, slot, filed="from a file" in what)
                got, _, coming, came = self.seen(pid, wall, zone)
                self.assertEqual((rows(got), beside(got), coming, came), want)

    def test_one_weekday(self):
        """A week's dose counts for that week's, however far the flight: 14 hours before it's scheduled here, or after."""
        for (t, tz), (wall, zone), said in ((("2026-12-07T08:00", TOKYO), ("2026-12-07T08:05", NY), "Taken · yesterday 6:00 PM (8:00 AM Tokyo time) · 1 tablet"),
                                            (("2026-12-07T08:00", NY), ("2026-12-07T23:00", TOKYO), "Taken · 10:00 PM (8:00 AM New York time) · 1 tablet"),
                                            (("2026-12-07T01:00", "Pacific/Kiritimati"), ("2026-12-07T08:05", "Pacific/Pago_Pago"), "Taken · yesterday 12:00 AM (1:00 AM Kiritimati time) · 1 tablet")):
            with self.subTest(tz=tz):
                self.setUp()
                pid = simple(("08:00",), days=["mo"], start="2026-11-02")
                dose(pid, t, tz, slot="08:00")
                got, _, coming, came = self.seen(pid, wall, zone)
                self.assertEqual((rows(got), coming, came), ([("08:00", said)], "12-14 08:00", []))
                self.assertIn("1 of 1", got["week_said"])

    def test_a_weeks_dose_logged_from_its_page(self):
        """8:05 AM in New York, with Log a dose: it's that week's in Los Angeles too, at 8:01 AM."""
        pid = simple(("08:00",), days=["we"], start="2026-11-04")
        by_page(pid, "2026-12-09T08:05", NY)
        got, page, coming, came = self.seen(pid, "2026-12-09T08:01", "America/Los_Angeles")
        self.assertEqual((rows(got), coming, came), ([("08:00", "Taken · 5:05 AM (8:05 AM New York time)")], "12-16 08:00", []))
        self.assertEqual((page["log"]["week_said"], page["log"]["rows"][0]["from_said"]), ("This week: 1 of 1 scheduled dose taken", None))

    def test_two_uneven_times_and_one_logged_from_the_page(self):
        """8:00 AM and 3:30 PM, the first logged with Log a dose in New York: London's 8:00 isn't brought at 1:10 PM, and its row says why."""
        pid = simple(("08:00", "15:30"))
        by_page(pid, "2026-12-09T08:05", NY)
        got, _, coming, came = self.seen(pid, "2026-12-09T13:10", LONDON)
        self.assertEqual((rows(got), coming, [x for x in came if x > "12-09"]), ([("08:00", None), ("15:30", "Taken · 1:05 PM (8:05 AM New York time)")], "12-10 08:00", []))
        self.assertEqual(plain(got["today"][0]["before_said"]), "You logged one at 1:05 PM (8:05 AM New York time).")

    def test_a_watchs_near_one_typed_in(self):
        """A watch's at the moment of one typed in, elsewhere or here, may be that one: it takes no other time."""
        for wall, zone, said in (("2026-12-09T08:05", LONDON, "Taken · 3:05 AM (8:05 AM London time) · 1 tablet"), ("2026-12-09T03:05", NY, None)):
            with self.subTest(zone=zone):
                self.setUp()
                pid = simple(("08:00", "09:00"))
                dose(pid, wall, zone, slot="08:00" if said else None)
                with mock.patch.object(watch_store, "load", lambda db, p: {"med_doses": [["2026-12-09T08:05:00+00:00", "Fictionamide 10 mg tablet", "taken", None, "", "Apple Health"]]}):   # weakened: a watch's file with one dose
                    got, _, _, came = self.seen(pid, "2026-12-09T09:30", NY)
                self.assertEqual((rows(got), came), ([("08:00", said), ("09:00", None)], ["12-09 09:00"] if said else ["12-09 08:00", "12-09 09:00"]))

    def test_one_time_for_two(self):
        """Two ticked off for 8:00 AM in New York are one of the day's two in London: 8:00 PM is still asked for there."""
        pid = simple(("08:00", "20:00"))
        for _ in range(2):
            dose(pid, "2026-12-10T08:00", NY, slot="08:00")
        got, _, coming, _ = self.seen(pid, "2026-12-10T14:00", LONDON)
        self.assertEqual(([r["state"] for r in got["today"]], len(beside(got)), coming), (["taken", None], 1, "12-10 20:00"))

    def test_an_extra_one_counts_for_nothing(self):
        """One on 8:00 AM in London and one long after it, near 8:00 AM in New York: the first has that time, the second none."""
        pid = simple(("08:00",))
        dose(pid, "2026-12-10T08:05", LONDON, slot="08:00")
        dose(pid, "2026-12-10T12:30", LONDON)
        rem.phone_in(NY)
        with now("2026-12-10T09:00"), database() as db:
            ds = phone_meds._Book(db, pid, mode.person_id()).doses[KEY]
        self.assertEqual({d["was"][11:]: d["stands"] for d in ds}, {"08:05": "2026-12-10T08:00", "12:30": None})

    def test_a_weeks_dose_of_the_week_before_last(self):
        """Its own time is out of what's looked at: it doesn't count for the next week's."""
        pid = simple(("23:00",), days=["we"], start="2026-11-04")
        dose(pid, "2026-12-02T23:30", "Pacific/Pago_Pago", slot="23:00")
        got, _, _, _ = self.seen(pid, "2026-12-13T12:00", NY)   # Sunday
        self.assertEqual(got["week_said"], "This week: 0 of 1 scheduled dose taken")

    def test_timed_after_it_was_logged(self):
        """One whose time is later than the moment it was logged, as only a file can say, counts for none."""
        for at, want in (("2026-12-10T07:00", None), ("2026-12-10T08:00", "taken")):
            pid = simple(("08:00",))
            did = dose(pid, "2026-12-10T08:00", NY, slot="08:00")
            with database() as db, dbm.transaction(db):
                db.execute("UPDATE med_doses SET created=? WHERE id=?", (int(made.at(at)), did))
                records.keep_doses(db, pid)
            got, _, _, _ = self.seen(pid, "2026-12-10T08:01", "America/Los_Angeles")
            self.assertEqual(got["today"][0]["state"], want)

    def test_the_phones_own_have_their_times_first(self):
        """8:00 is the phone's own: the two taken elsewhere go to 9:00 and 10:00, neither to the one that's taken."""
        pid = simple(("08:00", "09:00", "10:00"))
        dose(pid, "2026-12-10T08:00", NY, slot="08:00")
        ids = [dose(pid, f"2026-12-10T{hm}", "America/Halifax", slot=hm) for hm in ("09:00", "10:00")]   # 8:00 and 9:00 AM in New York
        got, _, coming, _ = self.seen(pid, "2026-12-10T10:30", NY)
        self.assertEqual(([r["logged_id"] for r in got["today"]][1:], coming), (ids, "12-11 08:00"))

    def test_two_days_from_its_time(self):
        """Half past midnight on Monday in Kiritimati is 11:30 PM on Saturday in Pago Pago, for its Monday's."""
        pid = simple(("00:30",), days=["mo"], start="2026-11-02")
        dose(pid, "2026-12-07T00:30", "Pacific/Kiritimati", slot="00:30")
        got, _, coming, came = self.seen(pid, "2026-12-07T06:00", "Pacific/Pago_Pago")
        self.assertEqual((rows(got), coming, came), ([("00:30", "Taken · Dec 5, 2026, 11:30 PM (12:30 AM Kiritimati time) · 1 tablet")], "12-14 00:30", []))
        self.assertEqual(got["week_said"], "This week: 1 of 1 scheduled dose taken")

    def test_a_label_of_another_clock(self):
        """8:00 PM in Tokyo is never said as if it were tonight's: in the log, and when a line is resumed."""
        pid = simple(("08:00", "20:00"))
        noon = line(pid, KEY, ("12:00",), paused=True)
        dose(pid, "2026-12-10T20:00", TOKYO, slot="20:00")   # 6:00 AM in New York, for 8:00
        got, page, _, _ = self.seen(pid, "2026-12-10T10:00", NY)
        self.assertEqual(plain(page["log"]["rows"][0]["from_said"]), "Scheduled at 8:00 PM Tokyo time")
        path = f"/api/profiles/{pid}/phone/medications/{REF}/schedule"
        with now("2026-12-10T10:00"):
            x = mode.inside("GET", path).json()["lines"][0]
            body = {k: x[k] for k in ("days", "from", "until", "asneeded", "on", "was", "dose") if k in x}
            r = mode.inside("PUT", f"{path}/{x['id']}", {**body, "from": "2026-12-10", "times": [{"at": "20:00", "amount": 1, "unit": "tablet"}]})
            self.assertEqual(r.status_code, 200, r.body)
            r = mode.inside("PATCH", f"{path}/{noon}", {"paused": False})
        self.assertEqual(r.status_code, 200, r.body)
        self.assertIn("You logged a dose at 6:00 AM (8:00 PM Tokyo time) today", plain(r.json()["done_said"]))

    def test_yesterdays_open_row_says_today(self):
        """Yesterday's 8:00 PM, on the medication's page, with a dose of today after it."""
        pid = simple(("08:00", "20:00"))
        dose(pid, "2026-12-10T08:00", NY, slot="08:00")   # 1:00 PM in London
        _, page, _, _ = self.seen(pid, "2026-12-10T13:30", LONDON)
        self.assertEqual({r["at"]: plain(r["before_said"]) for r in page["log"]["yesterday"]["open"]}["20:00"], "You logged one today at 1:00 PM (8:00 AM New York time).")

    def test_two_close_together(self):
        """8:00 and 9:00, both taken before the flight: both count, in their order, and nothing after them is silent."""
        for (tz, day), (wall, zone), coming in (((NY, "2026-12-10"), ("2026-12-11T10:00", TOKYO), "12-12 08:00"), ((TOKYO, "2026-12-11"), ("2026-12-10T21:00", NY), "12-11 08:00")):
            with self.subTest(tz):
                self.setUp()
                pid = simple(("08:00", "09:00"))
                ids = [dose(pid, f"{day}T{hm}", tz, slot=hm) for hm in ("08:00", "09:00")]
                got, _, next_, came = self.seen(pid, wall, zone)
                self.assertEqual(([r["logged_id"] for r in got["today"]], next_, came), (ids, coming, []))

    def test_logged_twice_for_one_time(self):
        """Two logged elsewhere for the same time there count for one here; for a time with two doses, for both."""
        for times in (("08:00",), ("08:00", "08:00")):
            with self.subTest(times):
                self.setUp()
                pid = simple(times)
                for _ in range(3):
                    dose(pid, "2026-12-11T08:00", TOKYO, slot="08:00")
                got, _, coming, _ = self.seen(pid, "2026-12-10T21:00", NY)
                self.assertEqual((sum(bool(r["state"]) for r in got["today"]), len(beside(got)), coming), (len(times), 3 - len(times), "12-11 08:00"))

    def test_the_first_and_the_last_day(self):
        """Taken before the first day here, or after the last: it silences none that's nearer to no dose."""
        pid = simple(("08:00",), start="2026-12-11")
        dose(pid, "2026-12-11T08:00", TOKYO, slot="08:00")
        got, _, coming, _ = self.seen(pid, "2026-12-10T21:00", NY)
        self.assertEqual(coming, "12-11 08:00")
        self.assertIn("6:00 PM", plain(json.dumps(got, ensure_ascii=False)))
        self.setUp()
        pid = simple(("08:00",), start="2026-12-10", until="2026-12-10")
        line(pid, KEY, ["09:30"], [ONE], start="2026-12-14")
        dose(pid, "2026-12-10T08:00", NY, slot="08:00")
        got, _, coming, _ = self.seen(pid, "2026-12-13T07:00", TOKYO)
        self.assertEqual(coming, "12-14 09:30")

    def test_no_reminder_of_a_time_before_the_dose(self):
        """A time that had passed when one was taken elsewhere is brought no more, on landing or later; its row stays open and says why, and
        the times after are brought as ever. One skipped elsewhere takes none away."""
        for times, status, came, open_, coming in ((("08:00", "14:00"), "taken", [], ["08:00"], "11-26 08:00"), (("08:00", "14:00"), "skipped", ["11-25 08:00"], ["08:00"], "11-26 08:00"),
                                                   (("08:00", "13:00", "21:30"), "taken", [], ["08:00", "21:30"], "11-25 21:30")):
            for wall in ("2026-11-25T13:00", "2026-11-25T18:00"):
                with self.subTest(times=times, status=status, wall=wall):
                    self.setUp()
                    pid = simple(times, start="2026-11-01")
                    dose(pid, "2026-11-25T08:00", NY, status, "08:00")   # 1:00 PM in London
                    got, _, next_, due = self.seen(pid, wall, LONDON)
                    self.assertEqual(([r["at"] for r in got["today"] if not r["state"]], next_, [x for x in due if x > "11-25"]), (open_, coming, came))
                    self.assertEqual(plain(got["today"][0]["before_said"]), "You logged one at 1:00 PM (8:00 AM New York time)." if status == "taken" else None)

    def test_taken_very_late_and_then_an_hours_flight(self):
        """As it's meant: 8:00 AM taken at 11:00 PM in New York is 10:00 PM in Chicago, nearer to the next morning's, which is silent and says it;
        the next is 34 hours after the dose."""
        pid = simple(("08:00",))
        dose(pid, "2026-12-10T23:00", NY, "late", "08:00")
        got, _, coming, came = self.seen(pid, "2026-12-11T08:05", "America/Chicago")
        self.assertEqual((rows(got), coming, came), ([("08:00", "Taken late · yesterday 10:00 PM (11:00 PM New York time) · 1 tablet")], "12-12 08:00", []))

    def test_an_open_row_says_the_dose_before_it(self):
        """The reminder names nothing: the row it leads to does, on Today and on yesterday's of its page."""
        pid = simple(("08:00",))
        dose(pid, "2026-12-11T08:00", TOKYO, slot="08:00")
        for wall, want in (("2026-12-10T21:00", None), ("2026-12-11T08:05", "You logged one yesterday at 6:00 PM (8:00 AM Tokyo time).")):
            got, _, _, _ = self.seen(pid, wall, NY)
            self.assertEqual(plain(got["today"][0]["before_said"]), want)
        _, page, _, _ = self.seen(pid, "2026-12-12T07:00", NY)
        self.assertEqual([plain(r["before_said"]) for r in page["log"]["yesterday"]["open"]], ["You logged one on Dec 10, 2026 at 6:00 PM (8:00 AM Tokyo time)."])
        pid = simple(("08:00", "20:00"))
        dose(pid, "2026-12-11T08:00", TOKYO, slot="08:00", status="skipped")
        got, _, _, _ = self.seen(pid, "2026-12-10T19:00", NY)
        self.assertEqual([(r["state"], plain(r["before_said"])) for r in got["today"]], [(None, None), ("skipped", None)])
        dose(pid, "2026-12-11T01:00", TOKYO)   # 11:00 AM: for no time
        rem.phone_in(TOKYO)
        dose(pid, "2026-12-10T20:00", TOKYO, slot="20:00")
        got, _, _, _ = self.seen(pid, "2026-12-11T07:00", NY)
        self.assertEqual([plain(r["before_said"]) for r in got["today"]], [None, None])

    def test_as_needed(self):
        """One logged As needed is for no time of the schedule, wherever it was."""
        pid = simple(("18:00",))
        line(pid, KEY, dose=ONE, on=False)
        dose(pid, "2026-12-11T08:00", TOKYO, need=True)
        got, _, _, came = self.seen(pid, "2026-12-10T19:00", NY)
        self.assertEqual((rows(got), beside(got), came), ([("18:00", None)], ["Taken · 6:00 PM (8:00 AM Tokyo time) · 1 tablet"], ["12-10 18:00"]))

    def test_never_for_two(self):
        """The phone's own have their times first. One logged elsewhere whose nearest is taken is shown beside them, and the time after
        is still open."""
        pid = simple(("08:00", "20:00"))
        dose(pid, "2026-12-11T08:00", TOKYO, slot="08:00")   # 6:00 PM
        for hm in ("08:00", "20:00"):
            dose(pid, f"2026-12-10T{hm}", NY, slot=hm)
        got, page, coming, _ = self.seen(pid, "2026-12-10T21:00", NY)
        self.assertEqual((rows(got), beside(got), coming), ([("08:00", "Taken · 8:00 AM · 1 tablet"), ("20:00", "Taken · 8:00 PM · 1 tablet")], ["Taken · 6:00 PM (8:00 AM Tokyo time) · 1 tablet"], "12-11 08:00"))
        self.assertEqual(len(page["log"]["rows"]), 3)

    def test_a_watchs_of_the_same_dose(self):
        """A watch's of the same moment as one typed in stands for no other time; one of another moment does, as ever."""
        for at, evening in (("2026-12-10T18:02:00-05:00", None), ("2026-12-10T18:40:00-05:00", "Taken · 6:40 PM · from Apple Health")):
            with self.subTest(at):
                self.setUp()
                pid = simple(("08:00", "19:00"))
                dose(pid, "2026-12-11T08:00", TOKYO, slot="08:00")
                with mock.patch.object(watch_store, "load", lambda db, p: {"med_doses": [[at, "Fictionamide 10 mg tablet", "taken", None, "", "Apple Health"]]}):   # weakened: a watch's file with one dose
                    got, page, _, _ = self.seen(pid, "2026-12-10T18:50", NY)
                self.assertEqual(rows(got), [("08:00", None), ("19:00", evening or "Taken · 6:00 PM (8:00 AM Tokyo time) · 1 tablet")])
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
                with mock.patch.object(dbm, "now", lambda: made.at("2026-12-01T08:00", TOKYO)):   # weakened: when the database notes it was set, and logged
                    pid = simple(("08:00",))
                with mock.patch.object(dbm, "now", lambda: made.at("2026-12-11T08:01", TOKYO)):   # weakened: as above
                    dose(pid, "2026-12-11T08:00", TOKYO, slot="08:00")
                with now(wall):
                    x = mode.inside("GET", f"/api/profiles/{pid}/phone/medications/{REF}/schedule").json()["lines"][0]
                    r = mode.inside("PUT", f"/api/profiles/{pid}/phone/medications/{REF}/schedule/{x['id']}",
                                    {**{k: x[k] for k in ("days", "from", "until", "asneeded", "on", "was", "dose") if k in x}, "times": [{"at": "09:30", "amount": 1, "unit": "tablet"}]})
                self.assertEqual(r.status_code, 200, r.body)
                self.assertEqual(r.json()["lines"][0]["from"], first)
                self.assertEqual("It counts from tomorrow" in r.json()["done_said"], wall < first)

    def test_which_dose_a_line_counts_after(self):
        """The days beside today in words, as everywhere on the phone, another by its date; one skipped is never called logged where it's said what was done."""
        pid = simple(("08:00",))
        with made.database() as db, now("2026-12-10T12:00"):
            b = phone_meds._Book(db, pid, mode.person_id())
            c = phone_zones._Change(b, b.meds[0], [])
        c.anothers = lambda d: d["other"]
        there = " (8:00\u00a0AM Tokyo time)"
        for stands, t, other, status, said in (
                ("2026-12-10T08:00", None, False, "taken", "today's dose is already logged"), ("2026-12-09T08:00", None, True, "taken", "yesterday's 8:00 AM dose is already logged"),
                ("2026-12-11T08:00", None, False, "skipped", "tomorrow's dose is already logged"), ("2026-12-08T08:00", None, False, "taken", "the dose of Dec 8, 2026 is already logged"),
                ("2026-12-12T08:00", None, True, "taken", "the 8:00 AM dose of Dec 12, 2026 is already logged"),
                (None, "2026-12-09T18:00", False, "taken", "you logged a dose at 6:00 PM (8:00 AM Tokyo time) yesterday"),
                (None, "2026-12-10T18:00", False, "skipped", "you marked a dose skipped at 6:00 PM (8:00 AM Tokyo time) today"),
                (None, "2026-12-08T18:00", False, "late", "you logged a dose at 6:00 PM (8:00 AM Tokyo time) on Dec 8, 2026")):
            self.assertEqual(plain(c.whose({"stands": stands, "t": t, "there": there, "other": other, "status": status, "by": phone.PERSON})), said)
        for status, did in (("taken", "logged"), ("skipped", "marked skipped")):
            for whose in ({"by": "Grandma", "filed": True}, {"by": phone.PERSON, "filed": True}, {"by": "Grandma"}):   # (a file can give it any name)
                self.assertEqual(plain(c.whose({"stands": None, "t": "2026-12-10T18:00", "there": there, "status": status, **whose})), f"a dose was {did} at 6:00 PM (8:00 AM Tokyo time) today")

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


class Zones(unittest.TestCase):
    def test_the_systems_zones_are_listed_once(self):
        """However many doses are asked about: each look goes through the system's folder of them."""
        self.addCleanup(settings._zones.cache_clear)
        settings._zones.cache_clear()
        real, looks = zoneinfo.available_timezones, []
        with mock.patch.object(zoneinfo, "available_timezones", lambda: looks.append(1) or real()):   # weakened: the real one, counted
            for _ in range(50):
                self.assertEqual(settings.time_zone(TOKYO), TOKYO)
                self.assertRaises(settings.SettingError, settings.time_zone, "Asia/Nowhere")
            self.assertEqual(len(looks), 1)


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


class Bound(unittest.TestCase):
    def test_what_a_file_can_ask_of_it(self):
        """3,000 doses of other clocks on 24 times a day, of one medication and of many: the steps have a bound, the newest dose has its time, and
        the plan of someone with 30 medications comes nowhere near it."""
        zone, today, real, steps = ZoneInfo(NY), datetime.date(2026, 11, 25), phone_zones._nearest, []

        def counted(doses, times, *more):
            steps.append(len(doses) * (len(times) + 1))
            return real(doses, times, *more)
        hours = [f"{h:02}:00" for h in range(24)]
        for meds, hms, zones, whole in ((1, hours, Walk.ZONES[1:], False), (100, hours, Walk.ZONES[1:], False), (30, ("08:00", "13:00", "21:00"), (TOKYO,), True)):
            with self.subTest(meds=meds), mock.patch.object(phone_zones, "_nearest", counted):   # weakened: it only counts, and answers as it does
                steps.clear()
                lines = [{"times": list(hms), "days": made.DAILY, "from": "2026-01-01", "until": None, "amounts": []}]
                typed = [(n % meds, {"t": f"{today - datetime.timedelta(days=1 + n // (meds * len(hms) * len(zones)))}T{hms[n // (meds * len(zones)) % len(hms)]}", "slot": hms[n // (meds * len(zones)) % len(hms)],
                                     "status": "taken", "tz": zones[n // meds % len(zones)], "id": n}) for n in range(810 if whole else 3000)]
                of = [(phone_zones.read([d for m, d in typed if m == k], zone, NY), lines, None) for k in range(meds)]
                phone_zones.stand(of, lambda _, lines, day: med_log.scheduled(lines, day), today, zone)
                self.assertLessEqual(sum(steps), phone_zones.STEPS // (10 if whole else 1))
                doses = [d for ds, *_ in of for d in ds]
                self.assertIsNotNone(max(doses, key=lambda d: d["moment"])["stands"])
                if whole:
                    self.assertTrue(all(d["stands"] for d in doses))

    def test_the_phones_own_before_a_files(self):
        """A week's dose of the phone's own keeps its place in Los Angeles, whatever a file brings of another medication: 450 lines of 24 times a day with 5
        doses, or 3,000 doses dated after it."""
        zone, today = ZoneInfo("America/Los_Angeles"), datetime.date(2026, 12, 9)
        mine = {"t": "2026-12-09T08:05", "slot": "08:00", "status": "taken", "tz": NY, "id": 0, "at": 1796821500}
        ones = [{"times": ["08:00"], "days": ["we"], "from": "2026-01-01", "until": None, "amounts": []}]
        theirs = {"times": [f"{h:02}:00" for h in range(24)], "days": made.DAILY, "from": "2026-01-01", "until": None, "amounts": []}
        for lines, n in ((450, 5), (1, 3000)):
            with self.subTest(lines=lines, doses=n):
                filed = [{"t": f"2026-12-09T{9 + k % 3:02}:{k % 60:02}", "slot": None, "status": "taken", "tz": NY, "id": k + 1, "filed": True} for k in range(n)]
                of = [(phone_zones.read(filed, zone), [theirs] * lines, None), (phone_zones.read([mine], zone), ones, None)]
                phone_zones.stand(of, lambda _, lines, day: med_log.scheduled(lines, day), today, zone)
                self.assertEqual(of[1][0][0]["stands"], "2026-12-09T08:00")


class OneFlight(unittest.TestCase):
    """Every dose taken at its time in one zone, or logged there from the page up to 95 minutes later, then the phone in another, right after
    one: for every two zones and each dose."""
    PLANS = {"daily": (("08:00",), made.DAILY), "two a day": (("08:00", "20:00"), made.DAILY), "three uneven": (("08:00", "13:00", "21:30"), made.DAILY),
             "every other day": (("09:00",), ["mo", "we", "fr", "su"]), "one weekday": (("08:00",), ["we"])}

    def test_what_is_asked_for_next(self):
        """Never sooner after the last dose than half the time to the one before it; a daily one 12 to 36 hours after, and a week's never
        again for that week, nor silent for the next. Each dose taken has a time here."""
        hour, last = 3600, datetime.date(2026, 11, 25)   # (a Wednesday)
        for name, (hms, week) in self.PLANS.items():
            lines = [{"times": list(hms), "days": week, "from": "2026-01-01", "until": None, "amounts": []}]
            for there in Walk.ZONES:
                for here in Walk.ZONES:
                    zone = ZoneInfo(here)
                    for back, late in [(n, m) for n in range(3 if "other" in name else 1) for m in (None, 5, 95)]:
                        for hm in hms:
                            day, doses = last - datetime.timedelta(days=back), []
                            if made.DAILY[day.weekday()] not in week:
                                continue
                            for n in range(9, -1, -1):
                                d = day - datetime.timedelta(days=n)
                                doses += [{"t": f"{d}T{x}", "slot": x, "status": "taken", "tz": there} for x in hms if made.DAILY[d.weekday()] in week and (n or x <= hm)]
                            if late:
                                doses = [{**d, "slot": None, "t": (datetime.datetime.fromisoformat(d["t"]) + datetime.timedelta(minutes=late)).isoformat()[:16]} for d in doses]
                            doses = phone_zones.read(doses, zone, here)
                            if "moment" not in doses[-1]:
                                continue
                            x = doses[-1]["moment"]
                            today = datetime.datetime.fromtimestamp(x, zone).date()
                            phone_zones.stand([(doses, lines, None)], lambda _, lines, day: med_log.scheduled(lines, day), today, zone)
                            times = [(phone_zones._moment(at, zone), at) for n in range(-8, 16) for d in [today + datetime.timedelta(days=n)]
                                     for at in [f"{d}T{y}" for y, _ in med_log.scheduled(lines, d)]]
                            i = next(i for i, (t, at) in enumerate(times) if t > x and at not in {d["stands"] for d in doses})
                            since, way = times[i][0] - x, times[i][0] - times[i - 1][0]
                            with self.subTest(plan=name, there=there, here=here, hm=hm, day=day, late=late):
                                self.assertIsNotNone(doses[-1]["stands"])
                                self.assertGreaterEqual(since, way / 2)
                                if name == "daily":
                                    self.assertTrue(12 * hour <= since <= 36 * hour, since / hour)
                                if name == "one weekday":
                                    self.assertTrue(3.5 * 24 * hour <= since <= 10.5 * 24 * hour, since / hour)


class Walk(Case):
    """Doses and flights in any order: at every step Today, the week and the reminders say the same, and what a flight asks for next is
    neither too soon after the last dose nor too long."""
    ZONES = (NY, TOKYO, LONDON, "America/Los_Angeles", "America/Chicago", "Asia/Kolkata", "Asia/Kathmandu", "Asia/Bangkok", "Australia/Lord_Howe", "Pacific/Kiritimati", "Pacific/Pago_Pago", "UTC")
    PLANS = {"daily": (("08:00",), made.DAILY), "two a day": (("08:00", "20:00"), made.DAILY), "three uneven": (("08:00", "13:00", "21:30"), made.DAILY),
             "every other day": (("09:00",), ["mo", "we", "fr", "su"]), "one weekday": (("08:00",), ["we"]), "two close": (("08:00", "09:00"), made.DAILY),
             "ends": (("08:00",), made.DAILY), "changes": (("08:00",), made.DAILY)}

    def plan(self, name, day0):
        """(the profile, its times over the walk as (day, "HH:MM"))."""
        times, days = self.PLANS[name]
        turn = (day0 + datetime.timedelta(days=5)).isoformat()
        pid = simple(times, "2026-01-01", start="2026-01-01", days=days, until=turn if name in ("ends", "changes") else None)
        if name == "changes":
            line(pid, KEY, ["11:30"], [ONE], start=(day0 + datetime.timedelta(days=6)).isoformat())
        return pid

    def step(self, name, pid, t, zone, ids):
        z = ZoneInfo(zone)
        today = datetime.datetime.fromtimestamp(t, z).date()
        rem.phone_in(zone)
        with mock.patch.object(made.clock, "time", lambda: t):   # weakened: the clock stopped at one moment
            got, told = meds_of(pid), rem.whole()
            with database() as db:
                b = phone_meds._Book(db, pid, mode.person_id())
                m = b.med(REF)
                days = {n: (today + datetime.timedelta(days=n)) for n in range(-8, 9)}
                by_day = {n: phone_meds._scheduled(b, m, d.isoformat()) for n, d in days.items()}
        self.assertEqual([(r["at"], r["state"]) for r in got["today"]], [(r["at"], r["state"]) for r in by_day[0][0]])
        # the reminders are the open rows of these days, but for those that had passed when the last was taken elsewhere
        every = [(phone_reminders._moment(days[n], r["at"], z), r) for n in sorted(days) for r in by_day[n][0]]
        said = {int(datetime.datetime.fromisoformat(r["at"]).timestamp()) for r in told["due"] + told["reminders"] if r["profile"] is not None}
        last = notify._at(days[8], "00:00", z)
        taken = max((d["moment"] for d in b.doses.get(m["key"], []) if d.get("stands")), default=0)
        self.assertEqual({x for x in said if x < last}, {x for x, r in every if not r["state"] and max(taken, t - phone_reminders.DUE_FOR) <= x < last})
        # none counts for two times, and none is gone
        stand = [r["logged_id"] for _, r in every if r["logged_id"]]
        self.assertEqual(len(stand), len(set(stand)))
        shown = {*stand, *(x["id"] for n in days for x in by_day[n][1])}
        typed = {d["id"]: d for d in b.doses.get(m["key"], [])}
        self.assertEqual({i for i in ids if t - typed_at(typed[i], z) < 6 * 86400} - shown, set())
        far = [d for d in typed.values() if "moment" in d and ids.get(d["id"])]
        week = [r for d in range(today.weekday() + 1) for x, r in every if x <= t or r["state"] if r in by_day[-d][0]]
        if week:
            self.assertEqual([int(x) for x in re.search(r"(\d+) of (\d+)", got["week_said"]).groups()], [sum(r["state"] in ("taken", "late") for r in week), len(week)])
        if far:
            self.apart(name, t, z, every, typed, far, said)
        return got

    def apart(self, name, t, z, every, typed, far, said):
        """What a flight has to keep: gap by gap."""
        info = [(f"{datetime.datetime.fromtimestamp(x, z):%d %H:%M}", r["state"] and (typed[r["logged_id"]].get("there") or "here", f"{datetime.datetime.fromtimestamp(typed_at(typed[r['logged_id']], z), z):%d %H:%M}")) for x, r in every if abs(x - t) < 5 * 86400]
        beside_ = [(d["t"], d.get("there")) for d in typed.values() if d["id"] not in {r["logged_id"] for _, r in every}]
        doses, times = sorted(typed_at(d, z) for d in typed.values()), [x for x, _ in every]
        newest = max(far, key=lambda d: d["moment"])
        hour = 3600
        if typed_at(newest, z) == doses[-1]:   # the last dose was logged elsewhere
            ahead = min((x for x, r in every if x > doses[-1] and not r["state"]), default=None)
            if ahead is not None and ahead in times[1:]:
                since, gap = ahead - doses[-1], ahead - times[times.index(ahead) - 1]
                self.assertGreaterEqual(since, gap / 2 - hour, ("too soon", info, beside_))
                if name == "daily":
                    self.assertTrue(11 * hour <= since <= 37 * hour, (since / hour, info, beside_))
                if name == "one weekday":
                    self.assertGreaterEqual(since, 3.5 * 24 * hour - hour, "asked again for the same week")
                    self.assertLessEqual(since, 10.5 * 24 * hour + hour, "silent for the next")
        ways = [b - a for a, b in zip(times, times[1:])]
        for i, (x, r) in enumerate(every):   # none is silent for a dose further than half the way to the time beside it
            d = typed.get(r["logged_id"])
            if d and "moment" in d and 0 < i < len(every) - 1 and x > t - 7 * 24 * hour:
                way, off = x - times[i - 1] if d["moment"] < x else times[i + 1] - x, abs(d["moment"] - x)
                if off > min(abs(d["moment"] - y) for y in times):   # its nearest was another's: no further than another's is
                    way = max(24 * hour, *ways)
                self.assertLessEqual(off, way / 2 + hour, ("silent", f"{datetime.datetime.fromtimestamp(x, z):%d %H:%M}", info, beside_))

    def test_any_walk(self):
        rnd, flown = random.Random(1211), 0
        for start in ("2026-03-04T06:00", "2026-10-28T06:00", "2026-11-28T06:00"):
            for name in self.PLANS:
                for _ in range(3):
                    self.setUp()
                    zone, ids = rnd.choice(self.ZONES), {}
                    day0 = datetime.date.fromisoformat(start[:10])
                    pid = self.plan(name, day0)
                    t = int(datetime.datetime.fromisoformat(start).replace(tzinfo=datetime.timezone.utc).timestamp())
                    for _ in range(26):
                        with self.subTest(start=start, plan=name, zone=zone, t=t):
                            got = self.step(name, pid, t, zone, ids)
                            hm = f"{datetime.datetime.fromtimestamp(t, ZoneInfo(zone)):%H:%M}"
                            for r in [r for r in got["today"] if not r["state"] and r["at"] <= hm]:
                                with mock.patch.object(made.clock, "time", lambda: t):   # weakened: the clock stopped at one moment
                                    page = page_of(pid, REF)["log"]["dose"] if rnd.random() < .5 else None
                                    done = tap(pid, page["id"], seen=page["seen"]) if page else tap(pid, r["id"])   # (now; or at its own time)
                                    if done.status_code == 409:   # one was logged since: the row as it is now, where it's still open
                                        again = next(x for x in done.json()["today"] if x["id"] == r["id"])
                                        if again["state"]:
                                            continue
                                        done = tap(pid, r["id"], seen=again["seen"])
                                    self.assertEqual(done.status_code, 201, done.body)
                                    ids[done.json()["logged_id"]] = done.json()["logged_id"] in [x["logged_id"] for x in done.json()["today"]]   # whether it stood on a time there
                            self.step(name, pid, t, zone, ids)
                        if rnd.random() < .3:
                            zone, flown = rnd.choice(self.ZONES), flown + 1
                        with mock.patch.object(made.clock, "time", lambda: t):   # weakened: the clock stopped at one moment
                            rem.phone_in(zone)
                            next_ = next(int(datetime.datetime.fromisoformat(r["at"]).timestamp()) for r in rem.whole()["reminders"] + [{"at": "2027-01-01T00:00:00Z", "profile": 0}] if r["profile"] is not None)
                        if next_ - t < 2 * 86400 and rnd.random() < .6:   # as it rings, or up to an hour and a half after
                            t = next_ + rnd.randint(0, 90) * 60
                        else:
                            t += rnd.randint(2, 9) * 3600 + rnd.randint(0, 59) * 60
        self.assertGreater(flown, 100)


def typed_at(d, z):
    return d["moment"] if "moment" in d else phone_zones._moment(d["t"], z)


if __name__ == "__main__":
    unittest.main()
