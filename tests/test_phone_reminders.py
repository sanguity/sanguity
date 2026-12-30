#!/usr/bin/env python3
"""The phone app's reminders (server/phone_reminders.py, server/routes_phone_reminders.py), asked as the app asks: the
moments a dose is due over all profiles and what each says, for the phone's own notifications.

A line saved in any zone goes by the phone's own clock, as Today does: every day for 60 days, and with each dose logged at its
reminder. The clocks changing, midnight, what has ended, stopped for a while, is paused or not in the records; two profiles
at one minute; a dose logged ahead and taken back; what has come
and still stands; the 64th and the last; the backup's; a profile or a line that can't be
read; nothing to remind of; that no answer names a medication; and that a server's own notifications go by the same rule.
Fictional data only.

  python3 tests/test_phone_reminders.py
"""
import datetime, json, logging, os, sqlite3, time, unittest
from unittest import mock

import test_phone_mode as mode   # sets phone mode's environment, before the app is imported
import test_phone_meds as made

from server import crypto, db as dbm, med_log, notify, phone, phone_backup, phone_meds, phone_reminders, records   # noqa: E402

inside, database, now, line, dose, bring, listed, med = mode.inside, mode.database, made.now, made.line, made.dose, made.bring, made.listed, made.med
NY, TOKYO, KEY = made.NY, "Asia/Tokyo", "fictionamide"
BEN, MAYA = "Sanguity: a dose is due for Ben", "Sanguity: a dose is due for Maya"
BACKUP, OPEN = "Sanguity: it's time to save a backup", ". Open Sanguity to keep reminders coming."
PATH = "/api/phone/reminders"


def setUpModule():
    made.setUpModule()


def tearDownModule():
    made.tearDownModule()


def phone_in(zone):
    os.environ["TZ"] = zone
    time.tzset()


def whole():
    r = inside("GET", PATH)
    if r.status_code != 200:
        raise AssertionError(r.body)
    return r.json()


def answer(until="9999"):
    """The reminders, those before the end of the day until as the phone's clock has it."""
    got = whole()
    if got["notices"]:
        raise AssertionError(got["notices"])
    return [r for r in got["reminders"] if f"{local(r['at']):%Y-%m-%d}" <= until]


def came_ids(got):
    return [r["id"] for r in got["due"]]


def local(at):
    return datetime.datetime.fromisoformat(at).astimezone()


def doses(until="9999"):
    """The moments of the answer but for the backup's."""
    return [r["at"] for r in answer(until) if not r["said"].startswith(BACKUP)]


def came(day, hm):
    """The first minute the phone's clock says hm on the day or later, looked for minute by minute."""
    want = f"{day} {hm}"
    t = int(datetime.datetime.fromisoformat(f"{day}T{hm}").timestamp()) - 7200
    while f"{datetime.datetime.fromtimestamp(t):%Y-%m-%d %H:%M}" < want:
        t += 60
    return f"{datetime.datetime.fromtimestamp(t, datetime.timezone.utc):%Y-%m-%dT%H:%M:%SZ}"


def someone(name="Ben", *rows):
    pid = made.profile(name)
    bring(pid, listed(*(rows or [med("Fictionamide 10 mg tablet", "2026-01-01", "Take 1 tablet twice daily")])))
    return pid


def saved(wall):
    """A backup saved then, of what's here now."""
    with database() as db, dbm.transaction(db):
        dbm.meta_set(db, phone_backup.SAVED_META, json.dumps({"at": made.at(wall), "revs": phone_backup._revs(db), "held": phone_backup._held(db)}))


class Case(unittest.TestCase):
    def setUp(self):
        was = os.environ.get("TZ")

        def back():
            os.environ.pop("TZ", None)
            if was is not None:
                os.environ["TZ"] = was
            time.tzset()
        self.addCleanup(back)
        phone_in(NY)
        made.settle("")   # as on a phone: its own clock
        with database() as db, dbm.transaction(db):
            db.execute("DELETE FROM profiles")
            db.execute("DELETE FROM meta WHERE k=?", (phone_backup.SAVED_META,))


class When(Case):
    def test_the_next_ones_in_order(self):
        line(someone(), KEY, ["08:00", "20:00"])
        with now("2026-12-11T12:00"):
            got = answer("2026-12-12")
        self.assertEqual([(r["at"], r["said"]) for r in got],
                         [("2026-12-12T01:00:00Z", BEN), ("2026-12-12T13:00:00Z", BEN), ("2026-12-12T15:00:00Z", BACKUP), ("2026-12-13T01:00:00Z", BEN)])
        self.assertEqual({tuple(r) for r in got}, {("id", "at", "said", "profile")})

    def test_a_moment_that_has_come_isnt_there(self):
        line(someone(), KEY, ["08:00"])
        for wall, first in (("2026-12-11T07:59", "2026-12-11T13:00:00Z"), ("2026-12-11T08:00", "2026-12-12T13:00:00Z")):
            with now(wall):
                self.assertEqual(doses()[0], first)

    def test_across_both_changes_of_the_clocks(self):
        """2:30 is skipped on 14 March 2027 and 1:30 comes twice on 1 November 2026: each once, when Today counts it for."""
        for day, times, want in (
                ("2027-03-13", ["02:30", "08:00"], ["2027-03-13T07:30:00Z", "2027-03-13T13:00:00Z", "2027-03-14T07:00:00Z", "2027-03-14T12:00:00Z",
                                                    "2027-03-15T06:30:00Z", "2027-03-15T12:00:00Z"]),
                ("2026-10-31", ["01:30", "08:00"], ["2026-10-31T05:30:00Z", "2026-10-31T12:00:00Z", "2026-11-01T05:30:00Z", "2026-11-01T13:00:00Z",
                                                    "2026-11-02T06:30:00Z", "2026-11-02T13:00:00Z"])):
            with self.subTest(day=day):
                self.setUp()
                pid, wall = someone(), datetime.date.fromisoformat(day) + datetime.timedelta(days=1)
                line(pid, KEY, times, start="2026-01-01")
                with now(day + "T00:10"):
                    self.assertEqual(doses((wall + datetime.timedelta(days=1)).isoformat()), want)
                at = datetime.datetime.fromisoformat(want[2]).timestamp()
                for t, come in ((at, True), (at - 1, False)):   # Today's own: come then, not a second before
                    with mock.patch.object(made.clock, "time", lambda: t), database() as db:   # weakened: the clock stopped at one moment
                        self.assertIs(phone_meds._come(phone_meds._Book(db, pid, mode.person_id()), f"{wall}T{times[0]}"), come)

    def test_between_an_hours_two_times(self):
        line(someone(), KEY, ["01:30"], start="2026-01-01")
        with now("2026-11-01T01:10", fold=1):
            self.assertEqual(doses("2026-11-02"), ["2026-11-02T06:30:00Z"])

    def test_two_times_in_the_skipped_hour_make_one(self):
        """Both at 3:00, when the clocks change; in Beirut that's midnight itself."""
        pid = someone()
        line(pid, KEY, ["02:15", "02:45", "03:00", "03:30"], start="2026-01-01")
        with now("2027-03-14T00:10"):
            self.assertEqual(doses("2027-03-14"), ["2027-03-14T07:00:00Z", "2027-03-14T07:30:00Z"])
        phone_in("Asia/Beirut")
        pid = someone("Maya")
        line(pid, KEY, ["00:00", "00:59", "23:59"], start="2027-03-28", until="2027-03-28")
        with now("2027-03-27T12:00", "Asia/Beirut"):
            self.assertEqual([r["at"] for r in answer() if r["said"].startswith(MAYA)], ["2027-03-27T22:00:00Z", "2027-03-28T20:59:00Z"])

    def test_a_line_of_any_zone_is_at_the_phones_own_time(self):
        """8:00 on Mondays is the phone's 8:00 on its Monday, whatever zone the line was saved with, and moves with the phone."""
        for tz in (NY, TOKYO, "UTC", "", "Mars/Olympus"):
            with self.subTest(tz=tz):
                self.setUp()
                pid = someone()
                rid = line(pid, KEY, ["08:00"], None, ["mo"], tz="")
                with database() as db, dbm.transaction(db):
                    r = {k: v for k, v in made.med_reminders.get(db, pid, rid).items() if k not in ("on", "paused")}
                    made.med_reminders.change(db, pid, rid, made.phone.session(db), {**r, "tz": tz})
                with now("2026-12-11T12:00"):
                    for zone, at in ((NY, "2026-12-14T13:00:00Z"), (TOKYO, "2026-12-13T23:00:00Z"), ("Europe/London", "2026-12-14T08:00:00Z")):
                        phone_in(zone)
                        self.assertEqual(doses("2026-12-20"), [at], zone)

    def test_each_dose_logged_at_its_reminder(self):
        """A dose tapped on Today as its reminder comes takes away that one only, whatever the line's zone and the phone's."""
        for tz, phone_zone in ((NY, "Europe/London"), (NY, TOKYO), (TOKYO, NY), ("UTC", NY), ("", NY)):
            for hm in ("20:00", "08:00", "00:10"):
                with self.subTest(line=tz, phone=phone_zone, hm=hm):
                    self.setUp()
                    phone_in(phone_zone)
                    pid = someone()
                    line(pid, KEY, [hm], tz=tz)
                    t, days = made.at("2026-12-11T12:00", phone_zone), []
                    for _ in range(5):
                        with mock.patch.object(made.clock, "time", lambda: t):   # weakened: the clock stopped at one moment
                            at = datetime.datetime.fromisoformat(doses()[0])
                        t = at.timestamp() - 60   # a minute early, then logged: its own reminder goes, the next day's stays
                        with mock.patch.object(made.clock, "time", lambda: t):   # weakened: the clock stopped at one moment
                            self.assertEqual(datetime.datetime.fromisoformat(doses()[0]), at)
                            row, = made.meds_of(pid)["today"]
                            self.assertEqual(inside("POST", f"/api/profiles/{pid}/phone/doses", {"dose": row["id"], "state": "taken"}).status_code, 201)
                            self.assertEqual(local(doses()[0]).date(), at.astimezone().date() + datetime.timedelta(days=1))
                        days.append(at.astimezone())
                    self.assertEqual([f"{d:%H:%M}" for d in days], [hm] * 5)
                    self.assertEqual([(d.date() - days[0].date()).days for d in days], [0, 1, 2, 3, 4])

    def test_the_same_as_today_for_60_days(self):
        """Over a change of the clocks, lines of any zone: each time Today lists, on the day it lists it, and no other."""
        for zone, start in ((NY, "2027-02-20T12:34"), ("Europe/London", "2026-10-01T09:09"), ("Asia/Beirut", "2027-02-20T12:34")):
            with self.subTest(zone=zone):
                self.setUp()
                phone_in(zone)
                first = datetime.date.fromisoformat(start[:10])
                day = [(first + datetime.timedelta(days=n)).isoformat() for n in range(60)]
                pid = someone("Ben", *[med(n + " 5 mg", "2026-01-01") for n in ("Tokol", "Yorkol", "Utcol", "Nightol")],
                              med("Gapol 5 mg", "2026-01-01", end=day[9]), med("Gapol 5 mg", day[20]), med("Aheadol 5 mg", day[30]))
                for key, times, more in (("tokol", ["03:05", "21:05"], {"days": ["mo", "sa"], "tz": TOKYO}), ("yorkol", ["00:00", "23:59"], {"tz": NY}),
                                         ("yorkol", ["13:13"], {"tz": TOKYO, "until": day[40]}), ("utcol", ["07:10"], {"days": ["tu"], "tz": "UTC"}),
                                         ("nightol", ["00:30", "01:30", "02:00", "02:30", "03:00"], {"tz": ""}), ("gapol", ["07:40"], {"tz": TOKYO}),
                                         ("aheadol", ["07:30"], {"tz": NY})):
                    line(pid, key, times, **{"start": "2026-01-01", **more})
                want = set()
                for d in day:
                    with now(d + "T12:00", zone):
                        want |= {came(d, r["at"]) for r in made.meds_of(pid)["today"]}
                with now(start, zone), mock.patch.object(phone_reminders, "MOST", 10 ** 6):   # weakened: only how many are listed, so that 60 days are; the rule for each stays
                    got = set(doses(day[-1]))
                self.assertGreater(len(got), 450)
                self.assertEqual(got, {w for w in want if w > f"{datetime.datetime.fromtimestamp(made.at(start, zone), datetime.timezone.utc):%Y-%m-%dT%H:%M:%SZ}"})

    def test_midnight_and_a_minute_before(self):
        line(someone(), KEY, ["00:00", "23:59"], start="2026-12-12", until="2026-12-13")
        with now("2026-12-11T23:59"):
            self.assertEqual(doses(), ["2026-12-12T05:00:00Z", "2026-12-13T04:59:00Z", "2026-12-13T05:00:00Z", "2026-12-14T04:59:00Z"])
            self.assertEqual(doses("2026-12-12"), ["2026-12-12T05:00:00Z", "2026-12-13T04:59:00Z"])

    def test_how_far_ahead(self):
        """Until there are 64, or for 400 days: the last says to open Sanguity whenever more are due after it."""
        for days, more, n, last, goes_on in (
                (made.DAILY, {}, 64, "2027-02-13T13:00:00Z", True), (["mo"], {}, 57, "2028-01-10T13:00:00Z", True),   # (400 days on is 15 January 2028)
                (["mo"], {"until": "2028-01-10"}, 57, "2028-01-10T13:00:00Z", False), (["mo"], {"until": "2028-01-17"}, 57, "2028-01-10T13:00:00Z", True),
                (made.DAILY, {"until": "2027-02-13"}, 64, "2027-02-13T13:00:00Z", False),
                (["mo"], {"start": "2027-03-11", "until": "2027-03-16"}, 1, "2027-03-15T12:00:00Z", False)):
            with self.subTest(days=days, more=more):
                self.setUp()
                pid = someone()
                line(pid, KEY, ["08:00"], None, days, **more)
                saved("2026-12-11T11:00")
                with now("2026-12-11T12:00"):
                    got = answer()
                self.assertEqual((len(got), got[-1]["at"]), (n, last))
                self.assertEqual([r["said"] for r in got], [BEN] * (n - 1) + [BEN + OPEN * goes_on])

    def test_one_that_starts_after_the_last(self):
        """Another line's first dose, 500 days on: the last reminder before it says to open Sanguity."""
        pid = someone()
        line(pid, KEY, ["08:00"], until="2026-12-12")
        line(pid, KEY, ["08:00"], start="2028-05-01", days=["tu"])
        saved("2026-12-11T11:00")
        with now("2026-12-11T12:00"):
            self.assertEqual([r["said"] for r in answer()], [BEN + OPEN])


class Which(Case):
    def test_a_course_that_was_over_and_a_stop_ahead(self):
        """A second source's file, once a line is set: a course of another strength over before the line begins ends no reminder; one
        its record says was stopped already, its end still ahead, ends it at once, not on that day. Today and the medication's
        page say the same."""
        course = lambda status, **d: med("Fictionamide 40 mg tablet", "2026-11-01", "40 mg daily", status, **d)   # noqa: E731
        for name, comes, on in (("a finished course", course("Completed", end="2026-11-08"), True), ("one stopped early", course("Stopped", end="2026-11-08"), True),
                                ("a stop still ahead", course("Stopped", end="2026-12-20"), False), ("stopped, and not when", course("Stopped"), False)):
            with self.subTest(name), now("2026-12-11T12:00"):
                pid = someone("Ben", med("Fictionamide 5 mg tablet", "2026-01-01", "5 mg daily"))
                key = phone_meds.ref(KEY)
                r = inside("POST", f"/api/profiles/{pid}/phone/medications/{key}/schedule",
                           {"times": [{"at": "20:00", "amount": None, "unit": ""}], "days": made.DAILY, "from": "2026-12-11", "on": True})
                self.assertEqual((r.status_code, len(doses("2026-12-13"))), (201, 3), r.body)
                bring(pid, listed(comes), "fhir")
                got, page = made.meds_of(pid), made.page_of(pid, key)
                self.assertEqual((len(doses("2026-12-13")), len(got["today"]), page["schedule"][0]["state"]), (3, 1, "remind") if on else (0, 0, "ended"))
                self.assertTrue(page["current"])
            with database() as db, dbm.transaction(db):
                db.execute("DELETE FROM profiles")

    def test_only_what_would_be_notified(self):
        """Ended, not started, between two times it was taken, paused, Remind me off, As needed, gone from the records."""
        pid = someone("Ben", med("Endol 5 mg", "2026-01-01", end="2026-12-13"), med("Aheadine 1 mg", "2026-12-14"),
                      med("Gapidine 5 mg", "2026-01-01", end="2026-12-12"), med("Gapidine 5 mg", "2026-12-15"),
                      *[med(n + " 5 mg", "2026-01-01") for n in ("Pausatine", "Offine", "Needalin", "Gonine")])
        for key, hm, more in (("endol", "01:00", {}), ("aheadine", "02:00", {}), ("gapidine", "03:00", {}), ("pausatine", "04:00", {"paused": True}),
                              ("offine", "05:00", {"on": False}), ("gonine", "07:00", {})):
            with database() as db, dbm.transaction(db):   # (a schedule set while the records still listed it)
                r = made.med_reminders.line([hm], None, made.DAILY, "2026-12-01", None)
                s = made.phone.session(db)
                rid = made.med_reminders.add(db, pid, s, {"med": key if key != "gonine" else "no such one", "name": key, **r, "tz": NY}, more.get("on", True))
                if more.get("paused"):
                    made.med_reminders.change(db, pid, rid, s, paused=True)
        line(pid, "needalin", dose=made.ONE)
        with now("2026-12-11T12:00"):
            got = doses("2026-12-16")
        by = {h: [a[8:10] for a in got if a[11:13] == h] for h in sorted({a[11:13] for a in got})}
        self.assertEqual(by, {"06": ["12", "13"], "07": ["14", "15", "16"], "08": ["12", "15", "16"]})

    def test_what_a_server_would_send(self):
        """The rule is notify's own: run through a week minute by minute, it makes a notification at these moments."""
        pid = someone("Ben", med("Fictionamide 10 mg", "2026-01-01"), med("Gapidine 5 mg", "2026-01-01", end="2026-12-12"), med("Gapidine 5 mg", "2026-12-15"),
                      med("Onholdol 5 mg", "2026-01-01"), med("Pressedol 5 mg", "2026-01-01"), med("Strengthol 10 mg", "2026-01-01"),
                      med("Strengthol 20 mg", "2026-03-01"))
        line(pid, KEY, ["08:00", "20:00"], days=["fr", "sa", "mo"])
        line(pid, KEY, ["18:00"])
        line(pid, "gapidine", ["09:30"], until="2026-12-16")
        line(pid, "onholdol", ["13:10"])
        line(pid, "pressedol", ["11:20", "14:20"])
        line(pid, "strengthol", ["15:30"])
        bring(pid, listed(med("Strengthol 20 mg", "2026-03-01", end="2026-12-14")))
        with now("2026-12-11T12:00"):
            with database() as db, mock.patch.object(dbm, "now", lambda: int(made.at("2026-12-11T12:00"))):   # weakened: the clock alone; on hold, and Stopped taking pressed, today
                s = made.phone.session(db)
                was = made.medications.record_listed(db, pid, "onholdol")
                made.medications.set_change(db, pid, s, "onholdol", was, fields=made.medications.check({"name": "Onholdol", "status": "On hold", "stop": "2026-12-11"}, False))
                made.medications.mark_stopped(db, pid, s, "pressedol", "2026-12-11", "", False)
            want = doses("2026-12-17")
        self.assertFalse([x for x in want if x[11:16] in ("18:10", "19:20", "16:20")], "on hold, or stopped earlier that day")
        self.assertEqual([x[8:10] for x in want if x[11:16] == "20:30"], ["11", "12", "13", "14"], "until the strength it was set with stopped")
        with database() as db:
            with dbm.transaction(db):
                db.execute("INSERT INTO notify_optins(user_id, profile_id, kind, created) VALUES(?, ?, 'doses', 0)", (mode.person_id(), pid))
            with mock.patch.object(notify, "configured", lambda: True):   # weakened: a phone has no notification server; only which doses are due is asked
                t, end = int(made.at("2026-12-11T12:05")), made.at("2026-12-18T00:04")
                while t < end:
                    notify.due_doses(db, now=t)
                    t += 600
            sent = sorted(int(r[0].split(":")[2]) for r in db.execute("SELECT key FROM notify_sent WHERE profile_id=?", (pid,)))
        self.assertEqual([f"{datetime.datetime.fromtimestamp(s, datetime.timezone.utc):%Y-%m-%dT%H:%M:%SZ}" for s in sent], want)

    def test_only_the_app_itself_is_answered(self):
        self.assertEqual(mode.client.get(PATH, headers=mode.H).status_code, 404)

    def test_nothing_to_remind_of(self):
        self.assertEqual(answer(), [])   # no profile
        pid = made.profile()
        self.assertEqual(answer(), [])   # one with no records
        bring(pid, listed(med("Fictionamide 10 mg", "2026-01-01")))
        line(pid, KEY, ["08:00"], on=False)
        saved("2026-12-11T11:00")
        with now("2026-12-11T12:00"), mock.patch.object(records, "served", side_effect=AssertionError("its records were put together")):   # weakened: never called is what is asked
            self.assertEqual(answer(), [])

    def test_a_profile_whose_membership_is_lost(self):   # a phone has one person, and each profile is theirs
        pid = someone()
        line(pid, KEY, ["08:00"])
        with database() as db, dbm.transaction(db):
            db.execute("DELETE FROM memberships WHERE profile_id=?", (pid,))
        with now("2026-12-11T12:00"):
            self.assertGreater(len(doses()), 0)


class Logged(Case):
    def test_logged_ahead_and_taken_back(self):
        pid = someone()
        line(pid, KEY, ["20:00"])
        with now("2026-12-11T19:00"):
            row, = made.meds_of(pid)["today"]
            for state in ("taken", "skipped"):
                did = inside("POST", f"/api/profiles/{pid}/phone/doses", {"dose": row["id"], "state": state}).json()["logged_id"]
                self.assertEqual(doses("2026-12-12"), ["2026-12-13T01:00:00Z"], state)
                inside("DELETE", f"/api/profiles/{pid}/phone/doses/{did}")
                self.assertEqual(doses("2026-12-12"), ["2026-12-12T01:00:00Z", "2026-12-13T01:00:00Z"])

    def test_every_dose_of_the_moment(self):
        """Two at one time, one of another medication then: left out once all three are logged."""
        pid = someone("Ben", med("Fictionamide 10 mg", "2026-01-01"), med("Calmora 5 mg", "2026-01-01"))
        line(pid, KEY, ["20:00", "20:00"])
        line(pid, "calmora", ["20:00"])
        with now("2026-12-11T19:00"):
            for key, n in ((KEY, 1), ("calmora", 1), (KEY, 0)):
                self.assertEqual(len(doses("2026-12-11")), 1)
                dose(pid, key, "2026-12-11T19:00", slot="20:00")
            self.assertEqual(doses("2026-12-11"), [])

    def test_one_logged_with_no_time_named_is_the_one_today_says(self):
        pid = someone()
        line(pid, KEY, ["00:20", "20:00"])
        dose(pid, KEY, "2026-12-11T23:55")   # the 00:20's of the day after, a little ahead
        with now("2026-12-11T23:56"):
            self.assertEqual(doses("2026-12-12"), ["2026-12-13T01:00:00Z"])

    def test_two_profiles_at_one_minute(self):
        ben, maya = someone("Ben"), someone("Maya")
        for pid in (ben, maya):
            line(pid, KEY, ["20:00"])
        with now("2026-12-11T19:00"):
            got = answer("2026-12-11")
            self.assertEqual(({r["at"] for r in got}, {r["said"] for r in got}), ({"2026-12-12T01:00:00Z"}, {BEN, MAYA}))
            self.assertEqual([r["id"] for r in got], sorted({r["id"] for r in got}))
            self.assertEqual({r["said"]: r["profile"] for r in got}, {BEN: ben, MAYA: maya})   # whose Today a tap opens
            dose(ben, KEY, "2026-12-11T19:00", slot="20:00")
            self.assertEqual([r["said"] for r in answer("2026-12-11")], [MAYA])


class Said(Case):
    def test_the_64th(self):
        line(someone(), KEY, ["08:00", "20:00"], until="2027-01-12")
        saved("2026-12-11T11:00")
        with now("2026-12-11T12:00"):   # the evening of the 11th, then two a day for 32 days: 65
            got = answer()
            self.assertEqual((len(got), {r["said"] for r in got[:63]}, got[63]["said"], got[63]["at"]), (64, {BEN}, BEN + OPEN, "2027-01-12T13:00:00Z"))
        with now("2026-12-11T20:30"):   # 64 left: they're all there
            self.assertEqual([r["said"] for r in answer()], [BEN] * 64)

    def test_an_id(self):
        """The same for the same reminder as time goes by, never twice, and nothing in it to read."""
        pid = someone()
        line(pid, KEY, [f"{h:02d}:00" for h in range(24)])
        with now("2026-12-11T12:00"):
            first = {(r["at"], r["said"]): r["id"] for r in answer()}
        with now("2026-12-11T18:30"):
            later = {(r["at"], r["said"]): r["id"] for r in answer()}
        both = first.keys() & later.keys()
        self.assertGreater(len(both), 50)
        self.assertEqual([first[a] for a in both], [later[a] for a in both])
        self.assertEqual(len(set(first.values())), 64)
        for i in first.values():
            self.assertRegex(i, r"^[0-9a-f]{16}$")

    def test_no_medication_is_named(self):
        pid = someone()
        line(pid, KEY, ["08:00"], [{"amount": 2, "unit": "tablets"}])
        with now("2026-12-11T12:00"):
            said = json.dumps(answer())
        self.assertNotRegex(said.lower(), "fictionamide|tablet|10 mg|" + phone_meds.ref(KEY))
        self.assertIn(BEN, said)


class Due(Case):
    """What has come and still stands, by the ids they had while they were ahead."""
    def told(self, wall, **k):
        with now(wall, **k):
            return whole()

    def ids(self, wall):
        """{(the phone's month, day and time, profile): id} of those still to come then."""
        return {(f"{local(r['at']):%m-%d %H:%M}", r["profile"]): r["id"] for r in self.told(wall)["reminders"]}

    def due(self, wall, **k):
        got = self.told(wall, **k)
        self.assertEqual(got["unsure"], [])
        self.assertFalse(set(came_ids(got)) & {r["id"] for r in got["reminders"]})
        return came_ids(got)

    def test_from_its_moment_for_12_hours(self):
        pid = someone()
        line(pid, KEY, ["08:00"])
        saved("2026-12-11T06:00")
        it = self.ids("2026-12-11T07:00")["12-11 08:00", pid]
        for wall, there in (("2026-12-11T07:59", False), ("2026-12-11T08:00", True), ("2026-12-11T20:00", True), ("2026-12-11T20:01", False)):
            self.assertEqual(self.due(wall), [it] * there, wall)

    def test_over_midnight_and_both_changes_of_the_clocks(self):
        for day, hm, wall in (("2026-12-11", "23:30", "2026-12-12T00:30"), ("2027-03-13", "20:30", "2027-03-14T09:29"),
                              ("2027-03-14", "02:30", "2027-03-14T03:01"), ("2026-11-01", "01:30", "2026-11-01T12:30")):
            with self.subTest(day=day, hm=hm):
                self.setUp()
                pid = someone()
                line(pid, KEY, [hm], start="2026-01-01")
                saved(day + "T00:05")
                (at, _), it = next(iter(self.ids(day + "T00:10").items()))
                self.assertEqual(at[:5], day[5:])
                self.assertEqual(self.due(wall), [it])

    def test_logged_after_its_moment_and_taken_back(self):
        pid = someone()
        line(pid, KEY, ["08:00", "11:00"])
        saved("2026-12-11T06:00")
        ids = self.ids("2026-12-11T07:00")
        it, later = ids["12-11 08:00", pid], ids["12-11 11:00", pid]
        for state in ("taken", "skipped"):
            with now("2026-12-11T11:05"):
                row = made.meds_of(pid)["today"][0]
                did = inside("POST", f"/api/profiles/{pid}/phone/doses", {"dose": row["id"], "state": state}).json()["logged_id"]
                self.assertEqual(came_ids(whole()), [later], state)
                inside("DELETE", f"/api/profiles/{pid}/phone/doses/{did}")
                self.assertEqual(came_ids(whole()), [it, later])

    def test_two_doses_at_one_moment(self):
        """It stands until both are logged."""
        pid = someone("Ben", med("Fictionamide 10 mg", "2026-01-01"), med("Calmora 5 mg", "2026-01-01"))
        for key in (KEY, "calmora"):
            line(pid, key, ["08:00"])
        saved("2026-12-11T06:00")
        it = self.ids("2026-12-11T07:00")["12-11 08:00", pid]
        dose(pid, KEY, "2026-12-11T08:02", slot="08:00")
        self.assertEqual(self.due("2026-12-11T08:05"), [it])
        dose(pid, "calmora", "2026-12-11T08:03", slot="08:00")
        self.assertEqual(self.due("2026-12-11T08:05"), [])

    def test_only_its_own_line_and_person_count(self):
        """Another line changed or paused, another person's dose logged, another person gone: it stands. Its own line paused: not."""
        ben, maya = someone("Ben", med("Fictionamide 10 mg", "2026-01-01"), med("Calmora 5 mg", "2026-01-01")), someone("Maya")
        own, other, hers = line(ben, KEY, ["08:00"]), line(ben, "calmora", ["09:00"]), line(maya, KEY, ["08:00"])
        saved("2026-12-11T06:00")
        ids = self.ids("2026-12-11T07:00")
        bens, mayas = ids["12-11 08:00", ben], ids["12-11 08:00", maya]
        self.assertEqual(sorted(self.due("2026-12-11T08:05")), sorted([bens, mayas]))

        def pause(pid, rid):
            with database() as db, dbm.transaction(db):
                made.med_reminders.change(db, pid, rid, made.phone.session(db), paused=True)
        pause(ben, other)
        dose(maya, KEY, "2026-12-11T08:01", slot="08:00")
        self.assertEqual(self.due("2026-12-11T08:05"), [bens])
        with database() as db, dbm.transaction(db):
            db.execute("DELETE FROM profiles WHERE id=?", (maya,))
        self.assertEqual(self.due("2026-12-11T08:05"), [bens])
        pause(ben, own)
        self.assertEqual(self.due("2026-12-11T08:05"), [])
        self.assertTrue(hers)

    def test_the_backups(self):
        """While the app still asks for one; not once it's saved, nor where there's nothing to ask for."""
        someone()
        it = self.ids("2026-12-11T09:00")["12-11 10:00", None]
        for wall, there in (("2026-12-11T09:59", False), ("2026-12-11T10:00", True), ("2026-12-11T22:00", True), ("2026-12-11T22:01", False)):
            self.assertEqual(self.due(wall), [it] * there, wall)
        saved("2026-12-11T10:05")
        self.assertEqual(self.due("2026-12-11T10:10"), [])

    def test_each_says_what_it_said_while_it_was_ahead(self):
        """In order of time: the phone may have to show one that it never had."""
        ben, maya = someone("Ben"), someone("Maya")
        line(maya, KEY, ["09:00"])
        line(ben, KEY, ["08:00", "10:30"])
        ahead = [r for r in self.told("2026-12-11T07:00")["reminders"] if f"{local(r['at']):%m-%d}" == "12-11"]
        self.assertEqual([(r["at"], r["said"], r["profile"]) for r in ahead],
                         [("2026-12-11T13:00:00Z", BEN, ben), ("2026-12-11T14:00:00Z", MAYA, maya), ("2026-12-11T15:00:00Z", BACKUP, None),
                          ("2026-12-11T15:30:00Z", BEN, ben)])
        self.assertEqual(self.told("2026-12-11T11:00")["due"], ahead)

    def abroad(self, wall, zone):
        """The answer once the phone's clock says so in another zone."""
        phone_in(zone)
        with now(wall, zone):
            got = whole()
        self.assertEqual((got["notices"], got["unsure"]), ([], []))
        return got

    def test_a_flight_east(self):
        """From New York at 22:00 to London at 10:00: the 8:00 is over there and was never reminded of, so it's told whole."""
        pid = someone()
        line(pid, KEY, ["08:00"])
        saved("2026-12-11T06:00")
        dose(pid, KEY, "2026-12-11T08:02", slot="08:00")
        had = self.ids("2026-12-11T22:00")["12-12 08:00", pid]
        got = self.abroad("2026-12-12T10:00", "Europe/London")
        self.assertEqual([(r["at"], r["said"], r["profile"]) for r in got["due"]], [("2026-12-12T08:00:00Z", BEN, pid)])
        self.assertNotIn(had, came_ids(got) + [r["id"] for r in got["reminders"]])
        self.assertEqual(next(r["at"] for r in got["reminders"] if r["profile"]), "2026-12-13T08:00:00Z")
        dose(pid, KEY, "2026-12-12T05:02", slot="08:00")   # 10:02 in London
        self.assertEqual(self.abroad("2026-12-12T10:05", "Europe/London")["due"], [])

    def test_a_flight_west(self):
        """From London at 22:00 to New York at 17:00 of the same day: its 8:00 has come again there. Not where it was logged."""
        for done in (False, True):
            with self.subTest(logged=done):
                self.setUp()
                pid = someone()
                line(pid, KEY, ["08:00", "21:00"])
                saved("2026-12-11T01:00")
                if done:
                    with database() as db, dbm.transaction(db):   # as the app logs it, with its zone
                        med_log.add(db, pid, phone.session(db), {**med_log.check(db, pid, KEY, "2026-12-11T08:02", "taken", None, "08:00"), "tz": "Europe/London"})
                there = self.abroad("2026-12-11T10:00", "Europe/London")
                self.assertEqual([r["at"] for r in there["due"]], ["2026-12-11T08:00:00Z"] * (not done))
                got = self.abroad("2026-12-11T17:00", NY)
                self.assertEqual([(r["at"], r["said"], r["profile"]) for r in got["due"]], [("2026-12-11T13:00:00Z", BEN, pid)] * (not done))
                self.assertEqual(got["reminders"][0]["at"], "2026-12-12T02:00:00Z")   # 21:00, once more

    def test_what_cant_be_worked_out(self):
        """A line, or all of a profile: its number is in unsure, as nobody can say which of its reminders still stand. The others' are told."""
        for spoil in (Broken.unreadable, None):
            with self.subTest(all=spoil is None):
                self.setUp()
                ben, maya = someone("Ben"), someone("Maya")
                line(ben, KEY, ["08:00"])
                bad = line(maya, KEY, ["08:00"])
                saved("2026-12-11T06:00")
                it = self.ids("2026-12-11T07:00")["12-11 08:00", ben]
                if spoil:
                    spoil(self, bad)
                else:
                    with database() as db, dbm.transaction(db):
                        db.execute("UPDATE events SET body=X'00' WHERE profile_id=?", (maya,))
                        records._bump(db, maya)
                with self.assertLogs("sanguity.phone_reminders", logging.ERROR):
                    got = self.told("2026-12-11T08:05")
                self.assertEqual((came_ids(got), got["unsure"], len(got["notices"])), ([it], [maya], 1))


class Backup(Case):
    def backups(self):
        return [r["at"] for r in answer() if r["said"].startswith(BACKUP)]

    def test_none_ever_saved(self):
        someone()
        for wall, at in (("2026-12-11T09:59", "2026-12-11T15:00:00Z"), ("2026-12-11T10:00", "2026-12-12T15:00:00Z")):
            with now(wall):
                self.assertEqual(self.backups(), [at])
                self.assertTrue(inside("GET", "/api/phone/backup").json()["ask"])

    def test_the_day_its_asked_for_again(self):
        pid = someone()
        saved("2026-12-11T09:00")
        with now("2026-12-12T12:00"):
            self.assertEqual(self.backups(), [])   # nothing new
            line(pid, KEY, ["08:00"], on=False)
            self.assertEqual(self.backups(), ["2027-01-10T15:00:00Z"])   # asked for from 9:00 that day
        with now("2027-01-10T09:30"):
            self.assertEqual(self.backups(), ["2027-01-10T15:00:00Z"])
        with now("2027-01-10T10:30"):   # not saved: the day after
            self.assertEqual(self.backups(), ["2027-01-11T15:00:00Z"])

    def test_never_before_the_app_asks(self):
        for wall, day in (("18:00", 11), ("10:01", 11), ("10:00", 10)):
            with self.subTest(saved=wall):
                self.setUp()
                pid = someone()
                saved(f"2026-12-11T{wall}")
                line(pid, KEY, ["08:00"], on=False)
                for asked in ("2026-12-11T19:00", "2027-01-10T09:59"):
                    with now(asked):
                        self.assertFalse(inside("GET", "/api/phone/backup").json()["ask"])
                        self.assertEqual(self.backups(), [f"2027-01-{day}T15:00:00Z"])
                with now(f"2027-01-{day}T10:00"):
                    self.assertTrue(inside("GET", "/api/phone/backup").json()["ask"])

    def test_as_the_last(self):
        """In the last place with doses due after it: its own words, then the same."""
        line(someone(), KEY, ["08:00"], start="2028-05-01")
        with now("2026-12-11T12:00"):
            self.assertEqual([(r["said"], r["profile"]) for r in answer()], [(BACKUP + OPEN, None)])

    def test_it_counts_among_the_64(self):
        line(someone(), KEY, ["08:00", "20:00"], until="2027-01-11")   # 63 doses and the backup's
        with now("2026-12-11T12:00"):
            got = answer()
            self.assertEqual((len(got), [r["said"] for r in got].count(BACKUP), got[63]["said"]), (64, 1, BEN))
        with now("2026-12-11T07:00"):   # 64 and the backup's
            got = answer()
            self.assertEqual((len(got), [r["said"] for r in got].count(BACKUP), got[63]["said"]), (64, 1, BEN + OPEN))


class Broken(Case):
    """What can't be read costs only itself, and is said."""
    NOTICE = "Some of Maya's reminders won't come. Look at the schedule of each of Maya's medications."

    def body(self, rid, **changed):
        with database() as db, dbm.transaction(db):
            was = json.loads(crypto.dec(db.execute("SELECT body FROM med_reminders WHERE id=?", (rid,)).fetchone()[0]))
            db.execute("UPDATE med_reminders SET body=? WHERE id=?", (made.med_reminders._enc({**was, **changed}), rid))
            records._bump(db, db.execute("SELECT profile_id FROM med_reminders WHERE id=?", (rid,)).fetchone()[0])

    def unreadable(self, rid):
        with database() as db, dbm.transaction(db):
            body = db.execute("SELECT body FROM med_reminders WHERE id=?", (rid,)).fetchone()[0]
            db.execute("UPDATE med_reminders SET body=? WHERE id=?", (body[:20] + body[20:].swapcase(), rid))
            records._bump(db, db.execute("SELECT profile_id FROM med_reminders WHERE id=?", (rid,)).fetchone()[0])

    def two(self):
        ben, maya = someone("Ben"), someone("Maya")
        line(ben, KEY, ["08:00"])
        return maya, line(maya, KEY, ["09:00"]), line(maya, KEY, ["20:00"])

    def asked(self):
        with now("2026-12-11T12:00"), self.assertLogs("sanguity.phone_reminders", logging.ERROR) as log:
            got = whole()
        return got["notices"], {(r["said"], f"{local(r['at']):%H:%M}") for r in got["reminders"][:20] if not r["said"].startswith(BACKUP)}, log.output

    def test_a_line(self):
        for name, spoil in [("not to be decrypted", self.unreadable)] + [
                (str(c), lambda rid, c=c: self.body(rid, **c)) for c in (
                    {"times": ["8:00"]}, {"times": ["25:00"]}, {"times": ["09:00", None]}, {"times": []}, {"times": None}, {"times": "09:00"}, {"days": ["xx"]}, {"days": 5},
                    {"from": None}, {"from": "soon"}, {"from": 5}, {"until": 5}, {"until": "x"}, {"from": "9999-99-99"}, {"until": "2020-99-99"}, {"from": "2026-02-30"}, {"med": None}, {"med": ["a"]}, {"amounts": ["2"]}, {"amounts": [{"amount": "2"}]})]:
            with self.subTest(name):
                self.setUp()
                maya, bad, _ = self.two()
                spoil(bad)
                notices, got, log = self.asked()
                self.assertEqual((notices, got), ([self.NOTICE], {(BEN, "08:00"), (MAYA, "20:00")}))
                self.assertEqual(len(log), 1)
                self.assertRegex(log[0], rf"^ERROR:sanguity.phone_reminders:a reminder of profile {maya} couldn't be worked out: \w+$")

    def test_a_line_that_reminds_of_nothing(self):
        """One with Remind me off that can't be read says nothing, and the others are there."""
        for spoil in (self.unreadable, lambda rid: self.body(rid, times=["8:00"])):
            self.setUp()
            maya, _, _ = self.two()
            spoil(line(maya, KEY, ["10:00"], on=False))
            dose(maya, KEY, "2026-12-11T11:00", slot="20:00") if spoil != self.unreadable else None
            with now("2026-12-11T12:00"):
                got = whole()
            self.assertEqual(got["notices"], [])
            self.assertEqual({f"{local(r['at']):%H:%M}" for r in got["reminders"] if r["said"].startswith(MAYA)}, {"09:00", "20:00"})

    def test_a_profile(self):
        maya, _, _ = self.two()
        with database() as db, dbm.transaction(db):
            db.execute("UPDATE events SET body=X'00' WHERE profile_id=?", (maya,))
            records._bump(db, maya)
        notices, got, log = self.asked()
        self.assertEqual((notices, got), ([self.NOTICE], {(BEN, "08:00")}))
        self.assertRegex(log[0], rf"^ERROR:sanguity.phone_reminders:the reminders of profile {maya} couldn't be worked out: \w+$")

    def test_the_databases_own_trouble_is_no_profiles(self):
        """The database busy, damaged or out of reach fails the answer, met at a line or at the records, so the app keeps the
        reminders it has set."""
        self.two()
        for e in (sqlite3.OperationalError("database is locked"), sqlite3.DatabaseError("database disk image is malformed"), OSError(5, "no"), MemoryError()):
            for module, name in ((records, "served"), (made.med_reminders, "listing")):
                with self.subTest(error=type(e).__name__, at=name), mock.patch.object(module, name, side_effect=e):   # weakened: the trouble is made up; what's asked is that it isn't a line's
                    self.assertEqual(inside("GET", PATH).status_code, 500)


class Size(Case):
    def test_five_profiles_of_twenty(self):
        """Daily, weekly, and weekly ones not begun, so that all 400 days are gone through."""
        for days, start in ((made.DAILY, "2026-01-01"), (["mo"], "2026-01-01"), (["mo"], "2028-05-01")):
            with self.subTest(days=days, start=start):
                self.setUp()
                self.twenty(days, start)

    def twenty(self, days, start):
        """Every line reminding, forty days of doses logged: how long it takes, and no more than 64."""
        names = [f"Made{chr(97 + i)}ol" for i in range(20)]
        with now("2026-12-11T12:00"):
            for who in range(5):
                pid = someone(f"Ben {who}", *[med(n + " 5 mg", "2026-01-01") for n in names])
                with database() as db, dbm.transaction(db):
                    s = made.phone.session(db)
                    for n in names:
                        r = made.med_reminders.line(["08:00", "20:00"][:len(days)], None, days, start, None)
                        made.med_reminders.add(db, pid, s, {"med": n.lower(), "name": n, **r, "tz": NY})
                        for d in range(40):
                            day = datetime.date(2026, 12, 11) - datetime.timedelta(days=d)
                            made.med_log.add(db, pid, s, {"med": n.lower(), "name": n, "t": f"{day}T08:00", "status": "taken", "note": "", "slot": "08:00", "amount": None, "unit": ""})
            t = time.perf_counter()
            got = answer()
            took = time.perf_counter() - t
        self.assertEqual((len(got), got[-1]["said"][-len(OPEN):]), (64 if start < "2027" else 1, OPEN))
        print(f"\n  5 profiles of 20 medications: {took * 1000:.0f} ms", end=" ")
        self.assertLess(took, 5)   # (a tenth of a second when written; a busy machine is given more)


if __name__ == "__main__":
    unittest.main()
