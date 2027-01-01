"""pdf_docs: files server/pdfdoc.py writes. "drawn" gives a document's pages as calls, and its objects with their
streams unpacked (the packed bytes depend on zlib) and what watched() says of its texts; "jpegs" gives the whole file
of from_jpegs, or the words it refuses with."""
import random, re, struct, zlib

from pycompat_tables import _pdf

CRATE = "records"
UNICODE = "15.0.0"


def opened(data):
    """The file's header, each object with its stream unpacked, and its trailer, each as latin-1 text"""
    start = int(data.rsplit(b"startxref\n", 1)[1].split(b"\n")[0])
    table, trailer = data[start:].split(b"trailer\n")
    offsets = [int(row.split()[0]) for row in table.split(b"\n")[3:-1]]
    out = [data[:offsets[0]]]
    for n, (at, end) in enumerate(zip(offsets, offsets[1:] + [start]), start=1):
        head, body = data[at:end].split(b" obj\n", 1)
        assert head == b"%d 0" % n and body.endswith(b"\nendobj\n")
        body = body[:-8]
        found = re.match(rb"<< /Length (\d+) /Filter /FlateDecode >>\nstream\n", body)
        if found:
            packed = body[found.end():found.end() + int(found[1])]
            body = b"<< /Filter /FlateDecode >>\nstream\n" + zlib.decompress(packed) + b"\nendstream"
        out.append(body)
    out.append(trailer.split(b"startxref\n")[0])
    return [part.decode("latin-1") for part in out]


def drawn(script):
    pdfdoc = _pdf.pdfdoc()
    more = {} if script["producer"] else {"author": None}
    doc = pdfdoc.Document(title=script["title"], size=tuple(script["size"]), **more)
    with pdfdoc.watched() as w:
        for calls in script["pages"]:
            page = doc.page()
            for name, *a in calls:
                if name == "part":
                    pdfdoc.part(a[0])
                elif name == "wrap":
                    pdfdoc.wrap(*a)
                elif name == "dash":
                    page.line(*a[:6], dash=a[6])
                else:
                    getattr(page, name)(*a)
    return [opened(doc.output()), pdfdoc.said(w)]


def call(chance, text):
    def n():
        return chance.choice([0, 1, 36, 54.5, 300, 611.995, -0.001, 1 / 3, 2.675, 1234567.891, 100.125])

    def color():
        return chance.choice([0, 0.9, 1, 0.333, [0.1, 0.2, 0.3], [0, 0.5, 1]])

    def points():
        return [[n(), n()] for _ in range(chance.randrange(1, 5))]

    size, bold = chance.choice([6, 9, 10, 10.5, 11.200000000000001, 18]), chance.random() < 0.5
    w = chance.choice([0.5, 0.8, 1, 0.25, 2])
    return chance.choice([
        ["text", n(), n(), text, size, bold, color()],
        ["text", n(), n(), text, size, bold, color()],
        ["text_right", n(), n(), text, size, bold, color()],
        ["line", n(), n(), n(), n(), w, color()],
        ["dash", n(), n(), n(), n(), w, color(), [3, chance.choice([2, 1.5])]],
        ["box", n(), n(), n(), n(), w, color()],
        ["rect", n(), n(), n(), n(), color()],
        ["polyline", points(), w, color()],
        ["shape", points(), color()],
        ["dot", n(), n(), chance.choice([1.4, 2, 0.7]), color()],
        ["wrap", text, size, 200, bold],
        ["part", chance.choice(["Name", "Lab", "Notes", ""])],
    ])


def scripts():
    chance = random.Random("pdf_docs")
    texts = [t for t in _pdf.TEXTS + _pdf.texts("pdf_docs", 200, 40)]
    out = [
        {"title": "", "producer": True, "size": [612, 792], "pages": []},
        {"title": "Emergency card for \u05d0 (x) \\ \u4e2d", "producer": False, "size": [595.276, 841.89],
         "pages": [[], [["text", 50, 700, "", 10, False, 0]]]},
        # more lines to tell of than are named, one told of twice, and parts
        {"title": "Said", "producer": True, "size": [612, 792], "pages": [
            [["part", "Name"]] + [["text", 1, 1, f"line  {i}\t\u0141 \u4e2d {i}", 10, False, 0] for i in range(27)]
            + [["text", 1, 1, "the last, \u0416", 10, False, 0], ["wrap", "line  0\t\u0141 \u4e2d 0", 10, 50, False],
             ["part", "Lab"],
               ["text", 1, 1, "line  0\t\u0141 \u4e2d 0", 10, False, 0], ["text", 1, 1, "\u2264 only", 10, False, 0]]]},
    ]
    while len(out) < 12:
        pages = [[call(chance, chance.choice(texts)) for _ in range(chance.randrange(30))]
                 for _ in range(chance.randrange(1, 4))]
        out.append({"title": chance.choice(texts), "producer": chance.random() < 0.7,
                    "size": chance.choice([[612, 792], [595.276, 841.89]]), "pages": pages})
    return out


def jpeg(w, h, comps=3, bits=8, marker=0xC0, before=b"", size=None):
    """A made-up JPEG: what comes before its frame header, the header, and a little after it"""
    frame = struct.pack(">BHHB", bits, h, w, comps) + b"\x01\x11\x00" * comps
    return (b"\xff\xd8" + before + bytes((0xFF, marker)) + struct.pack(">H", len(frame) + 2 if size is None else size)
            + frame + b"\xff\xda\x00\x02\x00endobj\r\n\xff\xd9")


APP0 = b"\xff\xe0\x00\x10JFIF\x00\x01\x02\x00\x00\x01\x00\x01\x00\x00"


def jpeg_sets():
    good = jpeg(1275, 1650, before=APP0)
    yield [[good, 0]]
    yield [[good, 90], [jpeg(1, 30000, 1), 180], [jpeg(4032, 3024, marker=0xC2), 270], [jpeg(151, 7, marker=0xC1), 0]]
    yield [[jpeg(10, 10, before=b"\xff\xff\xff\x01\xff\xd0\xff\xc4\x00\x03\x00"), 0]]
    yield [[jpeg(30000, 1), 0], [jpeg(23, 2, before=b"\xff"), 0]]
    yield []
    bad = [b"", b"GIF89a", b"\xff\xd8\xff", b"\xff\xd8\xff\xd9", b"\xff\xd8" + APP0 + b"\xff\xda\x00\x02",
           b"\xff\xd8\xff\xe0\x00\x01x", b"\xff\xd8\xff\xe0\xff\xff", b"\xff\xd8\xff\xe0", b"\xff\xd8" + APP0 + b"zz",
           jpeg(5, 5, marker=0xC3), jpeg(5, 5, marker=0xC9), jpeg(5, 5, size=7), jpeg(5, 5)[:11], jpeg(5, 5)[:12],
           jpeg(5, 5, bits=12), jpeg(5, 5, comps=4), jpeg(5, 5, comps=2), jpeg(0, 5), jpeg(5, 0), jpeg(30001, 5),
           jpeg(5, 30001), jpeg(5, 5, before=b"\xff\xda\x00\x02")]
    for one in bad:
        yield [[one, 0]]
    yield [[good, 45]]
    yield [[good, -90]]
    yield [[good, 360]]
    yield [[good, 0], [b"GIF89a", 0]]


def lines():
    pdfdoc = _pdf.pdfdoc()
    out = [_pdf.line("drawn", [script], drawn(script)) for script in scripts()]
    for pages in jpeg_sets():
        try:
            said = {"file": pdfdoc.from_jpegs([(data, rotate) for data, rotate in pages]).hex()}
        except ValueError as e:
            said = {"refused": str(e)}
        out.append(_pdf.line("jpegs", [[[data.hex(), rotate] for data, rotate in pages]], said))
    return out
