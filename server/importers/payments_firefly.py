"""Firefly III transactions export for Costs (#1164): what someone paid for care, from the CSV export of their own
Firefly III install (Data management, Export data). Sanguity connects to no Firefly III install; this reads the file,
nothing more.

One row per transaction journal: its group and journal ids, its type (Withdrawal, Deposit, Transfer, Opening
balance...), currency, amount, description, date, the source and destination accounts' names, its category, budget
and tags (comma-separated), then the journal's meta fields. Two header shapes are read alike, since cells are found
by their column's name: Firefly III 6.2 and later (currency_code before amount, with primary-currency columns) and
6.1.x (amount, foreign_amount, then currency_code). Firefly III writes each data row one cell shorter than its header
(no recurrence_date); a missing cell reads as blank.

The amount's sign is never read: 6.2 writes a withdrawal negative, but 6.1 writes the amount as stored, so the row's
type says which way the money went. A withdrawal is a payment (to its destination, paid with its source); a deposit
is a refund (from its source); transfers and balance entries (opening balance, reconciliation, liability credit) are
never payments. An amount is read exactly (digits and a point, no exponent); a row whose amount or date can't be read
is said in the warnings by its file and line, never by what it holds.

Most of a budget's transactions are not care, so it is read twice (_payments, CHOOSES):
- first, for what to choose from: the categories, tags and budgets of the withdrawals and deposits in the file's
  currency (the one most of its rows are in), each with how many rows, and a switch for counting deposits under them
  as refunds; no payments at all.
- then with the choice, when only the chosen rows leave parse.
Never kept: IBANs, notes, bills, foreign or primary-currency amounts, and Firefly's ids other than inside the key.
A run of 9 or more digits in a payee or memo, and of 5 or more in an account's name, is kept as "…" and its last four
(_payments.masked, masked_account, #1956).

Source keys: "payments-firefly:h:" + a hash of the group id, journal id and day, so the same install's exports, 6.1
or 6.2, overlapping or not, add only the payments not here yet. One journal twice in one upload is read once.
"""
import collections
import csv
import io
import re
from decimal import ROUND_HALF_UP, Decimal

from . import _payments as pay
from . import csv_labs as _csv
from ._claims import currency_said, hkey
from .common import MAX_MONEY, NotRead, says_a_date, says_impossible_dates, too_much_money, took, ymd

NAME = "payments-firefly"
LABEL = "Firefly III"
CHOOSES = "firefly"

NEEDED = ("journal_id", "group_id", "type", "amount", "date", "description", "source_name", "destination_name",
          "category", "tags")
# every column Firefly III 6.1 and 6.2 write; a row keeps only these, so a header of a million made-up columns
# doesn't make each row as long
COLUMNS = frozenset((
    "user_id", "group_id", "journal_id", "created_at", "updated_at", "group_title", "type", "currency_code", "amount",
    "foreign_currency_code", "foreign_amount", "primary_currency_code", "pc_amount", "pc_foreign_amount",
    "description", "date", "source_name", "source_iban", "source_type", "destination_name", "destination_iban",
    "destination_type", "reconciled", "category", "budget", "bill", "tags", "notes", "sepa_cc", "sepa_ct_op",
    "sepa_ct_id", "sepa_db", "sepa_country", "sepa_ep", "sepa_ci", "sepa_batch_id", "external_url", "interest_date",
    "book_date", "process_date", "due_date", "payment_date", "invoice_date", "recurrence_id", "internal_reference",
    "bunq_payment_id", "import_hash", "import_hash_v2", "external_id", "original_source", "recurrence_total",
    "recurrence_count", "recurrence_date"))
HEAD_BYTES = 16384
LISTS = (("categories", "Categories"), ("tags", "Tags"), ("budgets", "Budgets"))
DEPOSITS = {"key": "deposits", "label": "Count deposits in these as refunds", "on": True}
BALANCES = ("opening balance", "reconciliation", "liability credit")
LEFT_OUT = ("transfers", "balance entries", "in another currency", "of another type", "listed twice in the upload")

NOT_FIREFLY = "Not read: {rel} isn't a Firefly III transactions export."
NO_FIREFLY = "The upload has no Firefly III transactions export (.csv) to read."
TOO_MANY = "{rel} has more than {n:,} transactions. Export a shorter span of dates from Firefly III and upload that."
BROKEN = "{rel} couldn't be read as a Firefly III export near line {n}: {e}."

_AMOUNT = re.compile(r"^[-+]?[0-9]{1,13}(?:\.[0-9]{1,12})?$")


class _Row(dict):
    """A data row as {column: cell}, with the line it ended on (`line`)."""
    line = 0


def _header(text):
    """Whether the first line of `text` is a Firefly III export's header: every NEEDED name a cell of it (comma
    delimited, case and spaces around a name ignored, any order)."""
    try:
        cells = {c.strip().lower() for c in next(csv.reader([text.split("\n", 1)[0]]), [])}
    except csv.Error:
        return False
    return all(n in cells for n in NEEDED)


def _head(path):
    try:
        return _csv._read_text(path, limit=HEAD_BYTES)
    except (OSError, ValueError):
        return ""


def detect(files):
    """0.95 when a spreadsheet's first line is a Firefly III export's header (above the payments spreadsheet's 0.85,
    which reads such a file too); else 0."""
    return 0.95 if any(_header(_head(path)) for _, path in _csv._candidates(files)) else 0.0


def _rows(rel, path, before=0):
    """Each data row of a Firefly III export as a _Row ({column: cell} for Firefly's own COLUMNS, a missing cell ""),
    blank lines left out. ValueError past _payments.MAX_ROWS rows in the upload (`before` of them read from its other files already), or
    for a file the csv module can't read."""
    reader = csv.reader(io.StringIO(_csv._read_text(path)))
    out = []
    try:
        at = {}
        for i, h in enumerate(next(reader, [])):
            h = h.strip().lower()
            if h in COLUMNS and h not in at:   # the first of two columns of one name
                at[h] = i
        for cells in reader:
            if not any(c.strip() for c in cells):
                continue
            if before + len(out) >= pay.MAX_ROWS:
                raise ValueError(TOO_MANY.format(rel=rel, n=pay.MAX_ROWS))
            row = _Row((n, cells[i] if i < len(cells) else "") for n, i in at.items())
            row.line = reader.line_num
            out.append(row)
    except csv.Error as e:
        raise ValueError(BROKEN.format(rel=rel, n=reader.line_num, e=e)) from None
    return out


def _names(row):
    """A row's category, tags and budget, cleaned as they're offered, so a name chosen matches its own row."""
    tags = dict.fromkeys(t for t in (pay.clean(t, pay.NAME_MAX) for t in row.get("tags", "").split(",")) if t)
    return {"categories": pay.clean(row.get("category", ""), pay.NAME_MAX), "tags": list(tags),
            "budgets": pay.clean(row.get("budget", ""), pay.NAME_MAX)}


def _cents(amount):
    """A Decimal made positive and rounded to the cent, half up, exactly (no float on the way)."""
    return abs(amount).scaleb(2).to_integral_value(ROUND_HALF_UP).scaleb(-2)


def _currency(rows):
    """The file's currency: the code most rows give, a tie to the one that sorts first; None when none gives one."""
    codes = collections.Counter(c for c in (r.get("currency_code", "").strip().upper() for r in rows) if c)
    return min(codes.items(), key=lambda x: (-x[1], x[0]))[0] if codes else None


def _read(found, warn):
    """Every data row of the upload, read: [{"rel", "row", "kind", "day", "amount" (a Decimal, positive and rounded to
    the cent), "key", "ok" (its date and amount read), "same" (in the file's currency), "twice" (its key seen before in
    the upload)}], and the readable days. A row whose date or amount can't be read, or whose amount rounds to 0.00, is
    warned by file and line, never by its cells; the first read and the chosen one skip the same rows."""
    out, days, keys = [], [], set()
    for rel, rows in found:
        currency = _currency(rows)
        for row in rows:
            where = f"{rel} line {row.line}"
            raw = row.get("date", "").strip()
            day = ymd(raw[:10])
            if day:
                days.append(day)
            cell = row.get("amount", "").strip()
            amount = _cents(Decimal(cell)) if _AMOUNT.match(cell) else None
            ok = False
            if not day:   # one not on the calendar (2026-02-30) is said once for the upload, by says_impossible_dates
                if not says_a_date(raw[:10]):
                    warn.row("with a date that couldn't be read", where)
            elif not cell or (amount is not None and not amount):
                warn.row("with no amount", where)
            elif amount is None:
                warn.row("with an amount that couldn't be read", where)
            elif too_much_money(amount):   # _payments.payment() would drop it: the first read doesn't offer it either
                warn.row(f"with an amount too large to be one (at most ${MAX_MONEY:,.0f})", where)
            else:
                ok = True
            key = hkey(NAME, row.get("group_id", "").strip(), row.get("journal_id", "").strip(), day) if ok else None
            code = row.get("currency_code", "").strip().upper()
            out.append({"rel": rel, "row": row, "kind": " ".join(row.get("type", "").lower().split()), "day": day,
                        "amount": amount, "key": key, "ok": ok, "same": not code or code == currency,
                        "twice": bool(key) and key in keys})
            if key:
                keys.add(key)
    return out, days


@says_impossible_dates
def parse(files, choose=None, hints=()):
    """The upload's Firefly III exports, read: {"data": data.json shape, "warnings": [...], "choices": what to choose
    from}. A first read (choose None) holds no payments. Raises ValueError when no file is a Firefly III export, past
    _payments.MAX_ROWS rows in the upload, or for a file the csv module can't read."""
    warn = _csv._Warnings()
    heads = {rel for rel, path in _csv._candidates(files) if _header(_head(path))}
    for rel in sorted(files):
        if rel not in heads:
            warn.add(NotRead(NOT_FIREFLY.format(rel=rel), rel))
    if not heads:
        raise ValueError(NO_FIREFLY)
    found, n = [], 0
    for rel in sorted(heads):
        rows = _rows(rel, files[rel], n)
        n += len(rows)
        found.append((rel, rows))
        took(rel)
    read, days = _read(found, warn)

    counts = {k: collections.Counter() for k, _ in LISTS}
    for r in read:
        if r["ok"] and r["same"] and not r["twice"] and r["kind"] in ("withdrawal", "deposit"):
            for k, v in _names(r["row"]).items():
                for name in ([v] if isinstance(v, str) else v):
                    if name:
                        counts[k][name] += 1
    choices = pay.choices(len(read), days, [pay.offer(k, label, counts[k]) for k, label in LISTS], flags=[DEPOSITS])
    data = {"events": [], "details": {}, "labs": [], "costs": [], "outOfPocket": {"payments": []}}
    out = {"data": data, "warnings": warn.list(), "choices": choices}
    if choose is None:
        return out
    payments, left, currencies = [], collections.Counter(), set()
    for r in read:
        if not r["ok"]:
            continue
        kind = r["kind"]
        if kind == "transfer":
            left["transfers"] += 1
        elif kind in BALANCES:
            left["balance entries"] += 1
        elif kind not in ("withdrawal", "deposit"):
            left["of another type"] += 1
        elif not r["same"]:
            left["in another currency"] += 1
        elif r["twice"]:
            left["listed twice in the upload"] += 1
        elif pay.picked(choose, _names(r["row"]), "") and (kind == "withdrawal" or choose.get("deposits")):
            p = _payment(r)
            if p:
                payments.append(p)
                currencies.add(r["row"].get("currency_code", "").strip().upper()[:3])
    if said := currency_said(currencies):
        out["warnings"] = [*out["warnings"], said]
    payments.sort(key=lambda p: (p["d"], p["payee"].lower(), p["amount"]))
    data["outOfPocket"]["payments"] = payments
    out["choice"] = pay.applied(choose, read=len(read), kept=len(payments), left_out=[(left[w], w) for w in LEFT_OUT])
    return out


def _payment(r):
    """A chosen row as a payment: a withdrawal paid to its destination with its source, a deposit a refund (negative)
    from its source into its destination; a blank payee is its description. The amount, exact until here, rounded to
    the cent in _read, becomes a float only now."""
    row, out = r["row"], r["kind"] == "withdrawal"
    payee, account = (row.get("destination_name"), row.get("source_name")) if out else (row.get("source_name"), row.get("destination_name"))
    memo = pay.masked(row.get("description", ""))
    amount = float(r["amount"] if out else -r["amount"])
    return pay.payment(r["day"], pay.masked((payee or "").strip()) or memo, amount, pay.masked_account(account or ""), memo,
                       row.get("category", ""), None, key=r["key"])
