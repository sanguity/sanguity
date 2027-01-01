"""records_targets: a function of server/targets.py, its arguments as a JSON list, then what 0.4.2's own code gives for
them as JSON; numbers
it converts, rounds or sums are written as floats."""
import copy, random, sys

from pycompat_tables._labs import ROOT, line

CRATE = "records"

NUMBERS = [None, 0, 7, 7.8, 7.84, 7.85, 70, 80, 92, 92.5, 130, 180, 3.9, 10.0, 37.25, 100000, -0.4, 1234567.5]


def target(chance, keys):
    return {k: chance.choice(NUMBERS) for k in keys if chance.randrange(3)}


def floats(v):
    """Numbers as floats, which the Rust has them as"""
    if isinstance(v, (list, tuple)):
        return [floats(x) for x in v]
    return None if v is None else float(v)


def lines():
    if ROOT not in sys.path:
        sys.path.insert(0, ROOT)
    from server import targets
    chance = random.Random("records_targets")
    out = []

    def say(function, args, said):
        out.append(line(function, args, said))

    say("mgdl_per_mmol", [], targets.mgdl_per_mmol())
    say("measures", [], [[k, m[0], m[1], m[4]] for k, m in targets.MEASURES.items()])
    for measure in targets.MEASURES:
        for unit in ("mg/dL", "mmol/L", "C", "F", "kg", "lb", "", None):
            for v in (None, 7, 7.8, 100, 180.156):
                say("to_canonical", [measure, v, unit], floats(targets.to_canonical(measure, v, unit)))
                say("from_canonical", [measure, v, unit], floats(targets.from_canonical(measure, v, unit)))
    say("range_text", [80, 130, "mg/dL"], targets.range_text(80, 130, lambda x: f"{x:g}", "mg/dL"))
    say("range_text", [92, None, "%"], targets.range_text(92, None, lambda x: f"{x:g}", "%"))
    for _ in range(400):
        measure = chance.choice(["bp", "glucose", "steps"])
        t = target(chance, ["low", "high", "sysLow", "sysHigh", "diaLow", "diaHigh"])
        say("bands", [measure, t], targets.bands(measure, t))
        say("bp_text", [t], targets.bp_text(t))
        v, low, high = (chance.choice(NUMBERS) for _ in range(3))
        places = chance.choice([0, 1, 2])
        say("side", [v, low, high, places], targets.side(v, low, high, places))
        unit = chance.choice(["mg/dL", "%", "steps"])
        if low is not None or high is not None:
            say("range_text", [low, high, unit], targets.range_text(low, high, lambda x: f"{x:g}", unit))
        say("cgm_bounds", [t], floats(targets.cgm_bounds(t)))
    for _ in range(300):
        dist = [chance.choice([40, 69, 70.9, 180])] + [chance.choice([0, 1, 2, 5, 0.5, -1, None, True, "x"])
                                                       for _ in range(chance.randrange(8))]
        if chance.randrange(10) == 0:
            dist = chance.choice([[], [70], ["70", 1], "x", None, {}, [None, 1]])
        low, high = chance.choice([None, 41, 70]), chance.choice([None, 71, 180])
        say("own_counts", [dist, low, high], floats(targets.own_counts(dist, low, high)))
        say("own_shares", [dist, low, high], targets.own_shares(dist, low, high))
    dist = {"key": "glucose_dist", "pts": [["2026-01-01", [69, 1, 2, 3]], ["2026-01-02", [70]], [3, [179, 1, 1, 1]]]}
    other = {"key": "steps", "pts": [["2026-01-01", 5]]}
    for summary in (None, {}, {"metrics": []}, {"metrics": [dist, other, 1]}, {"metrics": [other]}, {"x": 1},
                    {"metrics": [{"key": "glucose_dist"}]}):
        for goals in (None, {}, {"cgm": {}}, {"cgm": {"low": 70, "high": 180}}, {"cgm": {"high": 70.5}},
                      {"glucose": {"low": 1}}):
            say("annotate", [summary, goals], targets.annotate(copy.deepcopy(summary), goals))
    return list(dict.fromkeys(out))
