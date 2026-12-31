"""combining_classes: one line for each character with a combining class other than 0, sorted: its code point as 6 hex
digits, a tab, its class, a tab, the SHA-256 of its NFC with one mark of each such class: for each class in order, the
NFC of the character then the mark, and of the mark then the character, each in UTF-8 and ended by the byte FF. A
class's mark is its first character that NFC leaves as it is. Two marks change places when the first's class is the
higher, so the two orders tell the character's class from every other."""
import hashlib, unicodedata

CRATE = "pycompat"
UNICODE = "15.0.0"


def classed():
    return [chr(p) for p in range(0x110000) if unicodedata.combining(chr(p))]


def marks(characters):
    """The mark of each class, by class"""
    found = {}
    for c in characters:
        if unicodedata.normalize("NFC", c) == c:
            found.setdefault(unicodedata.combining(c), c)
    return [found[k] for k in sorted(found)]


def said(c, others):
    return [unicodedata.normalize("NFC", pair) for mark in others for pair in (c + mark, mark + c)]


def lines():
    characters = classed()
    others = marks(characters)
    assert len(others) == len({unicodedata.combining(c) for c in characters}), "a class with no mark NFC leaves"
    found = []
    for c in characters:
        data = b"".join(part.encode("utf-8") + b"\xff" for part in said(c, others))
        found.append(f"{ord(c):06x}\t{unicodedata.combining(c)}\t{hashlib.sha256(data).hexdigest()}")
    return found
