"""html_entities: a function's name, its argument as a JSON string, then what 0.4.2 gives: html.unescape, and
importers/common.strip_html. Every named entity is there, then numbers, near names and a seeded mixture.

The same module writes the names the Rust knows, crates/records/src/read/html/entities.rs:

  python3 tools/pycompat_tables/html_entities.py

tests/test_table_html_entities.py fails if that file and this module disagree."""
import html, json, os, random, sys
from html.entities import html5

CRATE = "records"
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
SOURCE = os.path.join(ROOT, "crates", "records", "src", "read", "html", "entities.rs")

UNESCAPE = [
    "", "a b", "&", "&&", "&;", "& ;", "&amp", "&amp;amp;", "&ampx", "&AMP", "&Amp;", "&notit;", "&notin;", "&notinx",
    "&nosuch;", "&x", "&#", "&#;", "&#x", "&#x;", "&#X41", "&#x41;", "&#65", "&#65a", "&#0065;", "&#0;", "&#13;",
    "&#128;", "&#x80;", "&#x81;", "&#x9f;", "&#x1;", "&#xb;", "&#x7f;", "&#xfdd0;", "&#x10ffff;", "&#xfffe;",
    "&#xd800;", "&#xdfff;", "&#x110000;", "&#1114112;", "&#99999999999999999999;", "&#x" + "f" * 40 + ";",
    "&#" + "0" * 40 + "65;", "&" + "a" * 31 + ";", "&" + "a" * 40, "&lt" + "a" * 40, "&a b;", "&a\tb", "&a<b",
    "&a#b", "&a&amp;", "&\u00e9;", "&amp\u00e9", "&" + "\u00e9" * 40, "&\x0b;", "&amp\r\n", "&#65 ;", "&#-65;",
]
STRIP = [
    "", "a", "<b>a</b>", "a<br/>b", "<>", "<<b>>", "a < b > c", "a <b", "a> b", "<a\nb>c", "<p>a&nbsp;b</p>",
    "&lt;b&gt;", "&<b>amp;", "\xa0a\xa0", "&#160;", "<<<<", ">>>>", "<a><a", '<a title=">">x', "<!-- c -->d",
]
PARTS = ["&", "#", "x", ";", "<", ">", " ", "a", "b", "p", "amp", "lt", "not", "in", "1", "9", "F", "\xa0", "\u00e9"]


def line(name, text, said):
    return "\t".join((name, json.dumps(text), json.dumps(said)))


def lines():
    if ROOT not in sys.path:
        sys.path.insert(0, ROOT)
    from server.importers import common
    chance = random.Random("html_entities")
    mixed = ["".join(chance.choice(PARTS) for _ in range(chance.randrange(1, 14))) for _ in range(600)]
    texts = ["&" + name for name in sorted(html5)]
    texts += ["x&" + name + "y" for name in sorted(html5) if not name.endswith(";")]
    out = [line("unescape", t, html.unescape(t)) for t in texts + UNESCAPE + mixed]
    return out + [line("strip", t, common.strip_html(t)) for t in STRIP + mixed]


def source():
    """The Rust file: every name and what it stands for, in the order a binary search needs"""
    chars = lambda text: "".join(c if " " <= c <= "~" and c not in '"\\' else f"\\u{{{ord(c):x}}}" for c in text)
    rows = "".join(f'    ("{chars(name)}", "{chars(html5[name])}"),\n' for name in sorted(html5))
    return ("//! HTML's named characters, as Python 3.12 holds them (`html.entities.html5`): written by\n"
            "//! tools/pycompat_tables/html_entities.py, not by hand\n\n"
            "/// Each name, its `;` where it takes one, and what it stands for; sorted by name\n"
            f"pub(super) const ENTITIES: &[(&str, &str)] = &[\n{rows}];\n")


if __name__ == "__main__":
    with open(SOURCE, "w", encoding="ascii", newline="\n") as f:
        f.write(source())
