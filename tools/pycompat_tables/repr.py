"""repr: a string as a JSON string, then its repr() as one. No string holds a surrogate, as a Rust one can't."""
import json, random, unicodedata

from pycompat_tables.py_str import CHARS, text

CRATE = "pycompat"
UNICODE = "15.0.0"
ROWS = 2000

FIXED = ["", "a", "Kalium", "it's", 'say "x"', "'\"", "\\", "\\'", "a\tb\nc\rd", "".join(CHARS),
         "".join(c for c in CHARS if c != "'"), "".join(c for c in CHARS if c != '"')] + CHARS


def values():
    if unicodedata.unidata_version != UNICODE:
        raise RuntimeError(f"repr needs the Python with Unicode {UNICODE}")
    chance = random.Random("repr")
    return FIXED + [text(chance) for _ in range(ROWS)]


def lines():
    return [json.dumps(s) + "\t" + json.dumps(repr(s)) for s in values()]
