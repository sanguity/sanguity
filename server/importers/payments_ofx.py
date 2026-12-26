"""OFX and QFX bank and card statements for Costs (#1164, finance 4): what someone paid for care, from the file their
bank's, card's or HSA provider's website offers as a download for Quicken, Money or other software. Sanguity connects
to no bank; this reads the file, nothing more.

OFX 1.x (SGML), OFX 2.x (XML) and Quicken's QFX (and QuickBooks' .qbo) are read alike, by _ofx, which keeps only each
statement's account (BANKID, ACCTID, its type, a card's ACCTID) and currency, and each transaction's type, date,
amount, id (FITID), name or payee, memo, check number and merchant code (SIC). A negative amount is money out.

Most of a bank statement is not care, so it is read twice (_payments, CHOOSES):
- first, for what to choose from: the accounts with money out (by their labels, "Checking …4471", "Card …0921"), to
  tick as all care, an HSA's or FSA's card; the payee words that name care, counted; and a switch for merchants whose
  code says health care, when any does. No payments at all.
- then with the choice, when only the chosen rows leave parse. In an account ticked as all care every payment is
  kept, and money in never is (an HSA's deposits are contributions); in the others, a payment is kept when a chosen
  word starts a word of its payee or memo, or (unless switched off) its merchant code says care, and money in is kept
  as a refund only when a chosen word does.
Transfers (XFER) and fees and interest (INT, DIV, FEE, SRVCHG) are never payments; nor is a row in another currency
than the file's (the one most of its rows are in), nor one whose id was read earlier in the upload. A row whose date
or amount can't be read is said in the warnings by its file and its place in it, never by what it holds.

Account numbers are never kept, shown or sent back: an account is offered and remembered by a lookup, an HMAC of its
BANKID and ACCTID keyed by the profile's own key (jobs._account_key, given only to an importer with ACCOUNT_LOOKUPS;
with none, no account is offered or matched), and shown by its type and the last four of its id. Never kept: balances,
the bank's name, the other side of a transfer, a payee's address, Intuit's leaves, FITIDs and merchant codes. In a payee
or memo, a run of 9 or more digits (a card's or another account's number) is kept as "…" and its last four
(_payments.masked, #1956), before any key is made of it.

Source keys: "payments-ofx:h:" + a hash of the account's lookup and the FITID (unique within an account by the OFX
specification), so a later download overlapping an earlier one adds only what's new, and no key gives away an account
number; a row with no FITID (some banks), or read with no key, a hash of its date, payee, amount, account label and
memo, ":2" for a repeat.
"""
import collections
import hashlib
import hmac
import re
from decimal import ROUND_HALF_UP, Decimal

from . import _ofx
from . import _payments as pay
from . import csv_labs as _csv
from ._claims import currency_said, hkey
from .common import MAX_MONEY, NotRead, opened, says_a_date, says_impossible_dates, too_much_money, took, ymd

NAME = "payments-ofx"
LABEL = "OFX or QFX"
CHOOSES = "ofx"
ACCOUNT_LOOKUPS = True

WHOLE = ("whole", "Accounts where every payment is care")
CODES = ("codes", "Merchants whose code says health care ({n})")
TYPES = {"CHECKING": "Checking", "SAVINGS": "Savings", "MONEYMRKT": "Money market", "CREDITLINE": "Credit line",
         "CD": "CD", "CARD": "Card"}
OTHER = "Other"
TRANSFERS = {"XFER"}
FEES = {"INT", "DIV", "FEE", "SRVCHG"}
LEFT_OUT = ("transfers", "fees and interest", "in another currency", "listed twice in the upload")

NOT_OFX = "Not read: {rel} isn't an OFX or QFX file."
NO_OFX = "The upload has no OFX or QFX file (.ofx, .qfx or .qbo) to read."
TOO_MANY = "{rel} has more than {n:,} transactions. Download a shorter span of dates and upload that."

_AMOUNT = re.compile(r"([-+]?)([0-9]{0,13})(?:[.,]([0-9]{0,12}))?")
_KEY = re.compile(r"[0-9a-f]{64}")


def _head(rel, path):
    """A file's first bytes, as much as detection reads of it: HEAD for an .ofx, .qfx or .qbo name, else FIRST."""
    try:
        with opened(path) as f:
            return f.read(_ofx.HEAD if rel.lower().endswith(_ofx.SUFFIXES) else _ofx.FIRST)
    except OSError:
        return b""


def detect(files):
    """0.98 when any file in the upload is OFX (_ofx.kind); else 0."""
    return 0.98 if any(_ofx.kind(rel, _head(rel, path)) for rel, path in files.items()) else 0.0


def lookup(account_key, bank, acct):
    """An account's lookup: the HMAC of its BANKID and ACCTID keyed by the profile's key (64 hex characters), cut to
    16 hex characters. The same account has the same one in every upload of one profile, and another in any other."""
    msg = f"{bank}\x1f{acct}".encode("utf-8", "surrogatepass")
    return hmac.new(bytes.fromhex(account_key), msg, hashlib.sha256).hexdigest()[:16]


def _label(stmt):
    """An account as it's shown: its type in words, and " …" with the last four of its id's letters and digits when
    it has at least 8 of them (a shorter id would be shown half or whole)."""
    kind = TYPES.get(stmt["type"].strip().upper(), OTHER)
    chars = [c for c in stmt["acct"] if c.isascii() and c.isalnum()]
    return f"{kind} …{''.join(chars[-4:])}" if len(chars) >= 8 else kind


def _amount(text):
    """An amount as OFX writes it (a sign, digits, a decimal point or comma), read exactly and rounded half up to the
    cent, away from zero; None when it isn't one."""
    m = _AMOUNT.fullmatch(text.strip())
    if not m or not (m[2] or m[3]):
        return None
    return Decimal(f"{m[1]}{m[2] or 0}.{m[3] or 0}").scaleb(2).to_integral_value(ROUND_HALF_UP).scaleb(-2)


def _currency(stmts):
    """A file's currency: the statements' CURDEF most of its rows are under, a tie to the code that sorts first; None
    when none gives one."""
    codes = collections.Counter()
    for s in stmts:
        cur = s["cur"].strip().upper()
        if cur:
            codes[cur] += len(s["rows"])
    return min(codes.items(), key=lambda x: (-x[1], x[0]))[0] if codes else None


def _read(found, warn, account_key):
    """Every transaction of the upload, read: [{"rel", "day", "amount" (a Decimal rounded to the cent, negative for
    money out), "ok" (its date and amount read), "kind" ("transfers", "fees and interest" or "" for one that can be a
    payment), "same" (in the file's currency), "twice" (its FITID read before in the upload), "key", "payee", "memo",
    "sic", "label" (its account's, as the key without a FITID hashes it), "account" (that label as shown and kept, with
    " (2)" for a second account of one label in the upload), "lookup" (None with no key)}], and the readable days.
    Warned rows (no date, no amount, one that can't be read or is too large) are said by file and place, never by
    what they hold; the first read and the chosen one skip the same rows."""
    out, days, seen, keys, labels, used = [], [], set(), pay.Keys(NAME), {}, collections.Counter()
    for rel, stmts in found:
        currency, n = _currency(stmts), 0
        for s in stmts:
            bank, acct = s["bank"].strip(), s["acct"].strip()
            if (bank, acct) not in labels:   # (files sorted, statements in file order) one label an account
                base = _label(s)
                used[base] += 1
                labels[bank, acct] = (base, base if used[base] == 1 else f"{base} ({used[base]})")
            base, shown = labels[bank, acct]
            look = lookup(account_key, bank, acct) if account_key else None
            cur = s["cur"].strip().upper()
            for row in s["rows"]:
                n += 1
                where = f"{rel} transaction {n}"
                posted, cell = row.get("DTPOSTED", ""), row.get("TRNAMT", "")
                day, amount = ymd(posted[:8]), _amount(cell)
                if day:
                    days.append(day)
                ok = False
                if not day:   # one not on the calendar (2026-02-30) is said once for the upload, by says_impossible_dates
                    if not says_a_date(posted[:8]):
                        warn.row("with a date that couldn't be read", where)
                elif not cell.strip() or (amount is not None and not amount):
                    warn.row("with no amount", where)
                elif amount is None:
                    warn.row("with an amount that couldn't be read", where)
                elif too_much_money(amount):   # _payments.payment() would drop it: the first read doesn't offer it either
                    warn.row(f"with an amount too large to be one (at most ${MAX_MONEY:,.0f})", where)
                else:
                    ok = True
                trn = row.get("TRNTYPE", "").strip().upper()
                sym = row.get("CURSYM", "").strip().upper()
                memo = pay.masked(row.get("MEMO", "")) or (f"Check {row['CHECKNUM']}" if row.get("CHECKNUM") else "")
                payee = pay.masked(row.get("NAME", "") or row.get("PAYEE", "") or row.get("MEMO", ""))   # (#1956) before any key
                fitid, key, twice = row.get("FITID", ""), None, False
                if ok and fitid:
                    twice = (bank, acct, fitid.lower()) in seen
                    seen.add((bank, acct, fitid.lower()))
                if ok:
                    key = hkey(NAME, look, fitid) if fitid and look else \
                        keys(day, pay.clean(payee, pay.PAYEE_MAX), f"{-amount:.2f}", pay.clean(base, pay.ACCOUNT_MAX),
                             pay.clean(memo, pay.MEMO_MAX))
                out.append({"rel": rel, "day": day, "amount": amount, "ok": ok,
                            "kind": "transfers" if trn in TRANSFERS else "fees and interest" if trn in FEES else "",
                            "same": not (cur and cur != currency) and not (sym and sym != (cur or currency)),
                            "currency": (sym or cur or "")[:3], "twice": twice, "key": key, "payee": payee, "memo": memo, "sic": row.get("SIC", "").strip(),
                            "label": base, "account": shown, "lookup": look})
    return out, days


def _text(r):
    return f"{r['payee']} {r['memo']}"


def _files(files):
    """[(rel, statements)] for each OFX file of the upload, sorted, and the warnings for the others. ValueError for
    none, past _payments.MAX_ROWS rows in the upload, or a file _ofx refuses."""
    warn, found, n = _csv._Warnings(), [], 0
    for rel in sorted(files):
        how = _ofx.kind(rel, _head(rel, files[rel]))
        if not how:
            warn.add(NotRead(NOT_OFX.format(rel=rel), rel))
            continue
        with opened(files[rel]) as f:
            raw = f.read(_ofx.MAX_BYTES + 1)
        try:
            stmts = _ofx.statements(rel, raw, how, pay.MAX_ROWS - n)
        except _ofx.TooMany:
            raise ValueError(TOO_MANY.format(rel=rel, n=pay.MAX_ROWS)) from None
        n += sum(len(s["rows"]) for s in stmts)
        found.append((rel, stmts))
        took(rel)
    if not found:
        raise ValueError(NO_OFX)
    return found, warn


@says_impossible_dates
def parse(files, choose=None, hints=(), account_key=None):
    """The upload's OFX and QFX files, read: {"data": data.json shape, "warnings": [...], "choices": what to choose
    from}, and with a choice, "choice" and the chosen payments. A first read (choose None) holds no payments.
    account_key: the profile's key for its accounts' lookups; with none, no account is offered or matched. Raises
    ValueError when no file is OFX, past _payments.MAX_ROWS rows in the upload, or for a file _ofx refuses."""
    key = account_key if isinstance(account_key, str) and _KEY.fullmatch(account_key) else None
    found, warn = _files(files)
    read, days = _read(found, warn, key)

    payable = [r for r in read if r["ok"] and not r["kind"] and r["same"] and not r["twice"]]
    spent = [r for r in payable if r["amount"] < 0]
    accounts = collections.Counter(r["lookup"] for r in spent if r["lookup"])
    lists = [pay.offer(*WHOLE, accounts, labels={r["lookup"]: r["account"] for r in spent if r["lookup"]})] if accounts else []
    coded = sum(1 for r in spent if r["sic"] in pay.CARE_CODES)
    flags = [{"key": CODES[0], "label": CODES[1].format(n=coded), "on": True}] if coded else []
    choices = pay.choices(len(read), days, lists, flags=flags, words=pay.suggest([_text(r) for r in payable], hints))
    data = {"events": [], "details": {}, "labs": [], "costs": [], "outOfPocket": {"payments": []}}
    out = {"data": data, "warnings": warn.list(), "choices": choices}
    if choose is None:
        return out
    whole = choose.get("whole") if isinstance(choose.get("whole"), list) else []
    picked = {x for x in whole if isinstance(x, str)} if key else set()
    codes = choose.get("codes", True) is True
    words = [w for w in choose.get("words") or [] if isinstance(w, str)]
    payments, left, currencies = [], collections.Counter(), set()
    for r in read:
        if not r["ok"]:
            continue
        if r["kind"]:
            left[r["kind"]] += 1
        elif not r["same"]:
            left["in another currency"] += 1
        elif r["twice"]:
            left["listed twice in the upload"] += 1
        elif _kept(r, picked, codes, words):
            p = _payment(r)
            if p:
                payments.append(p)
                currencies.add(r["currency"])
    out["warnings"] = [*out["warnings"], *(w for w in (currency_said(currencies), pay.mostly_refunds(payments)) if w)]
    payments.sort(key=lambda p: (p["d"], p["payee"].lower(), p["amount"]))
    data["outOfPocket"]["payments"] = payments
    applied = {k: v for k, v in choose.items() if k != "labels"}
    if "whole" in choose:
        applied["labels"] = _labels(whole, choose.get("labels"), {r["lookup"]: r["account"] for r in read if r["lookup"]})
    out["choice"] = pay.applied(applied, read=len(read), kept=len(payments), left_out=[(left[w], w) for w in LEFT_OUT])
    return out


def _kept(r, whole, codes, words):
    """Whether a row that can be a payment is chosen: in an account ticked as all care, money out; elsewhere, money out
    whose payee or memo a chosen word starts a word of, or (codes) whose merchant code says care, and money in (a
    refund) only by a word."""
    out = r["amount"] < 0
    if r["lookup"] and r["lookup"] in whole:
        return out
    return any(pay.hits(_text(r), w) for w in words) or (out and codes and r["sic"] in pay.CARE_CODES)


def _labels(whole, remembered, mine):
    """What the choice applied remembers of its accounts' labels, for Settings to show: "<lookup> <label>" for each
    account ticked as all care, sorted, its label this upload's, else the one remembered with it; one with neither is
    left out."""
    known = {}
    for e in remembered if isinstance(remembered, list) else []:
        if isinstance(e, str) and len(e) > 17 and e[16] == " ":
            known.setdefault(e[:16], e[17:])
    return sorted({f"{x} {mine.get(x) or known[x]}" for x in whole if isinstance(x, str) and (mine.get(x) or known.get(x))})


def _payment(r):
    """A chosen row as a payment: money out paid with its account (as labelled), money in a refund (negative). The
    amount, exact until here and rounded to the cent in _read, becomes a float only now."""
    return pay.payment(r["day"], r["payee"], float(-r["amount"]), r["account"], r["memo"], "", None, key=r["key"])
