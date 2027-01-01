"""records_lab_names: what 0.4.2's own labmap.py, records.py and settings.py make of made-up lab series. A line is a
name, its arguments as a JSON list, then JSON; the server's modules are the checkout's.

  watch    []; the names a watch's metrics can be charted by, sorted (records.watch_charts)
  pair     [a, code, b, unit]; [even(a), same_name, told_apart, the similarity of the evened names, fits(a, code, b,
           unit), own_code of a series of that name, unit and source key's code]
  body     [a series' body as stored]; [it as labmap.series_body reads it, values left out]
  suggest  [profile, series]; labmap.suggest(series, profile), where a profile is {name: [unit, codes]}
  panels   [lab series]; them after records._panels
  names    [records]; records._lab_names(records)
  filed    [series rows, imports, remembered choices, changes, results per series]; [refiled_as, listed, joined_names
           in order, profile_series], over a database of those rows, its values unsealed and the pepper bytes 32 to 63
  carried  [settings by key, {name charted no more: lab}]; [whether a learned spelling is named, the settings after
           settings._carry]"""
import copy, difflib, hashlib, hmac, json, random, sqlite3, sys

from pycompat_tables._labs import ROOT, line

CRATE = "records"
UNICODE = "15.0.0"

PEPPER = bytes(range(32, 64))


def server():
    """(common, labmap, records, settings, crypto, security)"""
    if ROOT not in sys.path:
        sys.path.insert(0, ROOT)
    from server import crypto, labmap, records, security, settings
    from server.importers import common
    return common, labmap, records, settings, crypto, security


UNITS = ["", "g/dL", "g/L", "mg/dL", "mmol/L", "U/L", "IU/L", "K/uL", "x10E3/uL", "10^3/µL", "%", "sec", "seconds", "mEq/L",
         "umol/L", "Ratio", "mL/min/1.73m2"]
EXTRA = ["Serum", "Plasma", "Blood", "Level", "Urine", "Total", "Direct", "Free", "Calculated", "Calc", "HDL", "LDL", "Non",
         "Random", "Fasting", "(Urine)", "(mg/dL)", "(g/dL)", "Red cells", "CSF", "B", "Vitamin", "Hgb", "Hb", "Plt",
         "WBC", "25OH", "Abs", "pct", "%", "K", "Na", "Ionised", "Ionized", "cnt", "s", ",", "-", "_", "Ext"]


class Names:
    """Made-up names near the list's"""
    def __init__(self, common, chance):
        self.chance = chance
        self.labs = common.lab_defs()
        self.spellings = [s for c, d in self.labs.items() for s in [c, *d.get("aliases", [])]]
        self.learned = [s for d in self.labs.values() for s in d.get("learned", [])]
        self.codes = [d["loinc"] for d in self.labs.values() if d.get("loinc")] + ["2161-8", "0000-0", "2160-0|g/L", " 718-7 "]

    def one(self):
        c = self.chance
        way = c.randrange(8)
        if way == 0:
            return " ".join(c.choice(EXTRA) for _ in range(c.randrange(1, 4)))
        name = c.choice(self.spellings)
        if way == 1:
            return name
        if way == 2:
            return f"{name}{c.choice([', ', ' '])}{c.choice(EXTRA)}"
        if way == 3:
            return f"{c.choice(EXTRA)} {name}"
        if way == 4 and len(name) > 3:
            at = c.randrange(len(name))
            return name[:at] + c.choice(["", "s", "x", " "]) + name[at + c.randrange(2):]
        if way == 5:
            return c.choice([name.upper(), name.lower(), f"  {name}  ", name.replace(" ", "  ")])
        if way == 6:
            return f"{name} ({c.choice(EXTRA + UNITS)})"
        return c.choice(["", "Made Up Test", "Madeup Factor", name])

    def code(self):
        return self.chance.choice(["", "", self.chance.choice(self.codes)])


def urine():
    """A urine test named for its specimen, its key's code the blood test's in some unit"""
    return {"name": "Creatinine (Urine)", "unit": "mg/dL", "key": "loinc:2160-0|g/L"}


def pairs(common, labmap, chance):
    names = Names(common, chance)
    a, b, unit, series = "Creatinine (Urine)", "Creatinine", "mg/dL", urine()
    for code in ("2160-0", "2160-0|g/L"):
        yield [a, code, b, unit, series], [
            labmap.even(a), labmap.same_name(a, b), labmap.told_apart(a, b),
            difflib.SequenceMatcher(None, labmap.even(a), labmap.even(b)).ratio(), labmap.fits(a, code, b, unit),
            labmap.own_code(series)]
    for _ in range(3000):
        a = names.one()
        b = chance.choice([names.one(), a, a.upper(), f"{a} Serum", f"{a}s", f"Total {a}", f"LDL {a}"])
        code, unit = names.code(), chance.choice(UNITS)
        series = {"name": a, "unit": unit, "key": chance.choice([f"loinc:{code}", "test:1", code])}
        if chance.random() < 0.2:
            series["loinc"] = code
        yield [a, code, b, unit, series], [
            labmap.even(a), labmap.same_name(a, b), labmap.told_apart(a, b),
            difflib.SequenceMatcher(None, labmap.even(a), labmap.even(b)).ratio(), labmap.fits(a, code, b, unit),
            labmap.own_code(series)]


def bodies(labmap, chance):
    values = [None, 5, 1.5, "x", ["a", "b"], [1], {}, True]
    for _ in range(150):
        body = {}
        for key in chance.sample(["name", "unit", "reported", "panel", "n", "loinc", "key", "src_fmt", "txt", "same",
                                  "apart", "unlisted", "onDraw", "txtFlags", "savedAs", "_idents", "conv", "uk",
                                  "joinedFrom", "unitAsk", "unitAlias", "uc", "out", "watch", "other"], chance.randrange(1, 9)):
            body[key] = chance.choice(values + [[["2026-03-02", "seen"]]])
        yield body
    yield from (None, 5, [], {})


def profiles(common, labmap, chance):
    names = Names(common, chance)
    yield {}, urine()
    yield {"Creatinine": ["mg/dL", ["2160-0|g/L"]]}, urine()
    for _ in range(600):
        have = {}
        for _ in range(chance.randrange(0, 7)):
            name = names.one()
            have[name] = [chance.choice(UNITS[:5]), chance.sample(names.codes, chance.choice([0, 0, 1, 2]))]
        code = chance.choice(["", names.code(), *(c for _, codes in have.values() for c in codes)])
        name = chance.choice([names.one(), *have, *(f"{n}s" for n in have), *(f"{n}, Level" for n in have), *(n.upper() for n in have)])
        series = {"name": name, "unit": chance.choice([*UNITS[:5], *(u for u, _ in have.values())])}
        if code:
            series["loinc" if chance.random() < 0.7 else "key"] = code if chance.random() < 0.7 else f"loinc:{code}"
        yield have, series


def grouped(common, records, chance):
    names = Names(common, chance)
    for _ in range(300):
        tests = [names.one() for _ in range(chance.randrange(1, 5))]
        panels = ["Metabolic", "metabolic", "  Metabolic  ", "Comprehensive  Panel", "comprehensive panel", "Vitals",
                  "Other", "", "  ", None, 5, 0, "Liver"]
        labs = []
        for _ in range(chance.randrange(1, 9)):
            name = chance.choice(tests)
            s = {"name": name, "pts": [["2026-03-02", 1]] * chance.randrange(4)}
            if chance.random() < 0.8:
                s["panel"] = chance.choice(panels + [name])
            if chance.random() < 0.2:
                s["txt"] = [["2026-03-02", "seen"]] * chance.randrange(3)
            if chance.random() < 0.08:
                s["watch"] = chance.choice([True, 1, False])
            labs.append(s)
        before = copy.deepcopy(labs)
        records._panels(labs)
        yield before, labs


def named(common, records, chance):
    names = Names(common, chance)
    for _ in range(200):
        tests = [names.one() for _ in range(chance.randrange(1, 6))] + ["Heart rate", "heart rate", "TEMPERATURE", "Temperature", "HEMOGLOBIN A1C", "ALT (SGPT)",
                                                                        "MADE UP TEST, SERUM", "NATRIUM LEVEL", "Natrium"]
        labs = [{"name": chance.choice(tests), **chance.choice([{}, {}, {}, {"watch": True}, {"panel": "Vitals"}])}
                for _ in range(chance.randrange(5))]
        events, details = [], {}
        for n in range(1, chance.randrange(1, 5)):
            events.append({"id": n})
            rows = [chance.choice([[chance.choice(tests), "1"], [5], [], "x"]) for _ in range(chance.randrange(4))]
            d = {"type": chance.choice(["result", "result", "result", "visit"]), "rows": rows}
            if chance.random() < 0.6:
                d["series"] = [chance.choice([*tests, None, 5]) for _ in range(chance.randrange(4))]
            details[str(n)] = d
        yield {"labs": labs, "events": events, "details": details}


TABLES = """
CREATE TABLE series (id INTEGER PRIMARY KEY, profile_id INTEGER, import_id INTEGER, body TEXT);
CREATE TABLE imports (id INTEGER PRIMARY KEY, profile_id INTEGER, format TEXT);
CREATE TABLE labmaps (id INTEGER PRIMARY KEY, lookup TEXT, target TEXT, checked INTEGER, profile_id INTEGER);
CREATE TABLE labmap_changes (id INTEGER PRIMARY KEY, profile_id INTEGER, series INTEGER, value TEXT);
CREATE TABLE results (series_id INTEGER, profile_id INTEGER);
"""


def filed(common, labmap, chance):
    names = Names(common, chance)
    for _ in range(300):
        canon = chance.choice(["ALT", "AST"])
        spellings = [canon, canon.lower(), *names.labs[canon]["aliases"], *(s.upper() for s in names.labs[canon]["learned"])]
        db = sqlite3.connect(":memory:")
        db.row_factory = sqlite3.Row
        db.executescript(TABLES)
        imports = [[i, chance.choice(["csv", "fhir", "ccda"])] for i in range(1, chance.randrange(2, 5))]
        db.executemany("INSERT INTO imports VALUES (?,1,?)", imports)
        series, choices, changes, results = [], [], [], {}
        for sid in range(1, chance.randrange(2, 8)):
            body = {"name": chance.choice([*spellings, chance.choice(spellings), names.one(), "AST/SGOT", "ALT (SGPT)"]),
                    "unit": chance.choice(["U/L", "IU/L", ""])}
            for key, value, odds in (("reported", chance.choice(spellings), 0.15), ("loinc", "1742-6", 0.15),
                                     ("watch", True, 0.05), ("panel", "Vitals", 0.05), ("src_fmt", "epic", 0.1),
                                     ("txt", [["2026-03-02", "seen"]] * chance.randrange(3), 0.2),
                                     ("key", "loinc:1920-8", 0.1)):
                if chance.random() < odds:
                    body[key] = value
            iid = chance.choice([*(i for i, _ in imports), 99])
            series.append([sid, iid, body])
            db.execute("INSERT INTO series VALUES (?,1,?,?)", (sid, iid, json.dumps(body)))
            results[sid] = chance.randrange(4)
            db.executemany("INSERT INTO results VALUES (?,1)", [(sid,)] * results[sid])
        for sid, iid, body in series:
            if chance.random() < 0.3:
                fmt = body.get("src_fmt") or dict(imports).get(iid)
                own = chance.random() < 0.5
                choice = [str(fmt), str(body.get("reported") or body["name"]), body["unit"], labmap.series_loinc(body),
                          1 if own else None, chance.choice([None, None, canon, "Made Up Test"]), chance.choice([None, 5])]
                key = labmap.lookup(*choice[:4], choice[4])
                if all(key != labmap.lookup(*c[:4], c[4]) for c in choices):
                    choices.append(choice)
                    db.execute("INSERT INTO labmaps VALUES (?,?,?,?,?)", (len(choices), key, choice[5], choice[6], choice[4]))
        for n in range(1, chance.randrange(1, 4)):
            moved = {str(chance.randrange(1, 8)): chance.choice([*spellings, "Made Up Test"]) for _ in range(chance.randrange(3))}
            count = chance.choice([len(moved), 0])
            changes.append([count, {"series": moved}])
            db.execute("INSERT INTO labmap_changes VALUES (?,1,?,?)", (n, count, json.dumps({"series": moved})))
        refiled = labmap.refiled_as(db, 1)
        saved = [(r["id"], r["import_id"], b.get(labmap.SRC_FMT) or r["format"], b)
                 for r in db.execute("SELECT s.id, s.import_id, s.body, i.format FROM series s LEFT JOIN imports i ON i.id = s.import_id ORDER BY s.id")
                 if (b := labmap.series_body(json.loads(r["body"]))) is not None]
        shown = labmap.listed(db, 1, refiled, saved)
        yield [series, imports, choices, changes, results], [
            sorted(refiled.items()), sorted(shown.items()), list(labmap.joined_names(db, 1).items()),
            [[n, v["unit"], sorted(v["loinc"])] for n, v in labmap.profile_series(db, 1).items()]]


def carried(common, settings, chance):
    olds = [s for d in common.lab_defs().values() for s in d.get("learned", [])]
    for _ in range(300):
        joined = {old: chance.choice(["ALT", "AST"]) for old in chance.sample([*olds, "ALT", "Made Up"], chance.randrange(1, 4))}
        words = [*joined, *joined.values(), "Made Up Test", "  alt  (sgpt) ", "Glucose"]

        def labs():
            return chance.choice([[chance.choice(words) for _ in range(chance.randrange(4))] + chance.choice([[], [5]]), 5])

        flat = {}
        if chance.random() < 0.7:
            flat["labNicknames"] = chance.choice([{chance.choice(words): chance.choice(["Mine", "Other", 5])
                                                   for _ in range(chance.randrange(4))}, [1]])
        if chance.random() < 0.6:
            flat["overview.keyLabs"] = labs()
        if chance.random() < 0.6:
            flat["trends.defaultLabs"] = labs()
        if chance.random() < 0.5:
            flat["trends.views"] = [chance.choice([{"name": "View", "labs": labs()}, 5, {}]) for _ in range(chance.randrange(3))]
        if chance.random() < 0.6:
            flat["ranges.overrides"] = [chance.choice([{"lab": chance.choice([*words, None, 5]), "low": n}, "x"])
                                        for n in range(chance.randrange(5))]
        cfg = settings.nest(copy.deepcopy(flat))
        learned = common.learned_alias()
        nick = cfg.get("labNicknames") if isinstance(cfg.get("labNicknames"), dict) else {}
        said = [*nick, *(x for h, k in settings._lab_lists(cfg) for x in h[k]),
                *(r.get("lab") for r in settings._overrides(cfg) if isinstance(r, dict))]
        named_learned = any(isinstance(n, str) and " ".join(n.split()).lower() in learned for n in said)
        settings._carry(cfg, joined)
        yield [flat, joined], [named_learned, {key: settings._dig(cfg, key)[0] for key in flat}]


def lines():
    common, labmap, records, settings, crypto, security = server()
    out = [line("watch", [], sorted(records.watch_charts()))]
    out += [line("pair", args, said) for args, said in pairs(common, labmap, random.Random("pair"))]
    for body in bodies(labmap, random.Random("body")):
        left = []
        out.append(line("body", [body], [labmap.series_body(copy.deepcopy(body), left), len(left)]))
    for have, series in profiles(common, labmap, random.Random("suggest")):
        given = {n: {"unit": u, "loinc": set(c)} for n, (u, c) in have.items()}
        out.append(line("suggest", [have, series], labmap.suggest(series, given)))
    out += [line("panels", [before], after) for before, after in grouped(common, records, random.Random("panels"))]
    out += [line("names", [data], records._lab_names(data)) for data in named(common, records, random.Random("names"))]
    data, also = {"labs": [{"name": "Natrium"}], "events": [], "details": {}}, ["NATRIUM LEVEL", "MADE UP TEST, SERUM", ""]
    out.append(line("names", [data, also], records._lab_names(data, also)))
    # a database of made-up rows: nothing in it is sealed, and the pepper is the recordings'
    real = crypto.dec, security.pepper_mac
    crypto.dec = lambda value: value
    security.pepper_mac = lambda data: hmac.new(PEPPER, data, hashlib.sha256).digest()
    try:
        out += [line("filed", args, said) for args, said in filed(common, labmap, random.Random("filed"))]
    finally:
        crypto.dec, security.pepper_mac = real
    out += [line("carried", args, said) for args, said in carried(common, settings, random.Random("carried"))]
    return out
