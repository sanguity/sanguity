#!/usr/bin/env python3
"""Writes crates/pycompat/src/unicode_tables.rs: what Unicode 15.0 says of characters, asked of Python, for the Rust
that must do what Python does. Run it with the Python whose Unicode is 15.0 (3.12):

  python3 tools/make_unicode_tables.py

With another it writes nothing (exit 2). tests/test_table_unicode_blocks.py fails if the committed file and this tool
disagree."""
import os, re, sys, unicodedata

UNICODE = "15.0.0"
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TARGET = os.path.join(ROOT, "crates", "pycompat", "src", "unicode_tables.rs")
MAJORS = "LMNPSZ"   # what is in none of their runs is C
SIGMA, FINAL = "\u03a3", "\u03c2"


def characters():
    return (chr(point) for point in range(0x110000) if not 0xD800 <= point <= 0xDFFF)


def runs(keyed):
    """(first, last, key) for each run of adjacent code points with one key, from (point, key) in order"""
    found = []
    for point, key in keyed:
        if found and found[-1][1] == point - 1 and found[-1][2] == key:
            found[-1][1] = point
        else:
            found.append([point, point, key])
    return found


def where(holds):
    """(first, last) for each run of characters holds() is true of"""
    return [(a, b) for a, b, _ in runs((ord(c), None) for c in characters() if holds(c))]


def after_a_sigma(before):
    """Whether Python takes the sigma after `before` for the last letter of a word"""
    return (before + SIGMA).lower().endswith(FINAL)


def cased(c):
    """Cased and not case-ignorable: a sigma right after it, alone, is final"""
    return after_a_sigma(c)


def ignorable(c):
    """Case-ignorable: a final sigma is decided by looking past it, to the A"""
    return not after_a_sigma(c) and after_a_sigma("A" + c)


def cased_at_all(c):
    """Cased, case-ignorable or not: title() writes the letter after it small"""
    return (c + "a").title().endswith("a")


def decimals():
    """The runs of decimal digits, each of them some tens of 0 to 9 in order"""
    found = where(lambda c: unicodedata.decimal(c, None) is not None)
    for first, last in found:
        assert all(unicodedata.decimal(chr(p)) == (p - first) % 10 for p in range(first, last + 1)), hex(first)
    return found


def table(name, kind, doc, rows):
    return [f"/// {doc}", f"pub(crate) const {name}: &[{kind}] = &[", *(f"    {row}," for row in rows), "];"]


def ranges(name, doc, found):
    return table(name, "(u32, u32)", doc, (f"(0x{a:04X}, 0x{b:04X})" for a, b in found))


def escaped(text):
    return "".join(f"\\u{{{ord(c):x}}}" for c in text)


def text():
    if unicodedata.unidata_version != UNICODE:
        print(f"needs the Python with Unicode {UNICODE}, and this one has {unicodedata.unidata_version}",
              file=sys.stderr)
        raise SystemExit(2)
    word = re.compile(r"\w")
    for c in characters():   # what the Rust takes as given
        category = unicodedata.category(c)[0]
        assert (word.fullmatch(c) is not None) == (category in "LN" or c == "_"), f"\\w of {ord(c):04X}"
    majors = runs((ord(c), unicodedata.category(c)[0]) for c in characters() if unicodedata.category(c)[0] in MAJORS)
    out = [f"//! Tables of Unicode {UNICODE}, written by `tools/make_unicode_tables.py`: never edit them by hand. Each",
           "//! is sorted by code point; a range has both its ends.",
           "",
           "use crate::unicode::Major::{self, L, M, N, P, S, Z};",
           ""]
    out += table("MAJOR", "(u32, u32, Major)", "The major category of every character whose isn't C",
                 (f"(0x{a:04X}, 0x{b:04X}, {key})" for a, b, key in majors))
    out += [""] + ranges("ASSIGNED", "Every character Unicode has, private use ones among them",
                         where(lambda c: unicodedata.category(c) != "Cn"))
    out += [""] + ranges("PRINTABLE", "`isprintable()`", where(str.isprintable))
    out += [""] + ranges("DECIMAL", "Decimal digits, in tens of 0 to 9 from each range's start", decimals())
    out += [""] + ranges("CASED", "Cased and not case-ignorable, as a final sigma is decided", where(cased))
    out += [""] + ranges("CASE_IGNORABLE", "Case-ignorable, as a final sigma is decided", where(ignorable))
    out += [""] + table("FOLDED", "(u32, &str)", "`casefold()` of every character it changes",
                        (f'(0x{ord(c):04X}, "{escaped(c.casefold())}")' for c in characters() if c.casefold() != c))
    out += [""] + table("UPPER", "(u32, &str)", "`upper()` of every character it changes",
                        (f'(0x{ord(c):04X}, "{escaped(c.upper())}")' for c in characters() if c.upper() != c))
    out += [""] + table("TITLE", "(u32, &str)", "`title()` of every character where that isn't `upper()`",
                        (f'(0x{ord(c):04X}, "{escaped(c.title())}")' for c in characters() if c.title() != c.upper()))
    out += [""] + ranges("CASED_AT_ALL", "Cased, case-ignorable ones among them", where(cased_at_all))
    for name, doc, category in (("OTHER_SYMBOL", "Category So", "So"), ("MODIFIER_SYMBOL", "Category Sk", "Sk"),
                                ("ENCLOSING", "Category Me", "Me")):
        out += [""] + ranges(name, doc, where(lambda c: unicodedata.category(c) == category))
    return "".join(line + "\n" for line in out)


def main():
    written = text().encode("ascii")   # made first: a failure leaves the old file
    with open(TARGET, "wb") as f:
        f.write(written)
    return 0


if __name__ == "__main__":
    sys.exit(main())
