"""What the tables records_doc_search, records_doc_links, records_doc_rules and records_doc_suggest share: the server's
modules, made-up text with the letters that words are hardest to find in, and a table's line."""
import json, os, sys

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

# letters with accents both ways, cases that change a text's length, other scripts and their marks, digits of other
# scripts, emoji and what joins them, every kind of space and line break, controls and format characters
AWKWARD = ["a", "b", "e", "o", "s", "A", "E", "Z", "é", "É", "ë", "ł", "Ł", "ż", "ñ", "İ", "ı", "ß", "ẞ", "Σ", "ς", "ǅ", "ﬁ",
           "\u0301", "\u0300", "\u0323", "\u036f", "\u0370", "\u20dd", "\u0488", "क", "\u093f", "\u094d", "ก", "\u0e35", "가",
           "ᄀ", "ᅡ", "١", "７", "²", "½", "Ⅳ", "👩", "🔥", "❤", "\ufe0f", "\u200d", "\u200e", "\u202e", "\u200b",
           " ", " ", " ", " ", "\u00a0", "\u3000", "\u2028", "\u2029", "\u0085", "\n", "\r", "\t", "\x0b", "\x0c", "\x1c",
           "\x00", "\x07", "\x7f", "\ue000", "\u0378", '"', "\\", "'", "’", ".", ",", "-", "_", "(", ")", ":", "/", "&",
           "0", "1", "2", "5", "9", "…", "“", "”", "¨", "ﷺ"]


def server(*names):
    if ROOT not in sys.path:
        sys.path.insert(0, ROOT)
    import importlib
    return [importlib.import_module("server." + n) for n in names]


def text(r, most=24, pieces=AWKWARD):
    return "".join(r.choice(pieces) for _ in range(r.randrange(most)))


def line(name, args, said):
    return "\t".join((name, json.dumps(args, separators=(",", ":")), json.dumps(said, separators=(",", ":"))))
