"""What the tables pdf_text, pdf_widths and pdf_docs share: the server's PDF writer and made-up text."""
import json, os, random, sys

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def pdfdoc():
    if ROOT not in sys.path:
        sys.path.insert(0, ROOT)
    from server import pdfdoc as module
    return module


def line(name, args, said):
    return "\t".join((name, json.dumps(args), json.dumps(said)))


# letters the fonts have and lack: Windows-1252 and what it lacks, accents apart, marks that stay, fractions, powers,
# Hebrew, Arabic and their direction marks, spaces, controls and characters Unicode 15.0 has no name for
TEXTS = [
    "", " ", "Glucose 5.4 mmol/L", "caf\u00e9", "cafe\u0301", "a\u0308o\u0308", "\u0101\u0141\u0142", "5\u2153", "\u2153",
    "5 \u00bd", "1\u20443", "5\u20443", "x\u00bc5\u00be", "\u215f2", "10\u2079", "10\u00b9\u00b2", "10\u207b\u00b3",
    "m\u00b2", "x10\u00b9\u2070/L", "\u2070", "\u207b", "\u2264 5 \u2265 3", "\u226e 5", "\u2260 4", "=\u0338",
    "\u25b2\u25bc\u2192\u2190\u2212\u2010\u2011\u2713", "a\u2009b\u202fc\u00a0d\u3000e", "\u03bcg \u00b5g", "\u338d",
    "\ufb01n", "\u2122 \u2116 \u2103", "\uff21\uff22\uff11", "\u05e9\u05dc\u05d5\u05dd 12 mg",
    "\u05e9\u05b8\u05c1\u05dc", "abc \u05d0\u05d1\u05d2 def", "\u0645\u0631\u062d\u0628\u0627 5",
    "\ufefb\ufe8d", "\u200e\u200f\u061c\u202ahi\u202e\u2066\u2069", "a\tb\r\nc", "\x00\x07\x7f\x81\x9f\u00ad",
    "\u0958\u09cb\u0dda", "\U0001d15e\U0001d160", "\U0001f600 ok", "\ue000\u0378\U000e0001", "\u4e2d\u6587",
    "m\u00b2\u2153 5\x00\u2153 \u0663\u2153",
    "\u20ac\u201a\u0192\u201e\u2026\u2020\u2021\u02c6\u2030\u0160\u2039\u0152\u017d\u2018\u2019\u201c\u201d\u2022"
    "\u2013\u2014\u02dc\u0161\u203a\u0153\u017e\u0178", "\u3392\u33a1\u2474\u2460\u00a8\u00af", "(a) \\b\\ )(",
]

ALPHABET = [chr(i) for i in range(32, 127)] + [" "] * 20 + list("".join(TEXTS))


def texts(seed, count, longest=12):
    chance = random.Random(seed)
    return ["".join(chance.choice(ALPHABET) for _ in range(chance.randrange(longest))) for _ in range(count)]
