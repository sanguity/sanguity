"""records_words: texts as server/plainwords.py puts them plainly, for the Rust that does the same. One case a line, tabs
between: what is asked, its input as JSON, and what Python answers as JSON."""
import json, os, random, re, sys

CRATE = "records"
SEED, PAGES = 20270103, 1500

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

# HTML the same parser reads alike in every 3.12: where its patch releases read a construct otherwise (comments left
# open or closed oddly, CDATA, the elements whose content is text), the Rust's tests hold what the image's Python reads
PIECES = ["<p>", "</p>", "<br>", "<br/>", "<div class='a b'>", "</div>", "<td>", "<th>", "<li x=1>", "<script>x</script>",
          "<SCRIPT >1 < 2</Script>", "<style>p {}</style>", "<template>", "</template>", "<b>", "</b>", "<a href=\"x>y\">",
          "<a b=x>", "<a =x>", "<a / b>", "<a/>", "<p //>", "<!-- c -->", "<!DOCTYPE html>", "<?pi >", "</>", "<", ">", "a<b",
          "&", "&amp;", "&lt;", "&gt", "&#39;", "&#x41;", "&#", "&nbsp;", "&copy", "&bogus;", " ", "  ", "\n", "\r\n",
          "\t", "\u00a0", "\x1c", "TSH <a lot", "x", "Take", "é", "\u200d", "\u200c", "\u202e", "\ufeff", "\u2028",
          "\x0b", "\x85", "\u0915", "<İ>", "<ſpan>", "<\u212abd>", "=", "\"", "'", "/",
          "<img src='data:image/png;base64,AAAA'>", "data:text/plain,"]
EDGES = [None, True, False, 0, 5, -5, 0.5, 0.0012345, 5e-324, 112.5, 99.995, 10.0, 2.675, 1e20, 10 ** 30, 10 ** 400, [], {},
         "", "a\r\nb", "  a  ", "plain < text", "<p>a</p> 1 < 2", "x <b>y</b>", "<i >", "<b / >", "<font color=red>r</font>",
         "<a x>", "<a x = 1>", "<abbr\u00a0title=\"t\">", "<p\n>", "</ p>", "<q:>"]
DAYS = ["2026-12-23", "2026-01-05T10:00:00+05:00", "2026-11-18 08:30", "0001-01-01", "9999-12-31", "9999", "0001-2",
        "00012", "2026", "2026-13-01", "20261223", "", "x", "2026-W01-1"]
TIMES = ["00:00", "08:30", "12:00", "12:59", "23:05", "24:00", "8:30", "ab:cd", "", "1", "09:5"]
MOMENTS = ["2026-11-18 08:30", "2026-12-31 23:59:59", "2026-02-30 10:00", "2026-11-18", "x"]
# a joiner beside the last Latin letter, the letter after it and another script's
JOINED = ["\u024f\u200d\u0915", "\u0250\u200d\u0915", "\u0915\u200d\u024f", "\u0915\u200d\u0250", "\u0915\u200c\u0915"]


def members():
    """(what is asked, its input): each member of the sets server/plainwords.py reads by, in a text of its own"""
    from server import bidi, plainwords as p
    every = [chr(n) for n in range(0x110000)]
    tags = sorted({*p._TAGS, *p._BLOCKS})
    for tag in tags:   # (read as HTML, so its "&amp;" decoded, only where this is a tag's name)
        yield "plain", [f"x <{tag}>y</{tag}> &amp;", False]
    for tag in sorted(p._BLOCKS):
        yield "plain", [f"a<{tag}>b", True]
    for tag in [*sorted(p._UNSAID), "td", "th"]:
        yield "plain", [f"a<{tag}>y</{tag}>b", True]
    # the letters beyond ASCII that a pattern blind to case takes for ASCII ones, in every tag's name they fit
    for c in every[128:]:
        if re.fullmatch("[a-z]", c, re.I):
            for tag in tags:
                at = next((i for i, x in enumerate(tag) if re.fullmatch(x, c, re.I)), None)
                if at is not None:
                    yield "plain", [f"x <{tag[:at]}{c}{tag[at + 1:]}> &amp;", False]
    for c in every:
        if c.isspace() or p._UNSEEN.fullmatch(c) or bidi.CONTROLS.fullmatch(c):
            yield "line", f"a{c}b"
    for text in JOINED:
        yield "line", text


def answers():
    from server import plainwords as p

    def tried(f, *a):
        try:
            return f(*a)
        except (ValueError, IndexError):
            return None

    r = random.Random(SEED)
    for v in EDGES:
        for html in (False, True):
            if html and not isinstance(v, str):
                continue
            yield "plain", [v, html], p.plain(v, html)
    for n in range(PAGES):
        text = "".join(r.choice(PIECES) for _ in range(r.randrange(1, 14)))
        html = n % 3 == 0
        yield "plain", [text, html], p.plain(text, html)
        yield "line", text, p.line(text)
    for kind, given in members():
        yield kind, given, p.plain(*given) if kind == "plain" else p.line(given)
    for d in DAYS:
        yield "day", d, tried(p.day_said, d)
        yield "none", d, [p.no_start(d), p.no_end(d), p.no_day(d)]
    for t in TIMES:
        yield "time", t, tried(p.time_said, t)
    for m in MOMENTS:
        yield "moment", m, tried(p.moment_said, m)
    for s in ["", "abc", "abcdef", "ab   def", "é é é é", "abcde\u00a0 f"]:
        for most in (1, 2, 4, 6, 80):
            yield "cut", [s, most], p.cut(s, most)


def lines():
    return ["\t".join((kind, json.dumps(given), json.dumps(got))) for kind, given, got in answers()]
