"""dates: what date.fromisoformat, datetime.fromisoformat, isoformat() and astimezone(timezone.utc) do. Each line is
tab separated, a text being a JSON string and ! standing for refused:

  d  text  date.fromisoformat(text).isoformat()
  t  text  datetime.fromisoformat(text).isoformat()  the same without microseconds  in UTC (! without an offset, or
                                                                                  outside years 1 to 9999)
  o  ordinal  date.fromordinal(ordinal).isoformat()  its weekday()"""
import json, random
from datetime import date, datetime, timezone

CRATE = "pycompat"
# Python 3.12's, the one with this Unicode: 3.11, 3.13 and 3.14 read some of these differently
UNICODE = "15.0.0"

# every form 3.12 takes, the ones it refuses, and what its parser takes though no standard does
TEXTS = [
    # dates
    "2026-03-01", "20260301", "2026-W10-1", "2026W101", "2026-W10", "2026W10", "0001-01-01", "9999-12-31",
    "2024-02-29", "2000-02-29", "1900-02-29", "2026-02-29", "2026-02-28", "2026-04-31", "2026-13-01", "2026-00-10",
    "2026-01-00", "2026-01-32", "0000-01-01", "2026-060", "2026060", "2026-3-1", "2026-03", "202603", "2026030",
    "2026", "", "2026-03-0", "2026-03-011", "20260301xx", "2026W10123", "2026-W10xx", "2026-W10-x", "2026W10x",
    "2026-W1", "2026-W10-", "2026-W00-1", "2026-W53-1", "2025-W53-1", "2020-W53-7", "2004-W53-6", "2026-W54-1",
    "2026-W10-0", "2026-W10-8", "0001-W01-1", "0000-W01-1", "9999-W52-5", "9999-W52-6", "9999-W52-7", "2026-0301",
    "202603-01", "2026W10-1", "2026-W101", "2026/03/01", " 2026-03-01", "2026-03-01 ", "+2026-03-01", "-026-03-01",
    "２０２６-03-01", "2026-03-0١", "2026-03\x0001", "2026-03-01\x00", "20é60301", "ééé", "éééé", "1234567",
    # date and time, any separator
    "2026-03-01 08", "2026-03-01T08", "2026-03-01t08:15", "2026-03-01_08:15:30", "2026-03-01x08", "2026-03-01é08",
    "2026-03-01€08", "2026-03-01\U0001f60008", "2026-03-01\x0008", "2026-03-01008", "2026-03-01+08",
    "20260301T0815", "20260301 081530", "2026W10T08", "2026W101T08", "2026-W10T08", "2026-W10-1T08", "2026-W10-08",
    "2026-W10-0815", "2026-W10-1", "2026W1008", "2026W10108", "2026W1010815", "2026W10-08", "202603011", "2026030112",
    "2026-03-0108", "2026-03-01T", "20260301T", "2026-W10T", "2026W10T", "2026-03-01é",
    # hours, minutes, seconds and fractions
    "2026-03-01T00:00:00", "2026-03-01T23:59:59.999999", "2026-03-01T24", "2026-03-01T24:00:00",
    "2026-03-01T12:60", "2026-03-01T12:00:60", "2026-03-01T1", "2026-03-01T123", "2026-03-01T12:3",
    "2026-03-01T12:", "2026-03-01T12:34:", "2026-03-01T1234", "2026-03-01T123456", "2026-03-01T12:3456",
    "2026-03-01T1234:56", "2026-03-01T12:34:56:789", "2026-03-01T123456789", "2026-03-01T12345",
    "2026-03-01T12:34:56.", "2026-03-01T12:34:56.1", "2026-03-01T12:34:56,12", "2026-03-01T12:34:56.123",
    "2026-03-01T12:34:56.1234", "2026-03-01T12:34:56.12345", "2026-03-01T12:34:56.123456",
    "2026-03-01T12:34:56.1234567", "2026-03-01T12:34:56.999999999999", "2026-03-01T12:34:56.000000",
    "2026-03-01T12:34:56.000000999", "2026-03-01T12.5", "2026-03-01T12,5", "2026-03-01T12:34.5",
    "2026-03-01T1234.5", "2026-03-01T12:34:56.12345x", "2026-03-01T12:34:56.123456x",
    "2026-03-01T12:34:56.1234567x", "2026-03-01T12:34:56x", "2026-03-01T12x", "2026-03-01T12:34x",
    "2026-03-01T12\x00", "2026-03-01T12:34\x00", "2026-03-01T12:34:56\x00", "2026-03-01T12\x00\x00",
    "2026-03-01T12.123456\x00junk", "2026-03-01T12.12345\x00", "2026-03-01T12:34:56é",
    # offsets
    "2026-03-01T12:00Z", "2026-03-01T12:00z", "2026-03-01T12:00Zx", "2026-03-01T12:00Z\x00x", "2026-03-01TZ",
    "2026-03-01T12:00+00:00", "2026-03-01T12:00-00:00", "2026-03-01T12:00-0500", "2026-03-01T12:00+05",
    "2026-03-01T12:00+05:30:15", "2026-03-01T12:00+053015", "2026-03-01T12:00-05:30:15.000001",
    "2026-03-01T12:00+01:00:00.5", "2026-03-01T12:00+00:00:00.5", "2026-03-01T12:00-00:00:00.000001",
    "2026-03-01T12:00+00:00:01", "2026-03-01T12:00-00:00:01.5", "2026-03-01T12:00+23:59",
    "2026-03-01T12:00+23:59:59.999999", "2026-03-01T12:00-23:59:59.999999", "2026-03-01T12:00+24:00",
    "2026-03-01T12:00-24:00", "2026-03-01T12:00+23:60", "2026-03-01T12:00+22:99", "2026-03-01T12:00+99:99",
    "2026-03-01T12:00+05:99", "2026-03-01T12:00+", "2026-03-01T12:00-", "2026-03-01T12:00+5",
    "2026-03-01T12:00+053", "2026-03-01T12:00+05:", "2026-03-01T12:00+05:3", "2026-03-01T12:00+05x",
    "2026-03-01T12:00+05:00Z", "2026-03-01T12:00Z+05:00", "2026-03-01T12:00+05+05", "2026-03-01T12:00 +05:00",
    "2026-03-01T12:+05:00", "2026-03-01T12x+05:00", "2026-03-01T12.+05:00", "2026-03-01T12345+01:00",
    "2026-03-01T12:34:56x+01:00", "2026-03-01T12:34:56.123456x+01:00", "2026-03-01T12:34:56.12x+01:00",
    "2026-03-01T1+05:00", "2026-03-01T+05:00", "2026-03-01T12:00+05\x00", "2026-03-01T12:00+05:00\x00junk",
    # year 1 and 9999, where UTC can leave them
    "0001-01-01T00:00+00:00", "0001-01-01T00:00+00:00:01", "0001-01-01T00:00-00:00:01", "0001-01-01T12:00+12:00",
    "0001-01-01T11:59:59.999999+12:00", "0001-01-01T00:00-23:59", "9999-12-31T23:59:59.999999+00:00",
    "9999-12-31T23:59:59.999999-00:00:00.000001", "9999-12-31T23:59-00:01", "9999-12-31T12:00-11:59",
    "9999-12-31T12:00-12:00", "9999-12-31T00:00+23:59", "2024-03-01T00:30+01:00", "2026-01-01T00:00+05:30:15.25",
]

SEPARATORS = ["T", " ", "t", "_", "-", "+", ":", "0", "5", "é", "€", "\U0001f600", "\x00", "Z", "W"]
JUNK = list("0123456789-+:.,TWZ x") + ["\x00", "é"]


def two(rng, limit):
    """Two digits, mostly in range, sometimes just past it or far past it"""
    number = rng.randrange(limit) if rng.randrange(12) else rng.choice((limit, rng.randrange(100)))
    return f"{number:02d}"


def a_date(rng):
    number = rng.randrange(1900, 2100) if rng.randrange(3) else rng.choice((1, 9999, rng.randrange(1, 10000)))
    year = f"{number if rng.randrange(40) else 0:04d}"
    dash = rng.choice(("-", ""))
    if rng.randrange(4) == 0:
        week = rng.randrange(1, 53) if rng.randrange(4) else rng.choice((53, 52, 1, 0, 54))
        week = f"{week:02d}"
        day = rng.choice(("", dash + str(rng.randrange(1, 8)), dash + str(rng.randrange(10))))
        return year + dash + "W" + week + day
    month = rng.randrange(1, 13) if rng.randrange(10) else rng.choice((2, 0, 13))
    day = rng.randrange(1, 29) if rng.randrange(5) else rng.choice((29, 30, 31, 0, 32))
    month, day = f"{month:02d}", f"{day:02d}"
    return year + dash + month + dash + day


def a_time(rng):
    colon = rng.choice((":", ""))
    parts = [two(rng, 24), two(rng, 60), two(rng, 60)][:rng.randrange(1, 4)]
    text = colon.join(parts)
    if rng.randrange(3) == 0:
        text += rng.choice(".,") + "".join(rng.choice("0123456789") for _ in range(rng.randrange(0, 9)))
    return text


def an_offset(rng):
    if rng.randrange(8) == 0:
        return "Z"
    colon = rng.choice((":", ""))
    parts = [two(rng, 24), two(rng, 60), two(rng, 60)][:rng.randrange(1, 4)]
    text = rng.choice("+-") + colon.join(parts)
    if len(parts) == 3 and rng.randrange(3) == 0:
        text += "." + "".join(rng.choice("0123456789") for _ in range(rng.randrange(1, 8)))
    return text


def damaged(rng, text):
    """text with a character or two put in, taken out or changed"""
    for _ in range(rng.choice((1, 1, 2))):
        at = rng.randrange(len(text) + 1)
        how = rng.randrange(3)
        text = text[:at] + ("" if how == 1 else rng.choice(JUNK)) + text[at + (how != 0):]
    return text


def generated(rng, count):
    found = []
    for _ in range(count):
        text = a_date(rng)
        if rng.randrange(3):
            text += rng.choice(SEPARATORS[:4] * 4 + SEPARATORS) + a_time(rng)
            if rng.randrange(2):
                text += an_offset(rng)
        if rng.randrange(4) == 0:
            text = damaged(rng, text)
        found.append(text)
    return found


def date_of(text):
    try:
        return date.fromisoformat(text).isoformat()
    except ValueError:
        return "!"


def datetime_of(text):
    """isoformat, the same without microseconds, in UTC"""
    try:
        value = datetime.fromisoformat(text)
    except ValueError:
        return ["!", "!", "!"]
    utc = "!"
    if value.tzinfo is not None:
        try:
            utc = value.astimezone(timezone.utc).isoformat()
        except OverflowError:
            pass
    return [value.isoformat(), value.replace(microsecond=0).isoformat(), utc]


def lines():
    rng = random.Random(5)
    texts = list(dict.fromkeys(TEXTS + generated(rng, 2500)))
    found = []
    for text in texts:
        written = json.dumps(text)
        found.append("\t".join(("d", written, date_of(text))))
        found.append("\t".join(("t", written, *datetime_of(text))))
    last = date.max.toordinal()
    # the ends, each side of the ends of the 4, 100 and 400 year cycles, and any day
    ordinals = {1, 2, 59, 60, 365, 366, 1460, 1461, 36524, 36525, 146096, 146097, 146098, last - 1, last}
    ordinals.update(rng.randrange(1, last + 1) for _ in range(300))
    for ordinal in sorted(ordinals):
        day = date.fromordinal(ordinal)
        found.append(f"o\t{ordinal}\t{day.isoformat()}\t{day.weekday()}")
    return found
