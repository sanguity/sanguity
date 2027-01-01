"""What the tables records_strengths, records_spans and records_entries share: the server's medications.py with the day and
the edition given, and made-up medicines."""
import contextlib, json, os, random, sys
from datetime import date

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def server():
    """(medications, med_log, clock, config)"""
    if ROOT not in sys.path:
        sys.path.insert(0, ROOT)
    from server import clock, config, med_log, medications
    return medications, med_log, clock, config


@contextlib.contextmanager
def told(today="2026-11-15", phone=False):
    """The server's clock and edition as given"""
    _, _, clock, config = server()
    was = clock.today, config.PHONE
    clock.today, config.PHONE = (lambda: date.fromisoformat(today)), phone
    try:
        yield
    finally:
        clock.today, config.PHONE = was


def line(name, args, said):
    return "\t".join((name, json.dumps(args, separators=(",", ":")), json.dumps(said, separators=(",", ":"))))


NAMES = ["Examplol", "Fictivam", "Placebrin", "Vitamin B12", "Vitamin B6", "Vitamin D3", "Omega-3", "5-Fluorexample",
         "Potassium chloride", "Oral rehydration salts", "Insulin examplar U-100", "Amlodipine-benazepril",
         "Amlodipine", "Hydroco-apap", "Co Q10", "Sodium bicarbonate"]
DOSES = ["", "Take 1 tablet daily", "Take 2 tablets at night", "10 units every morning", "22 units at bedtime",
         "Take 1 tablet daily ", "TAKE 1 TABLET DAILY"]
STATUSES = ["", "", "", "Active", "active", "Completed", "Stopped", "stopped", "Discontinued", "On hold",
            "Active - on hold", "Expired", "No longer taking", "until finished", "Resumed after being paused",
            "still taking", "past", "d/c", "not yet started", "Taking: no", "Something else", "ended", "Ongoing",
            "Last on a visit's list 2026-03-01", "Last on a visit's list 2026-10-01",
            "last on a visit's list 2025-06-01", "Last on a visit's list soon"]
STRENGTHS = ["", "", "1 mg", "0.5 mg", "2 mg", "500 mcg", "1000 mcg", "1 g", "10 mg/5 mL", "100 units/mL", "0.05 %",
             "5-20 mg", "5 mg-benazepril 20 mg", "2½ mg", "1.000 mg", "1,000 mg", "2,5 mg", "40 mg/0.4 mL", "25 mcg/hr",
             "90 mcg/actuation", "x 2", "#60", "90 day supply", "1 mg (0.001 g)", "5", "IU 400", "400 [iu]",
             "2000 international units", "600 mg-400 IU", "50 mg per mL", "10 meq"]
FORMS = ["", "tablet", "capsule", "oral solution", "injection", "ER tablet", "patch"]


def title(r):
    return " ".join(x for x in (r.choice(NAMES), r.choice(STRENGTHS), r.choice(FORMS)) if x)
