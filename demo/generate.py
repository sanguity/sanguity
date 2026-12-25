#!/usr/bin/env python3
"""Generate a fictional demo dataset for Sanguity.

Everything here is made up: the patient, providers, insurer, values and documents. The dataset tells a
two-year story that exercises every tab: routine labs, a diagnosis, six treatment cycles with the usual
blood-count dips, one hospital stay, recovery with physical therapy, insurance claims, payments (from a spreadsheet,
a Firefly III export, an OFX download and a QIF file),
watch + smart-scale data, and home blood pressure and temperature readings.

Usage:  python3 -I demo/generate.py [OUT_DIR] [--end YYYY-MM-DD] [--big] [--unit-question]
        OUT_DIR defaults to www/ and receives data.json, settings.json, demo-profile.json (the demo profile's own
        settings: About this person, its emergency card, a key document, a symptom group), payments.csv (the Firefly III,
        OFX and QIF files are written in a temporary folder and not kept), watch/daily.json,
        files/demo-report.pdf and the other documents' PDFs (files/demo-*.pdf), and the profile's own parts' photos in
        journal/photos/ and insurance/ (all git-ignored). --watch DIR writes daily.json there instead (the Docker
        setup points it at the receiver's public folder). The same --end date always produces the same data, byte for byte.
        --big adds eight more years before the story (#201): about 5,000 lab results in 47 tests, 2,000 claims,
        1,000 small documents (files/big/), ten years of daily watch data and home readings, blood glucose, SpO2
        and the vitals taken at visits, for the performance budgets
        (docs/performance.md, tests/test_performance.py). Still fictional, still the same on every run.
        --unit-question adds, after everything else, one result in a unit Sanguity can't convert to its chart's, which
        Sources → Waiting for you asks about (#1671): the demo profile's (server/demo.py), not the setup build's.
"""
import csv, hashlib, json, math, os, random, struct, sys, tempfile, zlib
from datetime import date, datetime, timedelta

argv = sys.argv[1:]
WATCH_DIR, BIG = None, "--big" in argv
UNIT_ASK = "--unit-question" in argv
argv = [a for a in argv if a not in ("--big", "--unit-question")]
if "--watch" in argv:
    i = argv.index("--watch"); WATCH_DIR = argv[i + 1]; del argv[i:i + 2]
sys.argv = sys.argv[:1] + argv
args = [a for a in sys.argv[1:] if not a.startswith("--end")]
END = date.today()
for i, a in enumerate(sys.argv):
    if a.startswith("--end"):
        END = date.fromisoformat(a.split("=", 1)[1] if "=" in a else sys.argv[i + 1])
        if "=" not in a:
            args = [x for x in args if x != sys.argv[i + 1]]
OUT = args[0] if args else os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "www")

R = random.Random(END.toordinal())          # deterministic for a given end date
START = END - timedelta(days=730)
DX = START + timedelta(days=150)            # diagnosis
TX = DX + timedelta(days=21)                # first treatment cycle
CYCLES, CYCLE_DAYS = 6, 21
TX_END = TX + timedelta(days=CYCLES * CYCLE_DAYS)
STAY_CYCLE = 3                              # febrile-neutropenia admission during this cycle
FIRST = END - timedelta(days=3652) if BIG else START   # --big: ten years of records (#201)

CANCER = "Riverbend Cancer Center"
CLINIC = "Lakeside Family Medicine"
HOSPITAL = "Northfield General Hospital"
PT = "Stride Physical Therapy"
INSURER = "Example Health Plan"
ONC, PCP, THER = "Dr. Avery Lin", "Dr. Sam Okafor", "Jordan Reyes, PT"
PET_DOC = "demo:doc:pet-ct-end"   # the end-of-treatment PET/CT report's key, which demo-profile.json marks a key document


def at(d, h=9, m=0):
    return datetime(d.year, d.month, d.day, h, m).isoformat()


events, details, costs, payments = [], {}, [], []
eid = 0


def add(t, k, title, sub="", detail=None, end=None, **extra):
    global eid
    eid += 1
    e = {"id": eid, "t": t, "k": k, "title": title, "sub": sub}
    if end:
        e["end"] = end
    e.update({a: b for a, b in extra.items() if b not in (None, "", [], 0)})
    if detail:
        details[eid] = detail
    events.append(e)
    return eid


# ------------------------------------------------------------------ claims
claim_no = 7_000_000
oop_used = {}
ded_used = {}   # (#1163) the part of each year's shares that went to a $1,500 deductible, as an EOB file says it


def claim(d, prov, title, billed, cat, kind="medical", drug=None, denied=False, most=None):
    """Insurer pays ~45% of billed (network discount); you owe 20% coinsurance up to a $4,000 yearly max. A medical
    claim says how much of your share went to a $1,500 yearly deductible (#1163); a pharmacy fill doesn't say."""
    global claim_no
    claim_no += R.randint(3, 40)
    allowed = round(billed * R.uniform(0.42, 0.58), 2)
    yr = d.year
    if denied:
        paid = owe = 0.0
        status = "PROVIDER_DENIED"
    else:
        share = 0.0 if kind == "pharmacy" else round(allowed * 0.2, 2)
        share = min(share, max(0.0, 4000 - oop_used.get(yr, 0)))
        if kind == "pharmacy":
            share = 15.0
        share = share if most is None else min(share, most)   # (no random draw: the rest stays as it was)
        oop_used[yr] = oop_used.get(yr, 0) + share
        paid, owe, status = round(allowed - share, 2), round(share, 2), "PROCESSED"
    ded = None if kind == "pharmacy" else round(min(owe, max(0.0, 1500 - ded_used.get(yr, 0))), 2)   # (no random draw: the rest stays as it was)
    if ded is not None:
        ded_used[yr] = round(ded_used.get(yr, 0) + ded, 2)
    i = add(at(d, 12), "claim", title, f"{INSURER} · {prov}",
            {"type": "claim", "insurer": INSURER, "kind": kind, "provider": prov, "drug": drug, "claimId": f"EX{claim_no}",
             "status": status, "network": "IN_NETWORK", "billed": billed, "paid": paid, "owe": owe, **({"deductible": ded} if ded is not None else {}),
             "lines": [{"date": d.isoformat(), "desc": title, "code": "", "billed": billed,
                        **({"denied": ["Missing referral on file"]} if denied else {})}]})
    costs.append({"id": i, "d": d.isoformat(), "ins": INSURER, "billed": billed, "paid": paid, "owe": owe,
                  "status": status, "kind": kind, "cat": cat, "prov": prov, "title": title, **({"ded": ded} if ded is not None else {})})
    return owe


owed_bills = []   # (date, payee, amount) to be paid out of pocket later

# ------------------------------------------------------------------ labs
LABS = {   # name: (unit, panel, lo, hi, baseline, decimals)
    "Hemoglobin": ("g/dL", "CBC WITH DIFFERENTIAL", 13.5, 17.5, 15.1, 1),
    "Platelet Count": ("K/uL", "CBC WITH DIFFERENTIAL", 150, 400, 265, 0),
    "WBC": ("K/uL", "CBC WITH DIFFERENTIAL", 4.0, 11.0, 6.8, 1),
    "Automated Abs Neutrophil Cnt": ("K/uL", "CBC WITH DIFFERENTIAL", 1.8, 7.7, 4.1, 2),
    "Lymphocytes Absolute": ("K/uL", "CBC WITH DIFFERENTIAL", 1.0, 4.8, 1.9, 2),
    "Creatinine": ("mg/dL", "COMPREHENSIVE METABOLIC PANEL", 0.7, 1.3, 0.92, 2),
    "ALT": ("U/L", "COMPREHENSIVE METABOLIC PANEL", 7, 56, 24, 0),
    "AST": ("U/L", "COMPREHENSIVE METABOLIC PANEL", 10, 40, 22, 0),
    "Total Bilirubin": ("mg/dL", "COMPREHENSIVE METABOLIC PANEL", 0.1, 1.2, 0.6, 1),
    "Potassium, Blood": ("mmol/L", "COMPREHENSIVE METABOLIC PANEL", 3.5, 5.1, 4.2, 1),
    "Sodium, Blood": ("mmol/L", "COMPREHENSIVE METABOLIC PANEL", 136, 145, 140, 0),
    "Magnesium": ("mg/dL", "MAGNESIUM", 1.7, 2.2, 2.0, 1),
}
CORE = list(LABS)
CBC = [n for n, v in LABS.items() if v[1].startswith("CBC")]
CMP = [n for n, v in LABS.items() if v[1].startswith("COMP")]
series = {n: [] for n in LABS}


def lab_value(name, d):
    unit, panel, lo, hi, base, dec = LABS[name]
    v = base
    if d >= DX - timedelta(days=60):                      # a slow drift that prompted the work-up
        v *= {"Hemoglobin": 0.93, "Lymphocytes Absolute": 0.8}.get(name, 1)
    if TX <= d < TX_END + timedelta(days=28):
        k, day = divmod((d - TX).days, CYCLE_DAYS)
        nadir = math.exp(-((day - 10) / 3.5) ** 2) if k < CYCLES else 0
        depth = {"Automated Abs Neutrophil Cnt": 0.88, "WBC": 0.72, "Platelet Count": 0.55, "Lymphocytes Absolute": 0.6,
                 "Hemoglobin": 0.08}.get(name, 0)
        v *= 1 - depth * nadir
        if name == "Hemoglobin":
            v -= 0.32 * min(k, CYCLES)                    # cumulative anemia across cycles
        if name in ("ALT", "AST") and day in (6, 7, 8) and k in (1, 2, 4):
            v *= 2.7
        if name == "Magnesium":
            v *= 0.88
    elif d >= TX_END + timedelta(days=28):               # recovery over ~6 months
        frac = min(1, (d - TX_END).days / 180)
        if name == "Hemoglobin":
            v -= 1.9 * (1 - frac)
        if name in ("Lymphocytes Absolute", "Platelet Count"):
            v *= 0.75 + 0.25 * frac
    v *= R.gauss(1, 0.01 if name in ("Sodium, Blood", "Potassium, Blood") else 0.035)   # electrolytes are tightly regulated
    return round(v, dec) if dec else round(v)


def draw(d, names, h=8, inpatient=False):
    t = at(d, h, R.randint(0, 50))
    ids, abn, orders = [], 0, []
    for order in dict.fromkeys(v[1] for v in LABS.values()):   # one result per panel, in LABS' order
        members = [n for n in names if LABS[n][1] == order]
        if not members:
            continue
        rows, a = [], 0
        for n in members:
            unit, _, lo, hi, _, _ = LABS[n]
            v = lab_value(n, d)
            flag = "L" if v < lo else "H" if v > hi else ""
            a += bool(flag)
            rows.append([n, str(v), unit, f"{lo} - {hi}", flag])
            series[n].append([t, v, lo, hi, flag, str(v)])
        where = HOSPITAL if inpatient else CANCER if d >= DX - timedelta(days=14) else CLINIC
        prov = ONC if where != CLINIC else PCP
        det = {"type": "result", "order": order, "collected": t[:16].replace("T", " "), "resulted": t[:10],
               "provider": prov, "status": "Final", "specimen": "Blood", "lab": f"{where} Laboratory", "dx": [], "rows": rows,
               "report": [], "comments": []}
        ids.append(add(t, "labitem", order, f"{prov} · Final · {where}", det, abn=a, hidden=1))
        abn += a
        orders.append(order)
    nv = sum(len(details[i]["rows"]) for i in ids)   # the title counts the values, as the drawer's Results fact does (#458)
    add(t, "lab", f"{nv} lab result{'s' if nv != 1 else ''}", ", ".join(orders), {"type": "labday", "ids": ids}, abn=abn)
    if not inpatient:
        owed_bills.append((d, where, claim(d, where, "Laboratory tests", round(R.uniform(140, 420), 2), "Lab & pathology")))


draw_days = set()
d = START + timedelta(days=12)
while d < DX - timedelta(days=20):                      # routine, every ~2 months
    draw_days.add((d, "full"))
    d += timedelta(days=R.randint(50, 70))
for off in (-20, -6, 0):
    draw_days.add((DX + timedelta(days=off), "full"))
stay_start = TX + timedelta(days=(STAY_CYCLE - 1) * CYCLE_DAYS + 9)
stay_end = stay_start + timedelta(days=4)
for k in range(CYCLES):
    c0 = TX + timedelta(days=k * CYCLE_DAYS)
    for day in (0, 7, 10, 14):
        dd = c0 + timedelta(days=day)
        if not (stay_start <= dd <= stay_end):
            draw_days.add((dd, "full" if day in (0, 14) else "liver" if day == 7 else "cbc"))
d = TX_END + timedelta(days=14)
while d < END - timedelta(days=3):                      # follow-up: monthly, then every 2 months
    draw_days.add((d, "full"))
    d += timedelta(days=30 if d < TX_END + timedelta(days=200) else 60)
for dd, kind in sorted(draw_days):
    names = CORE if kind == "full" else CBC + ["ALT", "AST", "Total Bilirubin"] if kind == "liver" else CBC
    if kind == "full" and R.random() < 0.5:
        names = [n for n in names if n != "Magnesium"]
    draw(dd, names)
for i in range((stay_end - stay_start).days + 1):     # daily inpatient labs
    draw(stay_start + timedelta(days=i), CBC + ["Creatinine", "Potassium, Blood"], h=5, inpatient=True)

# ------------------------------------------------------------------ hospital stay
add(at(stay_start, 21, 40), "stay", f"Hospital stay · {HOSPITAL}", "Fever during low blood counts · admitted via emergency department",
    {"type": "stay", "discharge": True, "where": f"{HOSPITAL}, oncology unit", "how": "Admission record"},
    end=at(stay_end, 14, 10))
owed_bills.append((stay_end, HOSPITAL, claim(stay_end, HOSPITAL, "Inpatient stay, 5 days", 38450.00, "Hospital stay")))
owed_bills.append((stay_end, HOSPITAL, claim(stay_end, HOSPITAL, "Hospital physician care", 2210.00, "Hospital physician care")))


# ------------------------------------------------------------------ visits, procedures, imaging
def visit(d, title, who, where, dx="", note="", procs=(), cat="Doctor visits", billed=None, h=10, most=None):
    add(at(d, h, R.choice((0, 15, 30, 45))), "visit", title, f"{who} · {where}",
        {"type": "visit", "who": who, "where": where, "dx": dx, "src": "Demo data", "note": note, "procs": list(procs)})
    owed_bills.append((d, where, claim(d, where, title, billed or round(R.uniform(180, 420), 2), cat, most=most)))


def study(d, k, title, impression, where, billed, cat):
    t = at(d, 13, 20)
    add(t, k, title, f"{ONC} · Final · {where}",
        {"type": "result", "order": title, "collected": t[:16].replace("T", " "), "resulted": t[:10], "provider": ONC,
         "status": "Final", "lab": where, "dx": [], "rows": [], "report": [["impression", impression, 0]], "comments": []})
    owed_bills.append((d, where, claim(d, where, title, billed, cat)))


clinic_weights = []
w = 182.0
d = START + timedelta(days=10)
while d < DX - timedelta(days=30):
    visit(d, "Office visit", PCP, CLINIC, "Routine check-up")
    clinic_weights.append([at(d, 10), round(w + R.uniform(-1, 1), 1), CLINIC])
    d += timedelta(days=R.randint(110, 150))
visit(DX - timedelta(days=21), "Office visit", PCP, CLINIC, "Fatigue; low hemoglobin", "Referred to oncology for evaluation.")
visit(DX - timedelta(days=12), "New patient consultation", ONC, CANCER, "Lymph node enlargement", cat="Doctor visits", billed=640)
study(DX - timedelta(days=10), "imaging", "CT chest abdomen pelvis with contrast",
      "Enlarged lymph nodes in the chest and abdomen. No other abnormal findings. (Fictional demo report.)", HOSPITAL, 4120, "Imaging & tests")
study(DX - timedelta(days=5), "procedure", "Lymph node biopsy, core needle",
      "Specimen sent for pathology. Procedure tolerated well. (Fictional demo report.)", HOSPITAL, 6890, "Procedures")
study(DX, "study", "Surgical pathology report",
      "Findings consistent with Hodgkin lymphoma. (Fictional demo report.)", HOSPITAL, 1310, "Lab & pathology")
study(DX + timedelta(days=6), "imaging", "PET/CT skull base to mid thigh",
      "Increased uptake in chest and abdominal lymph nodes. Stage II. (Fictional demo report.)", HOSPITAL, 7450, "Imaging & tests")
study(DX + timedelta(days=13), "procedure", "Implanted port placement",
      "Right chest port placed without complication. (Fictional demo report.)", HOSPITAL, 5280, "Procedures")
for k in range(CYCLES):
    c0 = TX + timedelta(days=k * CYCLE_DAYS)
    visit(c0, f"Treatment visit, cycle {k + 1}", ONC, CANCER, "Hodgkin lymphoma", "Chemotherapy infusion given.",
          ("Chemotherapy infusion",), cat="Chemotherapy", billed=round(R.uniform(9800, 12400), 2), h=8)
study(TX + timedelta(days=2 * CYCLE_DAYS - 3), "imaging", "PET/CT interim",
      "Marked decrease in nodal uptake after two cycles. (Fictional demo report.)", HOSPITAL, 7450, "Imaging & tests")
study(TX_END + timedelta(days=21), "imaging", "PET/CT end of treatment",
      "No residual abnormal uptake. Complete metabolic response. (Fictional demo report.)", HOSPITAL, 7450, "Imaging & tests")
study(TX_END + timedelta(days=60), "procedure", "Implanted port removal",
      "Port removed without complication. (Fictional demo report.)", HOSPITAL, 2140, "Procedures")
d = TX_END + timedelta(days=28)
while d < END - timedelta(days=5):
    visit(d, "Follow-up visit", ONC, CANCER, "Hodgkin lymphoma, in remission")
    d += timedelta(days=90)
if END - timedelta(days=200) > TX_END:
    study(END - timedelta(days=150), "imaging", "CT chest abdomen pelvis with contrast",
          "No evidence of recurrent disease. (Fictional demo report.)", HOSPITAL, 4120, "Imaging & tests")
pt_start = TX_END + timedelta(days=35)                 # 8 weeks of twice-weekly PT (counts as workouts on Health)
for wk in range(8):
    for dd in (0, 3):
        visit(pt_start + timedelta(days=wk * 7 + dd), "Physical therapy session", THER, PT, "Deconditioning after treatment",
              cat="Physical therapy", billed=round(R.uniform(160, 240), 2), h=16)
# its share stays under the $23.80 pharmacy purchase below, whose shop shares a word with the clinic: Waiting for you would ask
# whether that paid part of it (server/look.py part_payments), on about four days in five
visit(END - timedelta(days=40), "Office visit", PCP, CLINIC, "Annual physical", most=20.0)
clinic_weights.append([at(END - timedelta(days=40), 10), 176.4, CLINIC])
claim(START + timedelta(days=200), CLINIC, "Office visit", 260.0, "Doctor visits", denied=True)

# ------------------------------------------------------------------ medications and pharmacy fills
MEDS = [("Ondansetron 8 mg tablet", "Take 1 tablet every 8 hours as needed for nausea", TX, TX_END),
        ("Allopurinol 300 mg tablet", "Take 1 tablet daily", TX - timedelta(days=2), TX + timedelta(days=42)),
        ("Acyclovir 400 mg tablet", "Take 1 tablet twice daily", TX, TX_END + timedelta(days=30))]
for name, instr, a, b in MEDS:
    add(at(a, 11), "med", name, f"{instr} · Active", {"type": "med", "instructions": instr, "status": "Active", "src": CANCER})
    f = a
    while f <= b:
        add(at(f, 17), "rx", name, "Pharmacy fill · 30-day supply")
        claim(f, "Corner Pharmacy", name, round(R.uniform(24, 160), 2), "Pharmacy", kind="pharmacy", drug=name)
        f += timedelta(days=30)

# ------------------------------------------------------------------ messages, letters, documents
for i, d in enumerate([DX - timedelta(days=11), DX + timedelta(days=2), TX + timedelta(days=9), stay_end + timedelta(days=3),
                       TX_END + timedelta(days=22), END - timedelta(days=60)]):
    msgs = [{"from": "You", "t": at(d, 19, 5), "body": ["Is there anything I should do before the biopsy?",
             "Thank you for calling with the results. What happens next?", "I have a low fever tonight, 100.2 F. Should I come in?",
             "Home now and feeling better. When is my next lab?", "Got the PET results in the portal - is this good news?",
             "Can I schedule my next scan closer to my follow-up?"][i], "att": []},
            {"from": f"{ONC} (care team)", "t": at(d + timedelta(days=1), 9, 40), "body": ["No food after midnight, and bring a list of your medicines.",
             "We'll meet next week to plan treatment. A nurse will call to schedule.", "Please go to the emergency department now and tell them you are on chemotherapy.",
             "Your next lab is Monday with your cycle visit.", "Yes - no remaining active disease. We'll keep checking every 3 months.",
             "Done - both are on the same morning now."][i], "att": []}]
    add(msgs[0]["t"], "message", ["Biopsy prep", "Next steps", "Fever", "After discharge", "PET results", "Scheduling"][i],
        f"{len(msgs)} messages", {"type": "conversation", "messages": msgs})
add(at(DX + timedelta(days=8), 15), "letter", "Treatment plan summary", CANCER,
    {"type": "letter", "html": "<h3>Treatment plan</h3><p>Six cycles of combination chemotherapy, every 21 days, with labs before each cycle.</p>"
                               "<p><i>This letter is fictional demo content.</i></p>"})
add(at(TX_END + timedelta(days=25), 15), "letter", "End of treatment letter", CANCER,
    {"type": "letter", "html": "<p>Congratulations on completing treatment. Follow-up visits are every three months for the first year.</p>"
                               "<p><i>This letter is fictional demo content.</i></p>"})
add(at(TX_END + timedelta(days=21), 16), "document", "PET/CT end of treatment (PDF)", HOSPITAL,
    {"type": "file", "ext": "pdf", "url": "files/demo-report.pdf"}, key=PET_DOC)   # a source key: the key document mark's
# encounters that weren't visits, and a visit titled by its billing code, as portals send them (#236): the app shows
# the first two as chart activity and gives the third a plain name. Last, and without drawing from R, so nothing else
# in the demo moves.
add(at(TX + timedelta(days=CYCLE_DAYS + 2), 11, 5), "visit", "Chart review", f"{ONC} · {CANCER}",
    {"type": "visit", "who": ONC, "where": CANCER, "dx": "", "src": "Demo data", "procs": [],
     "note": "Lab results reviewed before the next cycle; no visit took place."})
add(at(stay_start, 18, 10), "visit", "Telephone", f"Nurse line · {CANCER}",
    {"type": "visit", "who": "Nurse line", "where": CANCER, "dx": "Fever", "src": "Demo data", "procs": [],
     "note": "Called about a fever of 101.8 °F; advised to go to the emergency department."})
add(at(END - timedelta(days=100), 9, 30), "visit", "PR OFFICE/OUTPATIENT ESTABLISHED MOD MDM 30 MIN", f"{PCP} · {CLINIC}",
    {"type": "visit", "who": PCP, "where": CLINIC, "dx": "Follow-up", "src": "Demo data", "procs": [], "note": ""})

# ------------------------------------------------------------------ --big: eight more years before the story (#201)
# A record the size of a long-kept one, for the performance budgets: routine care every couple of weeks, with more
# tests than the story's, monthly prescriptions, claims for all of it, and a small PDF for each scanned document
BIG_DOCS = []   # (file name, title, date): written with the demo's PDF below
if BIG:
    EXTRA = {   # name: (unit, panel, lo, hi, baseline, decimals), all made up for the demo
        "Total Cholesterol": ("mg/dL", "LIPID PANEL", 125, 200, 182, 0), "LDL Cholesterol": ("mg/dL", "LIPID PANEL", 0, 100, 96, 0),
        "HDL Cholesterol": ("mg/dL", "LIPID PANEL", 40, 90, 52, 0), "Triglycerides": ("mg/dL", "LIPID PANEL", 0, 150, 118, 0),
        "Hemoglobin A1c": ("%", "HEMOGLOBIN A1C", 4.0, 5.6, 5.4, 1), "Glucose, Fasting": ("mg/dL", "GLUCOSE", 70, 99, 92, 0),
        "TSH": ("uIU/mL", "THYROID PANEL", 0.4, 4.5, 1.9, 2), "Free T4": ("ng/dL", "THYROID PANEL", 0.8, 1.8, 1.2, 2),
        "Vitamin D, 25-Hydroxy": ("ng/mL", "VITAMIN D", 30, 100, 34, 0), "Vitamin B12": ("pg/mL", "VITAMIN B12", 200, 900, 480, 0),
        "Ferritin": ("ng/mL", "IRON STUDIES", 30, 400, 120, 0), "Iron": ("ug/dL", "IRON STUDIES", 60, 170, 98, 0),
        "TIBC": ("ug/dL", "IRON STUDIES", 250, 450, 330, 0), "Transferrin Saturation": ("%", "IRON STUDIES", 20, 50, 30, 0),
        "Chloride, Blood": ("mmol/L", "BASIC METABOLIC PANEL", 98, 107, 102, 0), "CO2, Blood": ("mmol/L", "BASIC METABOLIC PANEL", 22, 29, 25, 0),
        "BUN": ("mg/dL", "BASIC METABOLIC PANEL", 7, 20, 14, 0), "Calcium": ("mg/dL", "BASIC METABOLIC PANEL", 8.6, 10.3, 9.4, 1),
        "eGFR": ("mL/min/1.73m2", "BASIC METABOLIC PANEL", 60, 120, 96, 0),
        "Albumin": ("g/dL", "HEPATIC PANEL", 3.5, 5.0, 4.3, 1), "Alkaline Phosphatase": ("U/L", "HEPATIC PANEL", 44, 147, 78, 0),
        "Total Protein": ("g/dL", "HEPATIC PANEL", 6.0, 8.3, 7.1, 1), "RBC": ("M/uL", "RED CELL INDICES", 4.5, 5.9, 5.1, 2),
        "Hematocrit": ("%", "RED CELL INDICES", 41, 53, 45, 1), "MCV": ("fL", "RED CELL INDICES", 80, 100, 89, 0),
        "MCH": ("pg", "RED CELL INDICES", 27, 33, 30, 1), "RDW": ("%", "RED CELL INDICES", 11.5, 14.5, 13.1, 1),
        "C-Reactive Protein": ("mg/L", "INFLAMMATION", 0, 5, 1.6, 1), "Sed Rate": ("mm/hr", "INFLAMMATION", 0, 20, 8, 0),
        "Uric Acid": ("mg/dL", "URIC ACID", 3.5, 7.2, 5.6, 1), "Phosphorus": ("mg/dL", "PHOSPHORUS", 2.5, 4.5, 3.4, 1),
        "PSA": ("ng/mL", "PSA", 0, 4, 0.9, 2), "LDH": ("U/L", "LDH", 140, 280, 190, 0),
        "Urine Specific Gravity": ("", "URINALYSIS", 1.005, 1.030, 1.018, 3), "Urine pH": ("", "URINALYSIS", 5.0, 8.0, 6.0, 1),
    }
    LABS.update(EXTRA)
    series.update({n: [] for n in EXTRA})
    ROUTINE = [n for n in EXTRA if EXTRA[n][1] in ("BASIC METABOLIC PANEL", "RED CELL INDICES")]
    OPTIONAL = [n for n in EXTRA if n not in ROUTINE]
    d = FIRST + timedelta(days=5)
    while d < START - timedelta(days=4):   # a draw every two weeks or so: the story's tests, the routine ones, and some others
        draw(d, CORE + ROUTINE + R.sample(OPTIONAL, R.randint(1, 6)))
        d += timedelta(days=R.randint(13, 19))
    d = FIRST + timedelta(days=9)
    while d < START:   # routine visits, about monthly
        visit(d, R.choice(("Office visit", "Office visit", "Follow-up visit", "Annual physical")), PCP, CLINIC,
              R.choice(("Routine check-up", "Blood pressure check", "Seasonal allergies", "Annual physical")))
        clinic_weights.append([at(d, 10), round(182 + R.uniform(-3, 3), 1), CLINIC])
        d += timedelta(days=R.randint(24, 40))
    for name, instr in (("Lisinopril 10 mg tablet", "Take 1 tablet daily"), ("Atorvastatin 20 mg tablet", "Take 1 tablet at bedtime"),
                        ("Cetirizine 10 mg tablet", "Take 1 tablet daily as needed")):
        add(at(FIRST + timedelta(days=20), 11), "med", name, f"{instr} · Active", {"type": "med", "instructions": instr, "status": "Active", "src": CLINIC})
        f = FIRST + timedelta(days=21)
        while f <= END:   # a fill every month, for ten years
            add(at(f, 17), "rx", name, "Pharmacy fill · 30-day supply")
            claim(f, "Corner Pharmacy", name, round(R.uniform(12, 60), 2), "Pharmacy", kind="pharmacy", drug=name)
            f += timedelta(days=30)
    OTHER = (("Dental cleaning", "Example Dental", "Dental"), ("Eye exam", "Clearview Eye Care", "Vision"),
             ("Physical therapy session", PT, "Physical therapy"), ("Urgent care visit", "Harbor Urgent Care", "Urgent care"),
             ("Chiropractic adjustment", "Spine & Joint Chiropractic", "Other care"), ("Office visit", CLINIC, "Doctor visits"))
    n_claims = len(costs)
    d = FIRST + timedelta(days=3)
    while n_claims < 2000:   # other care, until there are 2,000 claims in all
        title, prov, cat = R.choice(OTHER)
        owed_bills.append((d, prov, claim(d, prov, title, round(R.uniform(90, 480), 2), cat)))
        n_claims += 1
        d += timedelta(days=R.randint(2, 6))
        if d >= END:
            d = FIRST + timedelta(days=R.randint(1, 30))
    for i in range(1000):   # 1,000 scanned documents, a small PDF each
        d = FIRST + timedelta(days=i * 3640 // 1000 + R.randint(0, 2))
        title = R.choice(("Visit summary", "Lab report", "Referral letter", "Insurance statement", "Imaging report", "Discharge instructions"))
        name = f"doc-{i + 1:04d}.pdf"
        BIG_DOCS.append((name, title, d))
        add(at(d, 15), "document", f"{title} (PDF)", R.choice((CLINIC, HOSPITAL, CANCER)), {"type": "file", "ext": "pdf", "url": f"files/big/{name}"})
    for i in range(120):   # portal messages
        d = FIRST + timedelta(days=R.randint(0, (START - FIRST).days))
        msgs = [{"from": "You", "t": at(d, 19, 5), "body": "Can I get a refill before my next visit?", "att": []},
                {"from": f"{PCP} (care team)", "t": at(d + timedelta(days=1), 9, 40), "body": "Yes, it has been sent to your pharmacy.", "att": []}]
        add(msgs[0]["t"], "message", "Refill request", f"{len(msgs)} messages", {"type": "conversation", "messages": msgs})

# ------------------------------------------------------------------ the story's other documents (#1401)
# Scanned and downloaded papers for the documents' catalogue (OWN's docCatalog below): two letters from the insurer,
# the hospital stay's discharge papers, the treatment summary, a dental office's letter, two papers added lately
# that wait in the Inbox, and the appeal letter sent for the last visit's claim (#1673). Each a small PDF of its own (written with the demo's PDF below) under a source key, so its
# catalogue row finds it. Fixed days, never drawn from R, and added after --big's records, so no other record's id moves.
DEMO_DOC = "demo:doc:"
DENTAL = "Example Dental"   # (the payments file's dental premiums are paid to it too)
STORY_DOCS = [   # (key, when, title, sub, file name, its page's lines)
    ("prior-auth", at(TX - timedelta(days=6), 14), "Prior authorization approved (PDF)", INSURER, "demo-prior-auth.pdf",
     [f"{INSURER} - Prior authorization", "Status: approved", f"Requested by: {CANCER}"]),
    ("eob-stay", at(stay_end + timedelta(days=30), 14), "Explanation of benefits, hospital stay (PDF)", INSURER, "demo-eob-stay.pdf",
     [f"{INSURER} - Explanation of benefits", f"Provider: {HOSPITAL}", "This is not a bill."]),
    ("discharge", at(stay_end, 13), "Discharge papers (PDF)", HOSPITAL, "demo-discharge.pdf",
     [f"{HOSPITAL} - Discharge papers", f"Admitted: {stay_start.isoformat()}     Discharged: {stay_end.isoformat()}"]),
    ("treatment-summary", at(TX_END + timedelta(days=28), 15), "Treatment summary (PDF)", CANCER, "demo-treatment-summary.pdf",
     [f"{CANCER} - Treatment summary", f"Six cycles completed {TX_END.isoformat()}", f"Prepared by: {ONC}"]),
    ("dental", at(END - timedelta(days=75), 10), "Dental cleaning visit (PDF)", DENTAL, "demo-dental.pdf",
     [f"{DENTAL} - Visit letter", f"Routine cleaning on {(END - timedelta(days=75)).isoformat()}"]),
    ("requisition", at(END - timedelta(days=9), 18), "Lab requisition, scanned (PDF)", CLINIC, "demo-requisition.pdf",
     [f"{CLINIC} - Lab requisition", f"Ordered by: {PCP}"]),
    ("pharmacy-receipt", at(END - timedelta(days=4), 19), "Pharmacy receipt (PDF)", "Lakeside Pharmacy", "demo-pharmacy-receipt.pdf",
     ["Lakeside Pharmacy - Receipt", "Paid with: HSA card"]),
    ("appeal-letter", at(END - timedelta(days=35), 19), "Appeal letter (PDF)", INSURER, "demo-appeal-letter.pdf",   # (#1673)
     [f"{INSURER} - Appeal of a claim", "First appeal, sent by post", "Plan's reference: EX-AP-2207"]),
]
for key, t, title, sub, name, _ in STORY_DOCS:
    add(t, "document", title, sub, {"type": "file", "ext": "pdf", "url": f"files/{name}"}, key=DEMO_DOC + key)
# (documents 3b, #1766) two links a person made (OWN's docLinks below): the treatment summary to the first follow-up
# visit, the day it was taken there, and the insurer's explanation of benefits for the hospital stay to the stay's bill
# typed in on Costs, and the appeal letter to its appeal (#1673); the links Sanguity makes from the records (each
# document's own record) stay as they are, none hidden. (The pharmacy receipt has no record of its own to go with beside the one it came with: none is linked.)


def content_key(e):   # the key a record with no source key is found by, as server/edits.py content_key() works it out
    fields = (e["k"], str(e["t"])[:16], e["title"])
    return "build:h:" + hashlib.sha256("\x1f".join(str(f).strip().lower() for f in fields).encode("utf-8")).hexdigest()[:16]


FIRST_FOLLOWUP = next(e for e in events if e["k"] == "visit" and e["title"] == "Follow-up visit" and e["sub"].startswith(ONC)
                      and e["t"][:10] == (TX_END + timedelta(days=28)).isoformat())

# ------------------------------------------------------------------ out-of-pocket payments
# (#1163) as a payments spreadsheet the person downloaded and uploaded (server/importers/payments_csv.py), not a bank
# feed: Date, Paid to, Amount, Paid with, For, Memo, written beside data.json as payments.csv and read back by that
# importer, so the payments are its (keyed payments-csv:..., "From a payments file you uploaded" on Costs); (#1164,
# finance 6) plus two pharmacy copays from a Firefly III export, a pharmacy purchase from an OFX download and an eye exam
# from a QIF file, read through their own importers in a temporary folder (never written into OUT) and appended.
rows = []
m = date(FIRST.year, FIRST.month, 1)
while m <= END:
    rows.append((m.replace(day=3).isoformat(), INSURER, 186.0, "Card", "Health insurance premiums", "Monthly premium"))
    rows.append((m.replace(day=3).isoformat(), "Example Dental", 21.5, "Card", "Dental insurance premiums", "Monthly premium"))
    m = date(m.year + (m.month == 12), m.month % 12 + 1, 1)
for d, payee, amt in owed_bills:
    if amt > 0 and d + timedelta(days=45) <= END:
        rows.append(((d + timedelta(days=R.randint(28, 45))).isoformat(), payee, amt, "HSA card", "Medical bills", "Statement payment"))
rows.sort(key=lambda r: r[0])
os.makedirs(OUT, exist_ok=True)
with open(os.path.join(OUT, "payments.csv"), "w", encoding="utf-8", newline="") as f:
    f.write("Date,Paid to,Amount,Paid with,For,Memo\r\n" + "".join(
        ",".join([d, '"' + p.replace('"', '""') + '"', f"{a:.2f}", w, g, memo]) + "\r\n" for d, p, a, w, g, memo in rows))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from server.importers import payments_csv, payments_firefly, payments_ofx, payments_qif   # noqa: E402  (standard library only, as build.py imports them)
payments = payments_csv.parse({"payments.csv": os.path.join(OUT, "payments.csv")})["data"]["outOfPocket"]["payments"]
# (#1671) One duplicate statement payment, marked with another export source (via: "2") so Costs counts it once while
# Sources -> Waiting for you lists it under Possibly the same (kept before firefly/ofx/qif, so the tail order stays fixed).
_dup_src = next(p for p in reversed(payments) if p["payee"] == CLINIC and p["group"] == "Medical bills")
payments.append({**_dup_src, "key": "payments-csv:demo:dup", "via": "2"})

FF_HEADER = ["user_id", "group_id", "journal_id", "created_at", "updated_at", "group_title", "type", "amount", "foreign_amount",
             "currency_code", "foreign_currency_code", "description", "date", "source_name", "source_iban", "source_type",
             "destination_name", "destination_iban", "destination_type", "reconciled", "category", "budget", "bill", "tags",
             "notes", "sepa_cc", "sepa_ct_op", "sepa_ct_id", "sepa_db", "sepa_country", "sepa_ep", "sepa_ci", "sepa_batch_id",
             "external_url", "interest_date", "book_date", "process_date", "due_date", "payment_date", "invoice_date",
             "recurrence_id", "internal_reference", "bunq_payment_id", "import_hash", "import_hash_v2", "external_id",
             "original_source", "recurrence_total", "recurrence_count", "recurrence_date"]
OFX_HEAD = ("OFXHEADER:100\nDATA:OFXSGML\nVERSION:102\nSECURITY:NONE\nENCODING:USASCII\nCHARSET:1252\n"
            "COMPRESSION:NONE\nOLDFILEUID:NONE\nNEWFILEUID:NONE\n\n")
RX = sorted((c for c in costs if c["kind"] == "pharmacy" and c["owe"] == 15.0 and c["d"] <= END.isoformat()), key=lambda c: c["d"])[-2:]
with tempfile.TemporaryDirectory() as tmp:
    ff_path = os.path.join(tmp, "firefly.csv")
    def _ff_row(group, journal, d, amt, desc, dest, cat):
        r = ["1", str(group), str(journal), f"{d}T12:00:00-05:00", f"{d}T12:00:00-05:00", "", "Withdrawal", amt, "", "USD", "",
             desc, f"{d}T12:00:00-05:00", "HSA card", "", "Asset account", dest, "", "Expense account", "false", cat, "Health"]
        return r + [""] * (49 - len(r))
    with open(ff_path, "w", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow(FF_HEADER)
        for n, c in enumerate(RX):
            w.writerow(_ff_row(9101 + n, 9201 + n, c["d"], "15.00", "Prescription copay", "Corner Pharmacy", "Medical"))
        w.writerow(_ff_row(9199, 9299, (END - timedelta(days=6)).isoformat(), "54.10", "Groceries", "Harbor Market", "Groceries"))
    firefly = payments_firefly.parse({"firefly.csv": ff_path},
                                     choose={"categories": ["Medical"], "tags": [], "budgets": [], "deposits": True})["data"]["outOfPocket"]["payments"]

    ofx_path = os.path.join(tmp, "card.ofx")
    with open(ofx_path, "w", encoding="utf-8") as f:
        f.write(OFX_HEAD
                + "<OFX><CREDITCARDMSGSRSV1><CCSTMTTRNRS><TRNUID>1<STATUS><CODE>0<SEVERITY>INFO</STATUS>"
                + "<CCSTMTRS><CURDEF>USD<CCACCTFROM><ACCTID>000099990921</CCACCTFROM><BANKTRANLIST>"
                + f"<STMTTRN><TRNTYPE>POS<DTPOSTED>{(END - timedelta(days=4)).strftime('%Y%m%d')}<TRNAMT>-23.80<FITID>DEMO0001<NAME>LAKESIDE PHARMACY<MEMO>Over-the-counter purchase</STMTTRN>"
                + f"<STMTTRN><TRNTYPE>POS<DTPOSTED>{(END - timedelta(days=5)).strftime('%Y%m%d')}<TRNAMT>-54.10<FITID>DEMO0002<NAME>HARBOR MARKET<MEMO>Groceries</STMTTRN>"
                + "</BANKTRANLIST></CCSTMTRS></CCSTMTTRNRS></CREDITCARDMSGSRSV1></OFX>")
    ofx = payments_ofx.parse({"card.ofx": ofx_path}, choose={"whole": [], "words": ["pharmacy"], "codes": False})["data"]["outOfPocket"]["payments"]

    qif_path = os.path.join(tmp, "card.qif")
    with open(qif_path, "w", encoding="utf-8") as f:
        f.write("!Type:CCard\n"
                + f"D{(END - timedelta(days=20)).isoformat()}\nT-60.00\nPNorthfield Vision Center\nMEye exam\nLMedical:Vision\n^\n"
                + f"D{(END - timedelta(days=19)).isoformat()}\nT-54.10\nPHarbor Market\nLGroceries\n^\n")
    qif = payments_qif.parse({"card.qif": qif_path}, choose={"categories": ["Medical"]})["data"]["outOfPocket"]["payments"]
payments += firefly + ofx + qif

# ------------------------------------------------------------------ upcoming and problems
upcoming = [{"t": (END + timedelta(days=12)).isoformat(), "title": "Follow-up visit", "who": ONC, "where": CANCER, "dx": "", "procs": []},
            {"t": (END + timedelta(days=12)).isoformat(), "title": "Lab draw", "who": ONC, "where": CANCER, "dx": "", "procs": []},
            {"t": (END + timedelta(days=95)).isoformat(), "title": "CT chest abdomen pelvis", "who": ONC, "where": HOSPITAL, "dx": "", "procs": []}]
problems = [{"name": "Hodgkin lymphoma, in remission", "type": "Diagnosis", "date": DX.isoformat(), "status": "Active", "src": CANCER},
            {"name": "Anemia", "type": "Diagnosis", "date": (DX - timedelta(days=21)).isoformat(), "status": "Resolved", "src": CLINIC},
            # (#1373) an allergy for the visit summary's Allergies, as the importers write one (common.allergy); the
            # emergency card's typed "Penicillin: rash" says the same
            {"name": "Allergy: Penicillin (Rash)", "type": "Allergy", "date": (DX - timedelta(days=900)).isoformat(), "status": "Active",
             "src": CLINIC, "substance": "Penicillin", "reactions": ["Rash"], "severity": "Mild"}]
# family history (#1134), as the clinic's records say it (importers/common.family_member's shape)
family = [{"relation": "Mother", "code": "MTH", "conditions": [{"name": "Hypothyroidism", "onset": "45"}], "deceased": False,
           "src": CLINIC, "key": "demo:family:mother"},
          {"relation": "Maternal grandfather", "code": "MGRFTH", "deceased": True, "deathAge": "71", "src": CLINIC,
           "conditions": [{"name": "Non-Hodgkin lymphoma", "onset": "68", "death": True}], "key": "demo:family:grandfather"}]

# ------------------------------------------------------------------ watch + smart scale (from a month before diagnosis)
wstart = FIRST if BIG else max(START, DX - timedelta(days=30))
met = {k: {} for k in ("steps", "hr_rest", "hr_avg", "hr_min", "hr_max", "hrv", "sleep_h", "sleep_deep_min", "sleep_rem_min",
                       "sleep_light_min", "weight", "body_fat", "lean_mass", "bmr")}
exercise = []
d = wstart
while d <= END:
    k = d.isoformat()
    tired = 0.0
    if TX <= d < TX_END:
        day = (d - TX).days % CYCLE_DAYS
        tired = 0.55 + 0.3 * math.exp(-((day - 4) / 3) ** 2)
    elif TX_END <= d < TX_END + timedelta(days=150):
        tired = 0.5 * (1 - (d - TX_END).days / 150)
    if stay_start <= d <= stay_end:
        tired = 1
    if R.random() < 0.96:                               # a few days without the watch
        met["steps"][k] = max(300, round(R.gauss(8200, 2100) * (1 - 0.7 * tired) * (0.8 if d.weekday() >= 5 else 1)))
        rest = R.gauss(58, 2) + 12 * tired
        met["hr_rest"][k], met["hr_avg"][k] = round(rest), round(rest + R.gauss(13, 2))
        met["hr_min"][k], met["hr_max"][k] = round(rest - R.uniform(4, 8)), round(rest + R.uniform(55, 85) * (1 - 0.4 * tired))
        met["hrv"][k] = round(max(12, R.gauss(46, 6) - 18 * tired))
        sl = max(4.2, R.gauss(7.1, 0.6) + 0.6 * tired)
        deep, rem = sl * R.uniform(0.13, 0.2), sl * R.uniform(0.18, 0.24)
        met["sleep_h"][k] = round(sl, 2)
        met["sleep_deep_min"][k], met["sleep_rem_min"][k] = round(deep * 60), round(rem * 60)
        met["sleep_light_min"][k] = round((sl - deep - rem) * 60)
    target = 182 - (9 if d >= TX else 0) * min(1, max(0, (d - TX).days) / 120) + (4 * min(1, max(0, (d - TX_END).days) / 200) if d >= TX_END else 0)
    if R.random() < 0.45:                               # scale every 2-3 days
        wt = round(target + R.gauss(0, 0.7), 1)
        met["weight"][k], met["body_fat"][k] = wt, round(23.5 + (wt - 176) * 0.35 + R.gauss(0, 0.4), 1)
        met["lean_mass"][k], met["bmr"][k] = round(wt * (1 - met["body_fat"][k] / 100), 1), round(1650 + (wt - 176) * 9)
    if tired < 0.3 and R.random() < 0.3:
        kind = R.choice(("walking", "walking", "biking", "strength_training"))
        mins = R.randint(25, 70)
        s = datetime(d.year, d.month, d.day, R.choice((7, 12, 18)), 0)
        exercise.append({"start": s.isoformat() + "+00:00", "end": (s + timedelta(minutes=mins)).isoformat() + "+00:00",
                         "name": kind, "kind": kind, "minutes": mins})
    d += timedelta(days=1)
META = {"steps": ("Steps", "steps", "Activity"), "hr_rest": ("Resting heart rate", "bpm", "Heart"),
        "hr_avg": ("Heart rate, daily average", "bpm", "Heart"), "hr_min": ("Heart rate, daily low", "bpm", "Heart"),
        "hr_max": ("Heart rate, daily high", "bpm", "Heart"), "hrv": ("HRV (RMSSD)", "ms", "Heart"),
        "sleep_h": ("Sleep", "hours", "Sleep"), "sleep_deep_min": ("Deep sleep", "min", "Sleep"),
        "sleep_rem_min": ("REM sleep", "min", "Sleep"), "sleep_light_min": ("Light sleep", "min", "Sleep"),
        "weight": ("Weight", "lb", "Body"), "body_fat": ("Body fat", "%", "Body"), "lean_mass": ("Lean mass", "lb", "Body"),
        "bmr": ("Basal metabolic rate", "kcal/day", "Body")}
watch = {"updated": at(END, 7), "tz": "America/New_York", "last_payload": at(END, 6, 55),
         "metrics": [{"key": k, "name": META[k][0], "unit": META[k][1], "group": META[k][2], "pts": sorted(met[k].items())} for k in META],
         "exercise": exercise}
if BIG:   # blood glucose (#181), in the shape server/glucose.py writes: a meter most mornings, and a CGM worn for four weeks
    GR = random.Random(END.toordinal() + 181)   # a generator of its own, so the rest of --big is unchanged
    glu = {k: {} for k in ("meter", "avg", "min", "max", "n", "hours", "lt54", "lt70", "in", "gt180")}
    for n in range(3 * 365):   # the three years before the story: a finger-stick on two mornings in three
        d = START - timedelta(days=3 * 365 - n)
        if GR.random() < 0.67:
            glu["meter"][f"{d.isoformat()}T07:{GR.randint(0, 50):02d}"] = GR.randint(84, 126)
    for run in range(12):   # four times a year, a CGM for 28 days, now and then with a gap in its readings
        for n in range(28):
            k = (START - timedelta(days=3 * 365 - run * 91 - n)).isoformat()
            gap = GR.random() < 0.1
            avg, lt70, gt180 = GR.gauss(118, 7), max(0, GR.gauss(1.5, 1.2)), max(0, GR.gauss(6, 4))
            glu["avg"][k], glu["min"][k], glu["max"][k] = round(avg, 1), round(avg - GR.uniform(32, 60)), round(avg + GR.uniform(55, 95))
            glu["n"][k], glu["hours"][k] = (216, 18) if gap else (288, 24)
            glu["lt54"][k], glu["lt70"][k], glu["gt180"][k] = round(lt70 * GR.uniform(0, 0.2), 1), round(lt70, 1), round(gt180, 1)
            glu["in"][k] = round(100 - glu["lt70"][k] - glu["gt180"][k], 1)
    # each CGM day's hours (#303), as glucose.summary keeps them: a count and five percentiles an hour, meals bringing
    # peaks, inside the day's low and high; a day with a gap none from 1 to 7 AM. A generator of their own, so the
    # days above are unchanged
    GH, peak = random.Random(END.toordinal() + 303), lambda h: sum(k * math.exp(-((h - m) / 1.1) ** 2) for m, k in ((8.2, 50), (13, 38), (19.4, 62)))
    curve = [peak(h + .5) for h in range(24)]
    glu["hourly"] = {}
    for k, avg in glu["avg"].items():
        flat = []
        for h in range(24):
            if glu["hours"][k] == 18 and 1 <= h < 7:
                flat.append(0)
                continue
            med, a, b = avg + curve[h] - sum(curve) / 24 + GH.gauss(0, 4), GH.uniform(6, 12), GH.uniform(18, 32)
            ps = [med - b, med - a, med, med + a * GH.uniform(1, 1.4), med + b * GH.uniform(1, 1.5)]
            flat += [12, *sorted(round(min(glu["max"][k], max(glu["min"][k], v))) for v in ps)]
        glu["hourly"][k] = flat
    GMETA = {"meter": ("Blood glucose, meter readings", "mg/dL"), "avg": ("Blood glucose, daily average (CGM)", "mg/dL"),
             "min": ("Blood glucose, daily low (CGM)", "mg/dL"), "max": ("Blood glucose, daily high (CGM)", "mg/dL"),
             "n": ("CGM readings", "readings"), "hours": ("CGM hours with readings", "hours"),
             "lt54": ("CGM readings below 54 mg/dL", "%"), "lt70": ("CGM readings below 70 mg/dL (below 54 included)", "%"),
             "in": ("CGM readings 70–180 mg/dL", "%"), "gt180": ("CGM readings above 180 mg/dL", "%"),
             "hourly": ("CGM readings by hour of the day: how many, and their 5th, 25th, 50th, 75th and 95th percentiles", "mg/dL")}
    watch["metrics"] += [{"key": "glucose_" + k, "name": GMETA[k][0], "unit": GMETA[k][1], "group": "Glucose", "pts": sorted(glu[k].items())} for k in GMETA]

# ---- blood pressure at home (#180), from the watch's first day: --big's alone until #1769, the regular demo's too since.
# A generator of its own, so nothing above changes
from zoneinfo import ZoneInfo
RB, NY, UTC = random.Random(END.toordinal() + 180), ZoneInfo("America/New_York"), ZoneInfo("UTC")
LAST = datetime(END.year, END.month, END.day, 6, 55, tzinfo=NY)   # the watch's last upload: no reading after it (drawn all the same)
bp, days = [], {}
d = wstart
while d <= END:
    for h in (7, 21):   # a cuff at home: some mornings, fewer evenings
        if RB.random() < (0.3 if h == 7 else 0.08):
            t = datetime(d.year, d.month, d.day, h, RB.randint(0, 59), tzinfo=NY)
            s, di = round(RB.gauss(126, 6)), round(RB.gauss(80, 4))
            row = [t.astimezone(UTC).isoformat(), s, di, round(RB.gauss(68, 5)) if RB.random() < 0.8 else None, "Fictional Cuff", "Health Connect"]
            if t <= LAST:
                bp.append(row)
                days.setdefault(d.isoformat(), []).append((s, di))
    d += timedelta(days=1)
watch["bp_readings"] = bp
for k, name, f in (("bp_sys", "systolic, daily average", lambda x: sum(s for s, _ in x) / len(x)),
                   ("bp_dia", "diastolic, daily average", lambda x: sum(di for _, di in x) / len(x)),
                   ("bp_sys_max", "systolic, daily highest", lambda x: max(s for s, _ in x)),
                   ("bp_dia_max", "diastolic, daily highest", lambda x: max(di for _, di in x))):
    watch["metrics"].append({"key": k, "name": "Blood pressure, " + name, "unit": "mmHg", "group": "Blood pressure",
                             "pts": [[day, round(f(x), 2)] for day, x in sorted(days.items())]})
watch["metrics"].append({"key": "bp_n", "name": "Blood pressure readings", "unit": "readings", "group": "Blood pressure",
                         "pts": [[day, len(x)] for day, x in sorted(days.items())]})
VITALS = []   # --big: the vitals taken at visits, as lab series (below)
visits = [t for t, _, org in clinic_weights if org == CLINIC]
if BIG:   # blood pressure at visits, drawn after the home readings as before #1769
    for name, loinc, mu in (("Blood pressure, systolic", "8480-6", 130), ("Blood pressure, diastolic", "8462-4", 83)):
        pts = [[t, v, None, None, "", str(v)] for t in visits for v in [round(RB.gauss(mu, 6))]]
        VITALS.append({"name": name, "unit": "mmHg", "panel": "Vitals", "loinc": loinc, "key": f"loinc:{loinc}", "n": len(pts), "pts": pts, "txt": []})
# ---- body temperature (#184), from the watch's first day (the regular demo's too since #1769): a thermometer during a
# few colds a year, and the fever the hospital stay began with (fixed values, never drawn: nothing else moves)
RT, temps, tdays = random.Random(END.toordinal() + 184), [], {}
d = wstart
while d <= END:
    if RT.random() < 3 / 365:   # a cold: a few days of readings, morning and evening
        for k in range(RT.randint(2, 5)):
            for h in (8, 20):
                t = datetime.combine(d + timedelta(days=k), datetime.min.time()).replace(hour=h, minute=RT.randint(0, 59), tzinfo=NY)
                c = round(RT.gauss(37.6 if k < 2 else 37.0, 0.3), 1)
                if t <= LAST:   # a cold begun lately: its days still to come left out
                    temps.append([t.astimezone(UTC).isoformat(), c, "Fictional Thermometer", "Health Connect"])
                    tdays.setdefault(t.date().isoformat(), []).append(c)
        d += timedelta(days=6)
    d += timedelta(days=1)
# the fever at home on the evening of the admission (21:40, by the emergency department), then a few normal days after
for day, h, m, c in ((0, 14, 5, 37.8), (0, 17, 40, 38.4), (0, 20, 55, 38.9),
                     (4, 20, 30, 37.3), (5, 8, 10, 37.0), (5, 20, 15, 36.9), (6, 8, 5, 36.8), (6, 20, 20, 36.8)):
    t = datetime.combine(stay_start + timedelta(days=day), datetime.min.time()).replace(hour=h, minute=m, tzinfo=NY)
    temps.append([t.astimezone(UTC).isoformat(), c, "Fictional Thermometer", "Health Connect"])
    tdays.setdefault(t.date().isoformat(), []).append(c)
temps.sort()
watch["temp_readings"] = temps
watch["metrics"] += [{"key": "body_temp", "name": "Body temperature, daily average", "unit": "°C", "group": "Body temperature",
                      "pts": [[day, round(sum(x) / len(x), 2)] for day, x in sorted(tdays.items())]},
                     {"key": "body_temp_max", "name": "Body temperature, daily highest", "unit": "°C", "group": "Body temperature",
                      "pts": [[day, max(x)] for day, x in sorted(tdays.items())]}]
if BIG:   # ---- --big: blood oxygen (#184), a watch's each night for the last three years; at visits, temperature and oxygen
    ox = [(day, round(RT.gauss(96.4, 0.8), 1), round(RT.gauss(93.5, 1.2), 1)) for day in
          (d0.isoformat() for d0 in (END - timedelta(days=i) for i in range(3 * 365, -1, -1)))]
    watch["metrics"] += [{"key": "spo2_avg", "name": "SpO2, daily average", "unit": "%", "group": "Oxygen & breathing", "pts": [[x, a] for x, a, _ in ox]},
                         {"key": "spo2_min", "name": "SpO2, daily low", "unit": "%", "group": "Oxygen & breathing", "pts": [[x, min(a, lo)] for x, a, lo in ox]}]
    for name, loinc, unit, mu, sd in (("Temperature", "8310-5", "°F", 98.2, 0.4), ("SpO2 (clinic)", "59408-5", "%", 97.5, 0.8)):
        pts = [[t, v, None, None, "", str(v)] for t in visits for v in [round(RT.gauss(mu, sd), 1)]]
        VITALS.append({"name": name, "unit": unit, "panel": "Vitals", "loinc": loinc, "key": f"loinc:{loinc}", "n": len(pts), "pts": pts, "txt": []})


# ------------------------------------------------------------------ demo PDF (two plain pages)
def pdf(path, pages):
    objs = ["<< /Type /Catalog /Pages 2 0 R >>", f"<< /Type /Pages /Kids [{' '.join(f'{3 + 2 * i} 0 R' for i in range(len(pages)))}] /Count {len(pages)} >>"]
    font = 3 + 2 * len(pages)
    for i, lines in enumerate(pages):
        body = "BT /F1 12 Tf 72 720 Td 16 TL " + " ".join(f"({l.replace('(', '[').replace(')', ']')}) '" for l in lines) + " ET"
        objs += [f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents {4 + 2 * i} 0 R /Resources << /Font << /F1 {font} 0 R >> >> >>",
                 f"<< /Length {len(body)} >>\nstream\n{body}\nendstream"]
    objs.append("<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>")
    out, offs = "%PDF-1.4\n", []
    for i, o in enumerate(objs):
        offs.append(len(out))
        out += f"{i + 1} 0 obj\n{o}\nendobj\n"
    x = len(out)
    out += f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n" + "".join(f"{o:010d} 00000 n \n" for o in offs)
    out += f"trailer\n<< /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{x}\n%%EOF\n"
    with open(path + ".tmp", "w", encoding="latin-1") as f:
        f.write(out)
    os.replace(path + ".tmp", path)


# ------------------------------------------------------------------ a schedule and four weeks of logged doses (#1286)
# The current medications' schedule lines and the doses logged against them, as an export's data.json lists them
# ("reminders" and "doses", server/export.py), so Today, the lane and the drawer have something to show. They are the
# profile's own, not the import's: server/demo.py puts them back (export.restore). Acyclovir twice a day, Allopurinol
# once, Ondansetron As needed; doses from four weeks before END to the day before, mostly taken, a few late, two
# skipped. Each day draws from its own generator, not R, so nothing else in the demo moves. When each was logged ("at")
# is the dose's own wall-clock time kept as if it were UTC: the demo has no time zone of its own (its lines' "tz" is
# empty, so they follow the viewer's), and the same entry by the same person at the same moment isn't added twice.
# DOSE_BY is server/demo.py's DEMO_BY: a setup build that is the demo replaces the entries by it on each start.
DOSE_FROM, DOSE_BY, EVERY_DAY = END - timedelta(days=28), "demo", ["mo", "tu", "we", "th", "fr", "sa", "su"]
TABLET = {"amount": 1, "unit": "tablet"}
SCHEDULE = [("Acyclovir 400 mg tablet", ["08:00", "20:00"]), ("Allopurinol 300 mg tablet", ["08:00"])]


def stamp(t):   # a wall-clock time, as if UTC, as the whole seconds a logged entry keeps for when it was written
    return int((t - datetime(1970, 1, 1)).total_seconds())


set_on = stamp(datetime(DOSE_FROM.year, DOSE_FROM.month, DOSE_FROM.day, 7, 30))
reminders = [{"med": name.split()[0].lower(), "name": name, "times": times, "amounts": [TABLET] * len(times), "days": EVERY_DAY,
              "from": DOSE_FROM.isoformat(), "until": None, "tz": "", "on": True, "paused": False, "by": DOSE_BY, "at": set_on}
             for name, times in SCHEDULE]
reminders.append({"med": "ondansetron", "name": "Ondansetron 8 mg tablet", "times": [], "amounts": [], "days": EVERY_DAY,
                  "from": DOSE_FROM.isoformat(), "until": None, "tz": "", "asneeded": True, "dose": TABLET, "on": False,
                  "paused": False, "by": DOSE_BY, "at": set_on})
doses = []
skipped = {END - timedelta(days=19), END - timedelta(days=6)}   # an evening dose of Acyclovir each
for i in range(28):
    d = DOSE_FROM + timedelta(days=i)
    RD = random.Random(d.toordinal() * 31 + 1286)
    for name, times in SCHEDULE:
        for slot in times:
            h, m = map(int, slot.split(":"))
            when, status, note = datetime(d.year, d.month, d.day, h, m) + timedelta(minutes=RD.randint(0, 25)), "taken", ""
            if d in skipped and name.startswith("Acyclovir") and slot == "20:00":
                status, note = "skipped", "Away from home overnight"
            elif RD.random() < 0.06:
                when, status = when + timedelta(minutes=RD.randint(120, 200)), "late"
            doses.append({"med": name.split()[0].lower(), "name": name, "t": when.strftime("%Y-%m-%dT%H:%M"), "status": status,
                          "note": note, "slot": slot, **TABLET, "by": DOSE_BY, "at": stamp(when)})
    if RD.random() < 0.18:   # Ondansetron now and then, As needed
        when = datetime(d.year, d.month, d.day, RD.randint(10, 21), RD.choice((5, 20, 35, 50)))
        doses.append({"med": "ondansetron", "name": "Ondansetron 8 mg tablet", "t": when.strftime("%Y-%m-%dT%H:%M"), "status": "taken",
                      "note": "", "slot": None, **TABLET, "asneeded": True, "by": DOSE_BY, "at": stamp(when)})

# ------------------------------------------------------------------ the profile's own: what people write (#1176 F4)
# The rest of an export's own parts (server/export.py PARTS, and "insurance"), so every page has something: a journal
# with side effects in the first cycles, a rash with its photo, two notes (one with a photo of a walk) and a month of
# moods; an over-the-counter medication of the person's own; a medication's usual days' supply (refill 3); two plan
# years and two bills on Costs; a family history entry of their own; the insurance plan with photos of its card; two
# follow-ups and two records requests; appeals of claims and a dispute of the stay's bill (#1673); four document tags
# and the documents' catalogue (#1401): the insurer's letters tagged Insurance and From it, the discharge papers
# Hospital stay, the dental letter Dental with where the paper copy is kept, a note and a From on the treatment
# summary, and the two lately added papers in the Inbox (filed: false).
# School forms is a tag no document holds yet.
# The PET/CT report has no row: demo-profile.json's keyDocs mark makes it the Key document (doccat.move_profile, which
# leaves a row already there as it is, spec 5.1). In the
# export's shapes (export.check_parts takes each), each photo named as an export names it and written beside data.json
# below. Fixed values and days relative to the story, never drawn from R (nothing else moves), and the same with --big.
# Every day is at least two days before END (a follow-up's and a bill's due day after it, and the plan year that
# starts on January 1 of END's year), so --end tomorrow loads too.


def own_at(d, h, m=0):   # when an own entry was written: its day's wall-clock time, as stamp() keeps it
    return stamp(datetime(d.year, d.month, d.day, h, m))


def mine(d, h, m=0, **body):   # an own entry as an export lists it: who wrote it (DOSE_BY) and when, never changed
    return {**body, "by": DOSE_BY, "at": own_at(d, h, m), "changed": None, "changed_by": None}


PHOTOS = {   # each photo's file, as an export names it: (width, height, bands (y0, y1, rgb), the first filling it)
    "journal/photos/1.png": (160, 120, [(0, 120, (226, 189, 160)), (34, 52, (205, 112, 104)), (66, 80, (198, 98, 92))]),
    "journal/photos/2.png": (160, 120, [(0, 120, (150, 196, 232)), (48, 70, (86, 150, 88)), (70, 92, (70, 120, 170)),
                                        (92, 120, (184, 170, 140))]),
    "insurance/1-front.png": (340, 214, [(0, 214, (246, 246, 242)), (0, 46, (34, 86, 150)), (80, 92, (120, 120, 120)),
                                         (110, 122, (120, 120, 120)), (140, 152, (160, 160, 160))]),
    "insurance/1-back.png": (340, 214, [(0, 214, (246, 246, 242)), (24, 62, (40, 40, 40)), (100, 110, (150, 150, 150)),
                                        (130, 140, (150, 150, 150))]),
}
cyc = [TX + timedelta(days=k * CYCLE_DAYS) for k in range(CYCLES)]
walk = pt_start + timedelta(days=24)
last_ct = END - timedelta(days=150)   # the story's last CT (always there: END - 200 days is long after TX_END)
JOURNAL = [
    mine(cyc[0] + timedelta(days=1), 21, 20, id=1, kind="side_effect", t=f"{cyc[0] + timedelta(days=1)}T21:15", title="Nausea",
         severity=6, note="The day after the first infusion. Took a tablet in the evening.", med="Ondansetron 8 mg tablet"),
    mine(cyc[1] + timedelta(days=3), 15, 45, id=2, kind="side_effect", t=f"{cyc[1] + timedelta(days=3)}T15:40", title="Fatigue",
         severity=7, note="Slept most of the afternoon.", med=None),
    mine(cyc[2] + timedelta(days=6), 19, 5, id=3, kind="side_effect", t=f"{cyc[2] + timedelta(days=6)}T19:00", title="Mouth sores",
         severity=4, note="Sore on the inside of the cheek. Mentioned it at the next visit.", med=None, where=["head"], group="Chemo week"),
    mine(cyc[5] + timedelta(days=4), 20, 35, id=4, kind="symptom", t=f"{cyc[5] + timedelta(days=4)}T20:30", title="Rash",
         severity=3, note="Itchy patches on the right forearm. Showed the nurse at the next visit.", med=None,
         where=["r-forearm"], photos=[{"id": 1, "alt": "Red patches on the right forearm", "type": "png", "file": "journal/photos/1.png"}]),
    mine(TX_END + timedelta(days=22), 20, 40, id=5, kind="note", t=f"{TX_END + timedelta(days=22)}T20:30", title="PET results",
         severity=None, note="The end-of-treatment scan shows no active disease. Dinner out to celebrate.", med=None),
    mine(walk, 17, 50, id=6, kind="note", t=f"{walk}T17:30", title="First long walk", severity=None,
         note="Walked the whole loop by the lake without stopping.", med=None,
         photos=[{"id": 2, "alt": "Path by the lake", "type": "png", "file": "journal/photos/2.png"}]),
] + [mine(END - timedelta(days=back), 21, 0, id=7 + i, kind="mood", t=(END - timedelta(days=back)).isoformat(), title="",
          severity=None, note="", med=None, mood=mood, energy=energy)
     for i, (back, mood, energy) in enumerate(((26, 6, 5), (19, 7, 6), (12, 5, 4), (5, 8, 7)))]
OWN = {
    "journal": JOURNAL,
    "medEntries": [mine(TX_END + timedelta(days=60), 18, 10, id=1, key="own:de300001", own=True, name="Vitamin D3 1,000 IU capsule",
                        dose="1 capsule daily", route="Oral", start=(TX_END + timedelta(days=60)).isoformat(), status="Active")],
    "supply": [
        mine(END - timedelta(days=20), 19, 45, id=1, med="acyclovir", name="Acyclovir 400 mg tablet", usual_days=30,
             usual_qty=None, counts=[], lead=None, remind=False, off=False),
        mine(END - timedelta(days=2), 19, 30, id=2, med="ondansetron", name="Ondansetron 8 mg tablet", usual_days=None,
             usual_qty=None, counts=[{"day": (END - timedelta(days=2)).isoformat(), "amount": 18, "unit": "tablets"}],
             lead=None, remind=False, off=False),
    ],   # (refill 3 & 8, #1667) the three bases: days (Allopurinol), units and running low (Acyclovir), count (Ondansetron)
    "costPlans": [mine(END - timedelta(days=30), 19, 0, id=i + 1, start=f"{y}-01-01", deductible=1500.0, oop=4000.0)   # claim()'s
                  for i, y in enumerate((END.year - 1, END.year))],
    "costBills": [mine(stay_end + timedelta(days=20), 18, 30, id=1, service=stay_end.isoformat(), provider=HOSPITAL, amount=1240.0),
                  mine(END - timedelta(days=30), 19, 5, id=2, service=(END - timedelta(days=40)).isoformat(), provider=CLINIC,
                       amount=85.0, due=(END + timedelta(days=20)).isoformat())],
    "familyEntries": [mine(DX + timedelta(days=9), 20, 0, id=1, key="own:de300002", own=True, relation="Sister",
                           conditions=[{"name": "Asthma", "onset": "12"}], deceased=False)],
    "insurance": [mine(START + timedelta(days=5), 19, 30, name=INSURER, member="EXH-204-118-337", group="DEMO-4410",
                       phones=[{"label": "Member services", "number": "1-800-555-0199"},
                               {"label": "Pharmacy help", "number": "1-800-555-0123"}],
                       kind="medical", order="primary", holder="", relation="self", start="", end="", rxbin="", rxpcn="",
                       rxgroup="", payer="", website="", years=[], payers=[INSURER], card=[], appeals="aca",
                       front="insurance/1-front.png", back="insurance/1-back.png")],
    "followups": [mine(last_ct - timedelta(days=20), 17, 30, id=1, text="Book the follow-up CT",
                       about={"title": "CT chest abdomen pelvis with contrast", "t": last_ct.isoformat()}, done=True,
                       done_at=own_at(last_ct - timedelta(days=18), 9, 10)),
                  mine(END - timedelta(days=40), 18, 0, id=2, text="Repeat blood count", due=(END + timedelta(days=30)).isoformat(),
                       about={"title": "Office visit", "t": (END - timedelta(days=40)).isoformat()},   # (visit-prep 8) the visit's
                       done=False)],
    "requests": [mine(END - timedelta(days=200), 20, 15, id=1, to=CANCER, rule="hipaa", how="portal", format="pdf",
                      sent=(END - timedelta(days=200)).isoformat(), status="received", extended=False, name="", kinds="",
                      note="", received=(END - timedelta(days=178)).isoformat()),
                 mine(END - timedelta(days=10), 19, 40, id=2, to=HOSPITAL, rule="hipaa", how="post", format="any",
                      sent=(END - timedelta(days=10)).isoformat(), status="waiting", extended=False, name="", kinds="", note="")],
    "docTags": [{"name": "Dental", "colour": 0}, {"name": "Insurance", "colour": 2}, {"name": "Hospital stay", "colour": 5},
                {"name": "School forms", "colour": 8}],
    # (documents 4, #1402) a document rule: the insurer's letters filed by it (their rows' "ruled" below)
    "docRules": [{"match": "phrase", "field": "either", "words": INSURER, "tags": ["Insurance"], "kind": "insurance", "from": INSURER,
                  "on": True}],
    # (documents 4, #1402) the insurer's letters filed by a rule; the two in the Inbox with suggestions from their text
    "docCatalog": [
        {"key": DEMO_DOC + "prior-auth", "kind": "insurance", "from": INSURER, "tags": ["Insurance"], "filed": True,
         "ruled": {"kind": [1, "insurance"], "from": [1, INSURER], "tags": [["Insurance", 1]]}},
        {"key": DEMO_DOC + "eob-stay", "kind": "insurance", "from": INSURER, "tags": ["Insurance"], "filed": True,
         "ruled": {"kind": [1, "insurance"], "from": [1, INSURER], "tags": [["Insurance", 1]]}},
        {"key": DEMO_DOC + "discharge", "kind": "report", "tags": ["Hospital stay"], "filed": True},
        {"key": DEMO_DOC + "treatment-summary", "kind": "report", "from": ONC,
         "note": "Copy taken to the first follow-up visit.\nThe original is with the end of treatment letter.", "filed": True},
        {"key": DEMO_DOC + "dental", "kind": "letter", "tags": ["Dental"], "kept": "Blue folder, top drawer", "filed": True},
        {"key": DEMO_DOC + "requisition", "filed": False, "suggest": {"title": f"{CLINIC} - Lab requisition", "from": PCP}},
        {"key": DEMO_DOC + "pharmacy-receipt", "filed": False,
         "suggest": {"title": "Lakeside Pharmacy - Receipt", "from": "Lakeside Pharmacy"}},
        {"key": DEMO_DOC + "appeal-letter", "kind": "appeal", "filed": True}],   # (#1673)
}
# (visit-prep 8, #1668) the visit prep: the next visit's, shared, with two questions, a note, the journal's rash and the
# newest Hemoglobin result that was out of range; and the past Office visit's, done, matched to the visit, one question
# asked and answered with the follow-up made from it (Repeat blood count, follow-up 2), one not asked. The questions and
# answers are the person's own words, never the app's about a result.
HB = [p for p in sorted(series["Hemoglobin"]) if p[4]]
assert HB, "the story has a Hemoglobin result out of range"


def appt(t, title, who, where):   # as server/visitprep.snapshot keeps one: its identity as visitprep.ident makes it (no key)
    return {"ident": f"upcoming|{t}|{title}|{where}", "t": t, "title": title, "who": who, "where": where}


def ask(d, h, m, kind, text="", ref=None):   # an item as an export lists it
    return mine(d, h, m, id=None, kind=kind, text=text, ref=ref, state="open", answer="", followup=None, carried_from=None)


NEXT = upcoming[0]
before, after = END - timedelta(days=3), END - timedelta(days=44)
OWN["prep"] = [
    mine(before, 19, 0, appt=appt(NEXT["t"], NEXT["title"], NEXT["who"], NEXT["where"]), visit=None, done=False, done_at=None, items=[
        ask(before, 19, 2, "question", "How often will I need scans from now on?"),
        ask(before, 19, 4, "question", "Can the next blood draw be done at the clinic near home?"),
        ask(before, 19, 6, "note", "Bring the list of medicines I take, with the doses."),
        ask(before, 19, 8, "journal", ref={"id": 4}),
        ask(before, 19, 10, "result", ref={"name": "Hemoglobin", "unit": LABS["Hemoglobin"][0], "d": HB[-1][0][:10]})]),
    mine(after, 20, 0, appt=appt((END - timedelta(days=40)).isoformat(), "Office visit", PCP, CLINIC),
         visit={"t": (END - timedelta(days=40)).isoformat(), "title": "Office visit"}, done=True,
         done_at=own_at(END - timedelta(days=39), 9, 0), items=[
        {**ask(after, 20, 2, "question", "Is my blood count back to normal yet?"), "state": "asked",
         "answer": "Dr. Okafor wants a repeat blood count in a month.", "followup": 2},
        {**ask(after, 20, 4, "question", "Do I need any vaccines this year?"), "state": "not_asked"}])]
for k, x in enumerate(i for p in OWN["prep"] for i in p["items"]):
    x["id"] = k + 1   # as an export numbers its items: their ids on the install it came from

# (#1673) appeals of claims, each claim by its key as an export names it: the denied claim's, decided (approved); the
# last visit's, sent, its decision due within the demo's month. Fixed days, never drawn from R.
DENIED = next(e for e in events if e["k"] == "claim" and details[e["id"]]["status"] == "PROVIDER_DENIED")
LAST_VISIT = next(e for e in events if e["k"] == "claim" and e["title"] == "Office visit" and e["t"] == at(END - timedelta(days=40), 12))
d0 = date.fromisoformat(DENIED["t"][:10])
OWN["appeals"] = [
    mine(d0 + timedelta(days=30), 20, 10, id=1, of="claim", claim=content_key(DENIED), rule="aca", level="internal",
         status="decided", care="after", days=None, outcome="approved", denied=(d0 + timedelta(days=16)).isoformat(),
         filed=(d0 + timedelta(days=30)).isoformat(), decided=(d0 + timedelta(days=62)).isoformat(), prev=None,
         amount=260.0, ref="EX-AP-1001", note="Sent with a copy of the referral."),
    mine(END - timedelta(days=35), 19, 20, id=2, of="claim", claim=content_key(LAST_VISIT), rule="aca", level="internal",
         status="sent", care="after", days=None, outcome=None, denied=(END - timedelta(days=37)).isoformat(),
         filed=(END - timedelta(days=35)).isoformat(), decided=None, prev=None,
         amount=details[LAST_VISIT["id"]]["owe"] or details[LAST_VISIT["id"]]["billed"], ref="EX-AP-2207",
         note="Asked the plan to look at the coinsurance again.")]

# (documents 3b) a bill by the id costBills lists it by, as an export names it: the hospital stay's, found by what it is
STAY_BILL = next(b for b in OWN["costBills"] if b["provider"] == HOSPITAL and b["service"] == stay_end.isoformat())
# (#1673, claim appeals 3) a dispute of the hospital stay's bill with its billing office, decided, partly approved, by the
# id costBills lists the bill by, as an export names it (export.restore maps it to the bill's new id). Fixed days
OWN["appeals"].append(
    mine(stay_end + timedelta(days=30), 20, 40, id=3, of="bill", bill=STAY_BILL["id"], rule="none", level="provider",
         status="decided", care=None, days=None, outcome="partly", denied=(stay_end + timedelta(days=20)).isoformat(),
         filed=(stay_end + timedelta(days=30)).isoformat(), decided=(stay_end + timedelta(days=58)).isoformat(), prev=None,
         amount=1240.0, ref="EX-BD-3310", note="Asked the billing office for an itemized bill."))
OWN["docLinks"] = [
    {"doc": DEMO_DOC + "treatment-summary", "rec": {"type": "event", "key": content_key(FIRST_FOLLOWUP)}, "state": "linked"},
    {"doc": DEMO_DOC + "eob-stay", "rec": {"type": "bill", "id": STAY_BILL["id"]}, "state": "linked"},
    {"doc": DEMO_DOC + "appeal-letter", "rec": {"type": "appeal", "id": 2}, "state": "linked"}]   # (#1673) appeal 2: the last visit's

# The profile's own settings (#1176 F4): About this person, the emergency card as the person made it (every line typed,
# none from a suggestion; one section of its own, #1697), the PET/CT report marked a key document, and the journal's symptom group. Nested as a
# settings.json is (server/settings.py from_file reads it), but a file of its own, demo-profile.json, which only the
# demo profile reads: a setup build's settings.json is seeded into every profile linked to it, so the page settings
# stay there (visitWorkouts) and the setup build is as it was.
BIRTH = date(END.year - 43, 3, 14)
CONTACTS = [{"name": "Jamie Rivera", "relationship": "Partner", "phone": "555-0142"},
            {"name": "Morgan Lee", "relationship": "Sister", "phone": "555-0187"}]
MEMBER = OWN["insurance"][0]["member"]


def typed(*texts):   # a card section's lines, each typed in (from no suggestion)
    return {"lines": [{"text": t, "from": ""} for t in texts]}


PROFILE = {
    "person": {"birthDate": BIRTH.isoformat(), "sex": "male",   # the story's reference ranges are a man's
               "heights": [{"date": START.isoformat(), "cm": 178, "unit": "ftin"}], "bloodType": "O+", "contacts": CONTACTS},
    "emergency": {"card": {
        "name": "", "details": {"dob": BIRTH.isoformat(), "language": "", "hospital": HOSPITAL, "donor": "", "weight": ""},
        "sections": {"alerts": typed("Treated for Hodgkin lymphoma with chemotherapy; in remission"),
                     "allergies": typed("Penicillin: rash"), "blood": typed("O positive"),
                     "contacts": typed(*(f"{x['name']} ({x['relationship']}): {x['phone']}" for x in CONTACTS)),
                     "medications": typed("Vitamin D3 1,000 IU daily"), "conditions": typed("Hodgkin lymphoma, in remission"),
                     "careteam": typed(f"{ONC}, {CANCER}", f"{PCP}, {CLINIC}"),
                     "insurance": typed(f"{INSURER}, member ID {MEMBER}"),
                     "custom-1": {"heading": "Pets at home", **typed("Two cats, indoors only", "Neighbour with a key: Dana Ortiz, 555-0163")}},   # (#1697) a section of its own
        "qr": {"on": True, "lock": False}, "saved": (END - timedelta(days=3)).isoformat()}},
    "keyDocs": {PET_DOC: {"kind": "other", "kept": f"Copy with {ONC}'s office"}},
    "journal": {"groups": [{"name": "Chemo week", "symptoms": ["Nausea", "Fatigue", "Mouth sores"]}]},
}


def png(path, w, h, bands):
    """An RGB PNG of w x h, filled with the first band's colour, then each band (y0, y1, rgb) over its rows; written
    then renamed, as write_json does."""
    rows = [bands[0][2]] * h
    for y0, y1, rgb in bands[1:]:
        rows[y0:min(y1, h)] = [rgb] * (min(y1, h) - y0)
    raw = b"".join(b"\x00" + bytes(rgb) * w for rgb in rows)   # filter byte 0 (none) before each row

    def chunk(typ, body):
        return struct.pack(">I", len(body)) + typ + body + struct.pack(">I", zlib.crc32(typ + body) & 0xffffffff)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path + ".tmp", "wb") as f:
        f.write(b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0))
                + chunk(b"IDAT", zlib.compress(raw, 9)) + chunk(b"IEND", b""))
    os.replace(path + ".tmp", path)


# ------------------------------------------------------------------ recent pharmacy fills (#1667, refill 8)
# Three recent fills so Medications -> Supply shows all three bases: days (Allopurinol, 20 days left), units and running
# low (Acyclovir, 30 TAB at 2 tablets a day -> 5 days left, earlier than its usual 30-day supply) and count (Ondansetron,
# As needed, with the count noted in OWN["supply"] after its fill). Added here without drawing from R and without claims,
# so no earlier event id, claim or payment moves.
add(at(END - timedelta(days=10), 17), "rx", "Allopurinol 300 mg tablet", "Pharmacy fill · 30-day supply",
    {"type": "med", "pharmacy": "Corner Pharmacy", "daysSupply": 30})
add(at(END - timedelta(days=10), 17), "rx", "Acyclovir 400 mg tablet", "Pharmacy fill · 30-day supply",
    {"type": "med", "pharmacy": "Corner Pharmacy", "daysSupply": 30, "quantity": "30 TAB"})
add(at(END - timedelta(days=14), 17), "rx", "Ondansetron 8 mg tablet", "Pharmacy fill · 30-day supply",
    {"type": "med", "pharmacy": "Corner Pharmacy", "daysSupply": 30})

# ------------------------------------------------------------------ Waiting for you examples (#1671, #1648)
# Added here without drawing from R and without claims, so no earlier event id, claim or payment moves:
# - One automated message dated ahead of END, three days: listed while END is today or yesterday (demo mode's is each
#   day's). No further, and no visit: every period ends at the latest record (www/js/store.js storeSpan), and a visit
#   would head the Overview's Recent activity.
# - With --unit-question, last, so without it the rest is the same: one result in an unconvertible unit (Total Bilirubin in
#   umol/L beside the mg/dL chart; umol/L has no exact factor), a few days after the last draw but one, so the latest lab
#   day stays the full panel the Overview reads.
# (The duplicate payment is added beside the other payments-csv rows above.)
add(at(END + timedelta(days=3), 9, 30), "auto_msg", "Your statement is ready", CLINIC,
    {"type": "conversation", "messages": [{"from": CLINIC, "t": at(END + timedelta(days=3), 9, 30), "att": [],
     "body": "Your statement is ready to view. (Fictional, and dated ahead of today to show Waiting for you.)"}]},
    key="demo:message:ahead")
if UNIT_ASK:
    _bili_d = sorted(draw_days)[-2][0] + timedelta(days=5)
    _bili_t = at(_bili_d, 8, 30)
    _bili_det = {"type": "result", "order": "COMPREHENSIVE METABOLIC PANEL", "collected": _bili_t[:16].replace("T", " "),
                 "resulted": _bili_d.isoformat(), "provider": ONC, "status": "Final", "specimen": "Blood",
                 "lab": f"{CANCER} Laboratory", "dx": [], "rows": [["Total Bilirubin", "10.3", "umol/L", "2 - 21", ""]],
                 "report": [], "comments": []}
    _bili_id = add(_bili_t, "labitem", "COMPREHENSIVE METABOLIC PANEL", f"{ONC} · Final · {CANCER}", _bili_det,
                   hidden=1, key="demo:labitem:bili-umol")
    add(_bili_t, "lab", "1 lab result", "COMPREHENSIVE METABOLIC PANEL", {"type": "labday", "ids": [_bili_id]},
        key="demo:labday:bili-umol")

# ------------------------------------------------------------------ write
events.sort(key=lambda e: e["t"])
lab_series = [{"name": n, "unit": LABS[n][0], "panel": LABS[n][1], "n": len(p), "pts": sorted(p), "txt": []} for n, p in series.items()]
if UNIT_ASK:
    lab_series.append({"name": "Total Bilirubin", "unit": "umol/L", "panel": "COMPREHENSIVE METABOLIC PANEL", "n": 1,
                       "pts": [[_bili_t, 10.3, 2, 21, "", "10.3"]], "txt": [], "key": "demo:lab:total-bilirubin|umol/L"})
lab_series += VITALS
lab_series.sort(key=lambda s: (-s["n"], s["name"]))
data = {"built": at(END, 6), "source": "Sanguity demo data (fictional)", "events": events, "details": details, "labs": lab_series,
        "upcoming": upcoming, "problems": problems, "familyHistory": family, "costs": costs,
        "outOfPocket": {"payments": payments},   # (#1163) a payments file's: no account, transfers or balance
        "milestones": [{"date": DX.isoformat(), "label": "Diagnosis", "primary": True}, {"date": TX.isoformat(), "label": "Treatment start"},
                       {"date": TX_END.isoformat(), "label": "End of treatment"}],
        "clinicWeights": sorted(clinic_weights), "reminders": reminders, "doses": doses, **OWN}
WATCH_DIR = WATCH_DIR or os.path.join(OUT, "watch")
os.makedirs(WATCH_DIR, exist_ok=True)
os.makedirs(os.path.join(OUT, "files"), exist_ok=True)
def write_json(path, obj, **kw):   # write then rename, so a running app never reads half a file
    with open(path + ".tmp", "w", encoding="utf-8") as f:
        json.dump(obj, f, **kw)
    os.replace(path + ".tmp", path)


write_json(os.path.join(WATCH_DIR, "daily.json"), watch, separators=(",", ":"))
write_json(os.path.join(OUT, "settings.json"),   # count the demo's PT visits as workouts
           {"visitWorkouts": [{"match": "^physical therapy\\b", "name": "Physical therapy", "minutes": 45}]}, indent=2)
pdf(os.path.join(OUT, "files", "demo-report.pdf"),
    [["Northfield General Hospital - Imaging Report", "", "FICTIONAL DEMO DOCUMENT - not a real patient", "",
      f"Exam: PET/CT end of treatment     Date: {(TX_END + timedelta(days=21)).isoformat()}", "",
      "Impression: No residual abnormal uptake.", "Complete metabolic response."],
     ["Page 2", "", "This file exists so the document viewer has something to show.", "It contains no real health information."]])
for _, t, title, _, name, lines in STORY_DOCS:   # the story's other documents (#1401)
    pdf(os.path.join(OUT, "files", name), [[*lines, "", f"Date: {t[:10]}", "", "FICTIONAL DEMO DOCUMENT - not a real patient"]])
for name, title, d in BIG_DOCS:   # --big's documents
    os.makedirs(os.path.join(OUT, "files", "big"), exist_ok=True)
    pdf(os.path.join(OUT, "files", "big", name), [[f"{title} - {d.isoformat()}", "", "FICTIONAL DEMO DOCUMENT - not a real patient"]])
write_json(os.path.join(OUT, "demo-profile.json"), PROFILE, indent=2)   # the demo profile's own settings (#1176)
for name, (w, h, bands) in PHOTOS.items():   # the own parts' photos, where data.json names them (#1176)
    png(os.path.join(OUT, *name.split("/")), w, h, bands)
write_json(os.path.join(OUT, "data.json"), data, separators=(",", ":"))   # last: the app re-imports when it changes
kinds = {}
for e in events:
    kinds[e["k"]] = kinds.get(e["k"], 0) + 1
print(f"wrote {OUT}: {len(events)} events {kinds}, {len(lab_series)} lab series, {len(costs)} claims, "
      f"{len(payments)} payments, {len(exercise)} workouts, {sum(s['n'] for s in lab_series)} lab results, {FIRST} to {END}; "
      f"own: {', '.join(f'{len(v)} {k}' for k, v in OWN.items())}, {len(PHOTOS)} photos")
