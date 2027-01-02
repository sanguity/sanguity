"""records_review_labs: what 0.4.2's own labmap.py and unitreview.py make of the review of a made-up upload: the lab names
asked, the unit questions, what a confirm's answers make of both, and the matches saved. A line is "review", a case,
then what was made of it, each as JSON; the server's modules are the checkout's. A case:

  importer, data, keep, one      the upload, as labmap.plan and unitreview.plan take it
  have                           the profile's assembled lab series
  imports, series                the profile's rows: [id, format], [id, import, body]
  maps                           labmaps rows: [importer, name, unit, loinc, profile or null, target, checked]
  changes                        labmap_changes values
  units                          unit_choices rows: [test, code, unit, choice, to_unit]
  sent, usent, refs, old         a confirm's answers, refs for unitreview.without, and unit questions as held before
  maps2                          the labmaps rows as they are by the time of the save

The pepper is the recordings', the bytes 32 to 63, and nothing in the rows is sealed."""
import copy, hashlib, hmac, json, random, sqlite3, sys

from pycompat_tables._labs import ROOT, line

CRATE = "records"
UNICODE = "15.0.0"

PEPPER = bytes(range(32, 64))
PROFILE, OTHER = 1, 2


def server():
    """(labmap, unitreview, unitchoices, crypto, security)"""
    if ROOT not in sys.path:
        sys.path.insert(0, ROOT)
    from server import crypto, labmap, security, unitchoices, unitreview
    return labmap, unitreview, unitchoices, crypto, security


TABLES = """
CREATE TABLE series (id INTEGER PRIMARY KEY, profile_id INTEGER, import_id INTEGER, body TEXT);
CREATE TABLE imports (id INTEGER PRIMARY KEY, profile_id INTEGER, format TEXT);
CREATE TABLE labmaps (id INTEGER PRIMARY KEY, lookup TEXT UNIQUE, importer TEXT, source TEXT, target TEXT,
  created_by INTEGER, created_name TEXT, created INTEGER, changed_by INTEGER, changed_name TEXT, changed INTEGER,
  import_id INTEGER, used INTEGER, checked INTEGER, profile_id INTEGER);
CREATE TABLE labmap_changes (id INTEGER PRIMARY KEY, profile_id INTEGER, series INTEGER, value TEXT);
CREATE TABLE unit_choices (id INTEGER PRIMARY KEY, profile_id INTEGER, lookup TEXT, value TEXT);
CREATE TABLE meta (k TEXT PRIMARY KEY, v);
"""


def database(labmap, unitchoices, case, maps):
    db = sqlite3.connect(":memory:")
    db.row_factory = sqlite3.Row
    db.executescript(TABLES)
    db.executemany("INSERT INTO imports VALUES (?,1,?)", case["imports"])
    db.executemany("INSERT INTO series VALUES (?,1,?,?)", [(i, imp, json.dumps(body)) for i, imp, body in case["series"]])
    for n, (importer, name, unit, loinc, pid, target, checked) in enumerate(maps, 1):
        db.execute("INSERT OR IGNORE INTO labmaps(id, lookup, importer, source, target, created_name, created, checked, profile_id)"
                   " VALUES (?,?,?,?,?,'made',1,?,?)",
                   (n, labmap.lookup(importer, name, unit, loinc, pid), importer,
                    json.dumps({"name": name, "unit": unit, "loinc": loinc}), target, checked, pid))
    for n, value in enumerate(case["changes"], 1):
        db.execute("INSERT INTO labmap_changes VALUES (?,1,?,?)", (n, len(value["series"]), json.dumps(value)))
    for n, (test, code, unit, choice, to) in enumerate(case["units"], 1):
        db.execute("INSERT INTO unit_choices VALUES (?,1,?,?)",
                   (n, unitchoices.lookup(test, code, unit), json.dumps({"choice": choice, "to_unit": to})))
    return db


def saved(db):
    """The labmaps rows as a save leaves them"""
    return [[r["lookup"], r["importer"], json.loads(r["source"]), r["target"], r["checked"] is not None]
            for r in db.execute("SELECT * FROM labmaps ORDER BY lookup")]


def said(f, refused):
    try:
        return f()
    except refused as e:
        return {"refused": str(e)}


def brief(plan):
    """A lab names' plan with the list's own tests in its targets, the ones with no unit, as their number"""
    charted = [t for t in plan["targets"] if t["unit"]]
    return {**plan, "targets": charted + [len(plan["targets"]) - len(charted)]}


def typed(labmap, db, importer, data):
    """What records typed in outside a review are given, by the choices remembered"""
    importers = [importer, "fhir"]
    idents = {f"s:{i}": labmap._ident(s) for i, s in enumerate(data["labs"]) if isinstance(s.get("name"), str)}
    found = labmap.remembered(db, PROFILE, importers, idents)
    applied, renamed, ids = labmap.apply_remembered(db, PROFILE, importers, data)
    kept, kept_ids = labmap.keep_charted(db, PROFILE, importers, data)
    return {"matched": [[ref, f["id"], f["target"]] for ref, f in found.items()],
            "refs": labmap.remembered_refs(db, PROFILE, importers, data),
            "apply_remembered": [applied, [list(x) for x in renamed.items()], ids], "keep_charted": [kept, kept_ids],
            "as_reported": labmap.as_reported(db, PROFILE)}


def made(labmap, unitreview, unitchoices, case):
    importer, data, sent, usent = case["importer"], case["data"], case["sent"], case["usent"]
    db = database(labmap, unitchoices, case, case["maps"])
    out = typed(labmap, db, importer, data)
    lab = labmap.plan(db, PROFILE, importer, data, keep=tuple(case["keep"]))
    out["lab"] = brief(lab)
    lab, unit = unitreview.plan(db, PROFILE, importer, data, copy.deepcopy(lab), have=case["have"], one_choice=case["one"])
    out["unit_lab"], out["unit"] = brief(lab), unit
    out["check_sent"] = said(lambda: labmap.check_sent(lab["listed"], lab["targets"], sent), labmap.NotOffered)
    out["choices"] = labmap.choices(lab, sent)
    out["applied"] = labmap.applied(lab, sent)
    out["elsewhere"] = sorted(unitreview.elsewhere(lab["listed"], sent))
    out["without"] = unitreview.without(unit, set(case["refs"]))
    public = [{**unitreview.public(e), **({"of": e["of"]} if len(e["of"]) > 1 else {})} for e in unit["asked"]]
    out["public"] = public
    out["without_public"] = unitreview.without({"asked": public}, set(case["refs"]))
    out["ucheck"] = said(lambda: unitreview.check_sent(public, usent), unitreview.NotOffered)
    picks = unitreview.choices(unit, usent)
    out["uchoices"] = picks
    first = unitreview.unpicked(public, usent)
    out["unpicked"] = first and first["ref"]
    # jobs._save's, between unitreview.choices and labmap.choices
    out["stays"] = sorted({e["ref"] for e in lab["listed"] if e.get("asked")} & (set(picks["keep"]) - set(picks["rename"])))
    out["outdated"] = unitreview.outdated(case["old"]["asked"])
    out["urecheck"] = unitreview.recheck(case["old"], data, lab)
    out["named"] = labmap.apply(data, {**labmap.choices(lab, sent), **picks["rename"]})
    before = saved(db)
    labmap.remember(db, PROFILE, importer, lab, sent, data, None)
    labmap.keep_review(db, PROFILE, importer, data, picks["keep"], None)
    out["saved"] = [before, saved(db)]
    out["recheck"] = brief(labmap.recheck(database(labmap, unitchoices, case, case["maps2"]), PROFILE, lab))
    return out


NAMES = ["Zorbin", "Quixotin", "QUIXOTIN", "Made titer", "Made", "Vitamin B6", "Vitamin B1", "HDL", "Hemoglobin", "HGB",
         "Hemoglobin A1c", "Creatinine", "Sodium", "MCHC", "ALT", "ALT (SGPT)", "Glucose", "Free T4", "T4, Free",
         "Direct LDL", "LDL Cholesterol", "HDL Cholesterol", "Heart rate", "Diastolic blood pressure", ""]
UNITS = ["mg/dL", "mg / dL", "g/L", "g/dL", "G/DL", "mmol/L", "umol/L", "mEq/L", "AU/mL", "arb U/mL", "U/L", "IU/L",
         "ng/mL", "%", "mg per dL", "K/uL", "x10E3/uL", "Ratio", "sec", "kg", "lb", ""]
PANELS = ["CBC", "CBC with differential/platelet", "Chemistry", "Chemistry, U", "cbc  WITH diff", "Albumin",
          "Albumin/creatinine ratio", "Vitals", "Lipid Panel", "", None, None]
CODES = ["718-7", "2160-0", "2085-9", "8462-4", "9999-1", "9999-2"]
SOURCES = ["csv", "fhir", "ccda", "epic-mychart", "manual", "pdf-labs"]
POINT = ["2026-01-05T09:00:00", 13.1, None, None, "", "13.1"]


class Made:
    """One made-up profile and upload: few names, units, panels and codes, so that they meet"""

    def __init__(self, chance):
        self.chance = chance
        self.names = chance.sample(NAMES, chance.randrange(1, 4))
        self.units = chance.sample(UNITS, chance.randrange(2, 4))
        self.panels = chance.sample(PANELS, chance.randrange(1, 4))
        self.codes = chance.sample(CODES, 2)
        self.keys = 0

    def odds(self, p):
        return self.chance.random() < p

    def name(self):
        c = self.chance
        n = c.choice(self.names)
        if self.odds(0.25):
            n = c.choice([n.upper(), n.lower(), f"{n} ", f"{n} level", f"{n}s", n[:-1]])
        return n

    def series(self, stored=False):
        c = self.chance
        name, unit = self.name(), c.choice(self.units)
        if self.odds(0.3):
            name = f"{name} ({unit if self.odds(0.8) else c.choice(['Urine', 'Free', unit.upper()])})"
        s = {"name": name, "unit": unit}
        panel = c.choice(self.panels)
        if panel is not None:
            s["panel"] = panel
        if self.odds(0.25):
            s["loinc"] = c.choice(self.codes)
        self.keys += 1
        way = c.randrange(6)
        if way == 0:
            s["key"] = f"loinc:{c.choice(self.codes)}{c.choice(['', '|' + unit])}"
        elif way == 1:
            start = c.choice(["fhir:", "ccda:", "epic-mychart:component|"])
            end = c.choice(["", "|" + unit, "|" + name.strip().lower(), "|" + name.strip().lower() + "|" + unit])
            s["key"] = start + c.choice(["sys|a1", "sys|b2"]) + end
        elif way == 2:
            s["key"] = f"made:{self.keys}"
        if not self.odds(0.15):
            s["pts"] = [list(POINT) for _ in range(c.randrange(1, 3))]
        if self.odds(0.15):
            s["txt"] = [["2026-01-05T09:00:00", "Positive"]] * c.randrange(3)
        if self.odds(0.1):
            s["reported"] = self.name()
        if self.odds(0.05):
            s["watch"] = True
        if stored and self.odds(0.04):
            s[c.choice(["unitAsk", "src_fmt"])] = {"test": name} if self.odds(0.5) else "csv"
        return s


def ident(labmap, s):
    return [str(s.get("name") or ""), str(s.get("unit") or ""), labmap.series_loinc(s)]


def answers(chance, plan_lab, plan_unit, data, unitreview):
    """What a person might send at the confirm"""
    targets = [t["name"] for t in plan_lab["targets"][:8]]
    sent = {}
    for ref in [f"s:{i}" for i in range(len(data["labs"]) + 1)]:
        entry = next((e for e in plan_lab["listed"] if e["ref"] == ref), None)
        options = [None, "  ", "Made Up", "hemoglobin", "HGB"] + targets[:3]
        if entry:
            options += [x["name"] for x in entry["suggestions"]] * 3 + [entry["name"], entry["name"].lower(), entry.get("same")]
            options += [(entry.get(k) or {}).get("target") for k in ("before", "check")]
        if targets:
            options += [chance.choice(targets).upper(), " " + chance.choice(targets) + "  "]
        if chance.random() < 0.6:
            sent[ref] = chance.choice(options)
    usent = {}
    for e in plan_unit["asked"]:
        if chance.random() < 0.8:
            offered = [t["name"] for t in e["targets"]]
            picks = [{"choice": c} for c in unitreview.offers(e)] * 3 + [{"choice": "nope"}, {"choice": "alias"}, {}]
            picks += [{"choice": "other", "target": " " + chance.choice(offered + ["zzz"]) + " "}]
            usent[e["ref"]] = chance.choice(picks)
    if chance.random() < 0.2:
        usent["u:99"] = {"choice": "apart"}
    return sent, usent


def random_case(labmap, unitreview, unitchoices, chance):
    m = Made(chance)
    imports, series, have = [], [], []
    for iid in range(1, chance.choice([1, 2, 2, 3])):
        imports.append([iid, chance.choice(SOURCES)])
        for _ in range(chance.randrange(1, 5)):
            body = m.series(stored=True)
            series.append([len(series) + 1, iid, body])
            if m.odds(0.9):
                shown = copy.deepcopy(body)
                if m.odds(0.1):
                    shown["unitAsk"] = {"test": shown["name"]}
                have.append(shown)
    data = {"events": [], "details": {}, "costs": [], "labs": [m.series() for _ in range(chance.randrange(1, 7))]}
    for _ in range(chance.choice([0, 0, 1])):   # one of them again, in another unit, panel or letter case
        again = copy.deepcopy(chance.choice(data["labs"]))
        again.pop("key", None)
        again.update(unit=chance.choice(m.units), panel=chance.choice(m.panels) or "")
        if m.odds(0.5):
            again["name"] = again["name"].upper()
        data["labs"].append(again)
    for _ in range(chance.choice([0, 1, 2])):   # the profile's again, in other units
        if series:
            again = copy.deepcopy(chance.choice(series)[2])
            again.update(unit=chance.choice(m.units), pts=[list(POINT)])
            again.pop("key", None)
            data["labs"].append(again)
    case = {"importer": chance.choice(SOURCES), "data": data, "have": have, "imports": imports, "series": series,
            "one": m.odds(0.3), "changes": [], "units": [],
            "keep": [f"s:{i}" for i in range(len(data["labs"])) if m.odds(0.3)]}
    maps = []
    for s in data["labs"] + [x[2] for x in series]:
        if m.odds(0.3):
            source = case["importer"] if m.odds(0.8) else chance.choice(SOURCES)
            target = None if m.odds(0.3) else chance.choice([m.name().strip() or None, "Hemoglobin", "Made Up"])
            name, unit, code = ident(labmap, s)
            maps.append([source, name, unit, code, chance.choice([PROFILE, PROFILE, None, OTHER]), target,
                         chance.choice([5, 5, None])])
    case["maps"] = maps
    if series and m.odds(0.2):
        moved = {str(chance.choice(series)[0]): m.name()}
        case["changes"] = [{"series": moved}]
    # unit choices for what would be asked
    db = database(labmap, unitchoices, case, maps)
    lab = labmap.plan(db, PROFILE, case["importer"], data, keep=tuple(case["keep"]))
    _, unit = unitreview.plan(db, PROFILE, case["importer"], data, lab, have=have, one_choice=case["one"])
    for e in unit["asked"]:
        if m.odds(0.4):
            case["units"].append([e["test"], e["loinc"], chance.choice([e["unit"], e["unit"].upper()]),
                                  chance.choice(["apart", "alias", "alias"]),
                                  chance.choice([e["to_unit"], e["to_unit"], "g/L"])])
    return case


def finish(labmap, unitreview, unitchoices, chance, case):
    """The case with a confirm's answers, and what has changed by then"""
    db = database(labmap, unitchoices, case, case["maps"])
    lab = labmap.plan(db, PROFILE, case["importer"], case["data"], keep=tuple(case["keep"]))
    lab, unit = unitreview.plan(db, PROFILE, case["importer"], case["data"], lab, have=case["have"], one_choice=case["one"])
    sent, usent = answers(chance, lab, unit, case["data"], unitreview)
    case["sent"] = sent
    case.setdefault("usent", usent)
    count = len(case["data"]["labs"])
    case["refs"] = sorted({f"s:{i}" for i in range(count) if chance.random() < 0.3}
                          | unitreview.elsewhere(lab["listed"], case["sent"]))
    old = copy.deepcopy(unit)
    for e in old["asked"]:
        if chance.random() < 0.2:
            e.pop("sure")
        if chance.random() < 0.5:
            e["of"] = sorted(set(e["of"] + [chance.randrange(count + 2)]))
    case["old"] = old
    after = copy.deepcopy(case["maps"])
    for row in after:
        way = chance.randrange(6)
        if way == 0:
            row[5] = chance.choice([None, "Made Up"])
        elif way == 1:
            row[6] = None
        elif way == 2:
            row[4] = OTHER
        elif way == 3:
            row[1] += " forgotten"
    case["maps2"] = after
    return case


def one(name, unit, **more):
    return {"name": name, "unit": unit, "pts": [list(POINT)], **more}


def written(data, have=(), **more):
    """A case written by hand: the profile charts `have`, each saved by one import"""
    case = {"importer": "csv", "data": {"events": [], "details": {}, "costs": [], "labs": data},
            "have": [copy.deepcopy(s) for s in have], "imports": [[1, "csv"]],
            "series": [[i, 1, s] for i, s in enumerate(have, 1)], "one": False, "keep": [], "maps": [],
            "changes": [], "units": []}
    case.update(more)
    return case


# cases that chance rarely makes
def by_hand():
    spaces = " " * 40
    for unit in (f"(mg/dL{spaces})", f"(mg{spaces}/dL)"):
        yield written([one(f"Zorbin {unit}", "mg/dL"), one("Zorbin", "AU/mL")])
    yield written([one("Zorbin (Free) (mg/dL (calc))", "mg/dL (calc)"), one("Zorbin (Free)", "AU/mL")])
    yield written([one("(mg/dL)", "mg/dL"), one(" (mg/dL)", "mg/dL"), one("", "AU/mL")])
    # four panels in a chart: three are named
    yield written([one("Zorbin", "AU/mL", panel="Other")],
                  [one("Zorbin", "mg/dL", panel=p) for p in ("Alpha", "Beta", "Gamma", "Delta")])
    # two panels' names that are one panel's, and two that aren't; a chart that names none
    for mine, theirs in (("CBC with differential/platelet", "CBC"), ("Lipid basic", "Lipid"), ("Profile", "Panel"),
                         ("CBC", "")):
        yield written([one("Zorbin", "g/L", panel=mine)], [one("Zorbin", "g/dL", panel=theirs)])
    # of two charts a list name fits, the first by name
    yield written([one("Glucose, Blood", "mg/dL")], [one("Glucose (External)", "mg/dL"), one("Glucose", "mg/dL")])
    # names remembered that the list has since given another name or a code, and choices under another importer
    yield written([one("ALT (SGPT)", "U/L"), one("Creatinine", "mg/dL", loinc="2161-8"), one("Zorbin", "g/L")],
                  [one("ALT", "U/L")], maps=[
                      ["csv", "ALT (SGPT)", "U/L", "", PROFILE, None, 5], ["csv", "Creatinine", "mg/dL", "2161-8", None, None, 5],
                      ["fhir", "Zorbin", "g/L", "", PROFILE, "Made Up", 5], ["csv", "Zorbin", "g/L", "", None, "Other", 5],
                      ["manual", "HGB", "g/dL", "", PROFILE, None, None], ["manual", "Made", "g/dL", "", OTHER, None, 5],
                      ["csv", "  ", "g/dL", "718-7", PROFILE, None, 5], ["fhir", "Creatinine", "umol/L", " 2160-0 ", PROFILE, None, 5]])
    # a chart with no name takes no series
    yield written([one("Hemoglobin", "g/dL", loinc="718-7")], [one("", "g/dL", loinc="718-7")])
    # of two tests offered under one name written with other spaces, the last
    yield written([one("Zorbin", "zz")], [one("Zorbin", "mg/dL"), one("Made Up", "zz"), one("Made  Up", "zz")],
                  usent={"u:0": {"choice": "other", "target": "Made Up"}})


def lines():
    labmap, unitreview, unitchoices, crypto, security = server()
    real = crypto.dec, crypto.enc, security.pepper_mac
    crypto.dec = crypto.enc = lambda value: value
    security.pepper_mac = lambda data: hmac.new(PEPPER, data, hashlib.sha256).digest()
    try:
        out = []
        for number, case in enumerate(by_hand()):
            case = finish(labmap, unitreview, unitchoices, random.Random(f"hand {number}"), case)
            out.append(line("review", case, made(labmap, unitreview, unitchoices, case)))
        for number in CHOSEN:
            chance = random.Random(f"review {number}")
            case = random_case(labmap, unitreview, unitchoices, chance)
            case = finish(labmap, unitreview, unitchoices, chance, case)
            out.append(line("review", case, made(labmap, unitreview, unitchoices, case)))
        return out
    finally:
        crypto.dec, crypto.enc, security.pepper_mac = real


# of the made-up profiles, each made from its number alone, those that between them meet the rules
CHOSEN = [91, 116, 183, 357, 358, 530, 776, 899, 971, 1108, 1289, 1367, 1414, 1514, 1531, 1793, 1856, 2158, 2324, 2526,
          2724, 3109, 3649, 3820, 3990]
