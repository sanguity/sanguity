"""The medication timeline (issue #50): each medication's records put side by side, as spans.

The records hold medications as events of two kinds. A "med" event is a line of a medication list or a prescription
(FHIR MedicationRequest/Statement, a C-CDA's medications, a portal's table, one typed in): its time is when it was
listed or started, and its detail may say how to take it (instructions), its status, when it ended (end), who
prescribed it (prescriber) and its RxNorm code (rxnorm). An "rx" event is a pharmacy fill from a claim. history()
groups both by medication and lays each one out as what the records say, in order:

  {"name": what it's shown as (the newest listing's title),
   "key": the grouping key (the drug's leading words, before any strength: "tacrolimus" for "Tacrolimus 1 mg
          capsule" and "TACROLIMUS 0.5MG CAP"; #1191: "vitamin b12" apart from "vitamin b6", a combination's
          ingredients each, "amlodipine-benazepril" apart from "amlodipine"; med_key()),
   "rxnorm": [the RxNorm codes its listings carry],
   "spans": [{"from": YYYY-MM-DD, "to": YYYY-MM-DD | null, "open": the records give no end, "stopped": a listing
              says it was stopped (a status like Stopped, Completed or Discontinued, or an end date),
              "dose": the instructions, "title": the listing's title (its strength), "status", "prescriber",
              "sources": [where it came from], "ids": [its event ids], "rxnorm"}],
   "changes": [{"t": YYYY-MM-DD, "from": the listing before, "to": the listing after (each its title and
                instructions), "id": the event that says so}],
   "fills": [{"t", "id", "title", "pharmacy", "supply": days' supply when the claim gives it,
              "quantity": the record's own text for how much was filled ("60 TAB"), or null,
              "void": "denied" or "replaced" for a pharmacy claim the insurer denied or replaced (kept, never the last
                      fill), else null}],
   "start": the first span's from (or the first fill's day), "stop": the day the span it's known by (lead()) ends, when none goes on}

How listings become spans, as plainly as the records allow:
  - listings of the same medication on the same day with the same instructions are one (two sources saying it once)
  - each listing runs from its day to its own end date, or else to the next listing's day; the last one, without
    an end date and not stopped, is open (the records don't say it ended: the page draws it to today)
  - a listing last on an earlier visit's list (common.LAST_LISTED) goes on to that day, or to a later one's, and isn't said to be
    stopped; it's never current and never ends another, whatever their days: the medication is known by one still listed,
    where there is one (unlisted())
  - a listing that is stopped but gives no end date ends where it starts: the records say it stopped, not when
  - consecutive listings with the same instructions and title are one span (a medication listed again unchanged)
  - where the instructions or the title (the strength) differ from the span before, that's a dose change
  - a listing the records give as active, that a later one of another strength (apart()) took over from, may be taken
    beside it (tacrolimus 1 mg and 0.5 mg) or not (a dose changed): the records don't say, so its span is "still" true,
    until its own end date where it gives one ("until"), or it's listed again, on a later day, in its own strength. (Where
    a later one with the same instructions word for word was stopped, the dose had changed: both ended. Not where that one was a
    course taken to its own end: Completed, with an end.) What's current
    (runs(), the page's medRuns) counts it, and what lists current medications (the summary, the emergency card, a share link) lists both
  - a medication is known by one listing, its name that one's title: the latest, or where that stops, the one current the
    longest, marked "lead" when it isn't the latest span; "twin" marks one current beside it in no strength of its own
    (_known())
  - listings of one strength that one source starts on one day, none of them stopped, each with its own instructions, may
    all be how it's taken (10 units every morning, 22 units at bedtime) or not (one changed, or said twice): the records
    don't say, so each is listed, as two strengths are. Their spans have the same number as "together", and none of
    them is a "twin" of another. Of two such lists, the newer is the one listed; a newer listing of another source's
    alone is listed with them, and one of the same source's takes their place

A rename (edits.py) groups a record as it's shown: under its new name's key it joins a medication of that name, or
leaves one it shared a key with. What hangs on a medication's key goes with it (#954, follow(), in the rename's own
transaction): its reminders (med_reminders.py), its doses (med_log.py), the person's changes to it (med_entries:
Stopped taking, Edit's, Hide; #1191, hidden or not), its supply settings (med_supply.py, refill 3; as the changes, one
the medication it joins has of its own is kept) and the side effects linked to it by name
(journal.py) go to the medication its newest record is in now (its newest listing, which names it, else its newest
fill), and undoing the rename puts back what it moved (back()). A source's rename is the same (#960): a listing or a
fill its source sends again under another name, updated in place (an upload's, preview.change; a pull's,
sync._update_in_place), takes what hangs on its medication with it in the import's own transaction, what it moved
kept with what the record was (sync_changes), so undoing the import puts each back (sync._unapply, history.undo). A
record the person renamed keeps their name, so it moves nothing.

Nothing here judges a dose, a gap or an overlap; the page shows the spans and the records behind each. Pharmacy
fills are matched to a medication by the same key and never stretch or start a span. Hidden events (edits.py) are
left out. records._assemble adds the result as "medications", only when the profile has medication records.
"""
import contextlib, copy, itertools, json, math, re
from datetime import datetime

from . import bidi, clock, config
from .importers.common import last_listed

MED_KINDS = ("med", "rx")
STOPPED = {"stopped", "completed", "discontinued", "inactive", "ended", "cancelled", "canceled", "aborted",
           "entered in error", "not taken", "held", "on hold", "suspended"}
ACTIVE = {"active", "current", "taking", "ongoing", "in progress"}
FINISHED = {"completed", "ended"}   # of STOPPED, those that say it was taken to its end
_FORM = (r"tab|tabs|tablet|tablets|cap|caps|capsule|capsules|oral|solution|injection|suspension|cream|ointment|patch|"
         r"inhaler|er|xr|sr|dr|hcl|hydrochloride|sodium|calcium|potassium|mg|mcg|ml")
_FORM_WORD = re.compile(rf"^(?:{_FORM}|meq|units?|iu|g)$")
# (#1191) where the name's strength or form begins: a bracket, a number (not one that's part of a name: B12, D3, Q10,
# Omega-3, 5-fluorouracil), or a form word
_CUT = re.compile(rf"[(\[]|(?<![a-z\d-])\d(?!\d*-[a-z])|(?<=[a-z]{{2}})\d|\b(?:{_FORM})\b", re.I)
# a later ingredient of a combination: after " / " or " + ", or a unit joined to it ("5 mg-benazepril 20 mg",
# "325 MG/oxycodone 5 MG"): only a word with its own strength after it, and not a unit's denominator ("0.09 MG/ACTUAT",
# "0.025 MG/HR", "50 mcg/dose", "100 mg/5 mL"), which is one medication's
_DENOM = r"actuat\w*|hr|hrs|hours?|h|doses?|day|kg|puffs?|sprays?|inh\w*|ml|l|g|gm|grams?"
_AND = re.compile(rf"\s[/+]\s|(?<![a-z])(?:mg|mcg|ml|meq|g|units?|iu|%)\s*[-/]\s*(?=(?!(?:{_DENOM})\b)[a-z][a-z\s-]*\d)", re.I)
# (a number's word starts at its first digit: tried at each digit of a long run, it read the run again each time)
_WORD = re.compile(r"(?<!\d)\d+-[a-z][a-z'-]*|[a-z][a-z'-]*\d*")
_OLD_STRENGTH = re.compile(rf"[\d(\[]|\b(?:{_FORM})\b", re.I)


def _day(t):
    t = str(t or "")
    return t[:10] if re.match(r"^\d{4}-\d{2}-\d{2}", t) else None


def _head(text):
    """The leading words of text before its strength or form, lower case, and where they end: ([word], index). A form
    word it starts with is one of them (Potassium chloride, Sodium bicarbonate, Oral rehydration salts)."""
    pos = 0
    while (m := _CUT.search(text, pos)) is not None:
        if m.group(0)[0].isalpha() and not _words(text[:m.start()]):
            pos = m.end()
            continue
        return _words(text[:m.start()]), m.start()
    return _words(text), len(text)


def _words(text):
    return [w if w[-1].isdigit() else w.rstrip("-'") for w in _WORD.findall(text.lower()) if w.strip("-'")]


def med_key(name):
    """The grouping key of a medication name: its leading words, lower case, before any strength or form (B12, D3 and
    the like kept: Vitamin B12 isn't Vitamin B6), and a combination's each ingredient, joined by "-" in order
    (amlodipine-benazepril for "Amlodipine 5 mg-benazepril 20 mg" and "Amlodipine-benazepril 5-20 mg": not
    Amlodipine's) (#1191)."""
    name = " ".join(str(name or "").split())
    parts = _parts(name)[0]
    if not parts:
        return name.lower()
    key = "-".join(sorted(parts)) if len(parts) > 1 else parts[0]
    return re.sub(r"\b([a-z])-(\d)", r"\1\2", key)


def _parts(name):
    """The names in a medication's name, one for each ingredient, in its order ([] with none before the strength), and
    where its strength or form begins."""
    first, cut = _head(name)
    parts = [" ".join(first)] if first else []
    for seg in _AND.split(name[cut:])[1:] if first else ():
        w = _head(seg)[0]
        if any(not _FORM_WORD.match(x) for x in w):
            parts.append(" ".join(w))
    return [p for x in parts for p in (x.split("-") if re.fullmatch(r"[a-z]{4,}-[a-z]{4,}", x) else [x])], cut


def bare_name(name):
    """A medication's name without its strength or form: "Changedol" of "Changedol 10 mg tablet"; a combination's
    ingredients as its grouping key joins them ("Amlodipine-benazepril")."""
    name = " ".join(str(name or "").split())
    words, key = name[:_head(name)[1]].strip(" ,;:-/+"), med_key(name)
    return (words if med_key(words) == key else key[:1].upper() + key[1:]) if words else "Medication"


def _old_key(name):
    """The grouping key before #1191, which cut at any digit and keyed a name starting with a form word by the whole
    of it: what saved marks were kept by then (rekey_old())."""
    name = " ".join(str(name or "").split())
    m = _OLD_STRENGTH.search(name)
    head = (name[:m.start()] if m else name).strip(" ,;:-/").lower()
    words = re.findall(r"[a-z][a-z'-]*", head)
    return " ".join(words) or " ".join(name.lower().split())


def hidden_test(data):
    """name -> whether it names a medication hidden by hand (#1093: data's "hiddenMeds"), by its grouping key or the
    name it was shown by: what's shared of a medication's name (the log, a journal entry's) leaves those out."""
    keys = {k for h in data.get("hiddenMeds") or [] if isinstance(h, dict)
            for k in (h.get("key"), med_key(h.get("name"))) if isinstance(k, str) and k}
    return lambda name: bool(keys) and isinstance(name, str) and bool(name.strip()) and med_key(name) in keys


def _text(v):
    return " ".join(str(v).split()) if isinstance(v, (str, int, float)) and str(v).strip() else ""


def _stopped(status):
    return status.lower() in STOPPED


# tried where a run of digits starts, not at each of its digits, and of at most 4 (#1186): int() refuses past 4,300
SUPPLY = re.compile(r"(?<!\d)(\d{1,4})-day supply")


def _supply(d, e):
    for k in ("daysSupply", "supply"):
        v = d.get(k)
        if isinstance(v, (int, float)) and not isinstance(v, bool) and 0 < v < math.inf:   # not 1e999, read as inf
            return v
        if isinstance(v, str) and (v := v.strip()).isascii() and v.isdigit() and len(v) <= 4:   # not "²", nor 5,000 digits
            return int(v)
    m = SUPPLY.search(str(e.get("sub") or ""))
    return int(m.group(1)) if m else None


# (refill 1) a pharmacy claim's status that says it wasn't paid: the CSV importer's words (claims_csv.py), which BCBS's
# and UHC's own status texts ("PROVIDER_DENIED", "DENIED - NOT COVERED") and the FHIR importer's "Denied" also match
VOID_STATUS = re.compile(r"denied|rejected|not covered", re.I)


def _void(d):
    """A fill's claim as void: "replaced" (a later claim replaced it), "denied" (its status says it wasn't paid), else
    None. Only a claim's detail: a dispense or a typed fill is never void, and a claim's "denied" reasons list is set
    on a paid claim too, so its status decides."""
    if d.get("type") != "claim":
        return None
    status = _text(d.get("status"))
    if d.get("replacedBy") or "replaced" in status.lower():
        return "replaced"
    return "denied" if VOID_STATUS.search(status) else None


# (#2138) a status that says in other words than STOPPED's that a medication is over, wherever it says so ("Active - on hold"); the words that only
# seem to ("until finished", "resumed after being paused"), left out before it's read; and one that says it's taken all the same
_OVER = re.compile(r"(?<!not )\b(?:expired|finished|ended|completed?|discontinued|stopped|inactive|cancell?ed|suspended|terminated|on hold|paused|ceased|withdrawn|revoked)\b"
                   r"|^(?:replaced|superseded|historical|removed|deleted|refused|declined|nullified)\b|^(?:discontinue|d/?c(?:'?d)?)$"
                   r"|^(?:past|former|previous|old|done)(?:ly)?\b(?! due)|\b(?:taking|active|current) ?[:=] ?no\b"
                   r"|\b(?:no longer|not|never)(?: currently| being)? (?:taking|taken|active|current|in use|using|used|needed|prescribed)\b", re.I)
_NOT_OVER = re.compile(r"\bnot yet \w+|\bnever (?:stopped|ended|paused)\b|\buntil (?:finished|completed?|stopped|ended)\b"
                       r"|(?<!not )(?<!never )\b(?:resumed|restarted)(?: \w+){0,3}? after [^,;.]*", re.I)
_TAKEN = re.compile(r"\bstill (?:being )?(?:taking|taken|active|current|in use|using|used)\b", re.I)
# (phone mode) the phone app's own words for both
_PHONE_OVER = re.compile(r"(?<!not )\b(?:expired|finished|ended|completed|discontinued|stopped|inactive|cancell?ed|suspended|on hold)\b|^(?:past|former|previous|old|done)(?:ly)?\b(?! due)"
                         r"|\b(?:no longer|not|never)(?: currently| being)? (?:taking|taken|active|current|in use|using|used|needed)\b", re.I)
_PHONE_TAKEN = re.compile(r"^(?:active|current|taking|ongoing)|\b(?:still|until|not yet|never (?:stopped|ended))\b", re.I)


def says_over(status):
    """Whether a listing's status says that it's over, in STOPPED's words or others ("Expired", "No longer taking"). Not
    one with no status, nor with words nobody knows. A phone reads them by its own."""
    if config.PHONE:
        return _stopped(status) or bool(_PHONE_OVER.search(status[:200])) and not _PHONE_TAKEN.search(status[:200])
    words = " ".join(status[:200].replace("-", " ").split())
    return _stopped(status) or _stopped(words) or bool(_OVER.search(_NOT_OVER.sub("", words))) and not _TAKEN.search(words)


def given_end(d, e):
    """The end a listing's record gives, as it's written (d: its details, e: its event), None with none. (#2138) A day of the year 1 is some portals'
    "none": another that's given counts before it, and with it alone there's an end only where the status says it's over."""
    given = [x for x in (d.get("end"), d.get("stop"), e.get("end")) if x]
    real = [x for x in given if not str(x).startswith("0001-")]
    return next(iter(real or (given if says_over(_text(d.get("status"))) else [])), None)


def _end_of(d, e):
    """given_end's day, None with none."""
    return _day(given_end(d, e))


def history(data, keyed=None, ends=()):
    """The profile's medications as spans, changes and fills (see above), sorted by name. data: the assembled records.
    ends: the ids of the records that give an end data leaves out (as_on())."""
    details, groups, keys = data.get("details") or {}, {}, {}   # keys: each title's, worked out once
    for e in data.get("events") or []:
        if not isinstance(e, dict) or e.get("k") not in MED_KINDS or e.get("hidden"):
            continue
        day, title = _day(e.get("t")), _text(e.get("title"))
        if not day or not title:
            continue
        d = details.get(str(e.get("id")))
        d = d if isinstance(d, dict) else {}
        if title not in keys:
            keys[title] = (keyed or med_key)(title)
        g = groups.setdefault(keys[title], {"listings": [], "fills": []})
        if e["k"] == "rx":
            g["fills"].append({"t": day, "id": e.get("id"), "title": title,
                               "pharmacy": _text(d.get("provider") or d.get("pharmacy")) or None, "supply": _supply(d, e),
                               "quantity": _text(d.get("quantity"))[:40] or None, "void": _void(d)})
            continue
        g["listings"].append({"t": day, "id": e.get("id"), "title": title, "dose": _text(d.get("instructions")),
                              "status": _text(d.get("status")), "end": _end_of(d, e),
                              "prescriber": _text(d.get("prescriber")) or None, "source": _text(d.get("src")) or None,
                              "rxnorm": _text(d.get("rxnorm")) or None, "import": e.get("imp")})
    for x in (x for g in groups.values() for x in g["listings"]):
        x["gives_end"] = bool(x["end"]) or str(x["id"]) in ends
    out = [_lay_out(key, g) for key, g in groups.items()]
    return sorted(out, key=lambda m: (m["name"].lower(), m["key"]))


def _said(span):
    """A span's listing as the records word it: its title, and its instructions when it has some."""
    return " · ".join(x for x in (span["title"], span["dose"]) if x)


# a number in a title, and the word after it ("0.5 mg", "5-mg", "100u", "2½ mg"), or the "/" before it ("mg/5 mL")
_DIGIT = r"[\d¼-¾⅐-⅞]"
_NUMBER = re.compile(rf"((?:/|\bper\b)\s*)?([.,]?{_DIGIT}+(?:[.,]{_DIGIT}+)*)(?:\s*-?\s*(\[iu\]|%|international\s+units?|[^\W\d_]+))?")
_PER_ONE = re.compile(r"\s*(?:/|per\b)\s*(ml|gm?)\b")
_JOINED = re.compile(r"\s*[/+&,–—-]\s*")
_UNITS = {w: (kind, times) for kind, times, words in (
    ("mg", 1, "mg mgs milligram milligrams"), ("mg", 0.001, "mcg mcgs µg μg ug microgram micrograms"), ("mg", 1000, "g gm gms gram grams"),
    ("unit", 1, "u unit units unt iu [iu] ui ie"), ("%", 1, "% percent"), ("meq", 1, "meq meqs"), ("mmol", 1, "mmol"),
    ("ml", 1, "ml mls milliliter milliliters cc"), ("h", 1, "h hr hrs hour hours")) for w in words.split()}
_STRENGTHS = {"mg", "unit", "%", "meq", "mmol", "", "?"}   # the kinds that are a strength ("ml", "h": a size or a time)
# how many there are of it, not how strong: beside a strength it isn't one
_COUNT = re.compile(rf"(?:{_FORM}|caplets?|ct|count|qty|days?|supply|doses?|packs?|pk|pkg|ea|each|refills?|(?:kwik|flex)?pens?|vials?|syringes?|"
                    r"bottles?|patches|actuat\w*|puffs?|sprays?)$")


def _number(text):
    """A number as a title writes it, or None where it can't be told which it is ("2½", "1.000", "12.5.3")."""
    if re.fullmatch(r"[1-9]\d{0,2}(?:,\d{3})+(?:\.\d+)?", text):
        text = text.replace(",", "")
    elif re.fullmatch(r"[1-9]\d{0,2}(?:\.\d{3})+", text):
        return None
    try:
        v = float(text.replace(",", "."))
    except ValueError:
        return None
    return v if v < math.inf else None


def _strengths(title):
    """The strengths a title gives, {kind: its numbers in order}: micrograms and grams as milligrams, RxNorm's UNT and IU
    as units, MG/G and MG/ML as the percentage too ("%"), what it's in ("/ml"), a pack's size ("ml"), numbers with no unit
    (""), and what can't be read, as it's written ("?"). A combination's are in the order of its ingredients' names. No
    number is left out but those of the medication's own name (Vitamin B12: its key has them) and, beside a strength, a
    count ("#60", "90 day supply")."""
    text = title.lower()
    names, cut = _parts(text)
    text = _WORD.sub(" ", text[:cut]) + text[cut:]
    out, counts, wait, last = {}, [], [], None   # wait: numbers before one with their unit ("5-20 mg")

    def add(kind, *values):
        out.setdefault(kind, []).extend(values)
    for m in _NUMBER.finditer(text):
        per, said, word = m.groups()
        before = text[max(m.start() - 2, 0):m.start()]
        if wait and not _JOINED.fullmatch(text, last.end(), m.start(2)):
            add("", *wait)
            wait = []
        kind, times = _UNITS.get(word) or (("unit", 1) if word and word.startswith("international") else (None, 1))
        v = _number(said)
        v = f"{said} {word}" if v is None else float(f"{v * times:.6g}")
        if not per and before[-1:].isalpha():   # part of a word that isn't in the name
            counts.append(v) if before.strip() == "x" else add("?", f"{before}{said} {word}")
        elif kind and per and last and last[3] and kind not in _STRENGTHS and not text[last.end():m.start()].strip():
            add("/" + kind, v)
            if out.get("mg") and kind == "ml" and not isinstance(v, str) and not isinstance(out["mg"][-1], str) and v:
                add("%", float(f"{out['mg'][-1] / v / 10:.6g}"))
        elif kind:
            add(kind, *(float(f"{n * times:.6g}") if not isinstance(n, str) else f"{n} {word}" for n in wait), v)
            wait = []
            if (one := _PER_ONE.match(text, m.end())):
                add("/" + one[1][:1].replace("m", "ml"), 1.0)
                if kind == "mg" and not isinstance(v, str):
                    add("%", float(f"{v / 10:.6g}"))
        elif not word:
            counts.append(v) if before.rstrip().endswith("#") else wait.append(v)
        elif _COUNT.match(word):
            add("", *wait, v) if wait else counts.append(v)
            wait = []
        else:
            add("?", *(f"{n} {word}" for n in [*wait, v]))
            wait = []
        last = m
    if wait:
        add("", *wait)
    if counts and not _STRENGTHS & out.keys():
        add("", *counts)
    order = sorted(range(len(names)), key=names.__getitem__)
    return {k: tuple(v[i] for i in order) if len(v) == len(names) > 1 else tuple(v) for k, v in out.items()}


def _alike(a, b):
    """Whether two titles' numbers of one kind are the same, one of them said twice or not ("50 mcg (0.05 mg)")."""
    return a == b or (tuple(dict.fromkeys(a)) == tuple(dict.fromkeys(b)) and len(a) != len(b) and min(len(a), len(b)) == len(set(a)))


def apart(a, b):
    """Whether two titles of one medication (their _strengths()) give different strengths. One that gives no number isn't
    another. Else they're the same only where they share a kind of strength and every kind both give is the same, numbers
    without a unit are ones the other gives, and what can't be read is in both: two listed as two is the smaller fault."""
    if not a or not b or a == b:
        return False
    if a.get("?") != b.get("?"):
        return True
    shared = a.keys() & b.keys()
    if any(not _alike(a[k], b[k]) for k in shared):
        return True
    for x, y in ((a, b), (b, a)):
        if "" in x and "" not in y:
            # (not the percentage worked out from "mg/mL", which the title doesn't say)
            return not any(_alike(x[""], v) for k, v in y.items() if k in _STRENGTHS and not (k == "%" and y.keys() & {"/ml", "/g"}))
    return not shared & _STRENGTHS


class _Near:
    """The strengths added that may be the same as another: those with some of its numbers, or none at all (with thousands
    of listings, comparing each with every other takes long)."""
    def __init__(self):
        self.by = {}

    def add(self, x):
        for v in {tuple(dict.fromkeys(v)) for v in x.values()} or {None}:
            self.by.setdefault(v, []).append(x)

    def __call__(self, x):
        return itertools.chain.from_iterable(self.by.values() if not x else (self.by.get(v, ()) for v in {None, *(tuple(dict.fromkeys(v)) for v in x.values())}))


_MANY = 40   # different strengths of one medication current at once: more is no real list, and comparing each with all, for each, takes hours


def one_each(spans):
    """Of spans, the first of each strength (apart()): the same prescription as two sources list it is one. One with no
    strength, or part of it, doesn't stand for two that differ. Of a title typed in, the records' own ("said") is read.
    Those listed together with one that stands ("together") stand too. Of more than _MANY strengths, each different one stands."""
    first = {}   # the first span of each strength in the same numbers: another adds nothing
    for s in spans:
        x = _strengths(s.get("said") or s["title"])
        first.setdefault(str(sorted(x.items())), (s, x))
    every, out, kept = _Near(), [], _Near()
    for _, x in first.values():
        every.add(x)
    for s, x in first.values():
        if len(first) > _MANY or not any(not apart(x, k) and (x.items() <= k.items() or not any(apart(x, o) and not apart(k, o) for o in every(k))) for k in kept(x)):
            out.append(s)
            kept.add(x)
    stand, groups = {id(s) for s in out}, {s["together"] for s in out if "together" in s}
    return [s for s in spans if id(s) in stand or s.get("together") in groups]


def runs(s, day):
    """Whether a span is current on day (YYYY-MM-DD), or will be: the records give it no end (or say it's active beside a
    later strength: "still"), or one after day ("until": an end given by the person, or by records that don't list it as
    stopped already)."""
    return bool(s.get("open") or (s["until"] > day if s.get("until") else s.get("still")))


def strength_current(m, title, day):
    """Whether title (a fill's) gives the strength of a listing of medication m that's current on day, and not one that
    has stopped: False too where that can't be told."""
    mine, now, gone = _strengths(title), [], []
    if not mine:
        return False
    for s in m.get("spans") or []:
        if runs(s, day) or (not s["stopped"] and s["to"] and s["to"] > day):   # (a dose change dated ahead)
            now += [_strengths(t) for t in {s["title"], s.get("said") or s["title"]}]
        elif s["stopped"]:
            gone.append(_strengths(s.get("said") or s["title"]))
    gone = {str(x): x for x in gone if not apart(mine, x)}   # (its own, each once: with thousands of listings, all with all takes long)
    return any(not apart(mine, x) for x in now) and all(any(y and not apart(x, y) for y in now) for x in gone.values())   # (stopped once, current again: current)


def current(m, day):
    """Whether medication m is current on day: any of its spans is (meds.js mrCurrent)."""
    return any(runs(s, day) for s in m.get("spans") or [] if isinstance(s, dict))


_NO_END = "9999-12-31"


def till(s):
    """The day a span is current until (_NO_END: the records give none), or "" for one that stopped or was replaced: what
    runs() goes by, whatever the day."""
    return s.get("until") or (_NO_END if s.get("open") or s.get("still") else "")


def unlisted(s):
    """Whether a span is one the records only stopped listing (common.LAST_LISTED): not current, and not said to be stopped."""
    return bool(last_listed(s.get("status"))) and not s.get("stopped") and not till(s)


def lead(spans):
    """The span a medication is known by, whose title is its name: the one marked "lead" (_known()), else its latest."""
    return next((s for s in spans if s.get("lead")), spans[-1])


def _longest(spans):
    """The latest of spans, or where that one stops or is no longer listed, the one current the longest (of those alike
    the lead(), else the latest), one no longer listed by the day it was, unless the same strength ended that day or
    later in a listing that says so (another source's)."""
    ends = {}   # each such strength's last day, once (with thousands of listings, reading each title for each takes long)
    for x in spans if any(unlisted(s) for s in spans) else ():
        if x["stopped"] or x.get("until"):
            mine = _strengths(x["title"])
            key, day = str(sorted(mine.items())), x.get("until") or x["to"] or ""
            ends[key] = (max(day, ends[key][0]) if key in ends else day, mine)

    def over(s):
        mine = _strengths(s["title"])
        return any((s["to"] or "") <= day and not apart(mine, x) for day, x in ends.values())
    spans = [s for s in spans if not (unlisted(s) and over(s))]
    return spans[-1] if not spans[-1]["stopped"] and not unlisted(spans[-1]) \
        else max(reversed(spans), key=lambda s: (till(s) or s["to" if unlisted(s) else "from"], bool(s.get("lead"))))


def beside(spans):
    """The other spans to list as current beside the lead() while they run (runs()): those of another strength, or listed
    together with one ("twin": the same strength in another source's words)."""
    known = lead(spans) if spans else None
    return [s for s in spans if s is not known and till(s) and not s.get("twin")]


# said wherever more than one strength of a medication is listed as current (www/js/medications.js MED_SEVERAL too)
SEVERAL = "The records list more than one strength and don't say whether one replaced another."

# and where the one listed as current is an earlier one than a strength since stopped ("later": the page's MED_LATER)
LATER = "The records list another strength, no longer taken, and don't say whether one replaced the other."


# and where they're of one strength, with other instructions ("together": the page's MED_DIRECTIONS), or both (MED_BOTH)
DIRECTIONS = "The records list more than one set of directions and don't say whether one replaced another."
BOTH = "The records list more than one strength and more than one set of directions, and don't say whether one replaced another."


def _which(s):
    """What a span is one of: those listed together, or itself."""
    return s.get("together") or f"span {id(s)}"


def unsure(m, listed, day):
    """What's said beside the spans of medication m listed as current on day: SEVERAL, DIRECTIONS, BOTH, LATER (once the
    other's end has come: one still to begin, or to end, is taken yet), or None. (www/js/meds.js medNote is the same.)"""
    strengths, later = len({_which(s) for s in listed}), bool(m.get("later") and m["ended"] <= day)
    if strengths < len(listed):
        return BOTH if strengths > 1 or later else DIRECTIONS
    return SEVERAL if strengths > 1 else LATER if listed and later else None


def newest_first(listed, spans):
    """The listings to say of a medication (some of its spans), the one with the newest record first, those of one day as given,
    but the ones listed together in the records' order. (www/js/medications.js medListed is the same.)"""
    first, at = {}, {id(s): i for i, s in enumerate(spans)}
    for i, s in enumerate(listed):
        first.setdefault(_which(s), i)
    return sorted(sorted(listed, key=lambda s: (first[_which(s)], at[id(s)])), key=listed_on, reverse=True)


def each_directions(spans, day):
    """The instructions of the listing a medication is known by, and those of each listed together with it that's current on day
    too, one by one."""
    known = lead(spans)
    also = [s for s in beside(spans) if known.get("together") and s.get("together") == known["together"] and runs(s, day) and runs(known, day)]
    return [s["dose"] for s in newest_first([known, *also], spans)] if also else [known.get("dose") or ""]


def directions(spans, day):
    """each_directions() in words, those after the first after "also listed": never one instruction made of two."""
    first, *also = each_directions(spans, day)
    return first + (f"; also listed: {'; '.join(also)}" if also else "")


def listed_on(s):
    """The day of the latest record a span is from."""
    return s.get("seen") or s["from"]


def _pool(spans, s):
    """The spans current beside s, after it: the one current the longest first, of those alike the latest."""
    return [s, *sorted((x for x in reversed(spans) if x is not s and till(x)), key=till, reverse=True)]


def _known(m, s, was=None):
    """Medication m known by its span s: marked, where it isn't the latest, and m's name is its title (was: the title of
    the span it was known by, which m's name is for: kept while that's the title still); the spans that are s's or
    another's strength in other words are marked "twin"; its stop is what its spans say."""
    spans = m["spans"]
    for x in spans:
        x.pop("lead", None)
        x.pop("twin", None)
    if s is not spans[-1]:
        s["lead"] = True
    if s["title"] != was:
        m["name"] = s["title"]
    pool = _pool(spans, s)
    if len(pool) > 1:
        ones = {id(x) for x in one_each(pool)}
        for x in pool:
            if id(x) not in ones:
                x["twin"] = True
    m["stop"] = _stop(spans)
    for k in ("ended", "ended_by", "later"):
        m.pop(k, None)
    m.update(_ended(spans))


def typed_strength(m):
    """The strength the person typed in for medication m (their own entry's, or a change's), where it's for the listing m
    is known by, else ""."""
    typed = str((m.get("own") or m.get("change") or {}).get("strength") or "").strip()
    spans = m.get("spans") or []
    return typed if typed and (not spans or lead(spans).get("title") == f"{m.get('name')} {typed}") else ""


def _over_on(s):
    """The day a stopped span ended. One the records have as stopped already, their end for it still to come: the day of
    the record that says so, unless that one is dated ahead too."""
    return listed_on(s) if not till(s) and listed_on(s) <= clock.today().isoformat() <= s["to"] else s["to"]


def _halt(s):
    """A span as one that ended by its own record, or will: with the end that gives ("to"), also where a later listing began
    before it ("over", _lay_out()). None for one with no end, or that a later listing replaced."""
    own = s.get("over") or {}
    end = till(s) or (s["to"] if s["stopped"] else own["end"] if own.get("stopped") and own["record"] == listed_on(s) else None)
    return {**s, "to": end, "stopped": True} if end and end != _NO_END else None


def _stop(spans):
    """The day a medication stopped, or stops, or None while one of its spans has no end: that of the span it's known by
    (lead()), the one current the longest, never the end another gives (one on hold). None too where that one is only no
    longer listed."""
    if not spans or any(till(s) == _NO_END for s in spans):
        return None
    known = lead(spans)
    return known.get("until") or (_over_on(known) if known["stopped"] else known["to"] if till(known) else None)


def _ended(spans):
    """{"ended": the day, "later": true where that one is another strength (LATER)} where the latest listing stopped while the medication is current by an earlier one ("still"), so
    that it has no stop then, or a later one; else {}. A schedule set before it ended that day, and stays so until someone
    turns it on (med_reminders.ends): the records don't say which of the two it was for. "ended_by": _stops()."""
    known = lead(spans) if spans else None
    after = [s for s in itertools.dropwhile(lambda s: s is not known, spans) if s is not known and not unlisted(s)]
    if not after or not after[-1]["stopped"]:
        return {}
    stop, day = _stop(spans), _over_on(after[-1])
    if stop is not None and stop <= day:
        return {}
    said = [_strengths(s.get("said") or s["title"]) for s in (known, after[-1])]
    return {"ended": day, "ended_by": _stops(after), **({"later": True} if apart(*said) else {})}


STOPS_MAX = 50   # the listings that stopped that a schedule is checked against: the latest


def _stops(spans):
    """Those of spans (the listings after the one a medication is known by) that stopped, or have their end planned, the
    latest first: what med_reminders.stopped_on() goes by. Each {"record": the day of its record, "strength": strength_said(),
    "day": the day a schedule ends with it: its own, or a later listing's that was taken for longer; "end": the end it was
    given, where it's one planned (or its record says Completed, and that end), not one its record says it stopped before;
    "dated": true where the day it ended is given, not only that it had, or an end still to come}.
    One with a later listing of the same strength is left out: that one says how it is now."""
    out, seen, day = [], set(), ""
    for s in reversed(spans):
        x, strength = _halt(s), strength_said(s)
        if till(s) == _NO_END or len(out) == STOPS_MAX:
            break
        if x:
            day = max(day, _over_on(x))
            if strength not in seen:
                planned = till(s) or (x["to"] > listed_on(s) and s["status"].lower() in FINISHED)
                out.append({"day": day, "record": listed_on(s), "strength": strength, **({"end": x["to"]} if planned else {}),
                            **({"dated": True} if _over_on(x) == x["to"] and (x["to"] > listed_on(s) or s.get("one_day")) else {})})
        seen.add(strength)
    return out


STRENGTH_MAX, TAKEN_MAX = 60, 20   # (a strength's characters, the listings taken) that a schedule line keeps


def strength_said(s):
    """The strength a span's record gives, in one way of writing it ("10mg", "" with none), without the characters that
    don't print (a title may have one unseen), which an export refuses."""
    said = " ".join(",".join(v if isinstance(v, str) else f"{v:g}" for v in vs) + k for k, vs in sorted(_strengths(s.get("said") or s["title"]).items()))
    return "".join(c for c in said if c.isprintable())[:STRENGTH_MAX]


def as_known(m, day):
    """What the records say of medication m on day, for a schedule line to keep (med_reminders.turned_on), or None with no
    listing: {"latest": the day of the latest record, "taken": the strengths taken then, the latest first, [{"strength":
    strength_said(), "stopped": the day of its latest record that said it had stopped, before it was listed again, or None,
    "end": the end planned, or None}]}."""
    spans = [(s, strength_said(s)) for s in m.get("spans") or [] if not unlisted(s)]
    if not spans:
        return None
    gone, taken = {}, []
    for s, x in spans:
        if not runs(s, day) and _halt(s):
            gone[x] = max(gone.get(x, ""), listed_on(s))
        if (own := s.get("over")) and (own["stopped"] or own["end"] <= day):
            gone[x] = max(gone.get(x, ""), own["record"])
    for s, x in reversed(spans):
        t = {"strength": x, "stopped": gone.get(x), "end": s.get("until")}
        if len(taken) < TAKEN_MAX and runs(s, day) and t not in taken:
            taken.append(t)
    return {"latest": max(listed_on(s) for s, _ in spans), "taken": taken}


def stopped_since(m, title, since, day):
    """Whether the strength title (a fill's) gives stopped on or after since, as medication m's records have it on day: True,
    False (or it can't be told which strength it is), or None where they say it stopped and not when: by a record with
    none before it, dated when it was prescribed or first listed, or with an end still to come."""
    mine = _strengths(title)
    of = [s for s in m.get("spans") or [] if mine and not unlisted(s) and not apart(mine, _strengths(s.get("said") or s["title"]))]
    x = _halt(of[-1]) if of and not runs(of[-1], day) else None
    if not x:
        return False
    if x["to"] > listed_on(x):
        return False if x["to"] < since else True if x["to"] <= day else None
    return None if all(s["from"] == listed_on(s) == x["from"] for s in of) else False


def _end(s, day, reason="", given=True):
    """Span s stopped by the person, on day (given), or on no day they gave: current until then only if it was."""
    given = given and bool(till(s))
    s.pop("still", None)
    s.pop("until", None)
    s.update(to=max(day, s["from"]), open=False, stopped=True, status="Stopped", **({"reason": reason} if reason else {}))
    if given:
        s["until"] = s["to"]


def _from(x):
    """[(a listing's source, its import)], what makes two listings one source's ([]: neither is known)."""
    return [(x["source"], x["import"])] if x["source"] or x["import"] is not None else []


def _together(listings):
    """Marks the listings (_lay_out()'s, each day's same words one already) that may be how one medicine is taken: of one import
    of one source, on one day, of one strength, none stopped, with different instructions (of two in the same words, the
    one that runs the longest). Each gets the same number; one in two imports' lists is with the newer's, the one with the
    latest listing."""
    groups, near, place = {}, {}, {}
    for i, x in enumerate(listings):
        place[id(x)] = i
        if not x["dose"] or _stopped(x["status"]) or last_listed(x["status"]):
            continue
        mine = _strengths(x["title"])
        for source in x["from"]:
            at = (x["t"], source, bool(mine))   # (one that gives no strength isn't put with one that does)
            known = near.setdefault(at, _Near())
            first = next((y for y in known(mine) if not apart(mine, y)), None)
            if first is None:
                known.add(first := mine)
            groups.setdefault((at, id(first)), []).append(x)
    for n, group in enumerate(sorted(groups.values(), key=lambda g: place[id(g[-1])], reverse=True), 1):
        each = {}
        for x in sorted((x for x in group if "together" not in x), key=lambda x: x["end"] or _NO_END):
            each[x["dose"].lower()] = x
        if len(each) > 1:
            for x in each.values():
                x["together"] = n


def _by_number(eid):
    """A record's place among those of one day: by its number (100 is after 99), before one with none."""
    return (0, eid, "") if isinstance(eid, int) else (1, 0, str(eid))


def _lay_out(key, g):
    listings = sorted(g["listings"], key=lambda x: (x["t"], not last_listed(x["status"]), _by_number(x["id"])))
    merged, alike = [], {}   # the same day, title and instructions from two sources: one listing
    for x in listings:
        if x["end"] and x["end"] > (last_listed(x["status"]) or _NO_END):
            x = {**x, "end": None}   # (its list since then hasn't got it, so an end after that isn't given any more)
        same = alike.get(what := (x["t"], x["dose"].lower(), x["title"].lower()))
        if same is None:
            merged.append(alike.setdefault(what, {**x, "ids": [x["id"]], "sources": [x["source"]] if x["source"] else [], "from": _from(x)}))
            continue
        same["from"] += _from(x)
        same["ids"].append(x["id"])
        if x["source"] and x["source"] not in same["sources"]:
            same["sources"].append(x["source"])
        for k in ("end", "prescriber", "rxnorm", "gives_end"):
            same[k] = same[k] or x[k]
        if last_listed(same["status"]):   # (one source's list without it never ends what another's says; of two, the later day)
            same["status"] = max(same["status"], x["status"], key=lambda t: (last_listed(t) or "~")[:10])
        elif x["status"] and not last_listed(x["status"]) and (not same["status"] or _stopped(x["status"])):
            same["status"] = x["status"]
    _together(merged)

    # the listings one of a later day took over from: of the same strength, or stopped, with the same instructions word for word
    over, later, wait, halted, read = set(), _Near(), [], set(), {}   # read: each title's strengths, once
    for i in range(len(merged) - 1, -1, -1):
        x = merged[i]
        mine = read[x["title"]] if x["title"] in read else read.setdefault(x["title"], _strengths(x["title"]))
        while wait and wait[0][0] > x["t"]:
            _, theirs, m = wait.pop(0)
            if last_listed(m["status"]):   # (no longer listed: it took over from none)
                continue
            later.add(theirs)
            if m["dose"] and _stopped(m["status"]) and not (m["gives_end"] and m["status"].lower() in FINISHED):   # (a course taken to its end replaced none)
                halted.add(m["dose"].lower())
        if x["dose"].lower() in halted or any(not apart(mine, y) for y in later(mine)):
            over.add(i)
        wait.append((x["t"], mine, x))

    spans, changes = [], []
    for i, x in enumerate(merged):
        gone = last_listed(x["status"])
        nxt = next((m["t"] for m in merged[i + 1:] if m["t"] > x["t"] and (gone or not last_listed(m["status"]))), None)
        end = x["end"]
        stopped = bool(end) or _stopped(x["status"])
        to = end if end else x["t"] if stopped else max(nxt or gone, gone) if gone and i not in over else nxt
        if to and not (gone and not stopped) and nxt and to > nxt:
            to, stopped = nxt, False   # a later listing takes over from its day
        to = max(to, x["t"]) if to else None
        span = {"from": x["t"], "to": to, "open": to is None, "stopped": stopped,
                "dose": x["dose"], "title": x["title"], "status": x["status"], "prescriber": x["prescriber"],
                "sources": x["sources"], "ids": x["ids"], "rxnorm": x["rxnorm"], **({"together": x["together"]} if "together" in x else {})}
        if not stopped and to and (not x["status"] or x["status"].lower() in ACTIVE) and not (x["end"] and x["end"] <= to) \
                and i not in over:
            span.update(still=True, **({"until": x["end"]} if x["end"] else {}))
        if stopped and x["end"] and not _stopped(x["status"]):
            span["until"] = to
        if x["end"] and x["end"] > to and "until" not in span:   # a later listing began before its end: what it says of itself (_halt, as_known)
            span["over"] = {"record": x["t"], "end": x["end"], "stopped": _stopped(x["status"])}
        if stopped and x["end"] == x["t"]:
            span["one_day"] = True   # (its record gives that day as its end; one with none ends where it starts too)
        prev = spans[-1] if spans else None
        if prev and gone and not last_listed(prev["status"]) and not prev["stopped"] and prev["dose"].lower() == span["dose"].lower() \
                and prev["title"].lower() == span["title"].lower() and (prev["to"] is None or prev["to"] >= span["from"]):
            prev["ids"] += span["ids"]   # the same words, still listed by another source: that one stands
            prev["sources"] += [s for s in span["sources"] if s not in prev["sources"]]
            continue
        if prev and prev["dose"].lower() == span["dose"].lower() and prev["title"].lower() == span["title"].lower() \
                and prev["to"] is not None and prev["to"] >= span["from"] and not prev["stopped"]:
            prev.pop("together", None)
            prev.update({"from": min(prev["from"], span["from"]), "to": span["to"], "open": span["open"], "stopped": span["stopped"], "status": span["status"] or prev["status"],
                         "prescriber": prev["prescriber"] or span["prescriber"], "rxnorm": prev["rxnorm"] or span["rxnorm"],
                         "ids": prev["ids"] + span["ids"],
                         "sources": prev["sources"] + [s for s in span["sources"] if s not in prev["sources"]],
                         **{k: span[k] for k in ("still", "until", "over", "together", "one_day") if k in span}, "seen": span["from"]})
            continue
        if prev and (prev["dose"].lower() != span["dose"].lower() or prev["title"].lower() != span["title"].lower()) \
                and prev["to"] is not None and prev["to"] >= span["from"] and not prev["stopped"] \
                and not (last_listed(prev["status"]) and prev["from"] >= span["from"]):
            changes.append({"t": span["from"], "from": _said(prev), "to": _said(span), "id": span["ids"][0]})
        spans.append(span)

    fills = sorted(g["fills"], key=lambda f: (f["t"], _by_number(f["id"])))
    starts = [s["from"] for s in spans] + [f["t"] for f in fills]
    m = {"name": fills[-1]["title"] if fills else key, "key": key, "rxnorm": sorted({s["rxnorm"] for s in spans if s["rxnorm"]}),
         "spans": spans, "changes": changes, "fills": fills, "start": min(starts) if starts else None, "stop": None}
    if spans:
        s = _longest(spans)
        pool = _pool(spans, s)
        for x in one_each(pool) if len(pool) <= _MANY else ():   # (each strength's: another source's words, that day, are listed with those it lists together, not for them)
            if till(x) and x["dose"] and x["sources"] and "together" not in x:
                mine = _strengths(x["title"])
                before = next((y for y in reversed(spans) if y is not x and y["sources"] and not set(y["sources"]) & set(x["sources"]) and till(y)
                               and listed_on(y) == listed_on(x) and bool(_strengths(y["title"])) == bool(mine) and not apart(_strengths(y["title"]), mine)), {})
                if "together" in before:
                    x["together"] = before["together"]
        _known(m, s)
    return m


# ---------------------------------------------------------------- what follows a medication through a rename (#954)

def of_records(db, pid, hidden=True):
    """The profile's medications as its records have them now (records.served: corrections applied), those hidden by
    hand among them (#1191: what hangs on one follows it through a rename too), unless hidden is False (DATA's). Inside
    a transaction they're put together afresh (records.assemble), never kept: served() keeps what it puts together by
    the records' revision, and a transaction rolled back gives that revision to the next change, which would be
    served what was rolled back. On a phone without what only hangs on them, a damaged one of which stops no rename (_kept)."""
    from . import records
    if db.in_transaction:
        data = records.assemble(db, pid, marks=not config.PHONE) or {}
    else:
        body = records.served(db, pid)
        data = json.loads(body) if body else {}
    if not hidden or not data.get("hiddenMeds"):
        return data.get("medications") or []
    return with_entries(history(data), [{**r, "hidden": False} for r in listing(db, pid)])[0]


def renames(pairs):
    """(#960) Whether records a source sends again rename a medication: any (its body here, its body as it'll be) of a
    listing or a fill whose title's key (med_key) changes, so follow() has something to do."""
    return any(isinstance(a, dict) and isinstance(b, dict) and (a.get("k") in MED_KINDS or b.get("k") in MED_KINDS)
               and med_key(a.get("title")) != med_key(b.get("title")) for a, b in pairs)


def raw(db, pid):
    """What whole() reads of the records: the medications', as they came in, and those of another kind that a correction joins with a record, as one of a
    medication's can be."""
    from . import edits, encounters, records
    data = records.assemble(db, pid, raw=True, marks=not config.PHONE) or {}
    encounters.tidy(data.get("events") or [], data.get("details") or {})
    pairs = {x for r in db.execute("SELECT target, other FROM edits WHERE profile_id=? AND action='merge'", (pid,)) for x in r}
    events = [e for e in data.get("events") or [] if e.get("k") in MED_KINDS
              or pairs and e.get("k") not in edits.LAB_KINDS and pairs & {edits.target_hash(k) for k in edits.keys_of(e)}]
    return {"events": events, "details": {k: d for e in events if (d := (data.get("details") or {}).get(k := str(e["id"]))) is not None}}


_ahead = {}   # {id(connection): (the profile, its records_rev as asked before the write lock else None, the connection's count of changes, whole()'s)}


@contextlib.contextmanager
def ahead(db, pid):
    """(phone mode) Inside, what whole() says of the profile is kept for this connection until it writes something. The first is asked for here,
    so that a transaction begun inside asks only again where the records changed before it: with many, that's what takes long."""
    from . import records
    try:
        with records._snapshot(db):
            _ahead[id(db)] = pid, records.rev(db, pid), db.total_changes, _whole(db, pid)
    except Exception as e:   # weakened: only what a damaged value raises on a phone: it's asked again, and answered for, where it's needed
        from . import phone_damage
        if not isinstance(e, phone_damage.VALUES):
            raise
    try:
        yield
    finally:
        _ahead.pop(id(db), None)


def _asked(db, pid):
    """What ahead() keeps of the profile, or None once it may be another."""
    from . import records
    of, rev, changes, got = _ahead.get(id(db)) or (None, None, None, None)
    if of != pid or changes != db.total_changes or rev is not None and not records.only_dosed(db, pid, rev):
        return None
    return copy.deepcopy(got)


def whole(db, pid, but=(), given=None, lost=None):
    """(of_records' medications and those whose every record a correction hides, as what hangs on one is there again as it's
    shown again; the corrections, but for those, as edits.apply lists them; {record's id: the correction that hides it}). A
    medication with a hidden record says which of them are shown ("shown", oldest first) and which not ("away"), and its
    "stop", "ended", "ended_by", "later" and "held" are as the first have them; one that others are joined into says which ("within");
    one that isn't shown says what hides it ("hidden": "records", its records' corrections, or "entry", the person's change of it). but: corrections, by id, to leave
    out; given: kept()'s, where it's at hand; lost: a set that the records in doubt go in (phone_undo.in_doubt), where not all can be
    read. On a phone without what only hangs on them, as of_records, and of the records that can
    be read where not all can be: a damaged one is no reason to leave what the person has set on a medication behind."""
    if lost is not None:
        from . import phone_undo
    alone = not but and not given and not lost   # (what ahead() keeps was all read: with nothing in doubt)
    if alone and (got := _asked(db, pid)):
        return got
    try:
        if lost is not None and given:
            lost |= phone_undo.in_doubt(given[3], but)
        got = _whole(db, pid, but, given)
        if alone and id(db) in _ahead and db.in_transaction:
            _ahead[id(db)] = pid, None, db.total_changes, copy.deepcopy(got)
        return got
    except Exception as e:   # weakened: only what a damaged value raises on a phone is asked again, and all else is raised
        from . import phone_damage
        if not config.PHONE or not isinstance(e, phone_damage.VALUES):
            raise
    with phone_damage.readable(db, pid) as (rest, _):
        if lost is not None:
            lost |= phone_undo.in_doubt(phone_undo.unsure(db, rest, pid), but)
        return _whole(rest, pid, but)


def kept(db, pid):
    """What whole() reads: (raw()'s, the corrections' rows, the listing, phone_undo.unsure()'s: none, where all can be read)."""
    from . import edits
    return raw(db, pid), edits._rows(db, pid), listing(db, pid), {}


def _last(into, i):
    """The record that one joined with another is in (into: {a record: the one it's joined into})."""
    while i in into:
        i = into[i]
    return i


def _whole(db, pid, but=(), given=None):
    from . import edits, records
    came, rows, entries = given[:3] if given else (raw(db, pid) if but else None, edits._rows(db, pid), listing(db, pid))
    rows = [r for r in rows if r["id"] not in but]
    data = edits.apply(db, pid, copy.deepcopy(came), rows) if came else records.assemble(db, pid, marks=not config.PHONE) or {}
    fixes = data.get("edits") or []
    hides = {i: x["id"] for x in fixes if x["action"] == "hide" for i in x["ids"]}
    into = {x["other_id"]: x["ids"][0] for x in fixes if x["action"] == "merge" and x["found"]}
    listed = [{**r, "hidden": False} for r in entries]
    seen = {m["key"]: m for m in with_entries(history(data), listed)[0]} if hides else {}   # (as the records shown say)
    if hides:
        apart = {x["id"] for x in data["edits"] if x["action"] == "merge" and not x["found"]}   # (two aren't joined while one of them is hidden)
        data = edits.apply(db, pid, copy.deepcopy(came) if came else raw(db, pid), [r for r in rows if r["action"] != "hide" and r["id"] not in apart])
    meds, entry = with_entries(history(data), listed)[0], {r["key"] for r in entries if r.get("hidden")}
    for m in meds:
        ids = ids_of(m)
        shown = [i for i in ids if i not in hides]
        if ids and not shown:
            m["hidden"] = "records"
        elif m["key"] in entry:
            m["hidden"] = "entry"
        if len(shown) < len(ids):
            m["shown"], m["away"] = shown, [i for i in ids if i in hides]
            if now := seen.get(m["key"]):   # (whether it's taken, and what ends its schedule: med_reminders.ends)
                for k in ("stop", "ended", "ended_by", "later", "held"):
                    m.pop(k, None)
                    m.update({k: now[k]} if k in now else {})
        if within := [i for i in into if _last(into, i) in ids]:
            m["within"] = within
    return meds, data.get("edits") or [], hides


def ids_of(m):
    """A medication's records, oldest first, its listings after every fill: _newest's order."""
    return [f["id"] for f in m.get("fills") or []] + [i for sp in m.get("spans") or [] for i in sp.get("ids") or []]


def _newest(m):
    """The record that names medication m: its newest listing, else its newest fill; of those shown, where whole() says."""
    if m.get("shown"):
        return m["shown"][-1]
    if m.get("spans") and m["spans"][-1].get("ids"):
        return m["spans"][-1]["ids"][-1]
    return m["fills"][-1]["id"] if m.get("fills") else None


def follow(db, pid, before, gone_only=False, after=None, leave=None):
    """(#954) After a rename (or its undoing, gone_only: only medications no longer there), what hung on each
    medication of before (of_records() then) whose newest record is now in another goes with it to that one: its
    reminders, doses, the person's changes to it (#1191, med_entries) and its supply settings (refill 3, med_supply) by
    key, and the side effects linked to it (by name, given the other's name). Call inside the transaction that changed
    the records. after: the medications now, where before is whole()'s: what hangs on a hidden one doesn't go to one that's
    shown, where it would remind. leave: {table: ids} of those to leave where they are. -> what it moved, for back():
    {"reminders" | "doses" | "entries" | "supply": [[id, from key, to key]], "journal": [[id, from name, to name]]}"""
    after = of_records(db, pid) if after is None else after
    where, now = {}, {m["key"] for m in after}
    for m in after:
        for i in [i for sp in m.get("spans") or [] for i in sp.get("ids") or []] + [f["id"] for f in m.get("fills") or []]:
            where[i] = m
    to = {}
    for m in before:
        if gone_only and m["key"] in now:
            continue
        there = where.get(_newest(m))
        if there is not None and there["key"] != m["key"] and not (m.get("hidden") == "records" != there.get("hidden")):
            to[m["key"]] = there
    return _move(db, pid, to, leave=leave) if to else {}


def _kept(rows, field="med"):
    """[(row, its body)] of rows that hang on a medication by field. On a phone one that can't be read, or that isn't one, is
    passed over and stays as it is: it's no reason to refuse a rename (med_reminders.listing)."""
    from . import crypto, med_reminders
    out = []
    for r in rows:
        try:
            b = _body(r["body"]) if field == "key" else json.loads(crypto.dec(r["body"]))   # (med_entries: in order)
            if config.PHONE and not isinstance(b.get(field), (str, type(None))):
                raise ValueError("no medication's key")
        except med_reminders.UNREAD:
            if not config.PHONE:
                raise
            continue
        out.append((r, b))
    return out


def _plan(rows, field, targets):
    """(#1942) Plan simultaneous key moves keeping at most one row per key: rows [(r, b)], field "key" or "med",
    targets {row id: new key} for rows eligible to move. A row whose destination is taken (by a non-moving row, an
    earlier mover, or a blocked mover) stays put and keeps its own key in taken until nothing else is blocked."""
    taken = {b.get(field) for r, b in rows if r["id"] not in targets}
    moving = [(r, b) for r, b in rows if r["id"] in targets]
    while True:
        placed, kept, blocked = set(taken), [], False
        for r, b in moving:
            k, dst = b.get(field), targets[r["id"]]
            if dst in placed:
                taken.add(k)
                blocked = True
            else:
                placed.add(dst)
                kept.append((r, b))
        if not blocked:
            return [(r, b, b.get(field), targets[r["id"]]) for r, b in kept]
        moving = kept


def _move(db, pid, to, names=True, leave=None):
    """What hangs on each key of to goes to to[key]["key"]; names: the side effects linked by name too; leave: follow's."""
    from . import journal, med_log, med_reminders, med_supply, records
    out = {"reminders": [], "doses": [], "journal": []}
    stay = {t: set(ids) for t, ids in (leave or {}).items()}.get
    for table, field, enc in (("med_reminders", "reminders", med_reminders._enc), ("med_doses", "doses", med_log._enc)):
        for r, b in _kept(db.execute(f"SELECT id, body FROM {table} WHERE profile_id=?", (pid,)).fetchall()):
            if b.get("med") in to and r["id"] not in stay(table, ()):
                out[field].append([r["id"], b["med"], to[b["med"]]["key"]])
                db.execute(f"UPDATE {table} SET body=? WHERE id=?", (enc({**b, "med": to[b["med"]]["key"]}), r["id"]))
    for r, b in _kept(db.execute("SELECT id, body FROM journal WHERE profile_id=?", (pid,)).fetchall()) if names else ():
        k = med_key(b["med"]) if b.get("med") else None
        if k in to and b["med"] != to[k]["name"] and r["id"] not in stay("journal", ()):
            out["journal"].append([r["id"], b["med"], to[k]["name"]])
            db.execute("UPDATE journal SET body=? WHERE id=?", (journal._enc({**b, "med": to[k]["name"]}), r["id"]))
    # (#1191, #1942) the person's changes to it (Stopped taking, Started again, Edit's, Hide): with it, unless the one
    # it goes to has changes of its own (or its mover is blocked), which are kept
    rows = [(r, b) for r, b in _rows(db, pid, _kept) if not b.get("own")]
    out["entries"] = []
    want = {r["id"]: to[b["key"]]["key"] for r, b in rows if b.get("key") in to and to[b["key"]]["key"] != b["key"]
            and r["id"] not in stay("med_entries", ())}
    for r, b, k, dst in _plan(rows, "key", want):
        out["entries"].append([r["id"], k, dst])
        db.execute("UPDATE med_entries SET body=? WHERE id=?", (_enc({**b, "key": dst}), r["id"]))
    # (refill 3, #1667, #1942) its supply settings (med_supply.py), as the person's changes: with it, unless the one it
    # goes to has its own (or its mover is blocked), which are kept
    sup = med_supply._rows(db, pid, _kept)
    out["supply"] = []
    want = {r["id"]: to[b["med"]]["key"] for r, b in sup if b.get("med") in to and to[b["med"]]["key"] != b["med"]
            and r["id"] not in stay("med_supply", ())}
    for r, b, k, dst in _plan(sup, "med", want):
        out["supply"].append([r["id"], k, dst])
        db.execute("UPDATE med_supply SET body=? WHERE id=?", (med_supply._enc({**b, "med": dst}), r["id"]))
    out = {k: v for k, v in out.items() if v}
    if out:
        records._bump(db, pid)
    return out


OLD_KEYS = "med_keys_1191"   # meta: "done" once rekey_old has run (absent: an install from before #1191, or a new one)


def rekeyed(data):
    """(#1191) {a key from before #1191 (_old_key): the key of the medication its newest record is in now}, for the
    keys no medication of data (records) has now: what a mark saved by one is kept by now."""
    new = history(data)
    keys, where = {m["key"] for m in new}, {}
    for m in new:
        for i in [i for sp in m["spans"] for i in sp["ids"]] + [f["id"] for f in m["fills"]]:
            where[i] = m["key"]
    return {m["key"]: where[_newest(m)] for m in history(data, _old_key)
            if m["key"] not in keys and where.get(_newest(m)) not in (None, m["key"])}


def rekey_old(db):
    """(#1191) Once, at start-up: what's kept by a medication's key from before #1191 (reminders, doses, the person's
    changes), keyed as the medication is now (rekeyed(): Vitamin B12 and B6 were one key then). The side effects are
    linked by name, so they need nothing. Profile by profile; one that fails is left as it is, named in the install
    log, and the mark kept for the next start. -> how many profiles changed"""
    from . import db as dbm, records, repairs
    if dbm.meta_get(db, OLD_KEYS) == "done":
        repairs.tried(db, "medications.rekey")
        return 0
    n, left = 0, []
    pids = {r[0] for t in ("med_reminders", "med_doses", "med_entries") for r in db.execute(f"SELECT DISTINCT profile_id FROM {t}")}
    for pid in sorted(pids):
        try:
            with dbm.transaction(db):
                to = rekeyed(records.assemble(db, pid) or {})
                if to and _move(db, pid, {k: {"key": v} for k, v in to.items()}, names=False):
                    n += 1
        except Exception as x:   # noqa: BLE001 - one profile's failure leaves the others keyed
            left.append(f"profile {pid}")
            print(f"Couldn't key profile {pid}'s medication marks as medications are grouped now ({type(x).__name__}); "
                  "tried again at the next start.", flush=True)
    if not left:
        dbm.meta_set(db, OLD_KEYS, "done")
    repairs.tried(db, "medications.rekey", left)
    return n


def repair_state(db):
    """rekey_old's (repairs.py)."""
    from . import db as dbm, repairs
    return repairs.state(db, {"medications.rekey": lambda: dbm.meta_get(db, OLD_KEYS) != "done"})


def sound(rec):
    """Of what a correction keeps of what it took along (follow()'s, and the lines it stopped, phone_undo.corrected) all that has its form: a
    phone may hold one that a file brought, with anything there."""
    return {k: xs for k, v in (rec.items() if isinstance(rec, dict) else ()) if isinstance(v, list)
            and (xs := [x for x in v if isinstance(x, list) and len(x) == 3 and type(x[0]) is int and isinstance(x[2], str)
                        and isinstance(x[1], list if k == "paused" else str)])}


def merged(a, b):
    """Two of follow()'s records as one: each item's first "from" and last "to" (a rename of a rename)."""
    out = {}
    for rec in (sound(a), sound(b)) if config.PHONE else (a or {}, b or {}):
        for field, items in rec.items():
            have = {x[0]: x for x in out.setdefault(field, [])}
            for i, frm, t in items:
                if i in have:
                    have[i][2] = t
                else:
                    have[i] = [i, frm, t]
                    out[field].append(have[i])
    return out


def back(db, pid, moved):
    """(#954) Undoing a rename: what follow() moved goes back, each where it was, if it's still where it went."""
    from . import journal, med_log, med_reminders, med_supply, records
    n = 0
    for table, field, enc in (("med_reminders", "reminders", med_reminders._enc), ("med_doses", "doses", med_log._enc),
                              ("journal", "journal", journal._enc)):
        for i, frm, t in (moved or {}).get(field) or []:
            _, b = next(iter(_kept(db.execute(f"SELECT body FROM {table} WHERE id=? AND profile_id=?", (i, pid)).fetchall())), (None, None))
            if b and b.get("med") == t:
                db.execute(f"UPDATE {table} SET body=? WHERE id=?", (enc({**b, "med": frm}), i))
                n += 1
    rows = _rows(db, pid, _kept)
    by_id, want = {r["id"]: b for r, b in rows}, {}
    for i, frm, t in (moved or {}).get("entries") or []:   # (#1191, #1942) unless another change has its key now
        b = by_id.get(i)
        if i not in want and b and not b.get("own") and b.get("key") == t and frm != t:
            want[i] = frm
    for r, b, _, frm in _plan(rows, "key", want):
        db.execute("UPDATE med_entries SET body=? WHERE id=?", (_enc({**b, "key": frm}), r["id"]))
        n += 1
    sup = med_supply._rows(db, pid, _kept)
    by_id, want = {r["id"]: b for r, b in sup}, {}
    for i, frm, t in (moved or {}).get("supply") or []:   # (refill 3, #1942) unless another row has its key now
        b = by_id.get(i)
        if i not in want and b and b.get("med") == t and frm != t:
            want[i] = frm
    for r, b, _, frm in _plan(sup, "med", want):
        db.execute("UPDATE med_supply SET body=? WHERE id=?", (med_supply._enc({**b, "med": frm}), r["id"]))
        n += 1
    if n:
        records._bump(db, pid)
    return n


# ---------------------------------------------------------------- your own medications, and your changes (#1091)
# A profile's own medications and its changes to ones from the records (schema version 46, med_entries; the API in
# routes_meds.py). Each row's body is encrypted: {key, own, name, strength, dose, route, start, stop, status,
# prescriber, note, reason, hidden, again}.
#   an own entry  a medication of the person's own, every field theirs (a name and a start at least). Its key is "own:"
#                 and a random word, kept for good: what hangs on a key (reminders, doses) stays with it through a
#                 rename, and finds it again when its removal is undone (add_own(key=...)).
#   a change      a person's changes to a medication of the records, found by its grouping key (as reminders are): the
#                 records stay as they are, and a later pull, or the same records imported again, never undoes it.
#                 Only the fields that differ from what the records say are kept ("" for one taken away), applied over
#                 them (apply()). hidden: the medication is left out of DATA.medications (Current, Past, Today, the
#                 lanes, the calendar feed), its records kept, and listed in DATA.hiddenMeds to show again.
# Stopped taking (#1161): the person marks a current medication stopped, on a day (today by default) and with a reason
# in their own words or none: its stop, reason and status (Stopped) as a change's or an own entry's fields, so it leaves
# Current and its schedule ends there (med_reminders.ends: Today, the calendar feed, notifications). Started again
# adds a period after it, "again": [{from, to ("" while taken), reason, "anew"?}], each a span after the medication's own, the
# history before kept; stopping it again ends the latest. A stop stays on the listing it was made on (#1191): records
# that list the medication again after its day are a new time it's taken, and stopping that one adds a period from
# where it began, ended that day. Both are kept by the medication's key, as every change is, so
# a later pull or re-import keeps them; Undo puts back the stop, reason, status and again they had (put_taking()).
# records._assemble adds both (assembled()): an own entry as a medication of one span with "own" (its row), one changed
# with "change" (its row) and "listed" (what the records say: the fields, and the spans as they were). A change whose
# records are gone (an import undone) is kept, unapplied, until they're back.
FIELDS = ("name", "strength", "dose", "route", "start", "stop", "status", "prescriber", "note", "reason")
OWN = "own:"
FIELD_MAX = {"name": 200, "strength": 100, "dose": 500, "route": 100, "status": 40, "prescriber": 200, "note": 2000, "reason": 500}
TAKING = ("stop", "reason", "status", "again")   # what Stopped taking and Started again change, and Undo puts back
AGAIN_MAX = 100
_DAY = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_OWN_KEY = re.compile(r"^own:[0-9a-f]{8,32}$")


class EntryError(ValueError):
    """Something about a medication entry that can't be saved, said for the person who made it."""


def _enc(obj):
    from . import crypto
    return crypto.enc(json.dumps(obj, separators=(",", ":"), ensure_ascii=False))


def is_own(key):
    return isinstance(key, str) and key.startswith(OWN)


def _not_after_last(d, what):
    """(#1742) EntryError for a date (or None) after the calendar's last day, the upper end of what plan years, schedule
    lines and follow-ups take (calendar.LAST_DAY, 2200). Before 1900 is the form's question (#1359), never refused here."""
    from . import calendar
    if d and d > calendar.LAST_DAY:
        raise EntryError(f"{what} must be {calendar.LAST_DAY.year} or earlier.")


def check(fields, own):
    """The fields as kept ({field: text} for each one given), or EntryError. own: an own entry, which needs a name and
    a start date; a change gives what Edit showed, the records' words among them (differs() keeps what it changes)."""
    from datetime import date
    out = {}
    for k in FIELDS:
        v = fields.get(k)
        if v is None:
            continue
        if not isinstance(v, str):
            raise EntryError(f"The {k} must be text.")
        v = bidi.strip(v)   # (#1747) a right-to-left override would show the name other than as typed
        v = v.strip() if k in ("note", "reason") else " ".join(v.split())
        if k in ("start", "stop"):
            if v and not _DAY.match(v):
                raise EntryError(f"Give the {k} date as YYYY-MM-DD.")
            try:
                d = v and date.fromisoformat(v)
            except ValueError:
                raise EntryError(f"The {k} date doesn't exist.") from None
            _not_after_last(d, f"The {k} date")
        elif len(v) > FIELD_MAX[k]:
            raise EntryError(f"The {k} is too long (at most {FIELD_MAX[k]} characters).")
        out[k] = v
    if ("name" in out or own) and not out.get("name"):
        raise EntryError("Give the medication's name.")
    if own and not out.get("start"):
        raise EntryError("Give the date it started.")
    if out.get("start") and out.get("stop") and out["stop"] < out["start"]:
        raise EntryError("The stop date is before the start date.")
    return out


def listed(m):
    """What the records say of medication m (history()'s), as the fields an own entry has: what Edit starts from."""
    spans = m.get("spans") or []
    last = lead(spans) if spans else {}
    return {"name": m.get("name") or "", "strength": "", "dose": last.get("dose") or "", "route": "",
            "start": spans[0]["from"] if spans else m.get("start") or "", "stop": m.get("stop") or "",
            "status": last.get("status") or "", "prescriber": last.get("prescriber") or "", "note": "", "reason": ""}


def _over(was):
    """The day it's over by the records (was: listed()): its stop, or the day it was last listed; "" while it's listed."""
    return was.get("stop") or last_listed(was.get("status")) or ""


def differs(was, fields):
    """Of a change's fields, those that differ from what the records say (was: listed()): what's kept. A name or start
    taken away isn't a change: the records' stays."""
    return {k: v for k, v in fields.items() if v != was.get(k, "") and (v or k not in ("name", "start"))}


def _body(raw):
    from . import crypto
    b = json.loads(crypto.dec(raw))
    return {**b, "again": in_order(b["again"])} if b.get("again") else b


def _rows(db, pid, read=None):
    """[(row, its body)]; read: _kept, which can pass one over."""
    rows = db.execute("""SELECT id, body, created_name, created, changed_name, changed FROM med_entries
                         WHERE profile_id=? ORDER BY id""", (pid,)).fetchall()
    return read(rows, "key") if read else [(r, _body(r["body"])) for r in rows]


def listing(db, pid):
    """The profile's own entries and changes, oldest first: {id, key, own, each field it has, hidden?, by, at, changed,
    changed_by, rev} (an export's "medEntries"; rev: its version, stale.py, #1563). marked: {day, at, ahead?}: Stopped
    taking's day and the moment it was pressed, ahead: before that day (med_reminders.stopped_at: no reminder after it)."""
    from . import stale
    return [{"id": r["id"], "key": b.get("key"), "own": bool(b.get("own")), **{k: b[k] for k in FIELDS if k in b},
             **({"hidden": True} if b.get("hidden") else {}), **({"again": b["again"]} if b.get("again") else {}),
             **({"marked": b["marked"]} if b.get("marked") else {}), "by": r["created_name"], "at": r["created"],
             "changed": r["changed"], "changed_by": r["changed_name"], "rev": stale.rev(r)} for r, b in _rows(db, pid)]


def get(db, pid, eid):
    r = db.execute("SELECT body FROM med_entries WHERE id=? AND profile_id=?", (eid, pid)).fetchone()
    return _body(r["body"]) if r else None


def of_key(db, pid, key):
    """(id, body) of the change to the records' medication of this key, or (None, None)."""
    return next(((r["id"], b) for r, b in _rows(db, pid) if not b.get("own") and b.get("key") == key), (None, None))


def change_rev(db, pid, key):
    """(#1563) The version of the change to the records' medication of this key (its row's, as listing() gives it), or
    stale.NONE when it has none."""
    from . import stale
    return next((stale.rev(r) for r, b in _rows(db, pid) if not b.get("own") and b.get("key") == key), stale.NONE)


def _planned(status):
    """Whether a stop to come given with this status is one until which it's taken: not where the status says it isn't
    taken already (On hold, Completed)."""
    return not _stopped(status) or status.lower() == "stopped"


def _span(f, title):
    stopped = bool(f.get("stop")) or _stopped(f.get("status") or "")
    to = f.get("stop") or (f["start"] if stopped else None)
    return {"from": f["start"], "to": to, "open": to is None, "stopped": stopped, "dose": f.get("dose") or "",
            "title": title, "status": f.get("status") or "", "prescriber": f.get("prescriber") or None,
            "sources": [], "ids": [], "rxnorm": None, **({"until": to} if f.get("stop") and _planned(f.get("status") or "") else {}),
            **({"reason": f["reason"]} if stopped and f.get("reason") else {})}


def _own_med(row):
    f = {k: row.get(k) or "" for k in FIELDS}
    span = _span(f, " ".join(x for x in (f["name"], f["strength"]) if x))
    return {"name": f["name"], "key": row["key"], "rxnorm": [], "spans": [span], "changes": [], "fills": [],
            "start": f["start"], "stop": span["to"] if span["stopped"] else None, "own": row,
            **{k: f[k] for k in ("route", "note") if f[k]}}


def _stopped_on(spans, day):
    """(#1191) The listing a stop was made on: the latest span starting on or before its day (the first when none
    does), the latest without one; where that one stops, the one current the longest (_longest())."""
    if not day:
        return lead(spans)
    on = [s for s in spans if s["from"] <= day]
    return lead(spans) if len(on) == len(spans) else _longest(on) if on else spans[0]


def apply(m, row):
    """Medication m (history()'s) with a change (listing()'s row) over it, "change" the row and "listed" what the
    records say. Its latest listing takes the strength, dose and prescriber (a pull keeps them); the one it stopped on
    (#1191: the latest dated on or before the stop day) the stop, status and reason; its first the start. A listing the
    records date after the stop keeps what they say: prescribed again, a new time it's taken, not stopped on its day."""
    ch = {k: row[k] for k in FIELDS if k in row}
    was = listed(m)
    m["listed"] = {**was, "spans": json.loads(json.dumps(m["spans"]))}
    m["change"] = row
    if "name" in ch:
        m["name"] = ch["name"]
    spans = m["spans"]
    if not spans and (ch.get("start") or m.get("start")) and any(k in ch for k in ("strength", "dose", "start", "stop", "status")):
        spans.append(_span({"start": ch.get("start") or m["start"]}, m["name"]))   # fills alone: a span of its own
    if spans:
        first, last = spans[0], lead(spans)
        at = _stopped_on(spans, ch.get("stop"))
        if "name" in ch or "strength" in ch:
            for s in [s for s in spans if s is last or "together" in last and s.get("together") == last["together"]]:   # (each listed together with it is of that strength)
                s["said"] = s["title"]
                s["title"] = " ".join(x for x in (m["name"], ch.get("strength")) if x)
        for k, span in (("dose", last), ("status", at), ("prescriber", last)):
            if k in ch:
                span[k] = ch[k] or (None if k == "prescriber" else "")
        if "dose" in ch:
            last.pop("together", None)   # (the person's words stand for all of the records')
        if ch.get("reason"):
            at["reason"] = ch["reason"]
        if ch.get("start"):
            first["from"] = min(ch["start"], first["to"]) if first["to"] else ch["start"]
        stop, title, known = ch["stop"] if "stop" in ch else was["stop"], last["title"], last
        if ch.get("stop"):
            more = [s for s in spans if s is not at and s["from"] <= ch["stop"] < (till(s) or ("" if s["stopped"] else s["to"]))]   # (stopped in every strength)
            later = [s for s in spans if s["from"] > ch["stop"] and not unlisted(s)
                     and not (s["stopped"] and not till(s) and _over_on(s) <= s["from"])]   # (one that only says it's stopped, or on hold: not taken again)
            known = _longest(later) if later else at
            at.update(to=max(ch["stop"], at["from"]), open=False, stopped=True)
            at.pop("still", None)
            at.pop("until", None)
            planned = _planned(at["status"] or "")
            if planned:
                at["until"] = at["to"]
            else:   # (the day the person gave stands: _stop)
                at["seen"] = at["to"]
            for s in more:
                _end(s, ch["stop"], ch.get("reason"), given=planned)
            if not planned:   # (nor is one taken still whose own end comes before that day: on hold is every strength's)
                for s in spans:
                    if s is not at and s["from"] <= ch["stop"] and clock.today().isoformat() < till(s) <= ch["stop"]:
                        _end(s, till(s), ch.get("reason"), given=False)
        elif _stopped(ch.get("status") or ""):   # marked stopped, whatever end the records give: in every strength
            for s in [at, *(s for s in spans if s is not at and till(s))]:   # (no day given: none ends after the one it's known by)
                _end(s, min(s["to"] or s["from"], at["to"] or at["from"]), given=False)
            at["status"] = ch["status"]
        elif not stop and ("stop" in ch or ch.get("status")):   # its stop taken away, or a status that isn't: taken still
            nxt = spans[spans.index(at) + 1]["from"] if at is not spans[-1] else None
            at.update(to=nxt, open=nxt is None, stopped=False, **({"still": True} if nxt else {}))
            at.pop("until", None)
        m["start"] = min([s["from"] for s in spans] + [f["t"] for f in m.get("fills") or []])
        _known(m, known, title)
    m.update({k: ch[k] for k in ("route", "note") if ch.get(k)})
    return m


def again(m, periods):
    """(#1161) Medication m with the periods it was started again in after it stopped, each a span in its place (the
    title and dose of the span before it; "again": true; its reason when it stopped again), its stop the latest
    span's. A listing of the records that starts within a period is taken in it (#1191: listed again while it was
    taken again, or the listing a later stop was made on): it ends where the period ends, and one starting on the
    period's first day stands for it, but not a stop that was there already when it was started again (its "anew":
    started_again()). One that starts before it and is taken still ends there too."""
    spans = m.get("spans") or []
    if not spans or not periods:
        return m
    title = lead(spans)["title"]
    for s in spans:   # (one the records have as stopped, or on hold, with a later end: not a time it was taken after the stop)
        if m.get("stop") and not till(s) and s["to"] > m["stop"]:
            s["to"] = max(m["stop"], s["from"])
    for a in periods:
        to = a.get("to") or None
        inside = [s for s in spans if not s.get("again") and not unlisted(s) and s["from"] >= a["from"] and (to is None or s["from"] <= to)]
        stands = any(s["from"] == a["from"] and (a.get("anew") is not True or till(s) > a["from"]) for s in inside)
        known = None   # _longest(inside), asked again only once one of them was ended (with thousands of listings, asking for each takes long)
        for s in inside:
            if to and (s["to"] is None or s["to"] > to or till(s) > to or s is (known := known or _longest(inside))):
                _end(s, to, a.get("reason"))
                known = None
        for s in spans if to else ():   # (one listed before the period, taken still: stopped then too)
            if not s.get("again") and not unlisted(s) and s["from"] < a["from"] and till(s) > to:
                _end(s, to, a.get("reason"))
        if stands:
            continue
        i = next((i for i, s in enumerate(spans) if s["from"] > a["from"]), len(spans))
        before = _longest(spans[:i]) if i else spans[0]   # (the listing it was known by then)
        spans.insert(i, {"from": a["from"], "to": to, "open": to is None, "stopped": bool(to), "dose": before.get("dose") or "",
                         "title": before.get("title") or m.get("name") or "", **({"said": before["said"]} if before.get("said") else {}), "status": "Stopped" if to else "",
                         "prescriber": before.get("prescriber"), "sources": [], "ids": [], "rxnorm": None, "again": True, **({"until": to} if to else {}),
                         **({"reason": a["reason"]} if to and a.get("reason") else {})})
    _known(m, _longest([s for s in spans if not unlisted(s)]), title)   # (your own words, before one the records stopped listing)
    return m


def held(m):
    """Whether medication m isn't taken now by the person's own word (status On hold or Completed, not a planned stop), whatever
    stop day they gave: it has no doses, reminders or calendar entries, on that day neither, while its schedule and stop stay
    as set. On m as "held" (with_entries()), which Today, Household, the reminders and the feed all go by."""
    said = m.get("own") or m.get("change") or {}
    known = lead(m["spans"]) if m.get("spans") else {}
    return bool(known.get("stopped") and not till(known) and (said["stop"] == m.get("stop") if said.get("stop") else _stopped(said.get("status") or "")))


def with_entries(meds, rows):
    """(meds with the profile's own entries added and its changes applied, sorted by name; those hidden: [{key, name,
    id, start, stop}]). rows: listing()'s."""
    by_key, hidden, out = {m["key"]: m for m in meds}, [], list(meds)
    for row in rows:
        if row["own"]:
            out.append(again(_own_med(row), row.get("again")))
            continue
        m = by_key.get(row["key"])
        if m is None:
            continue
        again(apply(m, row), row.get("again"))
        if row.get("hidden"):
            out.remove(m)
            hidden.append({"key": m["key"], "name": m["name"], "id": row["id"], "start": m.get("start"), "stop": m.get("stop")})
    for m in out:
        if held(m):
            m["held"] = True
    return sorted(out, key=lambda m: (m["name"].lower(), m["key"])), sorted(hidden, key=lambda h: h["name"].lower())


def as_on(data, day, tz=None):
    """The medications of data (records.served's: "medications" with the profile's own and changes) as they were on day:
    laid out anew from the listings dated by then, so each strength is as it was: its status, its end, what it's listed
    beside. An end, a stop or a last listing after that day hasn't happened, nor the status that says it. One the records
    have as stopped, or the person as on hold or completed, is so already: only its day to come is left out. One the person
    says they took by then is listed though its records all came since. A change saved by that day (in time zone tz) is
    where the app had it then; one saved since, where it is now, if that listing was current then, else only its name,
    start and stop are used."""
    has = {m["key"]: m for m in data.get("medications") or [] if isinstance(m, dict) and m.get("key")}
    events, details, given, today = [], {}, data.get("details") or {}, clock.today().isoformat()
    early, ahead = _taken_before(has, day), {}   # ahead: {a record's id: the end after day it gave its course from the start}
    left_out = set()   # the ids of those that give an end after day
    visits = {}   # {a source: the days of its visits}, whose lists have a medicine or not
    for e in data.get("events") or []:
        if not isinstance(e, dict):
            continue
        d = given.get(str(e.get("id")))
        d = d if isinstance(d, dict) else {}
        if e.get("k") in ("visit", "stay"):
            visits.setdefault(_text(d.get("src")), []).append(_day(e.get("end")) or _day(e.get("t")) or "")
        if e.get("k") not in MED_KINDS:
            continue
        since = (_day(e.get("t")) or _NO_END) > day
        if since and str(e.get("id")) not in early:
            continue
        if since:
            e = {**e, "t": early[str(e["id"])][0]}
        end, status = _end_of(d, e), _text(d.get("status"))
        if since or (end or "") > day:
            if not since and not _stopped(status):
                ahead[str(e.get("id"))] = end
            if end:
                left_out.add(str(e.get("id")))
            e = {**e, "end": None}
            # (a status that says it stopped already, that end still to come, holds from its record's day: _over_on)
            d = {**d, "end": None, "stop": None, **({"status": ""} if _stopped(status) and (since or end <= today) else {})}
        events.append((e, d))
    for e, d in events:
        gone = last_listed(d.get("status"))
        if gone and max(gone, min((t for t in visits.get(_text(d.get("src")), ()) if t > gone), default="")) > day:   # (the list without it came since)
            d = {**d, "status": ""}
        details[str(e.get("id"))] = d
    meds = [m for m in history({"events": [e for e, _ in events], "details": details}, ends=left_out) if m["key"] in has]
    if ahead:   # (each known by the listing that led on day, when those ends were known: a course beside the strength that goes on doesn't)
        ends = [{**e, "end": ahead.get(str(e.get("id"))) or e.get("end")} for e, _ in events]
        then = {m["key"]: set(lead(m["spans"])["ids"]) for m in history({"events": ends, "details": details}) if m["spans"]}
        for m in meds:
            s = next((s for s in m["spans"] if then[m["key"]] & set(s["ids"])), None)
            if s and s is not lead(m["spans"]):
                _known(m, s)
    elsewhere = {m["key"] for m in meds if not _put_where_typed(m, has[m["key"]], day, today, tz)}
    again_first, on_hold, rows = {key for _, key in early.values()}, set(), []
    for key, m in has.items():
        row = m.get("own") or m.get("change")
        if not row:
            continue
        row = dict(row)
        if (row.get("stop") or "") > max(day, today) and not _planned(row.get("status") or ""):   # (not taken already: so on day, its stop not said)
            row["stop"] = day
            on_hold.add(key)
        if (row.get("stop") or "") > day:
            row = {k: v for k, v in row.items() if k not in ("stop", "reason") and not (k == "status" and _stopped(v or ""))}
        row["again"] = [{**a, **({"to": "", "reason": ""} if (a.get("to") or "") > day else {})} for a in row.get("again") or [] if a["from"] <= day]
        if key in again_first:   # (its record stands for the first time it was taken again; the stop before was another's)
            back, *row["again"] = row["again"]
            row = {k: v for k, v in row.items() if k not in ("stop", "reason", "status")}
            if back.get("to"):
                row.update(stop=back["to"], status="Stopped", reason=back.get("reason") or "")
        if key in elsewhere:   # (for another listing: what it says of the dose and status isn't this one's)
            row = {k: v for k, v in row.items() if k not in ("strength", "dose", "prescriber") and not (k == "status" and not row.get("stop"))}
        rows.append(row)
    meds, _ = with_entries(meds, rows)
    for m in meds:
        if m["key"] in on_hold:
            m["stop"] = None
    return [m for m in meds if m["spans"] and m["spans"][0]["from"] <= day]


def _taken_before(has, day):
    """{id of a record: (the day it's from for as_on(), its medication's key where that's a Started again's, else None)}: the
    first record of each medication of has the person says they took by day while its records all came since."""
    out = {}
    for key, m in has.items():
        row, spans, fills = m.get("change") or {}, (m.get("listed") or {}).get("spans") or [], m.get("fills") or []
        if min([s["from"] for s in spans] + [f["t"] for f in fills], default="") <= day:
            continue
        said = [(t, k) for t, k in ((row.get("start"), None), *((a["from"], key) for a in row.get("again") or [])) if t and t <= day]
        if said:
            out[str((spans[0]["ids"] if spans else [fills[0]["id"]])[0])] = said[0]
    return out


def _put_where_typed(m, now, day, today, tz):
    """as_on()'s medication m known by the listing its change (now: m as it is today) goes on. -> whether there's one."""
    was, row = (now.get("listed") or {}).get("spans"), now.get("change") or {}
    at = row.get("changed") or row.get("at")
    if not was or (day < today and at and datetime.fromtimestamp(at, tz).date().isoformat() <= day):
        return True   # (saved by then: on the one it was known by)
    ids = set(lead(was)["ids"])
    s = next((s for s in reversed(m["spans"]) if ids & set(s["ids"])), None)
    if s and s is not lead(m["spans"]) and runs(s, day):
        _known(m, s)
    return bool(s) and s is lead(m["spans"])


def assembled(db, pid, data):
    """(DATA.medications, DATA.hiddenMeds) for records._assemble: history() with the profile's own entries and changes."""
    return with_entries(history(data), listing(db, pid))


def record_listed(db, pid, key):
    """What the records say of their medication of this key (listed()), hidden or changed or not, or None."""
    from . import records
    if db.in_transaction:
        data = records.assemble(db, pid) or {}
    else:
        body = records.served(db, pid)
        data = json.loads(body) if body else {}
    return next((listed(m) for m in history(data) if m["key"] == key), None)


def _save(db, pid, who, body, eid=None):
    from . import db as dbm, records
    if eid is None:
        eid = db.execute("INSERT INTO med_entries(profile_id, body, created_by, created_name, created) VALUES(?, ?, ?, ?, ?)",
                         (pid, _enc(body), who["id"], who["username"], dbm.now())).lastrowid
    else:
        db.execute("UPDATE med_entries SET body=?, changed_by=?, changed_name=?, changed=? WHERE id=? AND profile_id=?",
                   (_enc(body), who["id"], who["username"], dbm.now(), eid, pid))
    records._bump(db, pid)
    return eid


def _drop(db, pid, eid):
    from . import records
    db.execute("DELETE FROM med_entries WHERE id=? AND profile_id=?", (eid, pid))
    records._bump(db, pid)


def add_own(db, pid, who, fields, key=None, again=()):
    """A new own entry (check()'d fields). key: the one it had, its removal undone (when no entry has it now), with
    again: the times it was started again (check_again()'d, #1191), so it's back as it was. Call inside a transaction.
    -> its id"""
    import secrets
    if key is not None:
        if not (isinstance(key, str) and _OWN_KEY.match(key)):
            raise EntryError("That isn't an entry of your own to put back.")
        if any(b.get("key") == key for _, b in _rows(db, pid)):
            raise EntryError("That entry is here already.")
        if again:
            check_stop(fields.get("stop", ""), again)   # (#1531)
    return _save(db, pid, who, {"key": key or OWN + secrets.token_hex(8), "own": True, **fields,
                                **({"again": list(again)} if key is not None and again else {})})


def change_own(db, pid, who, eid, fields, follow=True):
    """An own entry's fields replaced; the side effects linked to it by name (journal.py) follow a new name, unless follow
    is False (the phone's, phone_own.py). -> what it was, or None"""
    from . import journal
    was = get(db, pid, eid)
    if was is None or not was.get("own"):
        return None
    if was.get("again") and fields.get("stop", "") != was.get("stop", ""):
        check_stop(fields.get("stop", ""), was["again"])
    _save(db, pid, who, {"key": was["key"], "own": True, **fields, **({"again": was["again"]} if was.get("again") else {}),
                           **({"marked": was["marked"]} if was.get("marked") and fields.get("stop") == was.get("stop") else {})}, eid)
    if follow and was.get("name") and was["name"] != fields.get("name"):
        for r, b in _kept(db.execute("SELECT id, body FROM journal WHERE profile_id=?", (pid,)).fetchall()):
            if b.get("med") == was["name"]:
                db.execute("UPDATE journal SET body=? WHERE id=?", (journal._enc({**b, "med": fields["name"]}), r["id"]))
    return was


def remove_own(db, pid, eid):
    """An own entry deleted; its doses and reminders stay, by its key. -> what it was (its key with it), or None"""
    from . import doccat
    was = get(db, pid, eid)
    if was is None or not was.get("own"):
        return None
    _drop(db, pid, eid)
    doccat.drop_links(db, pid, ref={"type": "med", "id": eid})   # (documents 3b) its links to documents with it
    return was


def set_change(db, pid, who, key, was, fields=None, hidden=None, again=None):
    """The change to the records' medication of this key (was: record_listed()): its fields (check()'d, all Edit
    showed: those the records say are dropped), and/or hidden or shown again. A change left with nothing is removed.
    (#1531) Put back as listed (fields as the records say them, where the change had a stop of the person's) takes
    the times it was started again with it, as they follow that stop; again (check_again()'d, with fields): those
    times as they were, its Undo. Those given, or a stop changed, with the stop after the first of them or none at all,
    are refused (EntryError).
    -> (what it was, or None; the row's id, or None once removed)"""
    eid, body = of_key(db, pid, key)
    before = dict(body) if body else None
    body = dict(body or {"key": key})
    if fields is not None:
        body = {k: v for k, v in body.items() if k not in FIELDS}
        body.update(differs(was, fields))
        if again is not None:
            body.pop("again", None)
            body.update({"again": again} if again else {})
        elif "stop" in (before or {}) and not any(k in body for k in FIELDS):
            body.pop("again", None)
        if body.get("again") and (again is not None or body.get("stop") != (before or {}).get("stop")):
            check_stop(body.get("stop", _over(was)), body["again"])
    if hidden is not None:
        body.pop("hidden", None)
        body.update({"hidden": True} if hidden else {})
    if not any(k in body for k in (*FIELDS, "hidden", "again")):
        if eid is not None:
            _drop(db, pid, eid)
        return before, None
    return before, _save(db, pid, who, body, eid)


def _shift(day, n):
    from datetime import date, timedelta
    try:
        return (date.fromisoformat(day) + timedelta(days=n)).isoformat()
    except (ValueError, OverflowError):   # an end of 9999-12-31, meant as none, has no day after it; nor has one no calendar has
        return day


def periods(m):
    """(#1161) The times medication m (history()'s, with_entries()') was taken, as [(from, to or None while it's
    taken)]: its spans run together, a new one where a span that stopped is followed by one starting after it (Started
    again, or records that list it again after it ended). The last of one only no longer listed (unlisted()) has no end:
    its schedule goes on."""
    out = []
    for s in m.get("spans") or []:
        a = s.get("from")
        if not isinstance(a, str) or not _DAY.match(a):
            continue
        b = None if s.get("open") else s.get("until") if s.get("still") else (s.get("to") or a)
        if out and (out[-1][1] is None or a <= _shift(out[-1][1], 1)):
            out[-1][1] = None if b is None or out[-1][1] is None else max(out[-1][1], b)
        else:
            out.append([a, b])
    if out and unlisted(lead(m["spans"])):
        out[-1][1] = None
    return [tuple(x) for x in out]


def gaps(m):
    """(#1161) The days between those times, when it wasn't taken: [(first day, last day)]. Its schedule gives no dose
    on them (med_log.scheduled): none counted as missed, none on Today, in the calendar feed or notified."""
    ps = periods(m)
    return [(_shift(a[1], 1), _shift(b[0], -1)) for a, b in zip(ps, ps[1:]) if a[1] is not None]


def restarts(m):
    """The times the person started medication m again after a stop, for what says its first day: [{"stopped": the last day
    before, "again": the day}], "stopped" only where someone gave that day, the person or its record (_stops' "dated"): a
    stop with no day of its own is kept as its record's."""
    row = m.get("own") or m.get("change") or {}
    starts = {a.get("from") for a in row.get("again") or []}
    if not starts:
        return []
    said = {row.get("stop"), *(a.get("to") for a in row["again"])}
    said |= {s["to"] for s in m.get("spans") or [] if s.get("to") and (s["to"] > listed_on(s) or s.get("until") == s["to"] or s.get("one_day"))}
    ps = periods(m)
    return [{**({"stopped": a[1]} if a[1] in said else {}), "again": b[0]} for a, b in zip(ps, ps[1:]) if a[1] is not None and b[0] in starts]


def in_order(v):
    """Started again's periods as 0.3.7 and before could keep them, overlapping (check_again() refuses those: an export
    with them couldn't be brought back), each now over by the day the next begins: one still taken when the next began
    ends there, or goes if they began the same day; one that began before the last one ended begins there, or goes if wholly
    within it. The days between two of them that were run on count as taken, as the person gave the first day.
    Those in order, and what isn't such a list, as given."""
    text = lambda a: isinstance(a, dict) and isinstance(a.get("from"), str) and isinstance(a.get("to") or "", str)   # noqa: E731
    if not isinstance(v, list) or not all(text(a) and (not a.get("to") or a["to"] >= a["from"]) for a in v):
        return v
    out = []
    for a in v:
        if out and not out[-1].get("to"):
            if a["from"] <= out[-1]["from"]:   # (no day of its own: an end made up here would stop what's taken)
                out.pop()
            else:
                out[-1] = {**out[-1], "to": a["from"]}
        if out and a["from"] < out[-1]["to"]:
            if a.get("to") and a["to"] <= out[-1]["to"]:
                continue
            a = {**a, "from": out[-1]["to"]}
        out.append(a)
    return out


def check_again(v):
    """(#1161) Started again's periods as kept ([{from, to, reason}], in order, none before the one before it ended),
    or EntryError."""
    from datetime import date
    if v is None:
        return []
    if not isinstance(v, list) or len(v) > AGAIN_MAX:
        raise EntryError("The times it was started again aren't a list.")
    out, end = [], None
    for i, a in enumerate(v):
        if not isinstance(a, dict):
            raise EntryError("A time it was started again isn't an object.")
        x = {k: " ".join(str(a.get(k) or "").split()) if k != "reason" else str(a.get(k) or "").strip() for k in ("from", "to", "reason")}
        for k in ("from", "to"):
            if (x[k] or k == "from") and not _DAY.match(x[k]):
                raise EntryError("Give the dates as YYYY-MM-DD.")
            try:
                d = x[k] and date.fromisoformat(x[k])
            except ValueError:
                raise EntryError("A date given doesn't exist.") from None
            _not_after_last(d, "A date given")
        if len(x["reason"]) > FIELD_MAX["reason"]:
            raise EntryError(f"The reason is too long (at most {FIELD_MAX['reason']} characters).")
        if (x["to"] and x["to"] < x["from"]) or (end is not None and x["from"] < end) or (i < len(v) - 1 and not x["to"]):
            raise EntryError("The times it was started again overlap.")
        out.append({**(x if x["to"] else {"from": x["from"], "to": "", "reason": ""}), **({"anew": True} if a.get("anew") is True else {})})
        end = x["to"]
    return out


def check_stop(stop, again):
    """(#1531) A stop given to a medication started again since (again: its periods, check_again()'s): on or before
    the day it was first started again, or EntryError (none at all, or a later one, would run over those times)."""
    first = again[0]["from"]
    if not stop or stop > first:
        raise EntryError(f"It was started again on {first}: give a stop date on that day or before it.")


def _entry(db, pid, key):
    """(id, body) of the own entry or the change of this key, or (None, None)."""
    return next(((r["id"], b) for r, b in _rows(db, pid) if b.get("key") == key), (None, None))


def _taking(body):
    return {k: body[k] for k in TAKING if k in (body or {})}


def _med_now(db, pid, key):
    m = next((x for x in of_records(db, pid, hidden=False) if x.get("key") == key), None)
    if m is None:
        raise LookupError(key)
    return m


def _keep(db, pid, who, key, eid, body):
    """A change or own entry saved, or a change left with nothing removed. -> its id, or None"""
    if not body.get("own") and not any(k in body for k in (*FIELDS, "hidden", "again")):
        if eid is not None:
            _drop(db, pid, eid)
        return None
    return _save(db, pid, who, body, eid)


def _day_given(day, what):
    from datetime import date
    if not isinstance(day, str) or not _DAY.match(day):
        raise EntryError(f"Give the day it {what} as YYYY-MM-DD.")
    try:
        d = date.fromisoformat(day)
    except ValueError:
        raise EntryError("That day doesn't exist.") from None
    _not_after_last(d, "That day")
    return day


def mark_stopped(db, pid, who, key, day, reason="", ahead=None, zone=None):
    """(#1161) Stopped taking: the medication of this key (your own or the records') stopped on day, with the
    person's reason or none. It must be current (current()); a stop to come gives way to this one. ahead: whether day is after
    today, as the page says it by its clock (one that's still to come everywhere is); None: by zone's (None: the server's). LookupError: no such medication.
    -> what its entry had of TAKING before (put_taking() puts it back)"""
    from datetime import datetime, timedelta, timezone
    from . import db as dbm
    m = _med_now(db, pid, key)
    spans = m.get("spans") or []
    today = clock.today().isoformat()
    if not current(m, today):
        raise EntryError("It's listed as stopped already.")
    _day_given(day, "stopped")
    since = max([lead(spans)["from"], *(s["from"] for s in spans if s["from"] <= today and runs(s, today))])   # (in every strength)
    if day < since:
        raise EntryError(f"It was taken from {since}: give that day or a later one.")
    reason = str(reason or "").strip()
    if len(reason) > FIELD_MAX["reason"]:
        raise EntryError(f"The reason is too long (at most {FIELD_MAX['reason']} characters).")
    eid, body = _entry(db, pid, key)
    if is_own(key) and eid is None:
        raise LookupError(key)
    before = _taking(body)
    body = dict(body or {"key": key})
    if (again := body.pop("again", None)) and (again := [a for a in again if a["from"] <= day]):   # (a start to come gives way too)
        body["again"] = again
    if body.get("again") and not (body["again"][-1]["to"] and body["again"][-1]["to"] <= today):
        body["again"] = [*body["again"][:-1], {**body["again"][-1], "to": day, "reason": reason}]
    elif (body.get("stop") and body["stop"] <= today) or body.get("again"):   # (#1191) stopped before, and the records list it again since: the
        # time it's taken since then ends, the stop before kept on the listing it was made on
        if len(body.get("again") or []) >= AGAIN_MAX:
            raise EntryError("It has been stopped and started again too many times to keep another.")
        over = [x for x in (body.get("stop"), *(a["to"] for a in body.get("again") or [])) if x]   # (listed again the day after, it's one time with the one before)
        body["again"] = [*(body.get("again") or []), {"from": max([a for a, _ in periods(m) if a <= day][-1:] + over), "to": day, "reason": reason}]
    else:
        body.update(stop=day, status="Stopped", reason=reason)
        if not reason and not body.get("own"):
            body.pop("reason")
    at = dbm.now()
    if not ahead:
        ahead = day > datetime.fromtimestamp(clock.shown(at), zone if ahead is None else timezone(timedelta(hours=14))).date().isoformat()   # (the latest day it is anywhere)
    body["marked"] = {"day": day, "at": at, **({"ahead": True} if ahead else {})}
    _keep(db, pid, who, key, eid, body)
    return before


def started_again(db, pid, who, key, day):
    """(#1161) Started again: the medication of this key, stopped, taken again from day (on or after it stopped), the
    history before it kept. "anew" in the time it adds: the records list a stop on that very day, which gives way to it
    (again()); one listed later stands. -> what its entry had of TAKING before"""
    m = _med_now(db, pid, key)
    spans = m.get("spans") or []
    if not spans or m.get("stop") is None and current(m, clock.today().isoformat()):
        raise EntryError("It's listed as taken now." if spans else "It has no dates to start again from.")
    _day_given(day, "started again")
    ended = m.get("stop") or lead(spans).get("to") or lead(spans)["from"]
    if day < ended:
        raise EntryError(f"It {'stopped' if m.get('stop') else 'was last listed'} on {ended}: give that day or a later one.")
    eid, body = _entry(db, pid, key)
    if is_own(key) and eid is None:
        raise LookupError(key)
    before = _taking(body)
    body = dict(body or {"key": key})
    if len(body.get("again") or []) >= AGAIN_MAX:
        raise EntryError("It has been started again too many times to keep another.")
    past = [a for a in body.get("again") or [] if a["from"] <= day]   # (one to come gives way)
    if past and not "" < past[-1]["to"] <= day:   # (started before, and over since by the records' own end)
        past = [*past[:-1], {**past[-1], "to": max(ended, past[-1]["from"])}]
    halted = any(s["from"] == day and not s.get("again") and not unlisted(s) and not till(s) > day for s in spans)   # (it says stopped, that very day)
    body["again"] = [*past, {"from": day, "to": "", "reason": "", **({"anew": True} if halted else {})}]
    _keep(db, pid, who, key, eid, body)
    return before


def put_taking(db, pid, who, key, was):
    """(#1161) Undo: the stop, reason, status and again of the medication of this key's entry as they were (was:
    mark_stopped's or started_again's reply; what it lacks, taken away); "marked" too, when it's for the stop put back.
    LookupError: no such entry or medication."""
    if not isinstance(was, dict):
        raise EntryError("Nothing to put back.")
    fields = check({k: was[k] for k in ("stop", "reason", "status") if k in was}, False)
    periods = check_again(was.get("again"))
    eid, body = _entry(db, pid, key)
    if eid is None:
        if is_own(key):
            raise LookupError(key)
        _med_now(db, pid, key)
    marked = (body or {}).get("marked")
    body = {k: v for k, v in (body or {"key": key}).items() if k not in (*TAKING, "marked")}
    body.update(fields)
    if periods:
        body["again"] = periods
        # (#1531) after the stop they come with, or the records' where they come with none (own entries have their own)
        check_stop(body["stop"] if "stop" in body else "" if is_own(key) else _over(record_listed(db, pid, key) or {}), periods)
    if marked and marked["day"] == (periods and periods[-1]["to"] or body.get("stop")):
        body["marked"] = marked
    _keep(db, pid, who, key, eid, body)


def log_detail(change_):
    """What the activity log keeps: what was done, never the medication."""
    return {"change": change_}
