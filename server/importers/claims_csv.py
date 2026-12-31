"""Generic insurance claims spreadsheet (EOB CSV): the catch-all for insurers without an importer of their own.

One row per claim, or per service line of a claim, with columns for the date of service, the provider, the amount
billed, what the plan paid and what the member owes; optionally the claim status, claim number, a description of
the service, its CPT/HCPCS/revenue code, the claim type (medical or pharmacy), the insurer, a last date of service and
the part of what the member owes that went toward the deductible (#1163: costplan.py counts it; a file without that
column says nothing of the deductible).
Headers are matched by common spellings, and a caller can pass `mapping` to `parse` for files whose headers differ,
as with the lab spreadsheet importer (csv_labs), whose delimiter, encoding, number and date handling this reuses.

Rows that share a claim number are one claim: their amounts are added up and each row is a service line. Medical
claims become `claim` events and pharmacy rows `rx` events, each with a Costs row whose care category is found the
way build.py finds it for UHC and BCBS claims (from the codes, else the descriptions and provider).

One claim number that several files of an upload give in several states counts as the insurer's latest word has it, voided over
processed over pending, whatever the files' names and order, and a line that several files give counts once, as uploading them
one after the other would (_claims.Claims.settled). A file with a row both voided and live has it sent again after the void, and
the live one counts. Different lines are added up, and the review says to check them. A claim the insurer marked voided or
cancelled is kept with its status and counts as $0, so one saved before is updated; a voided row beside others that count is
left out with a warning; neither where the file takes its amounts back in a negative row of its own.

Source keys: "claims-csv:<claim number>", or for a row without one "claims-csv:h:" + a hash of the date, provider,
description and amounts. Two identical rows without a claim number are one claim listed twice: the second is left
out with a warning. How claims link to visits: see `_claims`.
"""
import collections
import csv
import io
import re

from . import csv_labs as _csv
from ._claims import DENIED as _DENIED, Claims, currency_cell, currency_of, currency_said, hkey, nice_drug, stage
from ._payments import REREAD
from .common import MAX_MONEY, Check, NotRead, column, number_text, too_much_money, took

NAME = "claims-csv"
LABEL = "Insurance claims spreadsheet (EOB CSV)"
ASKS_DATES = True   # (#2032) parse takes dates and prefer and returns "dates", for the review to ask how they read
INSURER = "Insurance"   # when the file has no insurer column and the caller names none

FIELDS = {
    "date": ["date", "date of service", "service date", "dos", "date s of service", "service from", "service from date",
             "from date", "service start date", "start date", "date of visit", "visit date", "service begin date",
             "first date of service", "claim date", "date received", "date of care"],
    "end": ["to date", "service to", "service to date", "service end date", "end date", "last date of service",
            "through date", "thru date"],
    "provider": ["provider", "provider name", "doctor", "physician", "facility", "rendering provider", "billing provider",
                 "servicing provider", "provider facility", "paid to", "payee", "seen by", "pharmacy", "vendor",
                 "provider or facility", "doctor facility"],
    "billed": ["billed", "amount billed", "billed amount", "total billed", "billed charges", "charges", "charge",
               "total charges", "total charge", "amount charged", "charged", "provider charges", "provider billed",
               "submitted", "submitted charges", "amount submitted", "billed charge", "charge amount"],
    "paid": ["plan paid", "insurance paid", "paid by plan", "health plan paid", "plan pays", "plan paid amount",
             "paid", "paid amount", "amount paid", "insurer paid", "benefit paid", "benefits paid", "paid by insurance",
             "insurance payment", "plan payment", "plan responsibility", "your plan paid", "plan paid provider",
             "amount plan paid", "insurance paid amount", "plan discount and payment"],
    "owe": ["member owes", "you owe", "your share", "patient responsibility", "your responsibility",
            "member responsibility", "amount you owe", "patient owes", "you may owe", "what you owe", "member liability",
            "patient pays", "your cost", "out of pocket", "patient balance", "member pays", "your total cost",
            "member cost", "patient responsibility amount", "patient share", "member share", "you pay", "amount owed",
            "your portion", "patient portion", "total you owe", "you may be billed", "member responsibility amount"],
    "ded": ["deductible", "toward deductible", "toward the deductible", "applied to deductible", "applied to the deductible",
            "deductible applied", "deductible amount", "amount applied to deductible", "your deductible", "member deductible",
            "deductible paid", "paid toward deductible", "deductible met"],
    "status": ["status", "claim status", "claim state", "processing status"],
    "claim": ["claim", "claim id", "claim number", "claim no", "claim ref", "claim reference", "claim num",
              "claim nbr", "claim identifier", "reference number", "eob number"],
    "desc": ["description", "service", "services", "service description", "procedure", "procedure description",
             "description of service", "type of service", "service type", "details", "drug", "drug name",
             "medication", "item", "service provided", "treatment"],
    "code": ["code", "cpt", "cpt code", "procedure code", "hcpcs", "hcpcs code", "service code", "revenue code",
             "cpt hcpcs", "cpt hcpcs code", "billing code"],
    "kind": ["claim type", "type", "kind", "type of claim", "benefit type", "coverage type"],
    "insurer": ["insurer", "insurance", "plan", "payer", "payor", "health plan", "carrier", "plan name", "insurance company",
                "insurance plan"],
}
REQUIRED = ("date", "provider", "billed", "paid", "owe")
DESCRIBE = {"date": "the date of service", "provider": "the provider", "billed": "the amount billed",
            "paid": "what the plan paid", "owe": "what you owe"}

TEMPLATE = ("Date of service,Provider,Description,Code,Billed,Plan paid,You owe,Status,Claim number\r\n"
            "2025-03-14,Valley Reference Laboratory,Comprehensive metabolic panel,80053,142.00,61.18,12.35,Processed,EX-1001\r\n"
            "2025-03-20,Dr. Avery Lin,Office visit,99214,385.00,212.40,40.00,Processed,EX-1002\r\n")

_LOOKUP = {s: f for f, spellings in FIELDS.items() for s in spellings}
_PHARMACY = re.compile(r"pharm|\brx\b|drug|prescription", re.I)


def _field(header):
    n = _csv._norm(header)
    if n in _LOOKUP:
        return _LOOKUP[n]
    bare = _csv.bare_header((header or "").replace("$", " "))
    if bare in _LOOKUP:
        return _LOOKUP[bare]
    bare = re.sub(r"\b(amount|amt|total)\b", " ", bare)   # "Billed Amt", "Total Plan Paid"
    return _LOOKUP.get(" ".join(bare.split()))


def _columns(header):
    cols = {}
    for i, h in enumerate(header):
        f = _field(h)
        if f and f not in cols:
            cols[f] = i
    return cols


def _header(lines):
    """(index, delimiter, cells, columns) of the best header row among the first lines."""
    best = None
    for i, line in enumerate(lines[:_csv.HEADER_SCAN]):
        if not line.strip():
            continue
        d = _csv._delimiter(line)
        cells = next(csv.reader([line], delimiter=d), [])
        cols = _columns(cells)
        score = sum(f in cols for f in REQUIRED) * 10 + len(cols)
        if best is None or score > best[0]:
            best = (score, i, d, cells, cols)
        if all(f in cols for f in REQUIRED):
            break
    return best[1:] if best else None


def reads(files):
    """(importers.unread) The spreadsheets parse() reads: those whose column names it knows."""
    return {rel for rel, path in _csv._candidates(files)
            if (h := _header(_csv.head_lines(path))) and all(f in h[3] for f in REQUIRED)}


def detect(files):
    """How sure we are that the upload is a claims spreadsheet, from header rows only.

    0.8 with every required column, above the lab spreadsheet importer's best (0.75); 0.5 without a provider
    column; 0.1 when it looks close enough to offer the column mapper."""
    best = 0.0
    for _, path in _csv._candidates(files):
        try:
            text = _csv._read_text(path, limit=16384)
        except OSError:
            continue
        h = _header(text.split("\n"))
        if not h:
            continue
        cols = h[3]
        money_cols = sum(f in cols for f in ("billed", "paid", "owe"))
        if all(f in cols for f in REQUIRED):
            score = 0.8
        elif "date" in cols and "billed" in cols and money_cols >= 2:
            score = 0.5
        elif "date" in cols and money_cols >= 2:
            score = 0.1
        else:
            score = 0.0
        best = max(best, score)
    return best


def _resolve_mapping(header, mapping):
    cols = {}
    for f, h in mapping.items():
        if f not in FIELDS or h in (None, ""):
            continue
        if isinstance(h, int):
            if not 0 <= h < len(header):
                raise ValueError(f"Column {h + 1} for {DESCRIBE.get(f, f)} isn't in the file.")
            cols[f] = h
            continue
        hits = [i for i, c in enumerate(header) if c.strip() == str(h).strip()] or \
               [i for i, c in enumerate(header) if _csv._norm(c) == _csv._norm(str(h))]
        if not hits:
            raise ValueError(f"There's no column called {h!r} in the file.")
        cols[f] = hits[0]
    return cols


def _missing_message(rel, header, cols):
    missing = [f for f in REQUIRED if f not in cols]
    names = ", ".join(DESCRIBE[f] for f in missing[:-1]) + (" and " if len(missing) > 1 else "") + DESCRIBE[missing[-1]]
    examples = "; ".join(f"{DESCRIBE[f]}: " + ", ".join(repr(s.title()) for s in FIELDS[f][:3]) for f in missing)
    found = ", ".join(column(h.strip()) for h in header if h.strip()) or "nothing"
    return (f"{rel} has no column for {names}. Name the column{'s' if len(missing) > 1 else ''} with a header "
            f"such as {examples}, or choose the columns by hand. Columns found: {found}.")


def currency_column(header, cols):
    """The index of a spreadsheet's Currency column, or None."""
    return next((i for i, h in enumerate(header) if i not in cols.values() and _csv._norm(h) in ("currency", "currency code")), None)


def currency_read(column, rows):
    """The Currency column's index where each of its filled cells is a code or a sign, else None: named among those not read."""
    if column is None or any(column < len(c) and c[column].strip() and not currency_cell(c[column]) for _, c in rows):
        return None
    return column


def row_currencies(cells, column, amounts):
    """The currencies a row names: in its Currency column (column: its index, or None), else by its amounts' own signs."""
    said = currency_cell(cells[column]) if column is not None and column < len(cells) else None
    return {said} if said else {currency_of(a) for a in amounts}


def _rows(rel, path, mapping):
    lines = _csv._read_text(path).split("\n")
    h = _header(lines)
    if not h:
        raise ValueError(f"{rel} is empty.")
    i, delim, header, cols = h
    if mapping:
        cols = {**cols, **_resolve_mapping(header, mapping)}
    if any(f not in cols for f in REQUIRED):
        raise ValueError(_missing_message(rel, header, cols))
    out = []
    reader = csv.reader(io.StringIO("\n".join(lines[i + 1:])), delimiter=delim)
    try:
        for cells in reader:
            out.append((i + 1 + reader.line_num, cells))
    except csv.Error as e:
        raise ValueError(f"{rel} couldn't be read as a spreadsheet near line {i + 1 + reader.line_num}: {e}.") from None
    return out, cols, header


def _not_read(warn, rel, header, cols, rows, also=()):
    """Say which of a spreadsheet's columns weren't read: one whose words change what a row means (a member, an adjustment)
    is seen in the review. Only those that hold something."""
    names = [" ".join(h.split())[:60] for i, h in enumerate(header) if h.strip() and i not in cols.values() and i not in also
             and any(i < len(c) and c[i].strip() for _, c in rows)]
    if names:
        shown = ", ".join(names[:12]) + (f" and {len(names) - 12} more" if len(names) > 12 else "")
        warn.add(f"{rel}: column{'s' if len(names) != 1 else ''} not read: {shown}.")


_MONEY_JUNK = re.compile(r"[$€£¥\s]|USD|EUR|GBP", re.I)


def _money(s, decimal_comma, before=False):
    """An amount from "$1,234.56", "1.234,56", "(12.00)" or "-12"; 0.0 for "" or "-"; None when unreadable. before: as
    it was read until 0.4.0 ("1.250" beside decimal commas as 1.25), which source keys made of amounts go on holding."""
    s = _MONEY_JUNK.sub("", s or "")
    neg = s.startswith("(") and s.endswith(")")
    s = s.strip("()")
    if s in ("", "-", "—", "–", "n/a", "N/A"):
        return 0.0
    if decimal_comma and not before and re.fullmatch(r"[-+]?[1-9][0-9]{0,2}(?:\.[0-9]{3})+", s):   # "1.250" beside "1.250,00": in thousands, as money has two decimals
        s = s.replace(".", "")
    if "," not in s and s.count(".") == 1:
        decimal_comma = None   # money's thousands are settled above: any other single point is a decimal one ("0.250")
    x = number_text(s, decimal_comma)
    if x is None:
        return None
    return round(-float(x) if neg else float(x), 2)


def parse(files, mapping=None, insurer=None, dates=None, prefer=None):
    """Claims from every spreadsheet in the upload, as {"data": data.json shape, "warnings": [...]}.

    mapping: optional {field: header text or column index} for files whose headers aren't recognised, with fields
    date, end, provider, billed, paid, owe, ded, status, claim, desc, code, kind and insurer. insurer: the plan's name
    for files without an insurer column (default "Insurance"). dates, prefer and the "dates" returned: how each file's
    numeric dates read, as csv_labs.parse's (#2032). Raises ValueError when no file can be read."""
    warn = _csv._Warnings()
    found, errors = [], []
    for rel, path in _csv._candidates(files):
        try:
            rows, cols, header = _rows(rel, path, mapping)
        except ValueError as e:
            errors.append((rel, str(e)))
            continue
        currency = currency_column(header, cols)
        _not_read(warn, rel, header, cols, rows, {currency_read(currency, rows)})
        found.append((rel, rows, cols, currency))
        took(rel)
    if not found:
        if errors:
            raise ValueError(" ".join(e for _, e in errors))
        raise ValueError("The upload has no spreadsheet (.csv, .tsv or .txt file) to read claims from.")
    for rel, e in errors:
        warn.add(NotRead(f"Not read: {e}", rel, why=True))

    claims = collections.OrderedDict()   # claim number (or row) -> rows, in file order
    currencies, asked = set(), {}
    for rel, rows, cols, currency in found:
        get = lambda cells, f: cells[cols[f]].strip() if f in cols and cols[f] < len(cells) else ""   # noqa: E731
        amounts = [get(c, f) for _, c in rows for f in ("billed", "paid", "owe", "ded")]
        decimal_comma = any(re.search(r"\d,\d{2}\)?$", a) for a in amounts) and \
            not any(re.search(r"\d\.\d{2}\)?$", a) for a in amounts)
        order, guessed, questions = _csv.read_dates([(get(c, "date"), get(c, "end")) for _, c in rows],
                                                   (dates or {}).get(rel), prefer)
        if questions:
            asked[rel] = questions
        for sep in guessed:
            warn.add(Check(_csv.either_way(rel, sep, order[sep])))
        for line, cells in rows:
            if not any(c.strip() for c in cells):
                continue
            where = f"{rel} line {line}"
            raw_date = get(cells, "date")
            if not raw_date:
                warn.row("with no date of service", where)
                continue
            t = _csv._timestamp(raw_date, "", order)
            if not t:
                warn.row("with a date that couldn't be read", f"{where} ({raw_date!r})")
                continue
            amt = {f: _money(get(cells, f), decimal_comma) for f in ("billed", "paid", "owe")}
            amt["ded"] = _money(get(cells, "ded"), decimal_comma) if get(cells, "ded") else None   # none said: none
            bad = [f for f, x in amt.items() if x is None and (f != "ded" or get(cells, f))]
            if bad:
                warn.row("with an amount that couldn't be read", f"{where} ({get(cells, bad[0])!r})")
                continue
            big = [f for f, x in amt.items() if x is not None and too_much_money(x)]
            if big:   # (release 0.3.0) sums of such amounts were Infinity, which the page can't read
                warn.row(f"with an amount too large to be one (at most ${MAX_MONEY:,.0f})", f"{where} ({get(cells, big[0])!r})")
                continue
            currencies |= row_currencies(cells, currency, [get(cells, f) for f in amt])
            end = _csv._timestamp(get(cells, "end"), "", order) if get(cells, "end") else None
            row = {"t": t, "end": end, "provider": get(cells, "provider"), "desc": get(cells, "desc"),
                   "code": get(cells, "code"), "status": get(cells, "status"), "kind": get(cells, "kind"),
                   "insurer": get(cells, "insurer"), "claim": get(cells, "claim"), **amt}
            row["was"] = {f: _money(get(cells, f), decimal_comma, before=True) for f in amt if amt[f] is not None}
            group = ("claim", row["insurer"], row["claim"]) if row["claim"] else ("row", rel, line)
            claims.setdefault(group, []).append((rel, row))

    if said := currency_said(currencies):
        warn.add(said)
    out = Claims(NAME, ("row", "rows"))
    out.over([x for came in claims.values() for x in came])
    dead, rows_of = out.dead, {group: out.settled(came) for group, came in claims.items()}
    # a claim with no number goes by its content, and the first one added has it: the furthest along, but not a voided one
    # that a file has live as well, sent again
    same = lambda r: tuple(r[k] for k in ("t", "provider", "desc", "code", "billed", "paid", "owe"))   # noqa: E731
    live, void = ({(group[1], same(rows[0])) for group, rows in rows_of.items() if group[0] == "row" and dead(rows[0]) == gone} for gone in (False, True))
    resent = {row for _, row in live & void}

    def turn(item):
        group, rows = item
        if group[0] == "claim":
            return 3 if dead(rows[0]) else 1
        return 3 if dead(rows[0]) and same(rows[0]) in resent else 2 - stage(rows[0]["status"])

    for group, rows in sorted(rows_of.items(), key=turn):
        _add(out, rows, insurer or INSURER, dead(rows[0]))
    if out.repeated:
        warn.add(f"Left out {out.repeated} claim{'s' if out.repeated != 1 else ''} listed twice (same date, provider and amounts).")
        out.repeated = 0
    if not out.events:
        msgs = warn.list()
        raise ValueError("No claims could be read from the spreadsheet." + (" " + " ".join(msgs) if msgs else ""))
    res = out.result()
    res["warnings"] = warn.list() + res["warnings"]
    return {**res, "dates": asked} if asked else res


def _add(out, rows, default_insurer, void):
    first = rows[0]
    t = min(r["t"] for r in rows)
    date = t[:10]
    last = max((r["end"] or r["t"]) for r in rows)[:10]
    billed, paid, owe = (round(sum(r[f] for r in rows), 2) for f in ("billed", "paid", "owe"))
    was = (round(sum(r["was"][f] for r in rows), 2) for f in ("billed", "paid", "owe"))   # its key without a claim number, the same once it's voided
    ded = round(sum(r["ded"] or 0.0 for r in rows), 2) if any(r["ded"] is not None for r in rows) else None
    if void:
        billed = paid = owe = 0.0
        ded = None if ded is None else 0.0
    insurer = first["insurer"] or default_insurer
    prov = first["provider"]
    says = [r for r in rows if r["status"]]   # a voided row or a reversal speaks for the claim only where nothing else does
    status = next((r["status"] for r in says if stage(r["status"]) < 2 and r["billed"] >= 0 and r["owe"] >= 0), says[0]["status"] if says else "")
    denied = bool(_DENIED.search(status))
    claim_id = first["claim"] or None
    if claim_id:
        key = out.key(f"{NAME}:{claim_id}", f"{NAME}:{claim_id}|{date}")
    else:
        key = out.key(hkey(NAME, date, prov, first["desc"], first["code"], *was))
    if not key:
        return
    out.voided += void
    read = {name: r["was"][f] for r in rows for f, name in (("billed", "billed"), ("paid", "paid"), ("owe", "owe"), ("ded", "ded"), ("ded", "deductible"))
            if f in r["was"] and r["was"][f] != r[f]}
    reread = {REREAD: read} if read and not claim_id and not void else {}   # (without a number a claim is one row; a voided one's $0 corrects nothing)
    pharmacy = any(_PHARMACY.search(r["kind"]) for r in rows) or "pharmacy" in [r["kind"].lower() for r in rows]
    if pharmacy:
        name = first["desc"]
        drug = nice_drug(name) if name and name == name.upper() else (name or "Prescription")
        i = out.add(t, "rx", drug, " · ".join(x for x in ["Pharmacy fill", prov, insurer] if x),
                    {"type": "claim", "insurer": insurer, "kind": "Pharmacy", "drug": name or None, "provider": prov or None,
                     "claimId": claim_id, "billed": billed, "paid": paid, "owe": owe, "status": status,
                     **({"deductible": ded} if ded is not None else {})}, key, abn=1 if denied else None, **reread)
        out.cost(i, date, insurer, billed, paid, owe, status, "pharmacy", "Pharmacy", prov, drug, ded=ded)
        return
    lines = [{"date": (r["end"] or r["t"])[:10], "desc": r["desc"][:140], "code": r["code"], "billed": r["billed"], "denied": []}
             for r in rows if r["desc"] or r["code"]]
    title = next((l["desc"] for l in lines if l["desc"] and len(l["desc"]) < 70), "") or (prov or "Medical claim").title()
    detail = {"type": "claim", "insurer": insurer, "kind": "Medical", "provider": prov or None, "claimId": claim_id,
              "billed": billed, "paid": paid, "owe": owe, "status": status, "lines": lines, **({"deductible": ded} if ded is not None else {})}
    if last != date:
        detail["end"] = last
    i = out.add(t, "claim", title, " · ".join(x for x in [prov.title(), insurer] if x) + (" · denied" if denied else ""),
                detail, key, end=last + "T12:00:00" if last != date else None, abn=1 if denied else None, **reread)
    out.cost(i, date, insurer, billed, paid, owe, status, "medical", out.category(title, lines, prov, date), prov, title, ded=ded)
