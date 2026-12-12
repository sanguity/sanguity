"""Lines with their places on the page, from the words Tesseract read (#1672; the scanned lab reports' design, "Lines
from words").

`words(tsv)` parses Tesseract's TSV output, hardened: only whole-word rows of the exact shape, text cleaned of control,
format and space characters. `lines(words)` straightens a page that was scanned or photographed a little turned, groups
the words into rows, and writes each row as text with one space per character of gap, so the PDF lab layouts, which
split a row at two or more spaces, read a scanned page as they read a text PDF's layout text.

Pure: it stores nothing, logs nothing and never changes a character Tesseract read. `server/ocr.py`'s `layout()` is its
caller.
"""
import math
import re
import statistics
import struct
import unicodedata
import zlib

MAX_WORDS = 20_000    # more words than a page of lab results has: the page is not read (None)
WORD_CHARS = 200      # a word's text is cut to this
PICTURE_BYTES = 25 * 1024 * 1024   # a kept page picture is at most this; over it, none
MAX_SPACES = 200      # a gap or an indent is at most this many spaces: the places are anyone's, the text can't be a gigabyte
SLOPE_MAX = 0.05      # about 3 degrees: a page turned more than this is taken as it is

_NUM = re.compile(r"\d{1,6}")


def words(tsv):
    """Tesseract's TSV as words: [{"text", "left", "top", "width", "height", "conf"}], or None over MAX_WORDS."""
    out = []
    for row in tsv.split("\n"):   # never splitlines(): it would break a row at a word's U+2028 or a carriage return
        f = row.split("\t")
        if len(f) != 12 or f[0] != "5":
            continue
        left, top, width, height = f[6:10]
        if not (_NUM.fullmatch(left) and _NUM.fullmatch(top) and _NUM.fullmatch(width) and _NUM.fullmatch(height)):
            continue
        width, height = int(width), int(height)
        if width < 1 or height < 1:
            continue
        try:
            conf = float(f[10])
        except ValueError:
            continue
        if not math.isfinite(conf) or not 0 <= conf <= 100:
            continue
        text = "".join(c for c in f[11] if unicodedata.category(c)[0] not in "CZ")[:WORD_CHARS]
        if not text:
            continue
        if len(out) >= MAX_WORDS:
            return None
        out.append({"text": text, "left": int(left), "top": int(top), "width": width, "height": height,
                    "conf": round(conf)})
    return out


def _rows(items, key, h):
    """Items sorted by key, a new row where the gap to the previous one is over half the median height."""
    rows, last = [], None
    for it in sorted(items, key=key):
        k = key(it)
        if last is None or k - last > h / 2:
            rows.append([])
        rows[-1].append(it)
        last = k
    return rows


def lines(words):
    """Words as lines, top to bottom: [{"text", "box": [x, y, w, h], "conf", "words": [{"at": [start, end], "conf",
    "box": [x, y, w, h]}]}]; [] for no words. text[start:end] is each word's text, in the order written."""
    if not words:
        return []
    h = max(1, statistics.median(w["height"] for w in words))
    cw = max(1, statistics.median(w["width"] / len(w["text"]) for w in words))
    cy = lambda w: w["top"] + w["height"] / 2
    slopes = []
    for row in _rows(words, cy, h):
        row.sort(key=lambda w: w["left"])
        for a, b in zip(row, row[1:]):
            if b["left"] > a["left"]:
                slopes.append((cy(b) - cy(a)) / (b["left"] - a["left"]))
    s = statistics.median(slopes) if slopes else 0.0
    if abs(s) > SLOPE_MAX:
        s = 0.0
    pos = {id(w): (w["left"] + cy(w) * s, cy(w) - w["left"] * s) for w in words}
    page_x0 = min(p[0] for p in pos.values())
    out = []
    for row in _rows(words, lambda w: pos[id(w)][1], h):
        row.sort(key=lambda w: pos[id(w)][0])
        first = row[0]
        text = " " * min(MAX_SPACES, round((pos[id(first)][0] - page_x0) / cw))
        spans = [[len(text), len(text) + len(first["text"])]]
        text += first["text"]
        for a, b in zip(row, row[1:]):
            gap = pos[id(b)][0] - (pos[id(a)][0] + a["width"])
            text += " " * min(MAX_SPACES, max(1, round(gap / cw)))
            spans.append([len(text), len(text) + len(b["text"])])
            text += b["text"]
        x0 = min(w["left"] for w in row)
        y0 = min(w["top"] for w in row)
        x1 = max(w["left"] + w["width"] for w in row)
        y1 = max(w["top"] + w["height"] for w in row)
        out.append({"text": text, "box": [x0, y0, x1 - x0, y1 - y0], "conf": min(w["conf"] for w in row),
                    "words": [{"at": at, "conf": w["conf"], "box": [w["left"], w["top"], w["width"], w["height"]]}
                              for at, w in zip(spans, row)]})
    return out


_PNM = re.compile(rb"P([456])\n(\d{1,9}) (\d{1,9})\n")
_INVERT = bytes(255 - i for i in range(256))
_PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"


def _chunk(kind, body):
    return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body))


def png(pnm):
    """A PNG for the PNM page `ocr._PDF_READER` writes (P4 bits, P5 grey, P6 RGB; exactly those headers), or None when the
    header is anything else or the bytes after it are fewer than the size says. The size is checked against what is
    there before anything is allocated; rows are compressed in blocks of about 64 KB, so a large page is never held twice."""
    if not isinstance(pnm, (bytes, bytearray, memoryview)):
        return None
    pnm = bytes(pnm)    # (the whole PNG is built here, before picture()'s cap applies; the input is the bound)
    m = _PNM.match(pnm[:40])
    if not m:
        return None
    kind, w, h = m.group(1), int(m.group(2)), int(m.group(3))
    start = m.end()
    if w < 1 or h < 1:
        return None
    if kind != b"4":
        if pnm[start:start + 4] != b"255\n":
            return None
        start += 4
    depth, ctype, per = (1, 0, 0) if kind == b"4" else (8, 0, 1) if kind == b"5" else (8, 2, 3)
    stride = (w + 7) // 8 if kind == b"4" else w * per
    if len(pnm) - start < stride * h:
        return None
    comp = zlib.compressobj(6)
    parts = []
    step = max(1, 65536 // (stride + 1))     # rows per block: about 64 KB of input to each compress call
    for r0 in range(0, h, step):
        n = min(step, h - r0)
        raw = pnm[start + r0 * stride:start + (r0 + n) * stride]
        if kind == b"4":
            raw = raw.translate(_INVERT)    # PBM's 1 is black, PNG's 0
        if stride < 256:    # narrow rows: place each column with one strided copy, no object per row
            block = bytearray(n * (stride + 1))
            for c in range(stride):
                block[c + 1::stride + 1] = raw[c::stride]
        else:               # wide rows: a few per block, so one object each is cheap
            block = b"".join([b"\0" + raw[i * stride:(i + 1) * stride] for i in range(n)])
        parts.append(comp.compress(block))
    parts.append(comp.flush())
    return (_PNG_SIGNATURE + _chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, depth, ctype, 0, 0, 0))
            + _chunk(b"IDAT", b"".join(parts)) + _chunk(b"IEND", b""))


def picture(kind, data):
    """`("image/png" | "image/jpeg", bytes)` for a page picture that is kept, else None. Decided by the bytes' own
    signature (not the name or kind), so a mislabelled file is never served as an image. A PNM page goes through `png`;
    a TIFF, GIF, WebP, BMP, fax page or anything over PICTURE_BYTES is not kept."""
    if not isinstance(data, (bytes, bytearray, memoryview)):
        return None
    data = bytes(data)
    if data.startswith(_PNG_SIGNATURE):
        out = ("image/png", data)
    elif data.startswith(b"\xff\xd8"):
        out = ("image/jpeg", data)
    elif kind in ("pbm", "pgm", "ppm") and data[:1] == b"P":
        made = png(data)
        out = ("image/png", made) if made else None
    else:
        out = None
    return out if out and len(out[1]) <= PICTURE_BYTES else None
