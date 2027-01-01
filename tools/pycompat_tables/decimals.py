"""decimals: what Python's decimal makes of seeded numbers in its default context (28 digits, half to even), for the
Rust's pycompat::decimal. One operation a line, tabs between: its name, its operands and the result as format(x, "f")
writes it, `!` where Python raises.

- `add`, `sub`, `mul`, `div`: two numbers as text; `cmp`: -1, 0 or 1
- `plus`: one number, as the context rounds it; `plain`: one number as it was read
- `even`, `up`: a number and a count of places, quantized half to even or half up with digits to spare
- `float`: a number, float() of it as repr writes it
- `repr`: a float as repr writes it, Decimal(repr(x)); `exact`: the same float, Decimal(x)
- `pow10`: an integer, Decimal(10) ** it"""
import decimal, random

CRATE = "pycompat"

OPERATIONS = 5000
KINDS = ("add", "sub", "mul", "div", "cmp", "plus", "plain", "even", "up", "float", "repr", "exact", "pow10")
# what server/units.py multiplies and divides by, and the numbers a sum most easily goes wrong on
KNOWN = ("0", "-0", "0.00", "-0.0", "0E+3", "0E-40", "1", "-1", "1.0", "10", "100", "0.45359237", "2.54", "180.156",
         "40.078", "24.305", "9999999999999999999999999999", "99999999999999999999999999995", "0.5", "1.5", "2.5",
         "-2.5", "1E+30", "1E-30", "1e400", "-7E-400", "+12.50", ".5", "5.", "123456789012345678901234567890123",
         "1.000000000000000000000000000050", "1.000000000000000000000000000150", "3", "7")


def a_float(rand):
    kind = rand.randrange(5)
    if kind == 0:
        return float(rand.randrange(-1000, 100000))
    if kind == 1:
        return rand.randrange(-100000, 100000) / 10 ** rand.randrange(1, 5)
    if kind == 2:
        return rand.random() * 10 ** rand.randrange(-12, 25)
    if kind == 3:
        return rand.choice((0.0, -0.0, 0.1, 112.5, 2.675, 1e-7, 1e21, 5e-324, 1.7976931348623157e308, -0.4, 0.005))
    return rand.randrange(1, 10000) * 2.0 ** rand.randrange(-40, 40)


def a_number(rand):
    kind = rand.randrange(6)
    if kind == 0:
        return rand.choice(KNOWN)
    if kind == 1:
        return repr(a_float(rand))
    sign = rand.choice(("", "", "-"))
    digits = "".join(rand.choice("0123456789") for _ in range(rand.choice((1, 2, 3, 6, 14, 27, 28, 29, 40, 60))))
    if kind == 2:
        return sign + digits
    if kind == 3:
        return f"{sign}{digits}E{rand.randrange(-60, 60)}"
    if kind == 4:   # ties at the 28th digit
        return f"{sign}{digits[:1] or '1'}{'0' * rand.randrange(20, 27)}{rand.randrange(100)}5"
    at = rand.randrange(len(digits) + 1)
    return sign + (digits[:at] or "0") + "." + digits[at:]


def written(make):
    try:
        return format(make(), "f")
    except (decimal.DecimalException, ZeroDivisionError):
        return "!"


def line(kind, rand):
    D = decimal.Decimal
    if kind in ("add", "sub", "mul", "div", "cmp"):
        a, b = a_number(rand), a_number(rand)
        if rand.randrange(8) == 0:
            b = rand.choice((a, a.lstrip("-") if a.startswith("-") else "-" + a.lstrip("+")))
        x, y = D(a), D(b)
        if kind == "cmp":
            return [kind, a, b, str((x > y) - (x < y))]
        make = {"add": lambda: x + y, "sub": lambda: x - y, "mul": lambda: x * y, "div": lambda: x / y}[kind]
        return [kind, a, b, written(make)]
    if kind in ("plus", "plain", "float"):
        a = a_number(rand)
        if kind == "float":
            return [kind, a, repr(float(D(a)))]
        return [kind, a, written((lambda: +D(a)) if kind == "plus" else (lambda: D(a)))]
    if kind in ("even", "up"):
        a, places = rand.choice((a_number(rand), format(D(a_float(rand)), "f"))), rand.randrange(-3, 12)
        wide = decimal.Context(prec=1000, rounding=decimal.ROUND_HALF_UP if kind == "up" else decimal.ROUND_HALF_EVEN)
        return [kind, a, str(places), written(lambda: wide.quantize(D(a), D(1).scaleb(-places)))]
    if kind in ("repr", "exact"):
        x = a_float(rand)
        return [kind, repr(x), written(lambda: D(repr(x)) if kind == "repr" else D(x))]
    n = rand.randrange(-45, 46)
    return [kind, str(n), written(lambda: D(10) ** n)]


def lines():
    rand = random.Random(20270101)
    default = decimal.Context(prec=28, rounding=decimal.ROUND_HALF_EVEN, Emin=-999999, Emax=999999,
                              traps=[decimal.InvalidOperation, decimal.DivisionByZero, decimal.Overflow])
    with decimal.localcontext(default):
        made = [line(KINDS[at % len(KINDS)], rand) for at in range(OPERATIONS)]
    for row in made:
        yield "\t".join(row)
