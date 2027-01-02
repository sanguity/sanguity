"""days: a function's name, its arguments as a JSON list, then what 0.4.2's importers/common gives: days and times as
files write them, the fixed ones first, those the fixtures hold, and a seeded mixture of their parts after. What real,
iso and ymd give is [the text or null, what they noted]."""
import os, random, re

from pycompat_tables import _labs
from pycompat_tables._labs import ROOT, line

CRATE = "records"
UNICODE = "15.0.0"

FIXED = [
    "", " ", "  \t ", "2026-03-01", "2026-02-28", "2026-02-29", "2024-02-29", "2026-02-30", "2026-13-01", "2026-00-10",
    "2026-01-00", "0000-01-01", "0001-01-01", "9999-12-31", "20260301", "202603011230", "2026-0301", "202603-01",
    "2026-3-1", "26-03-01", " 2026-03-01 ", "2026-03-01\n", "2026-03-01x", "x2026-03-01", "2026-03-01T08:30",
    "2026-03-01T08:30:00", "2026-03-01T23:59:60", "2026-03-01T23:59:61", "2026-03-01T24:00", "2026-03-01T25:00",
    "2026-03-01T25", "2026-03-01T08:60", "2026-03-01T08:30:00-05:00", "2026-03-01T08:30:00Z", "2026-03-01T08:30Z",
    "2026-03-01T08:30:00.123456+01:00", "2026-03-01 08:30", "2026-02-30T08:30:00Z", "2026-02-30 and later",
    "2026-03-01T1:30", "2026-03-01T08:3", "2026-03-01T08:30:1", "2026-03-01/2026-03-04", "2026", "2026-03", "March 2026",
    "unknown", "\u0662\u0660\u0662\u0666-03-01", "\u0662\u0660\u0662\u066603\u0660\u0661", "2026-0\u0663-01",
    "2026-03-01 \u0663", "2026-03-01 \u00e9", "\uff12\uff10\uff12\uff16-03-01", "\u0662\u0660-03-01",
    "abcd-\u0663\u0663", "\u00b2026-03-01", "2026-03-01T08:30:00+24:00", "2026-03-01T08:30:00+23:59",
    "0001-01-01T00:00:00+01:00", "9999-12-31T23:00:00-05:00", "2026-03-01TZ", "ZZZZ-03-01", "2026-03-01T08:30:00ZZ",
    "2026W093", "2026-W09-3T10:00:00", "2026-03-01+01:00",
]
PARTS = (
    ["2026", "2024", "1999", "0000", "0001", "9999", "202", "\u0662\u0660\u0662\u0666"], ["-", "-", "-", "", "/", " "],
    ["01", "02", "03", "12", "13", "00", "1", "\u0660\u0663"], ["-", "-", "-", "", "."],
    ["01", "28", "29", "30", "31", "32", "00", "5"],
    ["", "", "T", "T", " ", "t"], ["", "08:30", "08:30:00", "23:59:60", "24:00", "12:60", "08", "0830", "1:05"],
    ["", "", "Z", "+00:00", "-05:00", "+0530", ".5", " x", "z", "\n"],
)


def harvest(pattern, most):
    """What the fixtures hold that matches pattern, each once, in order: at most most of them, spread over all. Not what
    the server answered (recorded/): each new recording would change which are taken"""
    found = set()
    for top, folders, files in os.walk(os.path.join(ROOT, "tests", "fixtures")):
        folders[:] = sorted(f for f in folders if f != "recorded")
        for name in sorted(files):
            if name.endswith((".xml", ".json", ".csv", ".qif", ".ofx")):
                with open(os.path.join(top, name), encoding="utf-8", errors="replace") as f:
                    found.update(re.findall(pattern, f.read(2_000_000)))
    found = sorted(found)
    return found[::max(1, len(found) // most)][:most]


def lines():
    _labs.server()
    from server.importers import common
    rng = random.Random(1)
    texts = FIXED + harvest(r"[0-9]{4}-?[0-9]{2}-?[0-9]{2}[0-9T:+.Z-]{0,20}", 400)
    for _ in range(3000):
        made = [rng.choice(part) for part in PARTS]
        if rng.randrange(8) == 0:
            made.insert(0, " ")
        texts.append("".join(made))
    out = []

    def noting(f, s):
        seen = []
        token = common._IMPOSSIBLE.set(seen)
        try:
            return [f(s), seen]
        finally:
            common._IMPOSSIBLE.reset(token)

    for s in texts:
        for f in (common.real, common.iso, common.ymd):
            out.append(line(f.__name__, [s], noting(f, s)))
        out.append(line("says_a_date", [s], common.says_a_date(s)))
        at = common.instant(s)
        out.append(line("instant", [s], at and at.isoformat()))
    return out
