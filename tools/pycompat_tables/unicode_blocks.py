"""unicode_blocks: one line a block of 256 code points, the surrogates' blocks left out: the block's number as 4 hex
digits (the code point without its last two), a tab, the SHA-256 of what Python says of each of its characters in
order. For each character, these, each in UTF-8 and ended by the byte FF, which UTF-8 never has:

  lower(), casefold(), NFC, NFKC, the major category, decimal or "-", isprintable(), isspace(), re's \\w (0 or 1);
  then the character among others: lower() of "A" c sigma, of c sigma and of "A" sigma c (a final sigma is decided by
  what is around it), and NFC and NFKC of it between combining marks (their order is decided by their classes)."""
import hashlib, re, unicodedata

CRATE = "pycompat"
UNICODE = "15.0.0"
SIGMA = "\u03a3"
WORD = re.compile(r"\w")


def said(c):
    marked = "a\u0315" + c + "\u0300\u0323"
    return (c.lower(), c.casefold(), unicodedata.normalize("NFC", c), unicodedata.normalize("NFKC", c),
            unicodedata.category(c)[0], str(unicodedata.decimal(c, "-")), "01"[c.isprintable()], "01"[c.isspace()],
            "01"[WORD.fullmatch(c) is not None],
            ("A" + c + SIGMA).lower(), (c + SIGMA).lower(), ("A" + SIGMA + c).lower(),
            unicodedata.normalize("NFC", marked), unicodedata.normalize("NFKC", marked))


def lines():
    found = []
    for block in range(0x110000 >> 8):
        if 0xD8 <= block <= 0xDF:
            continue
        data = b"".join(part.encode("utf-8") + b"\xff"
                        for point in range(block << 8, (block + 1) << 8) for part in said(chr(point)))
        found.append(f"{block:04x}\t{hashlib.sha256(data).hexdigest()}")
    return found
