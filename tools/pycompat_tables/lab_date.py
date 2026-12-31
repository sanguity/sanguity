"""lab_date: how a spreadsheet's dates read (server/importers/csv_labs.py _date_parts, _timestamp, _date_order,
read_dates, guessed_date, either_way). Every field is JSON, tabs between, and the first of a line says what it is:

  "p"  a text, then _date_parts of it: null, ["ymd", year, month, day, time] or ["either", a, b, year, separator, time]
  "t"  a date, a time, the order {separator: true (day first), false, or null (mixed)}, then _timestamp of the three
  "o"  a list of dates, then date_order of them: the order as above, and the separators only guessed
  "r"  rows of date texts, the answers {separator: "month first" or "day first"} or null, the preference or null, then
       read_dates of the three: the order, the separators nobody chose, and each question as [separator, sample, items,
       rows, as, chosen]
  "g"  a text, the separators guessed, then guessed_date of the two
  "e"  a file, a separator, whether day first, then either_way of the three

The cases are every form at the limits of its days and years, written by hand, and seeded random ones."""
import json, os, random, sys

CRATE = "records"

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)   # for the server whose functions write the table

YEARS = ["0000", "0001", "0069", "0070", "0099", "0100", "1900", "2000", "2024", "2025", "9999"]
SHORT_YEARS = ["00", "25", "69", "70", "99"]
# (month, day): the first and last day of each month, one past it, and the noughts
DAYS = [(0, 1), (1, 0), (13, 1), (2, 28), (2, 29), (2, 30), (12, 31), (12, 32), (99, 99)] + \
    [(m, d) for m in range(1, 13) for d in (1, 30, 31)]
MONTH_WORDS = ["jan", "Feb", "MAR", "April", "may", "June", "jul", "August", "Sept", "October", "November", "december",
               "Mär", "Janu4ry", "Foo", "Ja", "Januaryyy", "Decemberrr", "marzipan"]
TIMES = ["", "08:30", "8:30", "8.30", "8h30", "08:30:15", "08:30.15", "08:30.4", "08:30.456", "08:30.45.6",
         "08:30:15.123456", "08:30:15,5", "08:30,5", "08:30:456", "08:30:15:5", "0830", "08", "24:00", "23:59:59",
         "23:60", "23:59:60", "00:00", "0:00 AM", "1:00 am", "12:00 AM", "12:00 PM", "12:59 p.m.", "13:00 PM",
         "2:30PM", "2:30 p.m", "2:30 pM.", "2:30 P M", "2:30 XM", "2:30\nPM", "2:30\t\x0b\x0cPM", "2:30\xa0PM",
         "2:30\x1cPM", "08:30Z", "08:30 Z", "08:30z", "08:30+01:00", "08:30+0100", "08:30 -0530", "08:30+01",
         "08:30+1:00", "08:30+99:99", "08:30+01:00 ", "08:30Z+01:00", "08:30 PM +01:00", " 08:30 ", "\u300008:30\xa0",
         "08:30.", "08:30,", "08:30:", "123:00", "1:2", "noon", "０８:３０", "08:30 UTC", "08:30\x00"]


def every_form(y, m, d):
    name = MONTH_WORDS[(m - 1) % 12]
    return [f"{y}-{m:02d}-{d:02d}", f"{y}/{m}/{d}", f"{y}.{m:02d}.{d}", f"{y}{m:02d}{d:02d}", f"{m:02d}/{d:02d}/{y}",
            f"{d}.{m}.{y}", f"{d}-{m}-{y}", f"{d} {name} {y}", f"{name} {d}, {y}"]


def written_by_hand():
    found = ["", " ", "x", "2025", "2025-03", "2025-03-14", "  2025-03-14  ", "\xa0\x1c2025-03-14\u3000\n",
             "\u200b2025-03-14", "２０２５-03-14", "2025-3-4", "2025-003-14", "2025-03-144", "12025-03-14",
             "2025-03-14T", "2025-03-14TT08:30", "2025-03-14 T 08:30", "2025-03-14_08:30", "2025-03-14,08:30",
             "2025-03-14 0830", "2025-03-14 08:30", "2025-03-14\t08:30", "2025-03-14 \t08:30", "2025-03-14 a\nb",
             "2025-03-14\n08:30", "2025-03-14 a\rb", "20250314", "202503140", "2025031408", "202503140830",
             "20250314083015", "2025031408301", "202503140830155", "20250314T0830", "20250314 0830",
             "20250314 083015", "20250314  0830", "20250314T083", "20250314 08:30", "20250314T0830Z",
             "20250314-0830", "20250314 2460", "03/04/2025", "3/4/25", "3/4/025", "3/4/20255", "003/4/2025",
             "3/4-2025", "3 4 2025", "03/04/2025,08:30", "03/04/2025, 8:30 PM", "03/04/2025T08:30", "03/04/2025 ,",
             "03/04/2025_08:30", "0/5/2026", "5/0/2026", "0/0/2026", "13/14/2025", "14 March 2025",
             "14-Mar-25", "14-Mar.-2025", "14 Mar. 2025", "14 Mar.2025", "14 Mar,- 2025", "14 Mar..2025", "14Mar2025",
             "14 March 025", "14 March 20255", "14 March 2025 8:30", "14 March 2025-08:30", "March 14 2025",
             "March 14, 2025", "March. 14,2025", "March 1st 2025", "March 2nd, 2025", "March 3rd 2025",
             "March 4th 2025", "March 4TH 2025", "March 4 th 2025", "March  4 2025", "March4 2025",
             "Mar 14 25", "March 14 2025 08:30", "March 14 2025, 2:30 PM", "March 14 20250"]
    found += [f"3/4/{y}" for y in SHORT_YEARS + YEARS]
    found += [f"14 Mar {y}" for y in SHORT_YEARS + YEARS]
    found += [f"Mar 14 {y}" for y in YEARS]
    for y in YEARS:
        found += every_form(y, 2, 28) + every_form(y, 2, 29)
    for m, d in DAYS:
        found += every_form("2025", m, d) + every_form("2024", m, d)
    found += [f"14 {word} 2025" for word in MONTH_WORDS] + [f"{word} 14 2025" for word in MONTH_WORDS]
    found += ["2025-03-14 " + t for t in TIMES]
    return found


def a_date(rng):
    digits = lambda *lengths: "".join(rng.choice("0012345679") for _ in range(rng.choice(lengths)))   # noqa: E731
    year = rng.choice(["2025", "2024", "25", "69", "70", digits(4), digits(2, 3, 4)])
    a, b = (str(rng.choice((rng.randrange(1, 13), rng.randrange(0, 33)))).zfill(rng.choice((1, 2))) for _ in range(2))
    sep, other = rng.choice("-/."), rng.choice("-/. ")
    word = rng.choice(MONTH_WORDS)
    text = rng.choice([f"{year}{sep}{a}{other}{b}", f"{year}{a.zfill(2)}{b.zfill(2)}", f"{a}{sep}{b}{sep}{year}",
                       f"{a}{sep}{b}{sep}{year}", f"{a}{sep}{b}{other}{year}", f"{a}{rng.choice('- ')}{word}"
                       f"{rng.choice(['', '.'])}{rng.choice(['-', ' ', ', '])}{year}",
                       f"{word}{rng.choice(['', '.'])} {a}{rng.choice(['', 'st', 'th'])}{rng.choice(['', ','])} {year}"])
    if rng.randrange(3) == 0:
        text += rng.choice([" ", "T", ", ", "  ", " T", ""]) + rng.choice(TIMES)
    if rng.randrange(10) == 0:
        at = rng.randrange(len(text) + 1)
        text = text[:at] + rng.choice("0123456789-/. :TZ,x\n") + text[at:]
    return text


def a_time(rng):
    two = lambda n: str(rng.randrange(n)).zfill(2)   # noqa: E731
    text = rng.choice((two(13), two(25), str(rng.randrange(13)))) + rng.choice("::::.h ") + two(61)
    if rng.randrange(2):
        text += rng.choice("::.") + two(61)
    if rng.randrange(4) == 0:
        text += rng.choice(".,") + "1" * rng.randrange(4)
    if rng.randrange(2):
        text += rng.choice(["", " ", "  "]) + rng.choice(["am", "PM", "a.m.", "p.M", "A.M", "xm", "a..m"])
    if rng.randrange(3) == 0:
        text += rng.choice(["", " "]) + rng.choice(["Z", "+01:00", "-0530", "+9999", "+01", "z"])
    return text


def a_column(rng):
    """Numeric dates of one file: few separators and small numbers, so that orders are often unsettled or mixed"""
    seps = rng.sample("-./", rng.choice((1, 1, 2, 3)))
    high = rng.choice((12, 12, 12, 31))
    dates = []
    for _ in range(rng.randrange(0, 8)):
        sep = rng.choice(seps)
        a, b = (rng.choice((rng.randrange(1, 13), rng.randrange(0 if rng.randrange(6) == 0 else 1, high + 1)))
                for _ in range(2))
        year = rng.choice(("2025", "26", "1999"))
        dates.append(rng.choice((f"{a}{sep}{b}{sep}{year}", f" {a:02d}{sep}{b:02d}{sep}{year} 08:30",
                                 f"{a}{sep}{b}{sep}{year}", "2025-03-14", "", "soon")))
    return dates


ORDERS = [{}] + [{s: v for s in "-./"} for v in (True, False, None)]


def lines():
    from server.importers import csv_labs as labs
    rng = random.Random(7)

    def parts(text):
        found = labs._date_parts(text)
        if found is None:
            return None
        kind, numbers, time = found
        return ["ymd" if kind == "ymd" else "either", *numbers, time or ""]

    def said(kind, *fields):
        return "\t".join(json.dumps(field, sort_keys=True) for field in (kind, *fields))

    texts = list(dict.fromkeys(written_by_hand() + [a_date(rng) for _ in range(3000)]))
    found = [said("p", text, parts(text)) for text in texts]

    stamps = [(d, t, {}) for d in ("2025-03-14", "2025-03-14 09:45", "2025-03-14 soon") for t in TIMES]
    stamps += [("20250314 0830", "", {}), ("2025-03-14 0830", "", {}), ("14 March 2025", "2:30 PM", {})]
    stamps += [(d, "", order) for order in ORDERS
               for d in ("3/4/2025", "4.4.2025", "14-3-2025", "3/14/2025", "14/14/2025", "0/5/2025", "5/0/2025",
                         "13/0/2025", "2/29/2025", "29.2.2024", "3/4/0000")]
    stamps += [(rng.choice(texts), "", rng.choice(ORDERS)) for _ in range(1500)]
    stamps += [(rng.choice(("2025-03-14", "3/4/25 10:00")), a_time(rng), rng.choice(ORDERS)) for _ in range(1500)]
    found += [said("t", d, t, order, labs._timestamp(d, t, order)) for d, t, order in stamps]

    columns = [[], ["3/4/2025"], ["3.4.2025"], ["3-4-2025"], ["3/3/2025"], ["3/4/2025", "3/14/2025"],
               ["3/4/2025", "14/3/2025"], ["14/3/2025", "3/14/2025"], ["13/14/2025"], ["0/5/2026"], ["13/0/2025"],
               ["3.4.2025", "3.14.2025"], ["3/4/2025", "3-4-2025", "3.4.2025", "14.3.2025"]]
    columns += [a_column(rng) for _ in range(300)]
    for dates in columns:
        order, guessed = labs.date_order(dates)
        found.append(said("o", dates, order, sorted(guessed)))

    choices = [None, labs.MONTH_FIRST, labs.DAY_FIRST]
    reads = [([[d] for d in dates], None, prefer) for dates in columns[:13] for prefer in choices]
    reads += [([["0/5/2026"], ["3/0/2026"]], None, None), ([["0/5/2026", "6/5/2026"], ["7/5/2026", "8/5/2026"]], None, None),
              ([[" 3/4/25, 8:30 PM "], ["5/6/2025"]], {"/": labs.DAY_FIRST}, labs.MONTH_FIRST),
              ([["3.4.2025"]], {".": labs.MONTH_FIRST}, labs.MONTH_FIRST),
              ([["3/4/2025"]], {"-": labs.DAY_FIRST, ".": labs.DAY_FIRST}, None)]
    for _ in range(300):
        rows = [a_column(rng)[:2] for _ in range(rng.randrange(1, 6))]
        answers = {sep: rng.choice(choices[1:]) for sep in "-./" if rng.randrange(4) == 0}
        reads.append((rows, answers or None, rng.choice(choices)))
    for rows, answers, prefer in reads:
        order, unanswered, asked = labs.read_dates(rows, answers, prefer)
        questions = [[sep, q["sample"], q["items"], q["n"], q["as"], q["chosen"]] for sep, q in (asked or {}).items()]
        found.append(said("r", rows, answers, prefer, order, unanswered, questions))

    for text in ["3/4/2025", "4/4/2025", "0/5/2025", "13/4/2025", "3/13/2025", "12/11/2025", "3.4.2025", "3-4-25 08:00",
                 " 3/4/2025 ", "2025-03-04", "4 March 2025", "soon", ""]:
        for guessed in ([], ["/"], ["-", "."], ["-", ".", "/"]):
            found.append(said("g", text, guessed, labs.guessed_date(text, set(guessed))))
    for rel in ("a.csv", "sub/b'{}.tsv", "Ärzte.txt"):
        for sep in "-./":
            for day_first in (False, True):
                found.append(said("e", rel, sep, day_first, labs.either_way(rel, sep, day_first)))
    return found
