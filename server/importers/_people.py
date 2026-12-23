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


def _words(name):
    flat = "".join(c for c in unicodedata.normalize("NFKD", name) if not unicodedata.combining(c)).casefold()
    return {w for w in re.findall(r"[^\W\d_]+", flat) if w not in ("mr", "mrs", "ms", "miss", "dr", "mx")}


def same_name(a, b):
    """Whether two names can be one person's: every word of one among the other's ("EXAMPLE, ROBIN" and "Robin Q Example",
    "Robin"), whatever their order, case or accents."""
    a, b = _words(a), _words(b)
    return bool(a and b) and (a <= b or b <= a)


def _same(a, b):
    if a["born"] and b["born"] and a["born"] != b["born"]:
        return False
    return same_name(a["name"], b["name"]) if a["name"] and b["name"] else bool(a["born"] and a["born"] == b["born"])


def distinct(found):
    """The people among found (persons), each once with all that's said of them, in the order met; a list an importer's
    child sent is checked here: anything else than a name and a birth date is dropped."""
    out = []
    for x in found if isinstance(found, list) else []:
        if not isinstance(x, dict):
            continue
        p = person(x.get("name"), x.get("born"))
        if not (p["name"] or p["born"]):
            continue
        had = next((o for o in out if _same(o, p)), None)
        if had:
            had["name"], had["born"] = max(had["name"], p["name"], key=len), had["born"] or p["born"]
        elif len(out) <= MOST:   # (one past it: "more than")
            out.append(p)
    return out


def _day(d):
    d = date.fromisoformat(d)
    return f"{d:%b} {d.day}, {d.year}"


def said(people, name, born):
    """The review's notice, or None where the upload names no one: {"text": [sentences], "differs": whether a birth date
    or name isn't the profile's, or there's more than one person}. name, born: the profile's own ("" for none)."""
    if not people:
        return None
    of = lambda p: (p["name"] or "someone unnamed") + (f", born {_day(p['born'])}" if p["born"] else "")   # noqa: E731
    if len(people) > 1:
        n = f"more than {MOST}" if len(people) > MOST else str(len(people))
        text = [f"This upload holds records of {n} people: " + "; ".join(of(p) for p in people[:MOST]) + ". "
                "Adding it puts them all in this profile."]
    else:
        text = [f"This upload says its records are of {of(people[0])}."]
    odd = [p for p in people if p["born"] and born and p["born"] != born]
    if odd:
        text.append(f"This profile's birth date is another: {_day(born)}.")
    names = [p for p in people if p["name"] and name and not same_name(p["name"], name)]
    if names:
        text.append(f"This profile has another name: {name}.")
    return {"text": text, "differs": bool(odd or names or len(people) > 1)}
