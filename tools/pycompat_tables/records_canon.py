"""records_canon: what tools/recorder/record.py writes in place of a large layer, a count and a hash for each section,
for the Rust tests that compare with such a file. One value a line, tabs between, each field as JSON: the random values
given out, the value, and the summarised text."""
import json, os, sys

CRATE = "records"

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
for _path in (ROOT, os.path.join(ROOT, "tools", "recorder")):
    if _path not in sys.path:
        sys.path.insert(0, _path)

FIRST, SECOND = "0123456789abcdef", "Zz9_-Zz9_-"
CASES = [
    ([], {"a": [1, 2.0, -0.0, 1e16], "b": {}, "c": None}),
    ([], [1, 2]),
    ([FIRST], {"id": FIRST, "n": 1}),
    ([FIRST, SECOND], {"one": ["x" + SECOND + "y", FIRST], "two": {"k": FIRST + SECOND, "~m": SECOND}}),
    ([FIRST, FIRST + "00"], {"long": FIRST + "00", "short": FIRST}),
    (["12345678", "short"], {"digits": "12345678", "short": "short"}),
    ([SECOND], {SECOND: {"text": "a " + SECOND + " b"}, "Kalium \u00e9\U0001f600": [SECOND, SECOND]}),
]


def lines():
    import record
    large, record.LARGE = record.LARGE, 0
    try:
        return ["\t".join(json.dumps(part) for part in (
            random, json.dumps(value), record.written(value, None, False, "/no-such-work-folder", random)))
            for random, value in CASES]
    finally:
        record.LARGE = large
