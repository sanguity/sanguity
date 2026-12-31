"""number_text: a float's 64 bits as 16 hex digits, then tab-separated what Python makes of it, sorted by the bits, none
twice. The columns are COLUMNS: a format as a JSON string, a round() as the result's 16 hex digits, or ! where Python
refuses it."""
import json, math, random, struct

CRATE = "pycompat"
FORMATS = ("g", ".6g", ".2f", ".0g", ".1g", ".17g", ".0f", ".10g", ".12g", ".15g")
ROUNDS = (-2, 0, 1, 2, 6, -1, -308)
COLUMNS = FORMATS + ROUNDS
COUNT = 5000


def to_bits(value):
    return struct.unpack(">Q", struct.pack(">d", value))[0]


def from_bits(bits):
    return struct.unpack(">d", struct.pack(">Q", bits))[0]


def rounded(value, places):
    try:
        return f"{to_bits(round(value, places)):016x}"
    except OverflowError:
        return "!"


def row(bits):
    value = from_bits(bits)
    cells = [json.dumps(format(value, spec)) for spec in FORMATS] + [rounded(value, places) for places in ROUNDS]
    return "\t".join([f"{bits:016x}"] + cells)


def named():
    """The values every table must have"""
    values = {to_bits(v) for v in (
        0.0, -0.0, 0.125, -0.125, 0.375, 2.5, -2.5, 0.5, 1.5, 0.25, 2.675, 1.005, -0.001, -0.004, -0.005,
        5.0, 15.0, 25.0, 50.0, -50.0, 150.0, 250.0, 51.0, 1234567.0, 100000.0, 1000000.0, 999999.0, 999999.5,
        999999.4999999999, 9999995.0, 0.0001, 0.00001, 9.999995e-5, 0.000099999949, 9.5, 99.5, 0.95, 1e22, 1e23,
        9999999999999998.0, 1e16, 1e100, 5e-324, 2.2250738585072014e-308, float("inf"), float("-inf"),
        1.7976931348623157e308, -1.7976931348623157e308, 1.7e308, 1.5e308, 1.4e308, 1e308, 5e307, 6e307, -6e307)}
    values.update((0x7FF8000000000000, 0xFFF8000000000000, 0x7FF80000DEADBEEF))   # NaNs, the last with a payload
    # each side of every power of ten, where the exponent and the choice of :g change
    for exponent in range(-8, 24):
        ten = to_bits(float(f"1e{exponent}"))
        values.update((ten - 1, ten, ten + 1))
    return values


def ties(rng):
    """Floats lying exactly halfway between the two results of some column"""
    values = []
    # odd / 2**(places + 1) has places + 1 decimals, the last a 5
    for places in (0, 1, 2, 6):
        values += [(2 * rng.randrange(10 ** rng.randrange(1, 7)) + 1) / 2 ** (places + 1) for _ in range(150)]
    # halfway for round(x, -1) and round(x, -2)
    values += [float(10 * rng.randrange(100000) + 5) for _ in range(100)]
    values += [float(100 * rng.randrange(100000) + 50) for _ in range(150)]
    # seven significant digits, the last a 5: halfway for :g, with digits before the point and after it
    for before in range(1, 7):
        half = 2 ** (7 - before)
        values += [rng.randrange(10 ** (before - 1) * half, 10 ** before * half) // 2 * 2 / half + 1 / half
                   for _ in range(60)]
    values += [float((10 * rng.randrange(100000, 1000000) + 5) * 10 ** rng.randrange(0, 8)) for _ in range(150)]
    return {to_bits(-v if rng.randrange(4) == 0 else v) for v in values}


def record_like(rng):
    """A few digits and a decimal point, as records have them"""
    value = rng.randrange(1, 10 ** rng.randrange(1, 8)) / 10 ** rng.randrange(0, 9)
    return to_bits(-value if rng.randrange(8) == 0 else value)


def lines():
    rng = random.Random(1)
    values = named() | ties(rng)
    values.update(rng.getrandbits(64) for _ in range(900))   # any 64 bits: nearly all huge or tiny
    while len(values) < COUNT:
        values.add(record_like(rng))
    assert not any(math.isnan(from_bits(b)) and b not in named() for b in values)
    return [row(bits) for bits in sorted(values)]
