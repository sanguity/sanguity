"""codec: bytes as text. Four tab-separated cells: the codec (utf-8-sig, cp1252 with errors="replace", or utf-16; with
" cut" after it, decoded with final=False, a cut character left out), the bytes in hex, "text" or "error", and as a
JSON string what it decodes to or the words of the UnicodeDecodeError. utf-8-sig, and whatever is cut, is decoded by
Python's incremental decoder, which answers "" for the start of a byte order mark."""
import codecs, json, random

CRATE = "pycompat"
ROWS = 700   # generated, of each codec

MARKS = (b"\xff\xfe", b"\xfe\xff")
UTF8 = [
    b"", b"a", b"\xef\xbb\xbf", b"\xef\xbb\xbfa", b"\xef\xbb\xbf\xef\xbb\xbfa", b"\xef\xbb", b"\xef", b"a\xef\xbb\xbf",
    b"Kalium \xc3\xbc", b"\xff", b"a\x80", b"\xc0\xaf", b"\xc1\x80", b"\xc3", b"a\xc3", b"\xc3a", b"\xe2\x82", b"\xe2\x82a",
    b"\xe0\x80\x80", b"\xe0\x80", b"\xed\xa0\x80", b"\xf0\x80\x80", b"\xf0\x9f\x98", b"\xf0\x9f\x98a",
    b"\xf4\x90\x80\x80", b"\xf5\x80", b"\xef\xbb\xbf\xff", b"\xef\xbb\xbfab\xe2\x82", b"\x00\x85\xc2\x85",
]
UTF16 = [
    b"", b"a\x00", b"\xff\xfe", b"\xfe\xff", b"\xff\xfea\x00", b"\xfe\xff\x00a", b"\xff\xfe\xff\xfe", b"\xff\xfea",
    b"\xfe\xff\x00", b"\xff\xfea\x00b", b"\xff\xfe\x00\xd8A\x00", b"\xfe\xff\xd8\x00\x00A", b"\xff\xfe\x00\xd8",
    b"\xff\xfe\x00\xd8A", b"\xfe\xff\xd8\x00", b"\xfe\xff\xd8\x00\x00", b"\xff\xfe\x00\xdc", b"\xff\xfe\x00\xdcA\x00",
    b"\xff\xfe\x00\xd8\x00\xd8", b"\xff\xfe\x00\xd8\x00\xdc", b"\xfe\xff\xd8\x3d\xde\x00", b"\xff\xfea\x00\x00\xd8",
    b"\xff\xfe\x00\x00", b"\xff\xfea\x00\xdc", b"\xff\xfe\x00\xd8\x00", b"a", b"\x00\xd8",
]
CP1252 = [b"", bytes(range(256)), b"\x81\x8d\x8f\x90\x9d", b"\xef\xbb\xbfa", b"Gr\xf6\xdfe \x80 5\xb5g"]
# what final=False leaves out, and what stays an error
CUT_UTF8 = [
    b"", b"\xef", b"\xef\xbb", b"\xef\xbb\xbf", b"\xef\xbb\xbf\xef\xbb\xbfa", b"\xef\xbb\xbf\xef", b"a\xc3",
    b"a\xe2\x82", b"a\xf0\x9f\x98", b"a\xed", b"a\xed\xa0", b"a\xed\xbf", b"\xef\xbb\xbf\xed\xa0", b"\xed\xa0\x80",
    b"\xed\xa0a", b"\xe0\x80", b"\xf4\x90", b"\xf0\x80", b"a\x80", b"a\xff", b"\xc3a",
]
# the last two bytes, a character's first and second: every first, and each edge a second can lie at
CUT_PAIRS = [bytes([first, second]) for first in range(0xC0, 0x100)
             for second in (0x7F, 0x80, 0x8F, 0x90, 0x9F, 0xA0, 0xBF, 0xC0)]
CUT_UTF16 = [bytes.fromhex(h) for h in (
    "fffe", "feff", "fffe61", "fffe610000d841", "fffe610000d8", "fffe00d8", "fffe00d841", "feffd800", "feff0061d8",
    "fffe00dc", "fffe00dc41", "fffe00d84100", "fffe00d800d8", "fffe00d800d841", "fffe00d800dc", "fffe3dd800de41")]


def decoded(name, raw):
    codec, _, cut = name.partition(" ")
    try:
        if codec == "utf-8-sig" or cut:
            return "text", codecs.getincrementaldecoder(codec)().decode(raw, final=not cut)
        return "text", raw.decode(codec, "replace" if codec == "cp1252" else "strict")
    except UnicodeDecodeError as error:
        return "error", str(error)


def made(chance, codec):
    size = chance.choice([1, 2, 3, 4, 6, 9, 16])
    if codec == "utf-8-sig":
        pieces = [b"a", b" ", b"\xc3\xbc", b"\xe2\x82\xac", b"\xf0\x9f\x98\x80", b"\xef\xbb\xbf", b"\xc3", b"\xe2\x82",
                  b"\xf0\x9f", b"\x80", b"\xbf", b"\xe0", b"\xed", b"\xf4", b"\x90", b"\x9f", b"\xa0", b"\xff", b"\xc0"]
        return b"".join(chance.choice(pieces) if chance.randrange(5) else bytes([chance.randrange(256)])
                        for _ in range(size))
    if codec == "utf-16":
        order = chance.randrange(2)
        units = [0x61, 0xE9, 0x20AC, 0xD800, 0xD83D, 0xDBFF, 0xDC00, 0xDE00, 0xDFFF, 0xFEFF, 0xFFFE, 0]
        raw = b"".join((chance.choice(units) if chance.randrange(4) else chance.randrange(0x10000))
                       .to_bytes(2, "little" if order == 0 else "big") for _ in range(size))
        if chance.randrange(3) == 0:
            raw = raw[:-1]
        return MARKS[order] + raw
    return bytes(chance.randrange(256) for _ in range(size))


def cases():
    chance = random.Random("codec")
    found = []
    for codec, fixed in (("utf-8-sig", UTF8), ("cp1252", CP1252), ("utf-16", UTF16)):
        found += [(codec, raw) for raw in fixed]
        found += [(codec, made(chance, codec)) for _ in range(ROWS)]
    # drawn after the others, whose rows so stay as they were
    for codec, fixed in (("utf-8-sig", CUT_UTF8 + CUT_PAIRS), ("utf-16", CUT_UTF16)):
        found += [(codec + " cut", raw) for raw in fixed]
        found += [(codec + " cut", made(chance, codec)) for _ in range(ROWS)]
    return found


def lines():
    out = []
    for codec, raw in cases():
        kind, said = decoded(codec, raw)
        out.append(f"{codec}\t{raw.hex()}\t{kind}\t{json.dumps(said)}")
    return out
