"""pdf_widths: server/pdfdoc.py's width() and wrap() of a text."""
import random

from pycompat_tables import _pdf

CRATE = "records"
UNICODE = "15.0.0"

SIZES = [6, 7.2, 8, 9, 10, 10.5, 11, 13, 18, 14 * 0.8]
ROOMS = [0, 3, 10, 40, 100, 126.5, 240, 504]
WRAPPED = [
    "", "\n", "a\n\nb", "11.8 Low  Nov 3", "  two  spaces  ", "W" * 200, "iiiiiiii " * 30,
    "Supercalifragilisticexpialidocious and more", "one\u00a0two\u00a0three four five six seven eight nine ten",
    "5\u2153 mg of 10\u2079 cells \u2264 5 \u05d0\u05d1\u05d2 " * 4, "a\tb\r\nc d " * 10, "x y " * 40,
    "ab " + "m" * 90 + " cd", "\u200e \u200e word", "- " * 100,
]


def lines():
    pdfdoc = _pdf.pdfdoc()
    chance = random.Random("pdf_widths")
    out = []
    every = "".join(chr(i) for i in range(32, 256)) + "".join(pdfdoc._EXTRA)
    for bold in (False, True):
        for ch in every:
            out.append(_pdf.line("width", [ch, 1000, bold], pdfdoc.width(ch, 1000, bold)))
    for text in _pdf.texts("pdf_widths", 300, 60) + WRAPPED:
        size, bold = chance.choice(SIZES), chance.random() < 0.5
        out.append(_pdf.line("width", [text, size, bold], pdfdoc.width(text, size, bold)))
    for text in WRAPPED + _pdf.texts("pdf_wrap", 300, 120):
        for _ in range(2):
            size, room, bold = chance.choice(SIZES), chance.choice(ROOMS), chance.random() < 0.5
            out.append(_pdf.line("wrap", [text, size, room, bold], list(pdfdoc.wrap(text, size, room, bold))))
    # a line that is exactly as wide as the room
    for bold in (False, True):
        for text in ("aaaa bbbb", "Wide word"):
            for room in (pdfdoc.width(text, 10, bold), pdfdoc.width(text.split()[0], 10, bold)):
                out.append(_pdf.line("wrap", [text, 10, room, bold], list(pdfdoc.wrap(text, 10, room, bold))))
    # spaces kept in a paragraph exactly as wide as the room, and words that exactly fill a line of a longer one
    for text, fits in (("a  b", "a  b"), ("aaaa bbbb cccc", "aaaa bbbb")):
        room = pdfdoc.width(fits, 10)
        out.append(_pdf.line("wrap", [text, 10, room, False], list(pdfdoc.wrap(text, 10, room))))
    return list(dict.fromkeys(out))
