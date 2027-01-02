"""records_js_numbers: numbers and times as server/series.py writes and reads them, for the Rust that draws the charts.
One case a line, tabs between: what is asked, its input as JSON, and what Python answers as JSON. A number to print is
given as its repr, so that those JSON has no word for are among them."""
import json, os, random, sys, zoneinfo

CRATE = "records"

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

EDGES = [0.0, -0.0, 5.0, -5.0, 0.5, -0.4, 0.005, 0.125, 1.005, 2.675, 112.5, -112.5, 99.995, 99.95, 9.995, 10.0, 100.0,
         1e-06, 9.999999e-07, 1e-07, -1.5e-07, 1e15, 1e16, 123456789012345.67, 999999999999999.9, 1e20, 1e21, -1e21,
         1.7976931348623157e308, 5e-324, 2.5e22, 0.1 + 0.2, 1 / 3, float("inf"), float("-inf"), float("nan")]
UNITS = ["", " mg/dL", " x10E3/uL", "%"]
BOUNDS = ["", "<", ">", "<=", "=<", ">=", "=>", "≤", "≥", " <", "< ", "< or = ", "<OR=", "> = "]
VALUES = ["4.2", "4,5", "0,500", "1,250", "1.250,5", "1,250.5", "1 250", "1\u00a0250", "1'250", "007", ".5", "5.", "1.2E-3",
          "3e5", "1.2e+2", "Negative", "", "12 34", "+4", "-4.50", "0", "0.000", "1..2", "1.2.3", "١٢", "5 mg", "e5",
          "1e", "<<5", "inf", "nan", "1_000", "100,000,000", "12,34,567"]
ZONES = ["UTC", "America/New_York", "Europe/London", "Australia/Lord_Howe", "Asia/Kathmandu"]
TIMES = ["2026", "2026-03", "2026-03-08", "2026-03-08T02:30", "2026-03-08 02:30:15.1234", "2026-11-01T01:30:00",
         "2026-03-05:00", "2026-05:00", "2026-0530", "2026+05", "2026-03-05T10:00Z", "2026-03-05t10:00z",
         "2026-03-05T10:00+05:45", "2026-03-05T10:00-0500", "2026-03-05T10:00+24:00", "2026-03-05T10:00+05:60",
         "2026-03-05Z", "2026-03-05+01:00", "2026-00-00", "2026-02-30", "2026-13-01", "2026-01-32", "0000-01-01",
         "0001-01-01T00:00+01:00", "9999-12-31T23:59:59Z", "9999-12-31", "2026-03-05T24:00:00", "2026-03-05T24:00:01",
         "2026-03-05T23:60", "2026-03-05T10", "20260305", " 2026-03-05", "2026-03-05 ", "2026-1-5", "2026.3.5", "2026/03/05",
         "1/5/2026", "1/5/26", "12/31/99", "1/5/202", "13/1/2026", "Jan 5, 2026", "january 5 2026", "5 January 2026",
         "29 JUL 95", "Foo 5 2026", "5 Ja 2026", "Jan 5, 2026 3:05 PM", "Jan 5, 2026, 12:00am", "Jan 5 2026 13:00 pm",
         "Jan 5 2026 0:30", "1/5/2026, 10:11:12", "  5 Mar 2026  ", "Jan  5,2026", "Jan5 2026", "2026-1-5 9:05 a m",
         "sample 5", "2026-03-05T10:00:00+0500x"]


def answers():
    from server import series

    def clock(zone):
        return series._Zone(zoneinfo.ZoneInfo(zone))

    def read(text):
        got = series._read(text)
        return None if got is None else [got[0], repr(got[1]), got[2]]

    r = random.Random(20270101)
    numbers = list(EDGES)
    for _ in range(140):
        x = r.choice([r.uniform(-1000, 1000), r.randrange(-100000, 100000) / 8, r.randrange(1, 10 ** 6) * 10.0 ** r.randrange(-12, 20),
                      (2 * r.randrange(0, 5000) + 1) / 2 ** r.randrange(1, 6)])
        numbers.append(x)
    for x in numbers:
        yield "js", repr(x), series._js(x)
        for places in (0, 1, 2, 3, 10):
            yield "fixed", [repr(x), places], series._fixed(x, places)
        if x == x and abs(x) != float("inf"):
            yield "short", repr(x), series._short(x)
        sig = r.choice([1, 2, 3, 4, 7, 17, 200])
        yield "figures", [repr(x), sig], series._figures(x, sig)
    texts = [b + v for b in BOUNDS for v in r.sample(VALUES, 7)] + VALUES
    texts += ["".join(r.choice("0123456789.,eE+-<>= \u00a0\u202f'") for _ in range(r.randrange(1, 9))) for _ in range(300)]
    for text in texts:
        yield "read", text, read(text)
        yield "decimals", text, series._decimals(text)
        yield "shaped", text, series._shaped(text)
    # a second past the minute's last, a year of two figures on each side of the turn, a day of three figures and a
    # comma left at the end
    odd = ["2026-01-01T10:00:61", "1/5/49", "1/5/60", "005 Jan 2026", "Jan 5, 2026,", "Jan 5, 2026, "]
    times = [(z, t) for z in ZONES for t in [*TIMES, *odd]]
    for _ in range(600):
        t = f"{r.choice([1969, 2011, 2026, 2038]):04}-{r.randrange(1, 13):02}-{r.randrange(1, 32):02}T{r.randrange(0, 25):02}:{r.choice([0, 15, 30, 59]):02}"
        times.append((r.choice(ZONES), t + r.choice(["", "", "Z", "+13:00", "-09:30"])))
    for zone, text in times:
        # (the machine's zone reads a time typed with AM or PM: set here, so that no table depends on where it is made)
        here = os.environ.get("TZ")
        os.environ["TZ"] = "Pacific/Auckland"
        series.time.tzset()
        try:
            here_ms = clock(zone).instant(text)
            there = None if here_ms is None else clock(zone).day(here_ms)
        finally:
            if here is None:
                del os.environ["TZ"]
            else:
                os.environ["TZ"] = here
            series.time.tzset()
        yield "instant", [zone, text], [here_ms, there]


def lines():
    return ["\t".join((kind, json.dumps(given), json.dumps(got))) for kind, given, got in answers()]
