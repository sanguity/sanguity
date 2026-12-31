#!/usr/bin/env python3
"""Writes down exactly what Python does, so that the Rust in crates/pycompat can be held to it: one table a file,
crates/pycompat/tests/data/<name>.tsv, which the crate's test reads. Run it from anywhere, with the table's name:

  python3 tools/pycompat_data.py float_repr

A table is the same byte for byte whichever Python (3.11 or later) and machine writes it: fixed values and a seeded
random, lines ending in a line feed. A new table is a function in TABLES that returns its lines. Commit what it
writes; tests/test_pycompat_data.py fails if the committed file and the tool disagree.

float_repr: a float's 64 bits as 16 hex digits, a tab, its repr(), sorted by the bits, none twice."""
import decimal, os, random, struct, sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def to_bits(value):
    return struct.unpack(">Q", struct.pack(">d", value))[0]


def from_bits(bits):
    return struct.unpack(">d", struct.pack(">Q", bits))[0]


def ties_down_to_even(value):
    """Whether value, above 0, lies exactly halfway between the two shortest decimals that read back as it, the lower
    one ending in an even digit: repr takes that one, and Rust's {:e} the higher"""
    exact = decimal.Decimal(value).as_tuple()   # every digit of the binary value: nothing is rounded
    digits = "".join(map(str, exact.digits)).rstrip("0")
    if len(digits) < 2 or len(digits) > 18 or digits[-1] != "5":
        return False
    lower, place = int(digits[:-1]), exact.exponent + len(exact.digits) - len(digits) + 1

    def reads_back(number, exponent):
        return float(f"{number}e{exponent}") == value

    return (lower % 2 == 0 and reads_back(lower, place) and reads_back(lower + 1, place)
            and not reads_back(lower // 10, place + 1) and not reads_back(lower // 10 + 1, place + 1))


def ties(rng, count):
    """count floats that tie down to even: odd / 2**places, whose exact digits end in 5, with about as many digits as a
    float holds. None is near 2**53 or above"""
    found = set()
    while len(found) < count:
        places, digits = rng.randrange(1, 26), rng.randrange(16, 19)
        low, high = 10 ** (digits - 1) // 5 ** places + 1, min(10 ** digits // 5 ** places, 2 ** 53)
        if low < high:
            value = (rng.randrange(low, high) | 1) / 2 ** places
            if ties_down_to_even(value):
                found.add(to_bits(-value if rng.randrange(4) == 0 else value))
    return found


def float_repr():
    # the values every table must have; NaN by its bits, which float("nan") doesn't give alike on every machine
    values = {to_bits(v) for v in (0.0, -0.0, 1e16, 9999999999999998.0, 0.0001, 0.00001, 5e-324,
                                   1.7976931348623157e308, float("inf"), float("-inf"), 0.1, 1e22, 1e100)}
    values.update((0x7FF8000000000000, 0xFFF8000000000000, 0x7FF80000DEADBEEF))   # the last with a payload
    values.update((0x000FFFFFFFFFFFFF, 0x0010000000000000))   # the largest subnormal, the smallest normal
    # every power of two, 2**-1074 to 2**1023: the float below one is nearer to it than the float above
    values.update(1 << place for place in range(52))
    values.update(exponent << 52 for exponent in range(1, 2047))
    # each side of every power of ten around where repr changes from 0.0001 to 1e-05 and 1000000000000000.0 to 1e+16
    for exponent in range(-7, 19):
        ten = to_bits(float(f"1e{exponent}"))
        values.update((ten - 1, ten, ten + 1, ten | 1 << 63))
    rng = random.Random(1)
    # any 64 bits: nearly all of them are huge or tiny, written with an exponent
    values.update(rng.getrandbits(64) for _ in range(2500))
    # numbers as records have them, a few digits and a decimal point: written without one
    for _ in range(1000):
        value = rng.randrange(1, 10 ** rng.randrange(1, 8)) / 10 ** rng.randrange(0, 9)
        values.add(to_bits(-value if rng.randrange(8) == 0 else value))
    # halfway between two shortest decimals (the first three by name; 2**-25 is one too)
    values.update((0x4310000000000001, 0x431F55835AEB96A5, 0x42D4591A948975A8))
    values.update(ties(rng, 400))
    # subnormals, of every length of their 52 bits or so
    for _ in range(48):
        length = rng.randrange(1, 53)
        values.add(1 << length - 1 | rng.getrandbits(length - 1))
    return [f"{bits:016x}\t{from_bits(bits)!r}" for bits in sorted(values)]


TABLES = {"float_repr": float_repr}


def names():
    """Not written yet"""
    return []


def require(name):
    """Not written yet"""


def path(name, root=ROOT):
    return os.path.join(root, "crates", "pycompat", "tests", "data", name + ".tsv")


def data(name):
    """The table's file, as bytes"""
    return "".join(line + "\n" for line in TABLES[name]()).encode("ascii")


def main(args, root=ROOT):
    if len(args) != 1 or args[0] not in TABLES:
        print(f"usage: python3 tools/pycompat_data.py TABLE, one of: {', '.join(TABLES)}", file=sys.stderr)
        return 2
    target = path(args[0], root)
    os.makedirs(os.path.dirname(target), exist_ok=True)
    with open(target, "wb") as f:
        f.write(data(args[0]))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
