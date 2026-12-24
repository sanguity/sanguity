#!/usr/bin/env python3
"""The phone app's reminders (server/phone_reminders.py, server/routes_phone_reminders.py), asked as the app asks: the
moments a dose is due over all profiles and what each says, for the phone's own notifications.

The clocks changing, a line in another zone, midnight, what has ended, stopped for a while, is paused or not in the
records; two profiles at one minute; a dose logged ahead and taken back; the 64th; the backup's; how far ahead; nothing to
remind of; that no answer names a medication; and that a server's own notifications go by the same rule. Fictional data only.

  python3 tests/test_phone_reminders.py
"""
import datetime, json, os, time, unittest
from unittest import mock

import test_phone_mode as mode   # sets phone mode's environment, before the app is imported
import test_phone_meds as made

from server import db as dbm, notify, phone_backup, phone_meds, phone_reminders, records   # noqa: E402

inside, database, now, line, dose, bring, listed, med = mode.inside, mode.database, made.now, made.line, made.dose, made.bring, made.listed, made.med
NY, TOKYO, KEY = made.NY, "Asia/Tokyo", "fictionamide"
BEN, MAYA = "Sanguity: a dose is due for Ben", "Sanguity: a dose is due for Maya"
BACKUP, OPEN = "Sanguity: it's time to save a backup", "Open Sanguity to keep reminders coming"
PATH = "/api/phone/reminders"


def setUpModule():
    made.setUpModule()


def tearDownModule():
    made.tearDownModule()


def phone_in(zone):
    os.environ["TZ"] = zone
    time.tzset()


def answer(until=None):
    r = inside("GET", PATH + ("" if until is None else f"?until={until}"))
    if r.status_code != 200:
        raise AssertionError(r.body)
    return r.json()


def doses(until=None):
    """The moments of the answer but for the backup's."""
    return [r["at"] for r in answer(until) if r["said"] != BACKUP]


def someone(name="Ben", *rows):
    pid = made.profile(name)
    bring(pid, listed(*(rows or [med("Fictionamide 10 mg tablet", "2026-01-01", "Take 1 tablet twice daily")])))
    return pid


def saved(wall):
    """A backup saved then, of what's here now."""
    with database() as db, dbm.transaction(db):
        dbm.meta_set(db, phone_backup.SAVED_META, json.dumps({"at": made.at(wall), "revs": phone_backup._revs(db)}))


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
        made.settle(NY)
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
        self.assertEqual({tuple(r) for r in got}, {("id", "at", "said")})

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
            for tz in (NY, ""):   # the line's own, and the phone's
                with self.subTest(day=day, tz=tz):
                    self.setUp()
                    pid = someone()
                    line(pid, KEY, times, start="2026-01-01", tz=tz)
                    with now(day + "T00:10"):
                        end = (datetime.date.fromisoformat(day) + datetime.timedelta(days=2)).isoformat()
                        self.assertEqual(doses(end), want)
                        at = datetime.datetime.fromisoformat(want[2]).timestamp()
                    with mock.patch.object(made.clock, "time", lambda: at), database() as db:   # Today's own: come then, not a second before
                        wall = datetime.datetime.fromisoformat(day).date() + datetime.timedelta(days=1)
                        self.assertTrue(phone_meds._come(phone_meds._Book(db, pid, mode.person_id()), f"{wall}T{times[0]}"))
                    with mock.patch.object(made.clock, "time", lambda: at - 1), database() as db:
                        self.assertFalse(phone_meds._come(phone_meds._Book(db, pid, mode.person_id()), f"{wall}T{times[0]}"))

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
            line(pid, KEY, ["00:00", "00:59", "23:59"], start="2027-03-28", until="2027-03-28", tz="Asia/Beirut")
            self.assertEqual([a for a in doses() if a[:10] in ("2027-03-27", "2027-03-28") and a[11:13] not in ("06", "07")],
                             ["2027-03-27T22:00:00Z", "2027-03-28T20:59:00Z"])

    def test_a_line_in_tokyo_on_a_phone_in_new_york(self):
        line(someone(), KEY, ["08:00"], None, ["mo"], tz=TOKYO)
        with now("2026-12-11T12:00"):   # Monday the 14th at 8:00 in Tokyo is Sunday evening here
            self.assertEqual(doses("2026-12-13"), ["2026-12-13T23:00:00Z"])
            self.assertEqual(doses("2026-12-12"), [])

    def test_a_line_with_no_zone_or_an_unknown_one(self):
        pid = someone()
        line(pid, KEY, ["08:00"], tz="")
        rid = line(pid, KEY, ["09:00"], tz=NY)
        with database() as db, dbm.transaction(db):
            r = made.med_reminders.get(db, pid, rid)
            made.med_reminders.change(db, pid, rid, made.phone.session(db), {**{k: v for k, v in r.items() if k not in ("on", "paused")}, "tz": "Mars/Olympus"})
        with now("2026-12-11T12:00"):
            self.assertEqual(doses("2026-12-12"), ["2026-12-12T13:00:00Z", "2026-12-12T14:00:00Z"])
            phone_in(TOKYO)   # carried there: the person's own zone, set before, isn't the phone's
            self.assertEqual(doses("2026-12-12"), ["2026-12-11T23:00:00Z", "2026-12-12T00:00:00Z"])

    def test_midnight_and_a_minute_before(self):
        line(someone(), KEY, ["00:00", "23:59"], start="2026-12-12", until="2026-12-13")
        with now("2026-12-11T23:59"):
            self.assertEqual(doses(), ["2026-12-12T05:00:00Z", "2026-12-13T04:59:00Z", "2026-12-13T05:00:00Z", "2026-12-14T04:59:00Z"])
            self.assertEqual(doses("2026-12-12"), ["2026-12-12T05:00:00Z", "2026-12-13T04:59:00Z"])

    def test_how_far_ahead(self):
        line(someone(), KEY, ["08:00"])
        with now("2026-12-11T12:00"):
            self.assertEqual(len(doses("2026-12-20")), 9)
            self.assertEqual(len(doses()), 60)
            self.assertEqual(doses("9999-12-31"), doses())   # 60 days at most
            self.assertEqual(answer("2026-12-10"), [])
            for bad in ("", "soon", "2026-02-30", "20261220", "2026-12-20T08:00", "%D9%A2026-12-20", "2026-12-20%0A"):
                r = inside("GET", f"{PATH}?until={bad}")
                self.assertEqual((r.status_code, r.json()), (400, {"detail": phone_reminders.UNTIL_SAID}), bad)


class Which(Case):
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
        pid = someone("Ben", med("Fictionamide 10 mg", "2026-01-01"), med("Gapidine 5 mg", "2026-01-01", end="2026-12-12"), med("Gapidine 5 mg", "2026-12-15"))
        line(pid, KEY, ["08:00", "20:00"], days=["fr", "sa", "mo"])
        line(pid, KEY, ["08:00"], tz=TOKYO)
        line(pid, "gapidine", ["09:30"], until="2026-12-16")
        with now("2026-12-11T12:00"):
            want = doses("2026-12-17")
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
        with now("2026-12-11T12:00"), mock.patch.object(records, "served", side_effect=AssertionError("its records were put together")):
            self.assertEqual(answer(), [])

    def test_a_profile_that_isnt_the_persons(self):
        pid = someone()
        line(pid, KEY, ["08:00"])
        with database() as db, dbm.transaction(db):
            db.execute("DELETE FROM memberships WHERE profile_id=?", (pid,))
        with now("2026-12-11T12:00"):
            self.assertEqual(doses(), [])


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
            dose(ben, KEY, "2026-12-11T19:00", slot="20:00")
            self.assertEqual([r["said"] for r in answer("2026-12-11")], [MAYA])


class Said(Case):
    def test_the_64th(self):
        line(someone(), KEY, ["08:00", "20:00"], until="2027-01-12")
        saved("2026-12-11T11:00")
        with now("2026-12-11T12:00"):   # the evening of the 11th, then two a day for 32 days: 65
            got = answer()
            self.assertEqual((len(got), {r["said"] for r in got[:63]}, got[63]["said"], got[63]["at"]), (64, {BEN}, OPEN, "2027-01-12T13:00:00Z"))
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


class Backup(Case):
    def backups(self):
        return [r["at"] for r in answer() if r["said"] == BACKUP]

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
            self.assertEqual(self.backups(), ["2027-01-10T15:00:00Z"])
        with now("2027-01-10T09:30"):
            self.assertEqual(self.backups(), ["2027-01-10T15:00:00Z"])
        with now("2027-01-10T10:30"):   # not saved: the day after
            self.assertEqual(self.backups(), ["2027-01-11T15:00:00Z"])

    def test_on_a_day_whose_ten_is_before_its_asked_for(self):
        pid = someone()
        saved("2026-12-11T18:00")
        line(pid, KEY, ["08:00"], on=False)
        with now("2027-01-10T12:00"):
            self.assertFalse(inside("GET", "/api/phone/backup").json()["ask"])
            self.assertEqual(self.backups(), ["2027-01-11T15:00:00Z"])

    def test_it_counts_among_the_64(self):
        line(someone(), KEY, ["08:00", "20:00"], until="2027-01-11")   # 63 doses and the backup's
        with now("2026-12-11T12:00"):
            got = answer()
            self.assertEqual((len(got), [r["said"] for r in got].count(BACKUP), got[63]["said"]), (64, 1, BEN))
        with now("2026-12-11T07:00"):   # 64 and the backup's
            got = answer()
            self.assertEqual((len(got), [r["said"] for r in got].count(BACKUP), got[63]["said"]), (64, 1, OPEN))


class Size(Case):
    def test_five_profiles_of_twenty(self):
        """Every line reminding, forty days of doses logged: how long it takes, and no more than 64."""
        names = [f"Made{chr(97 + i)}ol" for i in range(20)]
        with now("2026-12-11T12:00"):
            for who in range(5):
                pid = someone(f"Ben {who}", *[med(n + " 5 mg", "2026-01-01") for n in names])
                with database() as db, dbm.transaction(db):
                    s = made.phone.session(db)
                    for n in names:
                        r = made.med_reminders.line(["08:00", "20:00"], None, made.DAILY, "2026-01-01", None)
                        made.med_reminders.add(db, pid, s, {"med": n.lower(), "name": n, **r, "tz": NY})
                        for d in range(40):
                            day = datetime.date(2026, 12, 11) - datetime.timedelta(days=d)
                            made.med_log.add(db, pid, s, {"med": n.lower(), "name": n, "t": f"{day}T08:00", "status": "taken", "note": "", "slot": "08:00", "amount": None, "unit": ""})
            t = time.perf_counter()
            got = answer()
            took = time.perf_counter() - t
        self.assertEqual((len(got), got[-1]["said"]), (64, OPEN))
        print(f"\n  5 profiles of 20 medications: {took * 1000:.0f} ms", end=" ")
        self.assertLess(took, 5)   # (a tenth of a second when written; a busy machine is given more)


if __name__ == "__main__":
    unittest.main()
