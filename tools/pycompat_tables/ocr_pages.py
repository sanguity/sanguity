"""ocr_pages: what 0.4.2 makes of a picture before Tesseract reads it, and of what Tesseract answers. Each line is a kind,
bytes in hex and what is said of them as JSON:

  picture  a picture's bytes: "sizes" (ocr.dimensions), "one" (ocr.read_picture: "read", or why not) and "document"
           (ocr.read: why not, or its page count, what capped it and the page each run was asked for)
  words    Tesseract's answer, as bytes: each word's text, left, top, width, height and conf (ocr_lines.words)

Nothing is recognised: what runs Tesseract is stood in for. Every picture is made up here."""
import os, random, struct, sys, tempfile
from unittest import mock

from pycompat_tables import ocr_lines, pictures
from pycompat_tables._labs import ROOT, line

CRATE = "server"
UNICODE = "15.0.0"   # words() drops a character by its category
DRAWN = 60


def server():
    if ROOT not in sys.path:
        sys.path.insert(0, ROOT)
    from server import ocr, ocr_lines as module
    return ocr, module


# ------------------------------------------------------------------ pictures

def made():
    """Pictures at each rule's edge"""
    page = pictures.sized(520, 60)
    tiff, sized = pictures.tiff, pictures.sized
    found = [b"", b"made up", pictures.jpeg(), pictures.jpeg(width=9000, height=9000), pictures.png(), pictures.webp(pictures.VP8),
             pictures.webp(pictures.VP8L), pictures.webp(pictures.vp8x(0, 1 << 24, 1)), pictures.gif((3, 2)),
             pictures.gif((3, 2), (40000, 40000)), pictures.gif((65535, 65535)), pictures.bmp(3, -2), pictures.bmp(-2 ** 31, 1),
             b"P4\n520 60\n", b"P5 #x\r5 5 \n30000 30000\n", b"P6 1 1"]
    # the most pixels, and one row past it
    for w, h in ((10000, 6000), (10000, 6001), (60_000_000, 1), (60_000_001, 1), (0, 5), (2 ** 32 - 1, 2 ** 32 - 1)):
        found += [b"\x89PNG\r\n\x1a\n" + pictures.chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 0, 0, 0, 0)),
                  tiff(sized(w, h, 4)), tiff(page, sized(w, h, 4), end=">")]
    # as many pages as are read, one more, and far more; one too large among those read, and after them
    found += [tiff(*[page] * n) for n in (2, 19, 20, 21, 30)]
    large = sized(9000, 9000)
    found += [tiff(*[page] * n, large) for n in (1, 19, 20, 21)]
    found += [tiff(page, page, loop=True), tiff(page, [(256, 3, 5)]), tiff(page, sized(3, 2, 5)), tiff([]),
              tiff([(300, 3, 1)] * 998 + page), tiff([(300, 3, 1)] * 999 + page),
              # its first page is past its end, or at the last of its bytes
              b"II*\0" + struct.pack("<I", 2 ** 32 - 1), b"II*\0" + struct.pack("<I", 9) + b"\0\0"]
    # a length of nothing, one past the end, and bytes that only fill
    found += [b"\xff\xd8\xff\xe0\0\0" + b"\xff\xe0\0\0" * 9, b"\xff\xd8\xff\xe0\xff\xff" + b"\0" * 20, b"\xff\xd8" + b"\xff" * 40,
              b"\xff\xd8" + b"\xff\xd0" * 20, b"\xff\xd8\xff\xc0\0\x0b\x08\0\x02\0\x03", b"\xff\xd8\xff\xc0\0\x0b\x08\0\x02\0\x03\x01"]
    return found


def drawn(rng, n):
    """n pictures: each one of a kind cut short, with bytes changed, or with a part twice"""
    bases = [p for p in made() + pictures.pictures() if 0 < len(p) < 2000]
    for _ in range(n):
        raw = bytearray(rng.choice(bases))
        for _ in range(rng.randrange(0, 4)):
            how, at = rng.randrange(4), rng.randrange(len(raw))
            if how == 0 and at:
                del raw[at:]
            elif how == 1:
                raw[at] = rng.choice((0, 1, 0x7F, 0x80, 0xFF, rng.randrange(256)))
            elif how == 2:
                raw[at:at] = raw[at:at + rng.randrange(1, 20)]
            else:
                head = rng.randrange(min(40, len(raw)))
                raw[head] = rng.randrange(256)
        yield bytes(raw)


def about(ocr, data, path):
    asked = []

    def tesseract(image, folder, codes, deadline, dpi=None, page=None, tsv=False):
        assert image == data
        asked.append(page)
        return "a made-up letter"

    with mock.patch.object(ocr, "_tesseract", tesseract), mock.patch.object(ocr, "available", lambda: True), \
            mock.patch.object(ocr, "in_use", lambda: ["eng"]):
        one = ocr.read_picture(data)
        asked.clear()
        with open(path, "wb") as f:
            f.write(data)
        whole = ocr.read(path, "tif")
    return {"sizes": ocr.dimensions(data), "one": one.get("why", "read"),
            "document": whole["why"] if whole["state"] == "failed" else [whole["pages"], whole["capped"], asked]}


def picture_lines(all_of_them):
    ocr, _ = server()
    with tempfile.TemporaryDirectory() as folder:
        for data in dict.fromkeys(all_of_them):
            yield line("picture", data.hex(), about(ocr, data, os.path.join(folder, "made-up")))


# ------------------------------------------------------------------ what Tesseract answers

def answers(module):
    row = ocr_lines.row
    found = [text.encode() for text in ocr_lines.texts(module)]
    found += [row("a", conf=v).encode() for v in ("49.5", "50.5", "99.50001", "1e2", "1e-400", "+5", "5.", ".5", "0x5", "infinity", "1 2")]
    whole = row("zwölf").encode()
    found += [whole + b"\n" + row("b").encode() + b"\n", whole[:-3], whole + b"\xc3", b"\xff" + whole, whole.replace(b"\xc3", b"\xe2\x82"),
              row("a").encode() + b"\xf0\x9f\x98b\xed\xa0\x80c", row("a", left="1\u0663").encode(), row("a", left="\u0661" * 6).encode(),
              row("a", left="\u0661" * 7).encode(), row("a", level="\u0665").encode(), row("a\x0bb\x0cc\x85d\x1ce").encode(),
              b"\n\n" + whole + b"\n\n", row("a").replace("\t", " ").encode(), b"5" + b"\t" * 11, b"5" + b"\t1" * 11]
    return found


def drawn_answers(rng, n):
    """n answers of a few rows, cells swapped for what a cell may not be"""
    odd = ["", "0", "-1", "5", "1000000", "999999", "\u0663", "\u00b2", "nan", "1e1", "100.5", "a\u200b", "\x00", "\u2028", " 7", "1_0", "0.5"]
    words = ["Glucose", "95", "mg/dL", "\u00b5", "x" * 250, "\U0001f600", "\u200b", "e\u0301", "\ue000"]
    for _ in range(n):
        rows = []
        for _ in range(rng.randrange(1, 4)):
            cells = ocr_lines.row(rng.choice(words), rng.randrange(3000), rng.randrange(3000), rng.randrange(1, 300),
                                  rng.randrange(1, 60), rng.choice((rng.randrange(101), rng.randrange(200) / 2, rng.uniform(-1, 101)))).split("\t")
            if rng.random() < 0.5:
                cells[rng.choice((0, 6, 7, 8, 9, 10, 11, rng.randrange(12)))] = rng.choice(odd)
            if rng.random() < 0.1:
                cells.insert(rng.randrange(12), rng.choice(odd))
            rows.append("\t".join(cells))
        raw = bytearray("\n".join(rows).encode())
        if rng.random() < 0.3:
            raw[rng.randrange(len(raw))] = rng.randrange(256)
        yield bytes(raw)


def word_lines(all_of_them):
    _, module = server()
    for data in all_of_them:
        got = module.words(data.decode("utf-8", "replace"))
        yield line("words", data.hex(), [[w[k] for k in ("text", "left", "top", "width", "height", "conf")] for w in got])


def lines():
    rng = random.Random(1129)
    yield from picture_lines(made() + list(drawn(rng, DRAWN)))
    yield from word_lines(answers(server()[1]) + list(drawn_answers(rng, DRAWN)))
