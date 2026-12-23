"""A small PDF writer on the standard library, for the visit summary (summary.py, #48).

Enough for a printed page of text, tables and sparklines: US Letter pages, the two standard Helvetica fonts (every
PDF reader has them, so nothing is embedded), text in Windows-1252 (WinAnsiEncoding; other characters are put as
their plain form, ⅓ as 1/3, or "?" when none says the same, and changed() lists those a reader would see changed), lines, filled rectangles and shapes, polylines and dots, in grey or a colour, each page's
drawing compressed with zlib. Text widths come from the fonts' published metrics, so lines can be wrapped and
columns cut to fit. The output is bytes, built in memory: nothing is written to disk.

    doc = Document(title="Visit summary")
    page = doc.page()
    page.text(50, 740, "Hello", size=12, bold=True)
    pdf_bytes = doc.output()

Coordinates are PDF points (1/72 inch) from the bottom-left corner of the page.

from_jpegs (documents 2, #1400) writes one PDF of photos, a page each at DPI, each JPEG put in as it is (never decoded),
the page turned by /Rotate so a phone's portrait photo stands upright; no information dictionary, no dates.
"""
import contextlib, contextvars, re, struct, unicodedata, zlib

WIDTH, HEIGHT = 612, 792   # US Letter

# Advance widths (per 1000 units of font size) of the printable ASCII characters, 32 (space) to 126 (~), from the
# Adobe Font Metrics of Helvetica and Helvetica-Bold
_REG = [278, 278, 355, 556, 556, 889, 667, 191, 333, 333, 389, 584, 278, 333, 278, 278, 556, 556, 556, 556, 556,
        556, 556, 556, 556, 556, 278, 278, 584, 584, 584, 556, 1015, 667, 667, 722, 722, 667, 611, 778, 722, 278, 500,
        667, 556, 833, 722, 778, 667, 778, 722, 667, 611, 722, 667, 944, 667, 667, 611, 278, 278, 278, 469, 556, 333,
        556, 556, 500, 556, 556, 278, 556, 556, 222, 222, 500, 222, 833, 556, 556, 556, 556, 333, 500, 278, 556, 500,
        722, 500, 500, 500, 334, 260, 334, 584]
_BOLD = [278, 333, 474, 556, 556, 889, 722, 238, 333, 333, 389, 584, 278, 333, 278, 278, 556, 556, 556, 556, 556,
         556, 556, 556, 556, 556, 333, 333, 584, 584, 584, 611, 975, 722, 722, 722, 722, 667, 611, 778, 722, 278, 556,
         722, 611, 833, 722, 778, 667, 778, 722, 667, 611, 722, 667, 944, 667, 667, 611, 333, 278, 333, 584, 556, 333,
         556, 611, 556, 611, 556, 333, 611, 611, 278, 278, 556, 278, 889, 611, 611, 611, 611, 389, 556, 333, 611, 556,
         778, 556, 556, 500, 389, 280, 389, 584]
# a few characters past ASCII the summary uses (Windows-1252 has them); any other is about a digit wide
_EXTRA = {"–": (556, 556), "—": (1000, 1000), "‘": (222, 278), "’": (222, 278), "“": (333, 500), "”": (333, 500),
          "•": (350, 350), "·": (278, 278), "°": (400, 400), "±": (584, 584), "µ": (556, 611), "…": (1000, 1000),
          "×": (584, 584), "¹": (333, 333), "²": (333, 333), "³": (333, 333), " ": (278, 278)}
# characters Windows-1252 lacks, said in ones it has
_PLAIN = {"≤": "<=", "≥": ">=", "▲": "^", "▼": "v", "→": "->", "←": "<-", "−": "-", "‐": "-", "‑": "-", " ": " ",
          " ": " ", "✓": "ok"}


_SUPS = "⁻⁰¹²³⁴⁵⁶⁷⁸⁹"
_SUP_RUN = re.compile(f"[{_SUPS}]+")


def _power(m):
    """A run of superscripts (a unit's 10⁹, #1103): kept where Windows-1252 has each (¹ ² ³), else written "^9" (as a
    plain 9 it would read 109)."""
    run = m.group()
    if all(ch in "¹²³" for ch in run):
        return run
    return "^" + run.translate(str.maketrans(_SUPS, "-0123456789"))


# (#1192) characters Windows-1252 lacks whose plain form above, or below, says exactly the same: not worth a word to
# the person. Any other character not kept is said (changed()), so a card's editor can tell them before it's printed.
_SAME = set(_PLAIN) - {"▲", "▼", "✓"} | {"μ", "⁄"}
_PLAIN.update({"μ": "µ", "≠": "!=", "⁄": "/"})   # Greek mu is the micro sign; the fraction slash a slash
_STRUCK = "\u0338"   # a sign struck through (≮ "not less than"): its plain form would say the sign itself


def _char(ch):
    """One character as the fonts can show it ("" for a control character)."""
    if ch in _PLAIN:
        return _PLAIN[ch]
    if unicodedata.category(ch)[0] == "C":
        return ""
    try:
        ch.encode("cp1252")
        return ch
    except UnicodeEncodeError:
        pass
    parts = unicodedata.normalize("NFKD", ch)
    if parts == ch or _STRUCK in parts:
        return "?"
    # its compatibility form, each part shown as itself or said in turn (⅓ "1/3", ㎍ "µg"); accents dropped (ā "a")
    out = "".join(_char(c) for c in parts if unicodedata.category(c) != "Mn")
    return out or "?"


def _fraction(ch):
    """A precomposed fraction (⅓), not the fraction slash itself: 1⁄3 typed is "1/3", never "1 /3"."""
    return ch != "⁄" and "⁄" in unicodedata.normalize("NFKD", ch)


def plain(text):
    """text with every character the fonts can show: kept when Windows-1252 has it, else its plain form ("?" when
    there is none that says the same). A fraction such as ⅓ is "1/3", after a space when it follows a digit (5⅓
    is "5 1/3", never "51/3")."""
    out = []
    for ch in _SUP_RUN.sub(_power, str(text)):
        if ch in "\r\n\t":
            out.append(" ")
            continue
        p = _char(ch)
        if _fraction(ch) and out and out[-1][-1:].isdigit():
            p = " " + p
        out.append(p)
    return "".join(out)


def changed(text):
    """The characters of text the PDF shows otherwise, each once in order: [(character, as the PDF shows it)]. Those
    said the same way (≤ "<=", ⅓ "1/3", ㎍ "µg", a minus "-", μ "µ", a unit's 10⁹ "10^9") aren't listed: ≠ "!=",
    ā "a" (its accent dropped) and Ł "?" are."""
    seen = {}
    for ch in str(text):
        if ch in seen or ch in "\r\n\t" or ch in _SAME or ch in _SUPS or unicodedata.category(ch)[0] == "C":
            continue
        p, parts = _char(ch), unicodedata.normalize("NFKD", ch)
        faithful = parts != ch and "?" not in p and not any(unicodedata.category(c) == "Mn" for c in parts)
        if p != ch and not faithful:   # (a compatibility form shown whole says the same: ⅓ 1/3, ㎍ µg, ﬁ fi)
            seen[ch] = p
    return list(seen.items())


# what a PDF being drawn shows otherwise: watched() collects each text given to wrap() or Page.text() that changed()
# finds something in, under the part (part()) it's drawn in
_WATCH = contextvars.ContextVar("pdf_watch", default=None)
SAID_MOST = 20


@contextlib.contextmanager
def watched():
    """While a PDF is drawn: the lines its fonts can't show as they are, for said()."""
    w = {"part": "", "lines": {}}
    token = _WATCH.set(w)
    try:
        yield w
    finally:
        _WATCH.reset(token)


def part(name):
    """What's drawn from here on is in the part of this name."""
    w = _WATCH.get()
    if w is not None:
        w["part"] = name


def _see(text):
    w, text = _WATCH.get(), str(text)
    if w is not None and not text.isascii() and changed(text):
        w["lines"].setdefault((w["part"], text))


def said(w):
    """What to tell before it's printed: {"pdfChanged": [{char, prints}], "pdfLines": the first SAID_MOST lines with one
    [{part, text, prints}], "pdfMore": how many more}."""
    lines = list(w["lines"])
    return {"pdfChanged": [{"char": c, "prints": p} for c, p in changed("\n".join(t for _, t in lines[:SAID_MOST]))],
            "pdfLines": [{"part": h, "text": " ".join(t.split()), "prints": " ".join(plain(t).split())} for h, t in lines[:SAID_MOST]],
            "pdfMore": max(0, len(lines) - SAID_MOST)}


def width(text, size, bold=False):
    """How wide text is, in points, at this font size."""
    table, total = _BOLD if bold else _REG, 0
    for ch in plain(text):
        o = ord(ch)
        if 32 <= o <= 126:
            total += table[o - 32]
        else:
            total += _EXTRA.get(ch, (556, 556))[1 if bold else 0]
    return total * size / 1000


def _broken(word, size, room, bold):
    """word (already plain) in pieces that each fit room (a piece is one character at least), in one pass of each
    character's width added up as width() does."""
    table, pieces, start, total = (_BOLD if bold else _REG), [], 0, 0
    for i, ch in enumerate(word):
        o = ord(ch)
        total += table[o - 32] if 32 <= o <= 126 else _EXTRA.get(ch, (556, 556))[1 if bold else 0]
        if total * size / 1000 > room and i > start:
            pieces.append(word[start:i])
            start, total = i, 0
            o = ord(ch)
            total += table[o - 32] if 32 <= o <= 126 else _EXTRA.get(ch, (556, 556))[1 if bold else 0]
    pieces.append(word[start:])
    return pieces


def wrap(text, size, room, bold=False):
    """text broken into lines that fit room points (a word longer than a line is broken across lines, never cut).
    A tuple."""
    _see(text)
    lines = []
    for para in str(text).split("\n"):
        if width(para, size, bold) <= room:   # kept as it is, spaces and all ("11.8 Low  Nov 3")
            lines.append(plain(para))
            continue
        line = ""
        for word in plain(para).split(" "):
            if not word:
                continue
            trial = f"{line} {word}" if line else word
            if width(trial, size, bold) <= room:
                line = trial
                continue
            if line:
                lines.append(line)
            if width(word, size, bold) > room and len(word) > 1:
                *whole, word = _broken(word, size, room, bold)
                lines += whole
            line = word
        lines.append(line)
    return tuple(lines)


def _string(text):
    """A PDF literal string in Windows-1252, with ( ) \\ escaped and bytes past ASCII as octal escapes."""
    out = []
    for b in plain(text).encode("cp1252", "replace"):
        if b in (0x28, 0x29, 0x5C):
            out.append("\\" + chr(b))
        elif 32 <= b < 127:
            out.append(chr(b))
        else:
            out.append(f"\\{b:03o}")
    return "(" + "".join(out) + ")"


def _rgb(c):
    if isinstance(c, (int, float)):
        return f"{c:.3f} {c:.3f} {c:.3f}"
    return " ".join(f"{v:.3f}" for v in c)


class Page:
    def __init__(self):
        self.ops = []

    def text(self, x, y, s, size=10, bold=False, color=0):
        if s:
            _see(s)
            self.ops.append(f"BT /{'F2' if bold else 'F1'} {size:g} Tf {_rgb(color)} rg {x:.2f} {y:.2f} Td {_string(s)} Tj ET")

    def text_right(self, x, y, s, size=10, bold=False, color=0):
        self.text(x - width(s, size, bold), y, s, size, bold, color)

    def line(self, x1, y1, x2, y2, w=0.5, color=0, dash=None):
        """dash: (on, off) in points, for a dashed line (a cut or fold line, #1126)"""
        d = f"[{dash[0]:g} {dash[1]:g}] 0 d " if dash else ""
        self.ops.append(f"{d}{_rgb(color)} RG {w:g} w {x1:.2f} {y1:.2f} m {x2:.2f} {y2:.2f} l S" + (" [] 0 d" if dash else ""))

    def box(self, x, y, w, h, lw=0.5, color=0):
        """A rectangle's outline."""
        self.ops.append(f"{_rgb(color)} RG {lw:g} w {x:.2f} {y:.2f} {w:.2f} {h:.2f} re S")

    def rect(self, x, y, w, h, fill=0.9):
        self.ops.append(f"{_rgb(fill)} rg {x:.2f} {y:.2f} {w:.2f} {h:.2f} re f")

    def polyline(self, pts, w=0.8, color=0):
        if len(pts) >= 2:
            path = " ".join(f"{x:.2f} {y:.2f} {'m' if i == 0 else 'l'}" for i, (x, y) in enumerate(pts))
            self.ops.append(f"1 J 1 j {_rgb(color)} RG {w:g} w {path} S")

    def shape(self, pts, color=0):
        """A filled polygon through pts (a chart's ▲, ▼ or ◆, which the fonts lack, #302)."""
        path = " ".join(f"{x:.2f} {y:.2f} {'m' if i == 0 else 'l'}" for i, (x, y) in enumerate(pts))
        self.ops.append(f"{_rgb(color)} rg {path} h f")

    def dot(self, x, y, r=1.4, color=0):
        k = r * 0.5523   # a circle from four Bézier curves
        self.ops.append(f"{_rgb(color)} rg {x + r:.2f} {y:.2f} m "
                        f"{x + r:.2f} {y + k:.2f} {x + k:.2f} {y + r:.2f} {x:.2f} {y + r:.2f} c "
                        f"{x - k:.2f} {y + r:.2f} {x - r:.2f} {y + k:.2f} {x - r:.2f} {y:.2f} c "
                        f"{x - r:.2f} {y - k:.2f} {x - k:.2f} {y - r:.2f} {x:.2f} {y - r:.2f} c "
                        f"{x + k:.2f} {y - r:.2f} {x + r:.2f} {y - k:.2f} {x + r:.2f} {y:.2f} c f")


class Document:
    """author: the Producer said in the information dictionary; None for none, the title alone (#1126). size: the
    pages' (width, height) in points, US Letter unless given (the emergency card's A4)."""
    def __init__(self, title="", author="Sanguity", size=(WIDTH, HEIGHT)):
        self.title, self.author, self.size, self.pages = title, author, size, []

    def page(self):
        p = Page()
        self.pages.append(p)
        return p

    def output(self):
        """The finished PDF, as bytes."""
        objs = []   # object n is objs[n - 1]

        def add(body):
            objs.append(body)
            return len(objs)

        catalog = add(None)
        pages = add(None)
        reg = add(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>")
        bold = add(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica-Bold /Encoding /WinAnsiEncoding >>")
        kids = []
        for p in self.pages or [Page()]:
            data = zlib.compress("\n".join(p.ops).encode("ascii"), 9)
            content = add(b"<< /Length %d /Filter /FlateDecode >>\nstream\n" % len(data) + data + b"\nendstream")
            kids.append(add((f"<< /Type /Page /Parent {pages} 0 R /MediaBox [0 0 {self.size[0]:g} {self.size[1]:g}] /Contents {content} 0 R "
                             f"/Resources << /Font << /F1 {reg} 0 R /F2 {bold} 0 R >> >> >>").encode()))
        objs[catalog - 1] = f"<< /Type /Catalog /Pages {pages} 0 R >>".encode()
        objs[pages - 1] = f"<< /Type /Pages /Kids [{' '.join(f'{k} 0 R' for k in kids)}] /Count {len(kids)} >>".encode()
        producer = "" if self.author is None else f" /Producer {_string(self.author)}"
        info = add(f"<< /Title {_string(self.title)}{producer} >>".encode())

        out, offsets = bytearray(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n"), []
        for n, body in enumerate(objs, start=1):
            offsets.append(len(out))
            out += b"%d 0 obj\n" % n + body + b"\nendobj\n"
        xref = len(out)
        out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objs) + 1)
        out += b"".join(b"%010d 00000 n \n" % o for o in offsets)
        out += b"trailer\n<< /Size %d /Root %d 0 R /Info %d 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(objs) + 1, catalog, info, xref)
        return bytes(out)


# ---------------------------------------------------------------- one PDF of photos (documents 2, #1400)

DPI = 150   # a photo's pixels to the page's size: 150 to the inch
ROTATIONS = (0, 90, 180, 270)
MAX_SIDE = 14400 * DPI // 72   # a page's side in pixels: PDF 1.4 allows a page of at most 14400 points a side
FRAMES = (0xC0, 0xC1, 0xC2)    # baseline and progressive (Huffman) frames, which every PDF reader's DCTDecode reads
_COLOURS = {1: b"/DeviceGray", 3: b"/DeviceRGB"}


def _frame(data):
    """(width, height, bits, components) from a JPEG's frame header, walking its markers as ocr._jpeg does; ValueError
    when it isn't a JPEG, has no frame header before its picture, or its frame is other than baseline or progressive
    (FRAMES: a lossless, hierarchical or arithmetic-coded one isn't read by every PDF reader)."""
    if data[:3] != b"\xff\xd8\xff":
        raise ValueError("not a JPEG")
    i, n = 2, len(data)
    while i + 1 < n:
        if data[i] != 0xFF:
            break
        m = data[i + 1]
        if m == 0xFF:   # fill byte
            i += 1
        elif m in (0x01, 0xD8) or 0xD0 <= m <= 0xD7:
            i += 2
        elif m in (0xD9, 0xDA):   # the picture's end or its data, before any frame header
            break
        elif i + 4 > n:
            break
        else:
            size = struct.unpack(">H", data[i + 2:i + 4])[0]
            if size < 2:
                break
            if 0xC0 <= m <= 0xCF and m not in (0xC4, 0xC8, 0xCC):   # a frame's start
                if size < 8 or i + 10 > n:
                    break
                if m not in FRAMES:
                    raise ValueError("a JPEG of a kind other than baseline or progressive")
                bits, h, w, comps = struct.unpack(">BHHB", data[i + 4:i + 10])
                return w, h, bits, comps
            i += 2 + size
    raise ValueError("a JPEG without a frame header")


def _points(px):
    """px pixels at DPI as PDF points, written exactly (px * 72 / 150 has at most two decimals)."""
    hundredths = px * 7200 // DPI
    return b"%d.%02d" % divmod(hundredths, 100) if hundredths % 100 else b"%d" % (hundredths // 100)


def check_page(jpeg, rotate=0):
    """ValueError, saying why, when a JPEG can't be a page of from_jpegs: no frame header, a frame other than baseline or
    progressive, other than 8 bits, other than 1 (grey) or 3 (colour) components, a side of 0 or longer than MAX_SIDE
    (the page would be over PDF 1.4's 14400 points), or a rotation other than 0, 90, 180 or 270."""
    w, h, bits, comps = _frame(jpeg)
    if bits != 8:
        raise ValueError("a JPEG of other than 8 bits")
    if comps not in _COLOURS:
        raise ValueError("a JPEG of other than 1 or 3 components")
    if not w or not h:
        raise ValueError("a JPEG without its size in its frame header")
    if w > MAX_SIDE or h > MAX_SIDE:
        raise ValueError(f"a JPEG more than {MAX_SIDE} pixels a side: its page would be over 14400 points")
    if type(rotate) is not int or rotate not in ROTATIONS:
        raise ValueError("a page turned other than 0, 90, 180 or 270 degrees")


def from_jpegs(pages):
    """One PDF of [(jpeg bytes, rotate)], a page each, in order: the JPEG an image (/DCTDecode) whose stream is its bytes
    unchanged, drawn over the whole page, which is its pixels at DPI; rotate (0, 90, 180 or 270) the page's /Rotate.
    No information dictionary and no dates, so the same pages give the same bytes. ValueError for an empty list, a JPEG
    that can't be a page (check_page), before anything is written."""
    if not pages:
        raise ValueError("no pages")
    for jpeg, rotate in pages:
        check_page(jpeg, rotate)
    objs = []   # object n is objs[n - 1]

    def add(body):
        objs.append(body)
        return len(objs)

    catalog = add(None)
    parent = add(None)
    kids = []
    for jpeg, rotate in pages:
        w, h, _, comps = _frame(jpeg)
        W, H = _points(w), _points(h)
        draw = b"q " + W + b" 0 0 " + H + b" 0 0 cm /Im0 Do Q"
        content = add(b"<< /Length %d >>\nstream\n" % len(draw) + draw + b"\nendstream")
        image = add(b"<< /Type /XObject /Subtype /Image /Width %d /Height %d /ColorSpace %s /BitsPerComponent 8 "
                    b"/Filter /DCTDecode /Length %d >>\nstream\n" % (w, h, _COLOURS[comps], len(jpeg)) + jpeg + b"\nendstream")
        kids.append(add(b"<< /Type /Page /Parent %d 0 R /MediaBox [0 0 %s %s] /Rotate %d /Contents %d 0 R "
                        b"/Resources << /XObject << /Im0 %d 0 R >> >> >>" % (parent, W, H, rotate, content, image)))
    objs[catalog - 1] = b"<< /Type /Catalog /Pages %d 0 R >>" % parent
    objs[parent - 1] = b"<< /Type /Pages /Kids [" + b" ".join(b"%d 0 R" % k for k in kids) + b"] /Count %d >>" % len(kids)

    out, offsets = bytearray(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n"), []
    for n, body in enumerate(objs, start=1):
        offsets.append(len(out))
        out += b"%d 0 obj\n" % n + body + b"\nendobj\n"
    xref = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objs) + 1)
    out += b"".join(b"%010d 00000 n \n" % o for o in offsets)
    out += b"trailer\n<< /Size %d /Root %d 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(objs) + 1, catalog, xref)
    return bytes(out)
