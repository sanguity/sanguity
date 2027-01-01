"""watch_cycle: a function's name, its arguments as a JSON list, then what 0.4.2's own server/cycle.py gives for them,
written as compact JSON. Every record here is made up."""
import copy, json, random, sqlite3

from pycompat_tables._labs import line, server

CRATE = "records"
UNICODE = "15.0.0"


def compact(v):
    return json.dumps(v, separators=(",", ":"), ensure_ascii=False)


def payloads(cycle):
    hae_names = sorted(cycle.HAE) + sorted(cycle.HAE_NEVER) + sorted(cycle.HAE_ALSO) + [
        "Menstrual Flow", " sexual-activity ", "step_count", "HKCategoryTypeIdentifierMenstrualFlow", "HK Spotting", ""]
    hc_names = sorted(cycle.HC) + sorted(cycle.HC_NEVER) + sorted(cycle.HC_ALSO) + ["steps", "Sexual_Activity"]
    chance = random.Random("watch_cycle payloads")
    out = [None, 5, [], {}, {"data": {"metrics": "x"}, "sexual_activity": []}, {"data": 5, "ovulation_test": []},
           {"deleted_records": "x", "menstruation_flow": []}]
    metrics = [{"name": n, "data": []} for n in hae_names] + [{"data": []}, {"name": 5}, "x"]
    out.append({"data": {"metrics": metrics, "ecg": []}, "menstruation_flow": []})
    for _ in range(8):
        p = {k: [] for k in chance.sample(hc_names, 4)}
        p["deleted_records"] = [{"type": chance.choice(hc_names), "uuid": "u"} for _ in range(5)] + [{"type": []}, 3]
        out.append(p)
    return out


def row(chance):
    words = ["Light", "Medium", "HEAVY", "none", "No Flow", "unknown", "unspecified", "HKCategoryValueMenstrualFlowLight",
             "flow", "LH surge", "luteinizingHormoneSurge", "Estrogen surge", "indeterminate", "negative", "Positive",
             "HKCategoryValueCervicalMucusQualityEggWhite", "egg white", "watery", "resultHigh", "appearance_dry",
             "sensation: heavy", "x", "", "003", "\u0663", 0, 1, 2, 3, 4, 5, 6, 7, 2.0, 0.1, 1.5, -1, 10 ** 30, True,
             None, [1], {"a": 1}]
    r = {}
    for name in ("value", "qty", "flow", "result", "appearance", "sensation"):
        if chance.random() < 0.3:
            r[name] = chance.choice(words)
    if chance.random() < 0.3:
        r[chance.choice(["isCycleStart", "is_cycle_start", "cycleStart", "HKMenstrualCycleStart",
                         "menstrualCycleStart"])] = chance.choice([True, False, 1, 2, 1.0, 0, "1", "true", "yes", "Yes",
                                                                   "YES", None])
    at = chance.choice(["2026-03-04T07:12:00+02:00", "2026-03-04T23:59:00Z", "2026-03-05", "0001-01-01T00:00:00Z",
                        "soon", "", None, 5])
    if at is not None:
        r[chance.choice(["date", "date", "startDate"])] = at
    if chance.random() < 0.7:
        r["source"] = chance.choice(["App", "Other app", "", None, 5, 0])
    return chance.choice([r, r, r, r, r, "x"])


def entries(chance):
    out = []
    for n in range(chance.randrange(1, 14)):
        kind = chance.choice(["flow", "flow", "flow", "period", "ovulation", "mucus", "spotting"])
        app = chance.choice(["hc", "hc", "hae", "healthkit_ios", "another", ""])
        day = chance.randrange(1, 9)
        end = f"2026-03-{day + chance.randrange(4):02}" if kind == "period" else None
        v = {"flow": ["unspecified", "light", "medium", "heavy", "none"], "period": [None], "spotting": [None],
             "ovulation": ["positive", "negative"], "mucus": ["dry", "egg white", None]}[kind]
        v2 = {"flow": [None, None, None, "start"], "mucus": [None, "light"]}.get(kind, [None])
        out.append([app, kind, chance.choice([str(n), "same"]), chance.choice(["", "one", "two"]), f"2026-03-{day:02}",
                    end, chance.choice(v), chance.choice(v2)])
    return out


def lines():
    server()
    from server import cycle

    out = []
    for payload in payloads(cycle):
        for on in (False, True):
            p = copy.deepcopy(payload)
            n = cycle.strip(p, on)
            out.append(line("strip", [payload, on], compact([n, p])))

    def records(put):
        con = sqlite3.connect(":memory:")
        con.executescript(cycle.TABLE)
        put(con)
        got = cycle.records(con)
        con.close()
        return got

    chance = random.Random("watch_cycle rows")
    names = sorted(cycle.HAE) + ["Menstrual Flow", "sexual_activity", "steps", "basal_body_temperature"]
    for name in names + ["menstrual_flow", "ovulation_test_result", "cervical_mucus_quality"] * 12:
        rows = [row(chance) for _ in range(chance.randrange(1, 6))]
        got = records(lambda con: cycle.from_hae(con, {"name": name, "data": rows}, cycle._instant))
        out.append(line("from_hae", [name, rows], compact(got)))

    chance = random.Random("watch_cycle entries")
    for _ in range(150):
        kept = entries(chance)
        got = records(lambda con: [cycle._put(con, *e) for e in kept])
        out.append(line("records", [kept], compact(got)))
        out.append(line("view", [got], compact(cycle.view(got))))

    period = lambda app, source, a, b: {"kind": "period", "day": a, "end": b, "app": app, "source": source}
    hand = [
        [period("Health Connect", "one", "2026-03-01", "2026-03-05"),
         period("Apple Health", "two", "2026-03-02", "2026-03-07"),
         {"kind": "flow", "day": "2026-03-06", "value": "light", "app": "Apple Health"}],
        [period("Another app: z", "a", "2026-03-01", "2026-03-05"), period("Health Connect", None, "2026-03-02", "2026-03-04"),
         period("Apple Health", "", "2026-03-03", "2026-03-06")],
        [period("Health Connect", "a", "2026-03-01", "2026-03-05"), period("Health Connect", "b", "2026-03-02", "2026-03-04")],
        [period("Health Connect", "a", "2026-03-01", "2026-03-05"), period("Health Connect", "a", "2026-03-02", "2026-03-04")],
        [period("Health Connect", "a", "2026-03-01", "2026-03-02"), period("Apple Health", "b", "2026-03-02", "2026-03-04")],
        [{"kind": "flow", "day": "nope"}, {"kind": "sex", "day": "2026-03-01"}, "x",
         {"kind": "flow", "day": "20260301", "value": "light", "app": None},
         {"kind": "spotting", "day": "2026-03-01"}],
    ]
    # the last of three begins on the day the second ends
    hand.append([period("Health Connect", "a", "2026-03-01", "2026-03-10"),
                 period("Apple Health", "b", "2026-03-02", "2026-03-03"),
                 period("Another app: z", "c", "2026-03-03", "2026-03-08")])
    starts = lambda value: [{"value": "light", "isCycleStart": value, "date": "2026-03-04"}]
    for value in (1, 2):
        got = records(lambda con: cycle.from_hae(con, {"name": "menstrual_flow", "data": starts(value)}, cycle._instant))
        out.append(line("from_hae", ["menstrual_flow", starts(value)], compact(got)))
    out += [line("view", [recs], compact(cycle.view(recs))) for recs in hand]
    return out
