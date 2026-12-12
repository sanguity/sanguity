#!/usr/bin/env python3
"""Refill running low's count (server/supply.py, #1667): fills merged across sources, the days basis from a fill's days'
supply (early refills carried over, capped at one fill), the units basis from a fill's quantity against the schedule
and the doses logged, the earlier end shown, its notes, running low and count ended; no words of advice, no clock read.
Fictional data only.

  python3 tests/test_supply.py
"""
import json, os, re, shutil, sys, tempfile, unittest
from datetime import date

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

from server import supply   # noqa: E402

T = date(2026, 12, 10)


def rx(i, t, supply=None, quantity=None, void=None, pharmacy=None):
    """A fill as medications.history() gives it."""
    return {"t": t, "id": i, "title": "Fictorin 10 mg tablet", "pharmacy": pharmacy, "supply": supply, "quantity": quantity, "void": void}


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

    def test_no_words_of_advice(self):
        bad = re.compile(r"\btake\b|should|must|need to|overdue|missed|refill now|\bdue\b", re.I)
        self.assertEqual([w for w in supply.WORDS.values() if bad.search(w)], [])

    def test_it_reads_no_clock(self):   # today is always given (server/clock.py through the caller)
        with open(os.path.join(ROOT, "server", "supply.py"), encoding="utf-8") as f:
            src = f.read()
        self.assertEqual([x for x in ("date.today(", "datetime.now(", "time.time(", "clock.now", "clock.today", "clock.time") if x in src], [])


if __name__ == "__main__":
    try:
        unittest.main(verbosity=1)
    finally:
        shutil.rmtree(TMP, True)
