"""QIF files for Costs (#1164, finance 5): what someone paid for care, from a Quicken Interchange Format file that
Quicken, KMyMoney or another money app exports, or that a bank's or card's website offers as a download. Sanguity
connects to nothing; this reads the file, nothing more.

A QIF file is lines of text, each a field's letter and its value (D date, T or U amount, P payee, M memo, N check
number, L category, and S, E and $ for a split part's category, memo and amount), its records each ended by "^", and
its sections started by header lines ("!Type:Bank", "!Account", "!Option:AutoSwitch"). It is recognised by its first
non-blank line being such a header, whatever its name, and read a line at a time (_records), never split into a
list: each line at most MAX_LINE characters and each field MAX_FIELD, at most _payments.MAX_ROWS records, MAX_PARTS
split lines and MAX_CATEGORIES categories and levels in the upload and MAX_SPLITS parts in a record, and a file over
50 MB refused by its size before it is read. Only the bank, card, cash and other asset or liability sections are
read: investment sections, the category, class and memorised lists, and any line before the first header are passed
over. An "!Account" record names the account of the sections after it (outside Quicken's AutoSwitch list, which only
lists accounts).

Most of a money app's records are not care, so a QIF upload is read twice (_payments, CHOOSES):
- first, for what to choose from, with no payments at all. An upload with categories (any record in it with one, as
  Quicken's and most money apps' exports have) offers them by level: "Medical" with every row under it, "and its
  subcategories", then "Medical:Doctor" and "Medical:Pharmacy" with theirs. One without (most banks' downloads) offers
  its accounts or files, to tick as all care (an HSA's card), and the payee words that name care, counted.
- then with the choice, when only the chosen rows leave parse. A chosen category takes in its subcategories, and a
  split record counts only its parts under a chosen category, as one payment (their sum and their memos). Money in
  under a chosen category, or hit by a chosen word, is a refund; in an account or file ticked as all care, money out is
  kept and money in never is.
What is remembered of a confirmed choice for the next QIF file (REMEMBERS, jobs._remember_choice) is its categories and
its words, never a file or account ticked as all care (banks name every download alike) nor how its dates read.

Dates: an apostrophe's year of one or two digits is in the 2000s ("1/ 2'26", as Quicken pads it, is 1/2/2026). Which of
a numeric date's first two numbers is the day is settled per file by what the file shows (a number over 12 is the day,
csv_labs._date_order). When nothing in a file settles it (every such date has both numbers 12 or under), the first read
asks how a sample reads ("Dates such as 4/1/2026 mean"), and a row whose date could be read either way is never
guessed: read with no answer, it is left out, and the warnings say how many, where, and where to answer. Dotted dates
are asked too. A two-digit year after a slash is read as csv_labs reads one (00-69 in the 2000s); a year written
below 1000 ("4/1/0026") is no date, never read as 2026.

Rows: a transfer (an L of "[Account]", or a split whose every part is one) is counted as a transfer and nothing else of
it is read. A row whose date or amount can't be read, or is too large, is said in the warnings by its file and its
place in it, never by what it holds; the first read and the chosen one skip the same rows. An amount is read exactly,
with decimal commas only when the file writes them so (_comma) and in no other shape. The payee is P, else M; the memo
M, else a check's number as "Check 1042"; in either, and in a split part's memo, a run of 9 or more digits is "…" and
its last four (_masked).

Never kept: address lines (A), cleared status (C), flags (F), split percentages (%), a category's class, a split's
unchosen parts (their categories, memos and amounts), investment sections, every list, an account record's
description, limit and balance, and of a run of 5 or more digits in an account's name (in any script, up to three
other marks between them) any but its last four ("Giro …4471"). QIF holds no account numbers of its own, only the
names people give their accounts.

Source keys: "payments-qif:h:" + a hash of the date, payee, amount, account and memo, with the record's own total and
memo, so a key is the same whatever is chosen and a later export overlapping an earlier one adds only what's new;
":2" for a repeat within a file. A key an earlier file of the upload made is that row listed twice, left out.
"""
import collections
import os
import re
from decimal import ROUND_HALF_UP, Decimal

from . import _payments as pay
from . import csv_labs as _csv
from .common import MAX_MONEY, says_impossible_dates, too_much_money, ymd

NAME = "payments-qif"
LABEL = "QIF"
CHOOSES = "qif"
REMEMBERS = ("categories", "words")

SECTIONS = frozenset({"bank", "cash", "ccard", "otha", "othl"})
MAX_SPLITS = 250        # parts kept of one split record; one past it is warned and not read
MAX_PARTS = 250_000     # split lines in an upload
MAX_LINE = 8192         # characters read of one line, from its start
MAX_FIELD = 4096        # characters kept of one field's value
MAX_CATEGORIES = 5_000  # categories and their levels in an upload, as the review counts them

NOT_QIF = "Not read: {rel} isn't a QIF file."
NO_QIF = "The upload has no QIF file (.qif) to read."
NO_TRANSACTIONS = ("The upload's QIF files hold no bank, card or cash transactions. Investment accounts and category "
                   "lists aren't read as payments.")
TOO_MANY = "{rel} has more than {n:,} transactions. Export or download a shorter span of dates and upload that."
TOO_MANY_PARTS = "{rel} holds more than {n:,} split lines, far more than a QIF file of payments does, so it was not read."
TOO_MANY_CATEGORIES = ("The upload's QIF files hold more than {n:,} categories and subcategories, far more than QIF files "
                       "of payments do, so none of them was read.")
TOO_BIG = "{rel} is larger than 50 MB, too large for a QIF file of payments, so it was not read."
NOT_TEXT = "{rel} couldn't be read as text, so it was not read."
UNSETTLED = ("Dates such as {sample} could be month first or day first, and nothing in their file settles it. Choose "
             "which under Change to read those rows.")
EITHER = "with a date that could be month first or day first"
CATEGORIES = ("categories", "Categories")
WHOLE = ("whole", "Accounts or files where every payment is care")
LEFT_OUT = ("transfers", "listed twice in the upload", "with no category")

# an amount with a decimal point (commas between groups of three) or a decimal comma (dots between them); the lookahead
# wants a digit first, or the mark and a digit, so neither matches empty text (an empty match at every place of a long
# text is what tests/test_importer_redos.py times as backtracking)
_POINT = re.compile(r"([-+]?)(?=[0-9]|\.[0-9])([0-9]{1,3}(?:,[0-9]{3}){1,4}|[0-9]{0,15})(?:\.([0-9]{0,12}))?")
_COMMA = re.compile(r"([-+]?)(?=[0-9]|,[0-9])([0-9]{1,3}(?:\.[0-9]{3}){1,4}|[0-9]{0,15})(?:,([0-9]{0,12}))?")
_CHECK = re.compile(r"[0-9]{1,10}")   # a check's number, as N gives it
MONTH_FIRST, DAY_FIRST = "month first", "day first"
MONTHS = ("January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November",
          "December")
# a date with an apostrophe before its year, as Quicken writes one ("3/2'26", "12/21'2020"), once its padding is out
_APOSTROPHE = re.compile(r"([0-9]{1,2})([/.-])([0-9]{1,2})'([0-9]{1,2}|[0-9]{4})")
_LOW_YEAR = re.compile(r"(?<![0-9])0[0-9]{3}(?![0-9])")   # a year written with four digits, below 1000 ("0026", "0000")
# a run of 5 or more digits (any script) in an account's name, up to 3 non-alphanumerics between them
_LONG = re.compile(r"\d(?:[\W_]{0,3}\d){4,}")
_NUMBER = re.compile(r"\d(?:[ -]?\d){8,}")   # 9 or more digits in a payee or memo: an account, card or other number


class TooMany(Exception):
    """Past the upload's records (what: "transactions") or split lines ("split lines")."""

    def __init__(self, what):
        super().__init__(what)
        self.what = what


def _header(line):
    """Whether a line is a QIF header: lower-cased, with its whitespace taken out, it starts "!type", "!option:" or
    "!clear:", or is "!account"."""
    h = re.sub(r"\s+", "", (line or "").lower())
    return h.startswith(("!type", "!option:", "!clear:")) or h == "!account"


def _first(path):
    """A file's first non-blank line, stripped, from its first 4,096 bytes; "" when it has none or can't be read. UTF-16
    broken in those bytes is read with the break replaced: still a QIF file, refused whole by _files (NOT_TEXT)."""
    try:
        text = _csv._read_text(path, limit=4096)
    except UnicodeError:   # (UTF-16 broken in its first 4 KB)
        try:
            with open(path, "rb") as f:
                text = f.read(4096).decode("utf-16", errors="replace")
        except OSError:
            return ""
    except (OSError, ValueError):
        return ""
    for line in text.split("\n"):
        if line.strip():
            return line.strip()
    return ""


def detect(files):
    """0.98 when any file in the upload is QIF (its first non-blank line a header), whatever its name; else 0."""
    return 0.98 if any(_header(_first(path)) for _, path in sorted(files.items())) else 0.0


def _records(text, room, parts_room):
    """The transaction records of one QIF file's text, in file order, and how many split lines they hold. Lines are
    taken one at a time (never split into a list), each at most MAX_LINE characters from its start; a field keeps its
    last value, at most MAX_FIELD characters, and a date or amount cut by either is "?", unreadable. Raises TooMany past
    `room` records or `parts_room` split lines."""
    out, parts, kind, account, listing, named, rec = [], 0, None, "", False, None, None

    def close():
        nonlocal rec, named, account
        if rec is not None:
            if len(out) >= room:
                raise TooMany("transactions")
            out.append(rec)
        elif kind == "account" and named is not None and not listing:
            account = named
        rec, named = None, None

    i, end = 0, len(text)
    while i < end:
        j = text.find("\n", i)
        j = end if j < 0 else j
        cut = j - i > MAX_LINE
        line, i = text[i:min(j, i + MAX_LINE)].strip(), j + 1
        if not line:
            continue
        if line[0] == "!":
            close()
            h = re.sub(r"\s+", "", line.lower())
            if h.startswith("!type"):
                kind = h[5:].lstrip(":")
            elif h == "!account":
                kind = "account"
            elif h in ("!option:autoswitch", "!clear:autoswitch"):
                listing = h.startswith("!option")
            continue
        if line[0] == "^":
            close()
            continue
        code, value = line[0].upper(), line[1:].strip()
        if (cut or len(value) > MAX_FIELD) and code in ("D", "T", "U", "$"):
            value = "?"   # a date or amount cut short is unreadable, never read as a shorter one
        value = value[:MAX_FIELD]
        if kind == "account":
            if code == "N":
                named = value
            continue
        if kind not in SECTIONS:
            continue
        if rec is None:
            rec = {"account": account, "D": "", "T": "", "U": "", "P": "", "M": "", "N": "", "L": "", "parts": [], "over": False}
        if code in ("D", "T", "U", "P", "M", "N", "L"):
            rec[code] = value
        elif code == "S":
            parts += 1
            if parts > parts_room:
                raise TooMany("split lines")
            if len(rec["parts"]) < MAX_SPLITS:
                rec["parts"].append({"S": value, "E": "", "$": ""})
            else:
                rec["over"] = True
        elif code in ("E", "$") and rec["parts"] and not rec["over"]:
            rec["parts"][-1][code] = value
    close()
    return out, parts


def _category(text):
    """A category as QIF writes it, read: (name, transfer). "[Account]" (a class after it or not) is a transfer;
    otherwise the class after "/" is dropped and the levels between ":" are each cleaned, the empty ones dropped, so
    "Medical : Doctor/Family" is "Medical:Doctor". ("", False) for none."""
    s = (text or "").strip()
    if s.startswith("["):
        return "", True
    levels = [x for x in (pay.clean(x, pay.NAME_MAX) for x in s.split("/", 1)[0].split(":")) if x]
    return pay.clean(":".join(levels), pay.NAME_MAX).rstrip(": "), False


def _ends(value, mark):
    """Whether a value ends with `mark` and one or two digits ("-12,50" with ",")."""
    _, sep, tail = value.rpartition(mark)
    return bool(sep) and 0 < len(tail) <= 2 and tail.isascii() and tail.isdigit()


def _comma(values):
    """Whether a file's amounts are written with decimal commas: some value ends "," and one or two digits ("-12,50"),
    and none "." and one or two ("-1.50"). Otherwise decimal points."""
    values = list(values)
    return any(_ends(v, ",") for v in values) and not any(_ends(v, ".") for v in values)


def _amount(text, comma):
    """An amount as the file writes it (a sign, digits with groups of three, a decimal point, or with `comma` a decimal
    comma and dots between groups), read exactly and rounded half up to the cent, away from zero; None when it isn't
    one in that shape."""
    m = (_COMMA if comma else _POINT).fullmatch((text or "").strip())
    if not m or not (m[2] or m[3]):
        return None
    whole = m[2].replace(",", "").replace(".", "")
    return Decimal(f"{m[1]}{whole or 0}.{m[3] or 0}").scaleb(2).to_integral_value(ROUND_HALF_UP).scaleb(-2)


def _date(text):
    """A QIF date's text, shaped as csv_labs reads one: stripped, the spaces Quicken pads with after a separator taken
    out ("1/ 2'26"), and an apostrophe year made four digits ("3/2'26" is 3/2/2026: the apostrophe says the 2000s)."""
    s = re.sub(r"(?<=[/.'-])\s+", "", (text or "").strip())
    m = _APOSTROPHE.fullmatch(s)
    if not m:
        return s
    year = int(m[4]) if len(m[4]) == 4 else 2000 + int(m[4])
    return f"{m[1]}{m[2]}{m[3]}{m[2]}{year:04d}"


def _dates(values, answer=None):
    """One file's D values, read: [(day or None, how)], how "read", "either" (it could be month first or day first and
    nothing in the file settles it: read by `answer`, "month first" or "day first", and with none it has no day),
    "bad" (no date) or "gone" (not on the calendar, noted by common.ymd for says_impossible_dates)."""
    shaped = [_date(v) for v in values]
    order, guessed = _csv._date_order(shaped)
    out = []
    for s in shaped:
        p = _csv._date_parts(s)
        if not p or p[2]:
            out.append((None, "bad"))
            continue
        # a year written below 1000 is none: never 2026 or 2000 by the pivot ("4/1/0026", "4/1/0000"), never asked about
        y = p[1][0] if p[0] == "ymd" else p[1][2]
        if not 1000 <= y < 10000 or _LOW_YEAR.search(s):
            out.append((None, "bad"))
            continue
        how = "read"
        if p[0] == "ymd":
            y, mo, d = p[1]
        else:
            a, b, y, sep = p[1]
            if a > 12 or a == b:
                d, mo = a, b
            elif b > 12 or not a or not b:   # (a 0 is on no calendar either way: noted, never asked)
                d, mo = b, a
            elif sep in guessed or order.get(sep) is None:
                how = "either"
                if answer not in (MONTH_FIRST, DAY_FIRST):
                    out.append((None, how))
                    continue
                d, mo = (a, b) if answer == DAY_FIRST else (b, a)
            else:
                d, mo = (a, b) if order[sep] else (b, a)
        day = ymd(f"{y:04d}-{mo:02d}-{d:02d}")
        out.append((day, how) if day else (None, "gone"))
    return out


def _account(name):
    """An account's name as it's shown and kept: cleaned, then each run of 5 or more digits, in any script and with up
    to three other marks between them, "…" and its last four ("Giro 000123454471" and "Card 4111 - 2222 - 3333 - 5678"
    are "Giro …4471" and "Card …5678")."""
    masked = _LONG.sub(lambda m: "…" + "".join(c for c in m[0] if c.isdecimal())[-4:], pay.clean(name, MAX_FIELD))
    return pay.clean(masked, pay.ACCOUNT_MAX)


def _masked(text):
    """A payee's or memo's text with each run of 9 or more digits "…" and its last four."""
    return _NUMBER.sub(lambda m: "…" + "".join(c for c in m[0] if c.isdecimal())[-4:], text)


def _files(files):
    """[(rel, records)] for each QIF file of the upload, sorted, and the warnings for the others. ValueError for none,
    for a file over 50 MB or that can't be read as text, past _payments.MAX_ROWS records, MAX_PARTS split lines or
    MAX_CATEGORIES categories and levels in the upload, and for QIF files with no transaction records at all."""
    warn, found, n, parts, levels = _csv._Warnings(), [], 0, 0, set()
    for rel in sorted(files):
        path = files[rel]
        if not _header(_first(path)):
            warn.add(NOT_QIF.format(rel=rel))
            continue
        if os.path.getsize(path) > _csv.MAX_BYTES:
            raise ValueError(TOO_BIG.format(rel=rel))
        try:
            text = _csv._read_text(path)
        except UnicodeError:   # UTF-16 cut half a character in, or half a surrogate pair
            raise ValueError(NOT_TEXT.format(rel=rel)) from None
        try:
            records, split = _records(text, pay.MAX_ROWS - n, MAX_PARTS - parts)
        except TooMany as e:
            if e.what == "transactions":
                raise ValueError(TOO_MANY.format(rel=rel, n=pay.MAX_ROWS)) from None
            raise ValueError(TOO_MANY_PARTS.format(rel=rel, n=MAX_PARTS)) from None
        del text
        for rec in records:   # counted by level as the review counts them: each distinct one past the cap would cost
            for cat in _cats(rec)[0]:   # memory the upload's other caps don't bound (an export's are a few hundred)
                levels.update(_levels(cat))
                if len(levels) > MAX_CATEGORIES:
                    raise ValueError(TOO_MANY_CATEGORIES.format(n=MAX_CATEGORIES))
        n, parts = n + len(records), parts + split
        found.append((rel, records))
    if not found:
        raise ValueError(NO_QIF)
    if not n:
        raise ValueError(NO_TRANSACTIONS)
    return found, warn


def _cats(rec):
    """A record's categories, and whether it is a transfer. With split parts, each part's that isn't a transfer (L is
    then ignored: Quicken writes the first part's there), and it is a transfer when every part is one; without, its L."""
    if rec["parts"]:
        read = [_category(p["S"]) for p in rec["parts"]]
        return [c for c, t in read if c and not t], all(t for _, t in read)
    cat, transfer = _category(rec["L"])
    return [cat] if cat else [], transfer


def _levels(name):
    """A category and every level above it: "Medical:Doctor" is "Medical" and "Medical:Doctor"."""
    parts = name.split(":")
    return [":".join(parts[:i + 1]) for i in range(len(parts))]


def _read(found, warn, answer):
    """Every transaction record of the upload, read: [{"rel", "n" (its place in its file), "day" (None for none, or for
    one that could be read either way with no answer), "either", "sample" (such a date's (a, b, year, separator)), "ok"
    (no transfer, not warned), "transfer", "twice" (its key made by an earlier file of the upload), "key", "payee",
    "memo", "account" (its label as shown and kept, " (2)" for a second account of one label), "whole" (that label, or
    the file's name for a section with no account), "amount" (the record's own total, a Decimal, negative for money
    out), "cats", "cat" (its L's, without parts), "parts" ([{"cat", "transfer", "amount", "memo"}])}], and the days
    read. A warned row is said by its file and its place, never by what it holds; a transfer is never warned."""
    out, days, earlier, labels, used = [], [], set(), {}, collections.Counter()
    for rel, records in found:
        comma = _comma(v for r in records for v in (r["T"], r["U"], *(p["$"] for p in r["parts"])))
        keys, made = pay.Keys(NAME), set()
        for n, (rec, (day, how)) in enumerate(zip(records, _dates([r["D"] for r in records], answer)), 1):
            where = f"{rel} transaction {n}"
            name = pay.clean(rec["account"], MAX_FIELD)
            if name not in labels:   # (files sorted, records in file order) one label an account
                base = _account(name)
                used[base] += 1
                k = f" ({used[base]})" if base and used[base] > 1 else ""
                labels[name] = (base, base[:pay.ACCOUNT_MAX - len(k)] + k)
            base, shown = labels[name]
            if day:
                days.append(day)
            cats, transfer = _cats(rec)
            parts = []
            for p in rec["parts"]:
                cat, moved = _category(p["S"])
                parts.append({"cat": cat, "transfer": moved, "amount": _amount(p["$"], comma), "memo": _masked(p["E"])})
            cell = rec["T"] or rec["U"]
            own = _amount(cell, comma)
            total = own if own is not None or not parts else sum(p["amount"] or 0 for p in parts if not p["transfer"])
            payee = _masked(rec["P"] or rec["M"])
            memo = _masked(rec["M"]) or (f"Check {rec['N']}" if _CHECK.fullmatch(rec["N"]) else "")
            ok = False
            if transfer:   # counted as one, nothing else of it read
                pass
            elif rec["over"]:
                warn.row(f"with more than {MAX_SPLITS} split lines", where)
            elif how == "bad":
                warn.row("with a date that couldn't be read", where)
            elif how == "gone":   # said once for the upload, by says_impossible_dates
                pass
            elif not parts:
                if not cell or (own is not None and not own):
                    warn.row("with no amount", where)
                elif own is None:
                    warn.row("with an amount that couldn't be read", where)
                elif too_much_money(own):   # _payments.payment() would drop it: the first read doesn't offer it either
                    warn.row(f"with an amount too large to be one (at most ${MAX_MONEY:,.0f})", where)
                else:
                    ok = True
            else:
                spent = [p["amount"] for p in parts if not p["transfer"]]
                if any(a is None for a in spent):
                    warn.row("with an amount that couldn't be read", where)
                elif any(too_much_money(a) for a in spent) or too_much_money(sum(abs(a) for a in spent)):   # (their sum too)
                    warn.row(f"with an amount too large to be one (at most ${MAX_MONEY:,.0f})", where)
                else:
                    ok = True
            key = None
            if ok and day:
                key = keys(day, pay.clean(payee, pay.PAYEE_MAX), f"{-total:.2f}", pay.clean(base, pay.ACCOUNT_MAX),
                           pay.clean(memo, pay.MEMO_MAX))
                made.add(key)
            out.append({"rel": rel, "n": n, "day": day, "either": how == "either",
                        "sample": _csv._date_parts(_date(rec["D"]))[1] if how == "either" else None, "ok": ok,
                        "transfer": transfer, "twice": key in earlier, "key": key, "payee": payee, "memo": memo,
                        "account": shown, "whole": pay.clean(shown or rel, pay.NAME_MAX), "amount": total, "cats": cats,
                        "cat": cats[0] if cats and not parts else "", "parts": parts})
        earlier |= made
    return out, days


def _text(r):
    return f"{r['payee']} {r['memo']}"


def _question(unsure):
    """The question asked when some rows' dates could be month first or day first: a sample, the first such row's, read
    both ways, with how many rows each answer reads. Built here, not by _payments.offer, so month first stays first."""
    a, b, y, sep = unsure[0]["sample"]
    k = len(unsure)
    return {"key": "dates", "label": f"Dates such as {a}{sep}{b}{sep}{y} mean", "more": 0, "items": [
        {"name": MONTH_FIRST, "n": k, "label": f"{b} {MONTHS[a - 1]} {y}, month first"},
        {"name": DAY_FIRST, "n": k, "label": f"{a} {MONTHS[b - 1]} {y}, day first"}]}


def _answer(v):
    """How the dates question was answered: "month first" or "day first" when exactly one of them was chosen, else
    None (neither, both, or something else)."""
    picked = {x for x in v if x in (MONTH_FIRST, DAY_FIRST)} if isinstance(v, list) else set()
    return picked.pop() if len(picked) == 1 else None


@says_impossible_dates
def parse(files, choose=None, hints=()):
    """The upload's QIF files, read: {"data": data.json shape, "warnings": [...], "choices": what to choose from}, and
    with a choice, "choice" and the chosen payments. A first read (choose None, or a choice holding none of its kind's
    keys: categories, or whole and words) holds no payments. Raises ValueError when no file is QIF, for a file too large
    or that can't be read, past the upload's caps, or when no QIF file holds a bank, card or cash transaction."""
    found, warn = _files(files)
    with_cats = any(_cats(rec)[0] for _, records in found for rec in records)
    mine = (CATEGORIES[0],) if with_cats else ("whole", "words")
    chosen = isinstance(choose, dict) and any(k in choose for k in mine)
    read, days = _read(found, warn, _answer(choose.get("dates")) if chosen else None)

    payable = [r for r in read if r["ok"] and not r["twice"]]
    unsure = [r for r in read if r["ok"] and r["either"]]
    unread = [r for r in unsure if not r["day"]]
    lists = [_question(unsure)] if unsure else []
    if with_cats:
        counts = collections.Counter()
        for r in payable:
            counts.update({x for c in r["cats"] for x in _levels(c)})
        parents = {x.rsplit(":", 1)[0] for x in counts if ":" in x}
        lists.append(pay.offer(*CATEGORIES, counts, labels={x: f"{x} and its subcategories" for x in parents}))
        words = None
    else:
        whole = collections.Counter(r["whole"] for r in payable if r["amount"] < 0)
        if whole:
            lists.append(pay.offer(*WHOLE, whole))
        words = pay.suggest([_text(r) for r in payable], hints)
    choices = pay.choices(len(read), [] if unread else days, lists, flags=[], words=words)
    data = {"events": [], "details": {}, "labs": [], "costs": [], "outOfPocket": {"payments": []}}
    out = {"data": data, "warnings": warn.list(), "choices": choices}
    if not chosen:
        return out
    if unread:   # never guessed: said once, and each row by its place
        a, b, y, sep = unread[0]["sample"]
        warn.add(UNSETTLED.format(sample=f"{a}{sep}{b}{sep}{y}"))
        for r in unread:
            warn.row(EITHER, f"{r['rel']} transaction {r['n']}")
    picked = set(_names(choose.get(CATEGORIES[0])))
    whole, words = set(_names(choose.get("whole"))), _names(choose.get("words"))
    payments, left = [], collections.Counter()
    for r in read:
        if r["transfer"]:
            left["transfers"] += 1
        elif not r["ok"] or not r["day"]:
            continue
        elif r["twice"]:
            left["listed twice in the upload"] += 1
        elif with_cats and not r["cats"]:
            left["with no category"] += 1
        else:
            p = _by_category(r, picked) if with_cats else _payment(r, r["amount"], r["memo"], "") if _kept(r, whole, words) else None
            if p:
                payments.append(p)
    payments.sort(key=lambda p: (p["d"], p["payee"].lower(), p["amount"]))
    data["outOfPocket"]["payments"] = payments
    applied = {"dates": choose["dates"]} if unsure and "dates" in choose else {}
    applied.update((k, choose[k]) for k in mine if k in choose)
    out["warnings"] = warn.list()
    out["choice"] = pay.applied(applied, read=len(read), kept=len(payments), left_out=[(left[w], w) for w in LEFT_OUT])
    return out


def _names(v):
    """A choice's list, its texts only; anything but a list is none."""
    return [x for x in v if isinstance(x, str)] if isinstance(v, list) else []


def _chosen(name, picked):
    """Whether a category is chosen: it, or a level above it, is in `picked` ("Medical" takes in "Medical:Doctor")."""
    return any(x in picked for x in _levels(name))


def _by_category(r, picked):
    """A row with categories as a payment when chosen, else None. Without parts, its category chosen; with parts, the
    sum of those under a chosen category (none of the others: not their categories, memos or amounts), their memos, or
    the record's own; a sum of zero is no payment."""
    if not r["parts"]:
        return _payment(r, r["amount"], r["memo"], r["cat"]) if _chosen(r["cat"], picked) else None
    mine = [p for p in r["parts"] if not p["transfer"] and p["cat"] and _chosen(p["cat"], picked)]
    amount = sum(p["amount"] for p in mine)
    if not mine or not amount:
        return None
    return _payment(r, amount, "; ".join(p["memo"] for p in mine if p["memo"]) or r["memo"], mine[0]["cat"])


def _kept(r, whole, words):
    """Whether a row with no categories is chosen: in an account or file ticked as all care, money out; elsewhere, a
    row whose payee or memo a chosen word starts a word of, money in as a refund."""
    if r["whole"] in whole:
        return r["amount"] < 0
    return any(pay.hits(_text(r), w) for w in words)


def _payment(r, amount, memo, category):
    """A chosen row as a payment: money out paid with its account (as labelled), money in a refund (negative). The
    amount, exact until here and rounded to the cent in _amount, becomes a float only now."""
    return pay.payment(r["day"], r["payee"], float(-amount), r["account"], memo, category, None, key=r["key"])
