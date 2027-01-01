"""records_strengths: what 0.4.2's medications.py reads as a title's strengths, and med_log.strengths of the same text. A
line is a name, its arguments as a JSON list, then JSON.

  strengths  [title]; [medications._strengths as [kind, its numbers] by kind, strength_said of it, med_log.strengths
             sorted]
  apart      [title, title]; whether they are different strengths
  one_each   [[title, together or null], ...]; which of them stand"""
import random

from pycompat_tables import _meds

CRATE = "records"
UNICODE = "15.0.0"

HAND = [
    "", "Examplol", "Tacrolimus 1 mg capsule", "TACROLIMUS 0.5MG CAP", "Vitamin B12 1000 mcg tablet",
    "Vitamin B12 1 mg tablet", "Amlodipine 5 mg-benazepril 20 mg", "Amlodipine-benazepril 5-20 mg",
    "Benazepril 20 mg / amlodipine 5 mg", "Hydrocodone 5 MG/acetaminophen 325 MG Oral Tablet",
    "Fictivam 10 mg/5 mL", "Fictivam 100 mg/5 mL solution 120 mL", "Fictivam 2 mg/mL", "Fictivam 0.2 %",
    "Fictivam 10 mg/g cream", "Levo 50 mcg (0.05 mg) tablet", "Levo 0.05 mg tablet", "Placebrin 0.09 MG/ACTUAT",
    "Placebrin 0.025 MG/HR patch", "Placebrin 50 mcg/dose", "Placebrin 2½ mg", "Placebrin 2.5 mg", "Placebrin 1.000 mg",
    "Placebrin 1,000 mg", "Placebrin 1000 mg", "Placebrin 12.5.3 mg", "Placebrin 2,5 mg", "Placebrin 5",
    "Placebrin 5 tablets", "Placebrin 5 mg #60", "Placebrin #60", "Placebrin 5 mg 90 day supply", "Placebrin 90 day supply",
    "Placebrin x 30", "Placebrin 5 mg x 30", "Placebrin z30 mg", "Placebrin 10 fancies", "Placebrin 10 mg 2 fancies",
    "Insulin 100 units/mL 10 mL vial", "Insulin U100", "Insulin 100u", "D3 2000 IU", "D3 2000 international units",
    "D3 50 mcg (2000 UT)", "Calcium 600 mg-400 IU", "Potassium chloride 10 mEq ER tablet", "Drops 5 mmol per L",
    "Gel 1.62 % (20.25 mg/1.25 gram)", "Pen 40 mg/0.4 mL pen injector", "Patch 5 h", "Syrup 160 mg/5ml 118 ml",
    "Combo 100-25 mg", "Combo 100 / 25 mg", "Combo 100, 25 mg", "Combo 100 25 mg", "Thing ١٠ mg", "Thing 10 MG µg",
    "Thing 5 µg", "Thing 5 μg", "Thing 5 ug", "Thing 5 Μg", "Thing .5 mg", "Thing ,5 mg", "Thing 5. mg", "Thing ² mg",
    "Thing 5% solution", "Thing 5 percent", "Thing 1/2 tablet", "Thing per 5 mg", "Thing 0 mg/0 mL", "Thing 1 mg/0 mL",
    "Thing 10 units/0.1 mL", "Thing 1e400 mg", "Thing " + "9" * 400 + " mg", "Thing 0.00001 mcg",
    "Thing 1000000 g", "(5 mg) thing", "250 mg", "Thing İU 5 İNH", "Thing 5 ML/ML", "Thing [5 mg] [iu]",
]

# on the edge of a rule: how many digits the log reads, and a word given once for several numbers
EDGES = [
    "Thing 123456789012 mg", "Thing 1234567890123 mg", "Thing 1.123456789012 mg", "Thing 1.1234567890123 mg",
    "Examplol 1/2/3 fancies", "Examplol 3/2/1 fancies", "Examplol 1.000,5/2 fancies", "Examplol 1.000,5-2 mg",
    "Examplol a1/2 fancies", "Examplol 1/2 " + "z" * 80,
    "Examplol 5 mg-5 mg-10 mg", "Examplol 5 mg-10 mg-10 mg", "Examplol 1/2 fancy", "Examplol 1 fancy", "Examplol 1 fancie", "Examplol 1 fancies",
]
# which stand: one whose strengths are all another's, and 40 and 41 different ones among which one gives none
POOLS = [
    ["Examplol 5 mg 2 %", "Examplol 5 mg", "Examplol 2 %"],
    *[[f"Examplol {k} mg" for k in range(1, n)] + ["Examplol"] for n in (40, 41)],
]


def lines():
    medications, med_log, _, _ = _meds.server()
    r = random.Random(1200)
    titles = list(HAND) + [_meds.title(r) for _ in range(500)]
    pieces = ["5", "10", "0.5", "2,000", "mg", "mcg", "g", "ml", "units", "%", "/", "-", "+", " ", " ", " ", "per", "x",
              "#", "(", ")", "tab", "day", "B12", "Examplol", "Fictivam", "½", ".", ",", "IU", "gm", "meq", "h"]
    titles += ["Examplol " + "".join(r.choice(pieces) for _ in range(r.randrange(2, 14))) for _ in range(900)]
    titles = list(dict.fromkeys(" ".join(t.split()) for t in titles))
    for t in titles:
        x = medications._strengths(t)
        yield _meds.line("strengths", [t], [[k, list(v)] for k, v in sorted(x.items())])
        yield _meds.line("said", [t], medications.strength_said({"title": t}))
        yield _meds.line("logged", [t], sorted(list(x) for x in med_log.strengths(t)))
    alike = {}
    for t in titles:
        alike.setdefault(medications.med_key(t), []).append(t)
    pools = [v for v in alike.values() if len(v) > 1]
    for _ in range(1500):
        pool = r.choice(pools)
        a, b = r.choice(pool), r.choice(pool)
        yield _meds.line("apart", [a, b], medications.apart(medications._strengths(a), medications._strengths(b)))
    for i in range(250):
        pool = r.choice(pools)
        n = r.choice([1, 2, 3, 5, 8, 45 if i % 10 == 0 else 4])
        listed = [[r.choice(pool), r.choice([None, None, None, 1, 2])] for _ in range(n)]
        spans = [{"title": t, **({"together": g} if g else {})} for t, g in listed]
        stand = {id(s) for s in medications.one_each(spans)}
        yield _meds.line("one_each", listed, [id(s) in stand for s in spans])
    for t in EDGES:
        x = medications._strengths(t)
        yield _meds.line("strengths", [t], [[k, list(v)] for k, v in sorted(x.items())])
        yield _meds.line("said", [t], medications.strength_said({"title": t}))
        yield _meds.line("logged", [t], sorted(list(x) for x in med_log.strengths(t)))
    for a in EDGES:
        for b in EDGES:
            yield _meds.line("apart", [a, b], medications.apart(medications._strengths(a), medications._strengths(b)))
    for pool in POOLS:
        spans = [{"title": t} for t in pool]
        stand = {id(s) for s in medications.one_each(spans)}
        yield _meds.line("one_each", [[t, None] for t in pool], [id(s) in stand for s in spans])
