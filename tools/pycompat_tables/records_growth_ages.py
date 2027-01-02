"""records_growth_ages: server/growth.py's age, chart and words for a percentile: a function, its arguments as a JSON
list, then what 0.4.2's own code gives for them as JSON. No number of the growth tables is in it."""
import datetime, random, sys

from pycompat_tables._labs import ROOT, line

CRATE = "records"

ODD = ["", "2024", "2024-13-01", "20240131", "2024-01-31T10:00", "2024-01-31junk", "9999-12-31", "0001-01-01", "2024-W05"]


def lines():
    if ROOT not in sys.path:
        sys.path.insert(0, ROOT)
    from server import growth
    chance = random.Random("records_growth_ages")
    out = []

    def age(day, birth, due):
        out.append(line("age", [day, birth, due], growth.age(day, {"birthDate": birth, "dueDate": due})))

    def near(day, most):
        return (day + datetime.timedelta(days=chance.randrange(-most, most))).isoformat()

    for _ in range(500):
        born = datetime.date(2000, 1, 1) + datetime.timedelta(days=chance.randrange(9000))
        due = chance.choice(["", near(born, 120), near(born, 30)])
        on = born + datetime.timedelta(days=chance.choice([-200, -1, 0, 1, 40, 729, 730, 731, 800, 7304, 7305, 7306]) +
                                       chance.randrange(-2, 3) * chance.randrange(2))
        age(chance.choice([on.isoformat(), near(born, 8000)]), born.isoformat(), due)
    for a in ODD:
        age(a, "2020-01-01", "")
        age("2024-01-01", a, "")
        age("2024-01-01", "2023-01-01", a)
    for born, on in (("2004-02-29", "2024-02-28"), ("2004-02-29", "2024-02-29"), ("2006-06-15", "2026-06-14"),
                     ("2006-06-15", "2026-06-15")):
        age(on, born, "")
    for p in [0, 0.4999, 0.5, 1, 1.4999, 1.5, 2, 3, 4, 10.5, 11, 11.5, 12, 13, 21, 22, 23, 50, 62.4999, 62.5, 91, 99,
              99.4999, 99.5, 100] + [round(chance.uniform(0, 100), 3) for _ in range(200)]:
        out.append(line("said", [p], growth.pct_text(p)))
    for days in (0, 1, 729, 730, 730.5, 731, 7305):
        out.append(line("chart", [days], growth.chart(days)))
    return out
