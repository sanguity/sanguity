"""Nine made-up PDFs written here, each for what the other sets of pages.py don't reach: the text operators and fonts the
layout text depends on (a font's parts given by reference among them), other ways a file is put together and packed, every kind of picture a scanned page can hold, and
the five kinds of encryption that open without a password.

No date, name or path is written. Streams are packed at zlib's level 0, which every build of zlib writes alike, and the
randomness encryption draws is seeded, so the same bytes come out each time."""
import base64, contextlib, io, os, random, zlib

HELVETICA = b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>"


class Writer:
    """Objects numbered from 1, then a cross-reference table."""

    def __init__(self, version=b"1.7"):
        self.objects = []
        self.head = b"%PDF-" + version + b"\n"

    def add(self, body=None):
        self.objects.append(body)
        return len(self.objects)

    def set(self, number, body):
        self.objects[number - 1] = body

    def stream(self, data, entries=b"", packed=True):
        if packed:
            data, entries = zlib.compress(data, 0), entries + b" /Filter /FlateDecode"
        return self.add(stream(data, entries))

    def output(self, root):
        out, offsets = bytearray(self.head), []
        for number, body in enumerate(self.objects, 1):
            offsets.append(len(out))
            out += b"%d 0 obj\n" % number + body + b"\nendobj\n"
        at = len(out)
        out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(offsets) + 1)
        out += b"".join(b"%010d 00000 n \n" % o for o in offsets)
        out += b"trailer\n<< /Size %d /Root %d 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(offsets) + 1, root, at)
        return bytes(out)


def stream(data, entries=b""):
    return b"<< /Length %d %s >>\nstream\n" % (len(data), entries) + data + b"\nendstream"


def said(x, y, text, size=12, font=b"F1"):
    return b"BT /%s %d Tf %d %d Td (%s) Tj ET\n" % (font, size, x, y, text)


def heading(what):
    return said(72, 760, b"Fictional page: " + what + b". Made up for testing only.", 10)


def document(pages, version=b"1.7"):
    """pages: [(content, its /Resources or None for those of the page tree, other entries of the page)] after writer
    has made what they refer to."""
    def write(writer, shared):
        tree, kids = writer.add(), []
        for content, resources, extra in pages:
            entries = b"" if resources is None else b" /Resources " + resources
            kids.append(writer.add(b"<< /Type /Page /Parent %d 0 R /Contents %d 0 R%s %s >>"
                                   % (tree, writer.stream(content), entries, extra)))
        writer.set(tree, b"<< /Type /Pages /Kids [%s] /Count %d /MediaBox [0 0 612 792] /Resources %s >>"
                   % (b" ".join(b"%d 0 R" % k for k in kids), len(kids), shared))
        return writer.output(writer.add(b"<< /Type /Catalog /Pages %d 0 R >>" % tree))
    return write


# ------------------------------------------------------------------ text

def text():
    writer = Writer()
    helvetica = writer.add(HELVETICA)
    # a TrueType font with widths of its own and an encoding that renames some codes
    widths = b" ".join(b"%d" % (250 + code * 37 % 500) for code in range(32, 127))
    descriptor = writer.add(b"<< /Type /FontDescriptor /FontName /MadeUp /Flags 32 /FontBBox [0 -200 1000 900] "
                            b"/MissingWidth 400 >>")
    truetype = writer.add(b"<< /Type /Font /Subtype /TrueType /BaseFont /MadeUp /FirstChar 32 /LastChar 126 /Widths [%s] "
                          b"/FontDescriptor %d 0 R /Encoding << /BaseEncoding /WinAnsiEncoding /Differences "
                          b"[65 /bullet /endash /Euro 97 /fi /uni00B5 /emdash] >> >>" % (widths, descriptor))
    # a Type3 font: its glyphs are drawings, named as Adobe's list names them, its widths in its own units
    letters = b"abcdefghijklmnopqrstuvwxyz"
    glyph = writer.stream(b"50 0 d0 0 0 40 40 re f")
    procs = b" ".join(b"/%c %d 0 R" % (c, glyph) for c in letters) + b" /space %d 0 R" % glyph
    differences = b"32 /space 97 " + b" ".join(b"/%c" % c for c in letters)
    type3 = writer.add(b"<< /Type /Font /Subtype /Type3 /FontBBox [0 0 50 50] /FontMatrix [0.02 0 0 0.02 0 0] "
                       b"/CharProcs << %s >> /Encoding << /Differences [%s] >> /FirstChar 32 /LastChar 122 /Widths [%s] >>"
                       % (procs, differences, b" ".join(b"%d" % (20 + code % 30) for code in range(32, 123))))
    form = writer.add(stream(said(72, 600, b"Words drawn by a form of their own"),
                             b"/Type /XObject /Subtype /Form /BBox [0 0 612 792] /Resources << /Font << /F1 %d 0 R >> >>"
                             % helvetica))
    fonts = b"<< /Font << /F1 %d 0 R /F2 %d 0 R /F3 %d 0 R >> /XObject << /Fm1 %d 0 R >> >>" % (
        helvetica, truetype, type3, form)
    inline = b"q 40 0 0 40 72 600 cm BI /W 2 /H 2 /CS /G /BPC 8 ID \x00\x55\xaa\xff EI Q\n"
    pages = [
        # TJ: numbers that move the next string a little, a space, many spaces, and back
        heading(b"TJ") + b"BT /F1 12 Tf 72 700 Td [(Gluc) 15 (ose) -250 (fasting) -3000 (95) -1500 (mg/dL)] TJ "
        b"0 -20 Td [(Back) 400 (over) -9000 (far) 12000 (returned)] TJ ET\n",
        heading(b"quote operators") + b"BT /F1 12 Tf 14 TL 72 700 Td (first line) Tj (second by a quote) ' "
        b"4 1 (third by a double quote) \" (fourth keeps its spacing) ' ET\n",
        heading(b"T* TD TL") + b"BT /F1 12 Tf 72 700 Td (start here) Tj 0 -16 TD (down by TD) Tj T* (then T star) Tj "
        b"30 TL T* (after a wider leading) Tj 200 0 TD (beside it) Tj ET\n",
        heading(b"Tc Tw") + said(72, 700, b"plain words set one by one") +
        b"BT /F1 12 Tf 3 Tc 72 680 Td (spread letters apart) Tj 300 0 Td (END) Tj ET\n"
        b"BT /F1 12 Tf 0 Tc 14 Tw 72 660 Td (wide gaps between these words) Tj 300 0 Td (END) Tj ET\n"
        b"BT /F1 12 Tf 0 Tw 72 640 Td (back to none) Tj 300 0 Td (END) Tj ET\n",
        heading(b"Tz Ts") + b"BT /F1 12 Tf 50 Tz 72 700 Td (squeezed to half as wide) Tj 300 0 Td (END) Tj ET\n"
        b"BT /F1 12 Tf 180 Tz 72 680 Td (stretched) Tj 300 0 Td (END) Tj ET\n"
        b"BT /F1 12 Tf 100 Tz 72 660 Td (area) Tj 7 Ts (2) Tj 0 Ts ( and raised) Tj 30 Ts (far above) Tj ET\n",
        heading(b"form") + said(72, 700, b"Words of the page itself, before the form") + b"q /Fm1 Do Q\n",
        heading(b"inline image") + said(72, 700, b"Before the picture in the line") + inline +
        said(72, 560, b"After the picture in the line"),
        heading(b"TrueType") + said(72, 700, b"ABC abc widths of their own", font=b"F2") +
        b"BT /F2 12 Tf 72 680 Td [(narrow) -2000 (WIDE) -2000 (\\200\\201)] TJ 300 0 Td (END) Tj ET\n" +
        said(72, 660, b"Helvetica under it for the columns"),
        heading(b"Type3") + said(72, 700, b"drawn letters with widths of their own", font=b"F3") +
        said(300, 700, b"second column", font=b"F3") + said(72, 680, b"helvetica under the drawn letters"),
        heading(b"inherited resources") + said(72, 700, b"The fonts of this page are its parent's"),
        heading(b"scaled cm") + b"q 0.5 0 0 0.5 0 0 cm\n" + said(144, 1400, b"Half size by the page matrix", 24) +
        said(700, 1400, b"and a second column", 24) + b"Q\n"
        b"BT /F1 1 Tf 12 0 0 12 72 660 Tm (Sized by the text matrix) Tj 20 0 Td (far along) Tj ET\n"
        b"q 2 0 0 2 0 0 cm BT /F1 6 Tf 36 320 Td (Doubled) Tj 100 0 Td (END) Tj ET Q\n",
        # two lines closer than a font's height: merged into one row only where no two start at the same place
        heading(b"overlap") + said(72, 700, b"Upper of two that share a left edge") +
        said(72, 694, b"Lower of two that share a left edge") + said(72, 660, b"Left of two that share none") +
        said(300, 654, b"right, a little lower") + said(72, 620, b"Three rows") + said(200, 614, b"second") +
        said(72, 608, b"third starts where the first does"),
        # the same place twice: the order drawn is the order read
        heading(b"tie") + said(72, 700, b"FIRSTDRAWN") + said(72, 700, b"SECONDDRAWN") + said(72, 700, b"third") +
        said(300, 660, b"right") + said(72, 660, b"left, drawn after") + said(300, 660, b"right again"),
        # lines each side of a font's height apart, of two heights, and of 1.2 of it; columns far enough along that a
        # column's width, 1.25 times a weighted average, decides which one a word falls in
        heading(b"line distances") + said(72, 700, b"base row") + said(200, 689, b"eleven below: same row") +
        said(72, 670, b"next row") + said(200, 658, b"twelve below: own row") +
        said(72, 630, b"then") + said(72, 616, b"fourteen below") + said(72, 601, b"fifteen below") +
        said(72, 578, b"twenty-three below: no blank line") + said(72, 554, b"twenty-four below: one blank line") +
        b"BT /F1 12 Tf 72 520 Td (inside one object) Tj 0 -11 Td ( stays) Tj 0 -13 Td (goes on) Tj ET\n" +
        b"".join(said(x, 480, b"c%d" % x) for x in (72, 150, 233, 318, 401, 487, 540)) +
        said(540, 460, b"far right edge"),
        # a gap is counted in spaces as drawn, never narrower than the space glyph
        heading(b"space widths") + said(72, 720, b"An ordinary line for the width of a column of text") +
        b"BT /F1 12 Tf -2 Tc 72 700 Td [(narrowed) -6000 (gap) -6000 (gap)] TJ ET\n"
        b"BT /F1 12 Tf -2 Tc 2 Tw 72 680 Td [(narrowed and widened) -6000 (gap)] TJ ET\n"
        b"BT /F1 12 Tf 0 Tc 9 Tw 72 660 Td [(wide spaces) -6000 (gap)] TJ ET\n"
        b"BT /F1 12 Tf 0 Tw 3 Tc 72 640 Td [(spread) -6000 (gap)] TJ ET\n",
    ]
    listed = [(content, None if b"inherited" in content else fonts, b"") for content in pages]
    return document(listed + indirect(writer, helvetica))(writer, fonts)


def indirect(writer, helvetica):
    """Pages in fonts whose parts are each an object of their own, referred to where they are usually written out."""
    of = lambda body: b"%d 0 R" % writer.add(body)
    widths = lambda first, last: of(b"[%s]" % b" ".join(b"%d" % (250 + code * 37 % 500) for code in range(first, last)))
    descriptor = of(b"<< /Type /FontDescriptor /FontName /MadeUp /Flags 32 /FontBBox [0 -200 1000 900] "
                    b"/MissingWidth 400 >>")
    differences = of(b"[65 /bullet /endash /Euro 97 /fi /uni00B5 /emdash]")
    encoding = of(b"<< /Type /Encoding /BaseEncoding /WinAnsiEncoding /Differences %s >>" % differences)
    truetype = of(b"<< /Type /Font /Subtype /TrueType /BaseFont /MadeUp /FirstChar 32 /LastChar 126 /Widths %s "
                  b"/FontDescriptor %s /Encoding %s >>" % (widths(32, 127), descriptor, encoding))
    letters = b"abcdefghijklmnopqrstuvwxyz"
    glyph = b"%d 0 R" % writer.stream(b"50 0 d0 0 0 40 40 re f")
    procs = of(b"<< %s /space %s >>" % (b" ".join(b"/%c %s" % (c, glyph) for c in letters), glyph))
    named = of(b"<< /Differences %s >>" % of(b"[32 /space 97 %s]" % b" ".join(b"/%c" % c for c in letters)))
    type3 = of(b"<< /Type /Font /Subtype /Type3 /FontBBox [0 0 50 50] /FontMatrix %s /CharProcs %s /Encoding %s "
               b"/FirstChar 32 /LastChar 122 /Widths %s >>"
               % (of(b"[0.02 0 0 0.02 0 0]"), procs, named, widths(32, 123)))
    to_unicode = b"%d 0 R" % writer.stream(b"1 beginbfrange\n<0020> <007e> <0020>\nendbfrange\n")
    below = of(b"<< /Type /Font /Subtype /CIDFontType2 /BaseFont /MadeUp /W %s /DW 600 >>"
               % of(b"[32 %s]" % widths(32, 127)))
    composite = of(b"<< /Type /Font /Subtype /Type0 /BaseFont /MadeUp /Encoding /Identity-H /DescendantFonts %s "
                   b"/ToUnicode %s >>" % (of(b"[%s]" % below), to_unicode))
    fonts = b"<< /Font << /F1 %d 0 R /F2 %s /F3 %s /F4 %s >> >>" % (helvetica, truetype, type3, composite)
    codes = lambda words: b"".join(b"\\000\\%03o" % c for c in words)
    pages = [
        heading(b"TrueType by reference") + said(72, 700, b"ABC abc widths of their own", font=b"F2") +
        said(300, 700, b"second column", font=b"F2") + said(72, 680, b"Helvetica under it for the columns"),
        heading(b"Type3 by reference") + said(72, 700, b"drawn letters with widths of their own", font=b"F3") +
        said(300, 700, b"second column", font=b"F3") + said(72, 680, b"helvetica under the drawn letters"),
        heading(b"two bytes a code") + said(72, 700, codes(b"Glucose 95 mg/dL"), font=b"F4") +
        said(300, 700, codes(b"second column"), font=b"F4") + said(72, 680, b"helvetica under the codes"),
    ]
    return [(content, fonts, b"") for content in pages]


# ------------------------------------------------------------------ how a file is put together

def _predicted(data, columns):
    """data in rows of columns bytes under the PNG "up" predictor."""
    above, out = bytes(columns), bytearray()
    for at in range(0, len(data), columns):
        row = data[at:at + columns].ljust(columns, b" ")
        out += b"\x02" + bytes((a - b) & 255 for a, b in zip(row, above))
        above = row
    return bytes(out)


def _packed_rows(data, columns, entries=b""):
    return stream(zlib.compress(_predicted(data, columns), 0),
                  entries + b" /Filter /FlateDecode /DecodeParms << /Predictor 12 /Columns %d >>" % columns)


def compact():
    """A cross-reference stream, an object stream for all but the streams, and a predictor under both and the
    contents."""
    content = (heading(b"object streams") + said(72, 700, b"Read through a cross-reference stream") +
               said(72, 680, b"and packed in rows under a predictor"))
    inside = {1: b"<< /Type /Catalog /Pages 2 0 R >>", 2: b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
              3: b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 5 0 R "
                 b"/Resources << /Font << /F1 4 0 R >> >> >>", 4: HELVETICA}
    index, bodies = [], b""
    for number, body in inside.items():
        index.append(b"%d %d" % (number, len(bodies)))
        bodies += body + b"\n"
    head = b" ".join(index) + b"\n"
    out, offsets = bytearray(b"%PDF-1.5\n"), {}
    for number, body in ((5, _packed_rows(content, 10)),
                         (6, _packed_rows(head + bodies, 16, b"/Type /ObjStm /N 4 /First %d" % len(head)))):
        offsets[number] = len(out)
        out += b"%d 0 obj\n" % number + body + b"\nendobj\n"
    offsets[7] = len(out)
    rows = b"\x00\x00\x00\x00\xff"
    rows += b"".join(b"\x02" + (6).to_bytes(3, "big") + bytes([place]) for place in range(len(inside)))
    rows += b"".join(b"\x01" + offsets[n].to_bytes(3, "big") + b"\x00" for n in (5, 6, 7))
    out += b"7 0 obj\n" + _packed_rows(rows, 5, b"/Type /XRef /Size 8 /W [1 3 1] /Root 1 0 R") + b"\nendobj\n"
    return bytes(out + b"startxref\n%d\n%%%%EOF\n" % offsets[7])


def _lzw(data):
    """data as LZW codes of nine bits: each byte its own code, the table cleared before it would need ten."""
    codes = []
    for at, byte in enumerate(data):
        if at % 200 == 0:
            codes.append(256)
        codes.append(byte)
    codes.append(257)
    bits = "".join(f"{code:09b}" for code in codes)
    bits += "0" * (-len(bits) % 8)
    return int(bits, 2).to_bytes(len(bits) // 8, "big")


def _run_length(data):
    out = b""
    for at in range(0, len(data), 100):
        piece = data[at:at + 100]
        out += bytes([len(piece) - 1]) + piece
    return out + b"\x81 \x80"   # 128 spaces, then the end


def filtered():
    """Contents packed by LZW, ASCII85, ASCIIHex and RunLength, then an update added at the end that replaces the first
    page's contents and a line of the second's."""
    writer = Writer()
    font = writer.add(HELVETICA)
    resources = b"<< /Font << /F1 %d 0 R >> >>" % font
    tree, kids, contents = writer.add(), [], []
    for name, pack in ((b"LZWDecode", _lzw), (b"ASCII85Decode", lambda d: base64.a85encode(d) + b"~>"),
                       (b"ASCIIHexDecode", lambda d: d.hex().encode("ascii") + b">"), (b"RunLengthDecode", _run_length)):
        content = heading(name) + said(72, 700, b"Unpacked by " + name + b" before it is read") * 1
        content += said(72, 680, b"a second line of the same page")
        contents.append(writer.add(stream(pack(content), b"/Filter /" + name)))
        kids.append(writer.add(b"<< /Type /Page /Parent %d 0 R /MediaBox [0 0 612 792] /Contents %d 0 R /Resources %s >>"
                               % (tree, contents[-1], resources)))
    writer.set(tree, b"<< /Type /Pages /Kids [%s] /Count 4 >>" % b" ".join(b"%d 0 R" % k for k in kids))
    root = writer.add(b"<< /Type /Catalog /Pages %d 0 R >>" % tree)
    first = writer.output(root)
    before = int(first.rsplit(b"startxref\n", 1)[1].split()[0])
    out, table = bytearray(first), b""
    for number, words in ((contents[0], b"Written over by the update added later"),
                          (contents[1], b"The second page was written over too")):
        table += b"%d 1\n%010d 00000 n \n" % (number, len(out))
        out += b"%d 0 obj\n" % number + stream(heading(b"update") + said(72, 700, words)) + b"\nendobj\n"
    at = len(out)
    out += b"xref\n" + table + b"trailer\n<< /Size %d /Root %d 0 R /Prev %d >>\nstartxref\n%d\n%%%%EOF\n" % (
        len(writer.objects) + 1, root, before, at)
    return bytes(out)


# ------------------------------------------------------------------ pictures

def _ramp(count):
    return bytes(i * 37 % 256 for i in range(count))


def pictures():
    """A page for each kind of picture a scan can be kept as, and for each reason one isn't taken."""
    writer = Writer()
    tree, kids = writer.add(), []

    def image(width, height, data, entries, packed=True):
        return writer.stream(data, b"/Type /XObject /Subtype /Image /Width %d /Height %d %s" % (width, height, entries),
                             packed)

    def page(images, box=b"0 0 72 72", extra=b""):
        names = b" ".join(b"/Im%d %d 0 R" % (i, number) for i, number in enumerate(images))
        content = writer.stream(b"".join(b"q 72 0 0 72 0 0 cm /Im%d Do Q\n" % i for i in range(len(images))))
        kids.append(writer.add(b"<< /Type /Page /Parent %d 0 R /MediaBox [%s] /Contents %d 0 R "
                               b"/Resources << /XObject << %s >> >> %s >>" % (tree, box, content, names, extra)))

    icc3 = writer.stream(b"made up", b"/N 3")
    icc1 = writer.stream(b"made up", b"/N 1")
    grey = b"/ColorSpace /DeviceGray /BitsPerComponent 8"
    rgb = b"/ColorSpace /DeviceRGB /BitsPerComponent 8"
    page([image(8, 6, _ramp(144), rgb)])
    page([image(8, 6, _ramp(144), b"/ColorSpace [/ICCBased %d 0 R] /BitsPerComponent 8" % icc3)])
    page([image(8, 6, _ramp(48), b"/ColorSpace [/ICCBased %d 0 R] /BitsPerComponent 8" % icc1)])
    page([image(8, 6, _ramp(48), b"/ColorSpace [/CalGray << /WhitePoint [0.95 1 1.09] >>] /BitsPerComponent 8")])
    indexed = bytes(i % 5 for i in range(48))   # past the last entry too
    page([image(8, 6, indexed, b"/ColorSpace [/Indexed /DeviceRGB 3 <FF000000FF000000FF808080>] /BitsPerComponent 8")])
    page([image(8, 6, indexed, b"/ColorSpace [/Indexed /DeviceGray 3 <0040C0FF>] /BitsPerComponent 8")])
    page([image(8, 6, _ramp(48), grey + b" /Decode [1 0]")])
    page([image(4, 4, _ramp(16), grey), image(9, 7, _ramp(63), grey)])
    # turned a quarter: the dots to an inch are counted across the page as shown
    page([image(200, 100, _ramp(20000), grey)], b"0 0 72 144", b"/Rotate 90")
    page([image(12, 4, b"\xaa\x50\x0f\xf0\x33\xc0\x80\x10", b"/ImageMask true")])
    page([image(12, 4, b"\xaa\x50\x0f\xf0\x33\xc0\x80\x10", b"/ColorSpace /DeviceGray /BitsPerComponent 1 /Decode [1 0]")])
    one_bit = b"/ColorSpace /DeviceGray /BitsPerComponent 1"
    page([image(8, 6, b"\x00\x10\x01\x00\x10\x01", one_bit +
                b" /Filter /CCITTFaxDecode /DecodeParms << /K -1 /Columns 8 /Rows 6 >>", False)])
    page([image(8, 6, b"made up", rgb + b" /Filter /JPXDecode", False)])
    page([image(8, 6, b"made up", one_bit + b" /Filter /JBIG2Decode", False)])
    page([image(8, 6, _ramp(192), b"/ColorSpace /DeviceCMYK /BitsPerComponent 8")])
    page([image(8, 6, bytes(i % 2 for i in range(48)),
                b"/ColorSpace [/Indexed /DeviceCMYK 1 <00000000000000FF>] /BitsPerComponent 8")])
    page([image(8, 6, _ramp(96), b"/ColorSpace /DeviceGray /BitsPerComponent 16")])
    page([image(8, 6, _ramp(100), rgb)])
    page([image(10000, 6001, _ramp(16), grey)])   # more pixels than are read: said, never unpacked
    page([image(8, 6, _ramp(20), grey)])
    writer.set(tree, b"<< /Type /Pages /Kids [%s] /Count %d >>" % (b" ".join(b"%d 0 R" % k for k in kids), len(kids)))
    return writer.output(writer.add(b"<< /Type /Catalog /Pages %d 0 R >>" % tree))


# ------------------------------------------------------------------ a fixed-pitch grid

def courier():
    """Reports typed in Courier: a text object a cell, each column a whole number of characters along. Where a cell starts
    is then a whole multiple of the character width the layout works out, up to its last bit."""
    writer = Writer()
    font = writer.add(b"<< /Type /Font /Subtype /Type1 /BaseFont /Courier >>")
    rng = random.Random("features courier")
    words = (b"Sodium", b"Potassium", b"Chloride", b"Glucose", b"Urea", b"mmol/L", b"mg/dL", b"low", b"high", b"-")
    pages = []
    for _ in range(40):
        # sizes whose pitch has a decimal place, so that the widths' sum isn't exact
        size = rng.choice((8, 12, 14))
        # the heading in the page's own size: another size would change the average width, and no cell would lie on it
        content = [b"BT /F1 %d Tf 36 760 Td (Fictional page: Courier grid. Made up for testing only.) Tj ET\n" % size]
        for row in range(rng.randint(6, 30)):
            column = rng.randint(0, 3)
            while column < 60:
                cell = rng.choice(words) if rng.random() < .6 else b"%d.%d" % (rng.randrange(1000), rng.randrange(100))
                content.append(b"BT /F1 %d Tf %.1f %d Td (%s) Tj ET\n"
                               % (size, 36 + size * .6 * column, 720 - 22 * row, cell))
                column += len(cell) + rng.randint(1, 9)
        pages.append((b"".join(content), None, b""))
    return document(pages)(writer, b"<< /Font << /F1 %d 0 R >> >>" % font)


# ------------------------------------------------------------------ encryption

ENCRYPTIONS = ("RC4-40", "RC4-128", "AES-128", "AES-256", "AES-256-R5")


@contextlib.contextmanager
def _seeded(seed):
    """The system's randomness drawn from seed for the time being."""
    rng = random.Random(seed)
    before = os.urandom, random._urandom
    os.urandom = random._urandom = rng.randbytes
    try:
        yield
    finally:
        os.urandom, random._urandom = before


def encrypted(algorithm):
    """A page with an owner's password and an empty user's one: it opens without being asked for either."""
    import pypdf
    plain = document([(heading(b"encrypted") + said(72, 700, b"Opens with no password, kept by " + algorithm.encode()),
                       None, b"")])
    writer = Writer()
    raw = plain(writer, b"<< /Font << /F1 %d 0 R >> >>" % writer.add(HELVETICA))
    with _seeded(f"features {algorithm}"):
        out = pypdf.PdfWriter(clone_from=io.BytesIO(raw))
        out.metadata = None
        out.encrypt(user_password="", owner_password="made-up owner", algorithm=algorithm)
        done = io.BytesIO()
        out.write(done)
    return done.getvalue()


def made():
    """{name: bytes} of the ten."""
    found = {"text": text(), "compact": compact(), "filtered": filtered(), "pictures": pictures(), "courier": courier()}
    found.update({name.lower(): encrypted(name) for name in ENCRYPTIONS})
    return found
