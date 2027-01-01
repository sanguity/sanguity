"""pdf_text: server/pdfdoc.py's plain() and changed() of a text, and their hash over every character there is."""
import hashlib

from pycompat_tables import _pdf

CRATE = "records"
UNICODE = "15.0.0"


def lines():
    pdfdoc = _pdf.pdfdoc()
    out = []

    def say(text):
        out.append(_pdf.line("text", [text], [pdfdoc.plain(text), pdfdoc.changed(text)]))

    for text in _pdf.TEXTS + _pdf.texts("pdf_text", 600):
        say(text)
    # every byte Windows-1252 has
    say(bytes(b for b in range(256) if b not in (0x81, 0x8D, 0x8F, 0x90, 0x9D)).decode("cp1252"))
    every = [chr(i) for i in range(0x110000) if not 0xD800 <= i < 0xE000]
    printed = "\0".join(pdfdoc.plain(c) for c in every)
    seen = "\0".join("".join(p for _, p in pdfdoc.changed(c)) for c in every)
    out.append(_pdf.line("every", [], [hashlib.sha256(t.encode("utf-8")).hexdigest() for t in (printed, seen)]))
    return list(dict.fromkeys(out))
