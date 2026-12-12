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
import unicodedata

MAX_WORDS = 20_000    # more words than a page of lab results has: the page is not read (None)
WORD_CHARS = 200      # a word's text is cut to this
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
    """Words as lines, top to bottom: [{"text", "box": [x, y, w, h], "conf"}]; [] for no words."""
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
        text = " " * round((pos[id(first)][0] - page_x0) / cw) + first["text"]
        for a, b in zip(row, row[1:]):
            gap = pos[id(b)][0] - (pos[id(a)][0] + a["width"])
            text += " " * max(1, round(gap / cw)) + b["text"]
        x0 = min(w["left"] for w in row)
        y0 = min(w["top"] for w in row)
        x1 = max(w["left"] + w["width"] for w in row)
        y1 = max(w["top"] + w["height"] for w in row)
        out.append({"text": text, "box": [x0, y0, x1 - x0, y1 - y0], "conf": min(w["conf"] for w in row)})
    return out
