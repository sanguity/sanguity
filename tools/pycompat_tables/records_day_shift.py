"""records_day_shift: how 0.4.2's own edits.py moves a time by whole days and reads how far a result is moved. A line is
a name, its arguments as a JSON list, then JSON; the server's modules are the checkout's.

  shifted  [time, days, minutes]; edits.shifted, or null where there is no such day
  shift    [time, day, days, minutes]; edits.day_shift's [days, minutes], or the sentence it refuses with
  value    [a stored value]; edits.result_shift's [days, minutes], or the sentence it refuses with
  valid    [day]; edits.valid_day's day, or {"no": the sentence it refuses with}"""
import random

from pycompat_tables._labs import line
from pycompat_tables._edits import server

CRATE = "records"
UNICODE = "15.0.0"

TIMES = ["2026-03-02", "2026-03-02T09:30", "2026-03-02T09:30:00", "2026-03-02T09:30:00.250000", "2026-03-02T23:59:59Z",
         "2026-03-08T03:00:00Z", "2026-03-08T01:30:00-05:00", "2026-11-01T01:30:00-04:00", "2026-03-02T00:10:00+13:00",
         "2026-03-02t09:30", "2026-03-02 09:30", "2026-03-02T24:00", "2026-03-02T23:60", "2026-03-02T29:00",
         "2026-03-02T09:30+0100", "2026-03-02T09:30-03", "2026-03-02T09:30z", "2026-03-02T09:30Z\n",
         "2026-03-02T09:30Z ", "2026-03-02Z", "2026-03-02T09Z", "2026-03-02T09:30\nZ", "2026-03-02T09:30\n+01:00",
         "x\nT09:30Z", "0001-01-01T00:00:00Z", "9999-12-31T23:00:00Z", "0001-01-01", "9999-12-31", "2026-02-30",
         "20260302", "2026-W10-1", "2026-03", "2026-3-2", "", "nope", "2026-03-02xx", "2026-03-02T09:30:00+05:45:30",
         "\u0662\u0660\u0662\u0666-03-02", "2026-03-02T\u0660\u0669:30Z", "2026-03-02T09:30:00+05:30\n\n"]
DAYS = [0, 0, 1, -1, 2, -2, 3, 31, -365, 4_000_000, -4_000_000, 4_000_001, None]
MINS = [0, 0, 60, -60, 30, 1440, -1440, 1441, -1441, None]
GIVEN = ["2026-03-01", "2026-03-02", "2026-03-03", "2026-03-04", "2026-03-05", "2026-03-07", "2026-03-08",
         "2026-03-09", "2026-11-01", "0001-01-01", "9999-12-31"]
VALUES = [None, "", " 2026-03-02 ", "2026-03-02\n", "2026-02-30", "0000-01-01", "2026-3-2", "20260302", 20260302, True,
          "\u0662\u0660\u0662\u0666-\u0660\u0663-\u0660\u0662", "2026-03-02x",
          "2026/03/02"]
AMOUNTS = [None, 0, 1, -3, 4_000_000, 4_000_001, 1440, 1441, -1441, 1.0, "1", True, False, 10 ** 30]


def lines():
    edits = server()[0]
    chance = random.Random("records_day_shift")

    def run(make):
        try:
            return make()
        except edits.EditError as e:
            return {"no": str(e)}

    for t in TIMES:
        for days in (0, 1, -1, 366, 4_000_000):
            for mins in (0, 60, -60):
                try:
                    said = edits.shifted(t, days, mins)
                except (ValueError, OverflowError):
                    said = None
                yield line("shifted", [t, days, mins], said)
    for _ in range(1500):
        t, day = chance.choice(TIMES), chance.choice(GIVEN)
        days, mins = chance.choice(DAYS), chance.choice(MINS)
        yield line("shift", [t, day, days, mins], run(lambda: list(edits.day_shift(t, day, days, mins))))
    seen = [{"day": d, "days": 1} for d in VALUES] + [{"day": "2026-03-02", "days": n, "mins": m} for n in AMOUNTS for m in AMOUNTS]
    for value in seen + [{}, {"day": "2026-03-02"}, {"day": "2026-03-02", "days": 1}]:
        yield line("value", [value], run(lambda: list(edits.result_shift(value))))
    for day in VALUES:
        yield line("valid", [day], run(lambda: edits.valid_day(day)))
