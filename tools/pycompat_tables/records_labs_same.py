"""records_labs_same: what 0.4.2's own crossmatch.py makes of made-up lab results: which two are possibly the same,
what the answers about pairs make of the records, and what the drawer's rows say of the results. A line is a name, its
arguments as a JSON list, then JSON; the server's modules are the checkout's.

  match  [series a, point a, series b, point b]; crossmatch.match
  apply  [records, answers (same_results rows), users]; [the records after crossmatch.apply, then after
         crossmatch.copies]
  marks  [records, hidden]; the records after crossmatch.unlisted and crossmatch.word_flags
  words  [a drawer row]; crossmatch.other_words
  keys   [key a, import a, key b, import b]; [crossmatch.keys_for's two keys, crossmatch.pair_hash of them]

The answers are read from a database of those rows, its values unsealed and the pepper bytes 32 to 63."""
import copy, hashlib, hmac, json, random, sqlite3, sys

from pycompat_tables._labs import ROOT, line

CRATE = "records"
UNICODE = "15.0.0"

PEPPER = bytes(range(32, 64))


def server():
    """(common, crossmatch, crypto, security)"""
    if ROOT not in sys.path:
        sys.path.insert(0, ROOT)
    from server import crossmatch, crypto, security
    from server.importers import common
    return common, crossmatch, crypto, security


# a test's names, and its units, each with what 12.1 of its first unit is in it
TESTS = [
    (["Hemoglobin", "HGB", "Hgb"], [("g/dL", 1), ("g/L", 10), ("G/DL", 1), ("mg/dL", 1000), ("g/100mL", 1)]),
    (["Potassium", "Potassium, Blood", "K"], [("mmol/L", 1), ("mEq/L", 1), ("umol/L", 1000), ("mg/dL", 1)]),
    (["Glucose", "Glucose, Blood"], [("mg/dL", 1), ("g/L", 0.01), ("mmol/L", 1), ("mg/L", 10)]),
    (["Glucose (urine)"], [("mg/dL", 1), ("g/L", 0.01)]),
    (["WBC", "White Blood Cell Count"], [("K/uL", 1), ("10*9/L", 1), ("10*3/uL", 1), ("/uL", 1000), ("cells/uL", 1000)]),
    (["MCHC"], [("g/dL", 1), ("%", 1), ("g/L", 10)]),
    (["Made Up Test", "made up test"], [("", 1), ("U/L", 1), ("IU/L", 1)]),
]
CODES = ["718-7", "2823-3", "2345-7", "6690-2"]
TIMES = ["2026-03-02", "2026-03-02T00:00:00", "2026-03-02T12:00:00", "2026-03-02T12:00:00Z", "2026-03-02T09:00:00",
         "2026-03-02T09:00:59", "2026-03-02T09:14:00", "2026-03-02T09:15:00", "2026-03-02T09:16:00",
         "2026-03-02T09:30:00", "2026-03-02T09:05:00+00:00", "2026-03-02T04:10:00-05:00", "2026-03-02T21:30:00-05:00",
         "2026-03-03T02:40:00Z", "2026-03-03T02:40:00", "2026-03-03", "2026-03-02T23:55:00", "2026-03-03T00:05:00",
         "2026-03-03T00:05:00+00:00", "2026-03-02T23:55:00+00:00", "2026-03-02T09:00", " 2026-03-02T09:00:00 ",
         "2026-03-02 09:01:00", "9999-03-02T09:00:00", "0001-03-02T09:00:00", "March 2", "", "2026-13-40"]
SHOWN = [None, None, None, "", "12.10", "12,1", "<12.1", "< 12.1", "<=12.1", "=<12.1", "≤ 12.1", ">12.1", ">= 12.1",
         "> OR = 12.1", "1.21E1", "Negative", "1,250", "12.1 H", "0.5", "<0.5"]
RANGES = [(None, None, "", ""), (None, None, "", ""), (3.5, 5.1, "", ""), (3.5, 5.1, "L", ""), (3.5, 5.3, "", ""),
          (None, 5, "H", "<"), (None, 5, "", ""), (11, 17, "HH", ""), (None, None, "critical high", ""),
          (None, None, "A", ""), (None, None, "N", ""), (12.5, None, "", ">"), (1, 20, "", "")]
NUMBERS = [12.1, 12.1, 12.1, 12.1, 12.2, 0.5, 5, 1250, 9007199254740992, 9007199254740993, 0, -0.0, None]


def scaled(x, by):
    if x is None:
        return None
    y = round(x * by, 6)
    return int(y) if y == int(y) and isinstance(x, int) else y


def series(chance, test=None, n=0):
    names, units = test or chance.choice(TESTS)
    unit, by = chance.choice(units[:2] if chance.random() < 0.7 else units)
    s = {"name": chance.choice(names), "unit": unit}
    if chance.random() < 0.9:
        s["imp"] = chance.choice([1, 2, 2, 3, None])
    code = CODES[TESTS.index((names, units)) % len(CODES)]
    way = chance.randrange(12)
    if way == 0:
        s["loinc"] = code
    elif way == 1:
        s["key"] = f"loinc:{code}|{unit}"
    elif way == 2:
        s["key"] = "made:shared"
    elif way == 3:
        s["loinc"] = chance.choice(CODES)
    return s, by


def point(chance, by, times=TIMES, numbers=NUMBERS):
    x = chance.choice(numbers)
    y = scaled(x, by)
    p = [chance.choice(times), y]
    if y is None:
        p = [p[0], 1]
    if chance.random() < 0.85:
        lo, hi, flag, edge = chance.choice(RANGES)
        p += [scaled(lo, by), scaled(hi, by), flag]
        if chance.random() < 0.6:
            p += [chance.choice(SHOWN), chance.choice([None, "lab"])]
            if edge or chance.random() < 0.1:
                p += [edge or None]
    return p


def pairs(crossmatch, chance):
    for _ in range(1200):
        test = chance.choice(TESTS)
        sa, by_a = series(chance, test)
        sb, by_b = series(chance, test if chance.random() < 0.95 else None)
        near = chance.random() < 0.7
        times = [chance.choice(TIMES)] if near and chance.random() < 0.5 else chance.sample(TIMES, 2) if near else TIMES
        numbers = [chance.choice(NUMBERS[:-1])] if chance.random() < 0.8 else NUMBERS
        pa, pb = point(chance, by_a, times, numbers), point(chance, by_b, times, numbers)
        yield [sa, pa, sb, pb], crossmatch.match(sa, pa, sb, pb)


def shown_of(p):
    return str(p[5]) if len(p) > 5 and p[5] not in (None, "") else str(p[1])


def row_of(chance, s, p):
    rng = chance.choice(["", "", "3.5-5.1", "<5", "11-17 g/dL"])
    unit = s["unit"] if chance.random() < 0.9 else chance.choice(["g/L", "mg/dL", ""])
    name = s["name"] if chance.random() < 0.8 else chance.choice(["Glucose", "HGB", "Potassium", "Other name", ""])
    value = shown_of(p) if chance.random() < 0.9 else chance.choice(["12.10", "1.21E1", "12", "Negative"])
    row = [name, value, unit, rng, chance.choice(["", "", "", "H", "L", "A", "HH", "N"])]
    return row[:chance.choice([5, 5, 5, 2, 3, 4])]


def scene(crossmatch, common, chance):
    """Made-up records of one test or two from a few imports, with the drawer's rows and lab days for them"""
    tests = chance.sample(TESTS, chance.choice([1, 1, 1, 2]))
    numbers = [chance.choice([12.1, 0.5, 5])] * 4 + [12.2]
    times = chance.sample(TIMES[:12], chance.choice([1, 2, 3]))
    labs = []
    for _ in range(chance.randrange(2, 7)):
        s, by = series(chance, chance.choice(tests))
        s["pts"] = [point(chance, by, times, numbers) for _ in range(chance.choice([1, 1, 2, 3]))]
        if chance.random() < 0.12:
            s["txt"] = [[chance.choice(times), "Detected"]]
        if chance.random() < 0.1:
            s["editedDay"] = {str(chance.randrange(3)): {"id": 1, "was": "2026-03-01", "t": chance.choice([times[0], ""])},
                              "t0": {"id": 2, "t": times[0]}}
        if chance.random() < 0.1:
            s["onDraw"] = {str(chance.randrange(3)): 900, "t0": 901}
        if chance.random() < 0.15:
            s["_idents"] = [f"made {len(labs)}"]
        if chance.random() < 0.04:
            s["watch"] = True
        if chance.random() < 0.05:
            s["reported"] = "HGB"
        labs.append(s)
    events, details, days = [], {}, {}
    items = {}
    for s in labs:
        for p in s["pts"]:
            if chance.random() < 0.15:
                continue
            day = str(p[0])[:10]
            at = (s.get("imp"), day)
            if at not in items or chance.random() < 0.15:
                eid = len(events) + 1
                events.append({"id": eid, "k": "labitem", "t": p[0], "title": "Made-up order", **({"imp": at[0]} if at[0] else {})})
                details[str(eid)] = {"type": "result", "rows": [], "keys": [], "order": f"Order {eid}"}
                if chance.random() < 0.15:
                    details[str(eid)]["report"] = "Made-up report"
                items[at] = eid
                days.setdefault((at, chance.randrange(8) == 0 and eid), []).append(eid)
            d = details[str(items[at])]
            d["rows"].append(row_of(chance, s, p))
            d["keys"].append(f"key {len(d['rows'])}")
    for n, ((at, _), ids) in enumerate(days.items()):
        eid = 100 + n
        rows = sum(len(details[str(i)]["rows"]) for i in ids)
        events.append({"id": eid, "k": "lab", "t": at[1], "title": f"{rows} lab results", "sub": "Made-up orders", **({"imp": at[0]} if at[0] else {})})
        details[str(eid)] = {"type": "labday", "ids": list(ids)}
    if events and chance.random() < 0.1:   # an event merged into another: its rows came in elsewhere
        d = details.get("1")
        if d and d.get("rows"):
            d["rowsFrom"] = [chance.choice([[2, "2026-03-02T09:00:00"], [3, "2026-03-03"], None]) for _ in d["rows"]]
    return {"events": events, "details": details, "labs": labs}


def answers(crossmatch, common, chance, data):
    """Answers about some of the scene's pairs: mostly ones that match, some that don't, some gone"""
    labs = data["labs"]
    held = [(i, n) for i, s in enumerate(labs) if not s.get("watch") for n in range(len(s["pts"]))]
    found = crossmatch.candidates(labs)
    picked = chance.sample(found, min(len(found), chance.choice([0, 0, 1, 2, 3, 6])))
    if len(held) > 1 and chance.random() < 0.3:
        picked.append(tuple(chance.sample(held, 2)))
    out, seen = [], set()
    for (i, n), (j, m) in picked:
        ka, kb = crossmatch.pair_keys(labs[i], n, labs[j], m)
        if chance.random() < 0.05:
            kb += " gone"
        if ka == kb or (pair := crossmatch.pair_hash(ka, kb)) in seen:
            continue
        seen.add(pair)
        value = chance.choice([None, {"sides": [{"imp": 1, "name": "Made Up"}]}, {"sides": [], "by": "from a file"},
                               {"by": "from a file"}])
        out.append([len(out) + 1, pair, ka, kb, chance.choice([1, 1, 1, 0]), value, chance.choice([1, 2, None, 9]), 1794744000 + len(out)])
    return out


USERS = [[1, "made-up"], [2, ""]]


def keys(crossmatch, chance):
    said = ["pt\x1fmade:glucose\x1fmg/dl\x1f2026-03-02\x1f90", "pt\x1fn:potassium\x1fmmol/l\x1f2026-03-02\x1f4.1",
            "\uffff", "\U00010000", "a", "b"]
    for _ in range(200):
        a = chance.choice(said)
        b = chance.choice([a, a, chance.choice(said)])
        ia, ib = chance.choice([None, 1, 2, -1]), chance.choice([None, 1, 3])
        pair = crossmatch.keys_for(a, ia, b, ib)
        yield [a, ia, b, ib], [*pair, crossmatch.pair_hash(*pair)]


def applied(crossmatch, common, chance, count):
    def scenes():
        yield from arranged(crossmatch)
        for _ in range(count):
            data = scene(crossmatch, common, chance)
            yield data, answers(crossmatch, common, chance, data)

    for data, rows in scenes():
        db = sqlite3.connect(":memory:")
        db.row_factory = sqlite3.Row
        db.executescript("""
            CREATE TABLE same_results (id INTEGER PRIMARY KEY, profile_id INTEGER, pair TEXT, a_key TEXT, b_key TEXT,
                                       same INTEGER, value TEXT, created_by INTEGER, at INTEGER);
            CREATE TABLE users (id INTEGER PRIMARY KEY, username TEXT);""")
        db.executemany("INSERT INTO users VALUES (?,?)", USERS)
        for r in rows:
            db.execute("INSERT INTO same_results VALUES (?,1,?,?,?,?,?,?,?)",
                       (r[0], r[1], r[2], r[3], r[4], None if r[5] is None else json.dumps(r[5]), r[6], r[7]))
        after = crossmatch.apply(db, 1, copy.deepcopy(data))
        crossmatch.copies(after, {r[1] for r in rows if not r[4]})
        yield [data, rows, USERS], after


WORDS = ["Detected", "Not Detected", "Negative", "Positive", "neg", "None seen", "Nonreactive", "Non-Reactive", "Yellow",
         "Straw", "None", "Few", "Trace", "1+", "Clear", "Slightly Cloudy", "Low-positive", "<1:40", "1:160", "> 1:80",
         "1:40 H", "Reactive", "Normal", "Absent"]
EXPECTED = ["", "Negative", "[Negative]", "*Not detected", "Not-Detected", "None-Few", "Colorless-Yellow",
            "Yellow, Straw", "Clear to Slightly Hazy", "Negative or Trace", "Neg mg/dL", "NEGATIVE /HPF", "0-5 /HPF",
            "<1:40", "Titer <1:40", "Negative at 1:40", "Negative: <1:80 titer", "<1:40 (negative)", "See note",
            "See below", "Not Estab.", "Not Applicable", "None Given", "N/A", "NA", "Non Reactive", "not - detected",
            "no - growth", "None - detected", "Nonreactive after 5 days", "Negative (neg)", "Negative/Positive",
            "Pale Yellow - Dark Yellow", "3.5-5.1", "Positive | Negative", "Negative; Trace", "Reference: none",
            "< or = 5", "(none)", "Yellow-Green", "dark yellow", "No growth after 48 hours", "Not detected N/mL"]
UNITS = ["", "mg/dL", "/HPF", "titer", "N/mL", None]
FLAGS = ["", "", "", "A", "H", "N", "Normal", "No", "false", "Abnormal", None]


def worded(chance):
    row = [chance.choice(["HIV", "Made Up Test", "Color"]), chance.choice(WORDS + EXPECTED[:6]), chance.choice(UNITS),
           chance.choice(EXPECTED + [None, 5]), chance.choice(FLAGS)]
    return row[:chance.choice([5, 5, 5, 4, 3, 2])]


def words(crossmatch, chance):
    seen = [["Color", "Yellow", "", "Yellow, Straw"], ["HIV", "Detected", "", "Not Detected"], ["ANA", "1:160", "", "Negative at 1:40"],
            ["HBV", "pos", "", "Positive"], ["HBV", "Neg", "", "Not Detected"], ["ANA", "<1:40", "", "<1:40 negative"]]
    for row in seen + [worded(chance) for _ in range(700)]:
        yield [row], crossmatch.other_words(row)


def flagged(chance):
    """Records with results in words and the rows their reports print, and those hidden by hand"""
    names = ["Hep B Surface Ag", "HIV", "Glucose (urine)", "Color"]
    called = {"Glucose (urine)": ["Glucose", "Glucose (urine)"]}
    days = ["2026-03-02", "2026-03-03", "2026-03-04"][:chance.choice([1, 2, 2, 3])]
    times = [f"{d}{t}" for d in days for t in ("", "T09:00:00")]
    said = chance.sample(["Detected", "Negative", "Yellow", "Not Detected"], 2)
    labs = []
    for _ in range(chance.randrange(1, 4)):
        name = chance.choice(names[:chance.choice([1, 2, 4])])
        s = {"name": name, "unit": "", "pts": [], "txt": [[chance.choice(times), chance.choice(said)] for _ in range(chance.randrange(1, 4))]}
        if chance.random() < 0.9:
            s["imp"] = chance.choice([1, 1, 2])
        if chance.random() < 0.15:
            s["reported"] = "Reported Name"
        if chance.random() < 0.1:
            s["savedAs"] = "Saved Name"
        if chance.random() < 0.2:
            s["pts"] = [[chance.choice(times), 5], [chance.choice(times), 7]]
        if chance.random() < 0.2:
            s["onDraw"] = {chance.choice(["0", "t0", "t1"]): chance.choice([0, 900, False, None])}
        if chance.random() < 0.04:
            s["watch"] = 1
        labs.append(s)
    sets = [{"events": [], "details": {}}, {"events": [], "details": {}}]
    items = {}

    def filed(into, imp, t, row, kind="labitem"):
        """Put a row into the lab event of its import and time, made if there is none"""
        at = (into, imp, t, kind)
        if at not in items:
            eid = 500 * into + 1 + len(sets[into]["events"])
            sets[into]["events"].append({"id": eid, "k": kind, "t": t, **({"imp": imp} if imp else {})})
            sets[into]["details"][str(eid)] = {"rows": []}
            items[at] = str(eid)
        sets[into]["details"][items[at]]["rows"].append(row)

    flags = chance.choice([[""], ["", "", "A"], ["A"], ["H"], ["A", "H"], ["", "N"]])
    ranges = chance.choice([[""], ["Negative"], ["", "Negative", "Not detected"], ["Yellow, Straw"], ["Negative at 1:40"]])
    for s in labs:
        for t, value in s["txt"]:
            if chance.random() < 0.12:
                continue
            name = chance.choice(called.get(s["name"], [s["name"]]) * 5 + ["Reported Name", "Saved Name", "By code only"])
            row = [name, chance.choice([value] * 8 + ["  DETECTED ", "5"]), "", chance.choice(ranges), chance.choice(flags)]
            row = row[:chance.choice([5] * 12 + [4, 2])]
            when = t if chance.random() < 0.85 else chance.choice(times)
            filed(int(chance.random() < 0.15), s.get("imp"), when, row,
                  chance.choice(["labitem"] * 10 + ["procedure", "lab"]))
            if chance.random() < 0.12:   # another import's, brought again
                filed(0, s.get("imp"), when, [*row[:3], chance.choice(EXPECTED), chance.choice(flags)])
    if sets[0]["events"] and chance.random() < 0.05:
        sets[0]["details"][str(sets[0]["events"][0]["id"])] = {"text": "Made up"}
    data, hidden = sets
    data["labs"] = labs
    return data, hidden


def marked(crossmatch, chance, count):
    for data, hidden in [*arranged_marks(), *(flagged(chance) for _ in range(count))]:
        after = copy.deepcopy(data)
        crossmatch.unlisted(after, copy.deepcopy(hidden))
        crossmatch.word_flags(after, copy.deepcopy(hidden))
        yield [data, hidden], after


def one(name, imp, *pts, **more):
    return {"name": name, "unit": "", **({"imp": imp} if imp else {}), "pts": [list(p) for p in pts], **more}


def item(eid, imp, t, *rows, **more):
    return ({"id": eid, "k": "labitem", "t": t, "imp": imp}, {"rows": [list(r) for r in rows], **more})


def records_of(labs, *items):
    return {"events": [e for e, _ in items], "details": {str(e["id"]): d for e, d in items}, "labs": labs}


def same(crossmatch, data, pairs, said=1):
    """Answers that these results, (series, point) and (series, point), are the same (or, said 0, are not)"""
    labs, out = data["labs"], []
    for (i, n), (j, m) in pairs:
        ka, kb = crossmatch.pair_keys(labs[i], n, labs[j], m)
        out.append([len(out) + 1, crossmatch.pair_hash(ka, kb), ka, kb, said, None, None, 0])
    return out


DAY = "2026-03-02"
BIG, ROUND = 10 ** 29 + 1, 10 ** 29


def arranged(crossmatch):
    """Scenes the random ones seldom or never make: (records, answers)"""
    p, q, r = (DAY, 1), (DAY, 2), (DAY, 3)
    # a number with more digits than a product keeps, in either order
    for first, second in ((BIG, ROUND), (ROUND, BIG), (BIG, BIG)):
        yield records_of([one("A", 1, (DAY, first)), one("A", 2, (DAY, second))]), []
    # three imports: a result that keeps one row and loses another, its lists shorter than its rows
    labs = [one("A", 1, q), one("A", 2, q), one("B", 2, p), one("B", 3, p)]
    data = records_of(labs, item(1, 1, DAY, ["A", "2"]), item(2, 2, DAY, ["A", "2"], ["B", "1"], keys=["short"]),
                      item(3, 3, DAY, ["B", "1"]))
    yield data, same(crossmatch, data, [((0, 0), (1, 0)), ((2, 0), (3, 0))])
    # an answer whose two keys are one result's
    data = records_of([one("A", 1, p), one("A", 2, q)])
    ka = crossmatch.result_key(data["labs"][0], 0)
    kb = crossmatch.with_imp(ka, 1)
    yield data, [[1, crossmatch.pair_hash(ka, kb), ka, kb, 1, None, None, 0]]
    # what an import brought along
    yield {"events": [], "details": {}, "labs": [one("A", 1, p)], "same": [1], "possible": [2]}, []
    # a lab day whose id is not written in digits, left with nothing
    data = records_of([one("A", 1, p), one("A", 2, p)], item(1, 1, DAY, ["A", "1"]), item(2, 2, DAY, ["A", "1"]))
    data["events"].append({"id": -5, "k": "lab", "t": DAY, "title": "1 lab result"})
    data["details"]["-5"] = {"type": "labday", "ids": [2]}
    yield data, same(crossmatch, data, [((0, 0), (1, 0))])
    # a fixed date on the only result left out
    edited = {"0": {"id": 1, "was": "2026-03-01", "t": DAY}}
    data = records_of([one("A", 1, p), one("A", 2, p, (DAY, 9), editedDay=edited)])
    yield data, same(crossmatch, data, [((0, 0), (1, 0))])
    # copies with a range, with none and with it again, the second said not to be the first
    ranged = (DAY, 7, 1, 9, "")
    data = records_of([one("A", 1, ranged, key="made:1"), one("A", 2, (DAY, 7), key="made:2"), one("A", 3, ranged, key="made:3")])
    yield data, same(crossmatch, data, [((0, 0), (1, 0))], 0)
    # one instant written on two days
    yield records_of([one("A", 1, (DAY + "T21:30:00-05:00", 4)), one("A", 2, ("2026-03-03T02:40:00Z", 4))]), []
    # no name and an empty one are two labs
    data = records_of([one("", 1, ranged), one("", 2, (DAY, 7))])
    del data["labs"][1]["name"]
    yield data, []
    # an edge with no range, given another copy's range, which has none
    yield records_of([one("A", 1, (DAY, 7, None, None, "", None, None, "<")), one("A", 2, (DAY, 7, 1, 9, ""))]), []


def arranged_marks():
    """The same for unlisted and word_flags: (records, hidden)"""
    def words(value, *rows):
        data = records_of([{"name": "A", "unit": "", "imp": 1, "pts": [], "txt": [[DAY, value]]}], item(1, 1, DAY, *rows))
        return data, {"events": [], "details": {}}
    # a row of one cell is no row
    yield words("Detected", ["A", "Detected", "", "", "A"], ["A"])
    # a long range is cut
    yield words("Detected", ["A", "Detected", "", "Negative " * 40, "H"])

    def dated(results, rows):
        """A series a name with a result in words on each of its days, and a lab event a row"""
        labs = [{"name": name, "unit": "", "imp": 1, "pts": [], "txt": [[d, "Detected"] for d in days]}
                for name, days in results]
        events = [item(n, 1, d, [name, "Detected", "", *(printed or [""]), flag])
                  for n, (d, name, flag, *printed) in enumerate(rows, 1)]
        return records_of(labs, *events), {"events": [], "details": {}}
    first, second, third, fourth = ("2026-03-0%d" % d for d in range(2, 6))
    # a result whose row is another day's leaves its own day asking for none
    yield dated([("A", [first]), ("B", [third])], [(second, "A", "A"), (third, "By code", "H")])
    # and the row it took is no longer one of that day's
    yield dated([("A", [first]), ("H", [fourth, fourth]), ("B", [second])],
                [(fourth, "A", "A"), (fourth, "H", "A"), (second, "By code", "H")])
    # flags that differ, with no range to be unsure of
    yield dated([("A", [first, first])], [(first, "A", "A"), (first, "A", "H")])
    # two results and two rows of other times, which say one thing
    eight, nine, ten, eleven = (first + "T%02d:00:00" % hour for hour in (8, 9, 10, 11))
    yield dated([("A", [eight, nine])], [(ten, "A", "A", "Negative"), (eleven, "A", "A", "Negative")])
    # a day asked for by two results whose names have no row there takes no row by another name
    yield dated([("A", [first]), ("B", [first])], [(second, "A", "A"), (first, "By code", "H")])
    # flags that differ, with one range to be unsure of
    yield dated([("A", [first, first])], [(first, "A", "A", "Negative"), (first, "A", "H", "Negative")])


def lines():
    common, crossmatch, crypto, security = server()
    out = [line("match", args, said) for args, said in pairs(crossmatch, random.Random("match"))]
    out += [line("words", args, said) for args, said in words(crossmatch, random.Random("words"))]
    # a database of made-up rows: nothing in it is sealed, and the pepper is the recordings'
    real = crypto.dec, security.pepper_mac
    crypto.dec = lambda value: value
    security.pepper_mac = lambda data: hmac.new(PEPPER, data, hashlib.sha256).digest()
    try:
        out += [line("keys", args, said) for args, said in keys(crossmatch, random.Random("keys"))]
        out += [line("apply", args, said) for args, said in applied(crossmatch, common, random.Random("apply"), 220)]
    finally:
        crypto.dec, security.pepper_mac = real
    out += [line("marks", args, said) for args, said in marked(crossmatch, random.Random("marks"), 360)]
    return out
