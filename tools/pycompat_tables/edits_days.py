"""Lab results shown on another day, and lab days and lab events dated anew beside them (`_corrected.py` says what a line
is)"""
from ._corrected import Made, a_correction, drawn
from .edits_made import a_profile, edit

CRATE = "actions"
GZIP = True
ACTIONS = ("date", "date", "date", "hide", "merge")
WEIGHTS = {"day": 12, "edit": 4, "undo": 4, "list": 2}


def by_hand(s):
    points = [["2026-03-07T23:40:00", 5.0, None, None, "", "5.0", ""], ["2026-03-07T08:00:00Z", 6.0, None, None, "", "<6", ""]]
    words = [["2026-03-07", "Trace", "", ""]]
    rows = a_profile()
    rows["series"] = [{"id": 1, "profile_id": 1, "import_id": 1, "body": {"name": "ALT", "unit": "U/L", "txt": words}, "key_hash": ""}]
    rows["results"] = [{"id": n, "profile_id": 1, "import_id": 1, "series_id": 1, "body": p} for n, p in enumerate(points, 1)]
    at = lambda day, n=0, value="5", **more: {"do": "day", "body": {"day": day, "imp": 1, "test": "ALT", "unit": "u/l", "t": (points + words)[n][0], "value": value, **more}}   # noqa: E731
    again = lambda day, n, **more: {"do": "day", "body": {"day": day, "edit": n, **more}}   # noqa: E731
    listed = {"do": "list"}
    # the same number however it is written, a comparator with it, words as they are
    yield rows, [at("2026-03-08", value=v) for v in ("5", " 5.00 ", "5,0", "<5", "five", "")], False
    yield rows, [at("2026-03-08", 1, v) for v in ("6", "< 6.0", "<6")], False
    yield rows, [at("2026-03-08", 2, v) for v in ("trace", " Trace")], False
    # a series of the watch's own isn't one of the records' results
    worn = {**rows["series"][0], "body": {**rows["series"][0]["body"], "watch": True}}
    yield {**rows, "series": [worn]}, [at("2026-03-08"), at("2026-03-08", 2, "Trace")], False
    # moved again and again it remembers the first; back on its own day nothing is left, unless a draw's date was fixed
    yield rows, [at("2026-03-08"), again("2026-03-09", 1), again("2026-03-10", 2), listed, again("2026-03-07", 3), listed], False
    fixed = a_correction(s, 1, "day:1", "date", None, {"was": {"k": "lab"}, "t": "2026-03-09T00:00:00"})
    yield {**rows, "edits": [fixed]}, [at("2026-03-08"), again("2026-03-07", 2), listed], False
    # as far as the page says for a time with its offset, and no further than that can be
    yield rows, [at(day, 1, "<6", days=d, mins=m) for day, d, m in (("2026-03-08", 1, 0), ("2026-03-09", 4, 0), ("2026-03-09", 5, 0), ("2026-03-08", 1, 1440), ("2026-03-08", 1, 1441), ("2026-03-08", 4_000_001, 0), ("2026-03-07", 0, 0), ("2026-03-07", 0, 90))], False
    for value in ({"day": "2026-03-08", "days": 1}, {"day": "x", "days": 1, "was": {"t": "2026-03-07"}}, {"day": "2026-03-08", "days": "1", "was": {"t": "2026-03-07"}}, None, {"day": "2026-03-08", "days": 1, "was": {}}):
        yield {**rows, "edits": [a_correction(s, 1, "pt", "result_day", None, value)]}, [again("2026-03-09", 1), {"do": "undo", "id": 1}], False


def lines():
    made = Made()
    for rows, steps, phone in by_hand(made.s):
        yield made.case(rows, steps, phone)
    yield from drawn(made, 333, 110, WEIGHTS, ACTIONS, ("result_day", "date", "hide")[1:], share=.85)
