"""Adding documents on the Documents page (documents 2, #1400).

The browser sends the files as one upload (routes_uploads.py, as every upload) and then asks for them to be added,
each a document of its own or, by a choice in the dialog, one PDF of photos as pages in their order (Scan pages sends
those). Each file is checked here before anything is stored, in this order (check):
  1. its size, from the upload's manifest, before a byte of it is read: empty, or over max_bytes() (the upload's own
     cap or ocr.MAX_BYTES, the most the text reader takes, whichever is smaller), is refused;
  2. its type, from its bytes, never its name: a JPEG (with a frame header) or a PNG (with its IHDR) by its signature
     at byte 0, tested first (a JPEG/PDF polyglot is a picture, stripped), else a PDF ("%PDF-" in its first 1024
     bytes); a HEIC or AVIF photo, or anything else, is refused saying what to send. The stored ext is the bytes'
     (pdf, jpg, png);
  3. a picture: its size from its own header (none, or a side of 0: damaged; over ocr.MAX_PIXELS: too large), then its
     metadata taken out (journal_photos.strip: where it was taken, the camera, the time), which is the file stored. A
     page of one document must be a JPEG pdfdoc.from_jpegs can put in as it is (pdfdoc.check_page);
  4. a PDF: opened in the PDF reader's own process (ocr.pdf_count), never in this one; one that's protected by a
     password, damaged or of no pages is refused, and with no PDF reader nothing is added (503). It's stored as sent.
Every refusal is Refused, its words for the person and its HTTP status. The Add itself (Task 5: the same file twice,
a file already here by its keyed hash, one import and one upload a document, all or nothing) and Delete (Task 7) build
on these checks.
"""
import collections, re, unicodedata

from . import config, journal_photos, ocr, pdfdoc, uploads

MAX_PAGES = 100
TITLE_MAX = 200

Checked = collections.namedtuple("Checked", "name ext data rotate")


class Refused(Exception):
    """An Add refused, with its words for the person, its HTTP status and, for a file already here, what it matched."""
    def __init__(self, message, status=400, known=None):
        super().__init__(message)
        self.status = status
        self.known = known


def max_bytes():
    """The most a document can be: the upload's own cap or the text reader's, the smaller (read at each use)."""
    return min(uploads.max_file(), ocr.MAX_BYTES)


def _broken_picture(name):
    return Refused(f"{name} is damaged or isn't a whole picture, so it can't be added.")


def _broken_pdf(name):
    return Refused(f"{name} is damaged or isn't a whole PDF, so it can't be added.")


def check(name, size, read, one):
    """Checked(name, ext, the bytes as they'll be stored, the page's rotation) for one file of an Add, or Refused. size
    is the manifest's, checked before read() is called; one: the file is a page of one document of photos."""
    if size == 0:
        raise Refused(uploads.empty(name))
    if size > max_bytes():
        raise Refused(f"{name} is too big: a document can be at most {max_bytes() // config.MB} MB.", 413)
    data = read()
    if not data:
        raise Refused(uploads.empty(name))
    if len(data) > max_bytes():   # the manifest said less than the file holds
        raise Refused(f"{name} is too big: a document can be at most {max_bytes() // config.MB} MB.", 413)
    # A picture's signature at byte 0 is tested before a PDF's header (which may be anywhere in the first 1024 bytes):
    # a JPEG holding "%PDF-" in a comment with a PDF after its end is a picture, stripped, never stored as sent.
    if data[:3] == b"\xff\xd8\xff":
        if not ocr._jpeg(data):   # its start says so, its frame header is missing
            raise _broken_picture(name)
        return _picture(name, data, "jpg", one)
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        if data[12:16] != b"IHDR":
            raise _broken_picture(name)
        if one:
            raise Refused("Pages for one document must be photos (JPEG). Add PNGs as documents of their own.")
        return _picture(name, data, "png", one)
    if b"%PDF-" in data[:1024]:
        if one:
            raise Refused("PDFs can't be joined into one document: add them as documents of their own.")
        return _pdf(name, data)
    if journal_photos.is_heic(data):
        raise Refused(f"{name} is a HEIC or AVIF photo: add it with Scan pages, or choose it from the browser's own "
                      "picker, which sends a JPEG.")
    raise Refused(f"{name} isn't a PDF, a JPEG photo or a PNG picture, so it can't be added as a document.")


def _picture(name, data, ext, one):
    size = ocr.dimensions(data)
    if not size or len(size) != 1 or not size[0][0] or not size[0][1]:
        raise _broken_picture(name)
    if size[0][0] * size[0][1] > ocr.MAX_PIXELS:
        raise Refused(f"{name} is too large a picture (more than {ocr.MAX_PIXELS // 1_000_000} million pixels) to add.")
    try:
        clean, _, _ = journal_photos.strip(data)
    except journal_photos.PhotoError:
        raise _broken_picture(name) from None
    if ext != "jpg":
        return Checked(name, ext, clean, 0)
    rotate = journal_photos.ROTATE.get(journal_photos.orientation(clean), 0)
    if one:
        try:
            w, h, _, _ = pdfdoc._frame(clean)
            if w > pdfdoc.MAX_SIDE or h > pdfdoc.MAX_SIDE:
                raise Refused(f"{name} is too long a picture to be a page: add it as a document of its own.")
            pdfdoc.check_page(clean, rotate)
        except ValueError:
            raise Refused(f"{name} is a kind of JPEG that can't be a page: add it as a document of its own.") from None
    return Checked(name, ext, clean, rotate)


def _pdf(name, data):
    got = ocr.pdf_count(data)
    if got == "nopypdf":
        raise Refused("This server can't check PDFs: its PDF reader is missing.", 503)
    if got == "encrypted":
        raise Refused(f"{name} is protected by a password, so it can't be added: save a copy without the password and "
                      "add that.")
    if type(got) is not int or got < 1:
        raise _broken_pdf(name)
    return Checked(name, "pdf", data, 0)


_EXT = re.compile(r"\.(?:pdf|jpe?g|png|heic|heif)$", re.IGNORECASE)   # only a document's own: "Visit 12.2024" stays


def title_of(name):
    """A document's title from a file's name: without its extension (only one of _EXT's), its whitespace folded, control
    and format characters (a right-to-left override, a bell) taken out, at most TITLE_MAX characters; "Document" when
    none is left."""
    name = re.split(r"[/\\]", name or "")[-1]
    name = re.sub(r"\s+", " ", _EXT.sub("", name))
    name = "".join(c for c in name if not unicodedata.category(c).startswith("C"))
    return re.sub(r" {2,}", " ", name).strip()[:TITLE_MAX].strip() or "Document"
