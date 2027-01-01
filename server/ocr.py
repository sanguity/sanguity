"""Text recognition for scanned documents (#1129): the words of a scanned letter or report, read on this server by
Tesseract, so the Timeline's search and the command palette's find the document. Nothing leaves the machine. The
text kept is for finding a document, and for filing it (documents 4, #1402): the words a profile's document rules look
for, and, for a document added on Documents, a date, From and title suggested in its Inbox row, used only when a person
chooses Use these and kept only in its catalogue row, encrypted (docrules.py, docsuggest.py). It is never read for lab
values or anything else, and never shown as the document's data (the drawer has it behind "Text found by text
recognition", drawer.js). When a person asks for a
document's lab results, layout() reads its file again, with each line's place on the page, and keeps nothing.

What's read: a document of a type in TYPES, a PDF or a picture. A PDF page with text of its own (a text layer) is
read from that, never recognised; a page without has its picture recognised (the largest image on it). PDFs are
hostile input: each is opened by pypdf in a process of its own, with a memory limit, as importers/pdf_labs.py opens
them, which hands back each page's text, or its picture as an image Tesseract reads (JPEG, a fax's TIFF, PNM).
Tesseract is a program run with no shell, the picture on its standard input (nothing decrypted is written to disk),
at a lower priority and on one core, each run at most RUN_TIMEOUT. At most MAX_PAGES pages and MAX_SECONDS of a
document are read: what's left out is said.

When: a document added (profiles.index_documents wakes the thread once its import is saved), and every document there
was before, one at a time in the background (the pass: newest first, its progress in General → Text recognition,
status()); and the rules and suggestions due, a batch a turn (docrules.step). A row in document_text (schema 58) is a document read, or being read: a stop in the middle reads it again
at the next start, and one whose reading was begun TRIES times is marked failed, never tried again. One where no
text is found (a photo, a blank page) is marked so, and not read again either.

Languages: English is in the image (TESSDATA/eng.traineddata, from tessdata_fast). An admin adds others: a
.traineddata file they import (import_language: its name a language code, at most MAX_LANG_BYTES, its structure
checked, then a trial run on SAMPLE), or one downloaded from the tesseract-ocr project's tessdata_fast (download:
only while the install setting ocr.downloads is on, through net.py under outside.for_ocr's permit). They're kept in
DATA_DIR/languages/ (backed up: backup.CONTENTS). The install setting ocr.languages says which are used besides
English. Each run gets a folder of its own in the temporary folder with links to the files it uses.

  start(), stop(), wake()         the thread ("sanguity-ocr")
  status(db)                      what General → Text recognition shows
  search(db, pid, q)              the ids of pid's records whose documents' text has q (the Timeline's search: all
                                  of what's typed, in lower case)
  text_of(db, pid, doc)           a document's text and state, for its drawer
  read_picture(data)              the text of one picture read now and kept nowhere: an insurance card's photo, for
                                  the suggestions its dialog makes (#1168, insurance.from_text), with the same
                                  limits, languages and Tesseract run as a document's, one at a time
  layout(path, ext, codes)        a document read again now for its lines and their places, and its pages' pictures,
                                  kept nowhere; one at a time (#1672)

  python -m server.ocr check      recognises SAMPLE with the built-in English (CI's Docker jobs run it)
"""
import base64, collections, contextlib, io, json, logging, os, re, shutil, struct, subprocess, sys, tempfile, threading, time, unicodedata, urllib.parse
from typing import Callable

from . import config, crypto, db as dbm, doc_sha, docrules, documents, handed, net, ocr_lines, records, settings, updater

log = logging.getLogger("sanguity.ocr")

TESSERACT = os.environ.get("SANGUITY_TESSERACT", "tesseract")   # the program, or "off" for no text recognition
TESSDATA = os.environ.get("SANGUITY_TESSDATA", "/usr/share/tessdata")   # where the image keeps eng.traineddata
LANG_DIR = os.path.join(config.DATA_DIR, "languages")   # the languages an admin added
# tessdata_fast's files, at the commit the image's English is from (docker/app.Dockerfile)
DOWNLOAD = "https://raw.githubusercontent.com/tesseract-ocr/tessdata_fast/87416418657359cb625c412a48b6e1d6d41c29bd/"
PURPOSE = "Text recognition language"   # outside_contacts' purpose

TYPES = ("pdf", "png", "jpg", "jpeg", "gif", "tif", "tiff", "webp", "bmp")
MAX_PAGES = 100 if config.PHONE else 20   # pages read of one document (a phone reads its own person's alone, as many as a scan may have)
MAX_SECONDS = 300            # time spent on one document (a phone's: phone_words.SECONDS)
RUN_TIMEOUT = 120            # one Tesseract run (a page)
WORDS_SECONDS = 60           # the phone app's `words` stops after these, and says what it had by then
MAX_BYTES = 200 * config.MB  # a document bigger than this isn't read
MAX_PIXELS = 60_000_000      # a page's picture bigger than this isn't (an A4 page at 600 dpi is 35 million)
TIFF_ENTRIES = 1000          # a TIFF directory with more entries than this isn't a page (a scan's has a dozen or two)
GIF_BLOCKS = 1_000_000       # a GIF's blocks walked to measure its frames (encoders write 255 bytes a block: 255 MB)
MAX_CHARS = 200_000          # text kept of one document
LAYOUT_PSM = "6"             # Tesseract's page segmentation for layout(): one block of text, rows kept as rows
TSV_BYTES = 8 * config.MB    # a page's TSV longer than this isn't read (cut, it would lose the bottom rows silently)
PICTURES_BYTES = 100 * config.MB   # the page pictures layout() keeps of one document
LAYER_CHARS = 32             # a PDF page with this many letters and digits of its own is read from its text layer
MEMORY = 1024 * config.MB    # address-space limit of the PDF reader's process, where the system has one
TESSERACT_MEMORY = 1536 * config.MB   # ... and of each Tesseract run's
MAX_LANG_BYTES = 64 * config.MB   # a language file (tessdata_fast's are 1 to 13 MB; tessdata's largest about 50)
TRIES = 3 if config.PHONE else 2   # (a phone ends an app whenever it likes, so what stopped a reading is less often the file)
TICK = 600                   # seconds between looks for documents no one woke the thread for
MIN_QUERY = 3                # letters typed before documents are searched
LANG_FILE = re.compile(r"^([a-z_]{3,16})\.traineddata$")

# a line of text, "Scanned letter about zinnwaldite" (tests/fixtures/ocr/scan.png): what check() and a language's
# trial run recognise
SAMPLE = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAggAAAA8AQAAAAAr839cAAACfUlEQVRIx+3VPW7bMBQA4CczMDMYYscOgomiF3A3D0IItBdxe4Jk01BUChSYS4"
    "FciY6A6hoUdAGNGgS9PlKJIykBMgToUEhcLJP8ZL4fGfC9FyzCIizCIvzvQiZH9zXq5xv98lOn+n06E3oQ7xb4XBBivK+aC0k6FTqZvy2UIyF+"
    "IajibQFHgmrnQvpuQdWNMOKShpX2M2oTAzNXH9DyjLe8aLLUBCVNh1JoiK9W8WEbzAS/FmgYbhjqbAMsCwENy1jDHgWaXm/FEaIY4kME6UQQbi"
    "0HRvt4RgKQAIMQ2OBJYLDa8hCiPQkfZwJgXnDNClbwnOd4FFyEYs3p21t7skVDcchLNx3yzTbaJXFynahZRelalLzghaCBR6lFKI8CdZ03ReMF"
    "7adJUNGuI6FT06rmusLS7Za1E1QpQvWHSr3WT4Lw0xsu0Qs3/VRo2T323C2BlazxCHQKWJPAdFu230joB+H3SrbRJ6qoa5gKGFAsnfAAQMIdML"
    "EhCy0J2gud9MLdVwleOIAcCy2eBMIrQnYWWvUoxK8LaSUwcEseZO8EhWKjehLqs5B6IfsRcy98n9YkCffVcFCJLg4khE7QFMmydZFshkCbQ6yi"
    "LyTcvBC0HQ46zqZEcc6mfRTsPn0tm5066Qfa5fe7ijoLRU71VNgKT09C8muoqJmwYrd56LPJ6MLjmrK5pmxqlp2MOZkKMx+mwjY/99FuR8JuVp"
    "PUTxD4UA19IRj1BUUSXF9YsOmzABfUF8msLxAE9aYXjPC9KRnLthINuN60l2ehanq4oN5MIpi+q41qpfGvkUY19PNsmueWHmKvO9GJVjajBzKN"
    "jAqMLf96i7AIi/BPhL85jx5ryL0YWwAAAABJRU5ErkJggg==")
SAMPLE_WORDS = ("scanned", "letter")

# tessdata_fast's languages offered for download, by the name people know them by (its other files are scripts, old
# forms of a language and vertical text, which an admin can still import)
NAMES = {
    "afr": "Afrikaans", "ara": "Arabic", "aze": "Azerbaijani", "bel": "Belarusian", "ben": "Bengali", "bos": "Bosnian",
    "bul": "Bulgarian", "cat": "Catalan", "ces": "Czech", "chi_sim": "Chinese (simplified)", "chi_tra": "Chinese (traditional)",
    "cym": "Welsh", "dan": "Danish", "deu": "German", "ell": "Greek", "epo": "Esperanto", "est": "Estonian", "eus": "Basque",
    "fas": "Persian", "fil": "Filipino", "fin": "Finnish", "fra": "French", "gle": "Irish", "glg": "Galician",
    "guj": "Gujarati", "hat": "Haitian Creole", "heb": "Hebrew", "hin": "Hindi", "hrv": "Croatian", "hun": "Hungarian",
    "hye": "Armenian", "ind": "Indonesian", "isl": "Icelandic", "ita": "Italian", "jpn": "Japanese", "kan": "Kannada",
    "kat": "Georgian", "kaz": "Kazakh", "khm": "Khmer", "kor": "Korean", "lao": "Lao", "lat": "Latin", "lav": "Latvian",
    "lit": "Lithuanian", "mal": "Malayalam", "mar": "Marathi", "mkd": "Macedonian", "mlt": "Maltese", "msa": "Malay",
    "mya": "Burmese", "nep": "Nepali", "nld": "Dutch", "nor": "Norwegian", "pan": "Punjabi", "pol": "Polish",
    "por": "Portuguese", "pus": "Pashto", "ron": "Romanian", "rus": "Russian", "sin": "Sinhala", "slk": "Slovak",
    "slv": "Slovenian", "spa": "Spanish", "sqi": "Albanian", "srp": "Serbian (Cyrillic)", "srp_latn": "Serbian (Latin)",
    "swa": "Swahili", "swe": "Swedish", "tam": "Tamil", "tel": "Telugu", "tgk": "Tajik", "tha": "Thai", "tir": "Tigrinya",
    "tur": "Turkish", "uig": "Uyghur", "ukr": "Ukrainian", "urd": "Urdu", "uzb": "Uzbek", "vie": "Vietnamese",
    "yid": "Yiddish", "yor": "Yoruba"}


class LanguageError(ValueError):
    """A language file that wasn't added, and why, in plain words."""


class _OutOfTime(Exception):
    pass


class _Unreadable(Exception):
    pass


class _TooMuch(Exception):
    pass


# ---------------------------------------------------------------- Tesseract

def binary():
    """The Tesseract program, or None when there's none (or SANGUITY_TESSERACT=off)."""
    if not TESSERACT or TESSERACT == "off":
        return None
    return shutil.which(TESSERACT)


def available():
    return bool(binary()) and os.path.isfile(os.path.join(TESSDATA, "eng.traineddata"))


def _env():
    # one core (it's a background job), the C locale it wants for its numbers, and nothing else of the app's
    return {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "OMP_THREAD_LIMIT": "1", "LC_ALL": "C"}


def _file_of(code):
    return os.path.join(TESSDATA if code == "eng" else LANG_DIR, code + ".traineddata")


@contextlib.contextmanager
def _tessdata(codes, files=None):
    """A folder of its own with a link to each language's file (files: {code: path} to use instead)."""
    d = tempfile.mkdtemp(prefix="sanguity-ocr-")
    try:
        for c in codes:
            os.symlink(os.path.abspath((files or {}).get(c) or _file_of(c)), os.path.join(d, c + ".traineddata"))
        yield d
    finally:
        shutil.rmtree(d, ignore_errors=True)


def _limited():
    """(Run in the child before Tesseract starts) its address space capped, as the PDF reader's is."""
    try:
        import resource
        resource.setrlimit(resource.RLIMIT_AS, (TESSERACT_MEMORY, TESSERACT_MEMORY))
    except (ImportError, ValueError, OSError):
        pass


# no debug output, and no list of its settings, whatever a language file's own settings say: a second guard to _clean's.
# (It keeps debug_file off; a language's tessedit_write_params_to_file is acted on as the language loads, before
# the command line's settings, so only _clean taking it out stops that one.)
NO_FILES = ["-c", "debug_file=/dev/null", "-c", "tessedit_write_params_to_file="]


def _tesseract(image, folder, codes, deadline, dpi=None, page=None, tsv=False):
    """The text Tesseract finds in image (bytes of a picture it reads; page: one page of a TIFF of several); with tsv,
    its TSV of the words and their places, all of it. Raises _OutOfTime, _Unreadable, or _TooMuch (a TSV over
    TSV_BYTES)."""
    left = deadline - time.monotonic()
    if left < 1:
        raise _OutOfTime()
    cmd = [binary() or "tesseract", "stdin", "stdout", "--tessdata-dir", folder, "-l", "+".join(codes), *NO_FILES]
    if tsv:
        cmd += ["--psm", LAYOUT_PSM, "-c", "tessedit_create_tsv=1", "-c", "tessedit_create_txt=0"]
    if dpi:
        cmd += ["--dpi", str(int(dpi))]
    if page is not None:
        cmd += ["-c", f"tessedit_page_number={int(page)}"]
    if (nice := shutil.which("nice")):
        cmd = [nice, "-n", "10", *cmd]
    try:   # (preexec_fn only sets the limit: no lock or other thread's state is touched in the child)
        p = subprocess.run(cmd, input=image, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, cwd=folder, env=_env(),
                           timeout=min(RUN_TIMEOUT, left), preexec_fn=_limited if os.name == "posix" else None,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except subprocess.TimeoutExpired:
        raise _OutOfTime() from None
    except OSError:
        raise _Unreadable() from None
    if p.returncode != 0:
        raise _Unreadable()
    if tsv:   # (all of stdout is held before this check: bounded by the pixel cap and RUN_TIMEOUT)
        if len(p.stdout) > TSV_BYTES:
            raise _TooMuch()
        return p.stdout.decode("utf-8", "replace")
    return p.stdout[:MAX_CHARS * 4].decode("utf-8", "replace")


# ---------------------------------------------------------------- a picture's size, from its own header

# A PNM header: P1-P6, its width and height apart by whitespace or #comments, each running to its newline ("\n" only,
# as Leptonica reads it: ending one at "\r" too let "#x\r5 5 \n40000 40000" measure as 5x5 and pass MAX_PIXELS while
# Tesseract decoded 40000x40000). Each step starts with a different character (whitespace, #, a digit), so the pattern
# runs in linear time: "#[^\n]*\s+" let a comment end at any whitespace in it, which backtracked exponentially on a
# file of " #" repeated (a document's content is anyone's: an upload, a connected source's server).
_PNM = re.compile(rb"P[1-6]\s(?:\s|#[^\n]*\n)*(\d{1,9})\s(?:\s|#[^\n]*\n)*(\d{1,9})\s")


def dimensions(data):
    """[(width, height)] of each page of a picture, as its own header says (PNG, JPEG, GIF, BMP, WebP, PNM, TIFF), or
    None when it's none of those or its header can't be read: what Tesseract would decode, checked before it does."""
    try:
        if data[:8] == b"\x89PNG\r\n\x1a\n" and data[12:16] == b"IHDR":
            return [struct.unpack(">II", data[16:24])]
        if data[:2] == b"\xff\xd8":
            return _jpeg(data)
        if data[:6] in (b"GIF87a", b"GIF89a"):
            return _gif(data)
        if data[:2] == b"BM":
            w, h = struct.unpack("<ii", data[18:26])
            return [(abs(w), abs(h))]
        if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
            return _webp(data)
        if (m := _PNM.match(data[:512])):
            return [(int(m.group(1)), int(m.group(2)))]
        if data[:4] in (b"II*\x00", b"MM\x00*"):
            return _tiff(data)
    except (struct.error, ValueError, IndexError):
        pass
    return None


def _jpeg(data):
    i = 2
    while i + 9 < len(data):
        if data[i] != 0xFF:
            return None
        marker = data[i + 1]
        if marker == 0xFF:
            i += 1
        elif marker in (0x01, 0xD8) or 0xD0 <= marker <= 0xD7:
            i += 2
        elif 0xC0 <= marker <= 0xCF and marker not in (0xC4, 0xC8, 0xCC):   # a frame's start: its size
            h, w = struct.unpack(">HH", data[i + 5:i + 9])
            return [(w, h)]
        else:
            i += 2 + struct.unpack(">H", data[i + 2:i + 4])[0]
    return None


def _webp(data):
    kind = data[12:16]
    if kind == b"VP8X":
        return [(1 + int.from_bytes(data[24:27], "little"), 1 + int.from_bytes(data[27:30], "little"))]
    if kind == b"VP8L":
        b = int.from_bytes(data[21:25], "little")
        return [((b & 0x3FFF) + 1, ((b >> 14) & 0x3FFF) + 1)]
    if kind == b"VP8 ":
        w, h = struct.unpack("<HH", data[26:30])
        return [(w & 0x3FFF, h & 0x3FFF)]
    return None


def _gif(data):
    """Its frames stacked as one picture as wide as the widest, each frame the larger of its logical screen and its
    image (#1477: giflib reads every frame and holds them all at once, and Leptonica sizes by the image), so its
    pixels are all its frames' together; walked past colour tables, extensions and image data to the trailer. None
    with no frame, or frames that can't all be walked (cut short, or more than GIF_BLOCKS blocks, frames and
    extensions counted too)."""
    screen, packed = struct.unpack("<HH", data[6:10]), data[10]
    i = 13 + (3 << ((packed & 7) + 1) if packed & 0x80 else 0)
    wide, pixels, frames, blocks = 0, 0, 0, 0
    while data[i] != 0x3B:   # the trailer
        blocks += 1
        if blocks > GIF_BLOCKS:
            return None
        if data[i] == 0x2C:   # an image: its size, its own colour table, then the LZW code size before its data
            w, h = struct.unpack("<HH", data[i + 5:i + 9])
            w, h = max(screen[0], w), max(screen[1], h)
            wide, pixels, frames = max(wide, w), pixels + w * h, frames + 1
            i += 10 + (3 << ((data[i + 9] & 7) + 1) if data[i + 9] & 0x80 else 0) + 1
        elif data[i] == 0x21:   # an extension: its label, then its data
            i += 2
        else:
            return None
        while data[i]:   # sub-blocks of a length byte each, to an empty one
            blocks += 1
            if blocks > GIF_BLOCKS:
                return None
            i += 1 + data[i]
        i += 1
    if not frames:
        return None
    return [(wide, -(-pixels // wide) if wide else 0)]


def _tiff(data):
    """Each page's size, from its image file directory (ImageWidth, ImageLength), as libtiff reads them (#1477): the
    first of a tag given twice, SHORT or LONG alone; None for a directory without both, or crowded. Walks MAX_PAGES + 1
    directories at most: one past MAX_PAGES says there are more than that."""
    e = "<" if data[:2] == b"II" else ">"
    at, out, seen = struct.unpack(e + "I", data[4:8])[0], [], set()
    while at and at not in seen and len(out) <= MAX_PAGES:
        seen.add(at)
        n = struct.unpack(e + "H", data[at:at + 2])[0]
        if n > TIFF_ENTRIES:
            return None
        size = {}
        for k in range(n):
            tag, kind = struct.unpack(e + "HH", data[at + 2 + 12 * k:at + 6 + 12 * k])
            if tag in (256, 257) and tag not in size:
                if kind not in (3, 4):
                    return None
                value = data[at + 10 + 12 * k:at + 14 + 12 * k]
                size[tag] = struct.unpack(e + "H", value[:2])[0] if kind == 3 else struct.unpack(e + "I", value)[0]
        if len(size) < 2:
            return None
        out.append((size[256], size[257]))
        at = struct.unpack(e + "I", data[at + 2 + 12 * n:at + 6 + 12 * n])[0]
    return out or None


# ---------------------------------------------------------------- a PDF's pages, in a process of its own

# python -I -B -c _PDF_READER max_pages memory max_chars layer_chars max_pixels mode, the PDF on its standard input. It
# writes one JSON line {"count": pages} (or {"error": "encrypted" | "unreadable" | "nopypdf"}), then one per page read:
# {"page", "text"}, {"page", "image": "jpg" | "tif" | "pbm" | "pgm" | "ppm", "dpi", "size"} followed by size bytes of
# the picture, or {"page", "none": why}. mode "layout" has the text of each page in pypdf's layout mode, else plain.
_PDF_READER = r"""
import io, json, re, sys
try:
    import resource
    resource.setrlimit(resource.RLIMIT_AS, (int(sys.argv[2]), int(sys.argv[2])))
except Exception:
    pass
out = sys.stdout.buffer
def say(h, payload=b""):
    if payload:
        h["size"] = len(payload)
    out.write(json.dumps(h).encode() + b"\n" + payload)
    out.flush()
try:
    import pypdf
except ImportError:
    say({"error": "nopypdf"}); sys.exit(0)
import logging
logging.disable(logging.CRITICAL)
max_pages, max_chars, layer, max_px = int(sys.argv[1]), int(sys.argv[3]), int(sys.argv[4]), int(sys.argv[5])
layout = len(sys.argv) > 6 and sys.argv[6] == "layout"
try:
    r = pypdf.PdfReader(io.BytesIO(sys.stdin.buffer.read()))
    if r.is_encrypted and not r.decrypt(""):
        say({"error": "encrypted"}); sys.exit(0)
    n = len(r.pages)
except Exception:
    say({"error": "unreadable"}); sys.exit(0)
say({"count": n})
INVERT = bytes(255 - i for i in range(256))
def obj(x):
    return x.get_object() if hasattr(x, "get_object") else x
def space(cs):
    # (components, a palette as a 256-byte grey table, or None) of an image's colour space; (0, None): not read
    cs = obj(cs)
    if isinstance(cs, list) and cs:
        kind = str(obj(cs[0]))
        if kind == "/ICCBased":
            return int(obj(obj(cs[1]).get("/N", 0))), None
        if kind in ("/CalGray", "/CalRGB"):
            return (1 if kind == "/CalGray" else 3), None
        if kind == "/Indexed" and len(cs) == 4:
            base, _ = space(cs[1])
            hival, look = int(obj(cs[2])), obj(cs[3])
            look = look.get_data() if hasattr(look, "get_data") else getattr(look, "original_bytes", None) or bytes(look)
            if base not in (1, 3):
                return 0, None
            grey = []
            for i in range(256):
                e = look[min(i, hival) * base:min(i, hival) * base + base]
                grey.append(0 if len(e) < base else e[0] if base == 1 else (299 * e[0] + 587 * e[1] + 114 * e[2]) // 1000)
            return 1, bytes(grey)
        return 0, None
    return {"/DeviceGray": 1, "/DeviceRGB": 3, "/G": 1, "/RGB": 3}.get(str(cs), 0), None
def picture(page):
    res = obj(page.get("/Resources"))
    xo = obj(res.get("/XObject")) if res else None
    best = None
    for k in (xo or {}):
        x = obj(xo[k])
        if str(x.get("/Subtype")) != "/Image":
            continue
        w, h = int(obj(x.get("/Width", 0))), int(obj(x.get("/Height", 0)))
        if w > 0 and h > 0 and (best is None or w * h > best[0]):
            best = (w * h, x, w, h)
    if best is None:
        return "no picture"
    _, x, w, h = best
    if w * h > max_px:
        return "too big"
    f = obj(x.get("/Filter"))
    f = str(obj(f[-1])) if isinstance(f, list) and f else str(f) if f else ""
    box = page.mediabox
    across = float(box.height if int(obj(page.get("/Rotate", 0)) or 0) % 180 else box.width) or 612.0
    dpi = max(70, min(1200, round(w / (across / 72))))
    if f in ("/DCTDecode", "/DCT"):
        return "jpg", x.get_data(), dpi
    if f in ("/CCITTFaxDecode", "/CCF"):
        return "tif", x.get_data(), dpi
    if f in ("/JPXDecode", "/JBIG2Decode"):
        return "not a kind read"
    raw = x.get_data()
    mask = bool(obj(x.get("/ImageMask", False)))
    bpc = 1 if mask else int(obj(x.get("/BitsPerComponent", 8)))
    n, grey = (1, None) if mask else space(x.get("/ColorSpace"))
    decode = [float(obj(v)) for v in obj(x.get("/Decode") or [])]
    flipped = decode[:2] == [1.0, 0.0]
    if n == 1 and bpc == 1 and grey is None:   # a PDF's 0 is black (an image mask's 0 paints), a PBM's 1
        need = (w + 7) // 8 * h
        return ("pbm", b"P4\n%d %d\n" % (w, h) + (raw[:need] if flipped else raw[:need].translate(INVERT)), dpi) if len(raw) >= need else "short"
    if bpc != 8:
        return "not a kind read"
    if grey is not None or n == 1:
        need = w * h
        if len(raw) < need:
            return "short"
        px = raw[:need].translate(grey) if grey is not None else raw[:need].translate(INVERT) if flipped else raw[:need]
        return "pgm", b"P5\n%d %d\n255\n" % (w, h) + px, dpi
    if n == 3 and len(raw) >= w * h * 3:
        return "ppm", b"P6\n%d %d\n255\n" % (w, h) + raw[:w * h * 3], dpi
    return "not a kind read"
for i in range(min(n, max_pages)):
    try:
        page = r.pages[i]
        try:
            text = (page.extract_text(extraction_mode="layout") if layout else page.extract_text()) or ""
        except Exception:
            text = ""
        if len(re.findall(r"\w", text)) >= layer:
            if layout and len(text) > max_chars:   # cut, its bottom rows would be lost without a word
                say({"page": i, "none": "words"})
                continue
            say({"page": i, "text": text[:max_chars]})
            continue
        got = picture(page)
        if isinstance(got, str):
            say({"page": i, "none": got})
        else:
            say({"page": i, "image": got[0], "dpi": got[2]}, got[1])
    except MemoryError:
        say({"page": i, "none": "memory"}); break
    except Exception:
        say({"page": i, "none": "unreadable"})
"""


def _pdf_pages(data, deadline, mode="plain"):
    """(header, picture bytes) for each page the reader sends, as it sends them; it's stopped at the deadline. mode
    "layout": a page's text as pypdf lays it out, its lines' columns kept."""
    p = subprocess.Popen([sys.executable, "-I", "-B", "-c", _PDF_READER, str(MAX_PAGES), str(MEMORY), str(MAX_CHARS),
                          str(LAYER_CHARS), str(MAX_PIXELS), mode], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                         stderr=subprocess.DEVNULL, env=_env(), creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    stop = threading.Timer(max(1.0, deadline - time.monotonic()), p.kill)
    stop.start()
    feed = threading.Thread(target=_feed, args=(p.stdin, data), daemon=True)
    feed.start()
    try:
        while True:
            line = p.stdout.readline(4 * MAX_CHARS + 4096)
            if not line.endswith(b"\n"):
                return
            h = json.loads(line)
            size = int(h.get("size") or 0)
            if size < 0 or size > 4 * MAX_PIXELS:
                return
            payload = p.stdout.read(size) if size else b""
            if len(payload) < size:
                return
            yield h, payload
    finally:
        stop.cancel()
        if p.poll() is None:
            p.kill()
        p.wait()
        p.stdout.close()


def pdf_count(data, seconds=60):
    """A PDF's page count from the reader child's first line, or "encrypted", "unreadable" or "nopypdf" as it says;
    "unreadable" too when it says nothing in time. The child is stopped after that line: no page is read or rendered
    (documents 2, #1400: an added PDF is checked in a process of its own, as one read here is). In phone mode the phone
    app's reader counts them (counting): a ValueError in its words when it couldn't read the file, or didn't start or was
    stopped (sandbox.NoReader, Stopped), never "unreadable" for those."""
    if config.PHONE:
        return _counted_apart(data, seconds)
    pages = _pdf_pages(data, time.monotonic() + seconds)
    try:
        for h, _ in pages:
            n = h.get("count")
            if type(n) is int and n >= 0:
                return n
            return h["error"] if h.get("error") in ("encrypted", "nopypdf") else "unreadable"
        return "unreadable"
    except (ValueError, OSError):   # a line that isn't JSON, or the pipe gone
        return "unreadable"
    finally:
        pages.close()


def _counted_apart(data, seconds):
    from . import sandbox
    with sandbox.nameless() as (f, fd):
        f.write(data)
        f.close()
        try:
            n = sandbox.run("server.ocr:counting", handed.Handed(fd, 0, len(data), "document.pdf"), seconds=seconds)
        except (sandbox.Refused, sandbox.Crashed):
            return "unreadable"
    return n if type(n) is int and n >= 0 or n in ("encrypted", "nopypdf") else "unreadable"


def counting(send, file):
    """In the phone app's reader: a PDF's page count, or why there's none, as _PDF_READER's first line has it."""
    r = _opened_pdf(file)
    return r if isinstance(r, str) else len(r.pages)


def _opened_pdf(file):
    """pypdf's reader of a PDF, or why there's none."""
    try:
        import pypdf
    except ImportError:
        return "nopypdf"
    logging.getLogger("pypdf").setLevel(logging.CRITICAL + 1)   # its warnings can quote the file
    with file.open() as f:
        raw = f.read()
    try:
        r = pypdf.PdfReader(io.BytesIO(raw))
        if r.is_encrypted and not r.decrypt(""):
            return "encrypted"
        len(r.pages)   # (where a damaged one shows)
        return r
    except MemoryError:
        raise
    except Exception:   # weakened: as in _PDF_READER, whatever pypdf raises on a damaged or crafted PDF, it's said to be that
        return "unreadable"


# Set by the phone app where a file is read, its reader on Android: a page of a document as a picture, drawn by the phone's
# own code. Given the file, whose name says its type, the page from 0 and the width in pixels, it returns a PNG; ValueError
# for a file or a page it can't draw.
picture_of: Callable[[handed.Handed, int, int], bytes] | None = None


# Set by the phone app in the same place: the words in a picture, "" for none, in whatever languages the phone reads. ValueError
# for one it can't read. kind: "jpg", "png" or "gray" (data: a byte for each pixel, 0 black); turn: how far clockwise it has to
# be turned to stand upright, 0, 90, 180 or 270 (what a JPEG itself says of that isn't looked at).
words: Callable[["Picture"], str] | None = None
Picture = collections.namedtuple("Picture", "kind data width height turn")
DRAWN_DPI, DRAWN_MOST = 300, 4096   # a page drawn to be read: so fine, and at most so many pixels wide


def counted(send, file):
    """In the phone app's reader: how many pages a document has, as counting says it; None for a picture of more pages than
    are walked, or one that can't be read."""
    if file.name.endswith(".pdf"):
        return counting(send, file)
    with file.open() as f:
        n = len(dimensions(f.read()) or ())
    return n if 0 < n <= MAX_PAGES else None


def drawn(send, file, page, width):
    """In the phone app's reader: a page as picture_of draws it, sent as it is (phone_documents.py checks it). A ValueError of
    its own says that it can't draw this one; said again here without its words, as only the engine's own errors are passed
    on as said (reader._serve)."""
    if picture_of is None:
        raise ValueError("there's nothing here to draw a page with")
    try:
        png = picture_of(file, page, width)
    except ValueError:
        raise ValueError("this can't be drawn") from None
    if not isinstance(png, (bytes, bytearray, memoryview)):
        raise TypeError("a page's picture is bytes")
    send(png)


class _NoWords(Exception):
    pass


def read_handed(send, file, ext, codes=("eng",), first=0, seconds=MAX_SECONDS, chars=MAX_CHARS):
    """In the phone app's reader: what a document says, by `words` and `picture_of`, each page sent as soon as it's read, from page
    `first` (from 0): {"page", "of": "pages" as below, "text", "seen": whether it was read off a picture, "whole": False where its words, or
    the last of them, couldn't be read; True for a page that has none}, and before the first, of a kind that can have more than one,
    {"of"} alone, so that's known whatever that page does. Then {"state": "read", "pages": as read() has it,
    "capped"}, or why not as read() says it. phone_words.py puts read()'s answer together, over as many goes as it takes.
    seconds, chars: what's left of the time and the text one document may have. The rules are read()'s: a PDF page with words of
    its own is read from those. A page whose picture isn't a JPEG on its own is drawn. {"state": "off"} from the first page that
    there's nothing here to read with. codes is what's noted of the languages; the phone's own code picks them."""
    deadline = time.monotonic() + seconds
    got = _handed_pdf(file, deadline) if ext == "pdf" else _handed_picture(file, deadline)
    if isinstance(got, dict):
        return got
    count, said, page = got
    if ext in ("pdf", "tif", "tiff"):
        send({"of": said})
    capped = None
    for i in range(first, min(count, MAX_PAGES)):
        try:
            if time.monotonic() >= deadline:
                raise _OutOfTime()
            text, seen, whole = page(i)
        except _NoWords:
            return {"state": "off"}
        except _OutOfTime:
            capped = "time"
            break
        except _Unreadable:
            if said is None and count == 1:
                return {"state": "failed", "why": "unreadable"}
            text, seen, whole = "", False, False
        text = text.strip()[:chars]
        chars -= len(text)
        send({"page": i, "of": said, "text": text, "seen": seen, "whole": whole})
    if capped and said is None and count == 1:
        return {"state": "failed", "why": "time"}
    return {"state": "read", "pages": said, "capped": capped or ("pages" if count > MAX_PAGES else None)}


def _plain(text):
    """Without control characters, but for line breaks, and with nothing UTF-8 can't write."""
    return re.sub(r"[\x00-\x09\x0b-\x1f\x7f-\x9f]", " ", re.sub(r"\r\n?|\f", "\n", crypto.mended(text)))


def _words_on(pictures, deadline):
    """The words of a page, and whether that's all of them: of the first of pictures (functions, each making a Picture of it) that can be read."""
    if words is None:
        raise _NoWords()
    for picture in pictures:
        if time.monotonic() >= deadline:
            raise _OutOfTime()
        began = time.monotonic()
        try:
            said = words(picture())
        except ValueError:   # not a kind the phone reads: the next way
            continue
        if not isinstance(said, str):
            raise TypeError("a picture's words are text")
        return _plain(said), time.monotonic() - began < WORDS_SECONDS
    raise _Unreadable()


def _off(pictures, deadline):
    said, whole = _words_on(pictures, deadline)
    return said, True, whole


def _drawn_to_read(file, page, width):
    if picture_of is None:
        raise ValueError("there's nothing here to draw a page with")
    png = bytes(picture_of(file, page, int(max(1, min(width, DRAWN_MOST)))))
    size = dimensions(png)
    if not size or png[:8] != b"\x89PNG\r\n\x1a\n":
        raise ValueError("not a picture")
    return Picture("png", png, *size[0], 0)


def _handed_picture(file, deadline):
    """(how many pages it has, how many it's said to have, page(i): its text, whether that was read off a picture, and
    whether it's all of it), or why
    it isn't read."""
    with file.open() as f:
        data = f.read()
    sizes = dimensions(data)
    if not sizes:
        return {"state": "failed", "why": "unreadable"}
    if any(w * h > MAX_PIXELS for w, h in sizes[:MAX_PAGES]):
        return {"state": "failed", "why": "too_big"}
    kind = "jpg" if data[:2] == b"\xff\xd8" else "png" if data[:8] == b"\x89PNG\r\n\x1a\n" else None
    ways = []
    if kind:
        from . import journal_photos
        turn = journal_photos.ROTATE.get(journal_photos.orientation(data), 0)
        ways.append(lambda: Picture(kind, data, *sizes[0], turn))
    if len(sizes) == 1:
        return 1, None, lambda i: _off([*ways, lambda: _drawn_to_read(file, 0, sizes[0][0])], deadline)
    return (len(sizes), None if len(sizes) > MAX_PAGES else len(sizes),
            lambda i: _off([lambda: _drawn_to_read(file, i, sizes[i][0])], deadline))


def _handed_pdf(file, deadline):
    """As _handed_picture."""
    r = _opened_pdf(file)
    if isinstance(r, str):
        return {"state": "failed", "why": r}

    def page(i):
        lost = False
        try:
            its = r.pages[i]
            try:
                text = its.extract_text() or ""
            except MemoryError:
                raise
            except Exception:   # weakened: as in _PDF_READER, a page whose text can't be taken out may still have a picture
                text, lost = "", True
            if len(re.findall(r"\w", text)) >= LAYER_CHARS:
                return _plain(text[:MAX_CHARS]), False, True
            ways = _pictures_of(its, file, i)
        except MemoryError:
            raise
        except Exception:   # weakened: as in _PDF_READER, whatever pypdf raises on a damaged page, the others are still read
            raise _Unreadable() from None
        return _off(ways, deadline) if ways else ("", False, not lost)
    return len(r.pages), len(r.pages), page


def _pictures_of(page, file, i):
    """The ways to see page i of a PDF (_words_on): its JPEG as it is, where that's all there is on it, then the page drawn; none
    where it holds no picture."""
    def got(x):
        return x.get_object() if hasattr(x, "get_object") else x
    held = got((got(page.get("/Resources")) or {}).get("/XObject")) or {}
    seen = [x for x in map(got, held.values()) if str(x.get("/Subtype")) in ("/Image", "/Form")]
    if not seen:
        return []
    turn = int(got(page.get("/Rotate", 0)) or 0) % 360
    across = float(page.mediabox.height if turn % 180 else page.mediabox.width) or 612.0
    ways = [lambda: _drawn_to_read(file, i, across / 72 * DRAWN_DPI)]
    how = got(seen[0].get("/Filter"))
    how = [str(got(f)) for f in how] if isinstance(how, list) else [str(how)]
    if len(seen) == 1 and how[-1] in ("/DCTDecode", "/DCT") and turn % 90 == 0:
        jpg = seen[0].get_data()
        size = dimensions(jpg)   # the picture's own, not what the PDF says of it
        if jpg[:2] == b"\xff\xd8" and size and 0 < size[0][0] * size[0][1] <= MAX_PIXELS:
            ways.insert(0, lambda: Picture("jpg", jpg, *size[0], turn))
    return ways


def _feed(pipe, data):
    with contextlib.suppress(OSError):
        pipe.write(data)
    with contextlib.suppress(OSError):
        pipe.close()


# ---------------------------------------------------------------- one document

def _found(text):
    """Text worth keeping: two words of three letters or more (a photo's specks read as text aren't)."""
    return len(re.findall(r"[^\W\d_]{3,}", text)) >= 2


def read(path, ext, codes=("eng",)):
    """What one document's file says: {"state": "found" | "none" | "failed", "why", "source": "ocr" | "layer",
    "text", "pages", "read", "capped": "pages" | "time" | None}."""
    try:
        size = os.path.getsize(path)
    except OSError:
        return {"state": "failed", "why": "missing"}
    if size > MAX_BYTES:
        return {"state": "failed", "why": "too_big"}
    data = crypto.read_file(path)
    deadline = time.monotonic() + MAX_SECONDS
    if ext != "pdf":   # a picture's own size, as its header says, before Tesseract decodes it
        pages = dimensions(data)
        if not pages:
            return {"state": "failed", "why": "unreadable"}
        if any(w * h > MAX_PIXELS for w, h in pages[:MAX_PAGES]):
            return {"state": "failed", "why": "too_big"}
    with _tessdata(codes) as folder:
        if ext == "pdf":
            got = _read_pdf(data, folder, codes, deadline)
        elif len(pages) > 1:   # a TIFF of several pages: each read on its own, MAX_PAGES at most
            got = _read_tiff(data, folder, codes, deadline, len(pages))
        else:
            try:
                got = {"texts": [_tesseract(data, folder, codes, deadline)], "ocr": True}
            except _OutOfTime:
                return {"state": "failed", "why": "time"}
            except _Unreadable:
                return {"state": "failed", "why": "unreadable"}
    return _told(got)


def _told(got):
    """read()'s answer, of its pages' texts: {"texts", "ocr", "pages", "read", "capped"}, or an answer already."""
    if "state" in got:
        return got
    text = "\n\n".join(t.strip() for t in got["texts"] if t.strip())[:MAX_CHARS]
    out = {"pages": got.get("pages"), "read": got.get("read"), "capped": got.get("capped")}
    if not _found(text):
        return {"state": "none", **out}
    return {"state": "found", "source": "ocr" if got["ocr"] else "layer", "text": text, **out}


def _read_tiff(data, folder, codes, deadline, pages):
    """pages: how many dimensions found, one more than MAX_PAGES at most; given as None (more than MAX_PAGES) then."""
    texts, done, capped = [], 0, None
    for i in range(min(pages, MAX_PAGES)):
        try:
            texts.append(_tesseract(data, folder, codes, deadline, page=i))
        except _OutOfTime:
            capped = "time"
            break
        except _Unreadable:
            pass
        done += 1
    more = pages > MAX_PAGES
    return {"texts": texts, "ocr": True, "pages": None if more else pages, "read": done,
            "capped": capped or ("pages" if more else None)}


def _read_pdf(data, folder, codes, deadline):
    pages, texts, done, capped, ocr = None, [], 0, None, False
    for h, payload in _pdf_pages(data, deadline):
        if "error" in h:
            return {"state": "failed", "why": h["error"] if h["error"] in ("encrypted", "nopypdf") else "unreadable"}
        if "count" in h:
            pages = int(h["count"])
            continue
        if "text" in h:
            texts.append(h["text"])
        elif "image" in h:
            size = dimensions(payload)   # the picture's own header, not the size the PDF declared for it
            try:
                if not size or len(size) > 1 or size[0][0] * size[0][1] > MAX_PIXELS:
                    raise _Unreadable()
                texts.append(_tesseract(payload, folder, codes, deadline, h.get("dpi")))
                ocr = True
            except _OutOfTime:
                capped = "time"
                break
            except _Unreadable:
                pass
        done += 1
    if pages is None:
        return {"state": "failed", "why": "time" if time.monotonic() >= deadline - 1 else "unreadable"}
    if capped is None and done < min(pages, MAX_PAGES) and time.monotonic() >= deadline - 1:
        capped = "time"
    if capped is None and pages > MAX_PAGES:
        capped = "pages"
    return {"texts": texts, "ocr": ocr, "pages": pages, "read": done, "capped": capped}


# ---------------------------------------------------------------- the thread, and the pass over every document

_thread, _stop, _wake = None, threading.Event(), threading.Event()
_now = {}   # the document being read: {"doc", "started"}
_lock = threading.Lock()


def start():
    global _thread
    _stop.clear()
    _thread = threading.Thread(target=_loop, name="sanguity-ocr", daemon=True)
    _thread.start()


def stop(timeout=5):
    global _thread
    _stop.set()
    _wake.set()
    if _thread is not None:
        _thread.join(timeout)
    _thread = None


def wake():
    _wake.set()


@updater.pauses("reading a document's text", skipped=TICK)
def _turn(db):
    """One turn of the thread: the next document read, when Tesseract is here; then, on every install, Tesseract or
    not, one older document's keyed hash worked out (doc_sha.step, documents 2, #1400), then the document rules and
    suggestions due (docrules.step, documents 4, #1402), 1.0 while more are due. Returns how long to wait before the
    next turn: 0 when a document was read, 1.0 when only a hash was (a document a second) or more rules are due, TICK
    when neither. A hash or a rules' run that fails is logged and never changes the reading's wait. (F7, #1598) None of
    these while an update's freeze is on: TICK."""
    read = step(db) if available() else False
    try:
        hashed = doc_sha.step(db)
    except Exception:
        log.exception("document hashes")
        hashed = False
    try:
        more = docrules.step(db)
    except Exception:   # weakened: it is logged, and the turn goes on to wait its usual tick
        log.exception("document rules")   # where, never the message (main.QuietTracebacks): no document's words
        more = False
    return 0 if read else 1.0 if hashed or more else TICK


def _loop():
    """The sanguity-ocr thread: a turn (_turn) at a time, waiting what it says, or until woken. It runs on every
    install: without Tesseract it reads nothing but still works out older documents' keyed hashes."""
    while not _stop.is_set():
        t = TICK
        try:
            db = dbm.connect()
            try:
                t = _turn(db)
            finally:
                db.close()
        except Exception:
            log.exception("text recognition")
        if t:
            _wake.wait(t)
            _wake.clear()


_TYPES_SQL = ", ".join("?" * len(TYPES))


def recover(db):
    """At start-up: a document whose reading was begun TRIES times without an end is marked failed, never tried again.
    Not in phone mode: there it's the page that's given up (phone_words.py)."""
    if config.PHONE:
        return
    db.execute("UPDATE document_text SET state='failed', why='stopped' WHERE state='reading' AND tries >= ?", (TRIES,))


def _next(db):
    return db.execute(f"""SELECT d.id, d.profile_id, d.path, d.ext FROM documents d LEFT JOIN document_text t ON t.doc_id = d.id
                          WHERE d.ext IN ({_TYPES_SQL}) AND (t.doc_id IS NULL OR (t.state = 'reading' AND t.tries < ?))
                          ORDER BY d.rowid DESC LIMIT 1""", (*TYPES, TRIES)).fetchone()


def step(db):
    """Read the next document waiting, if there is one. True when one was read."""
    from . import profiles as prof
    r = _next(db)
    if r is None:
        return False
    read_one(db, r["id"], prof.document_path(db, r["profile_id"], r["path"]), r["ext"])
    return True


_card = threading.Lock()   # one card read at a time (a person waits for it, so it doesn't queue behind the pass)
CARD_SECONDS = 60


def read_picture(data):
    """The text Tesseract finds in one picture (bytes of a JPEG, PNG or WebP, checked already), read now and kept
    nowhere: its standard input, its standard output. {"state": "found" | "none" | "failed" | "off", "why",
    "text"}; "off" when there's no text recognition on this server."""
    if not available():
        return {"state": "off"}
    pages = dimensions(data)
    if not pages or len(pages) != 1:
        return {"state": "failed", "why": "unreadable"}
    if pages[0][0] * pages[0][1] > MAX_PIXELS:
        return {"state": "failed", "why": "too_big"}
    codes = in_use()
    with _card:
        try:
            with _tessdata(codes) as folder:
                text = _tesseract(data, folder, codes, time.monotonic() + CARD_SECONDS).strip()[:MAX_CHARS]
        except _OutOfTime:
            return {"state": "failed", "why": "time"}
        except _Unreadable:
            return {"state": "failed", "why": "unreadable"}
    return {"state": "found", "text": text} if re.search(r"[^\W_]{3,}", text) else {"state": "none"}


_results = threading.Lock()   # one document's lines read at a time (layout())


def layout(path, ext, codes=("eng",)):
    """One document read again for its lines and their places on the page, and its pages' pictures, kept nowhere:
    {"state": "failed", "why"} as read() says it (and "off": no text recognition for a picture), or {"state": "read",
    "why": None, "count", "capped", "pages": [{"n", "source": "ocr" | "layer" | None, "lines": [{"text", "box",
    "conf", "words"}], "size", "picture": (mime, bytes) | None, "none": why the page has no lines | None}]}, one entry for each
    page reached, in order. A text PDF page is read from its own layout text; a picture is recognised (Tesseract's
    TSV, ocr_lines.lines). One document at a time; the time is counted from when it's this one's turn."""
    try:
        size = os.path.getsize(path)
    except OSError:
        return {"state": "failed", "why": "missing"}
    if size > MAX_BYTES:
        return {"state": "failed", "why": "too_big"}
    data = crypto.read_file(path)
    sizes = None
    if ext != "pdf":
        sizes = dimensions(data)
        if not sizes:
            return {"state": "failed", "why": "unreadable"}
        if any(w * h > MAX_PIXELS for w, h in sizes[:MAX_PAGES]):
            return {"state": "failed", "why": "too_big"}
        if not available():
            return {"state": "failed", "why": "off"}
    with _results:
        deadline = time.monotonic() + MAX_SECONDS
        with _tessdata(codes) as folder:
            if ext == "pdf":
                return _layout_pdf(data, folder, codes, deadline)
            return _layout_picture(data, ext, sizes, folder, codes, deadline)


def _recognised(image, folder, codes, deadline, dpi=None, page=None):
    """(lines, none) of one picture: its lines, or why it has none. Raises _OutOfTime."""
    try:
        found = ocr_lines.words(_tesseract(image, folder, codes, deadline, dpi, page, tsv=True))
    except _TooMuch:
        return [], "words"
    except _Unreadable:
        return [], "unreadable"
    if found is None:
        return [], "words"
    got = ocr_lines.lines(found)
    if sum(len(l["text"]) + 1 for l in got) > MAX_CHARS:   # as a text page over the cap: not cut, not read
        return [], "words"
    return (got, None) if got else ([], "no text")


class _Pictures:
    """The page pictures kept of one document, PICTURES_BYTES at most."""
    def __init__(self):
        self.left = PICTURES_BYTES

    def keep(self, kept):
        if kept and len(kept[1]) <= self.left:
            self.left -= len(kept[1])
            return kept
        return None


def _layout_picture(data, ext, sizes, folder, codes, deadline):
    keep, pages, capped = _Pictures(), [], None
    if len(sizes) == 1:
        try:
            got, none = _recognised(data, folder, codes, deadline)
        except _OutOfTime:
            return {"state": "failed", "why": "time"}
        pages.append({"n": 1, "source": "ocr", "lines": got, "size": list(sizes[0]),
                      "picture": keep.keep(ocr_lines.picture(ext, data)), "none": none})
        return {"state": "read", "why": None, "count": 1, "capped": None, "pages": pages}
    for i in range(min(len(sizes), MAX_PAGES)):   # a TIFF of several pages: each on its own
        try:
            got, none = _recognised(data, folder, codes, deadline, page=i)
        except _OutOfTime:
            capped = "time"
            break
        pages.append({"n": i + 1, "source": "ocr", "lines": got, "size": list(sizes[i]), "picture": None, "none": none})
    more = len(sizes) > MAX_PAGES
    return {"state": "read", "why": None, "count": None if more else len(sizes), "capped": capped or ("pages" if more else None),
            "pages": pages}


def _layout_pdf(data, folder, codes, deadline):
    keep, pages, count, capped = _Pictures(), [], None, None
    for h, payload in _pdf_pages(data, deadline, mode="layout"):
        if "error" in h:
            return {"state": "failed", "why": h["error"] if h["error"] in ("encrypted", "nopypdf") else "unreadable"}
        if "count" in h:
            count = int(h["count"])
            continue
        page = {"n": len(pages) + 1, "source": None, "lines": [], "size": None, "picture": None, "none": None}
        if "text" in h:
            page.update(source="layer", lines=[{"text": t.rstrip(), "box": None, "conf": None, "words": None}
                                               for t in h["text"].replace("\r", "").split("\n") if t.strip()])
        elif "image" in h:
            size = dimensions(payload)   # the picture's own header, not the size the PDF declared for it
            if not size or len(size) > 1 or size[0][0] * size[0][1] > MAX_PIXELS:
                page["none"] = "unreadable"
            elif not available():
                page["none"] = "off"
            else:
                page.update(source="ocr", size=list(size[0]), picture=keep.keep(ocr_lines.picture(h["image"], payload)))
                try:
                    page["lines"], page["none"] = _recognised(payload, folder, codes, deadline, h.get("dpi"))
                except _OutOfTime:
                    capped = "time"
                    break
        else:
            page["none"] = str(h.get("none") or "unreadable")
        pages.append(page)
    if count is None:
        return {"state": "failed", "why": "time" if time.monotonic() >= deadline - 1 else "unreadable"}
    if capped is None and len(pages) < min(count, MAX_PAGES) and time.monotonic() >= deadline - 1:
        capped = "time"
    if capped is None and count > MAX_PAGES:
        capped = "pages"
    return {"state": "read", "why": None, "count": count, "capped": capped, "pages": pages}


def in_use():
    """The languages documents are read with: English, and those of ocr.languages there's a file for whose settings
    are only recognition's (_clean made them so as it was added; one put in the folder some other way, or by a
    version before, isn't used until it's added again)."""
    return ["eng"] + [c for c in settings.install_value("ocr.languages") or [] if _config_ok(_file_of(c))]


def begin(db, doc):
    """A document's reading begins, and is counted: False when its document went meanwhile."""
    try:
        with dbm.transaction(db):
            db.execute("""INSERT INTO document_text(doc_id, state, tries, at) VALUES(?, 'reading', 1, ?)
                          ON CONFLICT(doc_id) DO UPDATE SET state='reading', tries=tries+1, at=excluded.at""", (doc, dbm.now()))
    except dbm.sqlite3.IntegrityError:
        return False
    return True


def keep(db, doc, got, codes):
    """What was read of a document (read's answer), kept with it."""
    db.execute("""UPDATE document_text SET state=?, source=?, why=?, pages=?, read=?, capped=?, langs=?, at=?, body=?
                  WHERE doc_id=?""", (got["state"], got.get("source"), got.get("why"), got.get("pages"), got.get("read"),
                                      got.get("capped"), "+".join(codes), dbm.now(), crypto.enc(got.get("text")), doc))


def read_one(db, doc, path, ext):
    if not begin(db, doc):
        return
    codes = in_use()
    with _lock:
        _now.update(doc=doc, started=dbm.now())
    try:
        got = read(path, ext, codes)
    except Exception:
        log.exception("text recognition of a document")   # where, never the message (main.QuietTracebacks)
        got = {"state": "failed", "why": "error"}
    finally:
        with _lock:
            _now.clear()
    keep(db, doc, got, codes)


def status(db):
    """General → Text recognition: whether this server can read documents, its languages, and the pass's progress."""
    counts = dict(db.execute(f"""SELECT COALESCE(t.state, 'waiting'), COUNT(*) FROM documents d
                                 LEFT JOIN document_text t ON t.doc_id = d.id WHERE d.ext IN ({_TYPES_SQL})
                                 GROUP BY COALESCE(t.state, 'waiting')""", TYPES).fetchall())
    waiting = counts.get("waiting", 0) + counts.get("reading", 0)
    total = sum(counts.values())
    have = {x["code"] for x in languages()}
    wanted = settings.install_value("ocr.languages") or []
    with _lock:
        reading = bool(_now)
    return {"available": available(), "languages": languages(), "in_use": ["eng"] + [c for c in wanted if c in have],
            "downloads": bool(settings.install_value("ocr.downloads")), "host": net.host_of(DOWNLOAD),
            "offered": [{"code": c, "name": n} for c, n in sorted(NAMES.items(), key=lambda x: x[1]) if c not in have],
            "max_mb": MAX_LANG_BYTES // config.MB, "max_pages": MAX_PAGES, "max_minutes": MAX_SECONDS // 60,
            "pass": {"total": total, "read": total - waiting, "waiting": waiting, "found": counts.get("found", 0),
                     "none": counts.get("none", 0), "failed": counts.get("failed", 0), "reading": reading}}


# ---------------------------------------------------------------- finding documents, and a document's text

def _flat(text):
    return " ".join(documents.unaccented(text.lower()).split())


def _body(kept):
    """A found text's words, for a search. On a phone one that can't be opened has none, so the others are still found: its
    document's page says so (phone_documents.document)."""
    if config.PHONE:
        from . import phone_damage   # (a phone's alone, as in main.guard)
        if not phone_damage.opens(kept):
            return ""
    return crypto.dec(kept) or ""


def found_texts(db, pid, q):
    """[(document id, its text)] of profile pid's documents whose text has q (all of q, as the Timeline's search finds
    an event's words; spaces and line breaks count as one space)."""
    q = _flat(str(q or ""))[:200]
    if len(q) < MIN_QUERY:
        return []
    out = []
    for r in db.execute("""SELECT t.doc_id, t.body FROM document_text t JOIN documents d ON d.id = t.doc_id
                           WHERE d.profile_id=? AND t.state='found'""", (pid,)):
        text = _body(r["body"])
        if q in _flat(text):
            out.append((r["doc_id"], text))
    return out


def search(db, pid, q):
    """The ids of profile pid's records whose document has q in its text (found_texts)."""
    docs = [d for d, _ in found_texts(db, pid, q)]
    return records.document_events(db, pid, docs) if docs else []


def snippet(text, q, width=120):
    """The words around q's first match in text (documents 1, #1399: the Documents page's "in its text: “…”"):
    whitespace folded, width characters centred on the match (starting at it when q is longer), "…" where it's cut."""
    text, q = " ".join(unicodedata.normalize("NFC", str(text or "")).split()), _flat(str(q or ""))[:200]
    low = documents.unaccented(text.lower())
    if len(low) != len(text):   # a letter whose lower case is another length: cut the lower-cased text, so the match lines up
        text = low
    at = low.find(q) if q else -1
    if at < 0:
        start = 0
    elif len(q) >= width:
        start = at
    else:
        start = at - (width - len(q)) // 2
    start = max(0, min(start, len(text) - width))
    end = min(len(text), start + width)
    return ("…" if start > 0 else "") + text[start:end] + ("…" if end < len(text) else "")


def still_reading(db, pid):
    """Whether the text of one of profile pid's documents is still to be read, so a search may find more later."""
    return available() and db.execute(f"""SELECT 1 FROM documents d LEFT JOIN document_text t ON t.doc_id = d.id
        WHERE d.profile_id=? AND d.ext IN ({_TYPES_SQL}) AND (t.state IS NULL OR (t.state = 'reading' AND t.tries < ?)) LIMIT 1""",
                                      (pid, *TYPES, TRIES)).fetchone() is not None


def words_found(db, pid, q):
    """The Documents page's search of the texts, each of q's words on its own: {"events", as search gives them, "words":
    {document id: those of q's words its text has}, "snippets": {document id: snippet(its text, q; else, where the words
    aren't side by side, the longest of them it has)}}, of the documents with any of them that a record the page has links to
    (a hidden record's gives none). Never logged: a search isn't an open (documents design §5.3)."""
    flat, out = _flat(str(q or ""))[:200], {"events": [], "snippets": {}, "words": {}}
    if len(flat) < MIN_QUERY:
        return out
    linked = (records.document_list(db, pid) or (None, {}))[1]
    whole, words = [], list(dict.fromkeys(flat.split()))
    for r in db.execute("""SELECT t.doc_id, t.body FROM document_text t JOIN documents d ON d.id = t.doc_id
                           WHERE d.profile_id=? AND t.state='found'""", (pid,)):
        text = _body(r["body"])
        low, doc = _flat(text), r["doc_id"]
        has = [w for w in words if w in low]
        if not has or not linked.get(doc, {}).get("events"):
            continue
        if flat in low:
            whole.append(doc)
        out["words"][doc] = has
        out["snippets"][doc] = snippet(text, flat if flat in low else max(has, key=len))
    out["events"] = records.document_events(db, pid, whole) if whole else []
    return out


def text_state(ext, state, tries):
    """What a document's text is, from its ext and its document_text row's state and tries (None, None: no row):
    "not_read" (a type never read), "waiting" (not read yet, or being read) or "off" (no Tesseract to read it),
    else the row's state ("found", "none", "failed"; one still "reading" after TRIES starts is "failed")."""
    if ext not in TYPES:
        return "not_read"
    if state is None or (state == "reading" and (config.PHONE or (tries or 0) < TRIES)):   # (a phone goes on with the next page: phone_words.py)
        return "waiting" if available() else "off"
    return "failed" if state == "reading" else state


def text_of(db, pid, doc):
    """{"state": "found" | "none" | "failed" | "waiting" | "off" | "not_read", ...} of one of pid's documents, or None
    when it isn't one: found with "source", "text", "pages", "read", "capped", "max_pages", "max_minutes"."""
    d = db.execute("SELECT ext FROM documents WHERE id=? AND profile_id=?", (doc, pid)).fetchone()
    if d is None:
        return None
    r = db.execute("SELECT * FROM document_text WHERE doc_id=?", (doc,)).fetchone() if d["ext"] in TYPES else None
    state = text_state(d["ext"], r["state"] if r else None, r["tries"] if r else None)
    if state in ("not_read", "waiting", "off"):
        return {"state": state}
    out = {"state": state, "pages": r["pages"], "read": r["read"], "capped": r["capped"],
           "max_pages": MAX_PAGES, "max_minutes": MAX_SECONDS // 60}
    if r["state"] == "found":
        out.update(source=r["source"], text=crypto.dec(r["body"]))
    return out


# ---------------------------------------------------------------- languages

def languages():
    """English, then each language file an admin added: [{"code", "name", "built_in", "size"}]."""
    out = [{"code": "eng", "name": "English", "built_in": True, "size": None}]
    with contextlib.suppress(OSError):
        for f in sorted(os.listdir(LANG_DIR)):
            m = LANG_FILE.fullmatch(f)
            p = os.path.join(LANG_DIR, f)
            if m and m.group(1) not in ("eng", "osd") and os.path.isfile(p) and not os.path.islink(p):
                out.append({"code": m.group(1), "name": NAMES.get(m.group(1), m.group(1)), "built_in": False, "size": os.path.getsize(p)})
    return out


def code_of(name):
    """The language code a file's name gives ("deu.traineddata": "deu"). Raises LanguageError."""
    m = LANG_FILE.fullmatch(str(name or ""))
    if not m:
        raise LanguageError("A language file is named for its language's code, then .traineddata (deu.traineddata, "
                            "chi_sim.traineddata): 3 to 16 small letters or _.")
    if m.group(1) == "eng":
        raise LanguageError("English is built in already.")
    if m.group(1) == "osd":
        raise LanguageError("osd.traineddata finds a page's orientation, not a language's words, so it isn't used here.")
    return m.group(1)


def _shape(path):
    """Whether path looks like a Tesseract language file: a count of parts, then where each starts in the file."""
    size = os.path.getsize(path)
    with open(path, "rb") as f:
        head = f.read(4 + 8 * 64)
    if len(head) < 12:
        return False
    n = struct.unpack("<i", head[:4])[0]
    if not 1 <= n <= 64 or len(head) < 4 + 8 * n:
        return False
    starts = [s for s in struct.unpack(f"<{n}q", head[4:4 + 8 * n]) if s != -1]
    return bool(starts) and all(4 + 8 * n <= s < size for s in starts) and starts == sorted(starts)


# A language file's own settings (its first part, the "config"; tessdata's Chinese, Japanese, Korean, Hindi and
# Arabic files have one) are applied by Tesseract each time it starts, and a setting can name a file it then writes
# (debug_file, tessedit_write_params_to_file). Only these recognition settings are kept, each with a value that names
# no path; the rest are taken out before the file is first tried (and in_use passes over a file with any other).
CONFIG_KEPT = re.compile(r"^(?:preserve_interword_spaces|tessedit_ocr_engine_mode|tessedit_char_(?:black|white)list|"
                         r"pageseg_devanagari_split_strategy|segment_nonalphabetic_script|merge_fragments_in_matrix|"
                         r"(?:tosp|classify|textord|language_model|chop|wordrec|segsearch|edges|lstm)_[a-z0-9_]+)$")
CONFIG_NEVER = re.compile(r"file|debug|write|dir|path|output|print|display|show|save|dump|log", re.I)


def _safe_config(raw):
    keep = []
    for line in raw.decode("utf-8", "replace").splitlines():
        parts = line.strip().split(None, 1)
        if (len(parts) == 2 and CONFIG_KEPT.match(parts[0]) and not CONFIG_NEVER.search(parts[0])
                and not re.search(r"[/\\\x00-\x1f\x7f]", parts[1].strip())):
            keep.append(f"{parts[0]} {parts[1].strip()}")
    return ("\n".join(keep) + "\n").encode() if keep else b""


def _config_ok(path):
    """Whether the language file at path has no settings, or only those _safe_config keeps."""
    try:
        if not _shape(path):
            return False
        with open(path, "rb") as f:
            head = f.read(4 + 8 * 64)
            n = struct.unpack("<i", head[:4])[0]
            starts = struct.unpack(f"<{n}q", head[4:4 + 8 * n])
            if starts[0] == -1:
                return True
            end = min([s for s in starts[1:] if s != -1] or [os.path.getsize(path)])
            if not 0 <= end - starts[0] <= 65536:
                return False
            f.seek(starts[0])
            part = f.read(end - starts[0])
    except OSError:
        return False
    return _safe_config(part) == part


def _clean(path):
    """Rewrite the language file at path with its config (part 0) holding only CONFIG_KEPT's settings, or none.
    Its parts keep their order; where each starts is worked out again. (_shape has checked the table.)"""
    with open(path, "rb") as f:
        data = f.read()
    n = struct.unpack("<i", data[:4])[0]
    starts = list(struct.unpack(f"<{n}q", data[4:4 + 8 * n]))
    if starts[0] == -1:
        return
    order = sorted((s, i) for i, s in enumerate(starts) if s != -1)
    parts = {i: data[s:(order[k + 1][0] if k + 1 < len(order) else len(data))] for k, (s, i) in enumerate(order)}
    parts[0] = _safe_config(parts[0])
    at, out, new = 4 + 8 * n, [], [-1] * n
    for _, i in order:
        if parts[i] or i != 0:
            new[i] = at
            out.append(parts[i])
            at += len(parts[i])
    with open(path, "wb") as f:
        f.write(struct.pack("<i", n) + struct.pack(f"<{n}q", *new) + b"".join(out))


def _add(code, tmp):
    """Check the file at tmp and put it in place as code's; tmp is removed either way. Raises LanguageError."""
    try:
        if not _shape(tmp):
            raise LanguageError("That isn't a Tesseract language file (.traineddata), so it wasn't added.")
        _clean(tmp)
        if not available():
            raise LanguageError("This server has no Tesseract to try it with, so it wasn't added.")
        with _tessdata([code], {code: tmp}) as folder:
            try:   # Tesseract reads it once, on the sample, with a time limit: one it can't use isn't kept
                _tesseract(SAMPLE, folder, [code], time.monotonic() + 60)
            except (_OutOfTime, _Unreadable):
                raise LanguageError("Tesseract couldn't use it as a language file, so it wasn't added.") from None
        os.chmod(tmp, 0o600)
        os.replace(tmp, os.path.join(LANG_DIR, code + ".traineddata"))
    finally:
        with contextlib.suppress(FileNotFoundError):
            os.remove(tmp)
    return next(x for x in languages() if x["code"] == code)


def _temp():
    os.makedirs(LANG_DIR, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=LANG_DIR, prefix=".added-", suffix=".tmp")
    return os.fdopen(fd, "wb"), tmp


def import_language(name, data):
    """An admin's own language file (bytes), named name. Returns its entry; raises LanguageError."""
    code = code_of(name)
    if len(data) > MAX_LANG_BYTES:
        raise LanguageError(f"A language file can be at most {MAX_LANG_BYTES // config.MB} MB.")
    f, tmp = _temp()
    with f:
        f.write(data)
    return _add(code, tmp)


def remove_language(code):
    """Remove an added language (and from ocr.languages, by the caller). False when there was none."""
    if code == "eng" or not settings.LANGUAGE_CODE.fullmatch(code or ""):
        return False
    try:
        os.remove(os.path.join(LANG_DIR, code + ".traineddata"))
        return True
    except FileNotFoundError:
        return False


def download(db, code, who=None, ip=None):
    """Download code's file from tessdata_fast, while ocr.downloads is on (the permit allows no host otherwise)."""
    from . import outside
    if code not in NAMES:
        raise LanguageError("That isn't one of the languages offered for download.")
    if not settings.install_value("ocr.downloads"):
        raise LanguageError("Downloading languages is off: turn it on first, under Text recognition.")
    url = DOWNLOAD + code + ".traineddata"
    u = urllib.parse.urlsplit(url)
    f, tmp = _temp()
    try:
        with f:
            conn = net.connection(outside.for_ocr(db, who, ip), url, timeout=config.setting("DOWNLOAD_TIMEOUT"))   # (#1158)
            try:
                conn.request("GET", u.path, headers={"User-Agent": "Sanguity"})
                r = conn.getresponse()
                if r.status != 200:
                    raise LanguageError(f"{net.host_of(url)} answered {r.status} {r.reason}".rstrip() + ", so nothing was added.")
                got = 0
                while (part := r.read(1 << 20)):
                    got += len(part)
                    if got > MAX_LANG_BYTES:
                        raise LanguageError(f"It's bigger than {MAX_LANG_BYTES // config.MB} MB, so it wasn't added.")
                    f.write(part)
            finally:
                conn.close()
    except net.Refused as e:
        _drop(tmp)
        raise LanguageError(str(e)) from None
    except net.Errors as e:
        _drop(tmp)
        raise LanguageError(f"It couldn't be downloaded: {net.why(e)}.") from None
    except BaseException:
        _drop(tmp)
        raise
    return _add(code, tmp)


def _drop(path):
    with contextlib.suppress(FileNotFoundError):
        os.remove(path)


# ---------------------------------------------------------------- python -m server.ocr check

def check():
    """Recognise SAMPLE with English, as the server would: (whether its words were found, the text)."""
    if not available():
        return False, "no Tesseract, or no eng.traineddata in " + TESSDATA
    with _tessdata(["eng"]) as folder:
        try:
            text = _tesseract(SAMPLE, folder, ["eng"], time.monotonic() + 60)
        except (_OutOfTime, _Unreadable) as e:
            return False, type(e).__name__
    return all(w in text.lower() for w in SAMPLE_WORDS), text.strip()


if __name__ == "__main__":
    if sys.argv[1:] != ["check"]:
        sys.exit("python -m server.ocr check")
    ok, said = check()
    print(said)
    sys.exit(0 if ok else 1)
