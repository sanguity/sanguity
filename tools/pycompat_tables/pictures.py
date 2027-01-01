"""pictures: a function's name, what it is given and what 0.4.2 makes of it, each as JSON. "picture" is one file's bytes
(hex, or a fixture under tests/fixtures/) and what is said of them: ocr.dimensions, doc_add.kind_of,
journal_photos.kind_of, strip and orientation, and ocr_lines' own orientation of a JPEG. "png" and "shown" are
ocr_lines' picture of a scanned page. Every picture is made up here or by tests/fixtures/ocr/."""
import hashlib, json, os, random, struct, sys, zlib

from pycompat_tables._labs import ROOT, line

CRATE = "records"
LONG = 400   # a result's bytes past this are written as their size and SHA-256
FIXTURES = ("ocr/blank.png", "ocr/scan.png", "ocr/scan.jpg", "ocr/scan.pbm")


def server():
    if ROOT not in sys.path:
        sys.path.insert(0, ROOT)
    from server import doc_add, journal_photos, ocr, ocr_lines
    return doc_add, journal_photos, ocr, ocr_lines


# ------------------------------------------------------------------ pictures written block by block

def seg(marker, body):
    return bytes((0xFF, marker)) + struct.pack(">H", len(body) + 2) + body


def exif(entries=(), *, end=">", sub=(), body=None):
    """An EXIF block: a first directory of (tag, type, count, 4 bytes), and a second one it points to."""
    head = (b"MM\x00*" if end == ">" else b"II*\x00") + struct.pack(end + "I", 8)
    entries = list(entries)
    after = 8 + 2 + 12 * (len(entries) + bool(sub)) + 4
    if sub:
        entries.append((0x8769, 4, 1, struct.pack(end + "I", after)))
    pack = lambda found: struct.pack(end + "H", len(found)) + b"".join(
        struct.pack(end + "HHI", tag, kind, count) + value for tag, kind, count, value in found) + b"\0" * 4
    return b"Exif\0\0" + (body if body is not None else head + pack(entries) + (pack(sub) if sub else b""))


def turned(value, end=">", kind=3, count=1):
    return (0x0112, kind, count, struct.pack(end + "HH", value, 0))


def jpeg(*segments, frame=0xC0, width=3, height=2, after=b""):
    sof = seg(frame, b"\x08" + struct.pack(">HH", height, width) + b"\x01\x01\x11\x00")
    return (b"\xff\xd8" + b"".join(segments) + sof + seg(0xDA, b"\x01\x01\x00\x00\x3f\x00")
            + b"\x12\xff\x00\x34\xff\xd0\x56\xff\xd9" + after)


def chunk(kind, body):
    return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body))


def png(*extra, width=3, height=2, after=b"", end=True):
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 0, 0, 0, 0))
            + b"".join(extra) + chunk(b"IDAT", zlib.compress(b"\0" * (width + 1) * height))
            + (chunk(b"IEND", b"") if end else b"") + after)


def part(kind, body):
    return kind + struct.pack("<I", len(body)) + body + b"\0" * (len(body) & 1)


def webp(*parts, size=None):
    body = b"WEBP" + b"".join(parts)
    return b"RIFF" + struct.pack("<I", len(body) if size is None else size) + body


VP8 = part(b"VP8 ", b"\x30\x01\x00\x9d\x01\x2a" + struct.pack("<HH", 3, 2) + b"\0\0")
VP8L = part(b"VP8L", b"\x2f" + (2 | 1 << 14).to_bytes(4, "little") + b"\0")


def vp8x(flags, width=3, height=2):
    return part(b"VP8X", bytes((flags, 0, 0, 0)) + (width - 1).to_bytes(3, "little") + (height - 1).to_bytes(3, "little"))


def gif(*frames, screen=(3, 2), table=False, trailer=b";", head=b"GIF89a"):
    out = head + struct.pack("<HH", *screen) + bytes((0x80 if table else 0, 0, 0)) + (b"\0\0\0\xff\xff\xff" if table else b"")
    for w, h in frames:
        out += b"!\xf9\x04\0\0\0\0\0" + b"," + struct.pack("<HHHHB", 0, 0, w, h, 0) + b"\x02\x02L\x01\0"
    return out + trailer


def tiff(*pages, end="<", loop=False, count=None):
    """pages: each a list of (tag, type, value) in one directory."""
    out = (b"II*\x00" if end == "<" else b"MM\x00*") + struct.pack(end + "I", 8)
    for i, entries in enumerate(pages):
        after = len(out) + 2 + 12 * len(entries) + 4
        out += struct.pack(end + "H", len(entries) if count is None else count)
        for tag, kind, value in entries:
            out += struct.pack(end + "HHI", tag, kind, 1)
            out += struct.pack(end + "H", value) + b"\0\0" if kind == 3 else struct.pack(end + "I", value)
        last = i == len(pages) - 1
        out += struct.pack(end + "I", (8 if loop else 0) if last else after)
    return out


def sized(width, height, kind=3):
    return [(256, kind, width), (257, kind, height)]


def bmp(width, height):
    return b"BM" + b"\0" * 12 + struct.pack("<Iii", 40, width, height) + b"\0" * 14


def pictures():
    place = [(0x8825, 4, 1, b"\0\0\0\x08"), (0x010F, 2, 4, b"Abc\0"), (0x0132, 2, 4, b"now\0")]
    taken = [(0x9003, 2, 4, b"now\0"), (0xA431, 2, 4, b"123\0"), (0x927C, 7, 4, b"made")]
    jfif = b"JFIF\0\x01\x02\x00\x00\x48\x00\x48"
    xmp = b"http://ns.adobe.com/xap/1.0/\0<x>GPS made up</x>"
    found = [b"", b"made up", b"\xff\xd8", b"\xff\xd8\xff\xd9", jpeg(), jpeg(frame=0xC2, width=65535, height=1),
             jpeg(frame=0xC4), jpeg(after=b"\0\0\0"), jpeg(after=b"appended made up"),
             jpeg(seg(0xE0, jfif + b"\x00\x00")), jpeg(seg(0xE0, jfif + b"\x01\x01abc")), jpeg(seg(0xE0, jfif)),
             jpeg(seg(0xE0, b"JFXX\0made")), jpeg(seg(0xFE, b"a made-up comment")), jpeg(seg(0xED, b"Photoshop 3.0\0IPTC")),
             jpeg(seg(0xE1, xmp)), jpeg(seg(0xE2, b"ICC_PROFILE\0\x01\x01made")), jpeg(seg(0xEE, b"Adobe\0made")),
             jpeg(seg(0xE2, b"MPF\0made")), jpeg(seg(0xE1, exif(place, sub=taken))),
             jpeg(seg(0xE1, exif(place + [turned(6)], sub=taken))), jpeg(seg(0xE1, exif([turned(6, "<")], end="<"))),
             jpeg(seg(0xE1, exif([turned(3)])), seg(0xE1, exif([turned(8)]))),
             jpeg(seg(0xE1, exif([])), seg(0xE1, exif([turned(8)]))),
             jpeg(seg(0xE1, exif(body=b"made up"))), jpeg(b"\xff", seg(0xE1, exif([turned(6)]))),
             jpeg(seg(0xE1, b"Exif\0x" + exif([turned(6)])[6:]))]
    found += [jpeg(seg(0xE1, exif([turned(v)]))) for v in (0, 1, 2, 3, 4, 5, 6, 7, 8, 9)]
    found += [jpeg(seg(0xE1, exif([turned(6, kind=4)]))), jpeg(seg(0xE1, exif([turned(6, count=2)]))),
              jpeg(seg(0xFE, b"x" * 40), seg(0xE1, exif([turned(6)])))]
    text = [chunk(b"tEXt", b"Comment\0GPS made up"), chunk(b"tIME", b"\x07\xeb\x01\x01\0\0\0"),
            chunk(b"eXIf", exif(place, sub=taken)[6:]), chunk(b"gAMA", struct.pack(">I", 45455)), chunk(b"prVt", b"made")]
    found += [png(), png(*text), png(text[1]), png(text[2]), png(after=b"\0\0"), png(after=b"made up"), png(end=False),
              png(width=0x10000, height=1), b"\x89PNG\r\n\x1a\n" + chunk(b"tEXt", b"first"), b"\x89PNG\r\n\x1a\n"]
    found += [webp(VP8), webp(VP8L), webp(vp8x(0x0C), VP8, part(b"EXIF", exif(place, sub=taken)[6:]), part(b"XMP ", b"GPS made up")),
              webp(vp8x(0x2C), part(b"ICCP", b"odd"), VP8), webp(vp8x(0x02, 70000, 3), part(b"ANIM", b"\0" * 6), part(b"ANMF", b"\0" * 16)),
              webp(part(b"ALPH", b"made")), webp(VP8, part(b"made", b"up")), webp(VP8) + b"made up", webp(VP8, size=2),
              webp(VP8, size=1000), webp(), webp(part(b"VP8?", b"made"))]
    found += [gif((3, 2)), gif((3, 2), (7, 1), table=True), gif((1, 1), screen=(40, 30)), gif(), gif((3, 2), trailer=b""),
              gif((3, 2), head=b"GIF87a"), gif((3, 2), trailer=b"?"), b"GIF8"]
    ocr = server()[2]
    found += [tiff(sized(3, 2)), tiff(sized(3, 2, 4), end=">"), tiff(sized(3, 2), sized(70000, 5, 4)),
              tiff(sized(3, 2) + [(256, 3, 99)]), tiff([(256, 3, 3)]), tiff([(256, 5, 3), (257, 3, 2)]),
              tiff(sized(3, 2), loop=True), tiff(*[sized(3, 2)] * (ocr.MAX_PAGES + 5)),
              tiff(sized(3, 2), count=ocr.TIFF_ENTRIES + 1), b"II*\x00\0\0\0\0", b"MM\x00*"]
    found += [bmp(3, 2), bmp(3, -2), bmp(-3, 2), b"BM", b"P1\n3 2\n", b"P4\n3 2\n\0\0", b"P5 # made up\n3 2 255\n",
              b"P6\n# a\n# b\n3\n2\n255\n", b"P7\n3 2\n", b"P5\n3\n", b"P5\n1234567890 2\n"]
    found += [b"\0\0\0\x18ftyp" + brand + b"\0\0\0\0" for brand in (b"heic", b"heix", b"hevc", b"heim", b"heis",
                                                                       b"mif1", b"msf1", b"avif", b"mp42")]
    found += [b"%PDF-1.4", b" " * 1019 + b"%PDF-", b" " * 1020 + b"%PDF-", jpeg(seg(0xFE, b"%PDF-1.4"))]
    return found


def changes(raw, rng):
    """raw cut at a few places and with a byte changed at a few."""
    for at in sorted(rng.sample(range(len(raw)), min(5, len(raw)))):
        yield raw[:at]
    for at in sorted(rng.sample(range(len(raw)), min(5, len(raw)))):
        yield raw[:at] + bytes([(raw[at] + rng.randrange(1, 256)) % 256]) + raw[at + 1:]


def unpacked(raw):
    """A PNG with its pixels unpacked, as zlib's builds pack the same pixels differently."""
    at, out, pixels = 8, [raw[:8]], b""
    while at + 12 <= len(raw):
        size = struct.unpack(">I", raw[at:at + 4])[0]
        kind, body = raw[at + 4:at + 8], raw[at + 8:at + 8 + size]
        if kind == b"IDAT":
            pixels += body
        else:
            out.append(kind + body)
        at += 12 + size
    return b"".join(out) + b"IDAT" + zlib.decompress(pixels)


def written(v):
    if isinstance(v, bytes):
        return v.hex() if len(v) <= LONG else {"size": len(v), "sha256": hashlib.sha256(v).hexdigest()}
    if isinstance(v, (list, tuple)):
        return [written(x) for x in v]
    return v


def said(what):
    try:
        return written(what())
    except ValueError as e:
        return {"refused": str(e)}


def about(data):
    doc_add, photos, ocr, ocr_lines = server()

    def stripped():
        clean, kind, removed = photos.strip(data)
        return [clean, kind, removed]
    return {"dimensions": said(lambda: ocr.dimensions(data)), "kind": said(lambda: doc_add.kind_of(data)),
            "photo_kind": said(lambda: photos.kind_of(data)), "strip": said(stripped),
            "orientation": said(lambda: photos.orientation(data)),
            "page_orientation": said(lambda: ocr_lines._orientation(data)) if data[:2] == b"\xff\xd8" else None}


def lines():
    ocr_lines = server()[3]
    out = []
    rng = random.Random(1477)
    for name in FIXTURES:
        with open(os.path.join(ROOT, "tests", "fixtures", *name.split("/")), "rb") as f:
            out.append(line("picture", {"fixture": name}, about(f.read())))
    bases = pictures()
    seen = set()
    # one of each format is cut and changed
    for i, raw in enumerate(bases):
        several = [raw]
        if raw in (jpeg(seg(0xE1, exif([turned(6, "<")], end="<"))), png(), webp(VP8), webp(VP8L), gif((3, 2)),
                   tiff(sized(3, 2)), bmp(3, 2), b"P5 # made up\n3 2 255\n"):
            several += changes(raw, rng)
        for data in several:
            if data not in seen:
                seen.add(data)
                out.append(line("picture", {"hex": data.hex()}, about(data)))
    pnm = [b"P4\n9 2\n\x00\x80\xff\x00", b"P4\n3 2\n\xa0\x40", b"P5\n3 2\n255\n" + bytes(range(6)),
           b"P6\n2 1\n255\n" + bytes(range(6)), b"P5\n300 2\n255\n" + bytes(600), b"P5\n3 2\n255\n" + bytes(7),
           b"P5\n3 2\n255\n" + bytes(5), b"P5\n3 2\n65535\n" + bytes(12), b"P5\n0 2\n255\n", b"P5 3 2 255\n" + bytes(6),
           b"P3\n1 1\n255\n0 0 0", b"P4\n99999999 99999999\n\0", b"P4\n1 1\n"]
    for raw in pnm:
        out.append(line("png", {"hex": raw.hex()}, written(unpacked(made) if (made := ocr_lines.png(raw)) else None)))
    shown = [("pbm", pnm[0]), ("pgm", pnm[2]), ("ppm", pnm[3]), ("jpg", pnm[2]), ("pgm", pnm[6]), ("jpg", jpeg()),
             ("png", png()), ("pgm", jpeg()), ("jpg", png()), ("tif", tiff(sized(3, 2))), ("jpg", webp(VP8)),
             ("jpg", b""), ("pgm", b""), ("jpg", jpeg(seg(0xE1, exif([turned(1)])))),
             ("jpg", jpeg(seg(0xE1, exif([turned(6)]))))]
    for kind, raw in shown:
        got = ocr_lines.picture(kind, raw)
        if got and got[0] == "image/png" and raw[:1] == b"P":
            got = (got[0], unpacked(got[1]))
        out.append(line("shown", [kind, {"hex": raw.hex()}], written(got)))
    return out
