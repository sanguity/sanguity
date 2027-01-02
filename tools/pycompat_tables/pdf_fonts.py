"""pdf_fonts: what pypdf 7.4.1 knows of fonts without being told: the named encodings, the glyph names and the standard
14 fonts' widths. A line a set, its name, its number of entries and the SHA-256 of them as the Rust test writes them
again from its own copy.

The same module writes that copy, crates/records/src/read/pdf/tables.rs:

  python3 tools/pycompat_tables/pdf_fonts.py

tests/test_table_pdf_fonts.py fails if that file and this module disagree. pypdf is BSD-3-Clause; the glyph names and
the widths are Adobe's, as pypdf holds them."""
import hashlib, os

CRATE = "records"
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
SOURCE = os.path.join(ROOT, "crates", "records", "src", "read", "pdf", "tables.rs")
PYPDF = "7.4.1"


def held():
    """(the encodings, the glyph names, the standard fonts) of the pinned pypdf"""
    import pypdf
    if pypdf.__version__ != PYPDF:
        raise RuntimeError(f"pypdf {PYPDF} writes this table, and this one is {pypdf.__version__}")
    from pypdf._codecs import adobe_glyphs, charset_encoding
    from pypdf._codecs.core_font_metrics import CORE_FONT_METRICS
    core = {name: (int(m.font_descriptor.flags), {k: float(w) for k, w in m.character_widths.items() if len(k) == 1})
            for name, m in CORE_FONT_METRICS.items()}
    return charset_encoding, adobe_glyphs, core


def scalar(text):
    """text with a lone surrogate, which the Rust has no character for, as U+FFFD"""
    return "".join("\ufffd" if 0xD800 <= ord(c) < 0xE000 else c for c in text)


def line(name, entries):
    """A set's line: each entry's parts, every one of them ended by a NUL"""
    written = "".join(part + "\0" for entry in entries for part in entry).encode("utf-8")
    return "\t".join((name, str(len(entries)), hashlib.sha256(written).hexdigest()))


def lines():
    encodings, glyphs, core = held()
    out = [line("encoding " + name, [(scalar(c),) for c in found]) for name, found in sorted(encodings.items())]
    out.append(line("glyphs", [(k, scalar(v)) for k, v in sorted(glyphs.items())]))
    for name, (flags, widths) in sorted(core.items()):
        out.append(line(f"core {name} {flags}", [(k, str(int(w))) for k, w in sorted(widths.items())]))
    return out


def literal(text):
    return '"' + "".join(c if " " <= c <= "~" and c not in '"\\' else f"\\u{{{ord(c):x}}}" for c in scalar(text)) + '"'


def packed(rows, width=116):
    """rows, as many to a line as fit"""
    out, at = [], "   "
    for row in rows:
        if len(at) + len(row) + 2 > width and at.strip():
            out.append(at)
            at = "   "
        at += " " + row + ","
    return "\n".join(out + [at]) + "\n"


def source():
    """The Rust file; the glyph names sorted as a binary search needs them"""
    encodings, glyphs, core = held()
    out = ["//! What pypdf 7.4.1 knows of fonts: written by tools/pycompat_tables/pdf_fonts.py, not by hand\n"
           "//!\n"
           "//! The encodings are pypdf's (BSD-3-Clause, docker/licenses/pypdf-LICENSE.txt). The glyph names are from the\n"
           "//! Adobe Glyph List (docker/licenses/adobe-glyph-list-LICENSE.txt). The widths are from Adobe's 14 core AFM\n"
           "//! files as pypdf holds them, changed in form: only each character's whole width and each font's flags, as\n"
           "//! Rust tables (docker/licenses/adobe-core14-afm-LICENSE.txt).\n"]
    out.append("\n/// Each named encoding: what its 256 codes stand for\n#[rustfmt::skip]\n"
               "pub(crate) const ENCODINGS: &[(&str, [&str; 256])] = &[\n")
    for name, found in sorted(encodings.items()):
        out.append(f"    ({literal(name)}, [\n{packed([literal(c) for c in found])}    ]),\n")
    out.append("];\n\n/// Each glyph name and what it stands for, sorted by name\n#[rustfmt::skip]\n"
               "pub(crate) const GLYPHS: &[(&str, &str)] = &[\n")
    out.append(packed([f"({literal(k)}, {literal(v)})" for k, v in sorted(glyphs.items())]))
    out.append("];\n\n/// A standard font: its name, its flags and its widths by character\n"
               "pub(crate) type CoreFont = (&'static str, u32, &'static [(char, u16)]);\n\n"
               "/// The standard 14 fonts and the names they also go by\n#[rustfmt::skip]\n"
               "pub(crate) const CORE: &[CoreFont] = &[\n")
    for name, (flags, widths) in sorted(core.items()):
        assert all(w == int(w) for w in widths.values())
        rows = [f"('{literal(k)[1:-1] if k != chr(39) else chr(92) + k}', {int(w)})" for k, w in sorted(widths.items())]
        out.append(f"    ({literal(name)}, {flags}, &[\n{packed(rows)}    ]),\n")
    return "".join(out) + "];\n"


if __name__ == "__main__":
    with open(SOURCE, "w", encoding="ascii", newline="\n") as f:
        f.write(source())
