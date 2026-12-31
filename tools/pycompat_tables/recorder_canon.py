"""recorder_canon: what tools/recorder/canon.py writes, for the Rust writer of the same form. Fields are JSON strings,
tabs between: the kind, the input as JSON, and canon.dumps() of it. The kinds: "value", a plain value; "set", the set of
a list's texts; "check", a warning shown open; "notread", [text, file, why]; "refused", [type, words]."""
import json, os, sys

CRATE = "records"

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
for _path in (ROOT, os.path.join(ROOT, "tools", "recorder")):
    if _path not in sys.path:
        sys.path.insert(0, _path)   # for the server's warning classes and the recorder's writer

VALUES = [
    None, True, False, 0, 5, -1, 2**63 - 1, -2**63, 2**63, 10**30,
    0.0, -0.0, 5.0, 0.1, 1e16, 1e15, 1e-05, 0.0001, 1e300, 5e-324, float("inf"), float("-inf"), float("nan"),
    "", "Kalium", "~", "~x", "a\"b\\c/d", "\b\t\n\f\r", "\x00\x01\x1f", "\x7f", "\x80\xa0\xe9\u2028\u2029", "\ufffd",
    "\U0001f600", "\U0010ffff",
    [], {}, [[]], [{}], {"": []}, {"a": {}}, [1, [2.5, ["x", None]], {"k": [True, False]}],
    {"~check": "a key that only looks like a mark"}, {"~": 1, "~~": 2, "a~": 3},
    {"b": 1, "a": 2, "B": 3, "\U00010000": 4, "\uffff": 5},
    {"data": {"events": [], "labs": [{"pts": [["2025-03-14T12:00:00", 5, None, 17.5, "", "5", "CSV"]]}]}},
]
SETS = [[], ["a.csv"], ["b.csv", "a.csv", "a b.csv"], ["z.csv", "\xe9.csv", "A.csv", "~.csv", "\U0001f600.csv"]]
CHECKS = ["", "Check the dates.", "a\u2028b"]
NOT_READ = [["Not read: a.csv is empty.", "a.csv", True], ["", "sub/b.csv", False]]
REFUSED = [["ValueError", "No lab results."], ["UnicodeDecodeError", "'utf-16-le' codec can't decode"]]


def lines():
    import canon
    from server.importers.common import Check, NotRead
    made = [("value", v, v) for v in VALUES]
    made += [("set", names, set(names)) for names in SETS]
    made += [("check", text, Check(text)) for text in CHECKS]
    made += [("notread", parts, NotRead(*parts)) for parts in NOT_READ]
    made += [("refused", parts, canon.Refused(*parts)) for parts in REFUSED]
    return ["\t".join(json.dumps(part) for part in (kind, json.dumps(said), canon.dumps(value)))
            for kind, said, value in made]
