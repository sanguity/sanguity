"""ocr_lines: a function's name, what it is given and what 0.4.2's server/ocr_lines.py gives, each as JSON: words() of
made-up text as Tesseract writes it (TSV), and lines() of the words it keeps and of made-up pages of words."""
import json, random, sys

from pycompat_tables._labs import ROOT, line

CRATE = "records"
UNICODE = "15.0.0"   # words() drops a character by its category
PAGES = 60


def server():
    if ROOT not in sys.path:
        sys.path.insert(0, ROOT)
    from server import ocr_lines
    return ocr_lines


def row(text, left=10, top=20, width=30, height=12, conf="96.5", level="5"):
    """A row of Tesseract's TSV: level, page, block, paragraph, line, word, left, top, width, height, conf, text."""
    return "\t".join((level, "1", "1", "1", "1", "1", str(left), str(top), str(width), str(height), str(conf), text))


def texts(module):
    """The TSVs words() is asked about: each rule of the shape of a row and of a word's text."""
    header = "level\tpage_num\tblock_num\tpar_num\tline_num\tword_num\tleft\ttop\twidth\theight\tconf\ttext"
    found = ["", "\n", header, header + "\n" + row("Glucose") + "\n" + row("95", left=120), row("a") + "\r",
             row("a\rb"), row("a\u2028b"), row("a\u200bb\ufeffc\x00d\x1be"), row("a b\xa0c\u3000d"), row(" \u200b"),
             row("\U0001f600\u00b5\u00b0\u2264\ue000\ud7ff\u0378"), row("e\u0301 fi \ufb01 \u0663\uff15"),
             row("x" * (module.WORD_CHARS - 1)), row("x" * module.WORD_CHARS), row("x" * (module.WORD_CHARS + 1)),
             row("\u200b" * 5 + "y" * module.WORD_CHARS), row("short")[:-6], row("a") + "\textra", row("")]
    found += [row("a", level=v) for v in ("4", "05", " 5", "")]
    for at in ("left", "top", "width", "height"):
        found += [row("a", **{at: v}) for v in ("0", "1", "007", "999999", "1000000", "-1", "+1", "1.0", " 1", "",
                                                  "\u0663", "1_0")]
    found += [row("a", conf=v) for v in ("0", "-0", "100", "100.0001", "-1", "-0.5", "0.5", "1.5", "2.5", "99.5",
                                          "nan", "inf", "-inf", "1e1", "1_0", " 7 ", "7,5", "", "x", "\u0663")]
    return found


def pages():
    """Pages of words for lines(): by hand at each rule's edge, then seeded ones, some a little turned."""
    def word(text, left, top, width=None, height=20, conf=90):
        return {"text": text, "left": left, "top": top, "width": width or 10 * len(text), "height": height,
                "conf": conf}
    found = [[], [word("a", 0, 0)], [word("a", 500, 40), word("b", 5, 41)],
             [word("a", 0, 0), word("b", 10, 10)], [word("a", 0, 0), word("b", 10, 11)],
             [word("a", 0, 0), word("b", 100000, 0)], [word("a", 0, 0), word("b", 2000, 0), word("c", 0, 100)],
             [word("c", 0, 100), word("d", 3000, 100), word("a", 2500, 0)],
             [word("ab", 0, 0), word("cd", 5, 0), word("ef", 25, 0)], [word("a", 7, 0), word("b", 7, 0)],
             [word("a", 0, 0, height=1, width=1), word("b", 1, 0, height=1, width=1)],
             [word("ab", 0, 0, width=5), word("cde", 12, 0, width=8)]]
    # each side of the slope a page is straightened at
    found += [[word("a", 0, 100), word("b", 1000, 100 + rise), word("c", 0, 200), word("d", 1000, 200 + rise)]
              for rise in (-51, -50, -30, 30, 49, 50, 51, 90)]
    rng = random.Random(1672)
    names = ["Glucose", "95", "mg/dL", "65-99", "H", "LDL", "Chol", "Calc", "<0.01", "TSH", "Ferritin", "ng/mL"]
    for _ in range(PAGES):
        slope = rng.choice([0, 0, 0.01, -0.02, 0.049, 0.2])
        page, y = [], rng.randrange(0, 200)
        for _ in range(rng.randrange(1, 8)):
            x = rng.randrange(0, 120)
            for _ in range(rng.randrange(1, 7)):
                text = rng.choice(names)
                width = len(text) * rng.randrange(8, 14)
                page.append(word(text, x, max(0, y + round(x * slope) + rng.randrange(-4, 5)), width,
                                 rng.randrange(14, 27), rng.randrange(0, 101)))
                x += width + rng.choice([2, 6, 12, 40, 150, 400])
            y += rng.choice([8, 18, 30, 44])
        rng.shuffle(page)
        found.append(page)
    return found


def lines():
    module = server()
    out, kept = [], []
    for tsv in texts(module):
        words = module.words(tsv)
        out.append(line("words", tsv, words))
        if words:
            kept.append(words)
    for page in kept[:4] + pages():
        out.append(line("lines", page, module.lines(page)))
    return out
