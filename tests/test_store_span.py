"""The records' span (www/js/store.js storeSpan: state.min/max/last), which All and the overview strip on Labs and the
Timeline run across (#1742): a medication of your own that started long before every lab and record doesn't pull the
span's start back to its date; and (#1671) a lab result dated after today doesn't move the end of every period there, nor
a shared link's latest day.

  python3 -m pytest tests/test_store_span.py
"""
import json, os, re, shutil, sys, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tests"))
from pagejs import page_js   # noqa: E402

with open(os.path.join(ROOT, "www", "js", "store.js"), encoding="utf-8") as f:
    STORE_SPAN = re.search(r"^function storeSpan\(\) \{.*?^\}\n", f.read(), re.S | re.M).group(0)   # store.js declares globals the stub scope has, so just this function


def span(ev, meds):
    """[state.min, state.max] as storeSpan works them out for these events (days as Date.UTC arguments) and own medications
    (their spans' starts and stops)."""
    ms = ",".join("{own: 1, spans: [{ts: Date.UTC(%s), te: %s}]}" % (s, f"Date.UTC({e})" if e else "undefined") for s, e in meds)
    evs = ",".join("{ts: Date.UTC(%s), k: 'lab'}" % d for d in ev)
    pre = (f"var EV = [{evs}], SERIES = [], MEDS = [{ms}], state = {{}}, DATA = {{}}, zToday = () => '2026-12-13',"
           " dayTs = s => Date.parse(s + 'T00:00:00Z'), DAY = 864e5, WATCH = null;" + STORE_SPAN)
    return page_js("(storeSpan(), [state.min, state.max])", [], pre)


def ahead(ev, pts=()):
    """[state.min, state.max, state.last] for events (kind, date) and lab results' dates, today 13 December 2026."""
    evs = ",".join("{ts: Date.parse('%sT12:00:00Z'), k: '%s'}" % (d, k) for k, d in ev)
    ss = ",".join("{ts: Date.parse('%sT12:00:00Z')}" % d for d in pts)
    pre = (f"var EV = [{evs}], SERIES = [{{pts: [{ss}]}}], MEDS = [], state = {{}}, DATA = {{}}, zToday = () => '2026-12-13',"
           " dayTs = s => Date.parse(s + 'T12:00:00Z'), DAY = 864e5, WATCH = null;" + STORE_SPAN)
    return page_js("(storeSpan(), [state.min, state.max, state.last].map(t => new Date(t - DAY / 2).toISOString().slice(0, 10)))", [], pre)


with open(os.path.join(ROOT, "www", "js", "share.js"), encoding="utf-8") as f:
    SH_FIND = re.search(r"^function shFind\(d\) \{.*?^\}\n", f.read(), re.S | re.M).group(0)


def headline(*tests, zone="UTC"):
    """The words of a share link's headline for tests of [(date, flag)] results, newest first, the visitor's clock at noon UTC on 13 December 2026, in zone."""
    d = {"sections": [{"id": "results"}], "results": [{"label": f"Test {i + 1}", "results": [{"t": f"{t}T12:00:00", "flag": f} for t, f in rs]}
                                                      for i, rs in enumerate(tests)]}
    pre = ("Date.now = () => Date.parse('2026-12-13T12:00:00Z');"
           " var el = (tag, attrs, ...kids) => kids.length ? kids.flat(Infinity).join('') : attrs.text || '',"
           " keepDates = s => [s], shDay = s => fmtD(dayTs(s.slice(0, 10)));" + SH_FIND)
    return page_js(f"(useDates('{zone}', 'mdy'), shFind({json.dumps(d)}))", ["dates.js", "ranges.js"], "var DAY = 864e5;" + pre)


def utc(y, m, d):
    import calendar
    return calendar.timegm((y, m, d, 0, 0, 0)) * 1000


@unittest.skipUnless(shutil.which("node") or os.environ.get("CI"), "needs node")   # weakened: skipped only where node is missing outside CI; in CI a missing node fails (as test_household_page)
class StoreSpan(unittest.TestCase):
    def test_a_medication_started_before_the_records_leaves_the_start_at_the_earliest_record(self):   # #1742
        self.assertEqual(span(["2020,0,5", "2024,2,1"], [("1850,5,1", None)])[0], utc(2020, 1, 5))
        self.assertEqual(span(["2020,0,5"], [("1850,5,1", "1851,0,1")])[0], utc(2020, 1, 5), "started and stopped long before")

    def test_a_medication_inside_the_records_span_counts_as_before(self):
        got = span(["2020,0,5", "2024,2,1"], [("2021,5,1", "2022,0,1")])
        self.assertEqual(got[0], utc(2020, 1, 5))
        self.assertEqual(got[1], utc(2024, 3, 1), "its dates inside change nothing; the span stays the records'")

    def test_with_no_records_the_medication_still_gives_the_span(self):
        self.assertEqual(span([], [("1850,5,1", None)])[0], utc(1850, 6, 1))

    def test_a_lab_result_dated_ahead_counts_up_to_today(self):   # #1671
        ev = [("lab", "2026-05-02"), ("lab", "2031-01-01"), ("labitem", "2031-01-01")]
        self.assertEqual(ahead(ev, ["2026-05-02", "2031-01-01"]), ["2026-05-02", "2026-12-13", "2031-01-01"],
                         "the periods end today; All still runs to it")

    def test_a_visit_dated_ahead_still_counts(self):
        self.assertEqual(ahead([("lab", "2026-05-02"), ("visit", "2027-02-01")])[1], "2027-02-01")

    def test_results_dated_ahead_alone_still_give_a_span(self):   # #1671
        self.assertEqual(ahead([("lab", "2031-01-01")], ["2031-01-01"]), ["2026-12-13", "2026-12-13", "2031-01-01"])


@unittest.skipUnless(shutil.which("node") or os.environ.get("CI"), "needs node")   # weakened: as StoreSpan's
class ShareHeadline(unittest.TestCase):
    def test_a_result_dated_ahead_is_not_the_latest(self):   # #1671
        got = headline([("2031-01-01", ""), ("2026-05-02", "H")], [("2026-04-01", "")])
        self.assertIn("2 tests, the latest drawn May 2, 2026; 1 is outside its reference range at its latest result.", got[0])

    def test_with_every_result_dated_ahead_it_says_their_day(self):
        got = headline([("2031-01-01", "")])
        self.assertIn("the latest drawn Jan 1, 2031", got[0])

    def test_another_time_zones_today_counts(self):   # #1671: dated tomorrow by this visitor's clock
        for zone in ("America/New_York", "Pacific/Honolulu"):
            with self.subTest(zone):
                got = headline([("2026-12-14", "H"), ("2026-06-01", "")], zone=zone)
                self.assertIn("the latest drawn Dec 14, 2026; 1 is outside its reference range", got[0])


if __name__ == "__main__":
    unittest.main()
