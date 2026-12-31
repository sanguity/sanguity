"""keys_names: what a lab test's name and unit are stored and compared as (server/importers/common.py name_norm,
unit_ident, unit_norm, unit_key, unit_split, unit_for; importers/csv_labs.py even_header, _unit_key; units.py test_of).
Fields are
JSON strings, tabs between, and the first field of a line says what it is:

  "s"  a text, then name_norm, unit_ident, unit_norm, unit_key, unit_split, even_header and csv_labs' _unit_key of it
  "f"  a test's canonical name, a unit, unit_for() of the two
  "t"  the test a series was asked about (its unitAsk's "test"; null: none that is text), its name, test_of()

The texts are every test name and unit in the server's own tables and in tests/fixtures, each also written other ways,
and 3,000 made of awkward pieces."""
import csv, io, json, os, random, re, sys, unicodedata
import xml.etree.ElementTree as ET

CRATE = "records"
UNICODE = "15.0.0"

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)   # for the server whose functions write the table

# what a fixture calls a test's name or a unit: a JSON key or a spreadsheet's column
NAMED = {"name", "test", "test name", "analyte", "component", "component name", "display", "lab", "panel", "reported",
         "unit", "units", "reference unit", "measured in", "what"}


def _strings(value, every=False):
    """The strings of a JSON value that a key of NAMED holds, or every one"""
    if isinstance(value, dict):
        for key, inner in value.items():
            yield from _strings(inner, every or key.lower() in NAMED)
    elif isinstance(value, list):
        for inner in value:
            yield from _strings(inner, every)
    elif every and isinstance(value, str):
        yield value


def _spreadsheet(text):
    """Of a header row (two or more cells of NAMED) its cells and what is under those; of a line "unit,<one>", the unit"""
    first = text.split("\n", 1)[0]
    wanted = set()
    for row in csv.reader(io.StringIO(text), delimiter=max(",;\t", key=first.count)):
        yield from (cell for i, cell in enumerate(row) if i in wanted)
        named = {i for i, cell in enumerate(row) if cell.strip().lower() in NAMED}
        if len(named) > 1:
            wanted = named
            yield from row
        elif len(row) == 2 and row[0].strip().lower() == "unit":
            yield row[1]


def from_fixtures():
    for folder, folders, files in os.walk(os.path.join(ROOT, "tests", "fixtures")):
        folders[:] = sorted(f for f in folders if f != "recorded")   # what the server answered, not names to try
        for name in sorted(files):   # not the FHIR schema, which holds no record
            path, end = os.path.join(folder, name), os.path.splitext(name)[1]
            if end not in (".json", ".ndjson", ".xml", ".csv", ".tsv", ".txt") or name.endswith(".schema.subset.json"):
                continue
            with open(path, "rb") as f:
                raw = f.read()
            text = raw.decode("utf-16" if raw[:2] in (b"\xff\xfe", b"\xfe\xff") else "utf-8-sig", "replace")
            if end in (".csv", ".tsv", ".txt"):
                yield from _spreadsheet(text)
            elif end == ".xml":
                try:
                    tree = ET.fromstring(raw)
                except ET.ParseError:   # some are broken on purpose
                    continue
                for element in tree.iter():
                    yield from (v for k, v in element.attrib.items() if k in ("unit", "displayName"))
            else:
                for part in (text.splitlines() if end == ".ndjson" else [text]):
                    try:
                        value = json.loads(part)
                    except ValueError:   # some are broken on purpose
                        continue
                    yield from _strings(value, name == "lab-name-tidy.json")


def from_the_server():
    from server import units
    from server.importers import common, csv_labs

    for canon, lab in common.lab_defs().items():
        yield canon
        yield lab.get("display", "")
        yield from lab.get("aliases", [])
    with open(os.path.join(ROOT, "lab-aliases.json"), encoding="utf-8") as f:
        yield from json.load(f).get("panels", {})
    with open(os.path.join(ROOT, "explanations.json"), encoding="utf-8") as f:
        explained = json.load(f)
    for panel in explained["panels"]:
        yield from panel.get("names", []) + panel.get("aka", [])
    for unit in explained["units"]:
        yield from unit["units"]
    for conventional, si, _ in units.TESTS.values():
        yield from (conventional, si)
    for table in (units._COUNTS, units._WEIGHT, units._TEMP, units._LENGTH):
        for one, other in table.items():
            yield from (one, other)
    for table in (common._NORM, common._KEY, common._CMM_SPLIT):
        for pair in table:
            yield from pair
    for name, unit in common.VITALS.values():
        yield from (name, unit)
    yield from common.MONOVALENT
    for names in csv_labs.FIELDS.values():
        yield from names


def written_other_ways(s):
    """s, in capitals, with each micro sign and each way of writing a cube, spaced otherwise, with a separate accent"""
    ways = [s, s.upper(), s.title()]
    for micro in ("\xb5", "\u03bc", "u"):
        ways.append(re.sub("[u\xb5\u03bc]", micro, s))
    ways += [s.replace("^3", "\xb3").replace("*3", "\xb3").replace("E3", "\xb3"), s.replace("\xb3", "^3"),
             re.sub("(10)[*^eE]?3", "\\1**3", s), s.replace("\xb3", "3")]
    ways += [s.replace(" ", ""), s.replace(" ", "  "), s.replace(" ", "\xa0"), s.replace("/", " / "),
             "\x1c " + s + " \t\n"]
    ways += [s + "\u0301", s[:1] + "\u0301" + s[1:], unicodedata.normalize("NFD", s)]
    return ways


# what a generated text is made of
PIECES = (
    ["x", "X", "10", "1", "0", "*", "**", "^", "e", "E", "3", "6", "9", "\xb3", "\u2076", "/", "/", "/"],
    ["tho", "thou", "thous", "thousand", "thousa", "mil", "c", "cu", "cu.", "u", ".", "mm", "cmm", "cumm", "mm3",
     "mm[hg]", "[hg]", "K", "k", "M", "m", "/", "/", "/"],
    ["g", "gm", "d", "l", "L", "U", "IU", "\xb5", "\u03bc", "ul", "dl", "min", "ml/min/1.73m2", "1.73m^2", "m2",
     "/100wbc", "wbc", "ratio", "seconds", "secs", "sec", "meq/l", "mEq/L", "mmol", "%", "/", "/"],
    ["x10e3/ul", "10*3/ul", "x10e6/ul", "10*6/ul", "gm/dl", "iu/l", "thou/ul", "mil/ul", "10^3/mm3", "k/cmm",
     "tho/cmm", "mil/cmm", "x10\xb3/", "10\u2076/", "/c", "mm"],
    [" ", " ", "  ", "\t", "\n", "\xa0", "\x1c", "\x1f", "\x85", "\u2009", "\u3000", "\u200b", "_", "-", ",", "(",
     ")", "#", "'", ":", "+"],
    ["\u03b2", "\u2082", "\xb2", "\xbd", "\u0301", "\u0307", "\u0130", "\u0131", "I", "\u03a3", "A", "\u03a3", "\xdf",
     "\ufb00", "\u212a", "\u2126", "\uff21", "\ufdfa", "\u2160", "\u0663", "\u4e8c", "\u0295", "\U0001171e",
     "\u0378", "\u1c89", "\u1c8a", "\ua7dc", "\U00016ea0", "\U0001e030", "\u0903", "\u20dd", "\u2103", "\u337a",
     "\U0001d400", "\ue000"],
)


def generated():
    rng = random.Random(1)
    found = []
    for _ in range(3000):
        pools = [rng.choice(PIECES) for _ in range(rng.randrange(1, 4))]
        found.append("".join(rng.choice(rng.choice(pools)) for _ in range(rng.randrange(0, 9))))
    return found


# units no table or fixture has, and written_other_ways makes none of
BY_HAND = ("x10**6/uL", "10**6/uL", "X10**6/mm3")


def texts():
    """Every text of an "s" line, each once, in order"""
    collected = {s for s in (*from_the_server(), *from_fixtures()) if 0 < len(s) <= 100}
    found = {way for s in collected for way in written_other_ways(s)}
    return sorted(found | set(generated()) | set(BY_HAND) | {""})


def results(s):
    from server.importers import common, csv_labs
    return (s, common.name_norm(s), common.unit_ident(s), common.unit_norm(s), common.unit_key(s),
            common.unit_split(s), csv_labs.even_header(s), csv_labs._unit_key(s))


def unit_for_cases():
    """(canon, unit): the tests with a rule of their own, some that look like one, beside what their rules change"""
    from server.importers import common
    canons = sorted(common.MONOVALENT) + ["MCHC", "mchc", "Sodium", "co2", "Glucose, Blood", ""]
    units = ["", "mEq/L", "MEQ / L", "meq/l", "mmol/L", "%", "g/dL", "gm/dL", "seconds", "Seconds", "secs", "sec",
             "secsecs", "secondss", "% meq/l", "10^3/mm3", "Thou/cmm", "IU/L"]
    return [(canon, unit) for canon in canons for unit in units]


# (the test a series was asked about, its name); test_of reads the first only where it's text
SERIES = ((None, "Sodium"), ("Sodium", "Sodium (mg/dL)"), ("", "Sodium (mg/dL)"), (None, ""), ("\u03b2\u2082", ""),
          (" WBC ", "WBC (K/uL)"), ("Na", "Na"))


def series(asked, name):
    return {"name": name, **({} if asked is None else {"unitAsk": {"test": asked}})}


def lines():
    from server import units
    from server.importers import common

    def line(*fields):
        return "\t".join(json.dumps(field) for field in fields)

    return ([line("s", *results(s)) for s in texts()]
            + [line("f", canon, unit, common.unit_for(canon, unit)) for canon, unit in unit_for_cases()]
            + [line("t", asked, name, units.test_of(series(asked, name))) for asked, name in SERIES])
