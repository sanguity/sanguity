"""keys_medication: a medication's grouping key (server/medications.py med_key), which the person's changes, reminders,
doses and supply settings are stored under. One name a line: it, a tab, med_key() of it, both JSON strings.

The names are what tests/fixtures and the demo's generator call medications, names written by hand for each rule, each
also written other ways, and 5,000 made of their words, doses, forms, combinations and awkward characters."""
import ast, csv, io, json, os, random, re, sys
import xml.etree.ElementTree as ET

CRATE = "records"
UNICODE = "15.0.0"

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)   # for the server whose function writes the table

# a text with a strength or a form, as a medication's name has. Not med_key's own patterns: these only choose names
LIKE_A_NAME = re.compile(r"\d ?(?:mg|mcg|meq|ml|g|units?|iu|%)(?![a-z])|\b(?:tablets?|capsules?|tab|cap|solution|injection|"
                         r"suspension|cream|ointment|patch|inhaler|hcl|hydrochloride|sodium|potassium|vitamin)\b", re.I)

# (name) cases of each rule
BY_HAND = [
    "Vitamin B12 1000 mcg", "Vitamin B-12 1000 mcg", "Vitamin B6 50 mg", "Vitamin D3 1,000 IU capsule", "Q10 100mg",
    "CoQ10", "Omega-3 1000 mg", "Omega-3 \u0663 mg", "5-fluorouracil 500 mg", "\u03b2-blocker 5 mg",
    "Tacrolimus 1 mg capsule", "TACROLIMUS 0.5MG CAP", "Potassium chloride 20 mEq", "Sodium bicarbonate 650 mg",
    "Oral rehydration salts", "Calcium", "mg", "tab cap", "er", "(generic) Lisinopril", "[x] 5", "",
    "Amlodipine 5 mg-benazepril 20 mg", "Amlodipine-benazepril 5-20 mg", "Benazepril-amlodipine 5-20 mg",
    "zolpidem 5 mg / amlodipine 10 mg", "lisinopril / hydrochlorothiazide 20 mg-12.5 mg",
    "Acetaminophen 325 MG/oxycodone 5 MG", "Hydrocodone 5 MG / Acetaminophen 325 MG Oral Tablet",
    "Fluticasone 0.09 MG/ACTUAT inhaler", "Fentanyl 0.025 MG/HR patch", "Albuterol 90 mcg/puff",
    "Fluticasone 50 mcg/dose", "Amoxicillin 100 mg/5 mL", "Insulin 100 units/mL", "Lidocaine 5 %-prilocaine 5 %",
    "Albuterol 90 mcg/puffs 200", "Nicotine 14 mg/hours 24", "Fluticasone 50 mcg/actuat 120",
    "Fluticasone 50 mcg/actuation 120",
    "Sulfamethoxazole 800 mg + Trimethoprim 160 mg", "Trimethoprim 20 mg/ml-polymyxin 10000 units",
    "Ibuprofen 200 mg / tablet", "Aspirin 81 mg - enteric coated", "amoxicillin-clavulanate",
    "Amoxicillin 875 mg-clavulanate 125 mg", "Co-trimoxazole 960 mg", "St. John's Wort 300 mg", "Men's-- Multi' 1",
    "1-alpha 0.25 mcg", "a5-b 3", "x-1 cream", "b-1-c-2", "vitamin a-1", "12-hour relief", "3M patch",
    "\u0130buprofen 400 mg", "IBUPROFEN\u0130500", "\u017fodium chloride 0.9%", "Zinc \u212a 5", "Drug 5 \u0130U",
    "Drug 5 m\u0131", "Drug 10 MG/\u212aG-other 2", "Drug un\u0131t\u017f/other 2", "\u017fr 5", "Tablet \u0130NHALER x",
    "Amoxicillin\u00a0500\u00a0mg", "Lisinopril\x1c10\x1fmg\x85tablet\u3000", "Amlodipine\u200b5 mg", "A\u03a3\u03a3 5",
    "O\u0394\u039f\u03a3", "Acide ac\u0301tylsalicylique 100 mg", "Acide ac\u00e9tylsalicylique", "Paracetamol \uff15\uff10\uff10 mg",
    "\uff2c\uff49\uff53\uff49\uff4e\uff4f\uff50\uff52\uff49\uff4c", "Drug\u00b2 5", "Drug \u00bd tab", "Drug\U0001e030 5",
    "Drug \U00011f50 mg", "Drug \U0001171e mg", "\u0295 5mg", "\u1c89 5", "\u0378", "TAB / A\U0001f600",
]


def _strings(value):
    if isinstance(value, dict):
        for inner in value.values():
            yield from _strings(inner)
    elif isinstance(value, list):
        for inner in value:
            yield from _strings(inner)
    elif isinstance(value, str):
        yield value


def _in_file(path, end):
    with open(path, "rb") as f:
        raw = f.read()
    text = raw.decode("utf-16" if raw[:2] in (b"\xff\xfe", b"\xfe\xff") else "utf-8-sig", "replace")
    if end in (".json", ".ndjson"):
        for part in (text.splitlines() if end == ".ndjson" else [text]):
            try:
                yield from _strings(json.loads(part))
            except ValueError:   # some are broken on purpose
                pass
    elif end == ".xml":
        try:
            tree = ET.fromstring(raw)
        except ET.ParseError:   # some are broken on purpose
            return
        for element in tree.iter():
            yield from element.attrib.values()
            yield element.text or ""
    else:
        for row in csv.reader(io.StringIO(text), delimiter=max(",;\t", key=text.split("\n", 1)[0].count)):
            yield from row


def from_the_repository():
    """What tests/fixtures (but not the FHIR schema, which holds no record) and demo/generate.py, read without running
    it, call medications"""
    for folder, folders, files in os.walk(os.path.join(ROOT, "tests", "fixtures")):
        folders[:] = sorted(f for f in folders if f != "recorded")   # what the server answered, not names to try
        for name in sorted(files):
            end = os.path.splitext(name)[1]
            if end in (".json", ".ndjson", ".xml", ".csv", ".tsv", ".txt") and not name.endswith(".schema.subset.json"):
                yield from _in_file(os.path.join(folder, name), end)
    with open(os.path.join(ROOT, "demo", "generate.py"), encoding="utf-8") as f:
        tree = ast.parse(f.read())
    yield from (node.value for node in ast.walk(tree) if isinstance(node, ast.Constant) and isinstance(node.value, str))


def written_other_ways(s):
    """s in capitals and small letters, spaced otherwise, with the letters re.I takes for i, s and k, and with accents"""
    return [s, s.upper(), s.lower(), s.title(), s.replace(" ", ""), "\x1c " + s.replace(" ", "\xa0 ") + " \t\n",
            s.replace("i", "\u0131").replace("I", "\u0130"), s.replace("s", "\u017f").replace("k", "\u212a"),
            s.replace(" ", "-"), s.replace("-", " - "), s + "\u0301", s[:1] + "\u0301" + s[1:]]


DRUGS = ["Amlodipine", "benazepril", "Lisinopril", "hydrochlorothiazide", "Vitamin", "B12", "B", "D3", "Omega", "x",
         "a", "Potassium", "chloride", "Sodium", "Calcium", "Men's", "amox-clav", "abcd-efgh", "abc-defg", "Q10",
         "5-fluorouracil", "\u03b2", "\u0130buprofen", "\u017fodium", "\u212aetamine", "Insulin", "of", "with"]
DOSES = ["5", "10", "0.5", "1,000", "20", "325", "100", "\u0663", "\uff15", "\u00b2", "\u00bd", "12.5", "5-20"]
UNITS = ["mg", "MG", "mcg", "ml", "mL", "meq", "g", "unit", "units", "iu", "IU", "%", "\u00b5g", "\u0130U", "un\u0131t\u017f",
         "kg", "l"]
FORMS = ["tab", "tabs", "tablet", "tablets", "cap", "caps", "capsule", "capsules", "oral", "solution", "injection",
         "suspension", "cream", "ointment", "patch", "inhaler", "er", "xr", "sr", "dr", "hcl", "hydrochloride"]
DENOMINATORS = ["actuat", "ACTUATION", "hr", "hrs", "hour", "hours", "h", "dose", "doses", "day", "kg", "puff", "puffs",
                "spray", "sprays", "inh", "inhalation", "ml", "l", "g", "gm", "gram", "grams", "hrx", "dosed", "drop"]
JOINTS = [" ", " ", " ", " ", "", "-", " - ", "/", " / ", " + ", "+", "- ", " -", "(", ") ", "[", "'", ", ", ".", "--",
          "\xa0", "\x1f", "\u2009", "\u200b", "_", "\u0301"]


def generated():
    rng = random.Random(1)

    def part():
        kind = rng.randrange(10)
        if kind < 4:
            return rng.choice(DRUGS)
        if kind < 6:
            return rng.choice(DOSES) + rng.choice(["", " "]) + rng.choice(UNITS)
        return rng.choice([DOSES, UNITS, FORMS, DENOMINATORS][kind - 6])

    found = []
    for _ in range(5000):
        name = "".join(part() + rng.choice(JOINTS) for _ in range(rng.randrange(1, 8)))
        if rng.randrange(4) == 0:
            name = name.upper()
        found.append(name)
    return found


def names():
    """Every name of the table, each once, in order"""
    found = {s for s in from_the_repository() if len(s) <= 120 and LIKE_A_NAME.search(s)}
    return sorted({way for s in (*found, *BY_HAND) for way in written_other_ways(s)} | set(generated()) | {""})


def lines():
    from server import medications

    return [f"{json.dumps(name)}\t{json.dumps(medications.med_key(name))}" for name in names()]
