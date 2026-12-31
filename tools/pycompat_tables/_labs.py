"""What the tables lab_number, lab_range and lab_flag share: the server's own code, and made-up cells."""
import json, os, sys

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
MODES = (None, True, False)


def server():
    """(common, csv_labs) of the server"""
    if ROOT not in sys.path:
        sys.path.insert(0, ROOT)
    from server.importers import common, csv_labs
    return common, csv_labs


def number(x):
    """A number or none as the tables write it: "i5" for one Python keeps whole, "f5.0" for a float"""
    if x is None:
        return None
    return f"i{x}" if isinstance(x, int) else f"f{x!r}"


def line(name, args, said):
    return "\t".join((name, json.dumps(args), json.dumps(said)))


# printed numbers, and what looks like one
NUMBERS = [
    "0", "5", "-0", "+7", "140", "4.5", "4,5", "0,500", "0,05", "1,250", "12,500", "-1,250", "+0,500", "01,250",
    "1.250", "0.500", "1.250.000", "1,250,000", "1,2,3", "1.2.3", "1,234.5", "1.234,5", "0,234.5", "1234,500",
    "12,34.5", "1,234,567.8", "1.234.567,8", "1,234.5e3", "1.234,5E-3", "1'234", "1'234.5", "1\xa0234,5",
    "1\u202f234\u202f567", "12'3456", "1' 5", "' 5", "\t'5", "'5'", "\xa05\xa0", " 5 ", "\x1f5\x1c", ".5", ",5",
    "-.5", "5.", "5,", "1E999", "-1e999", "1e-999", "1.2E-3", "5,0E3", "5.0E3", "1e3", "1e+3", "1e", "e3", "1e3.5",
    "12345678901234567890", "-0.0", "-0,0", "5.0", "100.00", "0000", "007", "1__0", "1_0", "inf", "nan", "0x10",
    "\u0663", "1\u0663", "1.5\u0663", "1.5e3\u0663", "1'234\u0663", "\uff15", "1 234", "4..5", "4,,5", "-", "+", "",
    ".", "--5", "5-", "1,000", "100,000", "1000,000", "0,1234", "1,23456", "1'2.4", "1234'567", "1'23x", "1'x23", ",500", "3,5", "1,25", "9" * 400, "1" + "0" * 30,
]
