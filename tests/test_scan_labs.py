#!/usr/bin/env python3
"""Reading lab results from a scanned lab report (#1672; server/ocr_lines.py, server/ocr.py): Tesseract's words with
their places made lines whose column gaps the PDF lab layouts split on; a turned page straightened; crafted TSV
dropped or capped; PNM pages as PNG; the caps. Tesseract is stood in for by tests/fake_tesseract.py. Fictional data
only.

  python3 tests/test_scan_labs.py
  python3 tests/test_scan_labs.py Lines.test_the_quest_table_read_exactly
"""
import json, math, os, re, secrets, struct, sys, tempfile, threading, time, unittest, zlib
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TMP = tempfile.mkdtemp(prefix="sanguity-scan-labs-test-")
FAKE_DATA = os.path.join(TMP, "tessdata")
CONTROL = os.path.join(TMP, "fake.json")
os.environ.pop("SANGUITY_SAVED_SETTINGS", None)
os.environ.update(SANGUITY_DATA=TMP, SANGUITY_RECORDS=os.path.join(TMP, "records"), SANGUITY_BUILD=os.path.join(TMP, "no-build"),
                  SANGUITY_WATCH_FILE=os.path.join(TMP, "watch", "daily.json"), SANGUITY_LEGACY_WWW=os.path.join(TMP, "www"),
                  SANGUITY_BACKUPS=os.path.join(TMP, "backups"), PASSWORD_MIN_LENGTH="12",
                  SANGUITY_KEY_FILE=os.path.join(TMP, "keys", "data_key"),
                  SANGUITY_TESSERACT=os.path.join(TMP, "bin", "tesseract"), SANGUITY_TESSDATA=FAKE_DATA)
for d in ("records", "keys", "bin", "tessdata", "backups"):
    os.makedirs(os.path.join(TMP, d))
sys.path.insert(0, ROOT)
with open(os.path.join(TMP, "bin", "tesseract"), "w") as f:   # the stand-in, as a program on its own
    f.write(f'#!/bin/sh\nexec "{sys.executable}" -I "{os.path.join(ROOT, "tests", "fake_tesseract.py")}" "{CONTROL}" "$@"\n')
os.chmod(os.path.join(TMP, "bin", "tesseract"), 0o755)
with open(os.path.join(FAKE_DATA, "eng.traineddata"), "wb") as f:
    f.write(struct.pack("<i", 1) + b"\0" * 60)   # the stand-in wants a small count first

sys.path.insert(0, os.path.join(ROOT, "tests", "fixtures", "importers", "pdf-labs"))
import generate   # noqa: E402
from server import accounts, atrest, config, crypto, db as dbm, diagnostic, history, jobs, main, ocr, ocr_lines, profiles as prof, uploads   # noqa: E402
from server import importers as reg   # noqa: E402
try:
    from fastapi.testclient import TestClient   # noqa: E402
except (ImportError, RuntimeError):   # the image has no httpx: its Docker step runs RealTesseract alone
    TestClient = None
H = {"X-Sanguity": "1"}
from server.importers import pdf_labs, scan_labs, scan_read   # noqa: E402
from server.importers.pdf_layouts import quest   # noqa: E402

S, CW = 200 / 72, 5.0   # pixels a point at 200 dpi; one character's width, in points
HEAD = "level\tpage_num\tblock_num\tpar_num\tline_num\tword_num\tleft\ttop\twidth\theight\tconf\ttext"
QUEST_PDF = os.path.join(ROOT, "tests", "fixtures", "importers", "pdf-labs", "quest", "quest-report.pdf")
QUEST_PAGES = pdf_labs._pages("quest-report.pdf", QUEST_PDF)
TRUTH = pdf_labs._read_report("quest-report.pdf", pdf_labs._pages("quest-report.pdf", QUEST_PDF), quest)
PAGE1 = {r[0] for r in generate.QUEST_ROWS[:generate.QUEST_ROWS.index("PAGE")] if r[1] is not None}


def report(got=TRUTH):   # one report as pdf_labs.parse hands it to _build
    return [{"rel": "quest-report.pdf", "layout": quest, "results": got[0], "meta": got[1], "digest": "0" * 16}]


class Refactor(unittest.TestCase):
    def test_each_result_says_where_it_was_read(self):
        at = []
        self.assertEqual(pdf_labs._read_report("quest-report.pdf", QUEST_PAGES, quest, at=at), TRUTH)
        self.assertEqual(len(at), len(TRUTH[0]))
        for (p, n), r in zip(at, TRUTH[0]):
            self.assertTrue(pdf_labs._lines(QUEST_PAGES[p - 1])[n - 1].strip().startswith(r["name"]), (p, n, r["name"]))

    def test_without_the_document_the_same_keys_and_labs(self):
        whole = pdf_labs._build(report(), [])
        part = pdf_labs._build(report(), [], document=False, scan={"doc": "D0c-1672"})
        self.assertEqual([e for e in part["events"] if e["k"] == "document"], [])
        self.assertEqual(sorted(e["key"] for e in part["events"]),
                         sorted(e["key"] for e in whole["events"] if e["k"] != "document"))
        self.assertEqual(part["labs"], whole["labs"])
        self.assertTrue(part["details"] and all(d.get("scan") == {"doc": "D0c-1672"} for d in part["details"].values()))
        self.assertFalse(any("scan" in d for d in whole["details"].values()))

    def test_where_to_check_is_said(self):
        problems = {"unmatched": [(1, 3, "GLUC0SE  8B  AMD")], "undated": 0, "bad_pages": []}
        self.assertTrue(pdf_labs._report_warnings("quest-report.pdf", quest, problems)[0].endswith("Check them in the PDF."))
        self.assertTrue(pdf_labs._report_warnings("The report", quest, problems, where="the document")[0]
                        .endswith("Check them in the document."))


def placed(page, turn=0.0):
    """One of generate.quest()'s pages as Tesseract's TSV would place its words at 200 dpi: every character CW points
    wide, a cell's words where its text puts them, a box 0.7 of the type size tall above the baseline; turned by
    `turn` degrees about the page's middle."""
    out, (mx, my), a = [], (306 * S, 396 * S), math.radians(turn)
    for x, y, text, size, _bold in page:
        at = 0
        for w in text.split(" "):
            if w:
                left, top = (x + at * CW) * S, (792 - y - size * 0.7) * S
                width, height = len(w) * CW * S, size * 0.7 * S
                cx, cy = left + width / 2 - mx, top + height / 2 - my
                cx, cy = cx * math.cos(a) - cy * math.sin(a), cx * math.sin(a) + cy * math.cos(a)
                out.append({"text": w, "left": round(cx + mx - width / 2), "top": round(cy + my - height / 2),
                            "width": round(width), "height": round(height), "conf": 95})
            at += len(w) + 1
    return out


def scanned(change=None, page=0):
    """generate.quest()'s page as recognised words (placed), changed by `change(words)`, then read by scan_read as a
    recognised page."""
    ws = placed(generate.quest()[page])
    if change:
        change(ws)
    ls = ocr_lines.lines(ws)
    return scan_read.read([[l["text"] for l in ls]], ["ocr"], [[[[*w["at"], w["conf"]] for w in l["words"]] for l in ls]], quest)


def word(ws, text, row):   # the word `text` on the line of TRUTH row `row`'s name
    y = next(w["top"] for w in ws if w["text"] == row.split()[0])
    return next(w for w in ws if w["text"] == text and abs(w["top"] - y) < 10)


def codes(got, name):
    return [c["code"] for r in got["rows"] if r["name"] == name for c in r["checks"]]


def glue_hemoglobin(ws):   # HEMOGLOBIN's "11.4 L" recognised as one word "1.4L": a missed digit and a glued flag
    v, f = word(ws, "11.4", "HEMOGLOBIN"), word(ws, "L", "HEMOGLOBIN")
    v.update(text="1.4L", width=f["left"] + f["width"] - v["left"])
    ws.remove(f)


def tsv(words):
    return "\n".join([HEAD] + [f"5\t1\t1\t1\t1\t{i}\t{w['left']}\t{w['top']}\t{w['width']}\t{w['height']}\t{w['conf']}\t{w['text']}"
                               for i, w in enumerate(words, 1)]) + "\n"


def results(pages_lines):   # each page's line texts, read by the Quest layout as pdf_labs reads a PDF's pages
    return pdf_labs._read_report("scan", ["\n".join(t) for t in pages_lines], quest)


class Lines(unittest.TestCase):
    def read(self, turn=0.0, change=None):
        pages = [placed(p, turn) for p in generate.quest()]
        if change:
            change(pages)
        return results([[l["text"] for l in ocr_lines.lines(ws)] for ws in pages])

    def test_the_quest_table_read_exactly(self):
        got, meta, problems = self.read()
        self.assertEqual((got, meta), TRUTH[:2])
        self.assertEqual((problems["unmatched"], len(got)), ([], 27))

    def test_a_turned_page_still_reads_exactly(self):
        for turn in (1.0, -1.0, 1.5, -1.5, 2.0, -2.0, 2.5, -2.5):
            self.assertEqual(self.read(turn)[0], TRUTH[0], turn)

    def test_a_page_turned_too_far_reads_nothing_wrong(self):
        for turn in (4.0, -4.0, 10.0):
            self.assertEqual([r for r in self.read(turn)[0] if r not in TRUTH[0]], [], turn)

    def test_a_page_turned_3_5_degrees_may_lose_a_panel_but_no_name_value_or_unit(self):
        key = lambda r: (r["name"], r["value"], r["unit"])
        for turn in (3.5, -3.5):
            got = self.read(turn)[0]
            if turn > 0:
                self.assertGreater(len(got), 0, turn)   # it reads its 20 results at +3.5; at -3.5 the slope is just past the limit
            self.assertLessEqual(len(got), 27, turn)
            self.assertEqual([r for r in got if key(r) not in {key(t) for t in TRUTH[0]}], [], turn)

    def test_a_speck_or_a_flag_set_apart_leaves_its_row_unread(self):
        def speck(pages):   # a mark after GLUCOSE's lab code
            g = next(w for w in pages[0] if w["text"] == "GLUCOSE")
            pages[0].append({**g, "text": ".", "left": round(600 * S), "width": 4})
        def apart(pages):   # CREATININE's "H" two characters from "1.32"
            for w in pages[0]:
                if w["text"] == "H":
                    w["left"] += round(CW * S)
        for change, name in ((speck, "GLUCOSE"), (apart, "CREATININE")):
            got, _, problems = self.read(change=change)
            self.assertEqual(got, [r for r in TRUTH[0] if r["name"] != name], name)
            self.assertEqual(len(problems["unmatched"]), 1, name)

    def test_a_gap_of_exactly_half_the_height_stays_one_row(self):   # the split is a strict ">"
        w = lambda text, left, top: {"text": text, "left": left, "top": top, "width": 10, "height": 20, "conf": 90}
        self.assertEqual(len(ocr_lines.lines([w("A", 0, 100), w("B", 20, 110)])), 1)
        self.assertEqual(len(ocr_lines.lines([w("A", 0, 100), w("B", 20, 111)])), 2)

    def test_gaps_and_indents_in_characters(self):
        w = lambda text, col, top: {"text": text, "left": col * 10, "top": top, "width": len(text) * 10, "height": 20, "conf": 90}
        got = ocr_lines.lines([w("D", 10, 100), w("AB", 4, 100), w("X", 6, 140), w("C", 7, 100), w("E", 13, 100)])
        self.assertEqual([l["text"] for l in got], ["AB C  D  E", "  X"])

    def test_a_lines_box_and_its_least_sure_word(self):
        ws = [{"text": "GLUCOSE", "left": 100, "top": 50, "width": 70, "height": 20, "conf": 96},
              {"text": "88", "left": 300, "top": 53, "width": 20, "height": 18, "conf": 61}]
        self.assertEqual(ocr_lines.lines(ws), [{"text": "GLUCOSE" + " " * 13 + "88", "box": [100, 50, 220, 21], "conf": 61,
                                               "words": [{"at": [0, 7], "conf": 96, "box": [100, 50, 70, 20]},
                                                         {"at": [20, 22], "conf": 61, "box": [300, 53, 20, 18]}]}])
        self.assertEqual(ocr_lines.lines([]), [])

    def test_each_words_span_is_its_text(self):
        for p in generate.quest():
            for l in ocr_lines.lines(placed(p, 1.5)):
                self.assertEqual(" ".join(l["text"][a:b] for a, b in (w["at"] for w in l["words"])), " ".join(l["text"].split()))

    def test_lines_are_what_the_layouts_number(self):   # slice 2 finds a result's box by its (page, line)
        for p in generate.quest():
            got = [l["text"] for l in ocr_lines.lines(placed(p))]
            self.assertEqual(pdf_labs._lines("\n".join(got)), got)

    def test_crafted_places_cannot_make_a_gigabyte_of_spaces(self):
        ws = [{"text": "A", "left": left, "top": 30 * i, "width": 1, "height": 20, "conf": 90}
              for i in range(1000) for left in (0, 999_998)]
        t = time.perf_counter()
        got = ocr_lines.lines(ws)
        self.assertLess(time.perf_counter() - t, 2.0)
        self.assertEqual(len(got), 1000)
        self.assertLess(max(len(l["text"]) for l in got), 500)
        self.assertLess(sum(len(l["text"]) for l in got), 500_000)

    def test_twenty_thousand_words_quickly(self):
        ws = [{"text": "WORD", "left": 60 * (i % 40), "top": 30 * (i // 40), "width": 40, "height": 20, "conf": 90} for i in range(20_000)]
        t = time.perf_counter()
        self.assertEqual(len(ocr_lines.lines(ws)), 500)
        self.assertLess(time.perf_counter() - t, 2.0)


class Words(unittest.TestCase):
    def test_only_whole_word_rows_are_taken(self):
        rows = [HEAD, "1\t1\t0\t0\t0\t0\t0\t0\t1700\t2200\t-1\t", "4\t1\t1\t1\t1\t0\t100\t50\t300\t20\t-1\t",
                "5\t1\t1\t1\t1\t1\t100\t50\t70\t20\t96.4\tGLUCOSE", "5\t1\t1\t1\t1\t2\t300\t50\t20\t20\t91.2\t88",
                "5\t1\t1\t1\t1\t3\t330\t50\t20\t20\t-1\t ", "5\t1\t1\t1\t1\t4\t360\t50\t20\t20\t90\tA\tB",
                "5\t1\t1\t1\t1\t5\tx\t50\t20\t20\t90\tC", "5\t1\t1\t1\t1\t6\t400\t50\t0\t20\t90\tD",
                "5\t1\t1\t1\t1\t7\t400\t50\t20\t20\tnan\tE", "5\t1\t1\t1\t1\t8\t400\t50\t20\t20\t101\tF",
                "5\t1\t1\t1\t1\t9\t-4\t50\t20\t20\t90\tG", "5\t1\t1\t1\t1\t10\t1234567\t50\t20\t20\t90\tH"]
        self.assertEqual(ocr_lines.words("\n".join(rows)),
                         [{"text": "GLUCOSE", "left": 100, "top": 50, "width": 70, "height": 20, "conf": 96},
                          {"text": "88", "left": 300, "top": 50, "width": 20, "height": 20, "conf": 91}])

    def test_a_words_text_is_cleaned_and_cut(self):
        row = lambda t: f"5\t1\t1\t1\t1\t1\t10\t10\t20\t20\t90\t{t}"
        got = ocr_lines.words("\n".join([HEAD] + [row(t) for t in ("1.\x0732", "GLU COSE", "A B", "88\r", "x" * 500, "\x00​")]))
        self.assertEqual([w["text"] for w in got], ["1.32", "GLUCOSE", "AB", "88", "x" * 200])

    def test_more_than_twenty_thousand_words_is_none(self):
        row = lambda i: f"5\t1\t1\t1\t1\t{i}\t{i % 1000}\t{i // 1000 * 30}\t5\t20\t90\tw"
        self.assertEqual(len(ocr_lines.words("\n".join([HEAD] + [row(i) for i in range(20_000)]))), 20_000)
        self.assertIsNone(ocr_lines.words("\n".join([HEAD] + [row(i) for i in range(20_001)])))


def unpng(data, any_filter=False):
    """(width, height, bit depth, colour type, rows) of a PNG written with filter 0 on every row; every chunk's CRC checked.
    any_filter: an 8-bit PNG whose rows use any of the five filters (ImageMagick's, for the scanned fixture)."""
    assert data[:8] == b"\x89PNG\r\n\x1a\n"
    i, chunks = 8, {}
    while i < len(data):
        n, kind = struct.unpack(">I4s", data[i:i + 8])
        body = data[i + 8:i + 8 + n]
        assert struct.unpack(">I", data[i + 8 + n:i + 12 + n])[0] == zlib.crc32(kind + body), kind
        chunks[kind] = chunks.get(kind, b"") + body
        i += 12 + n
    w, h, depth, ctype = struct.unpack(">IIBB", chunks[b"IHDR"][:10])
    stride = (w * depth * (3 if ctype == 2 else 1) + 7) // 8
    raw = zlib.decompress(chunks[b"IDAT"])
    rows = [raw[r * (stride + 1):(r + 1) * (stride + 1)] for r in range(h)]
    assert b"IEND" in chunks and len(raw) == h * (stride + 1)
    if not any_filter:
        assert all(r[0] == 0 for r in rows)
        return w, h, depth, ctype, [r[1:] for r in rows]
    assert depth == 8
    bpp, out, prev = (3 if ctype == 2 else 1), [], bytes(stride)
    for row in rows:   # undoes each row's filter (PNG spec, Filtering)
        f, line = row[0], bytearray(row[1:])
        assert f <= 4, f
        for x in range(stride):
            a = line[x - bpp] if x >= bpp else 0
            b, c = prev[x], (prev[x - bpp] if x >= bpp else 0)
            if f == 1:
                line[x] = (line[x] + a) & 255
            elif f == 2:
                line[x] = (line[x] + b) & 255
            elif f == 3:
                line[x] = (line[x] + (a + b) // 2) & 255
            elif f == 4:
                p = a + b - c
                pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
                line[x] = (line[x] + (a if pa <= pb and pa <= pc else b if pb <= pc else c)) & 255
        prev = bytes(line)
        out.append(prev)
    return w, h, depth, ctype, out


class Pictures(unittest.TestCase):
    def test_a_pnm_page_made_a_png(self):
        self.assertEqual(unpng(ocr_lines.png(b"P5\n3 2\n255\n" + bytes([0, 128, 255, 10, 20, 30]))),
                         (3, 2, 8, 0, [bytes([0, 128, 255]), bytes([10, 20, 30])]))
        self.assertEqual(unpng(ocr_lines.png(b"P6\n1 2\n255\n" + bytes([1, 2, 3, 4, 5, 6])))[2:], (8, 2, [bytes([1, 2, 3]), bytes([4, 5, 6])]))
        self.assertEqual(unpng(ocr_lines.png(b"P4\n10 2\n" + bytes([0b10000000, 0b01000000, 0xFF, 0xC0])))[2:],
                         (1, 0, [bytes([0b01111111, 0b10111111]), bytes([0x00, 0x3F])]), "a PBM's 1 is black, a 1-bit PNG's 0")
        with open(os.path.join(ROOT, "tests", "fixtures", "ocr", "scan.pbm"), "rb") as f:
            pbm = f.read()
        _, size, bits = pbm.split(b"\n", 2)
        w, h = map(int, size.split())
        got = unpng(ocr_lines.png(pbm))
        self.assertEqual((got[0], got[1], b"".join(got[4])), (w, h, bits[:(w + 7) // 8 * h].translate(bytes(255 - i for i in range(256)))))

    def test_wide_rows_are_decoded_pixel_for_pixel(self):   # stride 256 and over: the rows' own branch
        for kind, w, h, per, ctype in ((b"P5", 300, 300, 1, 0), (b"P6", 200, 400, 3, 2)):   # the P6 spans several 64 KB blocks
            px = bytes((i * 7 + i // 251) % 256 for i in range(w * h * per))
            got = unpng(ocr_lines.png(kind + b"\n%d %d\n255\n" % (w, h) + px))
            self.assertEqual(got[:4], (w, h, 8, ctype), kind)
            self.assertEqual(b"".join(got[4]), px, kind)
            self.assertTrue(all(len(r) == w * per for r in got[4]), kind)

    def test_anything_else_is_none(self):
        for bad in (b"P5\n3 2\n255\n" + b"\0" * 5, b"P5\n3 2\n15\n" + b"\0" * 6, b"P2\n1 1\n255\n0", b"P6 1 1 255\n\0\0\0",
                    b"\x89PNG", b"", b"P5\n0 2\n255\n", b"P4\n# x\n1 1\n\0", b"P4\n99999999 1\n\0",
                    b"P6\n999999999 999999999\n255\n" + b"\0" * 9, b"P5\n" + b"9" * 5000 + b" 1\n255\n"):
            self.assertIsNone(ocr_lines.png(bad), bad[:20])

    def test_which_pages_keep_a_picture(self):
        jpg = b"\xff\xd8\xff\xe0" + b"\0" * 20
        with open(os.path.join(ROOT, "tests", "fixtures", "ocr", "scan.png"), "rb") as f:
            png = f.read()
        self.assertEqual([ocr_lines.picture(k, d) for k, d in (("jpg", jpg), ("jpeg", jpg), ("png", png))],
                         [("image/jpeg", jpg), ("image/jpeg", jpg), ("image/png", png)])
        self.assertEqual(ocr_lines.picture("pgm", b"P5\n1 1\n255\n\x80")[0], "image/png")
        self.assertEqual(ocr_lines.picture("png", jpg), ("image/jpeg", jpg), "kept as what its bytes are")
        for kind, data in (("tif", b"II*\x00"), ("gif", b"GIF89a"), ("webp", b"RIFF"), ("bmp", b"BM"), ("jpg", b"<svg/>"),
                           ("pgm", b"<svg/>")):
            self.assertIsNone(ocr_lines.picture(kind, data), kind)
        # weakened: a small cap, so a tiny picture goes over it
        with mock.patch.object(ocr_lines, "PICTURE_BYTES", 10):
            self.assertIsNone(ocr_lines.picture("jpg", jpg))

    def test_a_tall_narrow_page_is_cheap(self):
        import tracemalloc
        data = b"P5\n1 2000000\n255\n" + bytes(i % 251 for i in range(2000000))
        tracemalloc.start()
        t0 = time.monotonic()
        out = ocr_lines.png(data)
        took, peak = time.monotonic() - t0, tracemalloc.get_traced_memory()[1]
        tracemalloc.stop()
        got = unpng(out)
        self.assertEqual((got[0], got[1], got[2:4], b"".join(got[4])), (1, 2000000, (8, 0), data[len(b"P5\n1 2000000\n255\n"):]))
        self.assertLess(peak, 64 * 1024 * 1024)
        self.assertLess(took, 20)

    def test_more_hostile_headers_and_sizes(self):
        for bad in (b"P5\n-1 2\n255\n\0\0", b"P5\n2 0\n255\n", b"P4\n9 3\n" + b"\0" * 5, b"P5\r\n1 1\r\n255\r\n\0",
                    b"P5\n1 1 \n255\n\0", b"P5\n1 1\n255 \n\0", memoryview(b"P5\n1 1\n255\n\0")[:5]):
            self.assertIsNone(ocr_lines.png(bad), bad[:20])
        self.assertIsNotNone(ocr_lines.png(memoryview(b"P5\n1 1\n255\n\0")))
        pnm = b"P5\n1 1\n255\n\x80"
        for kind in ("jpg", "tif", "png", "gif"):
            self.assertIsNone(ocr_lines.picture(kind, pnm), kind)
        self.assertEqual(ocr_lines.picture("pgm", memoryview(pnm))[0], "image/png", "picture takes what png takes")

    def test_a_png_over_the_cap_is_not_kept(self):
        # weakened: a small cap, so the PNG made goes over it
        with mock.patch.object(ocr_lines, "PICTURE_BYTES", 100):
            self.assertIsNone(ocr_lines.picture("pgm", b"P5\n8 8\n255\n" + bytes(range(64))))
            self.assertIsNotNone(ocr_lines.picture("pgm", b"P5\n1 1\n255\n\0"))



LOG = os.path.join(TMP, "runs.log")


def control(**kw):
    with open(CONTROL, "w", encoding="utf-8") as f:
        json.dump({"log": LOG, **kw}, f)


def runs():
    with open(LOG, encoding="utf-8") as f:
        return [json.loads(x) for x in f.read().splitlines()]


def has(args, part):
    return any(args[i:i + len(part)] == part for i in range(len(args)))


def tiff_pages(n, w=520, h=60):   # tests/test_ocr.py:64-71's: a TIFF of n pages, headers only
    out = bytearray(b"II*\x00" + struct.pack("<I", 8))
    for k in range(n):
        at = len(out)
        nxt = at + 2 + 2 * 12 + 4 if k < n - 1 else 0
        out += struct.pack("<H", 2) + struct.pack("<HHII", 256, 4, 1, w) + struct.pack("<HHII", 257, 4, 1, h) + struct.pack("<I", nxt)
    return bytes(out)


with open(os.path.join(ROOT, "tests", "fixtures", "ocr", "scan.png"), "rb") as f:
    SCAN_PNG = f.read()


class Layout(unittest.TestCase):
    def setUp(self):
        open(LOG, "w").close()
        control(tsv=tsv(placed(generate.quest()[0])))

    def file(self, name, data):
        path = os.path.join(TMP, name)
        with open(path, "wb") as f:
            f.write(data)
        return path

    def scanned_pdf(self, name="scan.pdf"):
        w, h = 850, 1100   # 100 dpi across a letter page; a dark pixel in every 97, so the stand-in doesn't call it blank
        path = os.path.join(TMP, name)
        generate.write(path, [], image=(w, h, bytes(0 if i % 97 == 0 else 255 for i in range(w * h))))
        return path

    def test_a_picture_is_read_with_its_lines_places_and_picture(self):
        got = ocr.layout(self.file("page.png", SCAN_PNG), "png")
        self.assertEqual((got["state"], got["count"], got["capped"], len(got["pages"])), ("read", 1, None, 1))
        page = got["pages"][0]
        self.assertEqual((page["n"], page["source"], page["none"], page["size"], page["picture"]),
                         (1, "ocr", None, list(ocr.dimensions(SCAN_PNG)[0]), ("image/png", SCAN_PNG)))
        self.assertEqual(page["lines"], ocr_lines.lines(placed(generate.quest()[0])))
        self.assertEqual(results([[l["text"] for l in page["lines"]]])[0], [r for r in TRUTH[0] if r["name"] in PAGE1])
        args = runs()[-1]
        for part in (["--psm", "6"], ["-c", "tessedit_create_tsv=1"], ["-c", "tessedit_create_txt=0"], ocr.NO_FILES):
            self.assertTrue(has(args, part), part)

    def test_a_text_pdf_is_read_from_its_own_layout_text(self):
        got = ocr.layout(QUEST_PDF, "pdf")
        self.assertEqual([(p["n"], p["source"], p["picture"], p["size"], p["none"]) for p in got["pages"]],
                         [(1, "layer", None, None, None), (2, "layer", None, None, None)])
        self.assertTrue(all(l["box"] is None and l["conf"] is None and l["words"] is None for p in got["pages"] for l in p["lines"]))
        self.assertEqual(results([[l["text"] for l in p["lines"]] for p in got["pages"]])[:2], TRUTH[:2])
        self.assertEqual(runs(), [], "no recognition for a PDF's own text")

    def test_a_scanned_pdf_page_is_recognised_and_its_picture_made_a_png(self):
        page = ocr.layout(self.scanned_pdf(), "pdf")["pages"][0]
        self.assertEqual((page["source"], page["size"], page["picture"][0]), ("ocr", [850, 1100], "image/png"))
        self.assertEqual(unpng(page["picture"][1])[:4], (850, 1100, 8, 0))
        self.assertTrue(has(runs()[-1], ["--dpi", "100"]))

    def test_every_line_is_one_the_layouts_number(self):
        for p in ocr.layout(QUEST_PDF, "pdf")["pages"] + ocr.layout(self.file("page.png", SCAN_PNG), "png")["pages"]:
            texts = [l["text"] for l in p["lines"]]
            self.assertEqual(pdf_labs._lines("\n".join(texts)), texts)

    def test_pages_without_words_or_with_too_many_say_why(self):
        path = self.file("page.png", SCAN_PNG)
        for kw, why in (({"tsv": HEAD + "\n"}, "no text"),
                        ({"tsv": HEAD + "\n" + "\n".join(f"5\t1\t1\t1\t1\t{i}\t{i % 900}\t{i // 900 * 30}\t5\t20\t90\tw" for i in range(20_001))}, "words")):
            control(**kw)
            page = ocr.layout(path, "png")["pages"][0]
            self.assertEqual((page["lines"], page["none"]), ([], why), why)
        control(tsv=tsv(placed(generate.quest()[0])))
        # weakened: a small TSV cap, to reach the over-size path
        with mock.patch.object(ocr, "TSV_BYTES", 100):
            self.assertEqual(ocr.layout(path, "png")["pages"][0]["none"], "words")

    def test_without_tesseract_a_text_pdf_is_still_read(self):
        # weakened: Tesseract turned off, to reach its 'off' answer
        with mock.patch.object(ocr, "TESSERACT", "off"):
            self.assertEqual(ocr.layout(self.file("page.png", SCAN_PNG), "png"), {"state": "failed", "why": "off"})
            self.assertEqual([p["source"] for p in ocr.layout(QUEST_PDF, "pdf")["pages"]], ["layer", "layer"])
            self.assertEqual(ocr.layout(self.scanned_pdf(), "pdf")["pages"][0]["none"], "off")

    def test_failures_as_read_says_them(self):
        self.assertEqual(ocr.layout(os.path.join(TMP, "gone.png"), "png"), {"state": "failed", "why": "missing"})
        self.assertEqual(ocr.layout(self.file("junk.png", b"not a picture"), "png"), {"state": "failed", "why": "unreadable"})

    def test_a_documents_time_and_pages_are_capped(self):
        path = self.file("three.tif", tiff_pages(3))
        control(tsv=tsv(placed(generate.quest()[0])), sleep=1.2)
        # weakened: a short deadline, to reach the time-out path
        with mock.patch.object(ocr, "MAX_SECONDS", 2):
            got = ocr.layout(path, "tif")
        self.assertEqual((got["capped"], len(got["pages"]), got["pages"][0]["picture"]), ("time", 1, None))
        control(tsv=tsv(placed(generate.quest()[0])))
        # weakened: one page allowed, to reach the capped answer
        with mock.patch.object(ocr, "MAX_PAGES", 1):
            got = ocr.layout(path, "tif")
        self.assertEqual((got["capped"], got["count"], len(got["pages"])), ("pages", None, 1))

    def test_pictures_kept_to_the_documents_cap(self):
        # weakened: the document cap one byte under the picture, to reach it
        with mock.patch.object(ocr, "PICTURES_BYTES", len(SCAN_PNG) - 1):
            self.assertIsNone(ocr.layout(self.file("page.png", SCAN_PNG), "png")["pages"][0]["picture"])

    def test_one_read_at_a_time(self):
        path, done = self.file("page.png", SCAN_PNG), threading.Event()
        with ocr._results:
            t = threading.Thread(target=lambda: (ocr.layout(path, "png"), done.set()))
            t.start()
            self.assertFalse(done.wait(0.5), "waits for the read before it")
        self.assertTrue(done.wait(30))
        t.join()

    def test_nothing_is_left_on_disk(self):
        mine = lambda: sorted(n for n in os.listdir(tempfile.gettempdir()) if n.startswith("sanguity-ocr-"))
        before = mine()
        ocr.layout(self.file("page.png", SCAN_PNG), "png")
        ocr.layout(self.scanned_pdf(), "pdf")
        self.assertEqual(mine(), before)

    def test_a_page_whose_lines_are_over_the_character_cap_says_words(self):
        path = self.file("page.png", SCAN_PNG)
        # weakened: a small character cap, to reach the 'words' answer
        with mock.patch.object(ocr, "MAX_CHARS", 300):
            page = ocr.layout(path, "png")["pages"][0]
        self.assertEqual((page["lines"], page["none"]), ([], "words"))

    def test_a_page_that_is_neither_text_nor_a_picture_says_why_and_keeps_its_place(self):
        path = os.path.join(TMP, "empty.pdf")
        generate.write(path, [[], [(72, 700, "Fictional page of text, long enough to be read from its own layer", 12, False)]])
        got = ocr.layout(path, "pdf")
        self.assertEqual([(p["n"], p["source"], p["lines"], p["picture"], p["size"]) for p in got["pages"]][0],
                         (1, None, [], None, None))
        self.assertEqual(got["pages"][0]["none"], "no picture")
        self.assertEqual([p["n"] for p in got["pages"]], list(range(1, len(got["pages"]) + 1)))
        self.assertEqual(got["count"], 2)

    def test_a_tesseract_that_fails_leaves_the_page_unreadable(self):
        broken = os.path.join(TMP, "lang")
        os.makedirs(broken, exist_ok=True)
        with open(os.path.join(broken, "xyz.traineddata"), "wb") as f:
            f.write(struct.pack("<i", 1) + b"BROKEN")
        # weakened: a broken language folder, to make Tesseract fail
        with mock.patch.object(ocr, "LANG_DIR", broken):
            page = ocr.layout(self.file("page.png", SCAN_PNG), "png", ("eng", "xyz"))["pages"][0]
        self.assertEqual((page["lines"], page["none"], page["source"]), ([], "unreadable", "ocr"))

    def test_a_text_page_cut_at_the_character_cap_is_not_read_short(self):
        # weakened: a small character cap, to reach the 'words' answer
        with mock.patch.object(ocr, "MAX_CHARS", 300):
            got = ocr.layout(QUEST_PDF, "pdf")
        self.assertEqual([(p["lines"], p["none"]) for p in got["pages"]], [([], "words")] * 2)


DOC = "D0c-1672_fictional"
SCANNED = [[l["text"] for l in ocr_lines.lines(placed(p))] for p in generate.quest()]   # both pages, as recognised


def scan_of(pages, source="ocr", count=None, capped=None, marks=None):
    """What jobs._scan gives scan_labs.parse (Ruling 4): each page's line texts; [] a page with no words, None one
    not read; marks, each page's words' [start, end, confidence] per line (None: not known)."""
    return {"pages": [{"source": None if p is None else source, "lines": p or [], "marks": marks[k] if marks else None,
                       "none": "unreadable" if p is None else None if p else "no text"} for k, p in enumerate(pages)],
            "count": len(pages) if count is None else count, "capped": capped, "minutes": 5}


def rows(data):   # every result row the records would hold: [name, value, unit, range, flag]
    return [r for d in data["details"].values() if d.get("type") == "result" for r in d["rows"]]


class Importer(unittest.TestCase):
    png = {f"{DOC}.png": os.path.join(ROOT, "tests", "fixtures", "ocr", "scan.png")}
    pdf = {f"{DOC}.pdf": QUEST_PDF}

    def test_read_only_when_named(self):
        self.assertEqual((scan_labs.NAME, scan_labs.LABEL, scan_labs.READS_SCAN),
                         ("scan-labs", "Lab results read from a scanned report", True))
        self.assertEqual(scan_labs.detect(self.pdf), 0.0)
        self.assertEqual(reg.match(self.pdf)["importer"].NAME, "pdf-labs")
        self.assertIn("scan-labs", diagnostic.IMPORT_FORMATS)

    def test_a_scan_reads_as_the_pdf_import_of_the_same_report(self):
        pdf = pdf_labs.parse({"quest-report.pdf": QUEST_PDF})["data"]
        for files, scan in ((self.png, scan_of(SCANNED)), (self.pdf, None), (self.pdf, scan_of(SCANNED, source="layer"))):
            out = scan_labs.parse(files, scan=scan)
            self.assertEqual(reg.check(out, files), [])
            self.assertEqual(out["data"]["labs"], pdf["labs"])
            self.assertEqual(sorted(e["key"] for e in out["data"]["events"]),
                             sorted(e["key"] for e in pdf["events"] if e["k"] != "document"))
            self.assertTrue(all(d["scan"] == {"doc": DOC} for d in out["data"]["details"].values()))

    def test_never_a_guessed_value(self):   # replaces the built one: a value that isn't a number is listed, not a row
        i = next(i for i, t in enumerate(SCANNED[0]) if t.strip().startswith("GLUCOSE"))
        for value in ("3l", "O.5", "1,2.3", "l", "SS"):
            pages = [list(p) for p in SCANNED]
            pages[0][i] = pages[0][i].replace("88", value.ljust(2), 1)
            out = scan_labs.parse(self.png, scan=scan_of(pages))
            self.assertFalse([r for r in rows(out["data"]) if r[0] == "GLUCOSE"], value)
            self.assertEqual([(u["page"], u["line"]) for u in out["scan"]["unread"]], [(1, i + 1)], value)
            self.assertFalse([w for w in out["warnings"] if "couldn't be read for certain" in w], value)

    def test_a_text_page_reads_as_pdf_labs_and_a_word_value_is_kept(self):   # the built test's other assertions, kept
        i = next(i for i, t in enumerate(SCANNED[0]) if t.strip().startswith("GLUCOSE"))
        for value in ("3l", "O.5"):   # lines the layout doesn't match: still named in a warning, as the PDF import's are
            pages = [list(p) for p in SCANNED]
            pages[0][i] = pages[0][i].replace("88", value, 1)
            out = scan_labs.parse(self.png, scan=scan_of(pages))
            self.assertTrue([w for w in out["warnings"] if f"age 1 line {i + 1}" in w], (value, out["warnings"]))
        pages = [list(p) for p in SCANNED]
        pages[0][i] = pages[0][i].replace("88", "SS", 1)
        out = scan_labs.parse(self.pdf, scan=scan_of(pages, source="layer"))   # a PDF's own text: read as pdf-labs reads it
        self.assertEqual([r[1] for r in rows(out["data"]) if r[0] == "GLUCOSE"], ["SS"])
        self.assertEqual(out["scan"]["unread"], [])
        self.assertIn(["HEPATITIS C ANTIBODY", "NON-REACTIVE", "", "NON-REACTIVE", ""], rows(scan_labs.parse(self.png, scan=scan_of(SCANNED))["data"]))

    def test_marks_and_lines_not_read_come_back(self):
        pages = [list(p) for p in SCANNED]
        k = next(i for i, t in enumerate(pages[0]) if t.strip().startswith("POTASSIUM"))
        pages[0][k] = pages[0][k].replace("4.3 ", "43  ", 1)
        got = reg.read(lambda n: None, "scan-labs", self.png, False, scan=scan_of(pages))
        self.assertEqual(got["problems"], [])
        row = next(r for r in got["scan"]["rows"] if r["name"] == "POTASSIUM")
        self.assertEqual((row["value"], row["checks"][0]["code"]), ("43", "tenfold"))
        self.assertIn(["POTASSIUM", "43", "mmol/L", "3.5-5.3", ""], rows(got["data"]))   # as read, until a person decides

    def test_specks_on_the_headings_dont_stop_the_report_being_known(self):   # addendum §3 "Header", through parse
        pages = [list(p) for p in SCANNED]
        h = next(i for i, t in enumerate(pages[0]) if quest.HEADER.match(t))
        pages[0][h] = pages[0][h].replace("In Range", "; In Range", 1).replace("Lab", "Lab:", 1)
        self.assertFalse(pdf_labs._layout_for(pdf_labs._lines("\n".join(pages[0]))))
        out = scan_labs.parse(self.png, scan=scan_of(pages))
        self.assertEqual(sorted(rows(out["data"])), sorted(rows(scan_labs.parse(self.png, scan=scan_of(SCANNED))["data"])))
        with self.assertRaises(ValueError):   # a PDF's own text is read as the PDF import reads it
            scan_labs.parse(self.pdf, scan=scan_of(pages, source="layer"))

    def test_lines_not_read_alone_are_listed_not_refused(self):
        i = next(i for i, t in enumerate(SCANNED[0]) if t.strip().startswith("GLUCOSE"))
        out = scan_labs.parse(self.png, scan=scan_of([SCANNED[0][:i] + [SCANNED[0][i].replace("88", "SS", 1)]]))
        self.assertEqual((out["scan"]["rows"], [(u["page"], u["line"], u["why"]["code"]) for u in out["scan"]["unread"]]),
                         ([], [(1, i + 1, "not_number")]))
        self.assertEqual((out["data"]["events"], reg.check(out, self.png)), ([], []))
        with self.assertRaises(ValueError) as e:   # nothing read and nothing listed: refused as before
            scan_labs.parse(self.png, scan=scan_of([[t for t in SCANNED[0][:i] if t.strip() != "COMPREHENSIVE METABOLIC PANEL"]]))
        self.assertEqual(str(e.exception), "It looks like a Quest Diagnostics report, but no results could be read from it.")

    def test_a_forged_scan_is_refused(self):
        for bad in ({"rows": "x", "unread": []}, {"rows": [{"ref": "r1"}], "unread": []},
                    {"rows": [], "unread": [{"ref": "u1", "page": 1, "line": 1, "text": "x" * 3000, "why": {"code": "not_result", "words": ""}}]}):
            with mock.patch.object(scan_labs, "parse", lambda files, scan=None, b=bad: {"data": {}, "warnings": [], "scan": b}):   # weakened: the child's answer forged, so the server's own check is what's tested
                self.assertEqual(reg.read(lambda n: None, "scan-labs", self.png, False, scan=scan_of(SCANNED))["problems"],
                                 ["The scan's rows weren't in the expected shape."])

    def test_pages_not_read_say_why(self):
        scan = scan_of([SCANNED[0], [], None, None, None], count=7, capped="pages")
        scan["pages"][2]["none"], scan["pages"][3]["none"], scan["pages"][4]["none"] = "words", "off", "memory"
        self.assertEqual(scan_labs.parse(self.png, scan=scan)["warnings"][:5],
                         ["Page 2: no words were found on it.",
                          "Page 3 holds more text than is read of one page, so it was left out.",
                          "Page 4 is a scanned picture, and this server has no text recognition to read it.",
                          "Page 5 couldn't be read, so it was left out.",
                          "Only the first 5 of its 7 pages were read."])
        self.assertIn("Reading stopped after 5 minutes, with 1 of its pages read.",
                      scan_labs.parse(self.png, scan=scan_of([SCANNED[0]], capped="time"))["warnings"])

    def test_what_it_refuses(self):
        alone = "A document's results are read from that document alone."
        for files, scan, said in (({**self.png, "other.pdf": QUEST_PDF}, scan_of(SCANNED), alone),
                                  ({"notes.txt": QUEST_PDF}, scan_of(SCANNED), alone),
                                  (self.png, None, "A scanned picture is read by text recognition first."),
                                  (self.png, scan_of([[], None]), "No words were read from it, so it has no results to show."),
                                  (self.png, scan_of([["FICTIONAL CLINIC", "A letter about zinnwaldite"]]),
                                   f"It isn't a lab report layout Sanguity knows. It can read reports from {pdf_labs._labels()}.")):
            with self.assertRaises(ValueError) as e:
                scan_labs.parse(files, scan=scan)
            self.assertEqual(str(e.exception), said)

    def test_a_scan_out_of_shape_in_any_part_is_refused(self):   # Review Focus: wrong shape, huge lists, non-strings
        good = scan_labs.parse(self.png, scan=scan_of([[t.replace("4.3 ", "43  ", 1) for t in SCANNED[0]]]))["scan"]
        row, line = good["rows"][0], {"ref": "u1", "page": 1, "line": 1, "text": "x", "why": {"code": "not_result", "words": ""}}
        self.assertTrue(reg._scan_ok(good) and reg._scan_ok({"rows": [], "unread": [line]}))
        self.assertTrue(reg._scan_ok({"rows": [row] * 5_000, "unread": [line] * 5_000}))
        tenfold = next(r for r in good["rows"] if r["checks"])
        bad = [None, [], {"rows": [], "unread": [], "more": 1}, {"rows": [row] * 5_001, "unread": []},
               {"rows": [], "unread": [line] * 5_001}, {"rows": [{**row, "page": True}], "unread": []},
               {"rows": [{**row, "line": "1"}], "unread": []}, {"rows": [{**row, "name": "N" * 201}], "unread": []},
               {"rows": [{**row, "value": 4.3}], "unread": []}, {"rows": [{**row, "source": "picture"}], "unread": []},
               {"rows": [{**row, "more": ""}], "unread": []}, {"rows": [{**row, "span": [1]}], "unread": []},
               {"rows": [{**row, "span": [1, "2"]}], "unread": []},
               {"rows": [{**tenfold, "checks": tenfold["checks"] * 7}], "unread": []},
               {"rows": [{**row, "checks": [{"code": "sure", "words": ""}]}], "unread": []},
               {"rows": [{**row, "checks": [{"code": "stray", "words": "w" * 301}]}], "unread": []},
               {"rows": [], "unread": [{**line, "why": {"code": "guess", "words": ""}}]},
               {"rows": [], "unread": [{**line, "text": None}]}, {"rows": [], "unread": [{**line, "page": 1.0}]}]
        for b in bad:
            self.assertFalse(reg._scan_ok(b), b if not isinstance(b, dict) else {k: str(v)[:80] for k, v in b.items()})
            with mock.patch.object(scan_labs, "parse", lambda files, scan=None, b=b: {"data": {}, "warnings": [], "scan": b}):   # weakened: the child's answer forged, so the server's own check is what's tested
                self.assertEqual(reg.read(lambda n: None, "scan-labs", self.png, False, scan=scan_of(SCANNED))["problems"],
                                 [reg.SCAN_SHAPE])

    def test_long_runs_of_specks_glued_to_cells_read_to_rows_to_check_not_the_shape_failure(self):   # the checks quote them
        run = "." * 70   # four runs glued to a row's name, unit and lab code: quoted whole they'd pass the 300-character cap
        pages = [list(p) for p in SCANNED]
        k = next(i for i, t in enumerate(pages[0]) if t.strip().startswith("POTASSIUM"))
        for w in ("POTASSIUM", "AMD"):
            pages[0][k] = pages[0][k].replace(w, run + w + run if w == "POTASSIUM" else w + run)
        pages[0][k] = pages[0][k].replace("mmol/L", "mmol/L" + run)
        got = reg.read(lambda n: None, "scan-labs", self.png, False, scan=scan_of(pages))
        self.assertEqual(got["problems"], [])
        row = next(r for r in got["scan"]["rows"] if "POTASSIUM" in r["name"])
        self.assertEqual((row["name"], row["value"], row["unit"]), (run + "POTASSIUM" + run, "4.3", "mmol/L" + run))   # as read
        self.assertEqual([c["code"] for c in row["checks"]], ["stray"])
        self.assertIn("…", row["checks"][0]["words"])
        self.assertTrue(reg._scan_ok(got["scan"]) and reg._scan_covers(got["data"], got["scan"]))

    def test_every_result_of_an_honest_read_is_listed_to_check(self):   # the server's check (jobs._read) lets these through
        def recognised(change):
            ws = placed(generate.quest()[0])
            change(ws)
            ls = ocr_lines.lines(ws)
            return scan_of([[l["text"] for l in ls]], marks=[[[[*w["at"], w["conf"]] for w in l["words"]] for l in ls]])
        g = next(i for i, t in enumerate(SCANNED[0]) if t.strip().startswith("GLUCOSE"))
        two_units = [list(p) for p in SCANNED]   # GLUCOSE in a second unit too: a series "GLUCOSE (mmol/L)" of its own
        two_units[0].insert(g + 1, two_units[0][g].replace("88", "4.9", 1).replace("65-99", "3.6-5.5").replace("mg/dL", "mmol/L"))
        labcorp = os.path.join(ROOT, "tests", "fixtures", "importers", "pdf-labs", "labcorp", "labcorp-report.pdf")
        for k, (files, scan) in enumerate(((self.png, scan_of(SCANNED)), (self.pdf, None), ({f"{DOC}.pdf": labcorp}, None),
                                           (self.png, recognised(glue_hemoglobin)),
                                           (self.png, recognised(lambda ws: word(ws, "4.3", "POTASSIUM").update(text="43"))),
                                           (self.png, recognised(lambda ws: ws.append({**word(ws, "88", "GLUCOSE"), "text": ";",
                                                                                         "left": word(ws, "88", "GLUCOSE")["left"] + 30}))),
                                           (self.png, scan_of(two_units)))):
            out = scan_labs.parse(files, scan=scan)
            self.assertTrue(out["scan"]["rows"] and reg._scan_ok(out["scan"]), k)
            self.assertTrue(reg._scan_covers(out["data"], out["scan"]), k)
        out = scan_labs.parse(self.png, scan=scan_of(two_units))
        self.assertIn("Glucose, Blood (mmol/L)", [s["name"] for s in out["data"]["labs"]])   # lab-aliases.json's name
        got = reg.read(lambda n: None, "scan-labs", self.png, False, reported={"scan-labs": ["GLUCOSE"]}, scan=scan_of(SCANNED))
        self.assertIn("GLUCOSE", [s["name"] for s in got["data"]["labs"]], "a name kept as reported (#1337)")
        self.assertTrue(reg._scan_covers(got["data"], got["scan"]))
        self.assertEqual(sorted(c for r in scan_labs.parse(self.png, scan=recognised(glue_hemoglobin))["scan"]["rows"]
                                for c in [x["code"] for x in r["checks"]] if c == "glued"), ["glued"])

    def test_only_an_importer_that_reads_scans_is_given_one(self):
        got = reg.read(lambda name: None, "scan-labs", self.png, False, scan=scan_of(SCANNED))
        self.assertEqual((got["importer"], got["problems"], len(rows(got["data"]))), ("scan-labs", [], 27))
        got = reg.read(lambda name: None, "pdf-labs", {"quest-report.pdf": QUEST_PDF}, False, scan=scan_of(SCANNED))
        self.assertEqual((got["importer"], got["problems"]), ("pdf-labs", []))   # its parse(files) takes no scan


PW = {"robin": "harbour lantern pebble crow", "kim": "seventeen quiet orange kites", "lee": "maple tunnel brisk saddle"}
_ready = {}


def ready():
    """The key, the database, three fictional accounts and two profiles, once: (uids, robin's profile, lee's); kim
    views robin's."""
    if not _ready:
        crypto.make_key_file(os.environ["SANGUITY_KEY_FILE"])
        dbm.init()
        db = dbm.connect()
        atrest.load_pepper(db)
        uid = {n: accounts.create(db, n, password=pw)[0] for n, pw in PW.items()}
        pid = prof.create_profile(db, "Robin (fictional)", owner_id=uid["robin"])
        db.execute("INSERT INTO memberships(user_id, profile_id, role) VALUES(?, ?, 'viewer')", (uid["kim"], pid))
        _ready.update(uid=uid, pid=pid, other=prof.create_profile(db, "Lee (fictional)", owner_id=uid["lee"]))
        db.close()
    return _ready["uid"], _ready["pid"], _ready["other"]


def one(sql, *args):
    db = dbm.connect()
    try:
        r = db.execute(sql, args).fetchone()
        return r[0] if r else None
    finally:
        db.close()


def stored(pid, data, ext):
    """A document of pid's as an import keeps one: its file sealed in the profile's folder, its row in documents."""
    doc = secrets.token_urlsafe(16)
    path = os.path.join(config.DATA_DIR, "profiles", str(pid), "documents-test", f"{doc}.{ext}")
    os.makedirs(os.path.dirname(path), exist_ok=True)
    crypto.write_file(path, data)
    db = dbm.connect()
    db.execute("INSERT INTO documents(id, profile_id, path, ext) VALUES(?, ?, ?, ?)", (doc, pid, crypto.enc(path), ext))
    db.close()
    return doc


def run(pid, jid):   # the worker's turn, taken here (jobs._q is None in these tests)
    jobs.run(jid)
    db = dbm.connect()
    try:
        return jobs.get(db, pid, jid)
    finally:
        db.close()


def save(pid, jid, uid):
    db = dbm.connect()
    try:
        jobs.confirm(db, pid, jid, uid)
    finally:
        db.close()
    return run(pid, jid)


def start(pid, doc, uid):
    db = dbm.connect()
    try:
        return jobs.read_results(db, pid, doc, uid)
    finally:
        db.close()


def held(pid, jid):   # the results a preview holds, as (name, value, unit, range, flag)
    data = json.loads(crypto.read_file(jobs.preview_path(pid, jid)))["data"]
    return sorted(tuple(r) for r in rows(data))


def want(names):
    return sorted((r["name"], r["value"], r["unit"], r["range"], r["flag"]) for r in TRUTH[0] if r["name"] in names)


def pdf_imported(pid, uid):   # the fictional Quest PDF imported as pdf-labs: its document's id
    db = dbm.connect()
    up = uploads.create(db, pid, uid)
    with open(QUEST_PDF, "rb") as f:
        uploads.add_file(db, pid, up, "quest-report.pdf", f)
    uploads.finish(db, pid, up)
    jid = jobs.submit(db, pid, up, uid, "pdf-labs")
    db.close()
    run(pid, jid)
    save(pid, jid, uid)
    return one("SELECT id FROM documents WHERE profile_id=? AND ext='pdf' ORDER BY rowid DESC LIMIT 1", pid)


class Job(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.uid, _, cls.other = ready()
        cls.robin = cls.uid["robin"]

    def setUp(self):
        db = dbm.connect()   # a profile of its own for each test: what one saves is no duplicate for the next
        self.pid = prof.create_profile(db, "Robin's copy (fictional)", owner_id=self.robin)
        db.close()
        p = mock.patch.object(jobs, "_q", None)   # weakened: each job run here, in turn (run), not on the worker queue
        p.start()
        self.addCleanup(p.stop)
        open(LOG, "w").close()
        control(tsv=tsv(placed(generate.quest()[0])))   # the stand-in reads page 1 of the fictional report

    def test_a_scanned_page_reaches_its_review_with_every_value_to_check(self):
        doc = stored(self.pid, SCAN_PNG, "png")
        jid = start(self.pid, doc, self.robin)
        j = run(self.pid, jid)
        self.assertEqual((j["state"], j["counts"]["results"]), ("preview", 20), j)
        self.assertEqual({r["state"] for r in j["scan"]["rows"]}, {"to check"})
        self.assertEqual(len(j["scan"]["rows"]), 20)
        self.assertEqual(held(self.pid, jid), want(PAGE1))
        db = dbm.connect()
        with self.assertRaises(jobs.Refused) as e:
            jobs.confirm(db, self.pid, jid, self.robin)
        db.close()
        self.assertEqual((e.exception.status, str(e.exception)), (409, jobs.SCAN_UNDECIDED))
        self.assertEqual(one("SELECT state FROM jobs WHERE id=?", jid), "preview")

    def test_a_text_pdfs_rows_need_no_decision(self):   # addendum §1.5; owner question 1
        doc = stored(self.other, open(QUEST_PDF, "rb").read(), "pdf")
        with mock.patch.object(ocr, "TESSERACT", "off"):
            j = run(self.other, start(self.other, doc, self.uid["lee"]))
        self.assertEqual({r["state"] for r in j["scan"]["rows"]}, {"as read"})
        self.assertEqual(save(self.other, j["id"], self.uid["lee"])["state"], "done")

    def test_a_read_is_saved_as_an_import_of_its_own(self):   # the replaced test's save, from a text PDF (Task 6)
        doc, docs = stored(self.pid, open(QUEST_PDF, "rb").read(), "pdf"), one("SELECT COUNT(*) FROM documents WHERE profile_id=?", self.pid)
        jid = start(self.pid, doc, self.robin)
        j = run(self.pid, jid)
        self.assertEqual((j["state"], j["importer"], j["label"], j["counts"]["results"]),
                         ("preview", "scan-labs", "Lab results read from a scanned report", 27), j)
        self.assertNotIn("document", j["counts"]["kinds"])
        results = one("SELECT COUNT(*) FROM results WHERE profile_id=?", self.pid)
        j = save(self.pid, jid, self.robin)
        self.assertEqual(j["state"], "done", j)
        self.assertEqual(one("SELECT COUNT(*) FROM results WHERE profile_id=?", self.pid) - results, 26)   # (NON-REACTIVE: its series')
        self.assertEqual(one("SELECT format || '/' || origin FROM imports WHERE id=?", j["import_id"]), "scan-labs/upload")
        self.assertEqual(one("SELECT COUNT(*) FROM documents WHERE profile_id=?", self.pid), docs, "no second copy")
        self.assertIsNone(j["scan"], "a saved import's summary holds no scan")

    def scanned_job(self, change):   # page 1 recognised with its words changed by change(words): (job id, the job run)
        ws = placed(generate.quest()[0])
        change(ws)
        control(tsv=tsv(ws))
        jid = start(self.pid, stored(self.pid, SCAN_PNG, "png"), self.robin)
        return jid, run(self.pid, jid)

    def refused(self, jid):
        db = dbm.connect()
        try:
            with self.assertRaises(jobs.Refused) as e:
                jobs.confirm(db, self.pid, jid, self.robin)
        finally:
            db.close()
        return e.exception.status, str(e.exception)

    def put_summary(self, jid, shown):
        db = dbm.connect()
        db.execute("UPDATE jobs SET summary=? WHERE id=?", (crypto.enc(json.dumps(shown)), jid))
        db.close()

    def test_a_value_not_a_number_reaches_the_review_as_a_line_to_check(self):   # Task 5's review, requirement 3
        for value in ("l", "SS", "1,2.3"):
            jid, j = self.scanned_job(lambda ws, v=value: word(ws, "88", "GLUCOSE").update(text=v))
            self.assertEqual(j["state"], "preview", (value, j))
            self.assertEqual([(u["text"].split()[:2], u["why"]["code"], u["state"]) for u in j["scan"]["unread"]],
                             [(["GLUCOSE", value], "not_number", "to check")], value)
            self.assertNotIn("GLUCOSE", [r["name"] for r in j["scan"]["rows"]])
            self.assertEqual(self.refused(jid), (409, jobs.SCAN_UNDECIDED))
            db = dbm.connect()
            jobs.discard(db, self.pid, jid, None)
            db.close()

    def test_a_marked_row_is_never_confirmed_without_its_decision(self):   # requirement 3: tenfold, or any mark
        jid, j = self.scanned_job(lambda ws: word(ws, "4.3", "POTASSIUM").update(text="43"))
        row = next(r for r in j["scan"]["rows"] if r["name"] == "POTASSIUM")
        self.assertEqual((row["value"], row["state"], "tenfold" in [c["code"] for c in row["checks"]]), ("43", "to check", True))
        shown = json.loads(crypto.dec(one("SELECT summary FROM jobs WHERE id=?", jid)))
        for r in shown["scan"]["rows"]:   # everything else decided (slice 3's words aside): the marked row alone holds it
            r["state"] = "to check" if r["name"] == "POTASSIUM" else "confirmed"
        self.put_summary(jid, shown)
        self.assertEqual(self.refused(jid), (409, jobs.SCAN_UNDECIDED))
        potassium = next(r for r in shown["scan"]["rows"] if r["name"] == "POTASSIUM")
        for state in (None, 0, "", ["confirmed"]):   # a state missing or not a word is undecided, never decided
            if state is None:
                potassium.pop("state", None)
            else:
                potassium["state"] = state
            self.put_summary(jid, shown)
            self.assertEqual(self.refused(jid), (409, jobs.SCAN_UNDECIDED), state)
        potassium["state"] = "confirmed"
        self.put_summary(jid, shown)
        db = dbm.connect()
        jobs.confirm(db, self.pid, jid, self.robin)   # every one decided: let through
        db.close()
        self.assertEqual(one("SELECT state FROM jobs WHERE id=?", jid), "queued")

    def test_a_layer_row_with_a_mark_waits_and_one_without_does_not(self):   # addendum §4.4's starting states
        row = {"source": "layer", "checks": []}
        got = jobs._scan_states({"rows": [row, {**row, "checks": [{"code": "glued", "words": "w"}]}, {**row, "source": "ocr"}],
                                 "unread": [{"ref": "u1"}]})
        self.assertEqual(([r["state"] for r in got["rows"]], [u["state"] for u in got["unread"]]),
                         (["as read", "to check", "to check"], ["to check"]))

    def test_a_scan_jobs_review_without_its_scan_is_refused(self):   # fails closed: a summary that lost its scan
        jid, j = self.scanned_job(lambda ws: None)
        shown = json.loads(crypto.dec(one("SELECT summary FROM jobs WHERE id=?", jid)))
        for bad in (None, {"rows": "x"}, {"rows": [], "unread": [None]}, {"rows": [], "unread": "x"}):
            self.put_summary(jid, {**shown, "scan": bad} if bad is not None else {k: v for k, v in shown.items() if k != "scan"})
            self.assertEqual(self.refused(jid), (409, jobs.SCAN_UNDECIDED), bad)

    def test_the_review_read_again_keeps_its_scan(self):   # freshen (#490) rewrites the summary: the states stay
        jid, j = self.scanned_job(lambda ws: None)
        pdf_imported(self.pid, self.robin)   # the profile changes, so the review is read again when it's next asked for
        db = dbm.connect()
        again = jobs.get(db, self.pid, jid)
        db.close()
        self.assertNotEqual(again["duplicates"], j["duplicates"], "read again")
        self.assertEqual(again["scan"], j["scan"])
        self.assertEqual(self.refused(jid), (409, jobs.SCAN_UNDECIDED))

    def test_only_lines_not_read_still_reach_the_review(self):   # requirement 4: not cancelled as NOTHING
        def cut(ws):
            g = word(ws, "88", "GLUCOSE")
            ws[:] = [w for w in ws if w["top"] <= g["top"] + 5]
            g.update(text="SS")
        jid, j = self.scanned_job(cut)
        self.assertEqual((j["state"], j["counts"]["results"], j["scan"]["rows"]), ("preview", 0, []), j)
        self.assertEqual([(u["why"]["code"], u["state"]) for u in j["scan"]["unread"]], [("not_number", "to check")])
        self.assertEqual(self.refused(jid), (409, jobs.SCAN_UNDECIDED))

    def forged(self, change):   # the child's answer changed once it's back: what a compromised child could send
        real = reg.in_child

        def child(*a, **k):
            out = real(*a, **k)
            change(out)
            return out
        with mock.patch.object(reg, "in_child", child):   # weakened: a forged child, its answer changed after its own check
            return self.scanned_job(lambda ws: None)[1]

    def test_the_childs_scan_is_checked_again_in_the_server(self):   # requirement 1: the child is untrusted
        for k, change in enumerate((lambda o: o["scan"]["rows"][0].update(value=4.3), lambda o: o["scan"].update(more=1),
                                    lambda o: o["scan"]["unread"].append({"ref": "u1", "page": 1, "line": 1, "text": "x" * 3000,
                                                                          "why": {"code": "not_result", "words": ""}}),
                                    lambda o: o["scan"]["rows"][0].update(state="as read"), lambda o: o.pop("scan"))):
            j = self.forged(change)
            self.assertEqual((j["state"], j["message"]),
                             ("failed", "The Lab results read from a scanned report importer returned records Sanguity "
                                        "can't load: The scan's rows weren't in the expected shape. Nothing was saved."), k)

    def test_a_result_never_listed_to_check_is_refused(self):   # requirement 2: a forged child's values
        def details(o):
            return [d for d in o["data"]["details"].values() if d.get("type") == "result"]

        def series(o, name):
            return next(s for s in o["data"]["labs"] if s["name"].upper().startswith(name))

        def first_pt(o, name):
            return series(o, name)["pts"][0]
        unlisted = [lambda o: details(o)[0]["rows"][0].__setitem__(1, "8.8"),   # a value changed in the data only
                    lambda o: details(o)[0]["rows"].append(list(details(o)[0]["rows"][0])),   # a row twice
                    lambda o: o["scan"]["rows"].pop(0),   # a row saved but not listed
                    lambda o: o["scan"]["rows"][1].update(page=o["scan"]["rows"][0]["page"], line=o["scan"]["rows"][0]["line"]),
                    lambda o: first_pt(o, "GLUCOSE").__setitem__(1, 880),   # the number charted, not the one read
                    lambda o: first_pt(o, "GLUCOSE").__setitem__(5, "8.8"),
                    lambda o: series(o, "GLUCOSE")["pts"].append(list(first_pt(o, "GLUCOSE"))),
                    lambda o: series(o, "SODIUM")["pts"].append(list(first_pt(o, "GLUCOSE"))),   # in another test's series
                    lambda o: o["data"]["labs"].append({**series(o, "GLUCOSE"), "name": "ZINC"}),
                    lambda o: series(o, "GLUCOSE")["txt"].append(["2026-03-14T08:32:00", "Positive"]),
                    lambda o: o["data"]["events"].append({"id": 999, "t": "2026-03-14", "k": "med", "title": "x"}),
                    lambda o: o["data"].update(problems=[{"name": "x"}]),
                    lambda o: o["data"].update(costs=[{"x": 1}])]
        for k, change in enumerate(unlisted):
            j = self.forged(change)
            self.assertEqual((j["state"], j["message"]),
                             ("failed", "The Lab results read from a scanned report importer returned records Sanguity "
                                        "can't load: It held a result that isn't among the values listed to check. "
                                        "Nothing was saved."), k)
        self.assertEqual(self.forged(lambda o: None)["state"], "preview", "the child's own answer, untouched, is let through")

    def test_a_problems_own_dots_are_kept_when_the_message_ends_it_with_one(self):   # M4: one trailing "." goes, not all
        for problem, ends in (("The page read 3 approx.", "The page read 3 approx."), ("It waited...", "It waited..."),
                              ("The scan's rows weren't in the expected shape.", "The scan's rows weren't in the expected shape.")):
            j = self.forged(lambda o: o.update(problems=[problem]))
            self.assertEqual(j["state"], "failed")
            self.assertTrue(j["message"].endswith(f"can't load: {ends} Nothing was saved."), j["message"])

    def test_a_forged_duplicate_ref_is_refused(self):   # a decision keyed on a ref could cover two values (M-d)
        def line(o, ref):
            return {"ref": ref, "page": 9, "line": 9, "text": "x", "why": {"code": "not_result", "words": ""}}
        for k, change in enumerate((lambda o: o["scan"]["rows"][1].update(ref=o["scan"]["rows"][0]["ref"]),
                                    lambda o: o["scan"]["unread"].extend([line(o, "u1"), line(o, "u1")]),
                                    lambda o: o["scan"]["unread"].append(line(o, o["scan"]["rows"][0]["ref"])))):
            j = self.forged(change)
            self.assertEqual((j["state"], j["message"]),
                             ("failed", "The Lab results read from a scanned report importer returned records Sanguity "
                                        "can't load: It held a result that isn't among the values listed to check. "
                                        "Nothing was saved."), k)

    def test_the_child_is_given_each_recognised_words_place_and_confidence(self):   # 1b Task 5: marks, no boxes
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, f"{DOC}.png")
            with open(path, "wb") as f:
                f.write(SCAN_PNG)
            scan, _ = jobs._scan(scan_labs, {f"{DOC}.png": path})   # (scanned lab results 3: what stays in the worker beside it)
            (page,) = scan["pages"]
            self.assertEqual((page["source"], set(page)), ("ocr", {"source", "lines", "marks", "none"}))
            self.assertEqual(len(page["marks"]), len(page["lines"]))
            for text, marks in zip(page["lines"], page["marks"]):
                self.assertTrue(marks, text)
                for m in marks:
                    self.assertEqual((len(m), type(m[0]), type(m[1])), (3, int, int), m)
                    self.assertTrue(0 <= m[0] < m[1] <= len(text) and text[m[0]:m[1]].strip() == text[m[0]:m[1]], (text, m))
                self.assertEqual(" ".join(text[s:e] for s, e, _ in marks), " ".join(text.split()), text)
            self.assertEqual(scan_labs.parse({f"{DOC}.png": path}, scan=scan)["scan"]["unread"], [])
            with mock.patch.object(ocr, "TESSERACT", "off"):
                scan, _ = jobs._scan(scan_labs, {f"{DOC}.pdf": QUEST_PDF})
            self.assertEqual([(p["source"], p["marks"]) for p in scan["pages"]], [("layer", None)] * 2)

    def test_a_text_pdf_is_read_without_text_recognition(self):
        doc = stored(self.other, open(QUEST_PDF, "rb").read(), "pdf")
        with mock.patch.object(ocr, "TESSERACT", "off"):
            jid = start(self.other, doc, self.uid["lee"])
            j = run(self.other, jid)
        self.assertEqual((j["state"], j["counts"]["results"]), ("preview", 27), j)
        self.assertEqual(held(self.other, jid), want({r["name"] for r in TRUTH[0]}))
        self.assertEqual(runs(), [], "no recognition for a PDF's own text")

    def test_a_report_read_again_is_all_duplicates(self):   # design 2: "a scan read twice making doubled results"
        doc = pdf_imported(self.pid, self.robin)
        j = run(self.pid, start(self.pid, doc, self.robin))
        self.assertEqual((j["state"], j["new"]), ("preview", False), j)

    def test_why_a_read_failed(self):
        before = one("SELECT COUNT(*) FROM uploads WHERE profile_id=? AND state!='discarded'", self.pid)
        for data, patch, why in ((SCAN_PNG, mock.patch.object(ocr, "TESSERACT", "off"), "off"),
                                 (b"\x89PNG not a picture", mock.patch.object(ocr, "LAYER_CHARS", ocr.LAYER_CHARS), "unreadable")):
            jid = start(self.pid, stored(self.pid, data, "png"), self.robin)   # started with text recognition there
            with patch:   # run with it off (first) or with a file that isn't a picture (second: its patch changes nothing)
                j = run(self.pid, jid)
            self.assertEqual((j["state"], j["message"]), ("failed", scan_labs.NOT_READ[why] + " Nothing was saved."), why)
        self.assertEqual(one("SELECT COUNT(*) FROM uploads WHERE profile_id=? AND state!='discarded'", self.pid), before, "a failed read's upload goes")

    def test_what_a_read_refuses(self):
        def refused(pid, doc, uid=self.robin):
            with self.assertRaises(jobs.Refused) as e:
                start(pid, doc, uid)
            return e.exception.status, str(e.exception)
        page, doc = stored(self.pid, b"<p>A fictional letter</p>", "html"), stored(self.pid, SCAN_PNG, "png")
        self.assertEqual(refused(self.pid, "no-such-document")[0], 404)
        self.assertEqual(refused(self.other, doc, self.uid["lee"])[0], 404)   # another profile's document
        self.assertEqual(refused(self.pid, page)[0], 400)
        with mock.patch.object(ocr, "TESSERACT", "off"):
            self.assertEqual(refused(self.pid, doc), (409, "This server has no text recognition, so it can't read a scanned picture."))
        with mock.patch.object(ocr, "MAX_BYTES", 10):   # weakened: the 200 MB cap, met by a small file
            self.assertEqual(refused(self.pid, doc)[0], 400)
        uploads_before = one("SELECT COUNT(*) FROM uploads WHERE profile_id=? AND state!='discarded'", self.pid)
        with mock.patch.object(uploads, "max_file", lambda: 10):   # weakened: the upload limit, met by a small file
            self.assertEqual(refused(self.pid, doc)[0], 413)
        self.assertEqual(one("SELECT COUNT(*) FROM uploads WHERE profile_id=? AND state!='discarded'", self.pid), uploads_before)
        jid = start(self.pid, doc, self.robin)
        self.assertEqual(refused(self.pid, doc), (409, jobs.READING_ALREADY))   # queued
        run(self.pid, jid)
        self.assertEqual(refused(self.pid, doc), (409, jobs.READING_ALREADY))   # in its review
        db = dbm.connect()
        jobs.discard(db, self.pid, jid, None)
        db.close()
        self.assertIsInstance(start(self.pid, doc, self.robin), int, "cancelled, it can be read again")

    def test_a_second_press_inside_the_transaction_makes_no_second_job(self):
        doc = stored(self.pid, SCAN_PNG, "png")
        real, calls = jobs.reading_job, []
        def racing(db, pid, d):   # the first check sees nothing; by the second, another press has made its job
            calls.append(1)
            return None if len(calls) == 1 else 999
        before = one("SELECT COUNT(*) FROM uploads WHERE profile_id=? AND state!='discarded'", self.pid)
        jobs_before = one("SELECT COUNT(*) FROM jobs WHERE profile_id=?", self.pid)
        with mock.patch.object(jobs, "reading_job", racing):   # weakened: a second read started while the first is starting (the race)
            with self.assertRaises(jobs.Refused) as e:
                start(self.pid, doc, self.robin)
        self.assertEqual((e.exception.status, str(e.exception)), (409, jobs.READING_ALREADY))
        self.assertEqual(one("SELECT COUNT(*) FROM jobs WHERE profile_id=?", self.pid), jobs_before)
        self.assertEqual(one("SELECT COUNT(*) FROM uploads WHERE profile_id=? AND state!='discarded'", self.pid), before)

    def test_the_copy_is_sealed(self):
        jid = start(self.pid, stored(self.pid, SCAN_PNG, "png"), self.robin)
        db = dbm.connect()
        up = db.execute("SELECT upload_id FROM jobs WHERE id=?", (jid,)).fetchone()[0]
        folder = uploads.folder(self.pid, up)
        db.close()
        files = [os.path.join(folder, f) for f in os.listdir(folder)]
        self.assertTrue(files)
        for f in files:
            with open(f, "rb") as h:
                self.assertNotIn(b"\x89PNG", h.read(64), "no plain picture on disk")

    def test_the_stage_while_it_reads(self):
        jid, seen, real = start(self.pid, stored(self.pid, SCAN_PNG, "png"), self.robin), [], ocr.layout
        def spy(*a):
            db = dbm.connect()
            seen.append(jobs.get(db, self.pid, jid)["stage"])
            db.close()
            return real(*a)
        with mock.patch.object(ocr, "layout", spy):
            run(self.pid, jid)
        self.assertEqual(seen, ["reading"])

    def test_the_copy_is_read_though_the_document_goes(self):
        doc = stored(self.pid, SCAN_PNG, "png")
        jid = start(self.pid, doc, self.robin)
        path = crypto.dec(one("SELECT path FROM documents WHERE id=?", doc))
        db = dbm.connect()
        db.execute("DELETE FROM documents WHERE id=?", (doc,))
        db.close()
        os.remove(path)
        self.assertEqual(run(self.pid, jid)["state"], "preview")

    def test_undo_keeps_the_document(self):   # a text PDF's (Task 6: a recognised page's save waits for slice 3)
        doc = stored(self.pid, open(QUEST_PDF, "rb").read(), "pdf")
        jid = start(self.pid, doc, self.robin)
        results = one("SELECT COUNT(*) FROM results WHERE profile_id=?", self.pid)
        run(self.pid, jid)
        j = save(self.pid, jid, self.robin)
        up = one("SELECT upload_id FROM jobs WHERE id=?", jid)
        db = dbm.connect()
        history.undo(db, self.pid, j["import_id"], db.execute("SELECT * FROM users WHERE id=?", (self.robin,)).fetchone())
        db.close()
        self.assertEqual(one("SELECT COUNT(*) FROM results WHERE profile_id=?", self.pid), results)
        self.assertEqual(one("SELECT state FROM uploads WHERE id=?", up), "discarded", "its copy goes with it (#1533)")
        self.assertTrue(os.path.isfile(crypto.dec(one("SELECT path FROM documents WHERE id=?", doc))), "the document stays")

    def test_the_stored_text_is_never_read(self):   # design 6's last row: document_text isn't selected (a query spy)
        seen, real = [], dbm.connect
        def spied(*a, **k):
            c = real(*a, **k)
            c.set_trace_callback(seen.append)
            return c
        doc = stored(self.pid, SCAN_PNG, "png")
        with mock.patch.object(dbm, "connect", spied):
            run(self.pid, start(self.pid, doc, self.robin))
        self.assertTrue(seen)
        self.assertEqual([q for q in seen if "document_text" in q], [])


def long_name(ws):   # GLUCOSE's name read as two words of 125 and 124 characters (a 250-character cell); the rest of its line moved right
    g = word(ws, "GLUCOSE", "GLUCOSE")
    was = g["left"] + g["width"]
    g.update(text="G" * 125, width=round(125 * CW * S))
    h = {**g, "text": "H" * 124, "left": g["left"] + g["width"] + round(CW * S), "width": round(124 * CW * S)}
    for w in ws:
        if abs(w["top"] - g["top"]) < 10 and w is not g and w["left"] >= was:
            w["left"] += h["left"] + h["width"] - was
    ws.append(h)


class Pictures3(unittest.TestCase):
    """(scanned lab results 3) Each value's place on the page, and the page's picture sealed beside the preview and
    gone with it."""
    @classmethod
    def setUpClass(cls):
        cls.uid, _, cls.other = ready()
        cls.robin = cls.uid["robin"]

    def setUp(self):
        db = dbm.connect()   # a profile of its own for each test (as Job's): what one saves is no duplicate for the next
        self.pid = prof.create_profile(db, "Robin's picture copy (fictional)", owner_id=self.robin)
        db.close()
        p = mock.patch.object(jobs, "_q", None)   # weakened: each job run here, in turn (run), not on the worker queue
        p.start()
        self.addCleanup(p.stop)
        open(LOG, "w").close()
        self.words = placed(generate.quest()[0])
        control(tsv=tsv(self.words))   # the stand-in reads page 1 of the fictional report

    def pages(self, jid):
        d = os.path.dirname(jobs.preview_path(self.pid, jid))
        return sorted(n for n in os.listdir(d) if n.startswith(os.path.basename(jobs.preview_path(self.pid, jid)) + ".p"))

    def scan(self):
        jid = start(self.pid, stored(self.pid, SCAN_PNG, "png"), self.robin)
        return jid, run(self.pid, jid)

    def test_rows_have_their_places_and_the_page_is_sealed(self):
        jid, j = self.scan()
        self.assertEqual(j["state"], "preview", j)
        self.assertTrue(all(len(r["box"]) == 4 and len(r["vbox"]) == 4 for r in j["scan"]["rows"]))
        self.assertEqual(j["scan"]["pages"], [{"n": 1, "picture": True, "size": list(ocr.dimensions(SCAN_PNG)[0])}])
        self.assertEqual(crypto.read_file(jobs.page_path(self.pid, jid, 1)), SCAN_PNG)
        with open(jobs.page_path(self.pid, jid, 1), "rb") as f:
            self.assertNotIn(SCAN_PNG[8:64], f.read(), "sealed")
        self.assertEqual(json.loads(crypto.read_file(jobs.preview_path(self.pid, jid)))["scan"]["rows"], j["scan"]["rows"])

    def test_a_value_box_holds_the_value_and_a_flag_right_after_it(self):   # addendum §5: "value and flag"; preflight P4
        _, j = self.scan()
        rows = {r["name"]: r for r in j["scan"]["rows"]}
        right = lambda b: b[0] + b[2]   # noqa: E731
        for name, value, flag in (("CREATININE", "1.32", "H"), ("HEMOGLOBIN", "11.4", "L"), ("GLUCOSE", "88", None)):
            v, b = word(self.words, value, name), rows[name]["vbox"]
            line = [w for w in self.words if abs(w["top"] - v["top"]) < 10]
            end = word(self.words, flag, name) if flag else v
            self.assertLess(b[0], v["left"], name)                            # padded on the left
            self.assertGreater(right(b), end["left"] + end["width"], name)   # padded past the flag, or the value
            after = min((w for w in line if w["left"] > end["left"]), key=lambda w: w["left"])
            self.assertLess(right(b), after["left"], name)                  # and no further: the unit or range isn't in it
            self.assertLessEqual(b[1], v["top"], name)
            self.assertGreaterEqual(b[1] + b[3], v["top"] + v["height"], name)
            x0 = min(w["left"] for w in line)
            self.assertEqual(rows[name]["box"][0], x0, name)                # the whole line's box

    def test_a_line_not_read_has_its_place(self):
        word(self.words, "88", "GLUCOSE").update(text="SS")
        control(tsv=tsv(self.words))
        _, j = self.scan()
        (u,) = j["scan"]["unread"]
        g = word(self.words, "GLUCOSE", "GLUCOSE")
        self.assertEqual((u["why"]["code"], u["box"][:2]), ("not_number", [g["left"], g["top"]]))
        self.assertEqual(len(u["box"]), 4)

    def test_pictures_go_with_the_preview(self):
        for end in ("discard", "fail", "recover"):
            jid, _ = self.scan()
            self.assertEqual(self.pages(jid), [os.path.basename(jobs.page_path(self.pid, jid, 1))])
            db = dbm.connect()
            if end == "discard":
                jobs.discard(db, self.pid, jid, None)
            elif end == "fail":
                db.execute("UPDATE jobs SET state='running' WHERE id=?", (jid,))
                jobs.recover(db)
            else:
                db.execute("UPDATE jobs SET state='discarded' WHERE id=?", (jid,))
                jobs.recover(db)
            db.close()
            self.assertEqual(self.pages(jid), [], end)
            self.assertFalse(os.path.exists(jobs.preview_path(self.pid, jid)), end)

    def test_pictures_of_a_waiting_review_survive_a_restart(self):   # preflight S1
        jid, _ = self.scan()
        stray = jobs.preview_path(self.pid, jid + 1000) + ".p1"   # no waiting job's: removed
        crypto.write_file(stray, b"\x89PNG\r\n\x1a\n")
        db = dbm.connect()
        jobs.recover(db)
        db.close()
        self.assertEqual(self.pages(jid), [os.path.basename(jobs.page_path(self.pid, jid, 1))])
        self.assertEqual(crypto.read_file(jobs.page_path(self.pid, jid, 1)), SCAN_PNG)
        self.assertFalse(os.path.exists(stray))

    def test_a_failed_read_removes_its_pictures(self):   # run()'s failure path, once the pictures are written
        jid = start(self.pid, stored(self.pid, SCAN_PNG, "png"), self.robin)
        real, preview, pictured = crypto.write_file, jobs.preview_path(self.pid, jid), []

        def failing(path, data):   # weakened: a disk that fails on the preview's write, which nothing real causes on demand
            if path == preview:
                pictured.append(self.pages(jid))
                raise OSError("stand-in: no space left")
            return real(path, data)
        with mock.patch.object(crypto, "write_file", failing):
            j = run(self.pid, jid)
        self.assertEqual(pictured, [[os.path.basename(jobs.page_path(self.pid, jid, 1))]], "written before the failure")
        self.assertEqual(j["state"], "failed")
        self.assertEqual(self.pages(jid), [])
        self.assertFalse(os.path.exists(preview))

    def test_a_save_removes_its_pictures(self):   # _save's path: a text PDF's read needs no decision
        with open(QUEST_PDF, "rb") as f:
            doc = stored(self.pid, f.read(), "pdf")
        with mock.patch.object(ocr, "TESSERACT", "off"):
            j = run(self.pid, start(self.pid, doc, self.robin))
        jid = j["id"]
        crypto.write_file(jobs.page_path(self.pid, jid, 1), SCAN_PNG)   # as if a page of it had been recognised
        self.assertEqual(save(self.pid, jid, self.robin)["state"], "done")
        self.assertEqual(self.pages(jid), [])

    def test_a_turned_jpeg_keeps_no_picture(self):
        exif = b"\xff\xd8\xff\xe1\x00\x22Exif\x00\x00MM\x00\x2a\x00\x00\x00\x08\x00\x01\x01\x12\x00\x03\x00\x00\x00\x01\x00\x06\x00\x00"
        self.assertIsNone(ocr_lines.picture("jpg", exif + b"\0" * 20))
        self.assertEqual(ocr_lines.picture("jpg", exif.replace(b"\x00\x06\x00\x00", b"\x00\x01\x00\x00") + b"\0" * 20)[0], "image/jpeg")
        little = b"\xff\xd8\xff\xe1\x00\x22Exif\x00\x00II\x2a\x00\x08\x00\x00\x00\x01\x00\x12\x01\x03\x00\x01\x00\x00\x00\x03\x00\x00\x00"
        self.assertIsNone(ocr_lines.picture("jpg", little + b"\0" * 20), "little-endian, turned 180")
        self.assertEqual(ocr_lines.picture("jpg", b"\xff\xd8\xff\xe0\x00\x04ab" + b"\0" * 20)[0], "image/jpeg", "no EXIF: kept")

    def test_a_cell_over_200_characters_is_a_line_not_read(self):   # preflight carried item 7
        got = scanned(long_name)
        self.assertNotIn(250, [len(r["name"]) for r in got["rows"]])
        self.assertEqual([(u["why"]["code"], u["text"][:7]) for u in got["unread"]], [("not_result", "G" * 7)])
        self.assertEqual(len(got["results"]), len(got["rows"]))
        long_name(self.words)
        control(tsv=tsv(self.words))
        _, j = self.scan()
        self.assertEqual(j["state"], "preview", j)
        self.assertEqual([u["why"]["code"] for u in j["scan"]["unread"]], ["not_result"])
        self.assertEqual(len(j["scan"]["rows"]), 19)

    def test_a_heading_over_200_characters_is_a_line_not_read(self):   # no section: the rows under it keep theirs
        def edit(lines):
            head = lines[at(lines, "COMPREHENSIVE")]
            lines.insert(at(lines, "SODIUM"), head[:len(head) - len(head.lstrip())] + "PANEL " + "X" * 244)
        for source, unread in (("ocr", [("not_result", "PANEL " + "X" * 244)]), ("layer", [])):
            got, _ = page1(edit, source)
            self.assertEqual(len(got["rows"]), 20, source)
            self.assertEqual({r["panel"] for r in got["rows"] if r["name"] == "SODIUM"}, {"COMPREHENSIVE METABOLIC PANEL"}, source)
            self.assertEqual([(u["why"]["code"], u["text"]) for u in got["unread"]], unread, source)


@unittest.skipUnless(TestClient, "no httpx here: the image runs RealTesseract and RealTesseractJob alone")   # weakened: the image has no httpx; it runs the real-Tesseract classes alone
class Route(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.uid, _, cls.other = ready()
        db = dbm.connect()
        cls.pid = prof.create_profile(db, "Robin's route copy (fictional)", owner_id=cls.uid["robin"])
        db.execute("INSERT INTO memberships(user_id, profile_id, role) VALUES(?, ?, 'viewer')", (cls.uid["kim"], cls.pid))
        db.close()
        cls.ctx = TestClient(main.app, base_url="http://testserver").__enter__()   # lifespan: the worker
        cls.robin, cls.kim, cls.lee = (cls.login(n) for n in ("robin", "kim", "lee"))

    @classmethod
    def tearDownClass(cls):
        cls.ctx.__exit__(None, None, None)

    @staticmethod
    def login(name):
        c = TestClient(main.app, base_url="http://testserver")
        r = c.post("/api/login", json={"username": name, "password": PW[name]}, headers=H)
        assert r.status_code == 200, r.text
        return c

    def url(self, doc, pid=None):
        return f"/api/profiles/{pid or self.pid}/documents/{doc}/read-results"

    def wait(self, jid):
        end = time.time() + 60
        while time.time() < end:
            j = self.robin.get(f"/api/profiles/{self.pid}/jobs/{jid}").json()
            if j["state"] not in ("queued", "running"):
                return j
            time.sleep(0.1)
        self.fail("the read didn't reach its review")

    def setUp(self):
        control(tsv=tsv(placed(generate.quest()[0])))

    def test_an_editor_starts_a_read_logged_as_opening_the_document(self):
        doc = stored(self.pid, SCAN_PNG, "png")
        opened = lambda: one("SELECT COUNT(*) FROM activity WHERE profile_id=? AND action='document'", self.pid)  # noqa: E731
        before = opened()
        r = self.robin.post(self.url(doc), headers=H)
        self.assertEqual(r.status_code, 202, r.text)
        self.assertEqual(set(r.json()), {"id"})
        j = self.wait(r.json()["id"])
        self.assertEqual((j["state"], j["importer"], j["counts"]["results"]), ("preview", "scan-labs", 20), j)
        self.assertEqual(opened(), before + 1)
        again = self.robin.post(self.url(doc), headers=H)
        self.assertEqual((again.status_code, again.json()["detail"]), (409, jobs.READING_ALREADY))

    def test_who_may_start_one(self):
        doc, page = stored(self.pid, SCAN_PNG, "png"), stored(self.pid, b"<p>A fictional letter</p>", "html")
        self.assertEqual(self.kim.post(self.url(doc), headers=H).status_code, 403)               # a viewer
        self.assertEqual(self.lee.post(self.url(doc), headers=H).status_code, 404)               # not shared with lee
        self.assertEqual(self.lee.post(self.url(doc, self.other), headers=H).status_code, 404)   # robin's document under lee's profile
        self.assertEqual(self.robin.post(self.url("no-such-document"), headers=H).status_code, 404)
        self.assertEqual(self.robin.post(self.url(page), headers=H).status_code, 400)
        self.assertEqual(self.robin.post(self.url(doc)).status_code, 403)                        # no X-Sanguity: main.guard


class Tolerant(unittest.TestCase):
    def test_lone_marks_go_and_columns_stay(self):
        self.assertEqual(scan_read.unstray("   ; GLUCOSE    ‘  88   65-99 mg/dL   AMD")[:2],
                         ("     GLUCOSE   88   65-99 mg/dL   AMD", [";", "‘"]))
        self.assertEqual(scan_read.unstray("   CREATININE   1.32 ; H   0.50-1.05 mg/dL   AMD")[0],
                         "   CREATININE   1.32 H   0.50-1.05 mg/dL   AMD")
        for keep in ("<100 mg/dL", "> OR = 60", "4.3", "43,", "4:3", "-", "1.32 H", "Page 1 of 2", "03/14/2026 / 08:32"):
            self.assertEqual(scan_read.unstray(keep)[:2], (keep, []), keep)

    def test_positions_map_back(self):
        line = "  ; ALBUMIN   4.3 :   3.6-5.1 g/dL   AMD"
        text, _, keep = scan_read.unstray(line)
        self.assertEqual("".join(line[i] for i in keep), text)

    def test_a_two_space_column_gap_stays_one(self):
        text = scan_read.unstray("GLUCOSE  ; 88   65-99 mg/dL   AMD")[0]
        self.assertEqual(text, "GLUCOSE  88   65-99 mg/dL   AMD")
        self.assertEqual(quest.row(re.split(r"\s{2,}", text.strip()))["value"], "88")

    def test_a_run_of_specks_is_one_gap(self):
        self.assertEqual(scan_read.unstray("A ; ; B")[0], "A B")
        self.assertEqual(scan_read.unstray("1.32 ; ; H")[0], "1.32 H")
        self.assertEqual(scan_read.unstray("A ; ; B")[1], [";", ";"])

    def test_a_line_of_specks_only_keeps_valid_positions(self):
        for line in (";", ".", "|", "; ;", "  ;  ", ""):
            text, _, keep = scan_read.unstray(line)
            self.assertEqual("".join(line[i] for i in keep), text, line)

    def test_every_leading_speck_is_indent(self):
        self.assertEqual(scan_read.unstray("; ; GLUCOSE   88")[0], "    GLUCOSE   88")

    def test_keep_maps_and_no_words_join(self):
        lines = [l for p in pdf_labs._pages("quest-report.pdf", QUEST_PDF) for l in p.split("\n")] + ["A ; ; B", "; ; X  ; Y", "X ;", "X  ;", "X ; ;", "a   ;  b", "a ;   b", ";"]
        for line in lines:
            text, _, keep = scan_read.unstray(line)
            self.assertEqual("".join(line[i] for i in keep), text, line)
            real = [t for t in line.split() if not re.fullmatch(r"[%s]{1,2}" % re.escape(scan_read.STRAY_CHARS), t)]
            self.assertEqual(text.split(), real, line)

    def test_the_header_matches_through_specks(self):
        self.assertTrue(quest.HEADER.match(scan_read.unstray("Test Name  ;  In Range   Out Of Range  | Reference Range   Lab")[0]))

    def test_a_glued_flag_is_split_and_said(self):
        t = scan_read.tolerant(quest)
        self.assertEqual(t.row(["HEMOGLOBIN", "1.4L", "11.7-15.5 g/dL", "AMD"]),
                         {"name": "HEMOGLOBIN", "value": "1.4", "flag": "L", "unit": "g/dL", "range": "11.7-15.5", "_glued": "1.4L"})
        self.assertEqual(t.row(["GLUCOSE", "88", "65-99 mg/dL", "AMD"]), quest.row(["GLUCOSE", "88", "65-99 mg/dL", "AMD"]))
        self.assertIsNone(t.row(["CALCIUM", "9.4X", "8.6-10.4 mg/dL", "AMD"]))
        self.assertIs(t.HEADER, quest.HEADER)

    def test_a_kept_gap_keeps_its_own_whitespace(self):
        for line in ("A\t; B", "A ;\t\tB", "A\u00a0; B", "GLUCOSE\t\t; 88   65-99 mg/dL   AMD"):
            text, removed, keep = scan_read.unstray(line)
            self.assertEqual(removed, [";"], line)
            self.assertEqual("".join(line[i] for i in keep), text, line)
            self.assertEqual(text.split(), [t for t in line.split() if t != ";"], line)


class Marks(unittest.TestCase):
    def test_a_clean_page_has_no_marks_and_nothing_unread(self):
        got = scanned()
        self.assertEqual([r for r in got["rows"] if r["checks"]], [])
        self.assertEqual(got["unread"], [])
        self.assertEqual(got["results"], [r for r in TRUTH[0] if r["name"] in PAGE1])

    def test_the_text_pdf_has_none_either(self):
        got = scan_read.read([pdf_labs._lines(t) for t in QUEST_PAGES], ["layer", "layer"], [None, None], quest)
        self.assertEqual((got["results"], got["unread"], [r for r in got["rows"] if r["checks"]]), (TRUTH[0], [], []))

    def test_a_lost_decimal_point_is_marked_and_kept_as_read(self):
        got = scanned(lambda ws: word(ws, "4.3", "POTASSIUM").update(text="43"))
        row = next(r for r in got["rows"] if r["name"] == "POTASSIUM")
        self.assertEqual((row["value"], [c["code"] for c in row["checks"]]), ("43", ["tenfold", "decimals", "flag"]))
        self.assertEqual(row["checks"][0]["words"],
                         'Read as "43", about ten times the printed range (3.5-5.3). A lost decimal point reads this way.')

    def test_a_glued_flag_and_a_missed_digit(self):
        got = scanned(glue_hemoglobin)
        row = next(r for r in got["rows"] if r["name"] == "HEMOGLOBIN")
        self.assertEqual((row["value"], row["flag"]), ("1.4", "L"))
        self.assertEqual(codes(got, "HEMOGLOBIN"), ["tenfold", "glued"])   # 1.4 is under 11.7-15.5, as "L" says: no flag mark

    def test_specks_mark_the_line_and_change_nothing(self):
        def speck(ws):
            v = word(ws, "88", "GLUCOSE")
            ws.append({**v, "text": ";", "left": v["left"] + v["width"] + 8, "width": 4, "conf": 30})
            h = next(w for w in ws if w["text"] == "Test")
            ws.append({**h, "text": "‘", "left": h["left"] + 200, "width": 4, "conf": 20})
        got = scanned(speck)
        self.assertEqual(len(got["results"]), 20)
        self.assertEqual(codes(got, "GLUCOSE"), ["stray"])
        self.assertEqual(next(r["value"] for r in got["rows"] if r["name"] == "GLUCOSE"), "88")

    def test_low_confidence_is_marked(self):
        got = scanned(lambda ws: word(ws, "22", "AST").update(conf=61))
        self.assertEqual(codes(got, "AST"), ["unsure"])
        self.assertEqual(next(r for r in got["rows"] if r["name"] == "AST")["checks"][0]["words"],
                         'Text recognition was unsure of "22" on this line.')

    def test_lines_not_read_are_listed(self):
        def hurt(ws):
            word(ws, "4.3", "ALBUMIN").update(text="4:3")
            word(ws, "88", "GLUCOSE").update(text="l")
        got = scanned(hurt)
        self.assertEqual([(u["why"]["code"], u["text"].split()[0]) for u in got["unread"]],
                         [("not_number", "GLUCOSE"), ("not_result", "ALBUMIN")])
        self.assertNotIn("GLUCOSE", [r["name"] for r in got["rows"]])
        self.assertEqual(got["unread"][0]["why"]["words"], 'Its value was read as "l", which isn\'t a number as printed.')

    def test_a_later_page_without_its_headings_is_listed_whole(self):
        p2 = [[l["text"] for l in ocr_lines.lines(placed(generate.quest()[1]))]]
        p2[0] = [t.replace("Test Name", "Tost Name") for t in p2[0]]
        p1 = [l["text"] for l in ocr_lines.lines(placed(generate.quest()[0]))]
        got = scan_read.read([p1, p2[0]], ["ocr", "ocr"], [None, None], quest)
        self.assertEqual({u["why"]["code"] for u in got["unread"] if u["page"] == 2}, {"no_table"})
        self.assertEqual(len([u for u in got["unread"] if u["page"] == 2]), len(p2[0]))

    def test_each_rows_place_and_value_span(self):
        ws = placed(generate.quest()[0])
        ls = ocr_lines.lines(ws)
        got = scanned()
        for r in got["rows"]:
            text = ls[r["line"] - 1]["text"]
            self.assertTrue(text.strip().startswith(r["name"]))
            self.assertEqual(text[r["span"][0]:r["span"][1]].split()[0], r["value"])

    def test_a_glued_flag_never_reaches_a_saved_row(self):
        got = scanned(glue_hemoglobin)
        self.assertEqual([r for r in got["results"] if "_glued" in r], [])
        hemo = next(r for r in got["results"] if r["name"] == "HEMOGLOBIN")
        self.assertEqual(set(hemo), {"name", "value", "flag", "unit", "range", "t", "panel"})
        self.assertEqual(next(c["words"] for r in got["rows"] if r["name"] == "HEMOGLOBIN" for c in r["checks"] if c["code"] == "glued"),
                         'The value and its flag were read run together ("1.4L").')
        data = pdf_labs._build([{"rel": "scan", "layout": quest, "results": got["results"], "meta": got["meta"], "digest": "0" * 16}], [])
        self.assertNotIn("_glued", json.dumps(data))
        self.assertIn(["HEMOGLOBIN", "1.4", "g/dL", "11.7-15.5", "L"], [row for d in data["details"].values() for row in d.get("rows", [])])

    def test_a_text_layer_row_carries_only_the_glued_mark(self):
        pages = [pdf_labs._lines(t) for t in QUEST_PAGES]
        line = next(i for i, t in enumerate(pages[0]) if t.strip().startswith("HEMOGLOBIN") and "11.4 L" in t)
        pages[0][line] = pages[0][line].replace("11.4 L", "1.4L  ")
        got = scan_read.read(pages, ["layer", "layer"], [None, None], quest)
        self.assertEqual(codes(got, "HEMOGLOBIN"), ["glued"])
        self.assertEqual([r for r in got["rows"] if r["checks"] and r["name"] != "HEMOGLOBIN"], [])
        self.assertEqual(got["unread"], [])
        self.assertEqual([r for r in got["results"] if "_glued" in r], [])

    def test_a_crafted_page_moves_no_line_and_reads_no_bad_mark(self):   # the author of an imported file
        ls = ocr_lines.lines(placed(generate.quest()[0]))
        texts = [l["text"] for l in ls]
        g = next(i for i, t in enumerate(texts) if t.strip().startswith("GLUCOSE"))
        texts[g] = texts[g].replace("GLUCOSE", "GLU\nCO\rSE")
        bad = [None] * len(texts)
        bad[g] = [[0, "x", 1], [True, 2, 3], [0, 1, float("nan")], [5, 10 ** 6, 1], [3, 1, 1], "x", [0, 3, "1"]]
        got = scan_read.read([texts], ["ocr"], [bad], quest)
        self.assertEqual(len(got["results"]), 20)
        for r in got["rows"]:
            self.assertEqual(texts[r["line"] - 1].replace("\n", " ").replace("\r", " ")[r["span"][0]:r["span"][1]], r["value"])
        self.assertEqual([r for r in got["rows"] if r["checks"]], [])
        self.assertEqual(scan_read.read("x", None, "junk", quest)["rows"], [])
        v = texts[g].index("88")
        bad[g] = [[0, 1, float("nan")], [v, v + 2, 30]]   # a NaN first hides no low confidence
        self.assertEqual(codes(scan_read.read([texts], ["ocr"], [bad], quest), "GLU CO SE"), ["unsure"])

    def test_a_line_of_many_specks_says_a_few(self):
        ws = placed(generate.quest()[0])
        v = word(ws, "88", "GLUCOSE")
        ws += [{**v, "text": ";", "left": v["left"] + v["width"] + 8 + 20 * k, "width": 4, "conf": 30} for k in range(9)]
        ls = ocr_lines.lines(ws)
        got = scan_read.read([[l["text"] for l in ls]], ["ocr"], [None], quest)
        self.assertEqual(next(c["words"] for r in got["rows"] if r["name"] == "GLUCOSE" for c in r["checks"]),
                         'Stray marks were read on this line (";", ";", ";", ";", ";" and 4 more). Specks on a page can hide a decimal point.')


def page1(edit, source="ocr"):
    """Page 1's recognised lines, changed by `edit(lines)`, read by scan_read as a `source` page (no marks)."""
    lines = [l["text"] for l in ocr_lines.lines(placed(generate.quest()[0]))]
    edit(lines)
    return scan_read.read([lines], [source], [None], quest), lines


def at(lines, start):   # the index of the line that starts (after its indent) with `start`
    return next(i for i, t in enumerate(lines) if t.strip().startswith(start))


def why(got):
    return [(u["why"]["code"], u["text"]) for u in got["unread"]]


class FixRound1(unittest.TestCase):
    """The review's probes (2026-12-12, rulings R1-R3): a value or a line with something on it never goes by unmarked."""

    def test_a_number_without_its_range_is_marked_norange(self):
        probe = "  POTASSIUM        43 H     mmol/L    AMD"
        def edit(lines):
            lines[at(lines, "POTASSIUM")] = probe
        got, _ = page1(edit)
        row = next(r for r in got["rows"] if r["name"] == "POTASSIUM")
        self.assertEqual((row["value"], row["flag"], row["range"], codes(got, "POTASSIUM")), ("43", "H", "", ["norange"]))
        self.assertEqual(row["checks"][0]["words"],
                         "Its range wasn't read, so the value couldn't be checked against it: compare it with the report.")
        self.assertEqual(codes(page1(edit, "layer")[0], "POTASSIUM"), [])

    def test_flag_and_decimals_need_a_range_read(self):
        for line in ("  POTASSIUM        43 H     AMD", "  POTASSIUM        4.312     AMD",
                     "  POTASSIUM        43 H     NON-REACTIVE    AMD", "  POTASSIUM        43     NON-REACTIVE    AMD",
                     "  POTASSIUM        4.312     NON-REACTIVE    AMD"):
            def edit(lines):
                lines[at(lines, "POTASSIUM")] = line
            got, _ = page1(edit)
            self.assertEqual(codes(got, "POTASSIUM"), ["norange"], line)

    def test_a_text_value_without_a_range_is_not_marked(self):
        def edit(lines):
            lines[at(lines, "POTASSIUM")] = "  POTASSIUM        NON-REACTIVE     AMD"
        got, _ = page1(edit)
        self.assertEqual(codes(got, "POTASSIUM"), [])
        self.assertEqual(next(r["value"] for r in got["rows"] if r["name"] == "POTASSIUM"), "NON-REACTIVE")

    def test_a_heading_with_digits_is_listed_and_names_no_panel(self):
        probe = "SODIUM 140 136-145 mmol/L AMD"
        def edit(lines):
            lines.insert(at(lines, "GLUCOSE") + 1, probe)
        got, lines = page1(edit)
        self.assertEqual(why(got), [("panel_digits", probe)])
        self.assertEqual(got["unread"][0]["line"], lines.index(probe) + 1)
        self.assertEqual(got["unread"][0]["why"]["words"],
                         "This line looks like a section heading but holds numbers: if it is a result, enter it.")
        self.assertEqual(next(r["panel"] for r in got["results"] if r["name"] == "UREA NITROGEN (BUN)"), "COMPREHENSIVE METABOLIC PANEL")
        self.assertEqual([r for r in got["results"] if r["panel"] == probe], [])
        layer = page1(edit, "layer")[0]   # a text layer as today: the line is the panel of the rows after it
        self.assertEqual((layer["unread"], next(r["panel"] for r in layer["results"] if r["name"] == "UREA NITROGEN (BUN)")), ([], probe))

    def test_a_heading_with_digits_in_a_word_names_its_panel_unlisted(self):
        def edit(lines):
            lines[at(lines, "COMPREHENSIVE METABOLIC PANEL")] = "CMP14+eGFR"
        got, _ = page1(edit)
        self.assertEqual(got["unread"], [])
        self.assertEqual({r["panel"] for r in got["results"] if r["name"] in ("GLUCOSE", "ALT")}, {"CMP14+eGFR"})

    def test_a_heading_with_a_whole_number_is_listed_and_names_its_panel(self):   # fix round 3: either reading is offered
        for name in ("GLUCOSE 88", "Lipid Panel 2"):
            def edit(lines):
                lines[at(lines, "COMPREHENSIVE METABOLIC PANEL")] = name
            got, lines = page1(edit)
            self.assertEqual(why(got), [("panel_digits", name)], name)
            self.assertEqual(got["unread"][0]["line"], lines.index(name) + 1, name)
            self.assertEqual({r["panel"] for r in got["results"] if r["name"] in ("GLUCOSE", "ALT")}, {name}, name)
            self.assertEqual(page1(edit, "layer")[0]["unread"], [], name)

    def test_a_heading_holding_a_decimal_or_a_range_is_listed(self):
        for probe in ("SODIUM 140 136-145 mmol/L AMD", "POTASSIUM 4.3", "GLUCOSE 65-99"):
            def edit(lines):
                lines.insert(at(lines, "GLUCOSE") + 1, probe)
            got, _ = page1(edit)
            self.assertEqual(why(got), [("panel_digits", probe)], probe)
            self.assertEqual(next(r["panel"] for r in got["results"] if r["name"] == "UREA NITROGEN (BUN)"),
                             "COMPREHENSIVE METABOLIC PANEL", probe)

    def test_a_heading_with_nothing_under_it_is_listed(self):
        def before_next(lines):
            lines.insert(at(lines, "CBC (INCLUDES"), "GLUCOSE")
        def at_page_end(lines):
            lines.insert(at(lines, "Page 1 of 2"), "GLUCOSE")
        for edit in (before_next, at_page_end):
            got, lines = page1(edit)
            self.assertEqual(why(got), [("panel_empty", "GLUCOSE")], edit.__name__)
            self.assertEqual(got["unread"][0]["line"], lines.index("GLUCOSE") + 1, edit.__name__)
            self.assertEqual(got["unread"][0]["why"]["words"], "Nothing was read under this heading: check the report for results here.")
            self.assertEqual(len(got["results"]), 20, edit.__name__)
            self.assertEqual(page1(edit, "layer")[0]["unread"], [], edit.__name__)

    def test_rows_without_a_date_read_are_each_listed(self):
        def edit(lines):
            i = at(lines, "Gender:")
            lines[i] = lines[i].replace("Collected:", "Col1ected:")
        got, lines = page1(edit)
        self.assertEqual((got["results"], got["rows"], got["problems"]["undated"]), ([], [], 20))
        self.assertEqual({u["why"]["code"] for u in got["unread"]}, {"undated"})
        self.assertEqual([u["line"] for u in got["unread"]],
                         [i + 1 for i, t in enumerate(lines) if t.startswith("  ") and t.rstrip().endswith("AMD")])
        self.assertEqual(got["unread"][0]["why"]["words"],
                         "We couldn't read when these results were collected: enter the date and the result.")
        layer = page1(edit, "layer")[0]
        self.assertEqual((layer["unread"], layer["problems"]["undated"]), ([], 20))



class FixRound4(unittest.TestCase):
    """The review's probes of round 3 (2026-12-13): a heading line holding a number by any reading is listed, and page 1
    with its table headings misread loses no line."""

    def heading(self, probe):   # probe inserted after GLUCOSE's row, where it is read as a heading
        def edit(lines):
            lines.insert(at(lines, "GLUCOSE") + 1, probe)
        got, lines = page1(edit)
        self.assertEqual(why(got), [("panel_digits", probe)], probe)
        self.assertEqual(got["unread"][0]["line"], lines.index(probe) + 1, probe)
        self.assertEqual(len(got["results"]), 20, probe)
        self.assertEqual(page1(edit, "layer")[0]["unread"], [], probe)
        return {r["panel"] for r in got["results"] if r["name"] in ("UREA NITROGEN (BUN)", "ALT")}

    def test_a_decimal_or_a_range_glued_in_a_token_is_listed_and_names_no_panel(self):
        for probe in ("A1C 5.7%", "GLUCOSE 65-99mg/dL", "GLUCOSE 88.", "GLUCOSE 88-", "TSH 2.1E"):
            self.assertEqual(self.heading(probe), {"COMPREHENSIVE METABOLIC PANEL"}, probe)

    def test_a_misread_zero_lists_the_line(self):   # "1O.4": an O read for a zero counts as a digit
        self.assertEqual(self.heading("GLUCOSE 1O.4"), {"COMPREHENSIVE METABOLIC PANEL"})

    def test_a_whole_number_glued_in_a_token_is_listed_and_names_its_panel(self):
        for probe in ("GLUCOSE 88mg/dL", "GLUCOSE 88H", "GLUCOSE (88)", "Na 140/"):
            self.assertEqual(self.heading(probe), {probe}, probe)

    def test_digits_inside_a_word_still_name_the_panel_unlisted(self):
        def edit(lines):
            lines.insert(at(lines, "GLUCOSE") + 1, "CMP14+eGFR")
        got, _ = page1(edit)
        self.assertEqual(got["unread"], [])
        self.assertEqual({r["panel"] for r in got["results"] if r["name"] in ("UREA NITROGEN (BUN)", "ALT")}, {"CMP14+eGFR"})

    def test_page_1_without_its_table_headings_lists_each_line_after_the_patient_block(self):
        def edit(lines):
            i = at(lines, "Test Name")
            lines[i] = lines[i].replace("Test Name", "Tesl Name")
        got, lines = page1(edit)
        first = at(lines, "Tesl Name")
        self.assertEqual(got["results"], [])
        self.assertEqual([(u["page"], u["line"], u["why"]["code"]) for u in got["unread"]],
                         [(1, i + 1, "no_table") for i in range(first, len(lines)) if lines[i].strip()])
        self.assertEqual([u["text"] for u in got["unread"]], [t.strip() for t in lines[first:] if t.strip()])
        self.assertEqual(sum(1 for u in got["unread"] if u["text"].endswith("AMD")), 20)
        self.assertEqual(got["unread"][0]["why"]["words"],
                         "The results table's headings weren't read on this page, so this line wasn't read as a result.")
        self.assertNotIn("Ordering Physician: LIN, AVERY", [u["text"] for u in got["unread"]])
        p2 = [l["text"] for l in ocr_lines.lines(placed(generate.quest()[1]))]
        two = scan_read.read([lines, p2], ["ocr", "ocr"], [None, None], quest)
        self.assertEqual([u["line"] for u in two["unread"] if u["page"] == 1], [u["line"] for u in got["unread"]])
        layer = page1(edit, "layer")[0]
        self.assertEqual((layer["results"], layer["unread"]), ([], []))


def both(edit1=None, edit2=None, source="ocr"):
    """Both pages' recognised lines, changed by `edit1(lines)` and `edit2(lines)`, read by scan_read as `source` pages."""
    pages = [[l["text"] for l in ocr_lines.lines(placed(p))] for p in generate.quest()]
    for edit, lines in ((edit1, pages[0]), (edit2, pages[1])):
        if edit:
            edit(lines)
    return scan_read.read(pages, [source, source], [None, None], quest), pages


class FixRound5(unittest.TestCase):
    """The final review's probes (2026-12-13, rulings R6 and R2's dash): a result outside the table on a scanned page is
    listed, never lost unseen, and a hyphenated name is a heading."""

    def outside(self, edit1, edit2, rows, listed):
        """Read with the edits as scanned and as text-layer pages: as scanned, `rows` results and exactly the `listed`
        [(page, text)] lines not read, each outside_table at its own line; as text, the same results and nothing listed."""
        got, pages = both(edit1, edit2)
        self.assertEqual(len(got["results"]), rows)
        self.assertEqual([(u["page"], u["text"]) for u in got["unread"]], listed)
        self.assertEqual({u["why"]["code"] for u in got["unread"]}, {"outside_table"} if listed else set())
        self.assertEqual([u["line"] for u in got["unread"]], [pages[p - 1].index(next(l for l in pages[p - 1] if l.strip() == t)) + 1 for p, t in listed])
        layer = both(edit1, edit2, "layer")[0]
        self.assertEqual((len(layer["results"]), layer["unread"]), (rows, []))
        return got

    def test_rows_after_an_end_line_are_listed(self):
        def edit(lines):
            lines.insert(at(lines, "SODIUM"), "  Performing Site:")
        p1 = [l["text"] for l in ocr_lines.lines(placed(generate.quest()[0]))]
        after = [(1, t.strip()) for t in p1[at(p1, "SODIUM"):] if t.strip().endswith("AMD")]
        got = self.outside(edit, None, 11, after)
        self.assertEqual(len(after), 16)
        self.assertEqual(got["unread"][0]["why"]["words"],
                         "This line is outside the results table, so it wasn't read as a result: if it is a result, enter it.")

    def test_a_row_above_the_headings_on_page_1_is_listed(self):
        def edit(lines):
            row = lines.pop(at(lines, "GLUCOSE"))
            lines.insert(at(lines, "Test Name"), row)
        p1 = [l["text"] for l in ocr_lines.lines(placed(generate.quest()[0]))]
        self.outside(edit, None, 26, [(1, p1[at(p1, "GLUCOSE")].strip())])

    def test_a_row_above_the_headings_on_page_2_is_listed(self):
        def edit(lines):
            row = lines.pop(at(lines, "TRIGLYCERIDES"))
            lines.insert(at(lines, "Test Name"), row)
            lines.insert(at(lines, "Quest"), "HEMOGLOBIN A1c 5.4 <5.7")
        p2 = [l["text"] for l in ocr_lines.lines(placed(generate.quest()[1]))]
        self.outside(None, edit, 26, [(2, "HEMOGLOBIN A1c 5.4 <5.7"), (2, p2[at(p2, "TRIGLYCERIDES")].strip())])

    def test_address_and_clia_lines_outside_the_table_stay_unlisted(self):
        def edit1(lines):
            lines.insert(at(lines, "Test Name"), "100 EXAMPLE WAY, NOWHERE, ST 00000    Suite 2-B")
        def edit2(lines):
            lines.insert(at(lines, "Test Name"), "Client #: 00000000    100 EXAMPLE WAY")
            lines.insert(at(lines, "Page 2 of 2"), "Laboratory Director: A. EXAMPLE, MD    CLIA: 05D0000000")
        self.outside(edit1, edit2, 27, [])

    def test_the_patient_block_on_page_1_stays_unlisted(self):   # its lines are above the table, and not results
        got, _ = both()
        self.assertEqual(got["unread"], [])

    def test_a_hyphenated_name_is_a_heading_unlisted(self):
        for name in ("25-HYDROXY VITAMIN D", "17-HYDROXYPROGESTERONE", "24-HOUR URINE"):
            def edit(lines):
                lines.insert(at(lines, "GLUCOSE") + 1, name)
            got, _ = page1(edit)
            self.assertEqual(got["unread"], [], name)
            self.assertEqual({r["panel"] for r in got["results"] if r["name"] in ("UREA NITROGEN (BUN)", "ALT")}, {name}, name)

    def test_a_long_dashed_line_outside_the_table_is_read_quickly(self):   # the author of an imported file
        def edit(lines):
            lines.insert(at(lines, "Test Name"), "1" + "-" * 100000 + "x " + "1-" * 50000 + "x")
        started = time.monotonic()
        got, _ = both(None, edit)
        self.assertLess(time.monotonic() - started, 2)
        self.assertEqual(len(got["results"]), 27)


class ShiftedDecimal(unittest.TestCase):
    """Ruling R7 (2026-12-13): on a scanned page a value with fewer decimal places than its range, or any against a range
    of whole numbers, is marked decimals, as a shifted decimal point reads; a text-layer row is not."""

    def probe(self, page, name, line):
        def edit(lines):
            lines[at(lines, name)] = line
        got = both(edit if page == 1 else None, edit if page == 2 else None)[0]
        layer = both(edit if page == 1 else None, edit if page == 2 else None, "layer")[0]
        self.assertEqual(codes(layer, name), [], line)
        return next(r["checks"] for r in got["rows"] if r["name"] == name)

    def test_each_probe_is_marked(self):
        for page, name, line, words in (
                (1, "CREATININE", "  CREATININE        13.2 H     0.50-1.05 mg/dL     AMD",
                 'Read as "13.2" with 1 decimal place, where the printed range (0.50-1.05) has 2.'),
                (1, "EGFR", "  EGFR        4.7 L     > OR = 60 mL/min/1.73m2     AMD",
                 'Read as "4.7" with 1 decimal place, where the printed range (> OR = 60) has none.'),
                (2, "TRIGLYCERIDES", "  TRIGLYCERIDES        9.6     <150 mg/dL     AMD",
                 'Read as "9.6" with 1 decimal place, where the printed range (<150) has none.')):
            checks = self.probe(page, name, line)
            self.assertIn({"code": "decimals", "words": words}, checks, line)

    def test_both_clean_pages_carry_no_mark(self):
        got = both()[0]
        self.assertEqual((len(got["rows"]), [r for r in got["rows"] if r["checks"]]), (27, []))

    def test_as_many_places_as_the_range_or_one_more_is_not_marked(self):
        for page, name, line in ((1, "CREATININE", "  CREATININE        1.32 H     0.50-1.05 mg/dL     AMD"),
                                 (1, "CREATININE", "  CREATININE        1.321 H     0.50-1.05 mg/dL     AMD"),
                                 (1, "EGFR", "  EGFR        47 L     > OR = 60 mL/min/1.73m2     AMD"),
                                 (2, "HEMOGLOBIN A1c", "HEMOGLOBIN A1c        5.4     <5.7 % of total Hgb     AMD")):
            self.assertNotIn("decimals", [c["code"] for c in self.probe(page, name, line)], line)


def truth_places():
    """Each page-1 TRUTH row's vertical centre on quest-scan.png, in pixels: its name cell at 200 dpi, turned 0.4 degrees
    clockwise about the page's middle as make_quest_scan.py turns it."""
    a, (cx, cy), out = math.radians(0.4), (850, 1100), {}
    for x, y, text, size, _ in generate.quest()[0]:
        if text in PAGE1:
            px, py = x * S, (792 - y) * S - size * 0.35 * S
            out[text] = cy + (px - cx) * math.sin(a) + (py - cy) * math.cos(a)
    return out


def accounted(page, got):
    """({name: "exact" | "marked" | "unread" | "LOST" | "WRONG"} for page 1's TRUTH rows, the read rows matched to none
    and carrying no mark): each TRUTH row is matched by place (15 px) to a read row or a line not read."""
    centre = lambda l: l["box"][1] + l["box"][3] / 2   # noqa: E731
    items = [("row", r, centre(page["lines"][r["line"] - 1])) for r in got["rows"]] + \
            [("unread", u, centre(page["lines"][u["line"] - 1])) for u in got["unread"]]
    key = lambda r: (r["name"], r["value"], r["flag"], r["unit"], r["range"])   # noqa: E731
    want = {r["name"]: key(r) for r in TRUTH[0] if r["name"] in PAGE1}
    out, used = {}, set()
    for name, y in truth_places().items():
        hit = min(items, key=lambda it: abs(it[2] - y), default=None)
        if not hit or abs(hit[2] - y) > 15:
            out[name] = "LOST"
            continue
        used.add(id(hit[1]))
        out[name] = "unread" if hit[0] == "unread" else "exact" if key(hit[1]) == want[name] else \
            "marked" if hit[1]["checks"] else "WRONG"
    extra = [r for k, r, _ in items if k == "row" and id(r) not in used and not r["checks"]]
    return out, extra


class GluedSpecks(unittest.TestCase):
    """A speck glued to a cell's word on a scanned page ("mmol/L:", "POTASSIUM.") is kept as read and marked stray, as a
    lone one is: the row is never saved changed and unmarked (CI's Tesseract lines, 2026-12-13)."""

    def test_a_speck_glued_to_a_unit_or_a_name_is_marked(self):
        for name, line, shown in (("SODIUM", "  SODIUM        140        135-146 mmol/L:     AMD", '":"'),
                                  ("POTASSIUM.", "  POTASSIUM.        4.3        3.5-5.3 mmol/L     AMD", '"."'),
                                  ("RED BLOOD CELL COUNT", "  RED BLOOD CELL COUNT   4.02   3.80-5.10 Million/uL.   AMD", '"."')):
            def edit(lines):
                lines[at(lines, name.rstrip("."))] = line
            got, _ = page1(edit)
            row = next(r for r in got["rows"] if r["name"] == name)
            self.assertEqual(row["checks"], [{"code": "stray", "words": f"Stray marks were read on this line ({shown}). "
                                                                       "Specks on a page can hide a decimal point."}], line)
            self.assertEqual(codes(page1(edit, "layer")[0], name), [], line)


class LabCodeAndMoreSpecks(unittest.TestCase):
    """The lead's ruling of 2026-12-13 (CI fix, round 2): on a scanned page, specks glued to the lab code's cell are
    dropped, as no row saves it, and «, » and © are stray marks; both are said in the stray mark. A text layer reads as
    before."""

    def test_specks_on_the_lab_code_or_a_lone_guillemet_or_copyright_sign(self):
        truth = {r["name"]: r for r in TRUTH[0] if r["name"] in PAGE1}
        for name, line, shown in (("AST", "  AST        22        10-35 U/L        AMD:", '":"'),
                                  ("AST", "  AST        22        10-35 U/L        AMD...", '"..."'),
                                  ("AST", "  AST        22        10-35 U/L        ‘AMD", '"‘"'),
                                  ("CARBON DIOXIDE", "  CARBON DIOXIDE        26        20-32 mmol/L        AMD »", '"»"'),
                                  ("CARBON DIOXIDE", "  CARBON DIOXIDE        26        20-32 mmol/L        AMD  ©,", '"©,"'),
                                  ("CARBON DIOXIDE", "  CARBON DIOXIDE    «    26        20-32 mmol/L        AMD", '"«"')):
            def edit(lines):
                lines[at(lines, name)] = line
            got, _ = page1(edit)
            self.assertEqual(next(r for r in got["results"] if r["name"] == name), truth[name], line)
            self.assertEqual(next(r["checks"] for r in got["rows"] if r["name"] == name),
                             [{"code": "stray", "words": f"Stray marks were read on this line ({shown}). "
                                                         "Specks on a page can hide a decimal point."}], line)
            self.assertEqual(got["unread"], [], line)
            layer = page1(edit, "layer")[0]
            self.assertEqual((len(layer["results"]), [c for r in layer["rows"] for c in r["checks"]]), (19, []), line)   # as before: not a row

    def test_a_lone_equals_sign_and_a_value_keep_their_marks(self):   # not specks: "> OR = 60" holds one, a value is never cut
        for name, line in (("WHITE BLOOD CELL COUNT", "  WHITE BLOOD CELL COUNT   6.1   3.8-10.8 Thousand/uL   =   AMD"),
                           ("PLATELET COUNT", "  PLATELET COUNT   245°   140-400 Thousand/uL   AMD")):
            def edit(lines):
                lines[at(lines, name)] = line
            got, _ = page1(edit)
            self.assertEqual([(u["why"]["code"], u["text"]) for u in got["unread"]], [("not_result", line.strip())], line)


class LooseHeading(unittest.TestCase):
    """The lead's ruling of 2026-12-13 (CI fix, round 2): a line at a section heading's place that can't be read ends
    the section before it, so the rows after it name no section rather than the wrong one, until the next heading."""

    def test_a_heading_not_read_names_no_section_for_the_rows_after_it(self):
        def edit(lines):
            lines[at(lines, "CBC (INCLUDES")] = "CBC (INCLUDES DIFF/PLT)                            ;                       a"
        got, pages = both(edit)
        cbc = {"WHITE BLOOD CELL COUNT", "RED BLOOD CELL COUNT", "HEMOGLOBIN", "HEMATOCRIT", "MCV", "PLATELET COUNT"}
        self.assertEqual({r["name"]: r["panel"] for r in got["results"] if r["name"] in cbc}, dict.fromkeys(cbc, ""))
        self.assertEqual({r["panel"] for r in got["results"] if r["name"] in ("GLUCOSE", "ALT")}, {"COMPREHENSIVE METABOLIC PANEL"})
        self.assertEqual({r["panel"] for r in got["results"] if r["name"] == "TRIGLYCERIDES"}, {"LIPID PANEL"})   # the next heading names its own
        self.assertEqual([(u["why"]["code"], u["text"].split()[0]) for u in got["unread"]], [("not_result", "CBC")])
        self.assertEqual([r["panel"] for r in got["results"]], [r["panel"] for r in got["rows"]])
        layer = both(edit, None, "layer")[0]   # a text layer as before
        self.assertEqual({r["panel"] for r in layer["results"] if r["name"] in cbc}, {"COMPREHENSIVE METABOLIC PANEL"})

    def test_a_row_not_read_keeps_the_section(self):   # indented under the heading, it is no heading's place
        def edit(lines):
            i = at(lines, "ALBUMIN")
            lines[i] = lines[i].replace("4.3", "4:3")
        got, _ = page1(edit)
        self.assertEqual({r["panel"] for r in got["results"] if r["name"] in ("ALKALINE PHOSPHATASE", "ALT")},
                         {"COMPREHENSIVE METABOLIC PANEL"})

    def test_on_the_lines_ci_read_no_cbc_row_is_under_the_metabolic_panel(self):
        with open(os.path.join(ROOT, "tests", "fixtures", "ocr", "quest-scan-tesseract-lines.json"), encoding="utf-8") as f:
            lines = json.load(f)
        got = scan_read.read([lines], ["ocr"], [None], quest)
        panels = {r["name"].rstrip("."): r["panel"] for r in got["rows"]}
        self.assertEqual({k: panels[k] for k in ("RED BLOOD CELL COUNT", "HEMATOCRIT", "MCV")},
                         dict.fromkeys(("RED BLOOD CELL COUNT", "HEMATOCRIT", "MCV"), ""))


def tesseract_lines():
    """quest-scan.png's page 1 as CI's real Tesseract read it (run 49048581640, 2026-12-13), read as a scanned page with
    every word at confidence 96 -> ({TRUTH name: "exact" | "marked" | "unread" | "LOST" | "WRONG"}, counts, the read
    rows on no TRUTH row's line and carrying no mark). A TRUTH row's line is the one line naming it as a whole word."""
    with open(os.path.join(ROOT, "tests", "fixtures", "ocr", "quest-scan-tesseract-lines.json"), encoding="utf-8") as f:
        lines = json.load(f)
    got = scan_read.read([lines], ["ocr"], [[[[m.start(), m.end(), 96] for m in re.finditer(r"\S+", t)] for t in lines]], quest)
    place = {}
    for name in PAGE1:
        hits = [i + 1 for i, t in enumerate(lines) if re.search(r"(?<![A-Z])" + re.escape(name) + r"(?![A-Za-z])", t)]
        assert len(hits) == 1, (name, hits)
        place[name] = hits[0]
    key = lambda r: (r["name"], r["value"], r["flag"], r["unit"], r["range"])   # noqa: E731
    want = {r["name"]: key(r) for r in TRUTH[0] if r["name"] in PAGE1}
    rows, unread = {r["line"]: r for r in got["rows"]}, {u["line"] for u in got["unread"]}
    seen = {name: "exact" if n in rows and key(rows[n]) == want[name] else "marked" if n in rows and rows[n]["checks"]
            else "WRONG" if n in rows else "unread" if n in unread else "LOST" for name, n in place.items()}
    counts = {k: sum(1 for v in seen.values() if v == k) for k in ("exact", "marked", "unread", "LOST", "WRONG")}
    return seen, counts, [r for r in got["rows"] if r["line"] not in place.values() and not r["checks"]]


class TesseractLines(unittest.TestCase):
    """The table headings CI's Tesseract read carry specks (":", ";", "In. Range", "‘Reference Range"): on a scanned
    page they are matched without the specks glued to a word's edge, so the page keeps its table (the lead's ruling of
    2026-12-13). Text-layer pages match exactly as before."""

    def test_the_lines_ci_read_are_read_with_nothing_lost_or_wrong(self):
        seen, counts, extra = tesseract_lines()
        print(f"\nCI lines: {counts}", file=sys.stderr)
        self.assertEqual((len(seen), sum(counts.values())), (20, 20))
        self.assertEqual((counts["LOST"], counts["WRONG"], extra), (0, 0, []), seen)
        self.assertGreaterEqual(counts["exact"] + counts["marked"], 14, seen)   # the owner's floor, 2026-12-13 (0 before the rulings)

    @unittest.expectedFailure   # weakened: owner accepted 14 of 20 on 2026-12-13; 15 is the goal
    def test_the_lines_ci_read_meet_the_owners_floor(self):
        seen, counts, _ = tesseract_lines()
        self.assertGreaterEqual(counts["exact"] + counts["marked"], 15, seen)   # the goal: an unexpected success says it's met

    def test_headings_with_specks_are_matched_on_a_scanned_page_only(self):
        ci = "Test Name      :                             In. Range         Out Of Range      ‘Reference Range  ;             Lab"
        def edit(lines):
            lines[at(lines, "Test Name")] = ci
            lines[at(lines, "CBC (INCLUDES")] = "‘CBC (INCLUDES DIFF/PLT)."
        got, _ = page1(edit)
        self.assertEqual((got["results"], got["unread"]), ([{**r, "panel": "CBC (INCLUDES DIFF/PLT)" if r["panel"].startswith("CBC") else r["panel"]}
                                                           for r in TRUTH[0] if r["name"] in PAGE1], []))
        layer = page1(edit, "layer")[0]
        self.assertEqual((layer["results"], layer["unread"]), ([], []))

    def test_a_note_ending_in_a_colon_is_no_section(self):   # as labcorp.PANEL says: "Please Note:" isn't a panel
        for note in ("Please Note:", "Comment:", "Fasting:", "Please Note:."):
            def edit(lines):
                lines.insert(at(lines, "SODIUM"), note)
            got, _ = page1(edit)
            self.assertEqual({r["panel"] for r in got["results"] if r["name"] in ("SODIUM", "ALT")}, {""}, note)
            self.assertEqual([(u["why"]["code"], u["text"]) for u in got["unread"]], [("not_result", note)], note)
            self.assertEqual({r["panel"] for r in page1(edit, "layer")[0]["results"] if r["name"] in ("SODIUM", "ALT")},
                             {"COMPREHENSIVE METABOLIC PANEL"}, note)

    def test_lines_the_layout_reads_for_itself_keep_their_specks(self):   # END, COLLECTED, PROVIDER are read as printed
        def edit(lines):
            lines[at(lines, "Ordering Physician")] = "Ordering Physician: LIN, AVERY."
            lines.insert(at(lines, "SODIUM"), "Performing Site:")
        got, _ = page1(edit)
        self.assertEqual(got["meta"]["provider"], "LIN, AVERY.")
        self.assertEqual((len(got["results"]), {u["why"]["code"] for u in got["unread"]}), (4, {"outside_table"}))

    def test_a_long_line_of_specks_is_read_quickly(self):   # the author of an imported file
        def edit(lines):
            lines.insert(at(lines, "GLUCOSE"), "A" + ".:" * 100000 + " " + "‘" * 100000 + "B" + " ." * 50000)
            lines.insert(at(lines, "GLUCOSE"), "A" + "." * 30000 + "B")   # a run between two words: tried once, where it starts
        started = time.monotonic()
        got, _ = page1(edit)
        self.assertLess(time.monotonic() - started, 2)
        self.assertEqual(len(got["results"]), 20)
        self.assertEqual(scan_read._EDGE_SPECK.sub("", "x ... y In. ‘Ref A.:B mmol/L:"), "x  y In Ref A.:B mmol/L")   # a lone run goes whole


@unittest.skipUnless(os.environ.get("SANGUITY_TEST_TESSERACT"), "SANGUITY_TEST_TESSERACT names no real tesseract")   # weakened: CI's Docker job only; the step greps it ran
class RealTesseract(unittest.TestCase):
    """The fictional noisy scanned Quest page read by a real Tesseract with the image's English, to the addendum's bar
    (section 6, the owner's decision of 2026-12-12): each of page 1's 20 results read exactly, read and marked, or listed
    as a line not read; none lost, none wrong and unmarked; at least 14 of the 20 read as rows (the owner accepted 14 on
    2026-12-13; 15 is the goal). Read as TesseractLines reads CI's saved lines: scan_read.read([texts], ["ocr"],
    [marks], quest)."""

    @classmethod
    def setUpClass(cls):   # Tesseract reads both formats once for both tests, all or nothing: a read that fails errs both
        for p in (mock.patch.object(ocr, "TESSERACT", os.environ["SANGUITY_TEST_TESSERACT"]),  # weakened: the image's real Tesseract
                  mock.patch.object(ocr, "TESSDATA", os.environ.get("SANGUITY_TEST_TESSDATA", "/usr/share/tessdata"))):  # weakened: the image's language data
            p.start()
            cls.addClassCleanup(p.stop)
        cls.read = cls.scanned()

    @classmethod
    def scanned(cls):
        """{ext: (seen, counts, extra, page, got)} for "png" and "pdf"."""
        out = {}
        png_path = os.path.join(ROOT, "tests", "fixtures", "ocr", "quest-scan.png")
        with open(png_path, "rb") as f:
            w, h, depth, ctype, rows = unpng(f.read(), any_filter=True)   # ImageMagick filters rows as it likes, png:compression-filter=0 or not
        assert (depth, ctype) == (8, 0), (depth, ctype)
        pdf = os.path.join(TMP, "quest-scan.pdf")
        generate.write(pdf, [], image=(w, h, b"".join(rows)))   # the same page as a scanner's PDF keeps it
        for path, ext in ((png_path, "png"), (pdf, "pdf")):
            page = ocr.layout(path, ext)["pages"][0]
            texts = [l["text"] for l in page["lines"]]
            marks = [[[*x["at"], x["conf"]] for x in l["words"]] for l in page["lines"]]
            got = scan_read.read([texts], ["ocr"], [marks], quest)
            seen, extra = accounted(page, got)
            counts = {k: sum(1 for v in seen.values() if v == k) for k in ("exact", "marked", "unread", "LOST", "WRONG")}
            print(f"\n{ext}: {counts}", file=sys.stderr)
            out[ext] = (seen, counts, extra, page, got)
        return out

    def test_the_scanned_report(self):
        self.assertEqual(sorted(self.read), ["pdf", "png"])   # both formats read and checked
        for ext, (seen, counts, extra, page, got) in self.read.items():
            texts = [l["text"] for l in page["lines"]]
            self.assertEqual((len(truth_places()), len(seen), sum(counts.values())), (20, 20, 20), ext)   # every truth row is placed and counted: the floor can't pass vacuously
            self.assertEqual((counts["LOST"], counts["WRONG"], extra), (0, 0, []), (ext, seen, texts))
            self.assertGreaterEqual(counts["exact"] + counts["marked"], 14, (ext, seen, texts))   # the owner's floor, 2026-12-13
            when = {r["t"] for r in TRUTH[0]}
            self.assertEqual((len(when), [r["t"] for r in got["results"]]), (1, [*when] * len(got["results"])), ext)   # every result keeps the collection date
            self.assertEqual((page["source"], page["picture"][0]), ("ocr", "image/png"), ext)
            self.assertTrue(all(0 <= l["conf"] <= 100 and len(l["box"]) == 4 for l in page["lines"]), ext)

    @unittest.expectedFailure   # weakened: owner accepted 14 of 20 on 2026-12-13; 15 is the goal
    def test_the_goal_of_15_read(self):
        for ext, (seen, counts, _, _, _) in self.read.items():
            self.assertGreaterEqual(counts["exact"] + counts["marked"], 15, (ext, seen))   # an unexpected success says it's met


@unittest.skipUnless(os.environ.get("SANGUITY_TEST_TESSERACT"), "SANGUITY_TEST_TESSERACT names no real tesseract")   # weakened: CI's Docker job only
class RealTesseractJob(unittest.TestCase):
    """The fictional noisy scanned page, a document, read as a job by the image's Tesseract to its review: every result
    of page 1 exact, marked or listed; every value to check; nothing saved before each is decided. Matching is by name or
    line text; RealTesseract holds the place-based bar."""

    def setUp(self):
        self.uid, self.pid, _ = ready()
        for p in (mock.patch.object(ocr, "TESSERACT", os.environ["SANGUITY_TEST_TESSERACT"]),  # weakened: the image's real Tesseract
                  mock.patch.object(ocr, "TESSDATA", os.environ.get("SANGUITY_TEST_TESSDATA", "/usr/share/tessdata")),  # weakened: the image's language data
                  mock.patch.object(jobs, "_q", None)):   # weakened: each job run here, in turn (run), not on the worker queue
            p.start()
            self.addCleanup(p.stop)

    def test_a_scanned_report_read_to_its_review(self):
        uid, pid = self.uid, self.pid
        with open(os.path.join(ROOT, "tests", "fixtures", "ocr", "quest-scan.png"), "rb") as f:
            doc = stored(pid, f.read(), "png")
        j = run(pid, start(pid, doc, uid["robin"]))
        self.assertEqual((j["state"], j["importer"]), ("preview", "scan-labs"), j)
        self.assertEqual({r["state"] for r in j["scan"]["rows"]} | {u["state"] for u in j["scan"]["unread"]}, {"to check"})
        whole = lambda n, text: re.search(r"(?<!\w)" + re.escape(n) + r"(?!\w)", text)
        # a speck glued to a name ("POTASSIUM.") is kept as read and marked stray (GluedSpecks): found by whole word
        lost = [n for n in PAGE1 if not any(whole(n, r["name"]) for r in j["scan"]["rows"])
                and not any(whole(n, u["text"]) for u in j["scan"]["unread"])]
        truth = {(t["name"], t["value"], t["flag"], t["unit"], t["range"]) for t in TRUTH[0]}
        wrong = [r for r in j["scan"]["rows"] if not r["checks"]
                 and (r["name"], r["value"], r["flag"], r["unit"], r["range"]) not in truth]
        self.assertEqual((lost, wrong), ([], []), j["scan"])
        db = dbm.connect()
        try:
            with self.assertRaises(jobs.Refused):
                jobs.confirm(db, pid, j["id"], uid["robin"])
        finally:
            db.close()


class RealTesseractHarness(unittest.TestCase):
    """RealTesseract's own harness, with a stand-in read: a format whose read fails fails the run, never leaving the
    other format checked alone (re-review of 3c5bc01d..b27baf1c)."""

    def test_a_failed_read_of_either_format_fails_the_run(self):
        page = {"lines": ocr_lines.lines(placed(generate.quest()[0], 0.4)), "source": "ocr", "picture": ("image/png", b"")}
        def layout(path, ext):
            if ext == "pdf":
                raise RuntimeError("the pdf read failed")
            return {"pages": [page]}
        case = type("Run", (RealTesseract,), {"__unittest_skip__": False})
        with mock.patch.dict(os.environ, {"SANGUITY_TEST_TESSERACT": "/nonexistent/tesseract"}), \
                mock.patch.object(ocr, "layout", layout):   # weakened: stand-in read, pdf failing
            result = unittest.TestResult()
            unittest.defaultTestLoader.loadTestsFromTestCase(case).run(result)
        self.assertTrue(result.errors or result.failures, (result.errors, result.failures, result.unexpectedSuccesses))


if __name__ == "__main__":
    unittest.main()
