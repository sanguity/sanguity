"""records_person: a function of server/person.py, its arguments as a JSON list, then what 0.4.2's own code gives for
them as JSON."""
import datetime, random, sys

from pycompat_tables._labs import ROOT, line

CRATE = "records"

ODD_DAYS = ["", "2024-05", "2024-W05", "2024-02-30", "20240131", "2024-01-31T23:59:59Z", "2024-01-31junk",
            "9999-12-31", "0001-01-01", "\u00e92024-01-31", "2024-01-3\u0131", None, 20240131]


def day(chance):
    d = datetime.date(1980, 1, 1) + datetime.timedelta(days=chance.randrange(18000))
    if chance.randrange(3) == 0:
        d = (d.replace(day=28) + datetime.timedelta(days=4)).replace(day=1) - datetime.timedelta(days=1)
    return d.isoformat()


def lines():
    if ROOT not in sys.path:
        sys.path.insert(0, ROOT)
    from server import person
    chance = random.Random("records_person")
    out = []

    def say(function, args, said):
        out.append(line(function, args, said))

    pairs = [(day(chance), day(chance)) for _ in range(500)]
    pairs += [("1980-04-30", "2026-04-29"), ("1980-04-30", "2026-04-30"), ("2024-01-31", "2024-02-29"),
              ("2024-01-31", "2024-02-28"), ("2023-01-31", "2023-02-28"), ("2024-02-29", "2025-02-28"),
              ("9999-01-31", "9999-11-30"), ("0001-01-01", "0001-01-01")]
    pairs += [(a, "2026-01-01") for a in ODD_DAYS]
    pairs += [("1990-01-01", b) for b in ODD_DAYS if b != "9999-12-31"]   # Python raises for a month in December 9999
    for a, b in pairs:
        say("age_on", [a, b], person.age_on(a, b))
        say("months", [a, b], person.age_months_on(a, b))
    for w in (0, -1, 70, 154.3, 3.5, 1e-9):
        for unit in ("kg", "lb", "st", ""):
            for cm in (0, 175, 170.18, 50, -5):
                say("bmi", [w, unit, cm], person.bmi(w, unit, cm))
    for v in [0.0, 18.44, 18.45, 18.5, 24.95, 25.0, 29.949, 29.95, 30.0, 1000.0, -1.0]:
        say("who_bmi", [v], person.who_bmi(v))
    heights = [20.0, 170.18, 175.0, 172.5, 172.55, 172.45, 182.88, 30.47, 30.48, 272.0, 152.4, 0.0, 2.41, 100.05]
    heights += [round(chance.uniform(20, 272), 2) for _ in range(300)]
    for cm in heights:
        say("ftin", [cm], person.ftin(cm))
        for unit in ("cm", "ftin", "in"):
            say("text", [cm, unit], person.text(cm, unit))
    for _ in range(100):
        held = [{"date": day(chance), "cm": chance.choice([150, 170.5]), "unit": "cm"}
                for _ in range(chance.randrange(5))]
        on = chance.choice([day(chance), held[0]["date"] if held else "", held[-1]["date"] + "T10:00" if held else None])
        say("height_on", [held, on], person.height_on(held, on))
    names = ["Height", "body height", "BODY HEIGHT (cm)", "Heights", "Height of patient", "Stature", "stature x",
             "Body heightx", "Weight", " Height ", "Lying length", "", "\u017ftature", "height\u00e9", "height_1", None]
    units = ["cm", "CM", " c m ", "in", "[in_i]", "Inches", "m", "ft", "", None]
    codes = [None, "", "8302-2", "8306-3", " 3137-7 ", "29463-7"]
    for n in range(300):
        labs = []
        for _ in range(chance.randrange(4)):
            s = {"name": chance.choice(names), "unit": chance.choice(units), "imp": chance.choice([1, 2, None, 3])}
            code = chance.choice(codes)
            if code is not None:
                s["loinc"] = code
            s["pts"] = [[chance.choice([day(chance), "2024-01-31", "2024"]),
                         chance.choice([170, 170.555, 1.75, 67, 5, 0, 300, True, None])]
                        for _ in range(chance.randrange(5))]
            labs.append(s)
        data = {"labs": labs, "imports": {"1": {"name": "Clinic" * (1 + n % 20)}, "2": {"name": "", "label": "Lab"},
                                          "3": None}}
        most = chance.choice([40, 2, 0])
        say("recorded", [data, most], person.recorded(data, most))
    for code in ("8302-2", "8306-3", "3137-7", "8308-9", "8308-0"):
        data = {"labs": [{"name": "Zorb", "loinc": code, "unit": "cm", "pts": [["2024-01-31", 170]]}]}
        say("recorded", [data, 40], person.recorded(data, 40))
    for _ in range(300):
        held = []
        for _ in range(chance.randrange(5)):
            h = [chance.choice([day(chance), "2024-01-31", "x", None]),
                 chance.choice([170, 170.555, 5, 300, True, "170", None]),
                 chance.choice(["Watch " * 20, "", None, 5, 0]), chance.choice(["ftin", "cm", None])]
            held.append(h[:chance.choice([1, 2, 3, 4, 4])])
        most = chance.choice([40, 2])
        say("from_phone", [{"heights": held}, most], person.from_phone({"heights": held}, most))
    return list(dict.fromkeys(out))
