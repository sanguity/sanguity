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


def _gap(left, right):
    """How many spaces stay where a speck was taken out, given the spaces on its left and right: the wider side (the
    speck goes with one space of the left), and a gap that was a column gap (two or more) stays one."""
    return max(left - 1, right, 2 if left - 1 + right >= 2 else 1)


def unstray(line):
    """(text, removed, keep): the line without its stray tokens, the tokens removed, and for each character of text its
    index in line (line[keep[i]] == text[i]). A stray token before the line's first real word becomes spaces (the
    indent stays). Any other is deleted with one space of its left gap, the gap that stays being `_gap`'s; a run of
    specks is one gap, counted once. A speck at the end takes the spaces before it."""
    toks = [(m.start(), m.end(), bool(STRAY.fullmatch(m.group()))) for m in re.finditer(r"\S+", line)]
    if not any(t[2] for t in toks):
        return line, [], list(range(len(line)))
    first_real = next((i for i, t in enumerate(toks) if not t[2]), len(toks))
    blank = line.find(" ")
    out, keep, removed, pos, i = [], [], [], 0, 0
    while i < len(toks):
        s, e, stray = toks[i]
        if not stray:
            out.append(line[pos:e])
            keep.extend(range(pos, e))
            pos = e
            i += 1
        elif i < first_real:
            out.append(line[pos:s])
            keep.extend(range(pos, s))
            if blank >= 0:
                out.append(" " * (e - s))
                keep.extend([blank] * (e - s))
            removed.append(line[s:e])
            pos = e
            i += 1
        else:
            cur = list(range(pos, s))
            out.append("")
            while i < len(toks) and toks[i][2]:
                s, e, _ = toks[i]
                nxt = toks[i + 1][0] if i + 1 < len(toks) else len(line)
                last = i + 1 == len(toks)
                right = list(range(e, nxt))
                cur = [] if last else (cur + right)[:_gap(len(cur), len(right))]
                removed.append(line[s:e])
                pos = nxt
                i += 1
            out.append("".join(line[j] for j in cur))   # the gap's own whitespace (a tab, a no-break space)
            keep.extend(cur)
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
