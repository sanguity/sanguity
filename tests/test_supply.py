#!/usr/bin/env python3
"""Refill running low's count (server/supply.py, #1667): fills merged across sources, the days basis from a fill's days'
supply (early refills carried over, capped at one fill), the units basis from a fill's quantity against the schedule
and the doses logged, the earlier end shown, its notes, running low and count ended; no words of advice, no clock read.
Fictional data only.

  python3 tests/test_supply.py
"""
import json, os, re, shutil, sqlite3, sys, tempfile, unittest
from unittest import mock
from datetime import date, datetime

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TMP = tempfile.mkdtemp(prefix="sanguity-supply-test-")
BUILD = os.path.join(TMP, "build")
os.environ.update(SANGUITY_DATA=TMP, SANGUITY_RECORDS=os.path.join(TMP, "records"), SANGUITY_BUILD=BUILD,
                  SANGUITY_WATCH_FILE=os.path.join(TMP, "watch", "daily.json"), SANGUITY_LEGACY_WWW=os.path.join(TMP, "www"),
                  PASSWORD_MIN_LENGTH="12", SANGUITY_KEY_FILE=os.path.join(TMP, "keys", "data_key"),
                  SANGUITY_CORRECTIONS=os.path.join(TMP, "config", "corrections.json"))
for d in ("records", "keys", "build", "config"):
    os.makedirs(os.path.join(TMP, d))
sys.path.insert(0, ROOT)

import logging   # noqa: E402

from fastapi.testclient import TestClient   # noqa: E402

from server import accounts, atrest, clock, config, crypto, db as dbm, export, main, med_log, med_reminders, med_supply, profiles as prof, records, settings, stale, supply, watch_store   # noqa: E402
from tests.pagejs import page_js   # noqa: E402

logging.getLogger("sanguity.security").setLevel(logging.ERROR)
H = {"X-Sanguity": "1"}
PW = {"robin": "harbour lantern pebble crow", "lee": "maple tunnel brisk saddle"}

T = date(2026, 12, 10)


def rx(i, t, supply=None, quantity=None, void=None, pharmacy=None):
    """A fill as medications.history() gives it."""
    return {"t": t, "id": i, "title": "Fictorin 10 mg tablet", "pharmacy": pharmacy, "supply": supply, "quantity": quantity, "void": void}


def line(times, amount, unit, frm, until=None, asneeded=False, paused=False, dose=None, changed=None, days=None):
    """A schedule line as med_reminders.listing() gives it, every day (or days)."""
    return {"id": 1, "med": "fictorin", "name": "Fictorin", "times": times, "amounts": [{"amount": amount, "unit": unit} for _ in times],
            "days": days or ["mo", "tu", "we", "th", "fr", "sa", "su"], "from": frm, "until": until, "tz": "", "asneeded": asneeded, "dose": dose,
            "on": False, "paused": paused, "by": "robin", "at": 0, "changed": changed, "changed_by": None}


MED = {"stop": None, "start": None, "spans": [], "changes": []}


def med(fills, changes=()):
    """A current medication as medications.history() gives it."""
    return {"key": "fictorin", "name": "Fictorin 10 mg tablet", "fills": fills, "changes": list(changes),
            "spans": [{"from": "2026-01-01", "to": None, "open": True, "stopped": False, "dose": "", "title": "Fictorin 10 mg tablet",
                       "status": "active", "prescriber": None, "sources": [], "ids": [1], "rxnorm": None}],
            "stop": None, "start": "2026-01-01"}


class Count(unittest.TestCase):
    def test_units_compare_after_the_table(self):
        n = supply.norm_unit
        self.assertEqual([n(u) for u in ("TAB", "tablets", "{tbl}", "Caps", "{cap}", "ea", "units", "mL", "{actuat}", "Puffs", "Patch", None)],
                         ["tablet", "tablet", "tablet", "capsule", "capsule", "each", "each", "ml", "puff", "puff", "patch", ""])

    def test_a_quantity_read_or_refused(self):
        p = supply.parse_qty
        self.assertEqual([p(x) for x in ("60 TAB", "30 {tbl}", "2.5 mL", "200 actuation")],
                         [(60.0, "tablet"), (30.0, "tablet"), (2.5, "ml"), (200.0, "puff")])
        for bad in ("60", "{tbl}", "0 TAB", "-5 TAB", "1e999 TAB", "100001 TAB", "9" * 5000 + " TAB", "60 " + "x" * 41, None, 60):
            self.assertIsNone(p(bad), bad)

    def test_void_future_and_undated_fills_are_left_out(self):
        m = {"fills": [rx(1, "2026-11-01", 30), rx(2, "2026-11-20", 30, void="denied"), rx(3, "2026-11-25", 30, void="replaced"),
                       rx(4, "2026-12-11", 30), rx(5, "2026-02-30", 30)]}
        self.assertEqual([f["id"] for f in supply.kept_fills(m, T)], [1])

    def test_a_dispense_and_its_claim_are_one_fill(self):
        got = supply.merge_fills([rx(1, "2026-11-16", 30, "30 TAB", pharmacy="Corner Pharmacy"), rx(2, "2026-11-17", 30)])
        self.assertEqual(got, [{"t": "2026-11-16", "supply": 30, "quantity": "30 TAB", "qty": (30.0, "tablet"), "ids": [1, 2],
                                "pharmacies": ["Corner Pharmacy"]}])

    def test_fills_apart_stay_apart(self):
        m = supply.merge_fills
        self.assertEqual(len(m([rx(1, "2026-11-01", 30), rx(2, "2026-11-04", 30)])), 1, "3 days: one")
        self.assertEqual(len(m([rx(1, "2026-11-01", 30), rx(2, "2026-11-05", 30)])), 2, "4 days: two")
        self.assertEqual(len(m([rx(1, "2026-11-01", 30), rx(2, "2026-11-01", 90)])), 2, "supplies differ")
        self.assertEqual(len(m([rx(1, "2026-11-01", None, "30 TAB"), rx(2, "2026-11-01", None, "60 TAB")])), 2, "quantities differ")
        self.assertEqual([f["supply"] for f in m([rx(1, "2026-01-01", 7.9), rx(2, "2026-03-01", 9999), rx(3, "2026-05-01", 0)])], [7, 400, None])

    def test_hostile_fills_never_raise(self):   # (review focus) a supply as text, a quantity of 5,000 characters
        got = supply.merge_fills([rx(1, "2026-01-01", "30", "9" * 5000), rx(2, "2026-03-01", float("inf"), "{tbl}"),
                                  rx(3, "2026-05-01", True, 60), rx(4, "2026-07-01", "²", "1e999 TAB")])
        self.assertEqual([(f["supply"], f["qty"]) for f in got], [(30, None), (None, None), (None, None), (None, None)])

    def days(self, *fills, usual=None):
        b = supply.days_basis(supply.merge_fills(list(fills)), usual)
        return b and (b["end"], b["carried"])

    def test_a_fill_dated_year_one_is_counted(self):
        """0001-01-01, some systems' "no date": the count is worked out, not an error for the whole profile."""
        self.assertEqual(self.days(rx(1, "0001-01-01", 30)), ("0001-01-31", 0))
        fills = supply.merge_fills([rx(1, "0001-01-01", 30, "60 TAB")])
        self.assertIsNone(supply.units_basis(fills, [line(["08:00"], 1, "tablet", "2026-01-01")], MED, [], T), "no doses then: no such count, and no error")

    def test_a_fill_of_hundreds_of_strengths_cant_be_told(self):
        m = {**med([{**rx(n, "2026-12-01"), "title": f"Fictorin {n} mg"} for n in range(1, 200)]), "ended": "2026-11-01"}
        self.assertIsNone(supply._waits(m, [], "2026-12-01", {"ids": list(range(1, 200))}, T))

    def test_days_one_fill(self):
        self.assertEqual(self.days(rx(1, "2026-11-16", 30)), ("2026-12-16", 0))

    def test_days_an_early_refill_carries_over(self):
        self.assertEqual(self.days(rx(1, "2026-10-20", 30), rx(2, "2026-11-15", 30)), ("2026-12-19", 4))

    def test_days_carry_over_capped_at_the_new_fills_days(self):   # a 90-day fill, then a 30-day replacement
        self.assertEqual(self.days(rx(1, "2026-11-01", 90), rx(2, "2026-11-10", 30)), ("2027-01-09", 30))

    def test_days_a_gap_restarts_at_the_later_fill(self):
        self.assertEqual(self.days(rx(1, "2026-08-01", 30), rx(2, "2026-10-01", 30)), ("2026-10-31", 0))

    def test_days_usual_supply_for_a_fill_without_one(self):
        self.assertEqual(self.days(rx(1, "2026-11-16"), usual=28), ("2026-12-14", 0))
        self.assertIsNone(self.days(rx(1, "2026-11-16", None, "30 TAB")))

    def test_days_a_fill_400_days_before_the_latest_still_carries(self):   # the window's edge, inclusive
        self.assertEqual(self.days(rx(1, "2025-01-09", 400), rx(2, "2026-02-10", 30)), ("2026-03-15", 3))

    def test_early_refill_reports_carried_days(self):   # #1960
        e = supply.count(med([rx(1, "2026-10-20", 30), rx(2, "2026-11-15", 30)]), [], [], T)
        self.assertEqual((e["basis"], e["end"], e["carried"]), ("days", "2026-12-19", 4))
        one = supply.count(med([rx(1, "2026-10-20", 30), rx(2, "2026-11-18", 30)]), [], [], T)
        self.assertEqual((one["end"], one["carried"]), ("2026-12-19", 1))
        capped = supply.count(med([rx(1, "2026-11-01", 90), rx(2, "2026-11-10", 30)]), [], [], T)
        self.assertEqual((capped["end"], capped["carried"]), ("2027-01-09", 30))
        self.assertNotIn("carried", supply.count(med([rx(1, "2026-11-16", 30)]), [], [], T), "single fill: nothing carried")
        self.assertNotIn("carried", supply.count(med([rx(1, "2026-08-01", 30), rx(2, "2026-10-01", 30)]), [], [], T), "gap: nothing carried")
        units_win = supply.count(med([rx(1, "2026-10-20", 30), rx(2, "2026-11-15", 30, "30 TAB")]), self.TWICE, [], T)
        self.assertEqual(units_win["basis"], "units")
        self.assertNotIn("carried", units_win, "units basis shown: carried applies to the days basis")

    TWICE = [line(["08:00", "20:00"], 1, "tablets", "2026-11-01")]

    def units(self, fills, lines, doses=(), **kw):
        b = supply.units_basis(supply.merge_fills(fills), lines, MED, list(doses), T, **kw)
        return b and (b["end"], b["left"], b["unit"])

    def test_units_sixty_tablets_at_two_a_day(self):
        self.assertEqual(self.units([rx(1, "2026-11-20", None, "60 TAB")], self.TWICE), ("2026-12-20", 20.0, "tablet"))

    def test_units_in_another_unit_none(self):
        self.assertIsNone(self.units([rx(1, "2026-11-20", None, "60 mL")], self.TWICE))
        self.assertIsNone(self.units([rx(1, "2026-11-20", None, "60 TAB")], []), "no schedule line: Ruling 2")
        self.assertIsNone(self.units([rx(1, "2026-11-20", None, "60 TAB")], [line(["08:00"], None, "", "2026-11-01")]), "no amount: Ruling 3")

    def test_units_an_extra_dose_logged_shortens_a_skipped_one_doesnt_lengthen(self):
        extra = {"t": "2026-12-01T12:00", "status": "taken", "amount": 3, "unit": "tablets"}
        self.assertEqual(self.units([rx(1, "2026-11-20", None, "60 TAB")], self.TWICE, [extra]), ("2026-12-19", 19.0, "tablet"))
        skip = {"t": "2026-12-01T08:00", "status": "skipped", "amount": 1, "unit": "tablets"}
        self.assertEqual(self.units([rx(1, "2026-11-20", None, "60 TAB")], self.TWICE, [skip]), ("2026-12-20", 20.0, "tablet"))

    def test_units_a_dose_change_by_the_schedule(self):
        lines = [line(["08:00"], 1, "tablets", "2026-11-01", until="2026-11-30"), line(["08:00", "20:00"], 1, "tablets", "2026-12-01")]
        self.assertEqual(self.units([rx(1, "2026-11-20", None, "60 TAB")], lines), ("2026-12-25", 31.0, "tablet"))

    def test_units_a_paused_line_counts_nothing(self):
        self.assertEqual(self.units([rx(1, "2026-11-20", None, "60 TAB")], [line(["08:00"], 1, "tablets", "2026-11-01", paused=True)]),
                         (None, 60.0, "tablet"))

    def test_units_a_count_resets_the_balance_at_its_days_start(self):
        c = [{"day": "2026-12-05", "amount": 12, "unit": "tablets"}, {"day": "2026-12-11", "amount": 500, "unit": "tablets"}]
        b = supply.units_basis(supply.merge_fills([rx(1, "2026-11-20", None, "60 TAB")]), self.TWICE, MED, [], T, counts=c)
        self.assertEqual((b["end"], b["left"], b["from"]), ("2026-12-11", 2.0, {"t": "2026-12-05", "kind": "count"}))

    def test_units_as_needed_says_whats_left_and_no_end(self):
        lines = [line([], None, "", "2026-11-01", asneeded=True, dose={"amount": 1, "unit": "puffs"})]
        doses = [{"t": f"2026-11-0{d}T09:00", "status": "taken", "amount": None, "unit": ""} for d in (2, 3, 4)]
        self.assertEqual(self.units([rx(1, "2026-11-01", None, "200 {actuat}")], lines, doses), (None, 197.0, "puff"))

    def test_units_a_line_from_the_year_one_walks_from_the_fill(self):   # bounded: from the chain's start
        self.assertEqual(self.units([rx(1, "2026-11-20", None, "60 TAB")], [line(["08:00", "20:00"], 1, "tablets", "0001-01-01")]),
                         ("2026-12-20", 20.0, "tablet"))

    def test_units_the_phones_count_unit_is_said_not_counted(self):
        phone = {"t": "2026-12-01T12:00", "status": "taken", "amount": 1, "unit": "count"}
        b = supply.units_basis(supply.merge_fills([rx(1, "2026-11-20", None, "60 TAB")]), self.TWICE, MED, [phone], T)
        self.assertEqual((b["left"], b["other_unit"]), (20.0, True))

    def test_units_an_early_refill_carries_at_most_its_own_quantity(self):   # Ruling 5
        self.assertEqual(self.units([rx(1, "2026-11-01", None, "120 TAB"), rx(2, "2026-11-20", None, "30 TAB")], self.TWICE),
                         ("2026-12-20", 20.0, "tablet"), "82 left on Nov 20, 30 of them carried")

    def test_units_a_later_fill_without_a_quantity_leaves_no_units_basis(self):
        self.assertIsNone(self.units([rx(1, "2026-11-01", None, "60 TAB"), rx(2, "2026-11-20", 30)], self.TWICE))
        self.assertEqual(self.units([rx(1, "2026-11-20", 30)], self.TWICE, usual_qty={"amount": 60, "unit": "tablets"}),
                         ("2026-12-20", 20.0, "tablet"), "the person's usual quantity stands in")

    def test_units_ran_out_before_today(self):
        self.assertEqual(self.units([rx(1, "2026-11-20", None, "10 TAB")], self.TWICE), ("2026-11-25", 0, "tablet"))

    def test_units_counted_from_over_800_days_ago_none(self):   # the walk stays bounded
        self.assertIsNone(self.units([rx(1, "2024-08-01", None, "60 TAB")], [line(["08:00"], 1, "tablets", "2024-08-01", paused=True)]))
        self.assertEqual(self.units([rx(1, "2024-10-01", None, "60 TAB")], [line(["08:00"], 1, "tablets", "2024-08-01", paused=True)]),
                         (None, 60.0, "tablet"))

    def test_the_earlier_end_shown_and_the_other_kept(self):
        e = supply.count(med([rx(1, "2026-11-20", 45, "60 TAB")]), self.TWICE, [], T)
        self.assertEqual((e["basis"], e["end"], e["days_left"], e["left"], e["unit"], e["other"]["basis"], e["other"]["end"]),
                         ("units", "2026-12-20", 10, 20.0, "tablet", "days", "2027-01-04"))

    def test_the_estimates_keys(self):
        e = supply.count(med([rx(1, "2026-11-20", 45, "60 TAB", pharmacy="Corner Pharmacy")]), self.TWICE, [], T)
        self.assertEqual(sorted(e), sorted(["key", "name", "basis", "end", "days_left", "left", "unit", "fill", "low", "ended", "lead",
                                            "other", "notes", "why_none", "remind", "off"]))
        self.assertEqual((e["key"], e["name"], e["lead"], e["fill"], e["other"]),
                         ("fictorin", "Fictorin 10 mg tablet", 7,
                          {"t": "2026-11-20", "supply": 45, "quantity": "60 TAB", "ids": [1], "pharmacies": ["Corner Pharmacy"]},
                          {"basis": "days", "end": "2027-01-04", "left": None, "unit": None}))

    def test_a_tie_goes_to_the_days_basis(self):   # Ruling 11
        e = supply.count(med([rx(1, "2026-11-20", 30, "60 TAB")]), self.TWICE, [], T)
        self.assertEqual((e["basis"], e["end"], e["left"], e["other"]["basis"]), ("days", "2026-12-20", 20.0, "units"))

    def test_low_at_exactly_the_lead(self):
        self.assertTrue(supply.count(med([rx(1, "2026-11-17", 30)]), [], [], T)["low"], "7 days left, lead 7")
        self.assertFalse(supply.count(med([rx(1, "2026-11-18", 30)]), [], [], T)["low"], "8 days left")
        self.assertFalse(supply.count(med([rx(1, "2026-11-17", 30)]), [], [], T, own={"lead": 3})["low"])

    def test_ended_after_thirty_days(self):
        e30, e31 = (supply.count(med([rx(1, t, 30)]), [], [], T) for t in ("2026-10-11", "2026-10-10"))
        self.assertEqual([(e["days_left"], e["ended"], e["low"]) for e in (e30, e31)], [(-30, False, True), (-31, True, False)])

    def test_why_none(self):
        self.assertEqual(supply.count(med([]), [], [], T)["why_none"], "No fill in the records")
        self.assertEqual(supply.count(med([rx(1, "2026-11-20", 30, void="denied")]), [], [], T)["why_none"], "No fill in the records")
        e = supply.count(med([rx(1, "2026-11-20")]), [], [], T)
        self.assertEqual((e["basis"], e["end"], e["why_none"]), ("none", None, "The fills don't give a days' supply or quantity"))

    def test_notes_for_a_dose_change_after_the_fill(self):
        e = supply.count(med([rx(1, "2026-11-16", 30)], changes=[{"t": "2026-12-02", "from": "a", "to": "b", "id": 9}]), [], [], T)
        self.assertEqual(e["notes"], [{"code": "dose_changed", "t": "2026-12-02", "by": "records"}])
        lines = [line(["08:00"], 1, "tablets", "2026-11-01", until="2026-11-30"), line(["08:00", "20:00"], 1, "tablets", "2026-12-01")]
        self.assertIn({"code": "dose_changed", "t": "2026-12-01", "by": "schedule"}, supply.count(med([rx(1, "2026-11-20", 30)]), lines, [], T)["notes"])

    def test_notes_a_schedule_line_changed_after_the_fill_and_another_unit(self):
        changed = datetime(2026, 12, 3, 12, 0).timestamp()
        e = supply.count(med([rx(1, "2026-11-20", 30, "60 TAB")]), [line(["08:00", "20:00"], 1, "tablets", "2026-11-01", changed=changed)],
                         [{"t": "2026-12-01T12:00", "status": "taken", "amount": 1, "unit": "count"}], T)
        self.assertEqual(e["notes"], [{"code": "dose_changed", "t": "2026-12-03", "by": "schedule"}, {"code": "units_other"}])
        before = supply.count(med([rx(1, "2026-11-20", 30)], changes=[{"t": "2026-11-20", "from": "a", "to": "b", "id": 9}]),
                              [line(["08:00"], 1, "tablets", "2026-11-01", changed=datetime(2026, 11, 19, 12, 0).timestamp())], [], T)
        self.assertEqual(before["notes"], [], "changes on or before the fill's day")

    def test_own_numbers_and_off(self):
        e = supply.count(med([rx(1, "2026-11-16")]), [], [], T, own={"usual_days": 30, "remind": True})
        self.assertEqual((e["basis"], e["end"], e["remind"]), ("days", "2026-12-16", True))
        off = supply.count(med([rx(1, "2026-11-16", 30)]), [], [], T, own={"off": True})
        self.assertEqual((off["off"], off["basis"], off["end"], off["low"]), (True, "none", None, False))

    def test_a_count_is_said_as_the_basis(self):
        c = [{"day": "2026-12-05", "amount": 12, "unit": "tablets"}]
        e = supply.count(med([rx(1, "2026-11-20", 30, "60 TAB")]), self.TWICE, [], T, own={"counts": c})
        self.assertEqual((e["basis"], e["end"]), ("count", "2026-12-11"))
        self.assertEqual(e["fill"]["t"], "2026-11-20", "the latest fill before the count")

    ONCE = [line(["08:00"], 1, "tablets", "2026-09-01")]

    def test_a_count_on_or_after_the_latest_fill_is_shown_over_a_days_supply_that_ended(self):   # #1961
        c = [{"day": "2026-12-18", "amount": 90, "unit": "tablets"}]
        for fill in ("2026-11-16", "2026-10-01"):   # the days' supply ended 2 days before, and more than 30
            e = supply.count(med([rx(1, fill, 30, "30 TAB")]), self.ONCE, [], date(2026, 12, 18), own={"counts": c})
            self.assertEqual((e["basis"], e["end"], e["low"], e["ended"], e["left"]), ("count", "2027-03-18", False, False, 90.0), fill)
            self.assertEqual(e["other"]["basis"], "days", "the days basis kept as the other")

    def test_an_as_needed_count_on_or_after_the_fill_is_shown_with_no_end(self):   # #1961
        lines = [line([], None, "", "2026-11-01", asneeded=True, dose={"amount": 1, "unit": "puffs"})]
        c = [{"day": "2026-12-05", "amount": 150, "unit": "puffs"}]
        e = supply.count(med([rx(1, "2026-12-01", 30, "200 {actuat}")]), lines, [], T, own={"counts": c})
        self.assertEqual((e["basis"], e["end"], e["low"]), ("count", None, False))

    def test_a_fill_after_the_count_is_compared_as_before(self):   # #1961
        c = [{"day": "2026-12-05", "amount": 90, "unit": "tablets"}]
        e = supply.count(med([rx(1, "2026-11-16", 30, "30 TAB"), rx(2, "2026-12-08", 5, "30 TAB")]), self.ONCE, [], date(2026, 12, 10), own={"counts": c})
        self.assertEqual((e["basis"], e["end"]), ("days", "2026-12-18"), "the earlier end wins: the fill came after the count")

    def test_a_count_before_the_latest_fill_changes_nothing(self):   # #1961
        c = [{"day": "2026-12-01", "amount": 90, "unit": "tablets"}]
        e = supply.count(med([rx(1, "2026-12-05", 5, "30 TAB")]), self.ONCE, [], date(2026, 12, 10), own={"counts": c})
        self.assertEqual((e["basis"], e["end"]), ("days", "2026-12-10"), "the earlier end wins")

    def test_two_strengths_filled_the_same_day_are_one_fill(self):   # Ruling 6: errs early, never 60 days from 30
        got = supply.merge_fills([rx(1, "2026-11-01", 30, "60 TAB"), rx(2, "2026-11-01", 30, "30 TAB")])
        self.assertEqual([(f["ids"], f["supply"], f["quantity"], f["qty"]) for f in got], [([1, 2], 30, "30 TAB", (30.0, "tablet"))],
                         "the smaller quantity kept")
        self.assertEqual(self.days(rx(1, "2026-11-01", 30, "30 TAB"), rx(2, "2026-11-01", 30, "60 TAB")), ("2026-12-01", 0))
        mixed = supply.merge_fills([rx(1, "2026-11-01", 30, "30 TAB"), rx(2, "2026-11-01", 30, "150 mL")])
        self.assertEqual([(f["ids"], f["qty"]) for f in mixed], [([1, 2], None)], "units not comparable: no quantity")
        self.assertEqual(len(supply.merge_fills([rx(1, "2026-11-01", 30, "30 TAB"), rx(2, "2026-11-02", 30, "60 TAB")])), 2,
                         "another day: a fill of its own")

    def test_the_shown_fill_is_the_one_the_balance_ends_on(self):   # two fills the same day, supplies apart
        e = supply.count(med([rx(1, "2026-11-20", 30, "30 TAB"), rx(2, "2026-11-20", 90, "60 TAB")]), self.TWICE, [], T)
        self.assertEqual((e["basis"], e["end"], e["fill"]["ids"]), ("units", "2027-01-04", [2]))

    def test_units_a_count_the_same_day_as_a_fill_wins(self):   # the count is after the fill came
        c = [{"day": "2026-12-05", "amount": 12, "unit": "tablets"}]
        b = supply.units_basis(supply.merge_fills([rx(1, "2026-12-05", None, "60 TAB")]), self.TWICE, MED, [], T, counts=c)
        self.assertEqual((b["end"], b["left"], b["from"]), ("2026-12-11", 2.0, {"t": "2026-12-05", "kind": "count"}))

    def test_units_days_without_a_dose_are_walked_past(self):   # a Mondays-only line; today is a Thursday
        self.assertEqual(self.units([rx(1, "2026-12-10", None, "2 TAB")], [line(["08:00"], 1, "tablets", "2026-11-01", days=["mo"])]),
                         ("2026-12-28", 2.0, "tablet"))

    def test_units_todays_logged_doses_count_ahead(self):
        today = {"t": "2026-12-10T09:00", "status": "taken", "amount": 5, "unit": "tablets"}
        self.assertEqual(self.units([rx(1, "2026-11-20", None, "60 TAB")], self.TWICE, [today]), ("2026-12-18", 20.0, "tablet"))

    def test_notes_only_for_schedule_changes_by_today(self):
        n = lambda *ls: [x for x in supply.count(med([rx(1, "2026-11-20", 30)]), list(ls), [], T)["notes"] if x["by"] == "schedule"]
        self.assertEqual(n(line(["08:00"], 1, "tablets", "2026-12-10")), [{"code": "dose_changed", "t": "2026-12-10", "by": "schedule"}])
        self.assertEqual(n(line(["08:00"], 1, "tablets", "2026-12-11")), [], "a line from tomorrow")
        self.assertEqual(n(line(["08:00"], 1, "tablets", "2026-11-01", until="2026-12-09")),
                         [{"code": "dose_changed", "t": "2026-12-10", "by": "schedule"}])
        self.assertEqual(n(line(["08:00"], 1, "tablets", "2026-11-01", until="2026-12-10")), [], "ends today: the change is tomorrow")

    def test_no_words_of_advice(self):
        bad = re.compile(r"\btake\b|should|must|need to|overdue|missed|refill now|\bdue\b", re.I)
        self.assertEqual([w for w in [*supply.WORDS.values(), *supply.FEED.values()] if bad.search(w)], [])

    def test_it_reads_no_clock(self):   # today is always given (server/clock.py through the caller)
        with open(os.path.join(ROOT, "server", "supply.py"), encoding="utf-8") as f:
            src = f.read()
        self.assertEqual([x for x in ("date.today(", "datetime.now(", "time.time(", "clock.now", "clock.today", "clock.time") if x in src], [])

    def test_the_feeds_day(self):   # refill 6: lead days before the end, or today once they've begun; none past the end
        e = lambda **k: {"end": "2026-12-20", "lead": 7, "remind": True, "off": False, **k}   # noqa: E731
        self.assertEqual(supply.remind_day(e(), T), date(2026, 12, 13))
        self.assertEqual(supply.remind_day(e(lead=3), T), date(2026, 12, 17), "the medication's own days before")
        self.assertEqual(supply.remind_day(e(end="2026-12-15"), T), T, "its days before begun: today")
        self.assertEqual(supply.remind_day(e(end="2026-12-10"), T), T, "it ends today")
        for x in (e(end="2026-12-09"), e(end=None), e(remind=False), e(off=True), e(end="soon")):
            self.assertIsNone(supply.remind_day(x, T), x)

    def test_the_feeds_words(self):   # refill 6: generic unless Full; Full names it as kept, its end day
        e = {"name": "Fictorin\u202e 10 mg\ntablet", "end": "2026-12-20"}
        self.assertEqual(supply.feed_said(e, False), "Sanguity refill")
        self.assertEqual(supply.feed_said(e, True), "Supply: Fictorin 10 mg tablet, counted to 2026-12-20")
        self.assertEqual(supply.feed_said({"name": " \u202e ", "end": "2026-12-20"}, True), "Sanguity refill", "no name: the generic words")
        # (an imported file's name) control characters left out, as an iCalendar text may hold none: a feed a calendar app takes
        self.assertEqual(supply.feed_said({"name": "Fict\x07orin\x00 10 mg\x1b\x85tablet\x7f", "end": "2026-12-20"}, True),
                         "Supply: Fictorin 10 mg tablet, counted to 2026-12-20")

    def test_clean_name(self):   # refill 7: feed_said's cleaning, shared with Say which medication
        self.assertEqual(supply.clean_name("Fic\u202etorin\x07  10 mg\n\ttablet\x00"), "Fictorin 10 mg tablet")
        self.assertEqual(supply.clean_name(None), "")
        self.assertEqual(supply.clean_name(" \u202e\x1b "), "")


def ev(i, t, k, title):
    return {"id": i, "t": t, "k": k, "title": title, "sub": "Pharmacy fill" if k == "rx" else ""}


DATA = {"built": "2026-12-01T00:00:00+00:00", "source": "fictional meds",
        "events": [ev(1, "2026-01-05", "med", "Fictorin 10 mg tablet"), ev(2, "2026-11-20", "rx", "FICTORIN 10MG TAB"),
                   ev(3, "2026-11-21", "rx", "FICTORIN 10MG TAB"),
                   ev(4, "2026-01-05", "med", "Examplomab 2 mg"), ev(5, "2026-05-01", "med", "Examplomab 2 mg"),
                   ev(6, "2026-03-01", "rx", "EXAMPLOMAB 2MG"),
                   ev(7, "2026-01-05", "med", "Sampladol 5 mg tablet"),
                   ev(8, "2026-11-01", "rx", "OTHERIN 1MG TAB"),
                   ev(9, "2026-01-05", "med", "Hidamol 1 mg tablet"), ev(10, "2026-11-25", "rx", "HIDAMOL 1MG TAB")],
        "details": {"1": {"type": "med", "instructions": "One tablet by mouth, morning and evening"},
                    "2": {"type": "med", "daysSupply": 45, "quantity": "60 TAB", "pharmacy": "Corner Pharmacy"},
                    "3": {"type": "claim", "status": "Paid", "daysSupply": "45", "provider": "Corner Pharmacy"},
                    "4": {"type": "med", "instructions": "One by mouth"},
                    "5": {"type": "med", "instructions": "One by mouth", "status": "Discontinued", "end": "2026-06-01"},
                    "6": {"type": "claim", "status": "Paid", "daysSupply": 30},
                    "7": {"type": "med", "instructions": "One tablet when needed"},
                    "8": {"type": "claim", "status": "Denied", "daysSupply": 30},
                    "9": {"type": "med", "instructions": "One tablet daily"},
                    "10": {"type": "claim", "status": "Paid", "daysSupply": 30}},
        "labs": [], "costs": []}


def client():
    return TestClient(main.app, base_url="http://testserver")


class Profile(unittest.TestCase):
    """estimate(): each current medication of a profile, from its served records, schedule and doses logged."""
    @classmethod
    def setUpClass(cls):
        cls.ctx = client().__enter__()
        db = dbm.connect()
        cls.uid = {n: accounts.create(db, n, password=pw)[0] for n, pw in PW.items()}
        cls.pid = prof.create_profile(db, "Mira Example (fictional)", owner_id=cls.uid["robin"])
        db.execute("INSERT INTO memberships(user_id, profile_id, role) VALUES(?, ?, 'editor')", (cls.uid["lee"], cls.pid))
        with dbm.transaction(db):
            records.store(db, cls.pid, DATA, "dataset")
            med_reminders.add(db, cls.pid, {"id": cls.uid["robin"], "username": "robin"},
                              {"med": "fictorin", "name": "Fictorin",
                               **med_reminders.line(["08:00", "20:00"], [{"amount": 1, "unit": "tablets"}] * 2, list(med_reminders.DAYS),
                                                    "2026-11-01", None), "tz": ""})
        db.close()
        cls.c = client()
        assert cls.c.post("/api/login", json={"username": "lee", "password": PW["lee"]}, headers=H).status_code == 200
        r = cls.c.put(f"/api/profiles/{cls.pid}/medications/hidden", json={"key": "hidamol", "hidden": True}, headers=H)
        assert r.status_code == 200, r.text

    @classmethod
    def tearDownClass(cls):
        cls.ctx.__exit__(None, None, None)

    def setUp(self):
        db = dbm.connect()
        with dbm.transaction(db):
            db.execute("DELETE FROM med_doses")
            records._bump(db, self.pid)   # the served records are kept by their revision
        db.close()

    def test_only_current_medications_counted(self):
        db = dbm.connect()
        got = supply.estimate(db, self.pid, T, phone_doses=[])
        self.assertEqual(sorted(got), ["fictorin", "sampladol"], "stopped, hidden and a denied claim alone: none")
        f = got["fictorin"]
        self.assertEqual((f["basis"], f["end"], f["left"], f["fill"]["ids"].__len__(), f["other"]["end"]),
                         ("units", "2026-12-20", 20.0, 2, "2027-01-04"))
        self.assertEqual(got["sampladol"]["why_none"], "No fill in the records")

    def test_doses_typed_and_from_the_phone(self):
        db = dbm.connect()
        with dbm.transaction(db):
            med_log.add(db, self.pid, {"id": self.uid["lee"], "username": "lee"},
                        {"med": "fictorin", "name": "Fictorin", "t": "2026-12-01T12:00", "status": "taken", "note": "", "slot": None,
                         "amount": 3, "unit": "tablets"})
        phone = [{"t": "2026-12-02T12:00", "name": "Fictorin 10 mg tablet", "status": "taken", "amount": 4, "unit": "tablet", "dose": "4 tablet", "app": "phone"}]
        self.assertEqual(supply.estimate(db, self.pid, T, phone_doses=phone)["fictorin"]["left"], 17.0)
        self.assertEqual(supply.estimate(db, self.pid, T)["fictorin"]["left"], 19.0, "no watch file: none from the phone")

    def test_a_phones_dose_of_an_amount_past_any_number(self):
        """(phone mode; a server's stops at it, tests/test_server_unchanged.py) The count is as with no watch file."""
        db = dbm.connect()
        want = supply.estimate(db, self.pid, T, phone_doses=[])
        sent = {"med_doses": [["2026-12-02T12:00:00Z", "Fictorin 10 mg tablet", "taken", 10 ** 400, "tablet"]]}
        with mock.patch.object(watch_store, "load", lambda db, pid: sent), mock.patch.object(config, "PHONE", True):   # weakened: config.PHONE is the switch under test, read at call time
            self.assertEqual(supply.estimate(db, self.pid, T), want)

    def test_inside_a_transaction_it_reads_afresh(self):
        db = dbm.connect()
        with dbm.transaction(db):
            self.assertIn("fictorin", supply.estimate(db, self.pid, T, phone_doses=[]))

    def test_own_numbers_by_key(self):
        db = dbm.connect()
        got = supply.estimate(db, self.pid, T, phone_doses=[], own={"fictorin": {"off": True}})
        self.assertEqual((got["fictorin"]["off"], got["fictorin"]["basis"], got["sampladol"]["off"]), (True, "none", False))

    # ---------------------------------------------------------------- the supply settings it reads (med_supply, refill 3)

    def kept(self, **body):
        """A supply row for fictorin, put by lee; taken out again after the test."""
        db = dbm.connect()
        with dbm.transaction(db):
            rid = med_supply.put(db, self.pid, {"id": self.uid["lee"], "username": "lee"},
                                 med_supply.clean({"med": "fictorin", "name": "Fictorin 10 mg tablet", **body}))
        db.close()
        self.addCleanup(self.no_supply)
        return rid

    def no_supply(self):
        db = dbm.connect()
        with dbm.transaction(db):
            db.execute("DELETE FROM med_supply")
            records._bump(db, self.pid)
        db.close()

    def test_supply_settings_are_sealed_and_one_a_medication(self):
        rid = self.kept(usual_days=30, counts=[{"day": "2026-12-01", "amount": 12, "unit": "tablets"}])
        db = dbm.connect()
        self.addCleanup(db.close)
        row = db.execute("SELECT body, created_name, changed FROM med_supply WHERE id=?", (rid,)).fetchone()
        self.assertTrue(row["body"].startswith(crypto.FIELD), "sealed at rest")
        self.assertEqual((row["created_name"], row["changed"]), ("lee", None))
        with dbm.transaction(db):
            again = med_supply.put(db, self.pid, {"id": self.uid["robin"], "username": "robin"},
                                   med_supply.clean({"med": "fictorin", "name": "Fictorin 10 mg tablet", "usual_days": 45}))
        self.assertEqual(again, rid, "one row a medication: changed, not added")
        (x,) = med_supply.listing(db, self.pid)
        self.assertEqual(set(x), {"id", "med", "name", "usual_days", "usual_qty", "counts", "lead", "remind", "off",
                                  "by", "at", "changed", "changed_by", "rev"})
        self.assertEqual({k: x[k] for k in ("id", "med", "usual_days", "counts", "lead", "remind", "off", "by", "changed_by")},
                         {"id": rid, "med": "fictorin", "usual_days": 45, "counts": [], "lead": None, "remind": False, "off": False,
                          "by": "lee", "changed_by": "robin"})
        self.assertTrue(isinstance(x["changed"], int) and len(x["rev"]) == 20)
        self.assertEqual(med_supply.find(db, self.pid, "fictorin")[0]["id"], rid)
        self.assertIsNone(med_supply.find(db, self.pid, "sampladol"))

    def test_a_key_rotation_seals_them_again(self):   # key rotation and the start-up seal go through atrest.FIELDS
        self.kept(usual_days=30)
        db = dbm.connect()
        self.addCleanup(db.close)
        plain = lambda: [{k: v for k, v in x.items() if k != "rev"} for x in med_supply.listing(db, self.pid)]   # noqa: E731
        before, listed = db.execute("SELECT body FROM med_supply").fetchone()[0], plain()
        crypto.add_key(config.KEY_FILE); crypto.keyring.reset(); crypto.keyring.load()   # noqa: E702
        atrest.seal_everything(db)
        self.assertNotEqual(db.execute("SELECT body FROM med_supply").fetchone()[0], before, "sealed again under the new key")
        self.assertEqual(plain(), listed)
        db.execute("UPDATE med_supply SET body=?", (json.dumps({"med": "fictorin", "name": "Plain before (fictional)", "counts": []}),))
        atrest.seal_everything(db)
        self.assertTrue(db.execute("SELECT body FROM med_supply").fetchone()[0].startswith(crypto.FIELD), "a plain one sealed at start-up")
        self.assertEqual(med_supply.listing(db, self.pid)[0]["name"], "Plain before (fictional)")

    def test_the_records_list_them_only_when_there_are_some(self):   # refill 3: the records' "supply"
        db = dbm.connect()
        self.addCleanup(db.close)
        self.assertNotIn("supply", json.loads(records.served(db, self.pid)))
        rid = self.kept(usual_days=30)
        served = json.loads(records.served(db, self.pid))
        self.assertEqual([(x["id"], x["med"], x["usual_days"], x["by"]) for x in served["supply"]], [(rid, "fictorin", 30, "lee")])
        with dbm.transaction(db):
            self.assertEqual(records.assemble(db, self.pid, raw=True)["supply"], med_supply.listing(db, self.pid))

    def test_an_imports_supply_is_never_kept_with_it(self):   # records.SERVED: an export's goes back by export.restore
        from server import preview
        self.assertIn("supply", records.SERVED)
        data = {"events": [], "details": {}, "labs": [], "costs": [], "supply": [{"med": "fictorin", "usual_days": 30}]}
        self.assertEqual(preview._meta_lists(data), {}, "never a profile-wide list of the import")
        db = dbm.connect()
        self.addCleanup(db.close)
        pid = prof.create_profile(db, "Imported supply (fictional)", owner_id=self.uid["robin"])
        with dbm.transaction(db):
            records.store(db, pid, data, "dataset")
        self.assertNotIn("supply", json.loads(records.served(db, pid)))
        prof.delete_profile(db, pid)

    def test_the_profiles_days_before_then_a_medications_own(self):   # refill 3: meds.refillLead, then med_supply's lead
        db = dbm.connect()
        self.addCleanup(db.close)
        f = supply.estimate(db, self.pid, T, phone_doses=[])["fictorin"]
        self.assertEqual((f["lead"], f["days_left"], f["low"]), (7, 10, False))
        r = self.c.put(f"/api/profiles/{self.pid}/settings/meds.refillLead", json={"value": 61}, headers=H)
        self.assertEqual(r.status_code, 400, r.text)
        r = self.c.put(f"/api/profiles/{self.pid}/settings/meds.refillLead", json={"value": 10}, headers=H)   # lee, an editor
        self.assertEqual((r.status_code, r.json()["meds"]["refillLead"]), (200, 10), r.text)
        self.addCleanup(settings.clear, db, [supply.LEAD_SETTING], "profile", self.pid)
        row = db.execute("SELECT value, sealed FROM settings WHERE key=? AND profile_id=?", (supply.LEAD_SETTING, self.pid)).fetchone()
        self.assertEqual((row["value"], json.loads(crypto.dec(row["sealed"]))), (None, 10), "sealed at rest")
        f = supply.estimate(db, self.pid, T, phone_doses=[])["fictorin"]
        self.assertEqual((f["lead"], f["low"]), (10, True), "ten days left: running low at ten")
        self.assertEqual(supply.estimate(db, self.pid, T, phone_doses=[], lead=3)["fictorin"]["lead"], 3, "a caller's own wins")
        self.kept(lead=3)
        f = supply.estimate(db, self.pid, T, phone_doses=[])["fictorin"]
        self.assertEqual((f["lead"], f["low"]), (3, False), "the medication's own over the profile's")

    def test_own_numbers_from_the_records(self):   # refill 3: none given, the records' "supply" by key
        self.kept(off=True)
        db = dbm.connect()
        self.addCleanup(db.close)
        got = supply.estimate(db, self.pid, T, phone_doses=[])
        self.assertEqual((got["fictorin"]["off"], got["fictorin"]["basis"], got["sampladol"]["off"]), (True, "none", False))
        with dbm.transaction(db):   # put together afresh inside one (refill 4's writes count after their commit instead)
            self.assertTrue(supply.estimate(db, self.pid, T, phone_doses=[])["fictorin"]["off"])


# ---------------------------------------------------------------- step SUP (schema version 70, refill 3)

SUP = next(i for i, s in enumerate(dbm.SCHEMA) if "CREATE TABLE med_supply" in s)   # its own step


def built(upto):
    """An in-memory database built step by step through SCHEMA[:upto], as tests/test_visitprep.py:83-89 does."""
    db = sqlite3.connect(":memory:", isolation_level=None)
    db.execute("PRAGMA foreign_keys=ON")
    for v, sql in enumerate(dbm.SCHEMA[:upto], start=1):
        db.executescript("BEGIN;" + sql + f"PRAGMA user_version={v};COMMIT;")
    return db


class Schema(unittest.TestCase):
    """Step SUP (refill 3, #1667): the table, its links and index, sealed, an upgrade, what a deletion takes."""
    def test_the_table_its_links_and_index(self):
        self.assertEqual(SUP + 1, 70, "step 70, as the lead assigned (renumbered at rebase if another lands first)")
        db = built(len(dbm.SCHEMA))
        self.assertEqual([r[1] for r in db.execute("PRAGMA table_info(med_supply)")],
                         ["id", "profile_id", "body", "created_by", "created_name", "created", "changed_by", "changed_name", "changed"])
        self.assertEqual(sorted((r[3], r[2], r[6]) for r in db.execute("PRAGMA foreign_key_list(med_supply)")),
                         [("changed_by", "users", "SET NULL"), ("created_by", "users", "SET NULL"), ("profile_id", "profiles", "CASCADE")])
        self.assertEqual(db.execute("SELECT tbl_name FROM sqlite_master WHERE type='index' AND name='med_supply_profile'").fetchone(),
                         ("med_supply",))
        self.assertIn("AUTOINCREMENT", db.execute("SELECT sql FROM sqlite_master WHERE name='med_supply'").fetchone()[0],
                      "ids never given again (#588)")
        self.assertIn(("med_supply", "id", "body"), atrest.FIELDS)

    def test_an_upgrade_from_the_step_before_keeps_every_row(self):
        db = built(SUP)
        x = db.execute
        x("INSERT INTO users(id, username, pw_hash, created) VALUES(3, 'ines', 'h', 1)")
        x("INSERT INTO profiles(id, name, created) VALUES(2, 'Fictional', 1)")
        x("INSERT INTO followups(id, profile_id, body, created_by, created_name, created) VALUES(5, 2, 'f', 3, 'ines', 1)")
        dbm.upgrade(db)
        self.assertEqual(x("PRAGMA user_version").fetchone()[0], len(dbm.SCHEMA))
        self.assertEqual(x("SELECT profile_id, body FROM followups WHERE id=5").fetchone(), (2, "f"))
        self.assertEqual(x("SELECT COUNT(*) FROM med_supply").fetchone()[0], 0)
        self.assertEqual(x("PRAGMA foreign_key_check").fetchall(), [])

    def test_a_profile_takes_its_rows_an_account_leaves_them(self):
        db = built(len(dbm.SCHEMA))
        x = db.execute
        x("INSERT INTO users(id, username, pw_hash, created) VALUES(3, 'ines', 'h', 1)")
        x("INSERT INTO profiles(id, name, created) VALUES(1, 'P1 (fictional)', 1), (2, 'P2 (fictional)', 1)")
        for pid in (1, 2):
            x("INSERT INTO med_supply(profile_id, body, created_by, created_name, created) VALUES(?, 'b', 3, 'ines', 1)", (pid,))
        x("DELETE FROM users WHERE id=3")
        self.assertEqual(x("SELECT profile_id, created_by, created_name FROM med_supply ORDER BY id").fetchall(),
                         [(1, None, "ines"), (2, None, "ines")], "an account's deletion leaves them, its name kept")
        x("DELETE FROM profiles WHERE id=1")
        self.assertEqual([r[0] for r in x("SELECT profile_id FROM med_supply")], [2], "a profile's takes its own")


class Clean(unittest.TestCase):
    """med_supply.clean() (refill 3): a medication's supply settings as kept, or SupplyError in SAYS' words."""
    def test_as_kept(self):
        got = med_supply.clean({"med": "fictorin", "name": "  Fictorin  10 mg ", "usual_days": 30.0,
                                "usual_qty": {"amount": 60, "unit": " tablets "}, "lead": 5, "remind": True, "off": "yes",
                                "counts": [{"day": "2026-12-05", "amount": 0, "unit": "tablets"},
                                           {"day": "2026-12-01", "amount": 12.5, "unit": "tablets"}], "id": 9, "by": "x"})
        self.assertEqual(got, {"med": "fictorin", "name": "Fictorin 10 mg", "usual_days": 30, "usual_qty": {"amount": 60.0, "unit": "tablets"},
                               "counts": [{"day": "2026-12-01", "amount": 12.5, "unit": "tablets"},
                                          {"day": "2026-12-05", "amount": 0.0, "unit": "tablets"}],
                               "lead": 5, "remind": True, "off": False})
        self.assertEqual(med_supply.clean({"med": "fictorin"}), {"med": "fictorin", "name": "fictorin", "usual_days": None,
                                                                 "usual_qty": None, "counts": [], "lead": None, "remind": False, "off": False})

    def test_direction_controls_left_out_of_what_is_shown(self):   # (#1747, #1818) an export's too: shown as typed
        got = med_supply.clean({"med": "fictorin", "name": "Fic\u202etorin 10 mg", "usual_qty": {"amount": 30, "unit": "tab\u2066lets"},
                                "counts": [{"day": "2026-12-01", "amount": 3, "unit": "\u200ftablets"}]})
        self.assertEqual((got["name"], got["usual_qty"]["unit"], got["counts"][0]["unit"]), ("Fictorin 10 mg", "tablets", "tablets"))
        for x, say in (({"med": "f", "name": "\u202e"}, None), ({"med": "f", "usual_qty": {"amount": 1, "unit": "\u202e"}}, "unit")):
            if say is None:
                self.assertEqual(med_supply.clean(x)["name"], "f", "a name of direction controls alone: the key")
                continue
            with self.assertRaises(med_supply.SupplyError) as r:
                med_supply.clean(x)
            self.assertEqual(str(r.exception), med_supply.SAYS[say])
        for x in ({"med": "fic\u202etorin"}, {"med": "fic\u202etorin", "name": "\u2066"}):   # (review M3) the key as its name
            got = med_supply.clean(x)
            self.assertEqual((got["med"], got["name"]), ("fic\u202etorin", "fictorin"), "the key kept as found; its name shown as typed")

    def test_the_latest_20_counts_are_kept(self):
        counts = [{"day": f"2026-11-{d:02d}", "amount": d, "unit": "tablets"} for d in range(25, 0, -1)]
        got = med_supply.clean({"med": "fictorin", "counts": counts})["counts"]
        self.assertEqual([c["day"] for c in got], [f"2026-11-{d:02d}" for d in range(6, 26)])

    def test_refused_in_words(self):
        f, c = {"med": "f"}, lambda **k: {"med": "f", "counts": [{"day": "2026-12-01", "amount": 1, "unit": "tablets", **k}]}
        for x, say in (([], "object"), ({}, "med"), ({"med": " "}, "med"), ({"med": "x" * 301}, "med"),
                       ({**f, "name": 5}, "name"), ({**f, "name": "n" * 301}, "name"),
                       ({**f, "usual_days": 0}, "usual_days"), ({**f, "usual_days": 401}, "usual_days"), ({**f, "usual_days": 30.5}, "usual_days"),
                       ({**f, "usual_days": True}, "usual_days"), ({**f, "usual_days": float("inf")}, "usual_days"),
                       ({**f, "usual_qty": 30}, "usual_qty"), ({**f, "usual_qty": {"amount": 0, "unit": "tablets"}}, "usual_qty"),
                       ({**f, "usual_qty": {"amount": 100001, "unit": "tablets"}}, "usual_qty"),
                       ({**f, "usual_qty": {"amount": 30, "unit": ""}}, "unit"), ({**f, "usual_qty": {"amount": 30, "unit": "u" * 41}}, "unit"),
                       ({**f, "lead": 0}, "lead"), ({**f, "lead": 61}, "lead"),
                       ({**f, "counts": {}}, "counts"), ({**f, "counts": ["x"]}, "count"),
                       (c(day="12/01/2026"), "day"), (c(day="2026-02-30"), "day_none"), (c(day="2201-01-01"), "day_range"),
                       (c(amount=-1), "amount"), (c(amount=float("nan")), "amount"), (c(amount=100001), "amount"), (c(unit=None), "unit")):
            with self.assertRaises(med_supply.SupplyError, msg=x) as r:
                med_supply.clean(x)
            self.assertEqual(str(r.exception), med_supply.SAYS[say], x)
        with self.assertRaises(med_supply.SupplyError) as r:
            med_supply.clean(c(day="2026-12-11"), today=T)
        self.assertEqual(str(r.exception), "A count's day can't be after today.")
        self.assertEqual(med_supply.clean(c(day="2026-12-10"), today=T)["counts"][0]["day"], "2026-12-10")
        self.assertEqual(med_supply.from_export(c(day="2026-12-11"))["counts"][0]["day"], "2026-12-11", "an export's: no today")
        # (review M4) an amount above 0 that rounds to 0 is refused, not kept as 0; a count's left may round to 0
        for x, say in (({**f, "usual_qty": {"amount": 0.00001, "unit": "ml"}}, "usual_qty"), (c(amount=-0.00001), "amount")):
            with self.assertRaises(med_supply.SupplyError, msg=x) as r:
                med_supply.clean(x)
            self.assertEqual(str(r.exception), med_supply.SAYS[say], x)
        self.assertEqual(med_supply.clean({**f, "usual_qty": {"amount": 0.0001, "unit": "ml"}})["usual_qty"]["amount"], 0.0001)
        self.assertEqual(med_supply.clean(c(amount=0.00001))["counts"][0]["amount"], 0.0)

    def test_an_integer_no_float_holds_is_refused_in_words(self):   # (refill 4 review I1) an export's too, never OverflowError
        big, f = 10 ** 400, {"med": "f"}
        for x, say in (({**f, "usual_days": big}, "usual_days"), ({**f, "lead": big}, "lead"),
                       ({**f, "usual_qty": {"amount": big, "unit": "tablets"}}, "usual_qty"),
                       ({**f, "counts": [{"day": "2026-12-01", "amount": big, "unit": "tablets"}]}, "amount")):
            with self.assertRaises(med_supply.SupplyError, msg=say) as r:
                med_supply.from_export(x)
            self.assertEqual(str(r.exception), med_supply.SAYS[say], say)

    def test_no_words_of_advice_in_its_settings(self):
        bad = re.compile(r"\btake\b|should|must|need to|overdue|missed|refill now|\bdue\b", re.I)
        self.assertEqual([w for w in med_supply.SAYS.values() if bad.search(w)], [])
        d = settings.SETTINGS["meds.refillLead"]
        words = [d.label, d.help] + [w for s, t, h in settings.SECTIONS if s == "meds" for w in (t, h)]
        self.assertEqual([w for w in words if bad.search(w)], [])


class Setting(unittest.TestCase):
    """The profile's days before a supply ends to say it's running low (meds.refillLead, refill 3)."""
    def test_the_setting(self):
        self.assertEqual((supply.LEAD_SETTING, supply.LEAD), ("meds.refillLead", 7))
        d = settings.SETTINGS[supply.LEAD_SETTING]
        self.assertEqual((d.scope, d.section, d.kind, d.default, d.private, d.screen, d.readers, d.records),
                         ("profile", "meds", "number", supply.LEAD, True, True, None, False))   # on the screen since refill 5 (refill 3 Q7; owner OK 2026-12-18)
        self.assertEqual((d.public()["min"], d.public()["max"]), (1, 60))
        self.assertIn(("meds", "Medications", "When a medication's supply is said to be running low."), settings.SECTIONS)
        self.assertEqual([d.clean(v) for v in (1, 60, 14.0)], [1, 60, 14])
        for bad in (0, 61, 7.5, True, "7", None, float("inf")):
            with self.assertRaises(settings.SettingError, msg=bad):
                d.clean(bad)


# ---------------------------------------------------------------- refill 4: the routes' helpers (med_supply)

class Changes(unittest.TestCase):
    """med_supply's helpers for refill 4's routes: a PUT's settings with the counts kept, a count added or removed by
    its place, what changed for the activity log."""
    HAVE = {"med": "fictorin", "name": "Fictorin 10 mg tablet", "usual_days": 30, "usual_qty": None, "lead": None,
            "remind": True, "off": False, "counts": [{"day": "2026-12-01", "amount": 20.0, "unit": "tablets"}]}

    def test_settings_keep_the_counts_and_clear_what_isnt_given(self):
        got = med_supply.with_settings(self.HAVE, "fictorin", "Fictorin 10 mg tablet",
                                       {"lead": 10, "counts": [], "med": "otherin", "name": "Otherin"})
        self.assertEqual(got, {"med": "fictorin", "name": "Fictorin 10 mg tablet", "usual_days": None, "usual_qty": None,
                               "counts": [{"day": "2026-12-01", "amount": 20.0, "unit": "tablets"}], "lead": 10,
                               "remind": False, "off": False})
        self.assertEqual(med_supply.with_settings(None, "fictorin", "Fictorin", {"usual_days": 28})["counts"], [], "no row yet")
        with self.assertRaises(med_supply.SupplyError) as r:
            med_supply.with_settings(None, "fictorin", "Fictorin", {"lead": 0})
        self.assertEqual(str(r.exception), med_supply.SAYS["lead"])

    def test_a_count_added_after_the_rows_own(self):
        got = med_supply.with_count(self.HAVE, "fictorin", "Fictorin 10 mg tablet", {"day": "2026-12-10", "amount": 12, "unit": " tablets "}, T)
        self.assertEqual(got["counts"], [{"day": "2026-12-01", "amount": 20.0, "unit": "tablets"},
                                         {"day": "2026-12-10", "amount": 12.0, "unit": "tablets"}])
        self.assertEqual((got["usual_days"], got["remind"]), (30, True), "its settings kept")
        self.assertEqual(med_supply.with_count(None, "fictorin", "Fictorin", {"day": "2026-12-10", "amount": 0, "unit": "ml"}, T)["counts"],
                         [{"day": "2026-12-10", "amount": 0.0, "unit": "ml"}], "no row yet: one made")
        full = {**self.HAVE, "counts": [{"day": f"2026-11-{d:02d}", "amount": d, "unit": "tablets"} for d in range(1, 21)]}
        got = med_supply.with_count(full, "fictorin", "Fictorin", {"day": "2026-12-10", "amount": 5, "unit": "tablets"}, T)["counts"]
        self.assertEqual((len(got), got[0]["day"], got[-1]["day"]), (20, "2026-11-02", "2026-12-10"), "the latest 20 kept")
        for count, say in (({"day": "2026-12-11", "amount": 1, "unit": "tablets"}, "day_later"),
                           ({"day": "2026-12-10", "amount": -1, "unit": "tablets"}, "amount"),
                           ({"day": "2026-12-10", "amount": 1, "unit": ""}, "unit"), ("12 left", "count")):
            with self.assertRaises(med_supply.SupplyError, msg=count) as r:
                med_supply.with_count(self.HAVE, "fictorin", "Fictorin", count, T)
            self.assertEqual(str(r.exception), med_supply.SAYS[say], count)

    def test_a_count_removed_by_its_place(self):
        have = {**self.HAVE, "counts": [{"day": "2026-12-01", "amount": 20.0, "unit": "tablets"},
                                        {"day": "2026-12-05", "amount": 12.0, "unit": "tablets"}]}
        body, gone = med_supply.without_count(have, 0)
        self.assertEqual((body["counts"], gone), ([{"day": "2026-12-05", "amount": 12.0, "unit": "tablets"}],
                                                  {"day": "2026-12-01", "amount": 20.0, "unit": "tablets"}))
        self.assertEqual((body["usual_days"], len(have["counts"])), (30, 2), "its settings kept; the row's own body left as it was")
        for i in (2, -1, True, "0", None):
            self.assertIsNone(med_supply.without_count(have, i), i)
        self.assertIsNone(med_supply.without_count(None, 0), "no row")

    def test_what_changed_for_the_log(self):
        c = med_supply.changes
        now = lambda **x: med_supply.with_settings(self.HAVE, "fictorin", "Fictorin", {"usual_days": 30, "remind": True, **x})   # noqa: E731
        self.assertEqual(c(self.HAVE, now()), [], "nothing changed")
        self.assertEqual(c(self.HAVE, now(usual_qty={"amount": 60, "unit": "tablets"}, lead=10, remind=False, off=True)),
                         ["usual", "lead", "remind.off", "uncounted"])
        self.assertEqual(c({**self.HAVE, "remind": False, "off": True}, now()), ["remind.on", "counted"])
        self.assertEqual(c(None, now(usual_days=None, remind=False)), [], "no row and nothing set")
        self.assertEqual(c(None, now()), ["usual", "remind.on"])

    def test_no_words_of_advice_in_the_routes_refusals(self):
        bad = re.compile(r"\btake\b|should|must|need to|overdue|missed|refill now|\bdue\b", re.I)
        self.assertEqual([w for w in (med_supply.NO_MED, med_supply.NO_COUNT) if bad.search(w)], [])


# ---------------------------------------------------------------- refill 4: the routes (routes_meds.py)

class Routes(unittest.TestCase):
    """GET, PUT …/medications/supply and POST, DELETE …/supply/counts (refill 4): each current medication's count read
    by every member, its numbers and counts set by owners and editors, a save from an older page refused, each change
    logged without the medication."""
    PW = {"nell": "copper meadow lantern fig", "eli": "quiet harbour pine echo", "vic": "amber tunnel violet reed",
          "stan": "willow kettle amber stone"}
    NOW = "2026-12-10T12:00:00+00:00"   # the person's today: 2026-12-10, T

    @classmethod
    def setUpClass(cls):
        cls.ctx = client().__enter__()
        db = dbm.connect()
        cls.uid = {n: accounts.create(db, n, password=pw)[0] for n, pw in cls.PW.items()}
        cls.pid = prof.create_profile(db, "Nell Example (fictional)", owner_id=cls.uid["nell"])
        for who, role in (("eli", "editor"), ("vic", "viewer")):
            db.execute("INSERT INTO memberships(user_id, profile_id, role) VALUES(?, ?, ?)", (cls.uid[who], cls.pid, role))
        with dbm.transaction(db):
            records.store(db, cls.pid, DATA, "dataset")
            med_reminders.add(db, cls.pid, {"id": cls.uid["nell"], "username": "nell"},
                              {"med": "fictorin", "name": "Fictorin",
                               **med_reminders.line(["08:00", "20:00"], [{"amount": 1, "unit": "tablets"}] * 2, list(med_reminders.DAYS),
                                                    "2026-11-01", None), "tz": ""})
        db.close()
        cls.c = {}
        for n, pw in cls.PW.items():
            cls.c[n] = client()
            assert cls.c[n].post("/api/login", json={"username": n, "password": pw}, headers=H).status_code == 200
        r = cls.c["eli"].put(f"/api/profiles/{cls.pid}/medications/hidden", json={"key": "hidamol", "hidden": True}, headers=H)
        assert r.status_code == 200, r.text

    @classmethod
    def tearDownClass(cls):
        cls.ctx.__exit__(None, None, None)

    def setUp(self):
        db = dbm.connect()
        with dbm.transaction(db):   # each test from no supply settings and an empty medication log
            db.execute("DELETE FROM med_supply WHERE profile_id=?", (self.pid,))
            db.execute("DELETE FROM activity WHERE profile_id=? AND action='medication'", (self.pid,))
            records._bump(db, self.pid)
        db.close()
        clock.start(self.NOW)
        self.addCleanup(clock.start, None)

    def call(self, who, method, path="", headers=H, **kw):
        return self.c[who].request(method, f"/api/profiles/{self.pid}/medications/supply{path}", headers=headers, **kw)

    def logged(self):
        """The profile's "medication" entries, newest first, each detail as kept: read from the table itself, not
        through activity.for_profile (which drops a detail's "key"), so a medication's key logged would show; each
        sealed at rest."""
        db = dbm.connect()
        self.addCleanup(db.close)
        rows = [r["detail"] for r in db.execute("SELECT detail FROM activity WHERE profile_id=? AND action='medication' ORDER BY id DESC",
                                                (self.pid,))]
        self.assertEqual([d for d in rows if not (d or "").startswith(crypto.FIELD)], [], "each detail sealed at rest")
        return [json.loads(crypto.dec(d)) for d in rows]

    def test_a_viewer_reads_each_current_medications_count(self):
        r = self.call("vic", "GET")
        self.assertEqual(r.status_code, 200, r.text)
        got = r.json()
        self.assertEqual((got["today"], got["lead"], got["words"]), ("2026-12-10", 7, supply.WORDS))
        self.assertEqual([e["key"] for e in got["estimates"]], ["fictorin", "sampladol"], "stopped, hidden and a denied claim alone: none")
        f, s = got["estimates"]
        self.assertEqual({k: f[k] for k in ("name", "basis", "end", "days_left", "left", "unit", "low", "lead")},
                         {"name": "Fictorin 10 mg tablet", "basis": "units", "end": "2026-12-20", "days_left": 10, "left": 20.0,
                          "unit": "tablet", "low": False, "lead": 7})
        self.assertEqual(f["other"]["end"], "2027-01-04")
        self.assertEqual((s["basis"], s["why_none"]), ("none", "No fill in the records"))
        self.assertEqual(self.logged(), [], "a read logs nothing")

    def test_reading_it_never_puts_the_records_together(self):   # (refill 5's page reads it: the kept records only)
        db = dbm.connect()
        self.addCleanup(db.close)
        records.served(db, self.pid)   # (the records kept, as the page's GET …/data leaves them)

        def never(*_a, **_k):
            raise AssertionError("the records put together")
        # weakened: only the putting together is replaced, by a guard that fails if it's called; the route runs as it is
        with mock.patch.object(records, "assemble", never), mock.patch.object(records, "_assemble", never):
            r = self.call("vic", "GET")
            self.assertEqual((r.status_code, len(r.json()["estimates"])), (200, 2), r.text[:200])

    def test_a_dose_write_keeps_the_records_warm_for_supply(self):   # #1959
        def clear_doses():
            db = dbm.connect()
            with dbm.transaction(db):
                db.execute("DELETE FROM med_doses WHERE profile_id=?", (self.pid,))
            db.close()
        self.addCleanup(clear_doses)
        data_url = f"/api/profiles/{self.pid}/data"
        doses_url = f"/api/profiles/{self.pid}/medications/doses"
        r0 = self.c["eli"].get(data_url)
        self.assertEqual(r0.status_code, 200, r0.text[:200])
        rev0 = r0.headers["X-Records-Rev"]
        self.assertNotIn("doses", r0.json())

        def never(*_a, **_k):
            raise AssertionError("the records put together")

        def fictorin():
            r = self.call("vic", "GET")
            self.assertEqual(r.status_code, 200, r.text[:200])
            return next(e for e in r.json()["estimates"] if e["key"] == "fictorin")

        with mock.patch.object(records, "assemble", never), mock.patch.object(records, "_assemble", never):   # weakened: guard fails if records are put together; routes run as they are
            self.assertEqual(fictorin()["end"], "2026-12-20")
            # log an extra dose: cache stays warm, X-Records-Rev advances, supply and data reflect it
            ra = self.c["eli"].post(doses_url, headers=H, json={
                "med": "fictorin", "t": "2026-12-10T10:00", "status": "taken", "amount": 5, "unit": "tablets", "asneeded": True})
            self.assertEqual(ra.status_code, 201, ra.text)
            did, rev1 = ra.json()["id"], ra.headers["X-Records-Rev"]
            self.assertNotEqual(rev1, rev0)
            self.assertEqual(fictorin()["end"], "2026-12-18")
            rd = self.c["vic"].get(data_url)
            self.assertEqual((rd.status_code, rd.headers["X-Records-Rev"], [d["id"] for d in rd.json()["doses"]]),
                             (200, rev1, [did]))
            # change the dose: cache stays warm, supply and data reflect the new amount
            rc = self.c["eli"].put(f"{doses_url}/{did}", headers=H, json={
                "med": "fictorin", "t": "2026-12-10T10:00", "status": "taken", "amount": 10, "unit": "tablets", "asneeded": True})
            self.assertEqual(rc.status_code, 200, rc.text)
            rev2 = rc.headers["X-Records-Rev"]
            self.assertNotEqual(rev2, rev1)
            self.assertEqual(fictorin()["end"], "2026-12-16")
            rd = self.c["vic"].get(data_url)
            self.assertEqual((rd.headers["X-Records-Rev"], rd.json()["doses"][0]["amount"]), (rev2, 10))
            # remove the dose: cache stays warm, "doses" omitted again when empty
            rr = self.c["eli"].delete(f"{doses_url}/{did}", headers=H)
            self.assertEqual(rr.status_code, 200, rr.text)
            rev3 = rr.headers["X-Records-Rev"]
            self.assertNotEqual(rev3, rev2)
            self.assertEqual(fictorin()["end"], "2026-12-20")
            rd = self.c["vic"].get(data_url)
            self.assertEqual(rd.headers["X-Records-Rev"], rev3)
            self.assertNotIn("doses", rd.json())

        # rollback inside a transaction never leaks the dose into the cached records
        db = dbm.connect()
        self.addCleanup(db.close)
        key_before = records._cache[self.pid]["key"]
        with self.assertRaises(RuntimeError):
            with dbm.transaction(db):
                med_log.add(db, self.pid, {"id": self.uid["eli"], "username": "eli"},
                            {"med": "fictorin", "name": "Fictorin", "t": "2026-12-10T10:00", "status": "taken",
                             "note": "", "slot": None, "amount": 10, "unit": "tablets", "asneeded": True})
                self.assertEqual(records._cache[self.pid]["key"], key_before, "cache waits for commit")
                raise RuntimeError("abort dose")
        self.assertEqual(fictorin()["end"], "2026-12-20")
        self.assertNotIn("doses", self.c["vic"].get(data_url).json())

    def test_an_editor_or_owner_sets_its_numbers(self):
        set_ = {"med": "fictorin", "usual_days": 30, "usual_qty": {"amount": 60, "unit": "tablets"}, "lead": 10}
        r = self.call("eli", "PUT", json={**set_, "was": ""})
        self.assertEqual(r.status_code, 200, r.text)
        (row,) = r.json()["supply"]
        self.assertEqual({k: row[k] for k in ("med", "name", "usual_days", "usual_qty", "counts", "lead", "remind", "off", "by", "changed_by")},
                         {"med": "fictorin", "name": "Fictorin 10 mg tablet", "usual_days": 30, "usual_qty": {"amount": 60.0, "unit": "tablets"},
                          "counts": [], "lead": 10, "remind": False, "off": False, "by": "eli", "changed_by": None})
        e = r.json()["estimate"]
        self.assertEqual((e["key"], e["lead"], e["days_left"], e["low"]), ("fictorin", 10, 10, True), "ten days left: running low at ten")
        self.assertTrue(r.headers["X-Records-Rev"])
        r = self.call("nell", "PUT", json={**set_, "remind": True, "off": True, "was": row["rev"]})
        self.assertEqual(r.status_code, 200, r.text)
        (again,) = r.json()["supply"]
        self.assertEqual((again["id"], again["remind"], again["off"], again["changed_by"]), (row["id"], True, True, "nell"), "one row: changed")
        self.assertEqual((r.json()["estimate"]["basis"], r.json()["estimate"]["off"]), ("none", True))
        r = self.call("nell", "PUT", json={**set_, "remind": True, "off": True, "was": again["rev"]})
        self.assertEqual((r.status_code, r.json()["supply"][0]["rev"]), (200, again["rev"]), "nothing changed: nothing written")
        self.assertEqual(self.logged(), [{"change": "supply.uncounted"}, {"change": "supply.remind.on"},
                                         {"change": "supply.lead"}, {"change": "supply.usual"}], "newest first; never the medication")
        r = self.call("eli", "PUT", json={"med": "fictorin", "was": again["rev"]})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual({k: r.json()["supply"][0][k] for k in ("usual_days", "usual_qty", "lead", "remind", "off")},
                         {"usual_days": None, "usual_qty": None, "lead": None, "remind": False, "off": False}, "each one not given: cleared")
        self.assertEqual(r.json()["estimate"]["basis"], "units")

    def test_numbers_refused_in_words(self):
        for body, say in (({"usual_days": 0}, "usual_days"), ({"usual_days": 401}, "usual_days"), ({"usual_days": 30.5}, "usual_days"),
                          ({"usual_qty": {"amount": 0, "unit": "tablets"}}, "usual_qty"), ({"usual_qty": {"amount": 60, "unit": "u" * 41}}, "unit"),
                          ({"lead": 0}, "lead"), ({"lead": 61}, "lead")):
            r = self.call("eli", "PUT", json={"med": "fictorin", "was": "", **body})
            self.assertEqual((r.status_code, r.json()), (400, {"detail": med_supply.SAYS[say]}), body)
        r = self.call("eli", "PUT", content='{"med": "fictorin", "usual_days": Infinity, "was": ""}', headers={**H, "Content-Type": "application/json"})
        self.assertEqual((r.status_code, r.json()), (400, {"detail": med_supply.SAYS["usual_days"]}), "Infinity")
        big = "9" * 400   # a JSON integer no float holds
        for text, say in (('{"med": "fictorin", "usual_days": %s, "was": ""}' % big, "usual_days"),
                          ('{"med": "fictorin", "lead": %s, "was": ""}' % big, "lead"),
                          ('{"med": "fictorin", "usual_qty": {"amount": %s, "unit": "tablets"}, "was": ""}' % big, "usual_qty")):
            r = self.call("eli", "PUT", content=text, headers={**H, "Content-Type": "application/json"})
            self.assertEqual((r.status_code, r.json()), (400, {"detail": med_supply.SAYS[say]}), text[:40])
        for body in ({"usual_days": "30"}, {"usual_days": True}, {"remind": "yes"}, {"off": 1}, {"usual_qty": {"amount": "60", "unit": "tablets"}}):
            r = self.call("eli", "PUT", json={"med": "fictorin", "was": "", **body})
            self.assertEqual(r.status_code, 422, body)
        db = dbm.connect()
        self.addCleanup(db.close)
        self.assertEqual((med_supply.listing(db, self.pid), self.logged()), ([], []), "nothing kept, nothing logged")

    def test_a_schedule_edited_counts_the_days_before_as_they_were(self):
        """Two a day since a count of 60 on Nov 11: 2 left on Dec 10. Changed to one a day then, 2 are still left"""
        db = dbm.connect()
        self.addCleanup(db.close)
        with dbm.transaction(db):
            pid = prof.create_profile(db, "Edited (fictional)", owner_id=self.uid["nell"])
            records.store(db, pid, {**DATA, "events": [e for e in DATA["events"] if e["k"] == "med"]}, "dataset")
        c, base = self.c["nell"], f"/api/profiles/{pid}/medications"
        body = {"med": "fictorin", "times": ["08:00", "20:00"], "amounts": [{"amount": 1, "unit": "tablets"}] * 2, "days": list(med_reminders.DAYS),
                "start": "2026-11-01", "tz": "UTC"}
        line = c.post(base + "/reminders", json=body, headers=H).json()["reminders"][0]
        r = c.post(base + "/supply/counts", json={"med": "fictorin", "day": "2026-11-11", "amount": 60, "unit": "tablets"}, headers=H)
        self.assertEqual(r.status_code, 201, r.text)
        left = lambda: next((e["left"], e["low"], e["end"]) for e in c.get(base + "/supply").json()["estimates"] if e["key"] == "fictorin")   # noqa: E731
        self.assertEqual(left(), (2.0, True, "2026-12-11"))
        r = c.put(f"{base}/reminders/{line['id']}", json={**body, "times": ["08:00"], "amounts": body["amounts"][:1], "was": line["rev"]}, headers=H)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(left(), (2.0, True, "2026-12-12"), "one a day from today on, not since the count")

    def test_a_change_from_an_older_page_is_refused(self):   # (#1563) as a schedule line's
        r = self.call("eli", "PUT", json={"med": "fictorin", "usual_days": 30, "was": ""})
        self.assertEqual(r.status_code, 200, r.text)
        old = r.json()["supply"][0]["rev"]
        for was in ("", None, "0" * 20):
            r = self.call("nell", "PUT", json={"med": "fictorin", "usual_days": 28, **({} if was is None else {"was": was})})
            self.assertEqual((r.status_code, r.json()), (409, {"detail": stale.CHANGED}), was)
        self.assertEqual(self.call("nell", "PUT", json={"med": "fictorin", "usual_days": 28, "was": old}).status_code, 200)
        r = self.call("eli", "PUT", json={"med": "fictorin", "usual_days": 45, "was": old})
        self.assertEqual((r.status_code, r.json()), (409, {"detail": stale.CHANGED}), "nell saved since")
        self.assertEqual(self.logged(), [{"change": "supply.usual"}, {"change": "supply.usual"}], "a refused save logs nothing")

    def test_a_count_noted_removed_and_noted_again(self):
        r = self.call("eli", "POST", "/counts", json={"med": "fictorin", "day": "2026-12-10", "amount": 12, "unit": "tablets"})
        self.assertEqual(r.status_code, 201, r.text)
        (row,) = r.json()["supply"]
        self.assertEqual(row["counts"], [{"day": "2026-12-10", "amount": 12.0, "unit": "tablets"}])
        e = r.json()["estimate"]
        self.assertEqual({k: e[k] for k in ("basis", "end", "days_left", "left", "low")},
                         {"basis": "count", "end": "2026-12-16", "days_left": 6, "left": 12.0, "low": True})
        r = self.call("eli", "POST", "/counts", json={"med": "fictorin", "day": "2026-12-11", "amount": 30, "unit": "tablets"})
        self.assertEqual(r.status_code, 201, "a day's grace: the browser's zone may be ahead")
        self.assertEqual((r.json()["estimate"]["basis"], r.json()["estimate"]["end"]), ("count", "2026-12-16"),
                         "a count dated tomorrow isn't counted before then: today's still is")
        r = self.call("eli", "POST", "/counts", json={"med": "fictorin", "day": "2026-12-12", "amount": 30, "unit": "tablets"})
        self.assertEqual((r.status_code, r.json()), (400, {"detail": med_supply.SAYS["day_later"]}))
        r = self.call("eli", "POST", "/counts", content='{"med": "fictorin", "day": "2026-12-10", "amount": %s, "unit": "tablets"}' % ("9" * 400),
                      headers={**H, "Content-Type": "application/json"})
        self.assertEqual((r.status_code, r.json()), (400, {"detail": med_supply.SAYS["amount"]}))
        db = dbm.connect()
        self.addCleanup(db.close)
        (row,) = med_supply.listing(db, self.pid)
        r = self.call("nell", "DELETE", "/counts/1", json={"med": "fictorin", "was": row["rev"]})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["removed"], {"day": "2026-12-11", "amount": 30.0, "unit": "tablets"})
        self.assertEqual(r.json()["estimate"]["basis"], "count")
        stale_ = self.call("eli", "DELETE", "/counts/0", json={"med": "fictorin", "was": row["rev"]})
        self.assertEqual((stale_.status_code, stale_.json()), (409, {"detail": stale.CHANGED}), "removed since: refused, no other count taken")
        r = self.call("nell", "DELETE", "/counts/0", json={"med": "fictorin", "was": r.json()["supply"][0]["rev"]})
        self.assertEqual((r.status_code, r.json()["removed"], r.json()["supply"][0]["counts"]),
                         (200, {"day": "2026-12-10", "amount": 12.0, "unit": "tablets"}, []))
        self.assertEqual((r.json()["estimate"]["basis"], r.json()["estimate"]["end"]), ("units", "2026-12-20"))
        r = self.call("eli", "POST", "/counts", json={"med": "fictorin", **r.json()["removed"]})   # Undo: the count added again
        self.assertEqual((r.status_code, r.json()["estimate"]["end"]), (201, "2026-12-16"))
        was = r.json()["supply"][0]["rev"]
        for i in ("1", "-1", "99"):
            r = self.call("eli", "DELETE", f"/counts/{i}", json={"med": "fictorin", "was": was})
            self.assertEqual((r.status_code, r.json()), (404, {"detail": med_supply.NO_COUNT}), i)
        r = self.call("eli", "DELETE", "/counts/0", json={"med": "sampladol", "was": ""})
        self.assertEqual((r.status_code, r.json()), (404, {"detail": med_supply.NO_COUNT}), "no row")
        self.assertEqual(self.logged(), [{"change": "supply.count.add"}, {"change": "supply.count.delete"}, {"change": "supply.count.delete"},
                                         {"change": "supply.count.add"}, {"change": "supply.count.add"}])

    WRITES = (("PUT", "", {"usual_days": 30, "was": ""}),
              ("POST", "/counts", {"day": "2026-12-10", "amount": 1, "unit": "tablets"}),
              ("DELETE", "/counts/0", {"was": ""}))   # refill 4's writes

    def test_only_a_current_medication(self):
        for med in ("examplomab", "hidamol", "otherin", "nothing", "x" * 301):
            for method, path, body in self.WRITES:
                r = self.call("eli", method, path, json={"med": med, **body})
                self.assertEqual((r.status_code, r.json()), (404, {"detail": med_supply.NO_MED}), (med[:20], method))
        self.assertEqual(self.logged(), [])

    def test_a_viewer_reads_only_and_every_change_needs_the_pages_header(self):
        for method, path, body in self.WRITES:
            body = {"med": "fictorin", **body}
            self.assertEqual(self.call("vic", method, path, json=body).status_code, 403, method)
            self.assertEqual(self.call("stan", method, path, json=body).status_code, 404, method)
            for med in ("fictorin", "examplomab"):   # (review M2) refused before the medication is looked at: never NO_MED
                r = self.call("stan", method, path, json={**body, "med": med})
                self.assertEqual((r.status_code, r.json()), (404, {"detail": "No such profile."}), (method, med))
            r = self.call("eli", method, path, headers={}, json=body)
            self.assertEqual((r.status_code, r.json()), (403, {"detail": "Request refused (cross-site check)."}), method)
        self.assertEqual(self.call("stan", "GET").status_code, 404)
        self.assertEqual(self.call("stan", "GET").json(), {"detail": "No such profile."})
        db = dbm.connect()
        self.addCleanup(db.close)
        self.assertEqual((med_supply.listing(db, self.pid), self.logged()), ([], []), "nothing kept, nothing logged")


# ---------------------------------------------------------------- refill 5: the pages (www/js/supply.js)

class PageWords(unittest.TestCase):
    """(refill 5) supply.js's words, in node: counts and dates only. A day is said "D<its YYYY-MM-DD>" here."""
    PRE = "var fmtD = t => 'D' + t, dayTs = d => d;"
    BAD = re.compile(r"\btake\b|should|must|need to|overdue|missed|refill now|\bdue\b", re.I)

    def js(self, expr, pre=""):
        return page_js(expr, ["supply.js"], pre=self.PRE + pre)

    @staticmethod
    def e(**k):   # an estimate as supply.count() gives one (refill 2)
        return {"key": "a", "name": "A", "basis": "days", "end": "2026-12-16", "days_left": 5, "left": None, "unit": None,
                "fill": {"t": "2026-11-16T17:00:00", "supply": 30, "quantity": None, "ids": [1], "pharmacies": ["Fictional Pharmacy"]},
                "low": True, "ended": False, "lead": 7, "other": None, "notes": [], "why_none": None, "remind": False, "off": False, **k}

    def test_a_rows_words_and_the_current_rows(self):
        e = self.e
        cases = [e(), e(days_left=1, end="2026-12-12"), e(days_left=0, end="2026-12-11"), e(days_left=-4, end="2026-12-07"),
                 e(basis="units", end=None, days_left=None, left=18.6, unit="tablet", low=False),
                 e(basis="units", end=None, days_left=None, left=1, unit="puff", low=False),
                 e(basis="none", end=None, days_left=None, low=False, why_none=supply.WORDS["no_amount"]),
                 e(off=True, basis="none", end=None, days_left=None, low=False), e(ended=True, low=False, days_left=-40, end="2026-11-01")]
        got = self.js(f"{json.dumps(cases)}.map(e => [supplyRowSays(e), supplyCurrentSays(e)])")
        self.assertEqual(got, [["about 5 days left · to D2026-12-16", " · about 5 days left"],
                               ["about 1 day left · to D2026-12-12", " · about 1 day left"],
                               ["counted to D2026-12-11", " · counted to D2026-12-11"],
                               ["counted to D2026-12-07", " · counted to D2026-12-07"],
                               ["about 18 tablets left, by the doses logged", ""],
                               ["about 1 puff left, by the doses logged", ""],
                               ["not counted: the fills don't give a days' supply or quantity", ""],
                               ["", ""], ["counted to D2026-11-01", ""]])   # (turned off, ended: never a card row, said elsewhere)

    def test_a_current_row_says_when_the_count_is_by_the_schedule(self):   # beside "last fill for 30 days", which may give another day
        e = self.e(basis="units", days_left=4, end="2026-12-15", left=8, unit="tablet")
        self.assertEqual(self.js(f"supplyCurrentSays({json.dumps(e)})"), " · about 4 days left, by the schedule and the doses logged")

    def test_where_a_count_comes_from(self):
        e, row = self.e, {"usual_days": 45, "usual_qty": {"amount": 60, "unit": "tablets"},
                          "counts": [{"day": "2026-12-01", "amount": 20, "unit": "tablets"}, {"day": "2026-12-10", "amount": 12, "unit": "tablets"}]}
        cases = [[e(), None], [e(fill={"t": "2026-11-16T17:00:00", "supply": None, "quantity": None, "ids": [1], "pharmacies": []}), row],
                 [e(basis="units", fill={"t": "2026-11-20", "supply": None, "quantity": "60 TAB", "ids": [2], "pharmacies": []}), row],
                 [e(basis="units", fill={"t": "2026-11-20", "supply": None, "quantity": None, "ids": [2], "pharmacies": []}), row],
                 [e(basis="count", fill=None), row], [e(basis="none", fill=None), row]]
        got = self.js(f"{json.dumps(cases)}.map(([e, row]) => supplyFrom(e, row))")
        self.assertEqual(got, ["from the D2026-11-16 fill's 30-day supply",
                               "from the D2026-11-16 fill and the usual 45-day supply set for it",
                               "from 60 TAB filled on D2026-11-20, by the schedule and the doses logged",
                               "from the D2026-11-20 fill and the usual quantity set for it, by the schedule and the doses logged",
                               "from the count of 12 tablets noted on D2026-12-10, by the schedule and the doses logged", ""])

    def test_early_refill_carried_days_in_where_its_from(self):   # #1960
        e, W = self.e, supply.WORDS
        row = {"usual_days": 45}
        cases = [[e(carried=4), None], [e(carried=1), None], [e(carried=0), None],
                 [e(carried=4, fill={"t": "2026-11-16T17:00:00", "supply": None, "quantity": None, "ids": [1], "pharmacies": []}), row],
                 [e(basis="units", carried=4, fill={"t": "2026-11-20", "supply": None, "quantity": "60 TAB", "ids": [2], "pharmacies": []}), None]]
        got = self.js(f"{json.dumps(cases)}.map(([e, row]) => supplyFrom(e, row))")
        self.assertEqual(got, ["from the D2026-11-16 fill's 30-day supply plus 4 days left from the fill before",
                               "from the D2026-11-16 fill's 30-day supply plus 1 day left from the fill before",
                               "from the D2026-11-16 fill's 30-day supply",
                               "from the D2026-11-16 fill and the usual 45-day supply set for it plus 4 days left from the fill before",
                               "from 60 TAB filled on D2026-11-20, by the schedule and the doses logged"])
        drawer = self.js(f"supplyDrawerSays({json.dumps(e(carried=4))}, null, {json.dumps(W)})")
        self.assertEqual(drawer[1], "From the D2026-11-16 fill's 30-day supply plus 4 days left from the fill before.")
        self.assertEqual([w for w in [*got, *drawer] if self.BAD.search(w)], [])

    def test_the_overviews_line(self):
        m = lambda n: {"name": n}   # noqa: E731
        e = self.e
        lows = [[m("Atorvastatin"), e(days_left=-4, end="2026-12-14")], [m("Cetirizine"), e(days_left=1, end="2026-12-19")],
                [m("Lisinopril"), e(days_left=5)], [m("Otherin"), e(days_left=6)]]
        got = self.js(f"(l => [1, 2, 3, 4].map(n => supplyLineSays(l.slice(0, n))))({json.dumps(lows)})")
        self.assertEqual(got, ["Running low by the count: Atorvastatin (counted to D2026-12-14)",
                               "Running low by the count: Atorvastatin (counted to D2026-12-14) and Cetirizine (about 1 day)",
                               "Running low by the count: Atorvastatin (counted to D2026-12-14), Cetirizine (about 1 day) and Lisinopril (about 5 days)",
                               "Running low by the count: Atorvastatin (counted to D2026-12-14), Cetirizine (about 1 day), Lisinopril (about 5 days) and 1 more"])

    def test_the_drawers_lines(self):
        e, W = self.e, supply.WORDS
        cases = [[e(other={"basis": "units", "end": "2026-12-20", "left": 6.0, "unit": "tablet"},
                    notes=[{"code": "dose_changed", "t": "2026-12-02", "by": "schedule"}, {"code": "units_other"}]), None],
                 [e(days_left=0, end="2026-12-11", other={"basis": "days", "end": "2026-12-30", "left": None, "unit": None}), None],
                 [e(days_left=-1, end="2026-12-10", notes=[{"code": "dose_changed", "t": "2026-12-02T09:00:00", "by": "records"}]), None],
                 [e(ended=True, low=False, days_left=-41, end="2026-10-31"), None],
                 [e(basis="units", end=None, days_left=None, left=140, unit="puff", low=False, fill=None,
                    other={"basis": "days", "end": None, "left": None, "unit": None}), None],
                 [e(basis="none", end=None, days_left=None, low=False, why_none=W["no_fill"], fill=None), None],
                 [e(off=True, basis="none", end=None, days_left=None, low=False, fill=None), None]]
        got = self.js(f"{json.dumps(cases)}.map(([e, row]) => supplyDrawerSays(e, row, {json.dumps(W)}))")
        self.assertEqual(got, [
            ["Counted to D2026-12-16, about 5 days from today.", "From the D2026-11-16 fill's 30-day supply.",
             "By the schedule and the doses logged: about 6 tablets left, to D2026-12-20.",
             "The dose changed on D2026-12-02, after this fill (the schedule).", "Some doses logged are in another unit and aren't counted."],
            ["Counted to D2026-12-11, today.", "From the D2026-11-16 fill's 30-day supply.", "By the fills' days' supply: to D2026-12-30."],
            ["Counted to D2026-12-10, 1 day ago.", "From the D2026-11-16 fill's 30-day supply.", "The dose changed on D2026-12-02, after this fill (the records)."],
            ["Counted to D2026-10-31; no fill in the records since.", "From the D2026-11-16 fill's 30-day supply."],
            ["About 140 puffs left, by the doses logged."],
            ["Not counted: no fill in the records."],
            ["Not counted: you chose not to count this one."]])
        self.assertEqual(self.js("[supplyOwnSays({usual_days: 30, usual_qty: {amount: 60, unit: 'tablets'}, lead: 10}), supplyOwnSays(null),"
                                 " supplyCountSays({day: '2026-12-10', amount: 12.5, unit: 'ml'}), supplyOwnSays({usual_days: 1, lead: 1})]"),
                         [["Usual days' supply: 30 days.", "Usual quantity: 60 tablets.", "Said to be running low from 10 days before it ends."], [],
                          "12.5 ml left on D2026-12-10", ["Usual days' supply: 1 day.", "Said to be running low from 1 day before it ends."]])   # (review M3: "1 days")

    def test_a_forms_numbers_checked_in_the_servers_words(self):
        S = med_supply.SAYS
        got = self.js("""[supplyCheck('usual', {usual_days: '30', qty_amount: '', qty_unit: '', lead: ''}),
          supplyCheck('usual', {usual_days: ' ', qty_amount: '60', qty_unit: 'tablets', lead: '10'}),
          supplyCheck('usual', {usual_days: '30.5'}), supplyCheck('usual', {qty_amount: 'sixty', qty_unit: 'tablets'}),
          supplyCheck('usual', {qty_amount: '', qty_unit: 'tablets'}), supplyCheck('usual', {qty_amount: '60', qty_unit: ' '}),
          supplyCheck('usual', {lead: 'a week'}), supplyCheck('count', {amount: '12', unit: 'tablets'}),
          supplyCheck('count', {amount: '', unit: 'tablets'}), supplyCheck('count', {amount: '1e3', unit: 'tablets'}),
          supplyCheck('count', {amount: '12', unit: ''})]""")
        self.assertEqual(got, [{"body": {"usual_days": 30, "usual_qty": None, "lead": None}},
                               {"body": {"usual_days": None, "usual_qty": {"amount": 60, "unit": "tablets"}, "lead": 10}},
                               {"bad": "usual_days", "said": S["usual_days"]}, {"bad": "qty_amount", "said": S["usual_qty"]},
                               {"bad": "qty_amount", "said": S["usual_qty"]}, {"bad": "qty_unit", "said": S["unit"]},
                               {"bad": "lead", "said": S["lead"]}, {"body": {"amount": 12, "unit": "tablets"}},
                               {"bad": "amount", "said": S["amount"]}, {"bad": "amount", "said": S["amount"]},
                               {"bad": "unit", "said": S["unit"]}])
        self.assertEqual(self.js("SUPPLY_SAYS"), {k: S[k] for k in ("usual_days", "usual_qty", "unit", "lead", "amount")})

    def test_the_cards_order(self):
        e = self.e
        est = {"a": e(key="a", days_left=5, end="2026-12-16"), "b": e(key="b", low=False, days_left=20, end="2026-12-31"),
               "c": e(key="c", days_left=-2, end="2026-12-09"), "d": e(key="d", basis="none", end=None, days_left=None, low=False),
               "e": e(key="e", basis="units", end=None, days_left=None, left=4, unit="puff", low=False),
               "f": e(key="f", off=True, basis="none", end=None, days_left=None, low=False), "g": e(key="g", ended=True, low=False)}
        cur = [{"key": k, "name": k.upper()} for k in "gfedcbah"]   # h: none counted for it (hidden)
        got = self.js(f"(r => [r.rows.map(([m]) => m.key), r.off.map(m => m.key), r.ended.map(m => m.key)])(supplyRows({json.dumps(est)}, {json.dumps(cur)}))")
        self.assertEqual(got, [["c", "a", "b", "e", "d"], ["f"], ["g"]])

    def test_one_read_at_a_time_the_newest_kept_and_a_refusal_not_asked_again(self):
        pre = ("var PROFILE = {id: 1, role: 'owner'}, OFFLINE = {on: false}, DAY = '2026-12-11', zToday = () => DAY, SHOWN = 0, MEDS = [],"
               " DATA = {supply: []}, keepFocus = f => f(), medShown = () => null, putRows = (rows, list, r) => r[list], PENDING = [],"
               " api = p => new Promise(r => PENDING.push(s => r({ok: s.status < 400, status: s.status, json: async () => s.body})));"
               " document.getElementById = () => null; document.querySelector = () => null; document.querySelectorAll = () => [];")
        body = {"estimates": [{"key": "a", "low": True}], "today": "2026-12-11", "lead": 7, "words": {}}
        got = self.js(f"""(async () => {{
          supplyShown = () => {{ SHOWN++; }};
          const tick = async () => {{ for (let i = 0; i < 20; i++) await null; }}, out = {{}};   // (page_js's context has no setTimeout)
          supplyLoad(); supplyLoad(); out.asked = PENDING.length;
          PENDING.shift()({{status: 200, body: {json.dumps(body)}}}); await tick();
          supplyLoad(); out.kept = [PENDING.length, SUPPLY.est.a.low, SHOWN];
          supplyOld = true; supplyLoad();                          // a dose logged: asked again
          supplyPut(1, 'a', {{supply: [{{id: 1, med: 'a'}}], estimate: {{key: 'a', low: false}}}});   // a write's reply lands first
          PENDING.shift()({{status: 200, body: {json.dumps(body)}}}); await tick();
          out.newest = [SUPPLY.est.a.low, DATA.supply.length, supplyOld];
          supplyLoad(); PENDING.shift()({{status: 500, body: {{detail: 'Refused (fictional).'}}}}); await tick();
          supplyLoad(); out.refused = [PENDING.length, supplyFail.said, SUPPLY];
          DAY = '2026-12-12'; supplyLoad(); out.newDay = PENDING.length;
          PENDING.shift()({{status: 200, body: {json.dumps(body)}}}); await tick();   // (none on its way: offline alone stops the next)
          OFFLINE.on = true; supplyOld = true; supplyLoad(); out.offline = PENDING.length;
          return out; }})()""", pre=pre)
        # (refused: the count kept before is dropped, so the card says the refusal, never an older read's count)
        self.assertEqual(got, {"asked": 1, "kept": [0, True, 1], "newest": [False, 1, True], "refused": [0, "Refused (fictional).", None],
                               "newDay": 1, "offline": 0})

    def test_remind_mes_words(self):   # refill 6
        e = self.e
        got = self.js(f"{json.dumps([e(), e(lead=1), e(end=None, days_left=None, basis='units', left=3, unit='tablet'), e(days_left=-3, end='2026-12-07')])}.map(supplyRemindSays)")
        self.assertEqual(got, ["An all-day event 7 days before the count ends, in each calendar feed of this profile that shows medication "
                               "reminders: “Sanguity refill”, or the medication's name in a feed set to Full. On that day, from 9 in the "
                               "morning, a notification too, to each person who turned on Running low for this profile "
                               "(Settings → You → Notifications).",   # owner OK 2026-12-19 (Question 4)
                               "An all-day event 1 day before the count ends, in each calendar feed of this profile that shows medication "
                               "reminders: “Sanguity refill”, or the medication's name in a feed set to Full. On that day, from 9 in the "
                               "morning, a notification too, to each person who turned on Running low for this profile "
                               "(Settings → You → Notifications).",   # owner OK 2026-12-19 (Question 4)
                               "There's no end day counted, so nothing is in the feed.",
                               "The count has ended, so nothing is in the feed."])   # (an end before today: none listed, remind_day)
        self.assertTrue(self.js(f"supplyRemindSays({json.dumps(e(waits=True))})").startswith("One listing of this medication has stopped since the fill or count"))
        self.assertTrue(self.js(f"supplyRemindSays({json.dumps(e(waits=True, unsure=True))})").startswith("The records say that the strength last filled has stopped, but not whether that was before or after the fill or count"))
        self.assertEqual(self.js("supplyOwnSays({usual_days: 30, remind: true})"), ["Usual days' supply: 30 days.", "Remind me on: in the calendar feed."])
        self.assertEqual(self.js("supplyOwnSays({usual_days: 30, remind: true, off: true})"), ["Usual days' supply: 30 days."],
                         "not counted: nothing in the feed, so no Remind me on")
        self.assertEqual(self.js("[SUPPLY_REMIND, ...SUPPLY_REMIND_SAID]"), ["Remind me in my calendar", "Remind me on: in the calendar feed.",
                                                                            "Remind me off: not in the calendar feed."])

    def test_remind_me_on_while_it_waits(self):
        """While a reminder waits, Remind me is said to be on and to wait, never to be in the feed: in a viewer's drawer, and
        to an editor on pressing it."""
        waits, goes = self.e(waits=True, remind=True), self.e(remind=True)
        why = self.js(f"supplyRemindSays({json.dumps(waits)})")
        self.assertIn("nothing is in the feed until a later fill or count, or until its schedule is set or turned on.", why, "true with none too")
        self.assertIsNone(self.BAD.search(why))
        pre = """var SAID = null, PROFILE = {id: 1}, ME = {calendar_feeds: 1}, WRITE = true, canEdit = () => WRITE, mrCurrent = () => true, keepDates = t => [t],
          zToday = () => "2026-12-11", uidNext = () => 1, requestAnimationFrame = () => 0, drawerSect = t => el("div", {text: t}), el = (tag, attrs, ...kids) => {
            const x = {tag, attrs: attrs || {}, kids: [], append(...a) { x.kids.push(...a.flat(Infinity).filter(k => k != null)); }, addEventListener() {}, setAttribute() {}, querySelector: () => null};
            x.append(...kids); return x; };"""
        got = self.js("""(() => {
          const all = x => typeof x === "string" ? [] : [x, ...x.kids.flatMap(all)], draw = (write, est, on) => { WRITE = write; DATA.supply = [{med: "a", remind: on}];
            SUPPLY = {pid: 1, day: zToday(), lead: 7, words: {}, est: {a: est}}; return all(supplyPart({key: "a", name: "A"})[0]); };
          const press = (est, on) => { SAID = null; draw(true, est, !on).find(x => (x.attrs.class || "").includes("sup-remind")).attrs.onclick(); return SAID; };
          supplyLoad = () => {}; supplySend = async (m, how, body, msg, said) => { SAID = said; return null; };
          return %s.map(e => [draw(false, e, true).map(x => x.attrs.text).filter(t => /Remind me/.test(t)), press(e, true), press(e, false)]); })()""" % json.dumps([waits, goes]), pre=pre)
        on, off = "Remind me on: in the calendar feed.", "Remind me off: not in the calendar feed."
        self.assertEqual(got, [[["Remind me on. " + why], "Remind me on. " + why, off], [[on], on, off]])

    def test_no_words_of_advice(self):
        e, W = self.e, supply.WORDS
        many = [e(), e(days_left=0), e(days_left=-3), e(basis="units", end=None, days_left=None, left=3, unit="tablet"),
                e(basis="none", why_none=W["no_fill"]), e(off=True), e(ended=True),
                e(other={"basis": "units", "end": "2026-12-20", "left": 6, "unit": "tablet"}, notes=[{"code": "dose_changed", "t": "2026-12-02", "by": "records"}, {"code": "units_other"}])]
        words = self.js(f"""(es => [SUPPLY_HINT, SUPPLY_AWAY, SUPPLY_NONE, SUPPLY_FOOT, ...SUPPLY_ABOUT(7), ...Object.values(SUPPLY_SAYS),
          SUPPLY_REMIND, ...SUPPLY_REMIND_SAID, ...es.map(supplyRemindSays),
          ...es.flatMap(e => [supplyRowSays(e), supplyCurrentSays(e), supplyFrom(e, {{usual_days: 30, counts: [{{day: '2026-12-01', amount: 3, unit: 'tablets'}}]}}),
            ...supplyDrawerSays(e, null, {json.dumps(W)})]), supplyLineSays(es.map(e => [{{name: 'A'}}, e]))])({json.dumps(many)})""")
        self.assertGreater(len(words), 40)
        self.assertEqual([w for w in words if self.BAD.search(w)], [])
        with open(os.path.join(ROOT, "www", "js", "supply.js"), encoding="utf-8") as f:
            src = re.sub(r"/\*.*?\*/", "", f.read(), flags=re.S)
        src = "\n".join(re.sub(r"(?<![:\"'])//.*", "", line) for line in src.splitlines())   # (as test_drawer_guard.py's code())
        self.assertEqual(self.BAD.findall(src), [], "supply.js, its comments left out")


class Pages(unittest.TestCase):
    """(refill 5) where supply.js is loaded and what the page's other scripts do with a supply reply."""
    def read(self, *p):
        with open(os.path.join(ROOT, *p), encoding="utf-8") as f:
            return f.read()

    def test_loaded_deferred_after_the_dose_log_on_the_records_page_only(self):
        html = self.read("www", "index.html")
        self.assertIn('<script src="js/medlog.js" defer></script>\n<script src="js/supply.js" defer></script>\n', html)
        self.assertLess(html.index("js/supply.js"), html.index("js/medications.js"))
        for page in ("share.html", "household.html", "summary.html", "sharing.html"):
            self.assertNotIn("js/supply.js", self.read("www", page), page)
        self.assertIn('"js/supply.js"', self.read("www", "sw.js"))

    def test_a_reply_whose_removed_is_the_count(self):
        fn = re.search(r"\nfunction putRows\(.*?\n\}\n", self.read("www", "js", "store.js"), re.S).group(0)
        got = page_js("putRows([{id: 1, med: 'a', usual_days: 30}, {id: 2, med: 'b'}], 'supply', {supply: [{id: 1, med: 'a', usual_days: 45}],"
                      " removed: {day: '2026-12-10', amount: 12, unit: 'tablets'}})", [], pre=fn)
        self.assertEqual(got, [{"id": 1, "med": "a", "usual_days": 45}, {"id": 2, "med": "b"}])

    def test_the_offline_copy_takes_a_supply_change(self):
        src = self.read("www", "js", "offline.js")
        change = re.compile(re.search(r"const CHANGE = /(.*)/;", src).group(1))
        for path in ("profiles/3/medications/supply", "profiles/3/medications/supply/counts", "profiles/3/medications/supply/counts/0"):
            self.assertEqual(change.match(path).group(2), "medications/supply", path)
        self.assertIn('"medications/supply": "supply"', re.search(r"const LIST = \{.*?\};", src).group(0))

    def test_an_import_says_supply_settings_put_back(self):
        self.assertIn('["supply", ["medication\'s supply settings", "medications\' supply settings"]]', self.read("www", "js", "import-jobs.js"))
        self.assertIn("supply", export.PARTS)

    def test_the_calendar_feeds_words_name_supply_running_low(self):   # refill 6, design §5.5
        card = re.search(r'<section class="card cal" id="calendar".*?</section>', self.read("www", "sharing.html"), re.S).group(0)
        text = " ".join(re.sub(r"<[^>]+>", " ", card).split())
        ours = ("its medication reminders and supplies running low,", "A supply running low is an all-day event some days before a "
                "medication's count ends, for each one with Remind me on under its Supply: “Sanguity refill”, or its name in a Full feed.",
                "“Medication” or “Sanguity refill”", "and supply running low, for medications with Remind me on under Supply",
                "Medication reminders and supply running low", "the day its supply count ends")
        for words in ours:
            self.assertIn(words, text)
        # (the words this adds: the card's setup steps already say a server "must be reachable from the internet")
        self.assertEqual(PageWords.BAD.findall(" ".join(ours)), [])

    def test_the_notification_cards_words(self):   # refill 7, design §5.5
        src = self.read("www", "js", "notify.js")
        for words in ('["refills", "Running low", "once, some days before a medication\'s supply count ends, for the medications with Remind me on under their Supply"]',
                      '" Say which medication"', "The medication's name then shows on your lock screen and passes through the notification server.",
                      "unless you tick Say which medication under a profile's Running low."):
            self.assertIn(words, src)
        self.assertNotIn("upstream relay", src, "Question 3")
        new = re.findall(r"Running low[^\"`]*|Say which medication[^\"`]*", src)
        self.assertEqual([w for w in new if PageWords.BAD.search(w)], [])

    def test_the_guides_end_describes_supply_with_the_real_labels(self):   # refill 8, #1667 (review I2)
        html = self.read("www", "guide.html")
        done = html[html.index('id="step-done"'):html.index('id="step-view"')]
        m = re.search(r'<p id="doneSupply">(.*?)</p>', done, re.S)
        self.assertIsNotNone(m, "guide.html #step-done needs a #doneSupply paragraph")
        text = " ".join(re.sub(r"<[^>]+>", " ", m.group(1)).split())
        lead_label = settings.SETTINGS["meds.refillLead"].label
        remind_label = re.search(r'const SUPPLY_REMIND = "([^"]+)";', self.read("www", "js", "supply.js")).group(1)
        notify_src = self.read("www", "js", "notify.js")
        self.assertIn('["refills", "Running low"', notify_src)
        self.assertIn('" Say which medication"', notify_src)
        for words in ("Medications", "Supply", "not a prescription or refills remaining", remind_label,
                      "Profile → Sharing → Calendar feed", lead_label, "Profile → Dashboard → Medications",
                      f"{supply.LEAD} by default", "Settings → You → Notifications", "Running low", "covers the same medications", "Say which medication"):
            self.assertIn(words, text)
        self.assertEqual(PageWords.BAD.findall(text), [])

    def test_readme_names_the_profiles_days_before_setting(self):   # refill 8, #1667 (review M7)
        readme = self.read("README.md")
        start = readme.index("**Medication reminders**")
        end = readme.index("Your calendar app does the reminding.", start)
        text = " ".join(readme[start:end].replace("**", "").split())
        lead_label = settings.SETTINGS["meds.refillLead"].label
        for words in (lead_label, "Profile → Dashboard → Medications", f"{supply.LEAD} by default, or the medication's own number"):
            self.assertIn(words, text)


if __name__ == "__main__":
    try:
        unittest.main(verbosity=1)
    finally:
        shutil.rmtree(TMP, True)
