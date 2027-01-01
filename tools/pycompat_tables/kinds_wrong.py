"""kinds_wrong: what 0.4.2's `kinds.wrong` says of tests/odd_records.py's records, as a server and as the phone. A
line is a name, its arguments as a JSON list, then JSON. "data" gives records and what is said of them, [server's,
phone's], the phone's null where it says the same. "whole" gives the records the "put" lines change: a place in them and
the values put there one at a time, then that pair for each value. A "field" line, with no arguments, is one place of
`kinds.PARTS` or `kinds.KEPT` and its kind, in the table's order."""
import json, os, sys

from pycompat_tables._labs import ROOT, line

CRATE = "records"
UNICODE = "15.0.0"

PUT = [None, 1.5, 5, {"a": 1}, "x", [1], True, [{"a": 1}]]
TIMES = ["2026", "2026-03", "2026-03-02", "2026-03-02 09:00", "2026-03-02T09:00:00.5+05:30", "2026-13", "2026-02-30",
         "2026-03-02T24:00", "2026-03-02T09:00x", "\u0662\u0660\u0662\u0666", "", "  ", 10 ** 30]


def server():
    """(kinds, odd_records)"""
    for folder in (ROOT, os.path.join(ROOT, "tests")):
        if folder not in sys.path:
            sys.path.insert(0, folder)
    import odd_records
    from server import kinds
    return kinds, odd_records


def made():
    """Records beyond odd_records': parts and values of every other shape"""
    ids = [None, 7, -1, 2.5, 1e999, 10 ** 30, True, [1], {"a": 1}, "a", "a'b", "a\"'\n\x00\u200b\U0001f600"]
    yield {"events": [{"id": i, "sub": 5} for i in ids] + [5, None, "x", []]}
    yield {"details": {k: {"note": 5} for k in ("1", "a'b", "\"\n\u200b", "k" * 100)}, "events": []}
    yield {"details": {"1": 5, "2": None, "3": [], "4": {"type": 5, "dx": 5}, "5": {"type": "result", "dx": 5},
                       "6": {"type": "visit", "billed": "x"}, "7": {"billed": "x"}, "8": {"type": "claim", "dx": 5},
                       "9": {"fixed": {"a": 5, "b": None, "c": {"by": 5, "was": 5}}}}}
    yield {"labs": [None, 5, "x", [], {"pts": [None, 5, [], [None, None], ["2026"], [5, "x", "x", "x", 5, 5, 5, 5, 5]],
                                     "txt": [[None], ["2026", 5, 5]]}], "costs": [None, 5, {}]}
    for watch in (5, [], "x", {}, {"metrics": 5, "tz": 5}, {"metrics": [5, None, {"pts": 5}]},
                  {"metrics": [{"pts": [[5, "x"]], "typed": [5]}], "ecg": [5], "med_doses": [[5], ["a", 5, 5, "x"]]}):
        yield {"watch": watch}
    for part in ("problems", "upcoming", "familyHistory", "milestones", "clinicWeights", "outOfPocket", "source",
                 "built", "journal", "insurance", "requests"):
        for value in (5, "x", {}, [], [None, 5, {}, [], "x"]):
            yield {part: value}
    yield {"outOfPocket": {"payments": 5}}
    yield {"outOfPocket": {"payments": [5, None, {"amount": "x"}]}}
    yield {"journal": [{}], "insurance": [{"kind": 5, "relation": 5}], "requests": [{"rule": 5}]}
    yield {"familyHistory": [{"conditions": "x"}, {"conditions": [5, {"name": 5, "death": "x"}]}]}
    yield {"events": [{"id": i, "sub": 5, "t": 5} for i in range(30)], "problems": [5] * 30}
    yield {"imports": 5, "other": {"sub": 5}}
    yield 5
    yield []


def table(kinds):
    """"place: kind" for each place of kinds.PARTS and kinds.KEPT, a place after what holds it"""
    names = ("CODE KEY OWN_KEY TEXT VALUE NAME WHEN NUMBER COUNT MEASURE FLAG SHOWN YES DAY TIME END").split()
    named = {id(getattr(kinds, n)): "".join(w.title() for w in n.split("_")) for n in names}

    def walk(kind, at):
        if id(kind) in named:
            yield f"{at}: {named[id(kind)]}"
        elif isinstance(kind, kinds.Any):
            yield f"{at}: Any"
        elif isinstance(kind, kinds.Phones):
            yield f"{at}: Phones"
            yield from walk(kind.of, at + "(phone)")
        elif isinstance(kind, kinds.Items):
            yield f"{at}: {'Once' if isinstance(kind, kinds.Once) else 'Items'}"
            yield from walk(kind.of, at + "[]")
        elif isinstance(kind, kinds.Named):
            yield f"{at}: Named"
            yield from walk(kind.of, at + ".*")
        elif isinstance(kind, kinds.Row):
            yield f"{at}: Row must={list(kind.must)}"
            for name, of in kind.cells:
                yield from walk(of, f"{at}.{name}")
        else:
            assert isinstance(kind, kinds.Fields), at
            yield f"{at}: Fields"
            for name, of in kind.fields.items():
                yield from walk(of, f"{at}.{name}")
            for value, fields in kind.by.items():
                for name, of in fields.items():
                    yield from walk(of, f"{at}(type={value}).{name}")

    for part, kind in kinds.PARTS.items():
        yield from walk(kind, part)
    for part, kind in kinds.KEPT.items():
        yield from walk(kind, "kept " + part)


def lines():
    kinds, odd_records = server()

    def said(data):
        if not isinstance(data, dict):
            return [[], None]
        data = {"events": [], "details": {}, "labs": [], "costs": [], **data}
        out = []
        for phone in (False, True):
            before, kinds.config.PHONE = kinds.config.PHONE, phone
            try:
                out.append(kinds.wrong(data))
            finally:
                kinds.config.PHONE = before
        return [out[0], None if out[0] == out[1] else out[1]]

    # read back from JSON, so that a value put in one place isn't in others that share its list
    whole = json.loads(json.dumps(odd_records.whole()))
    out = [line("field", [], f) for f in table(kinds)]
    out.append(line("whole", [], whole))
    datas = list(made())
    datas += [odd_records.odd(v) for v in (5, "x")]
    out += [line("data", [d], said(d)) for d in datas]
    times = (["events", 0, "end"], ["clinicWeights", 0, 0], ["labs", 0, "pts", 0, 0], ["watch", "heights", 0, 0])
    for path in odd_records.places(whole):
        path = list(path)
        values = PUT + (TIMES if path in times else [])
        out.append(line("put", [path, values], [said(odd_records.put(whole, path, v)) for v in values]))
    return out
