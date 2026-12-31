"""lab_row: a function's name, its arguments as a JSON list, then what 0.4.2's own code gives for them as JSON.

read_row: [the row's cells by field, the decimal mark (true: a comma, null: not known), the date order by separator,
whether low and high are read]; ["ok", t, x, cmp, unit, range, lo, hi, edge, flag, kept, unread] with test, reported,
panel, lab and loinc as they came in, or ["skip", why, note]. printed_numbers: [cells, printed, unit, test].
writes_decimal_commas: [rows of cells by field]. quoted_decimal_commas: [values]. commas: [header cells, rows of cells],
what _Commas reads of each row. A number is "i5" where Python keeps it whole and "f5.0" where it is a float."""
import random

from pycompat_tables import _labs
from pycompat_tables._labs import MODES, line, number

CRATE = "records"
UNICODE = "15.0.0"

FIELDS = ("date", "time", "test", "value", "unit", "range", "low", "high", "flag", "panel", "lab", "loinc")
SPLITS = {None: "", "with no test name": "NoTest", "with no date": "NoDate",
          "with a date that couldn't be read": "DateUnread", "with no value": "NoValue"}

TESTS = ["Probe", "Sodium", "Kalium", "Glucose", "Hemoglobin", "HbA1c", "INR", "WBC", "Creatinine"]
DATES = ["2025-03-14", "14.03.2025", "03/04/2025", "31/31/2025", "14 Mar 2025", "20250314 0830", "no date", "3-4-25", ""]
TIMES = ["", "", "", "08:30", "8:30 PM", "25:00"]
NUMBERS = ["4.5", "4,5", "140", "0,500", "1,250", "1.250", "1,250,000", "1.250.000", "12,34.5", "1,234.5", "1.234,5",
           "1'234", "1\xa0234", "1\u202f234,5", "-0", "0", "5", "45", "250", "1E3", "1.2E-3", ".5", "9" * 25]
VALUES = NUMBERS + [
    "<4,5", "<5", "> OR = 60", "\u2264 0.5", "=>90", "1l", "1O", "1l.9", "1O.2", "1Og/dL", "1l g/dL", "1l/min", "45 %",
    "5 no", "5 yes", "5 H", "5.2 mg/dL", "180mg/dL", "600 mg/dL H", "H", "negative", "9 or 90", "0.9 to 1.1",
    "4 repeat 14", "13.8 see note 2", "4,5x", "2 fasting", "1.5 x10^3", "250 10^3/uL", "250 x10E3/uL", "6 10^9/L",
    "90 mL/min/1.73 m2", "5.4 % of total Hgb", "12 mg/g creat", "4 /hpf", "2 L", "5 *", "18.1 g/dL H", "12 (A)",
    "7 H*", "7 g/dL HH *", "5 High", "5 h\u0130gh", "5 LOW", "0,500 mg/L", "0,500 see note", "0,500 *", "1,250 H",
    "3+", "1 of 3", "5 2", "", "<", "< 1,250 mg/dL", "\u0663", "5\u0663",
]
UNITS = ["", "", "", "mg/dL", "g/dL", "mmol/L", "%", "K/uL", "K/mcL", "L", "U/L", "uL", "mEq/L", "10^3/uL"]
RANGES = ["", "", "", "3.5 - 5.1", "3,5 - 5,1", "200 - 1,100", "<100", "<=100", ">60", "up to 100", "<0,500", "0,500",
          "1,000-2,000", "(0-4)", "[<5]", "adult 0-4", "see note 2", "Negative", "65-99 mg/dL", "13,5 - 17,5", "5-3",
          "< OR = 5"]
LIMITS = ["", "", "", "3.5", "3,5", "13.5", "17.5", "0,500", "1,250", "5", "100", "x 4", "none", "1,2,3", "<5"]
FLAGS = ["", "", "", "H", "L", "HH", "A", "N", "Abnormal", "Critical high", "Panic", "yes", "no", "*", "see note"]


def cells(values):
    """The values of FIELDS, in order, as get() gives them: stripped"""
    return dict(zip(FIELDS, (v.strip() for v in values)))


def made_row(chance):
    pick = chance.choice
    return [pick(DATES) if chance.randrange(6) == 0 else "2025-03-14", pick(TIMES),
            "" if chance.randrange(25) == 0 else pick(TESTS), pick(VALUES), pick(UNITS), pick(RANGES), pick(LIMITS),
            pick(LIMITS), pick(FLAGS), pick(["", "CBC"]), pick(["", "", "North"]), pick(["", "", "2345-7"])]


def read_row(csv_labs, values, mode, order, bounds):
    row = cells(values)
    r, why = csv_labs.read_row(row.get, mode, order, bounds)
    if why:
        return ["skip", SPLITS[why[0]], why[1]]
    assert (r["test"], r["reported"], r["panel"], r["lab"], r["loinc"]) == tuple(
        row[f] for f in ("test", "value", "panel", "lab", "loinc"))
    return ["ok", r["t"], number(r["x"]), r["cmp"], r["unit"], r["range"], number(r["lo"]), number(r["hi"]), r["edge"],
            r["flag"], r["kept"], [list(u) for u in r["unread"]]]


def row_lines(csv_labs):
    chance = random.Random("lab_row")
    rows = []
    # every value, unit and range at least once, each in all three comma modes
    for i, value in enumerate(VALUES):
        rows.append(["2025-03-14", "", "Probe", value, UNITS[i % len(UNITS)], "3 - 500", "", "", "", "", "", ""])
    for printed in dict.fromkeys(RANGES[3:]):
        rows.append(["2025-03-14", "", "Probe", "5", "", printed, "", "", "", "", "", ""])
    for low, high in [("13.5", "17.5"), ("150", "400"), ("x 4", ""), ("", "0,500"), ("1,250", "1,2,3"), ("5", "")]:
        rows.append(["2025-03-14", "", "Probe", "1,250", "", "", low, high, "", "", "", ""])
    rows += [made_row(chance) for _ in range(250)]
    out = []
    for values in rows:
        slash = chance.choice([True, False, None])
        order = {"/": slash, ".": True, "-": slash}
        for mode in MODES:
            bounds = chance.randrange(3) > 0
            out.append(line("read_row", [values, mode, order, bounds],
                            read_row(csv_labs, values, mode, order, bounds)))
    return out


def printed_lines(csv_labs):
    chance = random.Random("lab_row printed")
    out = []
    for _ in range(250):
        row = [chance.choice(VALUES), chance.choice(LIMITS), chance.choice(LIMITS)]
        printed, unit, test = chance.choice(RANGES), chance.choice(UNITS), chance.choice(TESTS)
        out.append(line("printed_numbers", [row, printed, unit, test],
                        csv_labs._printed_numbers(row, printed, unit, test)))
    return out


def mark_lines(csv_labs):
    """A file's few rows, and what they show a comma to be"""
    chance = random.Random("lab_row marks")
    shows = ["140", "4,5", "4.5", "1,250", "0,500", "1,234.5", "1.234,5", "1,250,000", "12,34.5", "12.03. see note",
             "4,1 H", "4,1 mmol/l", "1.2E-3", "<4,5", "1'234,5", "1.5 of 3", ""]
    out = []
    for _ in range(300):
        rows = [["", "", chance.choice(TESTS), chance.choice(shows), chance.choice(["", "mmol/l"]),
                 chance.choice(["", "", "", "3,5 - 5,1", "3.5 - 5.1", "200 - 1,100", "0,2 - 1,1"]),
                 chance.choice(["", "", "", "150", "3,5"]), chance.choice(["", "", "", "400", "5.1"]), "", "", "", ""]
                for _ in range(chance.randrange(1, 5))]
        dicts = [cells(r) for r in rows]
        out.append(line("writes_decimal_commas", [rows], csv_labs._writes_decimal_commas(
            ([d["value"], d["low"], d["high"]], d["range"], d["unit"], d["test"]) for d in dicts)))
    return out


def quoted_decimal_commas(values):
    """parse()'s own lines for a file of commas, which it has in no function"""
    import re
    return any(re.fullmatch(r"\s*+[<>≤≥=]*+\s*+-?(?:\d+,\d{1,2}|0,\d+)\s*", v) for v in values) and \
        not any(re.fullmatch(r"\s*+[<>≤≥=]*+\s*+-?\d+\.\d+\s*", v) for v in values)


def quoted_lines():
    chance = random.Random("lab_row quoted")
    pieces = ["<", ">", "\u2264", "\u2265", "=", " ", "\xa0", "\x1f", "-", "0", "1", "12", "250", ",", ".", "%", "x",
              "\u0663", "H", "\n"]
    shows = NUMBERS + ["<4,5", " 0,500 ", "-4,5", "=4,5", "<\xa04,5\n", "00,500", "0,5000", "4,500", "\u0663,5",
                       "\u0660,500", "4,5 H", "4.5 ", "+4,5", "- 4,5"]
    out = []
    for i in range(400):
        def one():
            if chance.randrange(2):
                return chance.choice(shows)
            return "".join(chance.choice(pieces) for _ in range(chance.randrange(1, 7)))
        values = [shows[i]] if i < len(shows) else [one() for _ in range(chance.randrange(1, 4))]
        out.append(line("quoted_decimal_commas", [values], quoted_decimal_commas(values)))
    return out


HEADERS = [
    "Date,Test,Value", "Date,Test,Value,Unit", "Date,Test,Value,Unit,Flag", "Date,Test,Value,Unit,Reference range",
    "Date,Test,Value,Range", "Date,Test,Value,Einheit,Notiz", "Date,Test,Value,Low,High", "Date,Test,Value,Note",
    "Date,Test,Value,", "Date,Test,Value,Sample", "Date,Test,Value,Low,Unit,Note", "Test,Value,Date",
    "Test,Value,Date,Unit", "Value,Unit,Date,Test", "Date,Test,Value,High,Low", "Date,Test,Value,Time",
]
BEFORE = ["4", "140", "5", "13", "<0", "> OR = 4", " 4 ", "-4", "+4", "4.1", "x", "", "\xa04", "\u2264 4", "< 5"]
AFTER = ["1", "5", "12", "250", "1234", "12345", "250.5", "1 H", "5 %", "1 mmol/L", "250 x10^3/uL", "1 high",
         "5 LOW *", "mmol/L", "", "fasting", "2 h after a meal", "%", "10^3/uL", "1/min", "H", "\xa05\xa0", "5*",
         "1234.5", "1\u0663"]
THEN = ["", "", "mmol/L", "%", "g/dL", "1", "5", "135", "3.5", "H", "fasting", "135-145", "2025-03-14", "/min", "x"]


def commas_of(csv_labs, header, rows):
    cols = csv_labs._columns(header)
    commas = csv_labs._Commas(rows, header, cols)
    return [commas.read(r) for r in rows]


def comma_lines(csv_labs):
    chance = random.Random("lab_row commas")
    out = []
    for i in range(500):
        header = HEADERS[i % len(HEADERS)].split(",")
        # which row shapes the file is made of: often alike, as a file's rows are
        shapes = [[chance.choice(BEFORE[:6]) if chance.randrange(4) else chance.choice(BEFORE), chance.choice(AFTER),
                   chance.choice(THEN), chance.choice(THEN), chance.choice(THEN)][:chance.choice([1, 2, 2, 2, 3, 3, 4, 5])]
                  for _ in range(chance.randrange(1, 4))]
        rows, trailing = [], chance.randrange(5) == 0
        for _ in range(chance.randrange(1, 5)):
            row = [""] * len(header)
            at = header.index("Value")
            for k, name in enumerate(header):
                row[k] = {"Date": "2025-03-14", "Test": "K"}.get(name, chance.choice(THEN))
            shape = chance.choice(shapes)
            row[at:at + len(shape)] = shape
            if chance.randrange(3) == 0:
                row = row[:chance.randrange(at + 1, len(row) + 1)]
            if trailing:
                row += [""] * max(1, len(header) + 1 - len(row))
            rows.append(row)
        out.append(line("commas", [header, rows], commas_of(csv_labs, header, rows)))
    return out


def probe(test="Probe", value="5", unit="", range_="", low="", day="2025-03-14"):
    return [day, "", test, value, unit, range_, low, "", "", "", "", ""]


def fixed_lines(csv_labs):
    """Rows that each hold one rule, which the made rows may miss"""
    out = []
    for values, bounds in [(probe("Sodium", "140 mEq/L", "mmol/L"), False),
                           (probe("Glucose", "140 mEq/L", "mmol/L"), False),
                           (probe(low="\u0663"), True), (probe(range_="adult \u0663"), True)]:
        args = [values, False, {}, bounds]
        out.append(line("read_row", args, read_row(csv_labs, values, False, {}, bounds)))
    # the row's own unit and test say what is a unit: without them "4,5 mg/dL" or "4,5 mEq/L" would be taken otherwise
    for value, test in [("4,5 mg/dL", "Probe"), ("4,5 mEq/L", "Sodium"), ("4,5 mEq/L", "Glucose")]:
        row = [value, "", ""]
        out.append(line("printed_numbers", [row, "", "mmol/L", test],
                        csv_labs._printed_numbers(row, "", "mmol/L", test)))
        rows = [probe(test, "1,250", "mmol/L"), probe(test, value, "mmol/L")]
        dicts = [cells(r) for r in rows]
        out.append(line("writes_decimal_commas", [rows], csv_labs._writes_decimal_commas(
            ([d["value"], d["low"], d["high"]], d["range"], d["unit"], d["test"]) for d in dicts)))
    for header, rows in FIXED_COMMAS:
        header = header.split(",")
        rows = [[c.replace("@", "2025-03-14") for c in r] for r in rows]
        out.append(line("commas", [header, rows], commas_of(csv_labs, header, rows)))
    return out


# a header, and rows as their cells (a cell with a comma is one that had quote marks around it)
FIXED_COMMAS = [(header, [row if isinstance(row, list) else row.split(",") for row in rows]) for header, rows in [
    ("Date,Test,Value", ["@,A,1,250.5", "@,B,4.5"]),
    ("Date,Test,Value", ["@,M,4,1", ["@", "B", "4,5"]]),
    ("Date,Test,Value,Unit", ["@,K,2,1,x", "@,B,5,mg/L"]),
    ("Date,Test,Value,Unit,Flag", ["@,M,2,1,fL", "@,B,5,fL,"]),
    ("Date,Test,Value,Unit,Low", ["@,M,2,1,9,x", "@,B,5,fL,"]),
    ("Date,Test,Value,Low", ["@,A,140,135,", "@,B,140,135"]),
    ("Date,Test,Value,Low,High", [["@", "M", "4", "5", "1,250", "9"], "@,B,5,3,9"]),
    ("Date,Test,Value,Sample", ["@,M,4,1234,x", "@,B,5.5,12"]),
    # a row of empty cells says nothing of how the rows end
    ("Date,Test,Value,Unit", ["@,M,2,1,", ",,,"]),
    # a row as wide as the header ends in no comma of its own
    ("Date,Test,Value,High,Time", [",INR,140,135,"]),
]]


def lines():
    _, csv_labs = _labs.server()
    return row_lines(csv_labs) + printed_lines(csv_labs) + mark_lines(csv_labs) + quoted_lines() + comma_lines(csv_labs) \
        + fixed_lines(csv_labs)
