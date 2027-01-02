"""records_prep: the identifier 0.4.2's own visitprep.ident gives made-up upcoming items, and the line its ref_line
writes of made-up reference items (a day written as <day>): a name, what was given as JSON, then what came back."""
import random, sys

from pycompat_tables._labs import ROOT, line

CRATE = "records"

VALUES = [None, "", " ", "Made visit", "a|b", "readers:appt-1", "2026-11-10T09:00:00", "2026-02-30", "Z\u00fcrich \u2028", "a\"b'c\\",
          0, 1, -3, 10**20, 0.0, -0.0, 2.5, 1e22, 1e-7, True, False, [], ["a", 1, None, "it's"], {}, {"b": 2, "a": "'"}]
KEYS = ["key", "t", "title", "where", "who"]
# a key that is anything else is a text: another kind of value can't be joined to the identifier
NAMED = [v for v in VALUES if isinstance(v, str) or not v]


DAYS = [None, "", "2026-11-12", "2026-11-12T09:00"]
WORDS = [None, "", "Made words", "a \u00b7 b", 0, 5, 2.5]


def target(c, kind):
    if c.random() < 0.15:
        return c.choice([None, {}])
    if kind == "journal":
        t = {"t": c.choice(DAYS), "title": c.choice([None, "", "Headache"]), "severity": c.choice([None, 0, 2])}
    elif kind == "followup":
        t = {"text": c.choice([None, "", "Ask again"]), "due": c.choice(DAYS), "done": c.choice([True, False])}
    else:
        t = {"d": c.choice(DAYS), "on": c.choice([None, "2026-11-13"]), "ahead": c.choice([True, False]),
             "name": c.choice(WORDS), "value": c.choice(WORDS), "unit": c.choice(WORDS),
             "flag": c.choice([None, "High"]), "range": c.choice([None, "", "1\u20132"])}
    return {k: v for k, v in t.items() if c.random() < 0.9}


def lines():
    if ROOT not in sys.path:
        sys.path.insert(0, ROOT)
    from server import visitprep
    c = random.Random(63)
    items = [{}] + [{k: v} for k in KEYS for v in (NAMED if k == "key" else VALUES)]
    items += [{k: c.choice(NAMED if k == "key" else VALUES) for k in KEYS if c.random() < 0.7} for _ in range(300)]
    refs = []
    for _ in range(400):
        kind = c.choice(["journal", "result", "result", "followup"])
        i = {"kind": kind, "target": target(c, kind)}
        if c.random() < 0.3:
            i["gone"] = c.choice([None, "", visitprep.GONE_JOURNAL, visitprep.MOVED])
        refs.append(i)
    return ([line("ident", u, visitprep.ident(u)) for u in items]
            + [line("ref", i, visitprep.ref_line(i, lambda d: f"<{d}>")) for i in refs])
