"""Reading a scanned lab report with tolerance (addendum 2026-12-12 §2-3, scanned lab results 1b, #1672).

A recognised scanned page may carry lone specks between words and a flag glued to its value. `unstray` removes whole
stray tokens (each is reported, so it can be marked) and `tolerant` wraps a layout so a glued flag is split into its
own cell. Neither changes a character that was read: a stray token is removed whole and a split inserts one space.
Pure: no I/O, no clock; standard library only, so the sandbox child and the tests can both import it.
"""
import re

STRAY_CHARS = ".,:;'\"`|!_~‘’“”·•"
STRAY = re.compile(r"(?<!\S)[" + re.escape(STRAY_CHARS) + r"]{1,2}(?!\S)")
GLUED = re.compile(r"([<>]?=?\d[\d.,]*)(HH|LL|H|L|AA|A)")
UNSURE_BELOW = 80   # a line's words (stray tokens apart) below this confidence are marked


def unstray(line):
    """(text, removed, keep): the line without its stray tokens, the tokens removed, and for each character of text its
    index in line. A stray token before the first real word becomes spaces (columns stay); any other is deleted along
    with one space to its left."""
    out, removed, keep, pos = [], [], [], 0
    seen_word = False
    for m in STRAY.finditer(line):
        before = line[pos:m.start()]
        if not seen_word and not re.search(r"\S", line[:m.start()]):
            # nothing real yet: the token becomes spaces
            out.append(before + " " * (m.end() - m.start()))
            keep.extend(range(pos, m.start()))
            # the blanked token's places point at a neighbouring space, so line[keep[i]] is text[i]
            space = m.start() - 1 if m.start() > 0 else m.end()
            keep.extend([space] * (m.end() - m.start()))
            removed.append(m.group())
            pos = m.end()
            continue
        seen_word = True
        ls = m.start()
        while ls > pos and line[ls - 1] == " ":
            ls -= 1
        end = m.end()
        while end < len(line) and line[end] == " ":
            end += 1
        left, right = m.start() - ls, end - m.end()
        out.append(line[pos:ls])
        keep.extend(range(pos, ls))
        # the token goes with one space of its left gap; the gap that stays is the wider of the two sides (a column
        # gap stays a gap, two words are never joined), and is made of spaces that were on the line
        gap = 0 if end == len(line) else (max(left - 1, right, 1) if left else right)
        spaces = list(range(ls, m.start())) + list(range(m.end(), end))
        out.append(" " * gap)
        keep.extend(spaces[:gap])
        removed.append(m.group())
        pos = end
    if not removed:
        return line, [], list(range(len(line)))
    out.append(line[pos:])
    keep.extend(range(pos, len(line)))
    return "".join(out), removed, keep


class _Tolerant:
    def __init__(self, lay):
        self._lay = lay

    def __getattr__(self, name):
        return getattr(self._lay, name)

    def row(self, cells):
        got = self._lay.row(cells)
        if got is not None:
            return got
        for i in range(1, len(cells) - 1):
            m = GLUED.fullmatch(cells[i])
            if m:
                got = self._lay.row(cells[:i] + [m.group(1) + " " + m.group(2)] + cells[i + 1:])
                if got is not None:
                    got["_glued"] = cells[i]
                    return got
        return None


def tolerant(lay):
    return _Tolerant(lay)
