"""people: a function's name, its arguments as a JSON list, then what 0.4.2's importers/_people gives: made-up names and
birth dates, the fixed ones first and a seeded mixture of their parts after."""
import random

from pycompat_tables import _labs
from pycompat_tables._labs import line

CRATE = "records"
UNICODE = "15.0.0"

NAMES = [
    "", " ", "Robin", "Robin Q Example", "EXAMPLE, ROBIN", "Robin Quentin Example", "Q Example", "R Q E", "Robin R",
    "Sam Example", "Dr. Robin Example", "Mrs Sam Example", "Mx R. Example", "Dr", "miss ms mr", "Zoë Exämple",
    "Zoe Example", "Søren Æbel-Œst", "Soren Aebel Oest", "Łucja Đorđević", "Lucja Dordevic", "O'Example", "O’Example",
    "OʼExample", "O`Example", "Oexample", "STRASSE Straße", "İlkay Example", "ﬁona Example", "Fiona Example",
    "Ｒobin Ｅxample", "Robin\u00a0Example", "Robin\x1cExample", "  Robin \t\n Example  ", "Robin2 Example_3", "R2 D2",
    "123", "--", "Éxample", "E\u0301xample", "Ki\u0345 Example", "ΣΟΦΙΑΣ", "σοφιας", "王 小明", "小明 王",
    "\u0663obin", "Robin\u00b2", "Ⅻ Example", "\u0378 Example", "x" * 201, "y" * 199 + " z", "é" * 250, "a b c d e",
    "a a", "ab a", "b ab a",
]
BORN = [
    "", "1980-02-29", "19800229", "1980-02-29T10:00:00", "198002291230-0500", "1981-02-29", "1980-13-01",
    "0000-01-01", "0001-01-01", "9999-12-31", " 1975-07-04 ", "1975-7-4", "75-07-04", "1975/07/04", "197507",
    "\u0661\u0669\u0667\u0665-07-04", "x1975-07-04", "1975-0704", "197507-04", "1990-01-05",
]
SOME_NAMES = ["", "Robin Example", "R Example", "Robin", "Sam Example", "Sam", "Alex Sample", "A Sample", "Example"]
SOME_BORN = ["", "1980-02-29", "1975-07-04", "1990-01-05"]


def some(rng, most):
    return [{"name": rng.choice(SOME_NAMES), "born": rng.choice(SOME_BORN)} for _ in range(rng.randrange(most))]


def lines():
    _labs.server()
    from server.importers import _people
    rng = random.Random(1)
    out = []

    def said(name, args, gave):
        out.append(line(name, args, gave))

    for i, name in enumerate(NAMES):
        born = BORN[i % len(BORN)]
        said("person", [name, born], _people.person(name, born))
    for born in BORN:
        said("person", ["Robin", born], _people.person("Robin", born))
        said("person", ["", born], _people.person("", born))
    for a in NAMES:
        for b in [a, *rng.sample(NAMES, 12)]:
            said("same_name", [a, b], _people.same_name(a, b))
    for a in SOME_NAMES:
        for b in SOME_NAMES:
            said("same_name", [a, b], _people.same_name(a, b))
    for _ in range(300):
        p = _people.person(rng.choice(SOME_NAMES), rng.choice(SOME_BORN))
        name, born = rng.choice(SOME_NAMES), rng.choice(SOME_BORN)
        said("is_of", [p["name"], p["born"], name, born], _people.is_of(p, name, born))
    found = [some(rng, 8) for _ in range(300)] + [some(rng, 40) for _ in range(100)]
    found += [[{"name": f"Person {chr(97 + i)}{chr(97 + i)}", "born": ""} for i in range(n)] for n in (10, 11, 12, 20)]
    found += [[{"name": "", "born": f"19{i:02}-01-01"} for i in range(n)] for n in (10, 11, 20)]
    found += [[{"name": n, "born": BORN[i % len(BORN)]} for i, n in enumerate(NAMES)]]
    # more people than are kept, every one with one of two birth dates
    found += [[{"name": f"Person {chr(97 + i)}{chr(97 + i)}", "born": f"199{i % 2}-01-01"} for i in range(12)]]
    for each in found:
        people = _people.distinct(each)
        said("distinct", [[[p["name"], p["born"]] for p in each]], people)
        name, born = rng.choice(SOME_NAMES), rng.choice(SOME_BORN)
        said("said", [[[p["name"], p["born"]] for p in people], name, born], _people.said(people, name, born))
    return out
