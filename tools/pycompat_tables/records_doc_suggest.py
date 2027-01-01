"""records_doc_suggest: what 0.4.2's docsuggest.py suggests from a document's text. A line is a name, its arguments as a
JSON list, then JSON.

  date      [text, today]; docsuggest.date
  provider  [text, names]; docsuggest.provider
  title     [text, names, person]; docsuggest.title
  suggest   [text, names, today, have, person]; docsuggest.suggest
  names     [events]; docsuggest.names_of"""
import datetime, random

from pycompat_tables import _docs

CRATE = "records"
UNICODE = "15.0.0"
SEED, TIMES = 1403, 1

TODAY = "2026-11-15"
DATES = ["2026-03-01", "03/01/2026", "3/1/2026", "March 1, 2026", "Mar. 1 2026", "1 March 2026", "1st Mar, 2026",
         "September 30th, 2025", "Sept 3 2025", "ſep 3 2025", "DECEMBER 1 1899", "2027-01-01", "2026-11-15",
         "2026-11-16", "02/30/2026", "2026-13-01", "0000-01-01", "٢٠٢٦-٠٣-٠١", "١/٢/٢٠٢٦", "12026-03-01",
         "2026-03-011", "May 5 2026", "June 5, 2026", "jul 4 2026", "Juneteenth 2026", "10/10/26"]
LABELS = ["Patient:", "Patient Name:", "Member name -", "Re:", "Regarding", "To:", "Attn:", "Dear", "DOB:", "Born",
          "Date of birth:", "Name of the patient", "Subscriber’s name", "Account holder", "Insured (name):", "Name:",
          "Dear patient:", "Guarantor –"]
NAMES = ["Jordan Avery Lee", "Jordan Lee", "Lee", "José Núñez", "Ann-Marie O'Neil (Annie)", "Dr. Casey Rivera Jr",
         "", "Zoë Łódź", "X"]
LINES = ["Maple Grove Clinic", "Visit note", "Discharge Summary", "Telehealth Visit Record", "Faxed Referral Letter",
         "Phone: 555 0100", "Tel 555-010-0100", "12 Oak Street", "12b Oak Street", "P.O. Box 12", "po box 9",
         "Springfield, ST 12345-6789", "Total due 1234567", "Made-up Eye Clinic", "Result", "AB", "a b", "x" * 40 + " y" * 20,
         "x" * 41 + " y" * 20, "Lee, Jordan A", "Lee, Jordan", "Jordan A. B. Lee", "Jordan Lee Age: 44",
         "Jordan Lee MRN 00123", "Age: 44", "Sex: F", "ID 12ab", "Jordan Lee DOB 2001", "Mr. Jordan Lee",
         "Dear Jordan,", "Dear Dr. Lee,", "Núñez, José", "JOSE NUNEZ", "Avery Lee", "Lee id number card", "Lee ID: x",
         "gender identity clinic", "Jordan Sex Female", "Jordan Lee id ½½½", "Jordan Lee age ²", "Lee Family Practice"]


def line_of(r, person):
    shape = r.random()
    if shape < 0.35:
        return r.choice(LINES)
    if shape < 0.45:
        return r.choice(DATES)
    if shape < 0.75:
        words = [w for w in person.replace("(", " ").replace(")", " ").replace(",", " ").split()] or ["Lee"]
        pieces = words + ["A", "B.", "Mrs", "Jr", ",", "Marie", "Age:", "44", "and", "III"]
        name = " ".join(r.choice(pieces) for _ in range(r.randrange(1, 5)))
        if r.random() < 0.3:
            name = f"{words[-1]}, {' '.join(words[:-1])}"
        label = r.choice(LABELS) if r.random() < 0.5 else ""
        tail = r.choice(["", "", "", " Age: 44", " DOB: 1/2/1990", " MRN#", " id: abc", " sex F", ", age 5"])
        return f"{label} {name}{tail}".strip()
    if shape < 0.85:
        return r.choice(LABELS)
    return _docs.text(r, 30)


def document(r, person):
    seps = ["\n", "\n", "\n", "\r\n", "\r", "\u2028", "\x0c", "  ", "\x85", "\x1e", "\t"]
    return "".join(line_of(r, person) + r.choice(seps) for _ in range(r.randrange(1, 12)))


def lines():
    docsuggest, = _docs.server("docsuggest")
    r = random.Random(SEED)
    today = datetime.date.fromisoformat(TODAY)
    written = DATES + [f"{w} {d}" for w in ("DOB", "Date of Birth:", "born on", "BIRTH", "x" * 30 + " dob", "dob" + "." * 24)
                       for d in ("1/2/1990", "2026-03-01")] + ["x" * 1990 + " 2026-03-01", "x" * 1995 + " 2026-03-01",
                                                               "dob 1/2/1990 seen 2/3/2026", "Feb 29 2025 then 2/28/2025"]
    for s in written + [document(r, "Jordan Lee") for _ in range(150 * TIMES)] + [
            " ".join(r.choice(DATES + ["dob", "born", "seen", "on", "x", "-", "/"]) for _ in range(6))
            for _ in range(300 * TIMES)]:
        yield _docs.line("date", [s, TODAY], docsuggest.date(s, today))
    names = ["Maple Grove Clinic", "maple grove", "Casey", "Lee", "Dr. Lin", "ABCD", "a b c d", "é é é é", "Zoë Łódź",
             "x" * 80, "x" * 81, "", "!!!!", "Made-up Eye Clinic", "Visit note", "CASEY"]
    for _ in range(300 * TIMES):
        some = r.sample(names, r.randrange(8))
        words = " ".join(r.choice(some + ["visit", "at", "the", "clinic", "x" * 80]) for _ in range(r.randrange(8)))
        if r.random() < 0.3:
            words = words.upper()
        yield _docs.line("provider", [words, some], docsuggest.provider(words, some))
    for line in LINES + LABELS:
        for person in NAMES:
            text = line + "\nVisit note here"
            yield _docs.line("title", [text, [], person], docsuggest.title(text, [], person))
    for _ in range(500 * TIMES):
        person = r.choice(NAMES)
        text, some = document(r, person), r.sample(names + ["Visit note", "Result page"], r.randrange(4))
        yield _docs.line("title", [text, some, person], docsuggest.title(text, some, person))
    for person in NAMES:
        for label in LABELS:
            words = person.split() or ["Lee"]
            for said in (words[-1], words[0], f"{words[-1]}, {words[0]}", person, f"{words[0]} Quincy {words[-1]}"):
                for text in (f"{label} {said}\nSecond line title", f"{label}\n{said}\nSecond line title"):
                    yield _docs.line("title", [text, [], person], docsuggest.title(text, [], person))
    for _ in range(200 * TIMES):
        person, some = r.choice(NAMES), r.sample(names, r.randrange(4))
        text = document(r, person) + " ".join(some)
        have = {k: r.choice([None, "", "2026-03-01", "maple grove clinic", "VISIT NOTE", 5]) for k in
                r.sample(["date", "from", "title"], r.randrange(4))}
        if r.random() < 0.5:   # what it would suggest, the document having it already
            got = docsuggest.suggest(text, some, today, {}, person)
            have = {k: v.upper() if r.random() < 0.5 else v for k, v in got.items()}
        have = {k: v for k, v in have.items() if k == "from" or not isinstance(v, int)}
        yield _docs.line("suggest", [text, some, TODAY, have, person], docsuggest.suggest(text, some, today, have, person))
    parts = ["Dr. Lin", "dr. lin", " Maple ", "", "x" * 200, "x" * 201, "Zoë", "STRASSE", "Straße"]
    events = lambda: [{"k": r.choice(["visit", "imaging", "procedure", "letter"]),
                       **({"doc": r.choice([{"from": r.choice(parts)}, "x", {}])} if r.random() < 0.5 else {}),
                       **({"who": r.choice(parts + [4, None])} if r.random() < 0.6 else {}),
                       **({"sub": r.choice([" · ".join(r.sample(parts, 3)), 5, "a · b·c"])} if r.random() < 0.7 else {})}
                      for _ in range(r.randrange(6))]
    for value in [events() for _ in range(100 * TIMES)] + [
            [{"k": "visit", "sub": " · ".join(f"n{i}" for i in range(199))}, {"who": "a"}, {"who": "b"}],
            [{"who": f"n{i}"} for i in range(205)]]:
        yield _docs.line("names", [value], docsuggest.names_of({"events": value}))
