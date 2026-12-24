"""Whose records an upload says it holds: the name and birth date its files give, for the import's review to show
beside the profile's, so records of someone else are noticed before they're saved. A notice, never a reason to refuse a
file. An importer notes each as it parses (common.whose); they're kept with the review alone
(jobs.py: its preview file and summary, both sealed), never with the records, the warnings or a log."""
import re, unicodedata
from datetime import date

MOST = 10       # people kept of one upload; and said, before "and N more"
NAME_MAX = 200


def person(name="", born=""):
    """One person as a file gives them: name as text, born as YYYY-MM-DD, or YYYYMMDD... as C-CDA writes it; "" for what
    it doesn't say or can't be read."""
    name = " ".join(str(name or "").split())[:NAME_MAX]
    m = re.match(r"(\d{4})-?(\d{2})-?(\d{2})", str(born or "").strip(), re.ASCII)
    try:
        born = date(*map(int, m.groups())).isoformat() if m else ""
    except ValueError:
        born = ""
    return {"name": name, "born": born}


LETTERS = str.maketrans({"ø": "o", "Ø": "o", "æ": "ae", "Æ": "ae", "œ": "oe", "Œ": "oe", "đ": "d", "Đ": "d", "ł": "l", "Ł": "l", "'": "", "’": "", "ʼ": "", "`": ""})


def _words(name):
    flat = "".join(c for c in unicodedata.normalize("NFKD", name.translate(LETTERS)) if not unicodedata.combining(c)).casefold()
    return {w for w in re.findall(r"[^\W\d_]+", flat) if w not in ("mr", "mrs", "ms", "miss", "dr", "mx")}


def same_name(a, b):
    """Whether two names can be one person's: every word of one among the other's ("EXAMPLE, ROBIN" and "Robin Q Example",
    "Robin"), a single letter as the first of a word ("Q" of "Quentin"), whatever their order, case or accents."""
    a, b = sorted((_words(a), _words(b)), key=len)
    rest = b - a
    for w in sorted(a - b):
        hit = next((x for x in sorted(rest) if x[0] == w[0] and 1 in (len(w), len(x))), None)
        if hit is None:
            return False
        rest.discard(hit)
    return bool(a)


def _same(a, b):
    if a["born"] and b["born"] and a["born"] != b["born"]:
        return False
    return same_name(a["name"], b["name"]) if a["name"] and b["name"] else bool(a["born"] and a["born"] == b["born"])


def is_of(p, name, born):
    """Whether one the files name is the profile's own person, as far as it can be told: by name, else by birth date."""
    return _same(p, {"name": name, "born": born})


def distinct(found):
    """The people among found (persons), each once with all that's said of them, in the order met; a list an importer's
    child sent is checked here: anything else than a name and a birth date is dropped. One said only by birth date and one
    only by name, where there's one of each, are taken as one (Apple Health's own birth date, its records' name)."""
    out = []

    def join(a, b):
        a["name"], a["born"] = max(a["name"], b["name"], key=len), a["born"] or b["born"]
    for x in found if isinstance(found, list) else []:
        p = person(x.get("name"), x.get("born")) if isinstance(x, dict) else {}
        if not any(p.values()):
            continue
        at = len(out)
        while (had := next((o for o in out if _same(o, p)), None)):   # (joined, it may be another's too)
            at = min(at, out.index(had))
            out.remove(had)
            join(had, p)
            p = had
        out.insert(at, p)
        del out[MOST + 1:]   # (one past it: "more than")
    unnamed, undated = [o for o in out if not o["name"]], [o for o in out if not o["born"]]
    if len(unnamed) == len(undated) == 1:
        join(undated[0], unnamed[0])
        out.remove(unnamed[0])
    return out


def _day(d):
    d = date.fromisoformat(d)
    return f"{d:%b} {d.day}, {d.year}"


def said(people, name, born):
    """The review's notice, or None where the upload names no one: {"text": [sentences], "differs": whether a birth date
    or name isn't the profile's, or there's more than one person or name}. name, born: the profile's own ("" for none).
    People are counted by their birth dates alone: several names with one birth date, or none, can be one person's (a
    former name, a short one) or twins', it can't be told."""
    if not people:
        return None
    dated = {}
    for p in people:
        if p["born"]:
            dated.setdefault(p["born"], []).append(p)
    undated = [p for p in people if not p["born"]]
    each = [*dated.values(), *([p] for p in undated)] if len(dated) > 1 else [people]

    def of(ps):
        names = " or ".join(p["name"] for p in ps if p["name"])
        return (f"{names}, born " if names else "someone born ") + _day(ps[0]["born"]) if ps[0]["born"] else names
    called = [p["name"] for p in people if p["name"]]
    if len(dated) > 1:
        n = f"more than {MOST}" if len(dated) > MOST else f"at least {len(dated)}" if undated or len(people) > MOST else str(len(dated))
        text = [f"This upload holds records of {n} people: " + "; ".join(map(of, each[:MOST])) + ". Adding it puts them all in this profile."]
    elif len(people) > 1:
        text = ["This upload gives more than one name: " + "; ".join(called[:MOST]) + ("; and more" if len(called) > MOST else "")
                + (f"{', and the birth date' if undated else ', born'} {_day(next(iter(dated)))}" if dated else "")
                + ". If they aren't one person, adding it puts them all in this profile."]
    else:
        text = [f"This upload says its records are of {of(people)}."]
    odd = [p for p in people if p["born"] and born and p["born"] != born]
    if odd:
        text.append(f"This profile's birth date is another: {_day(born)}.")
    names = [ps for ps in each if name and any(p["name"] for p in ps) and not any(same_name(p["name"], name) for p in ps if p["name"])]
    if names:
        text.append(f"This profile has another name: {name}.")
    return {"text": text, "differs": bool(odd or names or len(people) > 1)}
