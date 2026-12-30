"""What the finance formats share (Firefly III, Actual Budget, OFX/QFX, QIF; #1164, design §5.2).

A payments file holds every payment its owner made, and most of them are not care. So an importer that CHOOSES (its
CHOOSES attribute names its format) is read twice: first for the names and counts to choose from, with no payments;
then with a choice, and only the chosen rows ever leave `parse`. The first read offers, in `summary.choices`:

  {"total", "from", "to", "lists": [{"key", "label", "items": [{"name", "n", "label"?}], "more"}],
   "flags": [{"key", "label", "on"}], "words": {"label", "suggested": [{"word", "n"}], "of"} | None}

and a read with a choice adds `summary.choice = {"applied", "read", "kept", "left_out": [{"n", "what"}]}`. A choice is
`{list key: [names], flag key: bool, "words": [words]}`; `check` accepts one only if it was made from what was offered.

This file holds the choice and its check, the helpers that filter and key a row, text cleaning, and the care words and
codes. It imports only the standard library and its neighbours, and contacts nothing: it reads what it is given.
"""
import collections
import math
import re
import unicodedata

from ._claims import hkey
from .common import Check, too_much_money

MAX_ROWS = 50_000
MAX_OFFERED = 500
MAX_WORDS = 60
MAX_WORD = 40
MAX_HINTS = 30
NAME_MAX = 120
ENDINGS = (".csv", ".tsv", ".txt", ".ofx", ".qfx", ".qbo", ".qif")   # of the names a payments file has (csv_labs', _ofx's and QIF's)
PAYEE_MAX = 200
MEMO_MAX = 500
ACCOUNT_MAX = 120
FORMATS = ("firefly", "actual", "ofx", "qif", "csv")
ALL = "all"         # (finance 7) a payments spreadsheet's switch: every row is care
BEFORE = "before"   # (#1956) a payment's key as the 0.3 reader made it: found as already here by, never saved
REREAD = "reread"   # {field: amount as an earlier release read it} of a record whose key holds it: such an amount here is corrected in place; never saved

# Merchant category codes and words that name care, as the design lists them (§5.2).
CARE_CODES = frozenset({"4119", "5047", "5122", "5912", "5975", "5976", "8011", "8021", "8031", "8041", "8042", "8043",
                        "8049", "8050", "8062", "8071", "8099"})
CARE_WORDS = ("pharmacy", "dental", "dentist", "medical", "clinic", "hospital", "optometr", "urgent care", "lab",
              "physical therapy", "orthodont")

# what a payment was for (#1163; moved here from payments_csv in finance 7, which imports them back)
GROUPS = (("Health insurance premiums", r"\binsurance[\s-]+premium"), ("Pharmacy", r"pharm|\brx\b|prescription|drug"),
          ("Dental", r"dental|dentist|orthodont"), ("Vision", r"vision|optic|optometr|eye ?care|glasses|contact lens"),
          ("Equipment & supplies", r"equipment|supplies|supply|device"))
KNOWN = ("Medical bills", "Pharmacy", "Health insurance premiums", "Dental", "Vision", "Equipment & supplies", "Other medical")

REFUSED = "Choose only from what this file's review offered."
WORDS_LABEL = "Payees with these words"

# (finance 6) each kind of payments file as Profile → Dashboard → Costs names what it remembers of it
# (settings.CHOICES["costs.paymentChoices"]): its importer's LABEL, the lists and switches its review offers by the
# names it offers them by, and its payee words' legend (None: it has none). tests/test_importer_payments.py keeps them
# the importers' own. "actual" has no importer since 2026-12-18 (test_jobs' stand-in uses its key).
KINDS = {
    "csv": {"label": "Payments spreadsheet (CSV)", "lists": {"categories": "Categories"}, "flags": {}, "words": WORDS_LABEL},
    "firefly": {"label": "Firefly III", "lists": {"categories": "Categories", "tags": "Tags", "budgets": "Budgets"},
                "flags": {"deposits": "Count deposits in these as refunds"}, "words": None},
    "ofx": {"label": "OFX or QFX", "lists": {"whole": "Accounts where every payment is care"},
            "flags": {"codes": "Merchants whose code says health care"}, "words": WORDS_LABEL},
    "qif": {"label": "QIF", "lists": {"categories": "Categories"}, "flags": {}, "words": WORDS_LABEL},
    "actual": {"label": "Actual Budget", "lists": {"categories": "Categories", "groups": "Category groups"},
               "flags": {"deposits": "Count deposits in these as refunds"}, "words": WORDS_LABEL},
}

_DAY = re.compile(r"^[0-9]{4}-[0-9]{2}-[0-9]{2}$")
_KEY = re.compile(r"^[a-z]{1,20}$")
# 9 or more digits (any script) in a payee or memo, up to 3 of whitespace, dashes or minus signs between them: a card's,
# an account's or other number (fix round 1: "4111 - 1111 - 1111 - 1111" too)
LONG_NUMBER = re.compile(r"\d(?:[\s\-‐-―−]{0,3}\d){8,}")
# 5 or more digits (any script) in an account's name, up to 3 non-alphanumerics between (finance 5, fin5-review I1)
ACCOUNT_NUMBER = re.compile(r"\d(?:[\W_]{0,3}\d){4,}")
# 9 or more digits (any script) in a file's name, up to 3 non-alphanumerics (incl. "_" and ".") between them (#1956)
# but for a date as banks write one there (2026-01-31, 01_31_2026), which is matched first and kept
_FILE_DATE = (r"(?<!\d)(?:(?:19|20)\d\d([-_.])(?:0[1-9]|1[0-2])\%d(?:0[1-9]|[12]\d|3[01])"
              r"|(?:0[1-9]|[12]\d|3[01])([-_.])(?:0[1-9]|[12]\d|3[01])\%d(?:19|20)\d\d)(?!\d)")
FILE_NUMBER = re.compile(rf"(?P<date>{_FILE_DATE % (2, 3)})|\d(?:[\W_]{{0,3}}(?!{_FILE_DATE % (4, 5)})\d){{8,}}")
_EXT = re.compile(r"\.(?:[A-Za-z][A-Za-z0-9]{0,7}|\d{1,2})")


def group_of(category, *texts):
    """What a payment was for: its category as written where it's one of Type records in's (KNOWN) or names a
    premium ("Dental insurance premiums"); else GROUPS' first that fits the category, memo or payee (a premium there
    only as "insurance premium": "Premium Eyewear Outlet" is spending on glasses); else medical
    bills."""
    if category and (category.lower() in {k.lower() for k in KNOWN} or re.search(r"premium", category, re.I)):
        return next((k for k in KNOWN if k.lower() == category.lower()), category)
    t = " ".join(x for x in (category, *texts) if x)
    return next((g for g, rx in GROUPS if re.search(rx, t, re.I)), "Medical bills")


def _last_four(m):
    if m.groupdict().get("date"):   # (a date in a file's name)
        return m[0]
    return "…" + "".join(c for c in m[0] if c.isdecimal())[-4:]


def _masking(rx, text):
    """text with each run rx finds "…" and its last four, found in the text as clean() keeps it (no control, format or
    direction marks, whitespace runs one space), so nothing clean() takes out can keep a number whole past the mask;
    the text as given when nothing was masked, so a key made of it is the same as before (fix round 1)."""
    if not isinstance(text, str):
        return ""
    out, n = rx.subn(_last_four, clean(text, len(text)))
    return out if n else text


def masked(text):
    """A payee's or memo's text with each run of 9 or more digits "…" and its last four (#1956)."""
    return _masking(LONG_NUMBER, text)


def masked_account(text):
    """An account's name with each run of 5 or more digits "…" and its last four."""
    return _masking(ACCOUNT_NUMBER, text)


def _splitext(name):
    sep = name.rfind("/") + 1
    dot = name.rfind(".", sep)
    if dot <= sep or not name[sep:dot].strip(".") or not _EXT.fullmatch(name[dot:]):
        return name, ""
    return name[:dot], name[dot:]


def masked_filename(name):
    """A payments file's name with each run of 9 or more digits (incl. "_" and "." between) "…" and its last four,
    a written date in it kept, checked on the stem without its extension so an extension never joins digits (#1956)."""
    if not isinstance(name, str):
        return ""
    stem, ext = _splitext(name)
    out = _masking(FILE_NUMBER, stem)
    return name if out == clean(stem, len(stem)) else out + ext   # (nothing masked but a date found: as given)


def clean(text, most):
    """A text from a file, safe to keep and show: every control, format and direction character out, whitespace runs
    to one space, cut to `most` characters. Anything but a string is empty."""
    if not isinstance(text, str):
        return ""
    kept = "".join(" " if ch.isspace() else ch for ch in text if ch.isspace() or unicodedata.category(ch)[0] != "C")
    return " ".join(kept.split())[:most]


def even(text):
    """Lower-cased, every run of non-alphanumerics one space, stripped."""
    return " ".join(re.sub(r"[\W_]+", " ", text.lower()).split()) if isinstance(text, str) else ""


def hits(text, word):
    """Whether `word` starts a word of `text` (case and punctuation ignored); no regular expression on the file's text."""
    w = even(word)
    return bool(w) and (" " + even(text)).find(" " + w) >= 0


def suggest(texts, hints=()):
    """The care words (then `hints`, the profile's own) that hit these texts, each with how many, commonest first."""
    seen, words = set(), []
    for w in (*CARE_WORDS, *list(hints)[:MAX_HINTS]):
        w = clean(w, MAX_WORD)
        e = even(w)
        if e and e not in seen:
            seen.add(e)
            words.append((w, e))
    folded = [" " + even(t) for t in texts]
    found = []
    for w, e in words:
        n = sum(1 for t in folded if t.find(" " + e) >= 0)
        if n:
            found.append({"word": w, "n": n})
    found.sort(key=lambda x: (-x["n"], x["word"]))
    return {"label": WORDS_LABEL, "of": len(texts), "suggested": found[:MAX_WORDS]}


def offer(key, label, counts, labels=None):
    """A list to choose from: names with how many rows each, commonest first, the first MAX_OFFERED, `more` past it."""
    merged = collections.Counter()
    for name, n in counts.items():
        name = clean(name, NAME_MAX)
        if name:
            merged[name] += n
    ranked = sorted(merged.items(), key=lambda x: (-x[1], x[0]))
    items = []
    for name, n in ranked[:MAX_OFFERED]:
        item = {"name": name, "n": n}
        if labels and labels.get(name):
            item["label"] = clean(labels[name], NAME_MAX)
        items.append(item)
    return {"key": key, "label": label, "items": items, "more": max(0, len(ranked) - MAX_OFFERED)}


def choices(total, days, lists, flags=(), words=None):
    """What a first read offers: the row count, the dates' span, the lists, flags and words."""
    ok = sorted(d for d in days if isinstance(d, str) and _DAY.match(d))
    return {"total": total, "from": ok[0] if ok else None, "to": ok[-1] if ok else None, "lists": list(lists),
            "flags": [dict(f) for f in flags], "words": words}


def offered(v):
    """Whether v has the shape choices() gives: checked where what read the file isn't trusted (phone mode, jobs._read)."""
    def count(n):
        return type(n) is int and n >= 0

    def text(s):
        return isinstance(s, str) and len(s) <= NAME_MAX

    def items(x, key, most):
        return isinstance(x, list) and len(x) <= most and all(
            isinstance(i, dict) and text(i.get(key)) and count(i.get("n")) and text(i.get("label", "")) for i in x)

    words = v.get("words") if isinstance(v, dict) else 0
    return (isinstance(v, dict) and count(v.get("total")) and isinstance(v.get("lists"), list) and isinstance(v.get("flags"), list)
            and all(v.get(k) is None or isinstance(v[k], str) and _DAY.match(v[k]) for k in ("from", "to"))
            and all(isinstance(x, dict) and _KEY.match(str(x.get("key"))) and text(x.get("label")) and count(x.get("more"))
                    and items(x.get("items"), "name", MAX_OFFERED) for x in v["lists"])
            and all(isinstance(x, dict) and _KEY.match(str(x.get("key"))) and text(x.get("label")) for x in v["flags"])
            and (words is None or isinstance(words, dict) and text(words.get("label")) and count(words.get("of"))
                 and items(words.get("suggested"), "word", MAX_WORDS)))


def _words(v):
    if not isinstance(v, list) or len(v) > MAX_WORDS:
        raise ValueError(REFUSED)
    out, seen = [], set()
    for w in v:
        if not isinstance(w, str) or len(w) > MAX_WORD:
            raise ValueError(REFUSED)
        w = clean(w, MAX_WORD)
        e = even(w)
        if not e:
            raise ValueError(REFUSED)
        if e not in seen:
            seen.add(e)
            out.append(w)
    return out


def check(sent, offered):
    """A choice sent back, checked against what was offered; the choice to read with, or ValueError(REFUSED), which
    never repeats the text sent."""
    if not isinstance(sent, dict) or not sent:
        raise ValueError(REFUSED)
    lists = {x["key"]: {i["name"] for i in x["items"]} for x in offered.get("lists") or []}
    flags = {x["key"]: x.get("on") for x in offered.get("flags") or []}
    has_words = bool(offered.get("words"))
    for k, v in sent.items():
        if k in lists:
            if not isinstance(v, list) or len(v) > MAX_OFFERED or not all(isinstance(n, str) and n in lists[k] for n in v):
                raise ValueError(REFUSED)
        elif k in flags:
            if not isinstance(v, bool):
                raise ValueError(REFUSED)
        elif not (k == "words" and has_words):
            raise ValueError(REFUSED)
    out = {k: sorted(set(sent.get(k, []))) for k in lists}
    out.update({k: sent.get(k, bool(on)) for k, on in flags.items()})
    if has_words:
        out["words"] = _words(sent.get("words", []))
    return out


def clean_choice(v):
    """A remembered choice, in its stored shape, with no offered list to check against."""
    if not isinstance(v, dict) or len(v) > 10:
        raise ValueError("A remembered choice is a few lists and switches.")
    out = {}
    for k, x in v.items():
        if not isinstance(k, str) or not _KEY.match(k):
            raise ValueError("A remembered choice has a name it can't keep.")
        if isinstance(x, bool):
            out[k] = x
        elif isinstance(x, list):
            if k == "words":
                out[k] = _words_stored(x)
            elif len(x) > MAX_OFFERED or not all(isinstance(n, str) for n in x):
                raise ValueError("A remembered list is too long or isn't names.")
            else:
                out[k] = [n for n in (clean(n, NAME_MAX) for n in x) if n]
        else:
            raise ValueError("A remembered choice holds lists and switches.")
    return out


def _words_stored(x):
    if len(x) > MAX_WORDS or not all(isinstance(w, str) and len(w) <= MAX_WORD for w in x):
        raise ValueError("A remembered list of words is too long.")
    return [w for w in (clean(w, MAX_WORD) for w in x) if w]


def _as_list(v):
    """A row's value as a list of names: a text is one, a list is itself, anything else (a missing column) none."""
    return [v] if isinstance(v, str) else v if isinstance(v, list) else []


def picked(choice, values, text):
    """Whether a row is chosen: a value in a chosen list, or a chosen word starting a word of its text."""
    for key, v in values.items():
        chosen = choice.get(key)
        if isinstance(chosen, list) and any(x in chosen for x in _as_list(v)):
            return True
    return any(hits(text, w) for w in choice.get("words") or [])


class Keys:
    """Source keys for rows without an id of their own: the same payment twice gets ":2", ":3"..."""

    def __init__(self, name):
        self.name = name
        self.seen = collections.Counter()

    def __call__(self, *fields):
        base = hkey(self.name, *fields)
        self.seen[base] += 1
        return base if self.seen[base] == 1 else f"{base}:{self.seen[base]}"


def payment(d, payee, amount, account, memo, category, keys, hsa=None, key=None):
    """One payment in the shape the importers return; None when the amount isn't a usable number. key: the format's
    own source key (Firefly III's ids), used as given, and `keys` isn't called; else `keys` makes one from the row."""
    if not isinstance(amount, (int, float)) or not math.isfinite(amount) or too_much_money(amount):
        return None
    payee, account, memo = clean(payee, PAYEE_MAX), clean(account, ACCOUNT_MAX), clean(memo, MEMO_MAX)
    p = {"d": d, "payee": payee, "group": group_of(clean(category, NAME_MAX), memo, payee), "amount": round(amount, 2),
         "account": account, "memo": memo, "est": False, "key": key if key else keys(d, payee, f"{amount:.2f}", account, memo)}
    if hsa:
        p["hsa"] = hsa
    return p


def mostly_refunds(payments):
    """The warning for a file whose chosen rows are mostly money in, two or more, or None: some cards write what was paid as
    plus amounts, which OFX and QIF read as refunds."""
    n = sum(p["amount"] < 0 for p in payments)
    if n < 2 or n * 2 <= len(payments):
        return None
    return Check(f"{n} of the {len(payments)} payments chosen are money in by this file's signs, so they're counted as refunds. Some cards write what you "
                 "paid that way: if these are payments, cancel this file and use the card's CSV download, whose review can turn the signs.")


def applied(choice, read, kept, left_out):
    """What a read with a choice did, in counts only."""
    return {"applied": choice, "read": read, "kept": kept, "left_out": [{"n": n, "what": w} for n, w in left_out if n > 0]}
