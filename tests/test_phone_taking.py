#!/usr/bin/env python3
"""Stopped taking and Started again for a medication that came from a file, on the phone (server/phone_taking.py), asked as the app
asks: what its page offers, what's saved and said, that Today and the reminders follow at once, and its Undo in Changes.

- Offered: which of the two, from which day, by the page's own rule (www/js/medmine.js mmTakingForm), and never for one of their own.
- Saved: as the server's own two buttons save it (medications.mark_stopped, started_again); the same sent again is saved once.
- Refused: a day that can't be, a page that's out of date, a body of any shape, another's medication; nothing is changed by it.
- Undone: what was there before is there again, however often it was stopped and started, for an entry of an export too.

Fictional data only.

  python3 tests/test_phone_taking.py
"""
import contextlib, json, os, tempfile, unittest
from unittest import mock

import test_phone_mode as mode   # sets phone mode's environment, before the app is imported
import test_phone_meds as made
import test_phone_reminders as rem

from server import db as dbm, export, med_reminders, medications, phone, phone_meds, phone_own, phone_taking, phone_type, records   # noqa: E402

database, inside, line, simple, tap, meds_of, page_of = mode.database, mode.inside, made.line, made.simple, made.tap, made.meds_of, made.page_of
KEY, NAME = "fictionamide", "Fictionamide 10 mg tablet"
REF = phone_meds.ref(KEY)
NOON = "2026-12-11T12:00"


def setUpModule():
    made.setUpModule()


def tearDownModule():
    made.tearDownModule()


@contextlib.contextmanager
def now(wall):
    """The app's clock stopped then, what it saves dated by it."""
    with made.now(wall), mock.patch.object(dbm, "now", lambda: int(made.at(wall))):   # weakened: the time it is, which the rows are dated by
        yield


def plain(v):
    return json.loads(json.dumps(v, ensure_ascii=False).replace("\u00a0", " "))


def send(pid, can, day, why=None, was="", key=REF, once=None, **more):
    r = inside("POST", f"/api/profiles/{pid}/phone/medications/{key}/taking", {"can": can, "day": day, "why": why, "was": was, **more}, {"x-sanguity-once": once} if once else None)
    return r.status_code, plain(r.json())


def form(pid, key=REF):
    return page_of(pid, key)["taking"]


def changes(pid):
    r = inside("GET", f"/api/profiles/{pid}/phone/changes")
    if r.status_code != 200:
        raise AssertionError(r.body)
    return r.json()


def undo(pid, which):
    r = inside("DELETE", f"/api/profiles/{pid}/phone/medications/taking/{which}")
    return r.status_code, plain(r.json())


def entries(pid):
    """What's kept of the changes to a file's medications, but for what the phone alone notes there."""
    with database() as db:
        return [{k: v for k, v in b.items() if k not in ("marked", phone_taking.BACK)} for _, b in medications._rows(db, pid)]


def names(pid, part):
    return [m["name"] for m in meds_of(pid)[part]]


class Case(rem.Case):
    maxDiff = 3000

    def did(self, pid, can, day, why=None, **kw):
        """The form filled in and saved: the answer."""
        status, got = send(pid, can, day, why, form(pid, kw.get("key", REF))["was"], **kw)
        self.assertEqual(status, 201, got)
        return got

    def coming(self):
        """The days and times of the reminders of the next day or so."""
        return [r["at"][:10] for r in rem.whole()["reminders"] if r["profile"] is not None][:2]


class Offered(Case):
    def test_stopped_taking(self):
        with now(NOON):
            pid = simple()
            self.assertEqual(form(pid), {
                "can": "stop", "button": "Stopped taking", "under": "Its history is kept. Its schedule ends that day, and its reminders stop.",
                "day": {"label": "The day it stopped", "first": "2026-06-01", "value": "2026-12-11", "last": "2027-12-12"},
                "why": {"label": "Why it stopped (optional)", "most": 500}, "save": "Mark as stopped", "was": ""})

    def test_started_again(self):
        with now(NOON):
            pid = simple()
            self.did(pid, "stop", "2026-12-05")
            got = form(pid)
            self.assertEqual({k: v for k, v in got.items() if k != "was"}, {
                "can": "again", "button": "Started again", "under": "The time before is kept. A schedule that ended with it goes on from that day.",
                "day": {"label": "The day it started again", "first": "2026-12-05", "value": "2026-12-11", "last": "2027-12-12"}, "why": None, "save": "Mark as started again"})
            self.assertTrue(got["was"])

    def test_what_it_says_of_a_schedule(self):
        """No more than there is: none, one without reminders, one that's paused or over."""
        with now(NOON):
            for how, want in ((None, ""), ({"on": False}, " Its schedule ends that day."), ({"paused": True}, " Its schedule ends that day."), ({"until": "2026-12-03"}, "")):
                pid = simple(None)
                if how is not None:
                    line(pid, KEY, ("08:00",), **how)
                self.assertEqual(form(pid)["under"], "Its history is kept." + want, how)

    def test_what_it_says_of_a_line_with_an_end_of_its_own(self):
        """One that ends before the day chosen isn't said to end that day, and one that ended before it can start again doesn't go on."""
        with now(NOON):
            for until, on, under, planned in (("2026-12-15", True, " Its schedule ends that day at the latest, and its reminders stop.", ""),
                                              ("2026-12-15", False, " Its schedule ends that day at the latest.", ""),
                                              ("2026-12-20", True, " Its schedule ends that day at the latest, and its reminders stop.", " Its schedule ends that day, and its reminders stop."),
                                              ("2027-01-20", True, " Its schedule ends that day at the latest, and its reminders stop.", " Its schedule ends that day, and its reminders stop.")):
                with self.subTest(until=until, on=on):
                    pid = simple(None)
                    line(pid, KEY, ("08:00",), until=until, on=on)
                    self.assertEqual(form(pid)["under"], "Its history is kept." + under)
                    self.assertEqual(plain(self.did(pid, "stop", "2026-12-20"))["done_said"], f"Marked “{NAME}” as stopped on Dec 20, 2026." + planned)
            for until, goes_on in ((None, True), ("2026-12-05", False), ("2026-12-08", False), ("2026-12-11", True), ("2027-01-20", True)):
                with self.subTest(until=until):
                    pid = simple(None)
                    line(pid, KEY, ("08:00",), until=until)
                    self.did(pid, "stop", "2026-12-06")
                    self.assertEqual(form(pid)["under"], "The time before is kept." + " A schedule that ended with it goes on from that day." * goes_on)

    def test_a_day_before_1900(self):
        """Of one whose records give it no start: refused at the day, as where a day is typed."""
        with now(NOON):
            pid = made.profile()
            made.bring(pid, made.listed(made.med(NAME, "0001-01-01")))
            for day in ("0001-01-01", "1899-12-31"):
                self.assertEqual(send(pid, "stop", day, was=form(pid)["was"]), (400, {"detail": phone_type.NOT_A_DAY, "field": "day"}))
            self.assertEqual(entries(pid), [])
            self.did(pid, "stop", "1900-01-01")

    def test_the_first_day(self):
        """The latest day it's taken since, in every strength; none where the records have none; one still to begin from its beginning."""
        for rows, first, value in (
                ([made.med(NAME, "2026-01-01"), made.med("Fictionamide 20 mg tablet", "2026-12-01")], "2026-12-01", "2026-12-11"),
                ([made.med(NAME, "0001-01-01")], None, "2026-12-11"),
                ([made.med(NAME, "2027-02-01")], "2027-02-01", "2027-02-01")):
            with now(NOON):
                pid = made.profile()
                made.bring(pid, made.listed(*rows))
                self.assertEqual((form(pid)["can"], form(pid)["day"]["first"], form(pid)["day"]["value"]), ("stop", first, value))

    def test_ended_by_the_records(self):
        with now(NOON):
            pid = made.profile()
            made.bring(pid, made.listed(made.med(NAME, "2020-01-01", end="2020-03-01"), made.rx("Fillonly cream", "2025-02-01", daysSupply="10")))
            self.assertEqual((form(pid)["can"], form(pid)["day"]["first"]), ("again", "2020-03-01"))
            self.assertIsNone(form(pid, phone_meds.ref("fillonly")), "pharmacy fills alone")

    def test_none_for_one_of_their_own(self):
        """It has its own form, and no other way in."""
        with now(NOON):
            pid = made.profile()
            r = inside("POST", f"/api/profiles/{pid}/medications/own", {"name": "Magnesium", "start": "2026-05-01"}).json()
            self.assertIsNone(form(pid, r["page"]))
            self.assertEqual(send(pid, "stop", "2026-12-10", key=r["page"]), (404, {"detail": "No such medication.", "field": None}))
            self.assertTrue(page_of(pid, r["page"])["current"])
            self.assertEqual(changes(pid)["rows"], [])

    def test_in_the_persons_dates(self):
        made.settle(fmt="dmy")
        with now(NOON):
            pid = simple()
            self.assertEqual(self.did(pid, "stop", "2026-12-05")["done_said"], f"Marked “{NAME}” as stopped on 5 Dec 2026.")


class Saved(Case):
    def test_it_stops_at_once(self):
        with now(NOON):
            pid, other = simple(), simple()
            self.assertEqual((len(meds_of(pid)["today"]), {r["profile"] for r in rem.whole()["reminders"]} - {None}), (2, {pid, other}))
            status, got = send(pid, "stop", "2026-12-10", " Made her\u202e dizzy ", form(pid)["was"])
            self.assertEqual((status, got["page"], got["done_said"]), (201, REF, f"Marked “{NAME}” as stopped on Dec 10, 2026."))
            self.assertEqual([x["said"] for x in got["notes"]], [f"The schedule of “{NAME}” and its reminders have stopped."])
            self.assertEqual((got["day"], got["today"], got["any_time"]), ("2026-12-11", [], []))
            self.assertEqual((names(pid, "now"), names(pid, "ended"), meds_of(pid)["today"]), ([], [NAME], []))
            self.assertEqual(meds_of(pid)["ended"][0]["under"], "Jun 1, 2026 – Dec 10, 2026 · Why it stopped: Made her dizzy")
            self.assertEqual({r["profile"] for r in rem.whole()["reminders"]} - {None}, {other}, "another profile's go on")
            self.assertEqual(entries(pid), [{"key": KEY, "stop": "2026-12-10", "status": "Stopped", "reason": "Made her dizzy"}])

    def test_as_a_server_saves_it(self):
        """The entry, and what the records then say, are those of the web page's two buttons, over stops and starts and a listing that came since."""
        with now(NOON):
            a, b = simple(), simple()
            for can, day, why in (("stop", "2026-12-01", "Ran out"), ("again", "2026-12-03", ""), ("stop", "2026-12-09", ""), ("again", "2026-12-09", ""), ("stop", "2026-12-20", "Planned")):
                self.did(a, can, day, why)
                with database() as db, dbm.transaction(db):
                    who = phone.session(db)
                    if can == "stop":
                        medications.mark_stopped(db, b, who, KEY, day, why)
                    else:
                        medications.started_again(db, b, who, KEY, day)
                self.assertEqual(entries(a), entries(b))
                self.assertEqual([{k: v for k, v in page_of(p, REF).items() if k not in ("schedule", "taking")} for p in (a,)], [{k: v for k, v in page_of(b, REF).items() if k not in ("schedule", "taking")}])

    def test_a_day_still_to_come(self):
        with now(NOON):
            pid = simple()
            got = self.did(pid, "stop", "2026-12-13")
            self.assertEqual(got["done_said"], f"Marked “{NAME}” as stopped on Dec 13, 2026. Its schedule ends that day, and its reminders stop.")
            self.assertNotIn("notes", got)
            self.assertEqual((len(got["today"]), names(pid, "now")), (2, [NAME]))
            self.assertEqual(form(pid)["can"], "stop", "it can be given another day")
            days = {r["at"][:10] for r in rem.whole()["reminders"] if r["profile"] is not None}
            self.assertLessEqual(max(days), "2026-12-14")   # (the evening of the 13th is the 14th's by UTC)
        with now("2026-12-14T07:00"):
            self.assertEqual((names(pid, "ended"), meds_of(pid)["today"], form(pid)["can"]), ([NAME], [], "again"))

    def test_today(self):
        """Stopped today: nothing more is asked for, and what's logged stays."""
        with now(NOON):
            pid = simple()
            tap(pid, meds_of(pid)["today"][0]["id"])
            got = self.did(pid, "stop", "2026-12-11")
            self.assertEqual([x["said"] for x in got["notes"]], [f"The schedule of “{NAME}” and its reminders have stopped."])
            self.assertEqual([r for r in rem.whole()["reminders"] if r["profile"] is not None], [])
            self.assertEqual(len(made.logged(pid)), 1)

    def test_started_again(self):
        with now(NOON):
            pid = simple()
            self.did(pid, "stop", "2026-12-05", "Ran out")
            got = self.did(pid, "again", "2026-12-11")
            self.assertEqual((got["done_said"], [x["said"][:43] for x in got["notes"]]), (f"Marked “{NAME}” as started again on Dec 11, 2026.", [f"The schedule of “{NAME}” runs"[:43]]))
            self.assertEqual([r["at"] for r in got["today"]], ["08:00", "20:00"])
            self.assertEqual(self.coming(), ["2026-12-12", "2026-12-12"])   # (8:00 PM in New York, by UTC; then the morning's)
            page = page_of(pid, REF)
            self.assertEqual((page["current"], page["taking"]["can"], page["taking"]["day"]["first"]), (True, "stop", "2026-12-11"))
            self.assertEqual(entries(pid)[0]["reason"], "Ran out", "the time before is kept")

    def test_a_paused_line_stays_paused(self):
        with now(NOON):
            pid = simple(None)
            line(pid, KEY, ("08:00",), paused=True)
            self.did(pid, "stop", "2026-12-05")
            got = self.did(pid, "again", "2026-12-11")
            self.assertEqual((got["today"], [x["paused"] for x in self.lines(pid)]), ([], [True]))

    @staticmethod
    def lines(pid):
        with database() as db:
            return med_reminders.listing(db, pid)

    def test_sent_again(self):
        """With the same mark the first answer; without, saved already, as its answer may have been lost. Something else is refused."""
        with now(NOON):
            pid = simple()
            was = form(pid)["was"]
            first = send(pid, "stop", "2026-12-05", "Ran out", was, once="k1")
            self.assertEqual(send(pid, "stop", "2026-12-05", "Ran out", was, once="k1"), first)
            kept = entries(pid)
            status, got = send(pid, "stop", "2026-12-05", "Ran out ", was)
            self.assertEqual((status, got["done_said"], "notes" in got), (201, first[1]["done_said"], False))
            changed = (409, {"detail": phone_own.CHANGED, "field": None})
            self.assertEqual([send(pid, *x, was) for x in (("stop", "2026-12-06", "Ran out"), ("stop", "2026-12-05", "Dizzy"), ("again", "2026-12-06", ""))], [changed] * 3)
            self.assertEqual(entries(pid), kept)
            was = form(pid)["was"]
            self.assertEqual(send(pid, "again", "2026-12-08", None, was)[0], 201)
            kept = entries(pid)
            self.assertEqual((send(pid, "again", "2026-12-08", None, was)[0], entries(pid)), (201, kept))
            self.assertEqual(send(pid, "again", "2026-12-09", None, was), changed)

    def test_a_page_out_of_date(self):
        """The records themselves say it's over since: nothing is saved on what the page said."""
        with now(NOON):
            pid = simple()
            was = form(pid)["was"]
            made.bring(pid, made.listed(made.med(NAME, "2026-12-01", status="Stopped", end="2026-12-02")))
            self.assertEqual(form(pid)["can"], "again")
            self.assertEqual(send(pid, "stop", "2026-12-05", None, was), (409, {"detail": phone_own.CHANGED, "field": None}))
            self.assertEqual(entries(pid), [])


class Refused(Case):
    def test_the_day(self):
        with now(NOON):
            pid = simple()
            far = "That day is more than a year away. Check the year."
            for day, said in ((None, "Give the day."), ("", "Give the day."), (5, "Give the day."), ([], "Give the day."), ("12/05/2026", "Give the day."), ("2026-12-5", "Give the day."),
                              ("2026-12-05\n", "Give the day."), ("\u0662026-12-05", "Give the day."), ("2026-02-30", "That day doesn't exist."), ("0000-01-01", "That day doesn't exist."),
                              ("2026-05-31", "It was taken from Jun 1, 2026: give that day or a later one."), ("0001-01-01", "It was taken from Jun 1, 2026: give that day or a later one."),
                              ("2027-12-13", far), ("9999-12-31", far)):
                self.assertEqual(send(pid, "stop", day), (400, {"detail": said, "field": "day"}), day)
            self.assertEqual(entries(pid), [])
            self.did(pid, "stop", "2026-12-05")
            kept = entries(pid)
            self.assertEqual(send(pid, "again", "2026-12-04", None, form(pid)["was"]), (400, {"detail": "It stopped on Dec 5, 2026: give that day or a later one.", "field": "day"}))
            self.assertEqual(entries(pid), kept)
            pid = made.profile()
            made.bring(pid, made.listed(made.med(NAME, "2020-01-01", end="2020-03-01")))
            self.assertRegex(send(pid, "again", "2020-02-01")[1]["detail"], r"^It (stopped|was last listed) on Mar 1, 2020: give that day or a later one\.$")

    def test_the_reason(self):
        with now(NOON):
            pid = simple()
            self.assertEqual(send(pid, "stop", "2026-12-05", "a" * 501), (400, {"detail": "The reason is too long (at most 500 characters).", "field": "why"}))
            for odd in (5, ["x"], {"a": 1}, True):
                self.assertEqual(send(pid, "stop", "2026-12-05", odd)[0], 400)
            self.assertEqual(entries(pid), [])
            self.did(pid, "stop", "2026-12-05", "a" * 500)
            self.assertEqual(len(entries(pid)[0]["reason"]), 500)

    def test_its_page_says_the_reason_once(self):
        """Among what the person changed, where that has it; else by itself: of an entry of their own, or of the last time where the first has another."""
        def said(pid):
            m = made.page_of(pid, meds_of(pid)["ended"][0]["key"])
            return [[(x["label"], x["said"]) for x in m[k] or () if x["label"] == "Why it stopped"] for k in ("change", "facts")]
        with now(NOON):
            pid = simple()
            self.did(pid, "stop", "2026-12-05", "Made her dizzy")
            self.assertEqual(said(pid), [[("Why it stopped", "Made her dizzy")], []])
            self.did(pid, "again", "2026-12-07")
            self.did(pid, "stop", "2026-12-09", "Ran its course")
            self.assertEqual(said(pid), [[("Why it stopped", "Made her dizzy")], [("Why it stopped", "Ran its course")]])
            pid = made.profile()
            with database() as db, dbm.transaction(db):
                medications._save(db, pid, phone.session(db), {"key": "own:abcdef12", "own": True, "name": "Ownol", "start": "2026-06-01", "stop": "2026-12-01", "status": "Stopped", "reason": "Ran its course"})
            self.assertEqual(said(pid), [[], [("Why it stopped", "Ran its course")]])

    def test_a_body_of_any_shape(self):
        """Nothing saved, no error of the engine's own, and no word of what was sent."""
        with now(NOON):
            pid = simple()
            path = f"/api/profiles/{pid}/phone/medications/{REF}/taking"
            for body in (None, [], "secretword", 7, {}, {"can": "secretword", "day": "2026-12-05", "was": ""}, {"can": ["stop"], "day": "2026-12-05", "was": ""}, {"day": "2026-12-05", "was": ""},
                         {"can": "stop", "day": "2026-12-05", "was": 5}, {"can": "stop", "day": "2026-12-05", "was": ["x"]}, {"can": "stop", "day": "2026-12-05"},
                         {"can": "stop", "day": "secretword", "why": ["secretword"], "was": "secretword"}):
                r = inside("POST", path, body)
                self.assertIn(r.status_code, (400, 409), body)
                self.assertEqual(set(r.json()), {"detail", "field"})
                self.assertNotIn("secretword", r.text if hasattr(r, "text") else r.body.decode())
            self.assertEqual(entries(pid), [])

    def test_none_so_named(self):
        with now(NOON):
            pid, other = simple(), made.profile()
            none = (404, {"detail": "No such medication.", "field": None})
            self.assertEqual([send(pid, "stop", "2026-12-05", key="0" * 16), send(other, "stop", "2026-12-05"), send(pid, "stop", "2026-12-05", key=KEY)], [none] * 3)
            self.assertEqual(send(999999, "stop", "2026-12-05")[0], 404)

    def test_too_many_times(self):
        with now(NOON):
            pid = simple(None)
            with database() as db, dbm.transaction(db):
                medications._save(db, pid, phone.session(db), {"key": KEY, "stop": "2026-06-02", "status": "Stopped", "again": [{"from": "2026-06-03", "to": "2026-06-03", "reason": ""}] * medications.AGAIN_MAX})
            status, got = send(pid, "again", "2026-12-05", None, form(pid)["was"])
            self.assertEqual((status, got["detail"]), (400, "It has been started again too many times to keep another."))

    def test_none_answers_without_the_mark(self):
        with now(NOON):
            pid = simple()
        for method, path in (("POST", f"/api/profiles/{pid}/phone/medications/{REF}/taking"), ("DELETE", f"/api/profiles/{pid}/phone/medications/taking/1.{'0' * 20}")):
            self.assertEqual(mode.client.request(method, path, headers={"X-Sanguity": "1"}, json={"can": "stop", "day": "2026-12-05", "was": ""}).status_code, 404)
        self.assertEqual(entries(pid), [])


class Undone(Case):
    def test_in_changes(self):
        with now(NOON):
            pid, before = simple(), None
            before = (meds_of(pid), page_of(pid, REF))
            self.did(pid, "stop", "2026-12-05", "Made her dizzy")
            row, = changes(pid)["rows"]
            self.assertEqual({k: v for k, v in row.items() if k not in ("id", "undo")}, {
                "said": f"Marked “{NAME}” as stopped on Dec 5, 2026", "under": "Medication · Why it stopped: Made her dizzy", "day": "2026-12-11", "again": "Undo lists it as taken again."})
            self.assertEqual((row["id"].startswith("taking-"), row["undo"]["kind"]), (True, "taking"))
            status, got = undo(pid, row["undo"]["id"])
            self.assertEqual((status, got["ok"], [x["said"][:43] for x in got["notes"]]), (200, True, [f"The schedule of “{NAME}” runs"[:43]]))
            self.assertEqual((meds_of(pid), page_of(pid, REF)), before)
            self.assertEqual((entries(pid), changes(pid)["rows"], changes(pid)["said"]), ([], [], "You haven't changed anything here."))
            self.assertEqual(undo(pid, row["undo"]["id"]), (404, {"detail": "This isn't among your changes any more.", "field": None}))

    def test_each_step_back(self):
        """One at a time, the last first, each as it was, though a stop was given anew over one planned."""
        with now(NOON):
            pid, was = simple(), []
            steps = (("stop", "2026-12-20", "Planned"), ("stop", "2026-12-05", "Sooner"), ("again", "2026-12-06", ""), ("stop", "2026-12-30", "Planned again"), ("stop", "2026-12-08", ""), ("again", "2026-12-11", ""))
            for can, day, why in steps:
                was.append((entries(pid), page_of(pid, REF)["current"], [r["at"] for r in rem.whole()["reminders"]]))
                self.did(pid, can, day, why)
            for n, (kept, current, reminders) in reversed(list(enumerate(was))):
                rows = changes(pid)["rows"]
                self.assertEqual(len(rows), 1, "the last alone")
                self.assertEqual(undo(pid, rows[0]["undo"]["id"])[0], 200)
                self.assertEqual(entries(pid) or [], kept, steps[n])
                self.assertEqual((page_of(pid, REF)["current"], [r["at"] for r in rem.whole()["reminders"]]), (current, reminders), steps[n])
            self.assertEqual(changes(pid)["rows"], [])

    def test_what_undo_says(self):
        with now(NOON):
            pid = simple()
            said = lambda: (lambda r: (r["said"], r["again"]))(changes(pid)["rows"][0])   # noqa: E731
            self.did(pid, "stop", "2026-12-20")
            self.assertEqual(said(), (f"Marked “{NAME}” as stopped on Dec 20, 2026", "Undo takes that day away, so it's taken on."))
            self.did(pid, "stop", "2026-12-05")
            self.assertEqual(said()[1], "Undo puts back the day it was to stop, Dec 20, 2026.")
            self.did(pid, "again", "2026-12-06")
            self.assertEqual(said(), (f"Marked “{NAME}” as started again on Dec 6, 2026", "Undo lists it as stopped again."))

    def test_changed_since_the_list(self):
        with now(NOON):
            pid = simple()
            self.did(pid, "stop", "2026-12-05")
            row, = changes(pid)["rows"]
            self.did(pid, "again", "2026-12-06")
            kept = entries(pid)
            self.assertEqual(undo(pid, row["undo"]["id"]), (409, {"detail": phone_own.CHANGED, "field": None}))
            for odd in ("1", "x", "1.x", "0." + "0" * 20, "9" * 40 + "." + "0" * 20, "%00", "..", "1.%2e"):
                self.assertEqual(undo(pid, odd)[0], 404, odd)
            other = simple()
            self.assertEqual(undo(other, changes(pid)["rows"][0]["undo"]["id"])[0], 404, "another profile's")
            self.assertEqual(entries(pid), kept)

    def test_the_rest_of_the_entry_stays(self):
        """An export's change of the same medication, its name and a stop of its own: only the stop goes, and it says where it's from."""
        with now(NOON):
            pid = simple()
            kept = {"key": KEY, "name": "Renamol", "note": "With food", "stop": "2026-12-02", "status": "Stopped", "reason": "Ran out"}
            with database() as db, dbm.transaction(db):
                medications._save(db, pid, {"id": None, "username": "phone"}, kept)
            row, = changes(pid)["rows"]
            self.assertEqual((row["said"], row["under"]), ("Marked “Renamol” as stopped on Dec 2, 2026", "Medication · Why it stopped: Ran out · Came with an export"))
            self.did(pid, "again", "2026-12-04")
            row, = changes(pid)["rows"]
            self.assertEqual(row["under"], "Medication")
            self.assertEqual((undo(pid, row["undo"]["id"])[0], entries(pid)), (200, [kept]))
            self.assertEqual(undo(pid, changes(pid)["rows"][0]["undo"]["id"])[0], 200)
            self.assertEqual((entries(pid), changes(pid)["rows"]), ([{"key": KEY, "name": "Renamol", "note": "With food"}], []))

    def test_what_a_server_did_is_undone_a_step_at_a_time(self):
        """Nothing notes what was before: a start goes, then its stop is taken away."""
        with now(NOON):
            pid = simple()
            with database() as db, dbm.transaction(db):
                medications._save(db, pid, phone.session(db), {"key": KEY, "stop": "2026-07-01", "status": "Stopped", "again": [{"from": "2026-08-01", "to": "2026-09-01", "reason": "x"}, {"from": "2026-10-01", "to": "", "reason": ""}]})
            seen = []
            while rows := changes(pid)["rows"]:
                seen.append(rows[0]["said"].split(" as ")[1])
                self.assertEqual(undo(pid, rows[0]["undo"]["id"])[0], 200)
                self.assertLess(len(seen), 6)
            self.assertEqual(seen, ["started again on Oct 1, 2026", "stopped on Sep 1, 2026", "started again on Aug 1, 2026", "stopped on Jul 1, 2026"])
            self.assertEqual(entries(pid), [])

    def test_its_file_is_gone(self):
        """It's still listed, by the name it has, and can be taken off."""
        with now(NOON):
            pid = simple()
            self.did(pid, "stop", "2026-12-05")
            self.did(pid, "again", "2026-12-06")
            with database() as db, dbm.transaction(db):
                db.execute("DELETE FROM events WHERE profile_id=?", (pid,))
                records._bump(db, pid)
            row, = changes(pid)["rows"]
            self.assertEqual((row["said"], row["under"], row["again"]), ("Marked “fictionamide” as started again on Dec 6, 2026", "Medication · It isn't among your medications now", "Undo takes this off the list."))
            self.assertEqual(undo(pid, row["undo"]["id"])[0], 200)
            self.assertEqual(undo(pid, changes(pid)["rows"][0]["undo"]["id"])[0], 200)
            self.assertEqual(entries(pid), [])

    def test_among_the_other_changes(self):
        """In the order they were made, over the pages of the list."""
        with now(NOON):
            pid = made.profile()
            some = [f"{a}{b}olol 5 mg" for a in ("Ba", "Ce", "Di", "Fo", "Gu", "Ha", "Je", "Ki") for b in ("bab", "cec", "did", "fof", "gug", "hah", "jej")]
            made.bring(pid, made.listed(*(made.med(n, "2026-01-01") for n in some)))
            keys = [m["key"] for m in made.whole(pid)[0]["now"]]
            self.assertEqual(len(keys), len(some))
            for k in keys:
                self.did(pid, "stop", "2026-12-05", key=k)
            got = changes(pid)
            rows = got["rows"] + inside("GET", f"/api/profiles/{pid}/phone/changes?after={got['next']}").json()["rows"]
            self.assertEqual((len(rows), len({r["id"] for r in rows})), (len(some), len(some)))


class Damaged(Case):
    def spoil(self, pid, body="not sealed"):
        with database() as db, dbm.transaction(db):
            db.execute("UPDATE med_entries SET body=? WHERE profile_id=?", (body, pid))

    def test_a_change_that_cant_be_read(self):
        """The page and the list are still answered; nothing is saved over it, and it's said."""
        with now(NOON):
            pid = simple()
            self.did(pid, "stop", "2026-12-05")
            row, = changes(pid)["rows"]
            self.spoil(pid)
            got = changes(pid)
            self.assertEqual((got["rows"], bool(got["unread"])), ([], True))
            status, said = undo(pid, row["undo"]["id"])
            self.assertEqual((status, said["detail"]), (409, "This medication's change is damaged and can't be read, so nothing was changed."))
            status, said = send(pid, "stop", "2026-12-04")
            self.assertEqual((status, said["damaged"]), (409, True), "as any answer made of the records")
            with database() as db:
                self.assertEqual(db.execute("SELECT count(*), min(body) FROM med_entries WHERE profile_id=?", (pid,)).fetchone()[:], (1, "not sealed"))

    def test_an_entry_that_holds_what_none_does(self):
        """A note of what was before that isn't one, or no key: the list is answered, and what's undone goes by the entry alone."""
        with now(NOON):
            for body in ({"key": 7, "stop": "2026-12-01"}, {"key": KEY, "stop": "2026-12-05", "status": "Stopped", phone_taking.BACK: "x"}, {"key": KEY, "stop": "2026-12-05", "status": "Stopped", phone_taking.BACK: {"of": 1}},
                         {"key": KEY, "stop": "2026-12-05", "status": "Stopped", phone_taking.BACK: [{"of": "x", "was": {"stop": "2026-12-20"}, "n": 0, "last": None}]}):
                pid = simple()
                with database() as db, dbm.transaction(db):
                    medications._save(db, pid, phone.session(db), body)
                r = inside("GET", f"/api/profiles/{pid}/phone/changes")
                self.assertEqual(r.status_code, 200, body)
                self.assertEqual([undo(pid, x["undo"]["id"])[0] for x in r.json()["rows"]], [200] * (body["key"] == KEY), body)
                self.assertEqual(entries(pid), [] if body["key"] == KEY else [body])


class ListedSince(Case):
    """A file brought in lists it on a day after a stop: what's marked then."""
    def setUp(self):
        super().setUp()
        self.pid = simple()

    def lists(self, day, status="Active", name=NAME, **more):
        made.bring(self.pid, made.listed(made.med(name, day, f"Take 1 tablet daily, as said on {day}", status, **more)))

    def loads(self):
        """Its export is taken by another profile, whose medication is as this one's."""
        with database() as db, tempfile.TemporaryDirectory() as d:
            export.check_parts(json.loads(json.dumps({"medEntries": medications.listing(db, self.pid)})))
            with open(path := os.path.join(d, "export.zip"), "wb") as f:
                f.writelines(export.stream(export.plan(db, self.pid), "phone"))
            new = made.profile("Loaded")
            export.import_archive(db, new, path)
        self.assertEqual(entries(new), [{**x, "own": False} for x in entries(self.pid)])
        self.assertEqual([names(new, x) for x in ("now", "ended")], [names(self.pid, x) for x in ("now", "ended")])

    def test_between_the_stop_and_the_start(self):
        """Stopped again, it's stopped, though that listing gives no end; at once, or on the day planned."""
        for day, at, taken in (("2026-12-10", NOON, []), ("2026-12-13", NOON, [NAME]), ("2026-12-13", "2026-12-16T12:00", [])):
            with self.subTest(day=day, at=at):
                self.pid = simple()
                with now(NOON):
                    self.did(self.pid, "stop", "2026-12-05")
                    self.did(self.pid, "again", "2026-12-08")
                    self.lists("2026-12-06")
                    self.did(self.pid, "stop", day)
                with now(at):
                    self.assertEqual(names(self.pid, "now"), taken)
                    self.assertEqual(form(self.pid)["can"], "stop" if taken else "again")
                    self.loads()

    def test_the_day_after_a_stop(self):
        """Marked, undone and marked again after each such listing: the times never overlap, and the export is taken."""
        with now(NOON):
            self.did(self.pid, "stop", "2026-12-01")
            for listed_, stop, why in (("2026-12-02", "2026-12-03", "One"), ("2026-12-04", "2026-12-05", "Two"), ("2026-12-06", "2026-12-11", "Three")):
                self.lists(listed_)
                self.did(self.pid, "stop", stop, why)
                self.loads()
                kept = entries(self.pid)
                self.assertEqual(undo(self.pid, changes(self.pid)["rows"][0]["undo"]["id"])[0], 200)
                self.assertEqual(names(self.pid, "now"), [NAME])
                self.loads()
                self.did(self.pid, "stop", stop, why)
                self.assertEqual((entries(self.pid), names(self.pid, "now")), (kept, []))
            self.assertEqual([(a["from"], a["to"]) for a in kept[0]["again"]], [("2026-12-01", "2026-12-03"), ("2026-12-03", "2026-12-05"), ("2026-12-05", "2026-12-11")])

    def test_after_a_later_start_and_stop(self):
        with now(NOON):
            self.did(self.pid, "stop", "2026-12-01")
            self.did(self.pid, "again", "2026-12-03")
            self.did(self.pid, "stop", "2026-12-09")
            self.lists("2026-12-10")
            self.did(self.pid, "stop", "2026-12-11")
            self.assertEqual([(a["from"], a["to"]) for a in entries(self.pid)[0]["again"]], [("2026-12-03", "2026-12-09"), ("2026-12-09", "2026-12-11")])
            self.loads()

    def test_all_on_one_day(self):
        """Stopped and started again twice in a day, and a stop to come moved to a day before it."""
        with now(NOON):
            for _ in range(2):
                self.did(self.pid, "stop", "2026-12-11")
                self.loads()
                self.did(self.pid, "again", "2026-12-11")
                self.assertEqual(names(self.pid, "now"), [NAME])
                self.loads()
            self.did(self.pid, "stop", "2026-12-20")
            self.did(self.pid, "stop", "2026-12-12")
            self.loads()

    def test_a_time_to_come_gives_way_to_a_stop_before_it(self):
        """Listed as taken meanwhile and stopped before that time: only the stop is left, and its undo brings the time to come back."""
        for stop in ("2026-12-10", "2026-12-13"):
            with self.subTest(stop), now(NOON):
                self.pid = simple()
                self.lists("2026-12-07", end="2026-12-11")
                self.did(self.pid, "again", "2026-12-14")
                self.did(self.pid, "stop", "2026-12-17")
                self.lists("2026-12-06", name="Fictionamide 20 mg tablet")
                self.assertEqual(form(self.pid)["day"]["first"], "2026-12-06")
                was = entries(self.pid)
                self.did(self.pid, "stop", stop)
                self.assertEqual(entries(self.pid), [{"key": KEY, "stop": stop, "status": "Stopped"}])
                self.assertEqual(len(names(self.pid, "now")), stop > "2026-12-11")
                self.loads()
                self.assertEqual(undo(self.pid, changes(self.pid)["rows"][0]["undo"]["id"])[0], 200)
                self.assertEqual(entries(self.pid), was)
                self.loads()

    def gone(self):
        """The last file that lists it, taken away."""
        with database() as db, dbm.transaction(db):
            self.assertEqual(db.execute("DELETE FROM events WHERE id=(SELECT MAX(id) FROM events WHERE profile_id=?)", (self.pid,)).rowcount, 1)
            records._bump(db, self.pid)

    def test_a_stop_listed_on_the_day_it_was_started_again(self):
        """There when that was marked, it gives way, also once its file was taken away and added again; one that comes after it stands. Each through a stop,
        its undo and an export."""
        for first in (True, False):
            with self.subTest(first=first), now(NOON):
                self.pid = simple()
                self.did(self.pid, "stop", "2026-12-05")
                if first:
                    self.lists("2026-12-08", "Stopped")
                was = entries(self.pid)
                self.did(self.pid, "again", "2026-12-08")
                self.assertEqual(entries(self.pid)[0]["again"], [{"from": "2026-12-08", "to": "", "reason": "", **({"anew": True} if first else {})}])
                if not first:
                    self.assertEqual(names(self.pid, "now"), [NAME])
                    self.lists("2026-12-08", "Stopped")
                now_ = lambda: (names(self.pid, "now"), form(self.pid)["can"])   # noqa: E731
                self.assertEqual(now_(), ([NAME], "stop") if first else ([], "again"))
                self.loads()
                self.gone()
                self.assertEqual(now_(), ([NAME], "stop"))
                self.lists("2026-12-08", "Stopped")
                self.assertEqual(now_(), ([NAME], "stop") if first else ([], "again"))
                if first:
                    kept = entries(self.pid)
                    for day in ("2026-12-10", "2026-12-08", "2026-12-14"):
                        self.did(self.pid, "stop", day)
                        self.assertEqual(entries(self.pid)[0]["again"], [{"from": "2026-12-08", "to": day, "reason": "", "anew": True}])
                        self.assertEqual(names(self.pid, "now"), [NAME] * (day > "2026-12-11"))
                        self.loads()
                        self.assertEqual(undo(self.pid, changes(self.pid)["rows"][0]["undo"]["id"])[0], 200)
                        self.assertEqual((entries(self.pid), now_()), (kept, ([NAME], "stop")))
                self.assertEqual(undo(self.pid, changes(self.pid)["rows"][0]["undo"]["id"])[0], 200)
                self.assertEqual(entries(self.pid), was)

    def test_a_start_and_a_stop_to_come_on_one_day(self):
        with now(NOON):
            self.did(self.pid, "stop", "2026-12-05")
            self.lists("2026-12-11", "Stopped")
            self.did(self.pid, "again", "2026-12-11")
        with now("2026-12-10T12:00"):   # (another zone's yesterday)
            self.did(self.pid, "stop", "2026-12-11")
            self.assertEqual((names(self.pid, "now"), form(self.pid)["can"]), ([NAME], "stop"))
            self.loads()

    def test_started_again_before_a_stop_to_come(self):
        """Over since, as a file lists a stop on the day it was started again: that time ends there, and it can be started again from today."""
        with now(NOON):
            for _ in range(2):   # (a first and a second time before it)
                self.did(self.pid, "stop", "2026-12-05")
                self.did(self.pid, "again", "2026-12-05")
            self.did(self.pid, "stop", "2026-12-06")
            self.did(self.pid, "again", "2026-12-08")
            self.did(self.pid, "stop", "2026-12-20", "Later")
            self.lists("2026-12-08", "Stopped")
            self.assertEqual((names(self.pid, "now"), form(self.pid)["can"]), ([], "again"))
            was = entries(self.pid)
            self.did(self.pid, "again", form(self.pid)["day"]["value"])
            self.assertEqual(names(self.pid, "now"), [NAME])
            self.assertEqual([(a["from"], a["to"]) for a in entries(self.pid)[0]["again"]][-2:], [("2026-12-08", "2026-12-08"), ("2026-12-11", "")])
            self.loads()
            self.assertEqual(undo(self.pid, changes(self.pid)["rows"][0]["undo"]["id"])[0], 200)
            self.assertEqual(entries(self.pid), was)

    def test_an_entry_that_doesnt_say_so(self):
        """One saved before, or with something else there, reads as it did: the listing stands."""
        with now(NOON):
            self.lists("2026-12-08", "Stopped")
            for more in ({"anew": 1}, {"anew": "yes"}, {"anew": None}, {"anew": [True]}, {}):
                with self.subTest(more):
                    with database() as db, dbm.transaction(db):
                        db.execute("DELETE FROM med_entries WHERE profile_id=?", (self.pid,))
                        medications._save(db, self.pid, phone.session(db), {"key": KEY, "stop": "2026-12-05", "status": "Stopped", "again": [{"from": "2026-12-08", "to": "", "reason": "", **more}]})
                        self.assertEqual(medications.check_again([{"from": "2026-12-08", "to": "", "reason": "", **more}]), [{"from": "2026-12-08", "to": "", "reason": ""}])
                    self.assertEqual((names(self.pid, "now"), form(self.pid)["can"]), ([], "again"))
            self.did(self.pid, "again", "2026-12-08")
            self.assertEqual(names(self.pid, "now"), [NAME])
            self.loads()

    def test_a_schedule_that_stays_off(self):
        """Started again before a day it's listed as stopped, a line stays off, and that's said, but not of one that's over, or that goes on."""
        off = " Its schedule stays off until you turn it on."
        with now(NOON):
            for how, listed_, said in (({}, "2026-12-10", off), ({"on": False}, "2026-12-10", off), ({"paused": True}, "2026-12-10", off), ({"until": "2026-12-09"}, "2026-12-10", ""), ({}, None, "")):
                with self.subTest(how, listed=listed_):
                    self.pid = simple(None)
                    line(self.pid, KEY, ("08:00",), **how)
                    self.did(self.pid, "stop", "2026-12-01")
                    if listed_:
                        self.lists(listed_, "Stopped")
                    was = form(self.pid)["was"]
                    for _ in range(2):   # (sent again, its answer lost, the same is said)
                        status, got = send(self.pid, "again", "2026-12-06", was=was)
                        self.assertEqual((status, got["done_said"]), (201, f"Marked “{NAME}” as started again on Dec 6, 2026.{said}"))
                    self.assertEqual("stays off until" in page_of(self.pid, REF)["schedule"][0]["state_said"], bool(said))
                    self.assertEqual(len(got["today"]), not how and not listed_)

    def test_what_its_undo_says(self):
        """Taken by that listing already, there's only the stop to take away."""
        with now(NOON):
            self.did(self.pid, "stop", "2026-12-05")
            self.assertEqual(changes(self.pid)["rows"][0]["again"], "Undo lists it as taken again.")
            self.lists("2026-12-08")
            self.assertEqual(changes(self.pid)["rows"][0]["again"], "Undo takes that stop away.")


class Exported(Case):
    def test_what_the_phone_notes_stays_here(self):
        """An export has the stop as a server's has, and brings it back; nothing of how to undo it."""
        with now(NOON):
            pid = simple()
            self.did(pid, "stop", "2026-12-20", "One")
            self.did(pid, "stop", "2026-12-05", "Two")
            with database() as db:
                x, = medications.listing(db, pid)
                self.assertEqual(export._med_entry(json.loads(json.dumps(x))), {"key": KEY, "own": False, "stop": "2026-12-05", "status": "Stopped", "reason": "Two"})
            self.assertNotIn(phone_taking.BACK, x)


if __name__ == "__main__":
    unittest.main()
