"""Payments spreadsheet (CSV) for Costs (#1163): what someone paid for care, from an export they downloaded themselves
from a bank, card, HSA provider or budgeting app. Sanguity connects to none of them; this reads the file, nothing more.

One row per payment, with columns for the date, who was paid and the amount; optionally what it was paid with (an
HSA card, a checking account, a card: "Paid with"), a memo, what it was for (a category) and an HSA/FSA column.
Headers are matched by common spellings, as the claims and lab spreadsheets' are (claims_csv, csv_labs, whose
delimiter, encoding, number and date handling this reuses), and a caller can pass `mapping` to `parse` for files whose
headers differ. The review before saving lists the payments, and leaves out those already in the profile; the import
is undone as any other.

Choosing (finance 7, CHOOSES "csv", ALL_FIRST): the file is read whole first, every row a payment, as a hand-made file
of copays is all care, and its review says so and offers Change: "Every row is care" ticked, the file's own categories
(from its category column: an Actual Budget export's, a bank's Type) and payee words. Read again with Every row
unticked, only the rows in a chosen category or hit by a chosen word leave parse, and a row not chosen is never warned
about. A row whose amount is zero (an Actual Budget split's own row) is never a payment, only counted. The categories
and words of a confirmed choice are remembered (REMEMBERS) to fill in Change next time, never to choose by themselves;
the file is deleted once the import is saved, as every chosen-from file's is (jobs).

Each row is an entry of outOfPocket.payments: {d, payee, group, amount, account (what it was paid with), memo, est,
key}, hsa where the file says HSA or FSA (else oop.py reads it from what it was paid with). What it was for is read
from the category column, else the memo and payee: a premium, the pharmacy, dental, vision, equipment and supplies, or
medical bills.

Which sign is money paid out is decided for each file as a whole (#1199), unless its columns say it row by row; a
refund is counted as a negative payment.
- A file with a column for money in beside the one for money out (a budgeting app's Outflow and Inflow, a bank's
  Debit and Credit), or one saying which each row is (Transaction Type: debit or credit), says so row by row. A
  money-in column counts only where some row holds a number in it (a Yes/No refund flag doesn't), and a Transaction
  Type only where it's a known debit or credit word (also inside ACH_CREDIT and the like); a Deposit column isn't
  money in (an HSA's deposits are contributions, not refunds).
- Otherwise, and for a row whose Transaction Type is blank or unknown, by its amounts: a file whose amounts are all one sign is payments; in one with both, the sign most of them
  have is money out and the others are refunds (a bank's or budgeting app's export writes money out as negative, and
  a refund now and then as positive: one refund row mustn't turn every payment into a refund). Even, a row whose memo,
  payee or category says refund, return, reimbursement, reversal or credit settles it; else positive is money out.
- money_out (the review's "Read positive amounts as paid out", or negative ones) says it outright: {file:
  "negative" or "positive"}.
- Money in that says contribution or deposit in its payee or Transaction Type, or in its memo or category where the row's
  columns, or the sign of the file's other rows, say it's money in (an HSA's employer contributions), and a contribution
  taken back, is neither a payment nor a refund: left out with a warning, and never counted towards the file's sign. An
  employer contribution is one wherever the row says so; a patient contribution is a payment; a deposit from someone the
  file pays as well is their money coming back, a refund, and the review says so; several that add up to more than they
  were paid are money put in.
  By its amount alone, a deposit is one only where the row names an HSA, FSA, payroll, an employer or a direct deposit, or
  says no more than Deposit (a deposit for a crown is a payment). With Every row is care unticked, a row chosen is kept.
parse returns the reading of each file read by its amounts with both signs in "signs": {file: {"out": "negative" or
"positive", "payments": n, "refunds": n, "chosen": bool}}, which the review shows with a way to flip it.

Text (#1956): a run of 9 or more digits in a payee or memo, and of 5 or more in what it was paid with, is kept as "…"
and its last four (_payments.masked, masked_account), and each text is cleaned (_payments.clean: no control or
direction characters, one space between words, capped).

Source keys: "payments-csv:h:" + a hash of the date, payee, amount, paid with and memo (long numbers masked, the text
otherwise as written), with ":2", ":3"... for a second and third row the same in the upload (two copays on one day are
two payments). A key an earlier file of the upload made is that row listed twice, left out and counted, as it is when
the files are uploaded one after the other. The same file uploaded again, or an export overlapping an earlier one, adds only the payments not here
yet. A row whose masking changed its text also carries "before", the key it had until 0.4.0, so a file saved by an
earlier release is still found as here; preview.trim drops it, and it is never saved. The amount in a key is as it was
read until 0.4.0 ("1.250" beside decimal commas as 1.25); a row it's read otherwise for now carries "reread", dropped
too, and the amount of the payment found here is corrected in place (preview._changed).
"""
import collections
import csv
import io
import re

from . import claims_csv as _claims_csv
from . import csv_labs as _csv
from . import _payments as pay
from ._claims import currency_said
from ._payments import GROUPS, KNOWN, group_of   # noqa: F401 (GROUPS, KNOWN: as they were here)
from .common import MAX_MONEY, Check, NotRead, column, too_much_money, took

NAME = "payments-csv"
LABEL = "Payments spreadsheet (CSV)"
ASKS_DATES = True   # (#2032) parse takes dates and prefer and returns "dates", for the review to ask how they read
MONEY_OUT = True   # parse takes money_out: the review can read a file's signs the other way (#1199, jobs.reread)
CHOOSES = "csv"   # (finance 7) its rows can be chosen from: the review offers Every row is care, categories and words
ALL_FIRST = True   # ...and a first read with no choice keeps every row (importers.read gives it {}), as a hand-made file is all care
REMEMBERS = ("categories", "words")   # never "all": a confirmed choice's categories and words prefill the next file's Change
ALL_FLAG = {"key": pay.ALL, "label": "Every row is care", "on": True}
LEFT_OUT = ("with an amount of zero", "listed twice in the upload", "that say contribution or deposit")

FIELDS = {
    "date": ["date", "payment date", "date paid", "paid on", "transaction date", "trans date", "posted date", "post date",
             "posting date", "posted", "date of payment", "date of service", "service date"],
    "payee": ["payee", "paid to", "pay to", "merchant", "merchant name", "vendor", "provider", "description", "name",
              "recipient", "paid to provider", "who was paid", "to"],
    "amount": ["amount", "payment amount", "amount paid", "paid amount", "payment", "debit", "debit amount", "withdrawal",
               "withdrawal amount", "charge", "charge amount", "total", "transaction amount", "amount usd", "outflow",
               "money out", "paid out"],
    "refund": ["inflow", "credit", "credit amount", "money in", "refund", "refund amount"],   # not deposit: an HSA's are contributions
    "direction": ["transaction type", "debit credit", "credit debit", "dr cr", "cr dr", "debit or credit", "direction"],
    "account": ["paid with", "paid from", "account", "account name", "payment method", "method", "card", "paid by",
                "source", "funding source", "from account", "pay method"],
    "memo": ["memo", "note", "notes", "comment", "comments", "reference", "details"],
    "group": ["for", "category", "type", "expense type", "expense category", "kind", "purpose"],
    "hsa": ["hsa", "fsa", "hsa fsa", "hsa or fsa", "account type", "tax advantaged"],
}
REQUIRED = ("date", "payee", "amount")
DESCRIBE = {"date": "the date", "payee": "who was paid", "amount": "the amount"}
NOT_PAYMENTS = ("billed", "owe", "unit", "range", "flag", "loinc")   # a claims or lab spreadsheet's columns

TEMPLATE = ("Date,Paid to,Amount,Paid with,Memo\r\n"
            "2026-03-21,Lakeside Clinic,40.00,HSA card,Office visit copay\r\n"
            "2026-04-03,Example Health Plan,186.00,Checking,Monthly insurance premium\r\n")

_LOOKUP = {s: f for f, spellings in FIELDS.items() for s in spellings}
_OTHERS = {s for f, spellings in _claims_csv.FIELDS.items() if f in ("billed", "owe") for s in spellings} | \
          {s for f, spellings in _csv.FIELDS.items() if f in ("unit", "range", "flag", "loinc") for s in spellings}


def _field(header):
    n = _csv._norm(header)
    if n in _LOOKUP:
        return _LOOKUP[n]
    bare = _csv.bare_header((header or "").replace("$", " "))
    return _LOOKUP.get(bare)


def _columns(header):
    cols, other = {}, False
    for i, h in enumerate(header):
        f = _field(h)
        if f and f not in cols:
            cols[f] = i
        elif not f and _csv._norm(h) in _OTHERS:
            other = True
    return cols, other


def _header(lines):
    """(index, delimiter, cells, columns, another kind's column seen) of the best header row among the first lines."""
    best = None
    for i, line in enumerate(lines[:_csv.HEADER_SCAN]):
        if not line.strip():
            continue
        d = _csv._delimiter(line)
        cells = next(csv.reader([line], delimiter=d), [])
        cols, other = _columns(cells)
        score = sum(f in cols for f in REQUIRED) * 10 + len(cols)
        if best is None or score > best[0]:
            best = (score, i, d, cells, cols, other)
        if all(f in cols for f in REQUIRED):
            break
    return best[1:] if best else None


def reads(files):
    """(importers.unread) The spreadsheets parse() reads: those whose column names it knows."""
    return {rel for rel, path in _csv._candidates(files)
            if (h := _header(_csv.head_lines(path))) and all(f in h[3] for f in REQUIRED)}


def detect(files):
    """0.85 with a date, payee and amount column and none of a claims or lab spreadsheet's (billed, you owe, unit,
    range, flag): above the lab spreadsheet's best (0.75), which a "Date, Description, Amount" file would otherwise
    be; 0.1 with two of the three, to offer the column mapper; 0 for a claims or lab spreadsheet."""
    best = 0.0
    for _, path in _csv._candidates(files):
        try:
            text = _csv._read_text(path, limit=16384)
        except OSError:
            continue
        h = _header(text.split("\n"))
        if not h:
            continue
        cols, other = h[3], h[4]
        n = sum(f in cols for f in REQUIRED)
        score = 0.0 if other else 0.85 if n == 3 else 0.1 if n == 2 and "amount" in cols else 0.0
        best = max(best, score)
    return best


def _rows(rel, path, mapping):
    lines = _csv._read_text(path).split("\n")
    h = _header(lines)
    if not h:
        raise ValueError(f"{rel} is empty.")
    i, delim, header, cols, _ = h
    if mapping:
        cols = {**cols, **_resolve(header, mapping)}
    missing = [f for f in REQUIRED if f not in cols]
    if missing:
        names = ", ".join(DESCRIBE[f] for f in missing[:-1]) + (" and " if len(missing) > 1 else "") + DESCRIBE[missing[-1]]
        found = ", ".join(column(c.strip()) for c in header if c.strip()) or "nothing"
        raise ValueError(f"{rel} has no column for {names}. Name the columns Date, Paid to and Amount (Paid with and "
                         f"Memo if it has them), or choose the columns by hand. Columns found: {found}.")
    out = []
    reader = csv.reader(io.StringIO("\n".join(lines[i + 1:])), delimiter=delim)
    try:
        for cells in reader:
            out.append((i + 1 + reader.line_num, cells))
    except csv.Error as e:
        raise ValueError(f"{rel} couldn't be read as a spreadsheet near line {i + 1 + reader.line_num}: {e}.") from None
    return out, cols, header


def _resolve(header, mapping):
    cols = {}
    for f, h in mapping.items():
        if f not in FIELDS or h in (None, ""):
            continue
        if isinstance(h, int):
            if not 0 <= h < len(header):
                raise ValueError(f"Column {h + 1} for {DESCRIBE.get(f, f)} isn't in the file.")
            cols[f] = h
            continue
        hits = [k for k, c in enumerate(header) if c.strip() == str(h).strip()] or \
               [k for k, c in enumerate(header) if _csv._norm(c) == _csv._norm(str(h))]
        if not hits:
            raise ValueError(f"There's no column called {h!r} in the file.")
        cols[f] = hits[0]
    return cols


_STATUS = {"status", "payment status", "transaction status"}
_BOOKKEEPING = {"cleared", "reconciled", "category group", "split amount"}   # Actual Budget's own: they change no payment
_NOT_MADE = re.compile(r"\b(?:declined|failed|cancell?ed|voided|rejected)\b", re.I)   # no money left
_BACK, _REFUND = re.compile(r"refund|reimburs|\breturn", re.I), re.compile(r"refund|\breturn", re.I)
_REFUND_WORDS = re.compile(r"refund|return|reimburs|revers|credit", re.I)
_CONTRIBUTION, _DEPOSIT = re.compile(r"\bcontribution", re.I), re.compile(r"\bdeposit", re.I)
_PATIENTS = re.compile(r"\bpatient(?:['\u2019]s|s)?[ -]{1,3}contribution", re.I)   # what a patient pays: a payment
_EMPLOYERS = re.compile(r"\bemployer(?:['\u2019]s|s)?[ -]{1,3}contribution", re.I)   # never one, whichever column says it
_PUT_BY = re.compile(r"\b(?:hsa|fsa|payroll|employer|employee|direct deposit)\b", re.I)
_FUNDS = re.compile(r"\bcontribution|\b(?:hsa|fsa|payroll|employer|employee|direct) deposit", re.I)   # never a payee's money back


def _payee_key(payee):
    """A payee as told from others in _came_back: its words, without "deposit" and the numbers a bank adds."""
    return " ".join(w for w in re.findall(r"[^\W\d_]+", payee.lower()) if w not in ("deposit", "deposits"))


def _came_back(rows):
    """The payees whose deposits in a file are their money coming back, from (payee, texts, whether it's money in, amount):
    those the file also has money out to, where the deposit is the only one or they add up to no more than that (a bank that
    took fees from the account it was paid into isn't one). And whether nobody else is paid, so that the file's sign says
    nothing of its deposits."""
    into, out = {}, {}   # payee: its amounts
    for payee, texts, money_in, amount in rows:
        if not (_FUNDS if money_in else _CONTRIBUTION).search(" ".join(texts)):
            (into if money_in else out).setdefault(_payee_key(payee), []).append(abs(amount))
    return {p for p, a in into.items() if p and p in out and (len(a) == 1 or sum(a) <= sum(out[p]) + 0.005)}, out.keys() <= into.keys()


_DEBIT = {"debit", "dr", "withdrawal", "payment", "purchase", "sale", "charge", "out", "outflow"}
_CREDIT = {"credit", "cr", "refund", "return", "deposit", "in", "inflow"}


def _direction(value):
    """A Transaction Type's value as money "out" or "in" where it's a known debit or credit word (also inside ACH_CREDIT
    and the like); None for a blank, an unknown value (POS, CHECK) or one with words of both, which the file's sign
    rule reads instead."""
    words = {w[:-1] if len(w) > 3 and w.endswith("s") else w for w in re.split(r"[^a-z]+", (value or "").lower()) if w}
    out, back = bool(words & _DEBIT), bool(words & _CREDIT)
    return "out" if out and not back else "in" if back and not out else None


def _put_in(texts, settled):
    """Whether a row of money in, by its payee and Transaction Type, is money put into an account; its memo and category too
    where its own columns or the file's sign say it's money in (settled): in a list made by hand, "Deposit" there is a
    payment's."""
    texts = [_PATIENTS.sub(" ", t) for n, t in enumerate(texts) if settled or n < 2 or _EMPLOYERS.search(t)]
    said = " ".join(texts)
    if _BACK.search(said):
        return False
    return bool(_CONTRIBUTION.search(said) or _DEPOSIT.search(said) and
                (settled or _PUT_BY.search(said) or any(t.strip().lower() in ("deposit", "deposits") for t in texts)))


def _out_sign(amounts, texts, chosen):
    """Which sign is money out in a file read by its amounts (signed as written, none zero): "negative" or
    "positive", and whether it was the person's choice. texts: each amount's row's memo, payee and category."""
    if chosen in ("negative", "positive"):
        return chosen, True
    neg = sum(1 for a in amounts if a < 0)
    pos = len(amounts) - neg
    if neg != pos:
        return ("negative" if neg > pos else "positive"), False
    said = {a < 0 for a, t in zip(amounts, texts) if _REFUND_WORDS.search(t)}
    return ("negative" if said == {False} else "positive"), False


def parse(files, mapping=None, money_out=None, choose=None, hints=(), dates=None, prefer=None):
    """Payments from every spreadsheet in the upload, as {"data": data.json shape, "warnings": [...], "signs": {...},
    "choices": what the review offers, "choice": what was applied, read and kept}.

    mapping: optional {field: header text or column index} with fields date, payee, amount, refund (money in),
    direction (debit or credit), account, memo, group and hsa. money_out: {file: "negative" or "positive"}, which sign
    is money paid out in each file (or one of those for every file); else it's read from the file (above). choose
    (finance 7): {"all": bool, "categories": [...], "words": [...]}; with "all" anything but False (no choice, or a
    remembered one) every row is kept, else only the rows in a chosen category or hit by a chosen word, and a row not
    chosen is never warned about. hints: the profile's own payee words, suggested after the care words. dates, prefer
    and the "dates" returned: how each file's numeric dates read, as csv_labs.parse's (#2032). Raises
    ValueError when no file can be read, or no row of any file."""
    choose = choose if isinstance(choose, dict) else {}
    every_row = choose.get(pay.ALL, True) is not False
    warn = _csv._Warnings()
    found, errors = [], []
    for rel, path in _csv._candidates(files):
        try:
            rows, cols, header = _rows(rel, path, mapping)
        except ValueError as e:
            errors.append((rel, str(e)))
            continue
        status = next((i for i, h in enumerate(header) if i not in cols.values() and _csv._norm(h) in _STATUS), None)
        currency = _claims_csv.currency_column(header, cols)
        _claims_csv._not_read(warn, rel, header, cols, rows, {status, _claims_csv.currency_read(currency, rows), *(i for i, h in enumerate(header) if _csv._norm(h) in _BOOKKEEPING)})
        found.append((rel, rows, cols, status, currency))
        took(rel)
    if not found:
        if errors:
            raise ValueError(" ".join(e for _, e in errors))
        raise ValueError("The upload has no spreadsheet (.csv, .tsv or .txt file) to read payments from.")
    for rel, e in errors:
        warn.add(NotRead(f"Not read: {e}", rel, why=True))

    # (#1956) keys from the text as kept, long numbers masked; olds: the key the 0.3 reader gave the row (from the text as
    # read), kept as "before" where it differs, so a file uploaded before is still found as here (preview.find)
    payments, signs, asked = [], {}, {}
    put_in = paid_back = 0   # the rows left out as contributions or deposits; the deposits counted as refunds
    seen, twice = set(), 0   # the keys of the files read so far; the rows a later file repeats
    # (finance 7) what the review offers, over every row read whatever is chosen; a row of zero is no payment
    total, days, texts, counts, grouped, zero, anything = 0, [], [], collections.Counter(), False, 0, False
    currencies = set()   # of the rows chosen
    for rel, rows, cols, status, currency in found:
        get = lambda cells, f: cells[cols[f]].strip() if f in cols and cols[f] < len(cells) else ""   # noqa: E731
        grouped = grouped or "group" in cols
        amounts = [get(c, "amount") for _, c in rows]
        decimal_comma = any(re.search(r"\d,\d{2}\)?$", a) for a in amounts) and not any(re.search(r"\d\.\d{2}\)?$", a) for a in amounts)
        order, guessed, questions = _csv.read_dates([(get(c, "date"),) for _, c in rows], (dates or {}).get(rel), prefer)
        if questions:
            asked[rel] = questions
        for sep in guessed:
            warn.add(Check(_csv.either_way(rel, sep, order[sep])))
        # a money-in column counts only where a row holds a number in it (not a Yes/No refund flag)
        inflow = "refund" in cols and any(_claims_csv._money(get(c, "refund"), decimal_comma) for _, c in rows)
        read = []   # (day, payee, amount, paid with, memo, for, hsa, sign settled by the row's own columns, amount as written, chosen,
        #            (payee, memo) masked, Transaction Type, the amount as its key holds it, without its sign)
        for line, cells in rows:
            if not any(c.strip() for c in cells):
                continue
            total += 1
            where = f"{rel} line {line}"
            payee, memo, group = get(cells, "payee"), get(cells, "memo"), get(cells, "group")
            shown = (pay.masked(payee), pay.masked(memo))   # (fix round 1, M2) masked once, carried in the row
            chosen = every_row or pay.picked(choose, {"categories": pay.clean(group, pay.NAME_MAX)}, f"{shown[0]} {shown[1]}")
            skip = warn.row if chosen else (lambda what, where: None)   # (finance 7) a row not chosen is never warned about
            if status is not None and status < len(cells) and _NOT_MADE.search(cells[status]):
                skip("marked declined, failed or cancelled", where)
                continue
            raw = get(cells, "date")
            t = _csv._timestamp(raw, "", order) if raw else None
            if not raw:
                skip("with no date", where)
                continue
            if not t:
                skip("with a date that couldn't be read", f"{where} ({raw!r})")
                continue
            amount = _claims_csv._money(get(cells, "amount"), decimal_comma)
            written = amount
            was = _claims_csv._money(get(cells, "amount"), decimal_comma, before=True)   # as its key holds it
            back = _claims_csv._money(get(cells, "refund"), decimal_comma) if inflow else None
            big = next((x for x in (amount, back) if x is not None and too_much_money(x)), None)
            if big is not None:   # (release 0.3.0) sums of such amounts were Infinity, which the page can't read
                skip(f"with an amount too large to be one (at most ${MAX_MONEY:,.0f})", f"{where} ({big:g})")
                continue
            way = _direction(get(cells, "direction")) if "direction" in cols else None
            settled = True
            if inflow and not amount and back:   # money in, in a column of its own: a refund
                amount, was = -abs(back), _claims_csv._money(get(cells, "refund"), decimal_comma, before=True)
            elif amount is None or not get(cells, "amount"):
                skip("with no amount that could be read", f"{where} ({get(cells, 'amount')!r})")
                continue
            elif inflow:   # money out, in its own column, however it's written
                amount = abs(amount)
            elif way:   # debit or credit, said row by row
                amount = -abs(amount) if way == "in" else abs(amount)
            else:   # the file's sign rule, below
                settled = False
            if not pay.clean(payee, pay.PAYEE_MAX):   # (finance 7) nothing but marks is no payee either
                skip("with no payee", where)
                continue
            if chosen:
                currencies |= _claims_csv.row_currencies(cells, currency, (get(cells, "amount"), get(cells, "refund")))
            read.append((t[:10], payee, amount, get(cells, "account"), memo, group, get(cells, "hsa"), settled, written, chosen, shown, get(cells, "direction"), abs(was)))
        anything = anything or bool(read)
        # which sign is money out, for the file as a whole (#1199): its own columns, else most of its amounts as written
        # (rows a Transaction Type settles count towards which sign the file writes money out with, and keep theirs);
        # (finance 7) decided by every row read, chosen or not, and said of the chosen ones
        flip = False
        # money in, to an account care is paid from: a row its columns say is money in, or written positive; or a
        # contribution taken back, written negative. A positive row's memo and category say so too where the file's other
        # rows have money out as negative (minus); a refund written negative says it's positive there
        chosen = money_out.get(rel) if isinstance(money_out, dict) else money_out
        texts_of = lambda r: (r[1], r[11], r[4], r[5])   # noqa: E731
        rest = [(r[8], " ".join((r[4], r[1], r[5]))) for r in read if abs(r[8] or 0) >= 0.005 and not _put_in(texts_of(r), True)]
        money_in = lambda r: r[2] < 0 if r[7] else r[2] > 0   # noqa: E731
        came_back, alone = _came_back((r[1], texts_of(r), money_in(r), r[2]) for r in read if r[2])
        back = lambda r: money_in(r) and _payee_key(r[1]) in came_back and not _FUNDS.search(_PATIENTS.sub(" ", " ".join(texts_of(r))))   # noqa: E731
        minus = (chosen or not alone) and _out_sign([abs(x) if _REFUND.search(t) else x for x, t in rest], [t for _, t in rest], chosen)[0] == "negative"

        def added(r):
            if not money_in(r):
                return not r[7] and r[2] < 0 and bool(_CONTRIBUTION.search(_PATIENTS.sub(" ", r[1])) or _EMPLOYERS.search(f"{r[4]} {r[5]}"))
            return not back(r) and _put_in(texts_of(r), r[7] or minus)
        if not all(r[7] for r in read):
            every = [r for r in read if abs(r[8] or 0) >= 0.005 and not added(r)]
            loose = [r for r in read if not r[7] and abs(r[2]) >= 0.005 and not added(r)]
            nonzero = [r[2] for r in loose if r[9]]
            out, picked = _out_sign([r[8] for r in every], [" ".join((r[4], r[1], r[5])) for r in every], chosen)
            flip = out == "negative"
            n = sum(1 for a in nonzero if (a > 0 if flip else a < 0))   # the refunds
            others = sum(1 for r in loose if (r[2] > 0 if flip else r[2] < 0))   # the file's, chosen or not
            some = len(loose) < len(every)   # some rows' Transaction Type said which they are
            said = any(r[9] for r in read)   # (fix round 1, M1) a file none of whose rows are chosen says nothing of its signs
            if said and (others or picked or some):
                signs[rel] = {"out": out, "payments": len(nonzero) - n, "refunds": n, "chosen": picked}
            refunds = f"{'the other ' + str(n) if n != 1 else 'the other one'} as {'refunds' if n != 1 else 'a refund'}"
            if not said:   # (fix round 1, M1) none of its rows chosen: nothing said of its signs (flip still keys its rows)
                pass
            elif some:
                k = len(nonzero)
                warn.add(f"{rel}: {k} row{'s' if k != 1 else ''} with a blank or unknown Transaction Type {'were' if k != 1 else 'was'} "
                         f"read by the file's signs, {out} amounts as money paid out"
                         + (", as chosen in the review" if picked else f", as most of the file's amounts are {out}"
                            if 2 * sum(1 for r in every if (r[8] < 0) == flip) != len(every) else "")
                         + (f", and {refunds}." if n else "."))
            elif picked:
                warn.add(f"{rel}: {out} amounts were read as money paid out, as chosen in the review" + (f", and {refunds}." if n else "."))
            elif flip and not others:
                warn.add(f"{rel}: every {'other ' if any(map(added, read)) else ''}amount is negative, as a bank or budgeting app writes money paid out, so they were read as payments.")
            elif n and flip:
                warn.add(f"{rel}: most amounts are negative, as a bank or budgeting app writes money paid out, so they were read "
                         f"as payments and the {'other ' + str(n) if n != 1 else 'one'} positive as {'refunds' if n != 1 else 'a refund'}.")
            elif flip:   # (finance 7) the file's positive amounts, none of them chosen
                warn.add(f"{rel}: most amounts are negative, as a bank or budgeting app writes money paid out, so they were read as payments.")
            elif n:
                warn.add(f"{rel}: {n} amount{'s are' if n != 1 else ' is'} negative, read as {'refunds' if n != 1 else 'a refund'}.")
        keys, olds, mine = pay.Keys(NAME), pay.Keys(NAME), set()   # counted file by file: ":2" is a second one within a file
        for r in read:
            d, payee, amount, account, memo, group, hsa, settled, _, chosen, masked, _, was = r
            amount = round(-amount if flip and not settled else amount, 2)
            shown = (masked[0], pay.masked_account(account), masked[1])
            read_as = round(-was if amount < 0 else was, 2)   # (as a version before this one read it)
            was = f"{read_as:.2f}"
            key, old = keys(d, shown[0], was, *shown[1:]), olds(d, payee, was, account, memo)
            if abs(amount) < 0.005:   # (finance 7) a split's own row in Actual Budget, a $0 line: never a payment
                zero += chosen
                continue
            if key in seen:
                twice += chosen
                continue
            mine.add(key)
            payee, account, memo, group = shown[0], shown[1], shown[2], pay.clean(group, pay.NAME_MAX)
            days.append(d)
            texts.append(f"{payee} {memo}")
            if group:
                counts[group] += 1
            if not chosen:
                continue
            if every_row and added(r):
                put_in += 1
                continue
            paid_back += every_row and amount < 0 and back(r) and _put_in(texts_of(r), True)
            p = {"d": d, "payee": pay.clean(payee, pay.PAYEE_MAX), "group": group_of(group, memo, payee),
                 "amount": amount, "account": pay.clean(account, pay.ACCOUNT_MAX), "memo": pay.clean(memo, pay.MEMO_MAX),
                 "est": False, "key": key}
            if old != key:
                p[pay.BEFORE] = old
            if was != f"{amount:.2f}":
                p[pay.REREAD] = {"amount": read_as}
            tag = re.search(r"\b(HSA|FSA)\b", hsa, re.I) if hsa else None
            if tag:
                p["hsa"] = tag.group(1).upper()
            payments.append(p)
        seen |= mine
    if not anything:
        msgs = warn.list()
        raise ValueError("No payments could be read from the spreadsheet." + (" " + " ".join(msgs) if msgs else ""))
    if said := currency_said(currencies):
        warn.add(said)
    if twice:
        warn.add(f"Left out {twice} payment{'s' if twice != 1 else ''} that another file of this upload has too.")
    if put_in:
        warn.add(Check(f"Left out {put_in} row{'s' if put_in != 1 else ''} that say{'s' if put_in == 1 else ''} contribution or deposit, as money "
                       "put into an HSA or another account, or taken back from it, isn't a payment for care. If one is a payment, choose Change, untick "
                       "Every row is care and choose its words."))
    if paid_back:
        warn.add(Check(f"Counted {paid_back} deposit{'s' if paid_back != 1 else ''} as money paid back, as the file also has money paid to the same payee. "
                       f"Check {'them' if paid_back != 1 else 'it'}: money put into an account isn't a refund."))
    payments.sort(key=lambda p: (p["d"], p["payee"].lower(), p["amount"]))
    lists = [pay.offer("categories", "Categories", counts)] if grouped and counts else []
    applied = {**{k: choose[k] for k in ("categories", "words") if k in choose}, pay.ALL: every_row}
    return {"data": {"events": [], "details": {}, "labs": [], "costs": [], "outOfPocket": {"payments": payments}},
            "warnings": warn.list(), **({"signs": signs} if signs else {}), **({"dates": asked} if asked else {}),
            "choices": pay.choices(total, days, lists, flags=[ALL_FLAG], words=pay.suggest(texts, hints)),
            "choice": pay.applied(applied, read=total, kept=len(payments), left_out=[(zero, LEFT_OUT[0]), (twice, LEFT_OUT[1]), (put_in, LEFT_OUT[2])])}
