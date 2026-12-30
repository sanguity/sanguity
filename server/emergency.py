"""The emergency card (#1126, #1162): what someone helping in an emergency needs, as a file the person carries. Never a
page anyone opens without signing in: no share link, no address.

Nothing goes on it by itself (the owner's decision, #1162): the person makes it in its editor (Sharing → Emergency
card), and the records only suggest. ecard.py keeps what they made (the profile setting emergency.card, encrypted).

suggestions(db, pid, uid) are what the records and About this person offer, each {key, section, text, from, field?}
with Add in the editor: the allergies with their reactions (or a record's own words that there are none), the blood
type from a lab result (blood_from_labs: LOINC 882-1 ABO and Rh group, or 883-9 ABO with 10331-7 Rh, or a series named
so) and the one typed under About this person, the emergency contacts typed there, the current medications with their
strength typed in and dose (summary._medications: Sanguity's own list, #1091), the current conditions (problems.conditions: active,
recurrence, relapse or no status, where any record says so), the care team (the
providers and clinics of the visits and appointments), the insurance plans (#1137, insurance.card_lines) and the key
documents on file (#1135, keydocs.on_card); the birth date and the latest clinic weight for Personal details. A
suggestion's key is its section and words hashed: a dose changed is a new suggestion. One already on the card (added
from it, or in the same words) isn't offered again; one there wasn't when the card was saved is "new", and the editor
says how many, never changing the card itself (offered).

view(card, profile, date_format) is the card as its files say it: its name (the legal name, else the profile's),
"Card last updated <date>", its parts in order ({id, heading, lines, print, lock, nouns}; a part with no lines, or on
neither file, left out), its QR codes' texts (qr_text) when it has them: the printed card's (qr.text, what it left
out qr.left) from the printed sections alone, and with "On the lock-screen image too" the image's (qr.lockText,
qr.lockLeft) from the lock-screen sections alone, so neither file's code holds a section kept off it; pdfChanged: the
characters of the printed card the PDF's fonts show otherwise ([{char, prints}], pdfdoc.changed: ≠ as "!=", #1192), and pdfLines: each printed
line holding one ([{part, text, prints}], the name's part "Name", #1220), which the editor says. (#1697) A section of
one's own is a part like any, its heading the person's, its nouns line and lines; last into the QR code; its printed
heading said in pdfLines (part "Section heading", in capitals as it prints).

render_pdf(view, paper, form, qr) lays it out on Letter or A4, black and grey only, so it reads the same in greyscale:
form "page" (everything on the printed card, in type that reads at arm's length, onto more pages only if it must) or
"wallet" (a strip a bank card wide, four panels to fold like a fan into one, the cut and folds drawn; what doesn't fit
said as "and N more"); on both, a heading goes with its first line and a line stays whole past a fold or a page's end
(#1174). qr: the modules of the page's QR code of the view's qr text (www/js/qr.js, the app's one
encoder), drawn dark on the paper. The PDF's information dictionary holds its title only (pdfdoc.Document(author=None)).
The lock-screen image is drawn on the page (www/js/emergency.js) from the same view's lock parts and its qr lockText.
"""
import datetime, hashlib, re

from . import ecard, insurance, keydocs, medications, pdfdoc, person, problems, records, settings, summary

ABO_RH, ABO, RH = "882-1", "883-9", "10331-7"
_ABO_RH_NAME = re.compile(r"^(abo\s*(/|and|&|\+)?\s*rh|blood (type|group)\b|abo[- ]rh)", re.I)
_ABO_NAME = re.compile(r"^abo( group| type| grouping)?$", re.I)
_RH_NAME = re.compile(r"^rh(\s*\(d\))?( type| typing| factor)?$", re.I)
WALLET_NOTE = "More: see the card in my wallet"   # the lock-screen image, when the person carries the printed card


def _text(v):
    return " ".join(str(v or "").split())


def _results(s):
    """A series' results as (time, words as reported), oldest first: its text results and its points' values."""
    out = [(str(t[0]), _text(t[1])) for t in s.get("txt") or [] if isinstance(t, list) and len(t) >= 2]
    out += [(str(p[0]), _text(p[5] if len(p) > 5 and p[5] not in (None, "") else p[1])) for p in s.get("pts") or []
            if isinstance(p, list) and p]
    return sorted(x for x in out if x[1])


# A blood type result's words, read only when they say it plainly (#1192): every ABO letter standing alone must be the
# same one, and the Rh reading must be one way only. "O Rh-positive" is positive (a hyphen joining a word is not a minus
# sign); "O POS, antibody screen NEG" says both, so it's shown as reported, never guessed.
_ABO_WORD = re.compile(r"(?<![A-Z])(AB|A|B|O)(?![A-Z])")
_RHX = r"(?<![A-Z])RH\s*(?:\(D\)|D(?![A-Z]))?\s*"   # Rh, RhD, Rh(D)
_SIGNED = r"(?<![A-Z])(?:AB|A|B|O|D)\s*"           # O-, AB +, D-
_RH_NEG = re.compile(rf"(?<![A-Z])(?:RHD?)?NEG(?:ATIVE)?(?![A-Z])|(?:{_RHX}|{_SIGNED})-(?![\s-]*[A-Z0-9])|-\s*VE(?![A-Z])|-\s*$")
_RH_POS = re.compile(rf"(?<![A-Z])(?:RHD?)?POS(?:ITIVE)?(?![A-Z])|(?:{_RHX}|{_SIGNED})\+|\+\s*VE(?![A-Z])|\+\s*$")


def _upper(words):
    return re.sub("[\u2010-\u2015\u2212]", "-", words.upper())


def _abo(words):
    """The ABO group the words say: "AB", "A", "B" or "O"; None when none; "?" when they name more than one."""
    found = set(_ABO_WORD.findall(_upper(words)))
    return found.pop() if len(found) == 1 else "?" if found else None


def _rh(words):
    """"+" or "-" when the words say one Rh reading and not the other; None when they say none; "?" when both."""
    w = _upper(words)
    neg, pos = bool(_RH_NEG.search(w)), bool(_RH_POS.search(w))
    return "?" if neg and pos else "-" if neg else "+" if pos else None


def _newest(xs, today, when=lambda x: x[0]):
    """The last of xs (oldest first) up to today: one dated ahead (a year typed wrong) only where all are."""
    return next((x for x in reversed(xs) if not today or str(when(x))[:10] <= today), xs[-1])


def blood_from_labs(data, today=None):
    """The latest blood type in the records: {"type": "A+" (None when the result's words don't say one plainly),
    "said": the words shown, "date": YYYY-MM-DD, "reported": the result as reported, "others": the blood types other
    results say plainly that aren't this one [(words, day)], each with its latest}, or None. today: YYYY-MM-DD, as
    _newest's."""
    both, abo, rh = [], [], []
    for s in (data or {}).get("labs") or []:
        if not isinstance(s, dict) or s.get("watch"):
            continue
        code, name = str(s.get("loinc") or "").strip(), _text(s.get("name"))
        if re.search(r"antibod|screen|antigen|weak", name, re.I):
            continue
        part = both if code == ABO_RH or (not code and _ABO_RH_NAME.search(name)) else \
            abo if code == ABO or (not code and _ABO_NAME.match(name)) else \
            rh if code == RH or (not code and _RH_NAME.match(name)) else None
        if part is not None:
            part.extend(_results(s))
    for part in (both, abo, rh):   # (each series' oldest first: together too)
        part.sort()
    found = []
    if both:
        t, w = _newest(both, today)
        found.append((t, w, _abo(w), _rh(w)))
    if abo:
        t, w = _newest(abo, today)
        r = _newest(rh, today) if rh else None
        found.append((max(t, r[0]) if r else t, w + (f", Rh {r[1]}" if r else ""), _abo(w), _rh(r[1]) if r else None))
    if not found:
        return None
    t, words, a, r = _newest(sorted(found, key=lambda x: x[0]), today)
    typ = f"{a}{r}" if a in ("A", "B", "AB", "O") and r in ("+", "-") else None
    said = person.BLOOD_TYPES[typ] if typ else f"{a} (Rh not in the result)" if a not in (None, "?") and r is None \
        else f"{words} (as reported)"
    others = {}
    for when, w, x, y in sorted([*((t, w, _abo(w), _rh(w)) for t, w in [*both, *abo]), *((t, w, None, _rh(w)) for t, w in rh)]):
        x, y = x if x != "?" else None, y if y != "?" else None
        if (x and a not in (None, "?") and x != a) or (y and r in ("+", "-") and y != r):
            others[person.BLOOD_TYPES[x + y] if x and y else x or f"Rh {'positive' if y == '+' else 'negative'}"] = when[:10]
    return {"type": typ, "said": said, "date": t[:10], "reported": words, "others": list(others.items())}


def blood_line(fmt, lab):
    """blood_from_labs' result as the card says it, with what other results say where they disagree."""
    other = "".join(f"; a result of {_date(fmt, d)} says {w}" for w, d in lab["others"])
    return f"{lab['said']} (from a lab result of {_date(fmt, lab['date'])}{other})"


def condition_lines(data):
    """The names of the current conditions (problems.conditions: active, recurrence, relapse or no status)."""
    return [c["name"] for c in problems.conditions(data) if c["active"]]


def allergy_line(a):
    """"Penicillin (Hives), severe": the worst severity recorded, and what else records say where they disagree
    (problems.allergies): "severe (also recorded as mild)"; and a high criticality, unless the severity says as much; and
    that other records say it's resolved."""
    def words(k):
        said = (a.get("said") or {}).get(k, [])
        other = [f"“{problems.plain(w).lower()}”, not ranked here" if problems.unranked(said, w) else problems.plain(w).lower() for w, _ in said[1:]]
        return problems.plain(a[k]).lower() + (f" (also recorded as {', '.join(other)})" if other else "")
    rest = (f" ({', '.join(a['reactions'])})" if a["reactions"] else "") + (f", {words('severity')}" if a["severity"] else "") \
        + (f", criticality {words('criticality')}" if problems.high(a["criticality"]) and not problems.grave(a["severity"]) else "") \
        + (f", {problems.ended_words(a)}" if a.get("ended") else "")
    # (#2140) why one that says none is known is listed, after its name; only that is cut, so that the line fits the card
    room = ecard.MOST_TEXT - len(a["name"]) - len(rest) - len(" (noted: )")
    return problems.noted(a["name"], a.get("note", ""), max(20, min(120, room))) + rest


def contact_line(c):
    return c["name"] + (f" ({c['relationship']})" if c["relationship"] else "") + f": {c['phone']}"


def _date(c, d):
    try:
        x = datetime.date.fromisoformat(str(d)[:10])
    except ValueError:
        return str(d or "")
    f = c.get("date_format") or ""
    return x.isoformat() if f == "ymd" else f"{x.day} {x.strftime('%b')} {x.year}" if f == "dmy" else f"{x.strftime('%b')} {x.day}, {x.year}"


# ---------------------------------------------------------------- what the records suggest
def _key(section, text):
    return hashlib.sha256(f"{section}\n{text}".encode()).hexdigest()[:16]


def _providers(data):
    """The care team the records name: each visit's and appointment's provider (with the clinic) or clinic, newest
    first, one per name, at most 12."""
    det, seen = (data or {}).get("details") or {}, {}
    rows = [(str(e.get("t") or ""), det.get(str(e.get("id"))) or {}) for e in (data or {}).get("events") or []
            if isinstance(e, dict) and e.get("k") == "visit" and not e.get("hidden")]
    rows += [(str(u.get("t") or ""), u) for u in (data or {}).get("upcoming") or [] if isinstance(u, dict)]
    for _, d in sorted(rows, key=lambda r: r[0], reverse=True):
        if not isinstance(d, dict):   # (whatever was stored)
            continue
        who, where = _text(d.get("who")), _text(d.get("where"))
        if (who or where) and (who or where).lower() not in seen:
            seen[(who or where).lower()] = f"{who}, {where}" if who and where else who or where
    return list(seen.values())[:12]


def _weight(data, today=None):
    """The latest (_newest) clinic weight (clinicWeights: [date, pounds]) as the card says it, and its day; or None."""
    w = sorted((x for x in (data or {}).get("clinicWeights") or [] if isinstance(x, list) and len(x) >= 2
                and isinstance(x[1], (int, float)) and not isinstance(x[1], bool) and x[1] > 0), key=lambda x: str(x[0]))
    if not w:
        return None
    t, lb = _newest(w, today)[:2]
    return f"{lb * 0.45359237:.1f} kg ({lb:.0f} lb)", str(t)[:10]


# other parts of the records the card suggests from, registered by the features that have them (#1137 insurance
# cards): name -> rows(db, pid, data)
PARTS = {"insurance": lambda db, pid, data: [{"line": p["line"]} for p in insurance.card_lines(db, pid)]}


def suggestions(db, pid, uid):
    """What the records and About this person offer (module docstring), in the sections' order."""
    data = records.assemble(db, pid) or {}
    today = summary.today(db, uid).isoformat()
    about = person.of(settings.merged(db, pid, uid))
    fmt = {"date_format": summary.date_format(db, uid)}
    out = []

    def add(section, text, why, field=None, **more):   # (known by its words without the day a strength is listed on)
        out.append({"key": _key(section + (f".{field}" if field else ""), text), "section": section, "text": text + more.pop("after", ""),
                    "from": why, **more, **({"field": field} if field else {})})
    allergies = problems.allergies(data)[0]
    for a in allergies:
        add("allergies", allergy_line(a), "records", called=a["name"])   # (offered: its lines whatever else is said of it)
    for words, _ in [] if allergies else problems.none_known(data):
        add("allergies", words, "records")
    lab = blood_from_labs(data, today)
    if lab:
        add("blood", blood_line(fmt, lab), "records")
    if about["bloodType"]:
        add("blood", person.BLOOD_TYPES[about["bloodType"]], "about")
    for c in about["contacts"]:
        add("contacts", contact_line(c), "about")
    for m in summary._medications(data, today):
        add("medications", m["name"] + (f": {m['instructions']}" if m["instructions"] else ""), "records",   # name: with its strength
            **({"after": f" (listed {_date(fmt, m['listed'])})", "note": m["note"]} if m.get("listed") else {}))
    for line in condition_lines(data):
        add("conditions", line, "records")
    for line in _providers(data):
        add("careteam", line, "records")
    for i in PARTS["insurance"](db, pid, data):
        add("insurance", i["line"], "insurance")
    for d in keydocs.on_card(data):
        add("documents", d["line"], "records")
    if about["birthDate"]:
        add("details", _date(fmt, about["birthDate"]), "about", "dob")
    w = _weight(data, today)
    if w:
        add("details", f"{w[0]} on {_date(fmt, w[1])}", "records", "weight")
    return sorted(out, key=lambda x: ecard.IDS.index(x["section"]))


def offered(card, found):
    """The suggestions found less those on the card (added from it, or in its words), each marked "new" when the card
    was saved without it; and the keys of the card's lines added from a suggestion not found now: not an allergy's while
    the records have one the line names, though they say more or less of it now ("Penicillin (Hives), moderate" once
    it's suggested with its criticality too). -> (offered, gone)"""
    taken, words = set(card["detailsFrom"].values()), set()
    for i, s in card["sections"].items():
        taken.update(x["from"] for x in s["lines"] if x["from"])
        words.update((i, x["text"].lower()) for x in s["lines"])
    words.update((f"details.{k}", v.lower()) for k, v in card["details"].items() if v)
    seen, keys = set(card["seen"]), {f["key"] for f in found}
    named = [re.compile(re.escape(f["called"]) + r"\s*(?:$|[(,:])", re.I) for f in found if f.get("called")]   # (never "Penicillin V" or "Penicillin-x" for "Penicillin")
    keys.update(x["from"] for x in card["sections"].get("allergies", {"lines": []})["lines"] if x["from"] and any(n.match(x["text"]) for n in named))
    out = [{**{k: v for k, v in f.items() if k != "called"}, "new": bool(card["saved"]) and f["key"] not in seen} for f in found
           if f["key"] not in taken and (f"details.{f['field']}" if "field" in f else f["section"], f["text"].lower()) not in words
           and not ("note" in f and (f["section"], f["text"].rsplit(" (listed ", 1)[0].lower()) in words)]
    return out, sorted(k for k in taken if k not in keys)


# ---------------------------------------------------------------- the card as its files say it
NOUNS = {s[0]: s[4] for s in ecard.SECTIONS}
QR_MOST = 800   # the owner's decision (#1162): about 800 characters at most, so it scans at wallet size (version 23)
YIELD = ("careteam", "documents", "insurance")   # cut first from a wallet card that can't hold everything (_fit)
KEEP = ("alerts", "allergies")   # and these last
QR_FIRST = ("alerts", "allergies", "blood", "contacts", "medications")   # kept first when it can't hold everything


def _lines(card, i):
    if i == "details":
        return [f"{label}: {card['details'][k]}" for k, label in ecard.DETAILS if card["details"][k]]
    return [x["text"] for x in card["sections"][i]["lines"]]


def view(card, profile, date_format=""):
    """The card as its files say it (module docstring)."""
    fmt = {"date_format": date_format}
    parts = []
    for i in card["order"]:
        s, lines = card["sections"][i], _lines(card, i)
        if lines and (s["print"] or s["lock"]):
            parts.append({"id": i, "heading": ecard.heading(card, i), "lines": lines, "print": s["print"], "lock": s["lock"],
                          "nouns": list(NOUNS.get(i, ecard.OWN_NOUNS))})
    name = card["name"] or profile
    updated = f"Card last updated {_date(fmt, card['saved'])}" if card["saved"] else "Card not saved yet"
    out = {"name": name, "profile": profile, "saved": card["saved"], "updated": updated, "parts": parts,
           "qr": {"on": card["qr"]["on"], "lock": card["qr"]["lock"], "text": "", "left": [], "lockText": "", "lockLeft": [],
                  "most": QR_MOST}}
    if card["qr"]["on"]:   # each file's code from its own sections: a section kept off a file is never in its code
        out["qr"]["text"], out["qr"]["left"] = qr_text(name, [p for p in parts if p["print"]], updated)
        if card["qr"]["lock"]:
            out["qr"]["lockText"], out["qr"]["lockLeft"] = qr_text(name, lock_parts(out), updated)
    # (#1192) characters the PDF's fonts show otherwise (≠ as "!="), for the editor to say before it's printed; (#1220)
    # and each line they're in, with its part and as it prints ("Łukasz" as "?ukasz"). Only where they print otherwise
    # (pdfdoc.changed), not every line plain() spells another way: ⅓ as "1/3" and μg as "µg" say the same
    lines = [("Name", name)]
    for p in parts:
        if p["print"]:
            if p["id"] in ecard.CUSTOM:   # (#1697) a heading of one's own, as it prints (in capitals)
                lines.append(("Section heading", p["heading"].upper()))
            lines += [(p["heading"], t) for t in p["lines"]]
    out["pdfChanged"] = [{"char": c, "prints": p} for c, p in pdfdoc.changed("\n".join(t for _, t in lines))]
    out["pdfLines"] = [{"part": h, "text": t, "prints": pdfdoc.plain(t)} for h, t in lines if pdfdoc.changed(t)]
    return out


def qr_text(name, parts, updated):
    """The QR code's text: the card's own words (never a link), its parts in order, at most QR_MOST bytes of UTF-8.
    When they don't all fit, critical alerts, allergies, blood type, contacts and medications are kept first, then the
    rest in the card's order, the sections of one's own last (#1697), each part's lines from its first until one
    doesn't fit. -> (text, what was left out: [{id, heading, left, of}] in the card's order)"""
    head, foot = f"EMERGENCY CARD\n{name}", f"\n{updated}"
    room = QR_MOST - len((head + foot).encode())
    by, taken, left = {p["id"]: p for p in parts}, {}, []
    rest = [p["id"] for p in parts if p["id"] not in QR_FIRST]
    for i in [i for i in QR_FIRST if i in by] + [i for i in rest if i not in ecard.CUSTOM] + [i for i in rest if i in ecard.CUSTOM]:   # (#1697) one's own last: left out first
        p, n = by[i], 0
        for line in p["lines"]:
            cost = len(f"\n- {line}".encode()) + (0 if n else len(f"\n{p['heading'].upper()}".encode()))
            if cost > room:
                break
            room, n = room - cost, n + 1
        taken[i] = n
        if n < len(p["lines"]):
            left.append({"id": i, "heading": p["heading"], "left": len(p["lines"]) - n, "of": len(p["lines"])})
    body = "".join(f"\n{p['heading'].upper()}" + "".join(f"\n- {x}" for x in p["lines"][:taken[p['id']]])
                   for p in parts if taken.get(p["id"]))
    order = [p["id"] for p in parts]
    return head + body + foot, sorted(left, key=lambda x: order.index(x["id"]))


def lock_parts(v):
    return [p for p in v["parts"] if p["lock"]]


# ---------------------------------------------------------------- the PDF
PAPER = {"letter": (612, 792), "a4": (595.28, 841.89)}
MARGIN = 40
WALLET_W, WALLET_H = 243, 153   # 3.375 by 2.125 in, a bank card's size: each of the wallet strip's four panels
GREY = 0.35


def filename(v, kind, form="page"):
    slug = re.sub(r"[^A-Za-z0-9]+", "-", v["profile"]).strip("-")[:40] or "profile"
    return f"emergency-card-{slug}{'-wallet' if form == 'wallet' else ''}-{v['saved'] or 'unsaved'}.{kind}"


def _block(p, i, k, size, room, more, wraps):
    """The rows of part p (the i-th) showing k of its lines: its heading, then each line wrapped (wraps keeps each wrap
    for this one render, so no card text outlives it), then "and N more" for the rest."""
    hs = pdfdoc.wrap(p["heading"].upper(), size * 0.8, room, True)   # (#1697) a heading of one's own may be long: wrapped, kept together
    out = [(0, h, size * 0.8, True, False, size * 0.5 if i and not j else 0, True) for j, h in enumerate(hs)]
    bold = p["id"] == "alerts"
    for n, t in enumerate(p["lines"][:k]):
        if (t, bold) not in wraps:
            wraps[t, bold] = pdfdoc.wrap(t, size, room - 8, bold)
        ws = wraps[t, bold]
        out += [(8, w, size, bold, False, size * 0.15 if n and j == 0 else 0, j < len(ws) - 1) for j, w in enumerate(ws)]
    if k < len(p["lines"]):
        out.append((8, f"and {len(p['lines']) - k} more: {more}", size, False, True, 0, False))
    return out


def _rows(parts, shown, size, room, more, blocks=None):
    """The parts as rows to draw at size within room points: [(x offset, text, size, bold, grey, space above, keep)]; shown
    is how many lines of each part, the rest said as "and N more: <more>". A critical alert is in bold. keep: the row
    stays with the next one (#1174): a heading with its part's first line, a line wrapped onto more rows with the rest
    of itself, so neither is parted by a fold or a page's end. blocks: a dict that keeps each part's rows by (part, shown),
    so a part trimmed by a line is the only one laid again."""
    blocks = {} if blocks is None else blocks
    out = []
    for i, (p, k) in enumerate(zip(parts, shown)):
        if (i, k) not in blocks:
            blocks[i, k] = _block(p, i, k, size, room, more, blocks.setdefault("wraps", {}))
        out += blocks[i, k]
    return out


def _column(page, rows, x, top, bottom, folds=()):
    """Draws rows (when page is given) from top down; a row that would cross a fold starts below it, and so does a row
    kept with the next (_rows' keep) when they would be parted by the fold and fit together below it. -> the end's y"""
    folds = sorted(folds, reverse=True)
    y = top
    for n, (dx, t, size, bold, grey, above, keep) in enumerate(rows):
        y -= above
        h = g = size * 1.3   # g: this row and the rows kept with it
        m = n
        while rows[m][6] and m + 1 < len(rows):
            m += 1
            g += rows[m][5] + rows[m][2] * 1.3
        for k, f in enumerate(folds):
            below = folds[k + 1] if k + 1 < len(folds) else bottom
            if y - g < f < y + 1 and (y - h < f or g <= f - 4 - below):
                y = f - 4
        if page is not None and y - h >= bottom - 0.5:
            page.text(x + dx, y - size, t, size, bold, GREY if grey else 0)
        y -= h
    return y


def _fit(page, parts, x, top, bottom, room, sizes, more, folds=()):
    """parts drawn in the largest of sizes that fits between top and bottom; where even the smallest doesn't, parts show
    fewer lines ("and N more", counted, never cut silently): YIELD's first, then the longest of the rest, then the last
    parts none, and KEEP's only once all of those have given way; a line whose place "and 1 more" would take is put back.
    (#1697) The sections of one's own go first, at each size, a line at a time down to none, before the type gets smaller
    or any other part loses a line (review I1: type made smaller to keep them crowded the medical sections). -> lines left out"""
    own = [n for n, p in enumerate(parts) if p["id"] in ecard.CUSTOM]
    for size in sizes:
        blocks, shown = {}, [len(p["lines"]) for p in parts]
        fits = lambda: _column(None, _rows(parts, shown, size, room, more, blocks), x, top, bottom, folds) >= bottom   # noqa: E731
        if fits():
            break
        if own:   # (#1697) the sections of one's own give way at this size: none of them first, to know whether they can
            mine = [shown[n] for n in own]
            for n in own:
                shown[n] = 0
            if fits():   # (then as few as need to, a line at a time)
                for n, k in zip(own, mine):
                    shown[n] = k
                for _ in range(sum(mine)):
                    if fits():
                        break
                    shown[max(reversed(own), key=lambda n: shown[n])] -= 1
                break
    given = list(shown)
    among = lambda ids, inside=True: [n for n, p in enumerate(parts) if (p["id"] in ids) == inside]   # noqa: E731
    for some, least in ((among(YIELD), 1), (among(YIELD + KEEP, False), 1), (among(KEEP, False), 0), (among(KEEP), 1), (among(KEEP), 0)):
        while max((shown[n] for n in some), default=0) > least and not fits():
            if least:   # a line of the longest (of two as long, not the medications)
                shown[max(some, key=lambda n: (shown[n], parts[n]["id"] == "conditions"))] -= 1
            else:       # the last part's
                shown[max(n for n in some if shown[n])] = 0
    if shown != given and fits():   # (what still fits beside what was cut: a blood type is no longer than "and 1 more")
        for n in sorted(among(ecard.CUSTOM, False), key=lambda n: (parts[n]["id"] not in KEEP, parts[n]["id"] in YIELD, n)):
            for shown[n] in range(len(parts[n]["lines"]), shown[n] - 1, -1):
                if fits():
                    break
    _column(page, _rows(parts, shown, size, room, more, blocks), x, top, bottom, folds)
    return sum(len(p["lines"]) - k for p, k in zip(parts, shown))


def _qr(page, modules, x, y, side):
    """The QR code's modules, dark on the paper, with their 4-module quiet zone, in a square side wide from (x, y) down."""
    m = side / (len(modules) + 8)
    for r, row in enumerate(modules):
        for run in re.finditer("1+", row):
            page.rect(x + (run.start() + 4) * m, y - (r + 5) * m, len(run.group()) * m, m * 1.02, fill=0)


def _left_said(x):
    """(#1697) What's left out of a part, said: a built-in section by its heading in lower case ("devices and
    implants", "3 of 12 current medications"), one of the person's own by theirs as typed ("Pets at home", "2 of 5
    lines of Pets at home")."""
    if x["id"] in ecard.CUSTOM:
        return x["heading"] if x["left"] == x["of"] else f"{x['left']} of {x['of']} lines of {x['heading']}"
    return x["heading"].lower() if x["left"] == x["of"] else f"{x['left']} of {x['of']} {x['heading'].lower()}"


def _qr_note(v):
    left = v["qr"]["left"]
    return "" if not left else "Not in the QR code (too long for one): " + ", ".join(map(_left_said, left)) + "."


QR_SAYS = "Scan with a phone's camera: the card's text, read offline. It isn't a link."


def render_pdf(v, paper="letter", form="page", qr=None):
    """The card on Letter or A4 (module docstring). qr: the QR code's rows of "0" and "1", or None."""
    W, H = PAPER[paper]
    doc = pdfdoc.Document(title=f"Emergency card for {v['name']}", author=None, size=(W, H))
    parts = [p for p in v["parts"] if p["print"]]
    qr = qr if v["qr"]["on"] else None
    (_page if form == "page" else _wallet)(doc, v, parts, W, H, qr)
    return doc.output()


def _page(doc, v, parts, W, H, qr):
    p = doc.page()
    y = H - MARGIN
    p.text(MARGIN, y - 22, "EMERGENCY CARD", 22, True, 0)
    p.text_right(W - MARGIN, y - 12, v["updated"], 11, False, GREY)
    y -= 50
    for line in pdfdoc.wrap(v["name"], 18, W - 2 * MARGIN, True):
        p.text(MARGIN, y - 18, line, 18, True, 0)
        y -= 22
    p.line(MARGIN, y - 4, W - MARGIN, y - 4, 1.2, 0)
    y -= 14
    bottom, room = MARGIN, W - 2 * MARGIN
    if qr:   # the QR code at the foot, what it is beside it
        side = 150
        _qr(p, qr, W - MARGIN - side, MARGIN + side, side)
        ty = MARGIN + side - 14
        for t in pdfdoc.wrap(QR_SAYS, 10, room - side - 16) + pdfdoc.wrap(_qr_note(v), 10, room - side - 16):
            p.text(MARGIN, ty, t, 10, False, GREY)
            ty -= 13
        bottom = MARGIN + side + 12
    for size in (13, 12, 11, 10):
        rows = _rows(parts, [len(x["lines"]) for x in parts], size, room, "")
        if _column(None, rows, MARGIN, y, bottom) >= bottom:
            break
    # what doesn't fit one page goes on the next (never cut: this is the whole card)
    at, top = 0, y
    while at < len(rows):
        n, yy = at, top
        while n < len(rows):
            dx, t, size, bold, grey, above, _ = rows[n]
            if yy - above - size * 1.3 < bottom and n > at:
                break
            yy -= above + size * 1.3
            n += 1
        while at + 1 < n < len(rows) and rows[n - 1][6]:   # a heading, or part of a line, goes over with what it's kept with
            n -= 1
        _column(p, [r[:5] + (r[5] if i else 0, r[6]) for i, r in enumerate(rows[at:n])], MARGIN, top, bottom)
        at = n
        if at < len(rows):
            p = doc.page()
            p.text(MARGIN, H - MARGIN - 12, f"EMERGENCY CARD (continued): {v['name']}", 11, True, 0)
            top, bottom = H - MARGIN - 26, MARGIN


def _wallet(doc, v, parts, W, H, qr):
    p = doc.page()
    top, x, pad = H - MARGIN - 20, MARGIN, 8
    p.text(MARGIN, H - MARGIN - 9, "EMERGENCY CARD: WALLET CARD", 11, True, 0)
    bottom = top - 4 * WALLET_H
    p.box(x, bottom, WALLET_W, 4 * WALLET_H, 0.9, 0)   # the cut
    folds = [top - k * WALLET_H for k in (1, 2, 3)]
    for f in folds:
        p.line(x, f, x + WALLET_W, f, 0.5, GREY, dash=(3, 3))
    p.text(x + pad, top - pad - 10, "EMERGENCY", 10, True, 0)
    nm = pdfdoc.wrap(v["name"], 9, WALLET_W - 2 * pad, True)
    for i, t in enumerate(nm[:2]):
        p.text(x + pad, top - pad - 22 - 10 * i, t, 9, True, 0)
    under = top - pad - 22 - 10 * min(len(nm), 2)
    p.text(x + pad, under, v["updated"], 6, False, GREY)
    text_bottom = bottom + pad
    if qr:   # the last panel: the QR code, and what it is beside it
        side = WALLET_H - 2 * pad + 4
        _qr(p, qr, x + pad - 4, bottom + WALLET_H - pad + 2, side)
        ty = bottom + WALLET_H - pad - 8
        for t in pdfdoc.wrap(QR_SAYS, 6, WALLET_W - side - 2 * pad):
            p.text(x + side + pad, ty, t, 6, False, GREY)
            ty -= 8
        text_bottom = bottom + WALLET_H + pad
    left = _fit(p, parts, x + pad - 4, under - 6, text_bottom, WALLET_W - 2 * pad + 4, (8, 7.5, 7, 6.5, 6, 5.5), "see the full-page card",
                [f for f in folds if f > text_bottom])
    # beside it: how to cut and fold it
    ix, room = x + WALLET_W + 28, W - MARGIN - (x + WALLET_W + 28)
    say = ["Cut out along the solid outline.", "Fold along the dashed lines, back and forth like a fan, into a card the "
           "size of a bank card, the panel with EMERGENCY and the name on the outside.", v["updated"] + "."]
    if left:
        say.append(f"{left} line{'s' if left != 1 else ''} didn't fit the wallet card: the full-page card has everything.")
    if qr:
        say += [QR_SAYS] + ([_qr_note(v)] if _qr_note(v) else [])
    ty = top - 4
    for s in say:
        for t in pdfdoc.wrap(s, 10, room):
            p.text(ix, ty - 10, t, 10, False, GREY if s is not say[0] and s is not say[1] else 0)
            ty -= 13
        ty -= 6
    return left
