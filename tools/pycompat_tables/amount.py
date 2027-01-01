"""amount: a function's name, its arguments as a JSON list, then what 0.4.2's own code gives for them as JSON. A
number is "f5.0", the float it is; "!" is an amount typed with a comma that is neither in thousands nor decimal."""
import random

from pycompat_tables import _labs
from pycompat_tables._labs import MODES, NUMBERS, line

CRATE = "records"
UNICODE = "15.0.0"

TYPED = [
    "12,50", "12,5", "1 250", "1,250.00", "1,2,3", "12,5000", "1.234,50", "0,500", "12 50", "1, 250", "01,250",
    "1 250,5", "1 250.50", "12,500,000", "1,250 000", "1\xa0250", "1\u202f250", "$1,250.00", "$ 1 250", "-$5", "- 5",
    "-0", "-0.0", "-0,0", "-.0", "-5.", "5.", ".5", ",5", "5,", "--5", "+5", "$", "", " ", "-", "a", "1e3", "1_000",
    "\u0663", "1.2.3", "1,000", "000,000", "1,00.5", "1,000.5.5", "1,000.a", "999999999999", "1000000000000.01",
    "1000000000001", "1" * 400, "$$5$", "5$", "\x1c5\x1f", "1\t250", "1\n000", "12,50,0", "12,", ",50", "12, 50",
]
CELLS = [
    "$1,234.56", "1.234,56", "(12.00)", "-12", "", "-", "\u2014", "\u2013", "n/a", "N/A", "N/a", "(-)", "(n/a)",
    "((5))", "(-5)", "-(5)", "(0)", "(0.00)", "-0", "(5", "5)", "()", "USD 5", "5 EUR", "GbP5", "U\u017fD 5",
    "us d5", "\u20ac 1.250", "\u00a3-3", "\u00a52", "1.250", "-1.250", "+1.250", "1.250.000", "0.500", "01.250",
    "1.2500", "2.675", "-2.675", "1.005", "1e999", "nan", "inf", "1 000\xa0000,5", "CHF 5", "5 USDEUR", "$US5",
]
CURRENCIES = [
    "eur", "\u20ac", "$", "us$", " US$ ", "\u00a3", "\u00a5", "Euro", "Not set", "", " ", "gbp", "GBPX", "GB", "12",
    "\ufb01k", "\u017fek", "\u0131sk", "\xdf", "a\xdf", "\u1e9a", "\u00e9ur",
]
WRITTEN = [
    "\u20ac12.50", "12.50 GBP", "12.50 gbp", "GBP12.50", "12.50GBP", "US$5", "us$5", "u$5", "$5", "5\u00a3 EUR",
    "EUR \u00a3", "total EUR", "EURO", "a EUR.", "eur_", "_eur", "\u00e9eur", "eur\u00e9", "eur\u0663", "\ufb01ve",
    "\ufb00 5", "a\ufb01", "\u017feK", "\u0131sk 5", "\xdfa", "a\xdf", "\u0390abc", "abc\u0390", "\u0345abc",
    "abc\u0345", "\u1e96 ab", "\u1e96ab", "ab\u1e96", "a\u1e97", "ab\u1e98", "x\u1e99z", "ab\u1e9a", "\u0149ab",
    "\u01f0ab", "ab\u01f0", "\u1f50abc", "\u1fb6abc", "\ufb02 ", "\ufb03", "\ufb04a", "\ufb05a", "a\ufb06",
    "abc-def", "ab", "abcd", "", "12.50", "\u043a\u0440 abc",
]
PIECES = ["1", "2", "0", "000", "500", ".", ",", " ", "\xa0", "$", "-", "(", ")", "USD", "eur", "+", "e", "x", "'"]
HEADERS = [
    ["Date", "Currency"], ["Currency code", "currency"], ["CURRENCY_CODE"], ["Curr."], ["x", "y"], [],
    ["Date", " currency ", "Currency"],
]


def number(x):
    return None if x is None else f"f{float(x)!r}"


def lines():
    common, csv_labs = _labs.server()
    from server.importers import _claims, claims_csv

    def typed(s):
        try:
            return number(common.money_text(s))
        except common.MoneyCommas:
            return "!"

    chance = random.Random("amount")
    made = ["".join(chance.choice(PIECES) for _ in range(chance.randrange(7))) for _ in range(400)]
    texts = list(dict.fromkeys(TYPED + CELLS + NUMBERS + made))
    out = [line("typed", [s], typed(s)) for s in texts]
    for s in texts:
        out.extend(line("cell", [s, mode, before], number(claims_csv._money(s, mode, before)))
                   for mode in MODES for before in (False, True))
    values = [None, True, False, 0, 5, -5, 12.5, 2.675, -0.0, 1e12, -1e12, 1000000000001, 1e13, 10 ** 30, 10 ** 400,
              [], [5], {}, {"value": 5}, {"value": "12,50"}, {"value": None}, {"value": {"value": 5}}, {"amount": 5},
              {"value": True}, {"value": "x"}, "($5.00)", "( 5 )", "(-5)", "($0)", "(0.0)", "(x)", "N/A", " n/a ",
              "\u2014", "  ", "See note"]
    for v in values + texts:
        out.append(line("of", [v], number(_claims.money(v))))
        out.append(line("unread", [v], bool(_claims.unread(v))))
    for x in (0.0, 1e12, -1e12, 1000000000000.001, -1000000000001.0, 1e308):
        out.append(line("too_much", [x], common.too_much_money(x)))
    for s in list(dict.fromkeys(CURRENCIES + WRITTEN + CELLS)):
        out.append(line("currency_cell", [s], _claims.currency_cell(s)))
        out.append(line("currency_of", [s], _claims.currency_of(s)))
    for header in HEADERS:
        for taken in ([], [0], [1], [0, 1]):
            cols = {str(i): i for i in taken}
            out.append(line("currency_column", [header, taken], claims_csv.currency_column(header, cols)))
    columns = [[], [[]], [["a", "eur"]], [["a", "eur"], ["b"]], [["a", "Euro"]], [["a", " "], ["b", "\u20ac"]],
               [["a", "eur"], ["b", "x"]]]
    for column in (None, 0, 1, 5):
        for rows in columns:
            said = claims_csv.currency_read(column, list(enumerate(rows)))
            out.append(line("currency_read", [column, rows], said))
    for cells in ([], ["eur"], ["", "x"], ["Euro"]):
        for column in (None, 0, 1):
            for amounts in ([], ["5"], ["\u20ac5", "GBP 2", "3", "$1"]):
                said = claims_csv.row_currencies(cells, column, amounts)
                out.append(line("row_currencies", [cells, column, amounts], sorted(c for c in said if c)))
    return out
