"""A text of the records as plain words, for the phone app's screens (phone_timeline.py): a letter's, a message's or a note's
HTML is read for its words alone, so no tag, address, picture or script is left in it, and nothing in it is a way out."""
import datetime
import html.parser
import re

from . import bidi, summary
from .importers import common

HTML_MOST = 1_000_000   # characters of HTML read for its words
CUT_SAID = "There's more of this than what's shown here."

_BLOCKS = frozenset("address article aside blockquote br dd div dl dt fieldset footer form h1 h2 h3 h4 h5 h6 header hr li main nav ol p pre "
                    "section table tr ul".split())
_UNSAID = frozenset("script style template title".split())   # (one left open hides what follows in a browser too: no other tag may)
_TAGS = "a abbr b big body center code em font head html i img input label meta q s small span strike strong style script sub sup tbody td " \
        "tfoot th thead title tt u".split()
# HTML in a text not said to be any: a tag HTML has, with nothing in it but attributes, so "TSH <a lot" stays as written. No two
# parts next to each other take the same character, so a text made for it can't have it gone over again and again
_TAG = re.compile(r"</?(?:" + "|".join(sorted({*_TAGS, *_BLOCKS}, key=len, reverse=True)) + r")(?:\s+[a-z:-]+\s*=[^<>]*|\s*/?)>", re.I)
_KEPT = re.compile(r"""(["'])data:[\w.+-]+/[\w.+-]+[;,][^"'<>]*\1""", re.I)   # a picture or a file kept in the HTML itself


class _Reader(html.parser.HTMLParser):
    """The words of some HTML: a line for each block, no tag, no address."""
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.out, self.off = [], 0

    def handle_starttag(self, tag, attrs):
        if tag in _UNSAID:
            self.off += 1
        elif tag in _BLOCKS:
            self.out.append("\n")
        elif tag in ("td", "th"):
            self.out.append(" ")

    def handle_startendtag(self, tag, attrs):
        if tag in _BLOCKS:
            self.out.append("\n")

    def handle_endtag(self, tag):
        if tag in _UNSAID:
            self.off = max(0, self.off - 1)
        elif tag in _BLOCKS:
            self.out.append("\n")

    def handle_data(self, data):
        if not self.off:
            self.out.append(re.sub(r"\s+", " ", data))


def read_html(text):
    """Its words; where it goes on after HTML_MOST, CUT_SAID as the last of them."""
    if len(text) > HTML_MOST:
        text = _KEPT.sub('""', text)
    r = _Reader()
    r.feed(text[:HTML_MOST])
    r.close()
    lines = [" ".join(x.split()) for x in "".join(r.out).split("\n")]
    return "\n".join([x for x in lines if x] + ([CUT_SAID] if len(text) > HTML_MOST else []))


def plain(v, is_html=False):
    """A text of the records as plain words; "" for anything that's neither text nor a number."""
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        return summary.fmt_num(v) if common.finite(v) else ""
    if not isinstance(v, str):
        return ""
    if is_html:
        v = read_html(v)
    elif _TAG.search(v):   # only its tags are any: another "<" is a word's
        at = [0, *(i for m in _TAG.finditer(v) for i in m.span()), len(v)]
        v = read_html("".join(v[a:b] if n % 2 else v[a:b].replace("<", "&lt;") for n, (a, b) in enumerate(zip(at, at[1:]))))
    return bidi.strip(v).replace("\r\n", "\n").strip()


# a character nobody sees, with no width or a blank one (Hangul's fillers); one that joins two letters or parts them (U+200C, U+200D) only where no letter beside it is Latin: another script's words need theirs, and emoji
_UNSEEN = re.compile("[\u00ad\u034f\u115f\u1160\u180e\u200b\u2060-\u2064\u206a-\u206f\u3164\ufeff\uffa0\U000e0001]|(?<![^\\x00-\u024f])[\u200c\u200d]|[\u200c\u200d](?![^\\x00-\u024f])")


def line(v):
    """A title or a line under one: as it is but for characters that turn it round, those that can't be seen, and line breaks, each a space."""
    if not isinstance(v, str):
        return ""
    v = _UNSEEN.sub("", bidi.strip(v)).strip()
    return v if len(some := v.splitlines()) < 2 else " ".join(x for x in map(str.strip, some) if x)


_DAYS, _MONTHS = "Mon Tue Wed Thu Fri Sat Sun".split(), "Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split()


def day_said(day):
    """A day (a date, or its ISO text) as the phone's sentences have it: "Dec 23, 2026"."""
    d = datetime.datetime.fromisoformat(day) if isinstance(day, str) else day
    return f"{_MONTHS[d.month - 1]} {d.day}, {d.year}"


def no_start(day):
    """Whether a start (its ISO text) is the first day there is: none."""
    return isinstance(day, str) and day.startswith("0001-")


def no_end(day):
    """Whether an end is of the last year there is: none."""
    return isinstance(day, str) and day.startswith("9999-")


def no_day(day):
    """Whether a day (its ISO text, whole or in part) is one that means there's none: records write a start or an end they don't have as a day of the year 1 or 9999."""
    return isinstance(day, str) and day[:4] in ("0001", "9999") and day[4:5] in ("", "-")


def time_said(hm):
    """"8:30 AM" of "08:30", its space one no line breaks at."""
    h = int(hm[:2])
    return f"{h % 12 or 12}:{hm[3:5]}\u00a0{'AM' if h < 12 else 'PM'}"


def moment_said(at):
    """"Wed, Nov 18, 2026, 8:30 AM" of "2026-11-18 08:30"."""
    return f"{_DAYS[datetime.date.fromisoformat(at[:10]).weekday()]}, {day_said(at[:10])}, {time_said(at[11:16])}"


def cut(s, most):
    return s if len(s) <= most else s[:most - 1].rstrip() + "…"
