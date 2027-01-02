"""typed_rows: what 0.4.2 reads of records typed by hand (manual_items.py and the reading in routes_manual.py). Each row
is a name, what is sent, and what is said of it."""
import datetime
import importlib
import json
import random

from pycompat_tables._labs import line, server

CRATE = "records"
UNICODE = "15.0.0"

TODAY = "2027-01-02"
GONE = "has a file that isn't uploaded any more: choose it again"
UPLOADS = {"7/scan.pdf": ["7/a", "pdf"], "7/x-ray.PNG": ["7/b", "png"], "7/photo.jpeg": ["7/c", "jpg"],
           "7/bad.pdf": "has a file that was refused: it isn't a PDF", "8/scan.pdf": ["8/a", "pdf"]}


def modules():
    server()
    # first: routes_manual and main import each other
    importlib.import_module("server.main")
    from server import clock, manual_items, person, routes_manual
    return clock, manual_items, person, routes_manual


class Files:
    def find(self, upload, name):
        got = UPLOADS.get(f"{upload}/{name}", GONE)
        return (None, got) if isinstance(got, str) else (tuple(got), None)


def without_parts(rec):
    return {k: v for k, v in rec.items() if k != "parts"}


def built_of(built, origin):
    out = {"data": built["data"], "watch": built["watch"], "files": built["files"], "heights": built["heights"]}
    places = {"events": [[int(e), n] for e, n in origin["events"].items()],
              "points": [[name, i, n] for (name, i), n in origin["points"].items()],
              "meta": [[path, i, n] for (path, i), n in origin["meta"].items()],
              "watch": origin["watch"], "heights": origin["heights"]}
    return out, places


def records(sent):
    """Items read as one save reads them, and what those that read make"""
    _, manual_items, _, routes = modules()
    recs = routes.read_items(None, None, sent["items"], Files())
    built, origin = manual_items.build([r for r in recs if r["ok"]])
    out, places = built_of(built, origin)
    return {"records": [without_parts(r) for r in recs], "built": out, "origin": places}


def save(sent):
    """Rows and items read in the order routes_manual.checked reads them, nothing remembered but the names kept as
    typed ("kept") and the birth date ("born"), and nothing there already"""
    _, manual_items, _, routes = modules()
    from server import routes_person
    from server.importers import common
    got = routes.read([routes.Row(**r) for r in sent["rows"]])
    with common.as_reported(sent.get("kept", [])):
        results = [r for _, r, p, _ in got if r and not p]
        lab = routes.csv_labs.build(results, source=routes.SOURCE, sub=routes.SOURCE) if results else {}
        series = routes._row_series(got, lab, results)
    recs = routes.read_items(None, None, sent.get("items", []), Files())
    base = max([e["id"] for e in lab.get("events") or []], default=0)
    before = routes_person._values
    routes_person._values = lambda db, pid: {"birthDate": sent.get("born", ""), "heights": []}
    try:
        routes._heights(None, None, recs)
    finally:
        routes_person._values = before
    built, origin = manual_items.build([r for r in recs if r["ok"]], base_id=base)
    out, places = built_of(built, origin)
    with common.as_reported(sent.get("kept", [])):
        shown = [routes._describe(*x) for x in got]
    bad = [f"Row {n} {'; '.join(p)}." for n, _, p, _ in got if p]
    bad += [f"Record {r['n']} ({(r.get('label') or 'record').lower()}) {'; '.join(r['problems'])}."
            for r in recs if r["problems"]]
    return {"rows": shown, "series": sorted([n, i] for i, ns in series.items() for n in ns),
            "records": [without_parts(r) for r in recs], "watch": out["watch"], "files": out["files"],
            "heights": out["heights"], "origin": places, "data": routes._combine(lab, built["data"]), "problems": bad}


def have(sent):
    """What the records typed are, beside a watch summary and payments a profile has"""
    from zoneinfo import ZoneInfo
    _, manual_items, _, routes = modules()
    recs = routes.read_items(None, None, sent["items"], Files())
    built, origin = manual_items.build([r for r in recs if r["ok"]])
    tz = ZoneInfo(sent["tz"]) if sent.get("tz") else None
    data = built["data"]
    manual_items.own_payment_keys(data, sent.get("keys", []))
    return {"duplicates": sorted(manual_items.watch_duplicates(sent["have"], origin["watch"], tz)),
            "replaces": sorted(manual_items.watch_replaces(sent["have"], origin["watch"], tz).items()),
            "payments": (data.get("outOfPocket") or {}).get("payments", [])}


def answer(name, sent):
    clock, *_ = modules()
    before = clock.today
    clock.today = lambda: datetime.date.fromisoformat(sent.get("today", TODAY))
    try:
        said = records
        if "rows" in sent:
            said = save
        if "have" in sent:
            said = have
        return line(name, sent, said(sent))
    finally:
        clock.today = before


def item(kind, **fields):
    return {"kind": kind, **fields}


def lab(date="2026-03-04", test="Glucose", value="5", **more):
    return {"date": date, "test": test, "value": value, **more}


def row_cases():
    # one test in two units, a text result in the other unit, and one with no number at all
    yield [lab(unit="mg/dL"), lab(date="2026-03-05", unit="mg/dL"), lab(value="6", unit="mmol/L"),
           lab(value="trace", unit="mmol/L"), lab(value="neg", unit="g/L"), lab(test="Widget", value="pos")]
    yield [lab(unit="mg/dL", range="70-99", lab="Made-up Lab", time="7:30 pm"), lab(test="HGB", value="18.1 H")]
    yield [lab(value="<5", range="<5"), lab(test="ALT", value="=<5", unit="U/L"), lab(test="eGFR", value=">60", range=">60")]
    yield [lab(value="5"), lab(value="5"), lab(test="  GLUCOSE ", value="5"), lab(value="6")]
    yield [lab(value="trace", range="see note", flag="Final"), lab(test="Widget", value="1 of 3", low="x", high="9")]
    yield [lab(low="9", high="3"), lab(test="K", value="4,5", low="3,5", high="1,250"), lab(test="Na", flag="CRITICAL")]
    yield [{}, {"date": "   "}, lab(test=""), lab(date=""), lab(value=""), lab(date="someday"), lab(date="1800-01-01")]
    yield [lab(date="2027-01-03"), lab(date="2027-01-04"), lab(date="2030-01-04", value="x")]
    yield [lab(date="03/04/2026"), lab(date="3 Apr 2026"), lab(date="Apr 3, 2026", test="ALT")]
    yield [lab(date="03/04/2026"), lab(date="13/04/2026", test="ALT")]
    yield [lab(date="3.4.2026"), lab(date="04-05-2026", test="ALT")]
    yield [lab(date="2026-03-04T10:00:00Z", flag="H"), lab(date="2026-03-04", time="25:00", test="ALT", flag="o'k \x01")]
    yield [lab(low="x"), lab(test="ALT", high="?")]
    yield [lab(value="5\u00a0mg/dL", unit=""), lab(test="Hemoglobin  A1c", value="5.4 %"), lab(test="BUN", value="0")]


ITEM_CASES = [
    # each kind good
    [item("visit", date="2026-05-04", time="07:30", title="Check-up", who="Dr. A. Sample", where="Made-up Clinic",
          dx="Cough", note="  line one\r\nline two  ")],
    [item("visit", date="2026-05-04"), item("visit", date="2026-05-04 00:00", title="x")],
    [item("stay", admit="2026-03-01", discharge="2026-03-03", where="St. Sample", how="Emergency", note="Home")],
    [item("stay", admit="2026-03-01", admit_time="22:00", discharge="2026-03-01"),
     item("stay", admit="2026-03-01", discharge="2026-03-02", discharge_time="08:00", where="A")],
    [item("stay", admit="2026-03-01", admit_time="14:00", discharge="2026-03-01", discharge_time="13:00")],
    [item("stay", admit="2026-03-02", discharge="2026-03-01")],
    [item("stay", admit="x", discharge=""), item("stay", admit_time="10:00", discharge="2026-03-01")],
    [item("procedure", date="2026-02-02", time="9:05", title="Scope", where="W", who="Dr. B", text="Fine.\n\nDone."),
     item("imaging", date="2026-02-02", title="X-ray"), item("study", date="2026-02-02", title="Report", who="R")],
    [item("study", date="2026-02-02"), item("imaging", title="X-ray"), item("procedure", date="2026-02-30", title="p")],
    [item("med", name="Samplol", instructions="1 daily", start="2026-01-01", stop="2026-02-01", prescriber="Dr. C")],
    [item("med", name="Samplol", start="2026-01-01"), item("med", name="Other", start="2026-01-01", status="On hold")],
    [item("med", name="Samplol", start="2026-02-01", stop="2026-01-01"), item("med", start="2026-01-01"),
     item("med", name="n", stop="soon", start="2026-01-01"), item("med", name="n", stop="2026-01-01")],
    [item("rx", date="2026-01-05", drug="Samplol", pharmacy="Corner", supply="30", billed="$1,234.50", paid="1000",
          owe="12,50", insurer="Made-up Mutual")],
    [item("rx", date="2026-01-05", drug="d", supply="0"), item("rx", date="2026-01-05", drug="e", supply="30.5", owe="0"),
     item("rx", date="2026-01-06", drug="f", billed="3")],
    [item("rx", date="2026-01-05", drug="d", owe="(5)"), item("rx", date="2026-01-05", drug="d", owe="-5"),
     item("rx", date="2026-01-05", drug="d", billed="12,5000"), item("rx", date="2026-01-05", drug="d", paid="lots"),
     item("rx", date="2026-01-05", drug="d", supply="a month"), item("rx", date="2026-01-05", owe="1"),
     item("rx", date="2026-01-05", drug="d", owe="1e13"), item("rx", date="2026-01-05", drug="d", owe="USD 1 250")],
    [item("problem", name="Asthma", status="Resolved", since="2020-05-05", type="Condition"), item("problem", name="Cough"),
     item("problem", name="p", since="long ago"), item("problem", since="2020-01-01")],
    [item("immunization", date="2026-10-01", vaccine=" Flu  shot ", dose="2", site="arm", lot="L1", who="Nurse",
          where="Pharmacy"), item("immunization", date="2026-10-01", vaccine="Other")],
    [item("immunization", vaccine="v"), item("immunization", date="2026-10-01")],
    [item("claim", date="2026-04-01", provider="Made-up Clinic", billed="200", paid="150", owe="50", ded="20",
          status="Paid", insurer="Made-up Mutual", claim="C-1")],
    [item("claim", date="2026-04-01", title="Blood test", billed="20", status="Claim DENIED"),
     item("claim", date="2026-04-02", provider="P", title="MRI scan", billed="900", status="not covered"),
     item("claim", date="2026-04-03", provider="P", billed="1", category="Pharmacy", status="Rejected"),
     item("claim", date="2026-04-04", title="t", billed="1", status="den\u0130ed")],
    [item("claim", date="2026-04-01", billed="5"), item("claim", date="2026-04-01", title="t"),
     item("claim", date="2026-04-01", title="t", billed="5", owe="1", ded="1.006"),
     item("claim", date="2026-04-01", title="u", billed="5", owe="1", ded="1.005"),
     item("claim", date="2026-04-01", title="t", billed="5", category="Magic")],
    [item("payment", date="2026-06-01", payee="Made-up Clinic", amount="25", group="Copays", account="Card",
          memo="visit", hsa="HSA")],
    [item("payment", date="2026-06-01", payee="p", amount="(15)"), item("payment", date="2026-06-01", payee="q", amount="-15"),
     item("payment", date="2026-06-01", payee="r", amount="\u221215.5"), item("payment", date="2026-06-01", payee="s", amount="-0"),
     item("payment", date="2026-06-01", payee="t", amount="(-1)"), item("payment", date="2026-06-01", payee="u", amount="((1))"),
     item("payment", date="2026-06-01", payee="v", amount="--1"), item("payment", date="2026-06-01", payee="w", amount="-1,250.00")],
    [item("payment", date="2026-06-01", payee="p", amount="25", upload="7", file="scan.pdf", hsa="FSA"),
     item("payment", date="2026-06-02", payee="p", amount="25", upload="7", file="gone.pdf"),
     item("payment", date="2026-06-03", payee="p", amount="25", upload="x", file="scan.pdf"),
     item("payment", date="2026-06-04", payee="p", amount="25", upload="7", hsa="HRA"),
     item("payment", date="2026-06-05", payee="p")],
    [item("upcoming", date="2027-02-01", title="Follow-up", who="Dr. A", where="W"),
     item("upcoming", date="2027-02-01", time="12:00", title="Noon"),
     item("upcoming", date="2027-02-01 08:15", title="Early"), item("upcoming", date="2027-02-01")],
    [item("vitals", date="2026-07-01", time="08:00", where="Clinic", bp="120/80", hr="72 bpm", temp="98.6", height="70",
          spo2="98%", resp="16 /min", weight="150 lb")],
    [item("vitals", date="2026-07-01", bp="118.5 over 76 mm Hg", temp="37 \u00b0C", temp_unit="C", height="178cm",
          height_unit="cm", weight="70.5 KG", weight_unit="kg"),
     item("vitals", date="2026-07-02", bp="\u0661\u0662\u0660/80", temp="37", temp_unit="\u00b0c", hr="72.0")],
    [item("vitals", date="2026-07-01", bp="80/120"), item("vitals", date="2026-07-01", bp="300/10"),
     item("vitals", date="2026-07-01", bp="high"), item("vitals", date="2026-07-01", hr="1200", spo2="x", resp="1"),
     item("vitals", date="2026-07-01", temp="37"), item("vitals", date="2026-07-01", height="6 ft"),
     item("vitals", date="2026-07-01"), item("vitals", date="2026-07-01", where="only"),
     item("vitals", bp="120/80"), item("vitals", date="2026-07-01", weight="1e999")],
    [item("vitals", date="2026-07-01", temp="98.6", temp_unit="K"), item("vitals", date="2026-07-02", height="60",
          height_unit="m"), item("vitals", date="2026-07-03", weight="100", weight_unit="st")],
    [item("home", date="2026-08-01", weight="150", steps="12,345"), item("home", date="2026-08-02", weight="70", weight_unit="kg"),
     item("home", date="2026-08-03", steps="0"), item("home", date="2026-08-04", steps="200000")],
    [item("home", date="2026-08-01"), item("home", date="2026-08-01", weight_unit="kg"),
     item("home", date="2026-08-01", steps="10.5"), item("home", date="2026-08-01", steps="200001"),
     item("home", date="2026-08-01", weight="1")],
    [item("home_bp", date="2026-09-01", time="07:00", sys="121", dia="79", pulse="60"),
     item("home_bp", date="2026-09-01", sys="121 mmHg", dia="79"),
     item("home_bp", date="2026-09-01", time="07:00", sys="125", dia="85")],
    [item("home_bp", date="2026-09-01", sys="80", dia="80"), item("home_bp", date="2026-09-01", sys="900", dia="x", pulse="1"),
     item("home_bp", date="2026-09-01"), item("home_bp", date="2027-01-04", sys="120", dia="80"),
     item("home_bp", date="2027-01-03", sys="120", dia="80")],
    [item("home_glucose", date="2026-09-01", glucose="5.5", glucose_unit="mmol/L", meal="Before a meal"),
     item("home_glucose", date="2026-09-02", glucose="99", meal="after"),
     item("home_glucose", date="2026-09-03", glucose="110 mg/dL", glucose_unit=" MG / DL ", meal="other")],
    [item("home_glucose", date="2026-09-01", glucose="5.5"), item("home_glucose", date="2026-09-01", glucose="99",
          glucose_unit="mmol/l"), item("home_glucose", date="2026-09-01", glucose="1000", meal="lunch"),
     item("home_glucose", date="2026-09-01", glucose="9", glucose_unit="g"), item("home_glucose", date="2026-09-01")],
    [item("home_temp", date="2026-09-01", temp="98.6", temp_unit="F"), item("home_temp", date="2026-09-02", temp="37", temp_unit="C"),
     item("home_temp", date="2026-09-03", temp="99 \u00b0f"), item("home_temp", date="2026-09-04", temp="98.6", temp_unit="C"),
     item("home_temp", date="2026-09-05", temp="37"), item("home_temp", date="2026-09-06", temp="5", temp_unit="K")],
    [item("home_spo2", date="2026-09-01", spo2="97 %"), item("home_spo2", date="2026-09-02", spo2="101"),
     item("home_spo2", date="2026-09-03")],
    [item("height", date="2026-09-01", height="172.456"), item("height", date="2026-09-02", height="5'8", height_unit="in"),
     item("height", date="2026-09-03", height="5 ft 8.5 inches", height_unit="IN"), item("height", date="2026-09-04", height="68", height_unit="in"),
     item("height", date="2026-09-05", height="6 feet", height_unit="in"), item("height", date="2026-09-06", height="180 cm")],
    [item("height", date="2026-09-01", height="5"), item("height", date="2027-01-03", height="170"),
     item("height", date="2027-01-03", height="999"), item("height", date="2026-09-01", height="170", height_unit="ft"),
     item("height", date="2026-09-01"), item("height", height="170"), item("height", date="2026-09-01", height="5'8\"")],
    [item("workout", date="2026-10-01", time="23:30", minutes="45 min", activity="outdoor  run!"),
     item("workout", date="2026-10-01", minutes="30.5", activity="\u00dfwim \u00e9t\u00e9 2-x"),
     item("workout", date="2026-10-01 10:00+05:00", minutes="1.0083", activity="--"),
     item("workout", date="2026-12-31", time="23:59:59", minutes="2.5", activity="row")],
    [item("workout", date="2026-10-01", minutes="0", activity="a"), item("workout", date="2026-10-01", minutes="a"),
     item("workout", date="2026-10-01", activity="a", minutes="1441")],
    [item("document", date="2026-11-01", title="Letter", doctype="letter", where="W", upload="7", file="scan.pdf"),
     item("document", date="2026-11-01", title="Picture", upload="\u0667", file="x-ray.PNG"),
     item("document", date="2026-11-01", title="P", upload="7", file="photo.jpeg", doctype="document")],
    [item("document", date="2026-11-01", title="t", upload="7", file="bad.pdf"), item("document", date="2026-11-01", upload="7"),
     item("document", date="2026-11-01", title="t", file="scan.pdf"), item("document", date="2026-11-01", title="t", upload="7",
          file="notes.txt"), item("document", date="2026-11-01", title="t", upload="7", file=".pdf"),
     item("document", date="2026-11-01", title="t", upload="7", file="scan.pdf", doctype="memo"),
     item("document", date="2026-11-01", title="t", upload="1" * 19, file="scan.pdf")],
    # the fields themselves
    [item("boat"), item("  "), {"date": "x"}, "visit", 5, None, [], {"kind": 5}, {"kind": ["a'b"]}, {"kind": "x" * 60}],
    [item("visit"), item("med", status="Active"), item("home_temp", temp_unit="F"), item("problem", type="x")],
    [item("visit", date="2026-01-01", title=True, who=["a"], where={"a": 1}, dx=None, note=1.5)],
    [item("visit", date="2026-01-01", title=5, who=10**20, where=2.0, extra="passed over", note="\x00a\x00")],
    [item("visit", date="2026-01-01", title="t" * 301, note="n" * 4001, dx="d" * 4000, who="  " + "w " * 200)],
    [item("visit", date=" 2026-01-01 ", title="a\u00a0\tb\nc", note="\n a  b \n")],
    # a long field is cut at 300 characters unless it is a note; what a page fills in alone says nothing
    [item("med", name="m", start="2026-01-01", stop="2026-01-01", instructions="take\n" + "one " * 200)],
    [item("home_glucose", glucose_unit="mmol/L"), {"kind": 0, "date": "x"}, {"kind": False}, {"kind": []}, {"kind": {}}],
    [item("payment", date="2026-06-01", payee="p", amount="((1 2))"), item("payment", date="2026-06-01", payee="q", amount="-1 250")],
    # at the edges of a measurement's sums
    [item("vitals", date="2026-07-01", bp="120/120"), item("vitals", date="2026-07-02", weight="32.5", weight_unit="kg"),
     item("workout", date="2026-07-03", minutes="1.01", activity="a")],
    [item("home", date="2026-01-01", weight="150", steps="5"), item("home", date="2026-01-01", weight="149")],
    # a nought typed with a sign
    [item("home", date="2026-01-01", steps="-0"), item("rx", date="2026-01-01", drug="d", billed="-0", paid="-0", owe="-0"),
     item("claim", date="2026-01-01", title="t", billed="-0", paid="-0", owe="-0", ded="-0"),
     item("payment", date="2026-01-01", payee="p", amount="-0.001"), item("rx", date="2026-01-02", drug="d", supply="-0")],
    # days
    [item("visit", date="3 Apr 2026"), item("visit", date="Apr 4, 2026"), item("visit", date="April 5 2026")],
    [item("visit", date="03/04/2026"), item("visit", date="2026-01-01")],
    [item("visit", date="03/04/2026"), item("med", name="m", start="25/04/2026")],
    [item("med", name="m", start="04/25/2026", stop="05/06/2026"), item("problem", name="p", since="4.5.2026")],
    [item("visit", date="1899-12-31"), item("visit", date="2101-01-01"), item("visit", date="1900-01-01"),
     item("visit", date="2026-01-01", time="late"), item("visit", time="10:00"), item("visit", date="no", time="no")],
    # the same twice
    [item("visit", date="2026-01-01", title="T"), item("visit", date="2026-01-01", title="t "), {"kind": "visit"},
     item("visit", date="2026-01-01", title="T"), item("vitals", date="2026-01-01", bp="120/80"),
     item("vitals", date="2026-01-01", hr="60"), item("home", date="2026-01-01", weight="150"),
     item("home", date="2026-01-01", steps="5"), item("home", date="2026-01-01", weight="151")],
]


def save_cases():
    # names kept as typed are left alone by the series and the readback, and not by the row's own reading
    potassium = lab(test="Potassium, Blood", value="5.9 mEq/L", unit="mmol/L")
    yield {"kept": ["Potassium, Blood", "HGB"], "rows": [potassium, lab(test="HGB", value="14")]}
    yield {"rows": [potassium, lab(test="HGB", value="14")]}
    # a height before the birth date is refused before anything is built, and said with the rest
    yield {"born": "1990-05-01", "rows": [lab(value="")],
           "items": [item("height", date="1980-01-01", height="100"), item("visit", date="2026-03-04"),
                     item("height", date="1990-05-01", height="50"), item("boat")]}
    yield {"rows": [lab(unit="mg/dL"), lab(test="ALT", date="2026-03-05")],
           "items": [item("visit", date="2026-03-04"), item("vitals", date="2026-03-05", bp="120/80"),
                     item("vitals", date="2026-03-01", bp="130/85", hr="70"), item("problem", name="p"),
                     item("upcoming", date="2027-03-01", title="u"), item("payment", date="2026-03-01", payee="p", amount="1")]}
    yield {"rows": [lab(date="03/04/2026"), lab(value="")], "items": [item("boat"), item("med", start="x")]}
    yield {"rows": [], "items": [item("workout", date="2026-03-02", minutes="5", activity="b"),
                                 item("workout", date="2026-03-01", minutes="5", activity="a"),
                                 item("home", date="2026-03-02", weight="151", steps="2"),
                                 item("home", date="2026-03-01", weight="150"),
                                 item("home_bp", date="2026-03-02", sys="120", dia="80"),
                                 item("home_bp", date="2026-03-01", sys="121", dia="81"),
                                 item("home_spo2", date="2026-03-02", spo2="99")]}


def have_cases():
    items = [item("home", date="2026-08-01", weight="150", steps="1000"), item("home", date="2026-08-02", steps="2000"),
             item("home", date="2026-08-03", weight="151"),
             item("workout", date="2026-08-01", time="10:00", minutes="30", activity="run"),
             item("home_bp", date="2026-08-01", time="07:00", sys="120", dia="80"),
             item("home_glucose", date="2026-08-01", time="07:00", glucose="99"),
             item("home_temp", date="2026-08-01", time="00:00", temp="98.6"),
             item("home_spo2", date="2026-08-01", time="23:59", spo2="97"),
             item("payment", date="2026-08-01", payee="p", amount="1"), item("payment", date="2026-08-01", payee="p", amount="1.00", memo="2"),
             item("payment", date="2026-08-01", payee="q", amount="1")]
    yield {"items": items, "have": {}}
    yield {"items": items, "have": None}
    metrics = [{"key": "weight", "pts": [["2026-08-01", 150], ["2026-08-03", 160.5], [1]], "typed": ["2026-08-03"]},
               {"key": "steps", "pts": [["2026-08-01", 1000.0], ["2026-08-02", 12345]]}, "junk"]
    workouts = [{"key": "other", "start": "2026-08-01T10:00:59"}]
    yield {"items": items, "have": {"metrics": metrics, "exercise": workouts}}
    yield {"items": items, "tz": "America/New_York", "have": {
        "tz": "Europe/Paris", "metrics": metrics[:1],
        "bp_readings": [["2026-08-01T11:01:00Z", 120.04, 80, None, None, "Made-up app"], ["bad", 1, 2, 3, 4, 5],
                        ["2026-08-01T07:00:00", 1]],
        "glucose_readings": [["2026-08-01T07:00:00", 100, None, "Typed in", None]],
        "temp_readings": [["2026-07-31T23:59:00", 37.0, None, "Typed in"]],
        "spo2_readings": [["2026-08-02T00:00:00", 97, None, "Typed in"]]}}
    yield {"items": items, "have": {
        "tz": "Europe/Paris", "bp_readings": [["2026-08-01T05:00:30+00:00", 120, 80, None, None, "Made-up app"]],
        "glucose_readings": [["2026-08-01T05:02:00Z", 99, None, "Made-up app"]],
        "temp_readings": [["2026-08-01T00:01:00", 37, None, "Made-up app"]],
        "spo2_readings": [["2026-08-01T21:59:00Z", 96, None, "Typed in"]]}}
    yield {"items": items, "have": {"tz": "Nowhere/None", "bp_readings": [["2026-08-01T07:00:00Z", 120, 80, 1, 2, "a"]]}}
    # the phone's a minute before; typed for that minute with other values, beside the phone's; "Z" where a "T" goes
    yield {"items": items, "have": {"tz": "UTC", "bp_readings": [["2026-08-01T06:59:00Z", 120, 80, None, None, "app"]],
                                    "glucose_readings": [["2026-08-01T07:00:00", 88, None, "Typed in"],
                                                         ["2026-08-01T07:01:00", 99, None, "app"]],
                                    "spo2_readings": [["2026-08-01Z23:59:00", 97, None, "Typed in"]]}}
    yield {"items": items, "keys": ["manual:h:none"], "have": {"exercise": [{"start": None}]}}
    _, manual_items, _, _ = modules()
    taken = manual_items._hkey("payment", "2026-08-01", "p", 1.0)
    run = manual_items._hkey("workout", "2026-08-01T10:00:00", "run", 30)
    yield {"items": items, "keys": [taken, taken + ":2"], "have": {"exercise": [{"key": run}]}}


# ---------------------------------------------------------------- drawn at random

DATES = ["2026-03-04", "2026-03-04", "2027-01-02", "2027-01-03", "2027-01-05", "03/04/2026", "13/04/2026", "3.4.2026",
         "04-13-2026", "3 Apr 2026", "Apr 3, 2026", "20260304", "2026-03-04 10:30", "2026-03-04T23:59:59-05:00", "1899-01-01",
         "", "", "yesterday", "2026-02-29"]
TIMES = ["", "", "", "7:30", "12:00", "00:00", "11:59 pm", "25:00", "noon", "9h15", "10:00+02:00"]
WORDS = ["", "", "Glucose", "a  b", "\u00c9t\u00e9", "\u00df", "Made-up", "o'k", "x\ny", "Pharmacy", "MRI", "lab work",
         "denied", "Office visit", "\u0130", "physical therapy"]
NUMBERS = ["", "", "0", "1", "2.5", "72", "120", "98.6", "37", "5.5", "99", "1,250", "12,50", "1 250", "-3", "(4)",
           "$7", "USD 8", "1e3", "1e999", "nan", "x", "\u0663\u0664", "100 bpm", "70 kg", "60in", "150 lb", "45 min",
           "97%", "120/80", "80/120", "5'7", "5 ft 7 in", "170 CM", "1.005", "2.675", "200000", "1234567.891"]
UNITS = ["", "", "F", "C", "\u00b0F", "\u00b0c", "kg", "lb", "KG", "cm", "in", "IN", "mmol/L", "mg/dL", "mmol / l", "K"]
NUMBER_FIELDS = {"supply", "billed", "paid", "owe", "ded", "amount", "bp", "hr", "temp", "height", "spo2", "resp", "weight",
                 "steps", "sys", "dia", "pulse", "glucose", "minutes"}
CHOICES = {"hsa": ["", "", "HSA", "FSA", "x"], "meal": ["", "before", "After a meal", "other", "x"],
           "doctype": ["", "document", "letter", "x"], "category": ["", "", "Pharmacy", "Imaging & tests", "x"],
           "upload": ["", "7", "7", "8", "x"], "file": ["", "scan.pdf", "x-ray.PNG", "bad.pdf", "a.txt"],
           "status": ["", "Active", "Paid", "Denied", "NOT COVERED"]}


def drawn_value(rnd, f):
    if f in ("date", "admit", "discharge", "start"):
        return rnd.choice(DATES[:14] if rnd.random() < 0.8 else DATES)
    if f in ("stop", "since"):
        return rnd.choice(DATES)
    if f in ("time", "admit_time", "discharge_time"):
        return rnd.choice(TIMES)
    if f in CHOICES:
        return rnd.choice(CHOICES[f])
    if f.endswith("_unit"):
        return rnd.choice(UNITS)
    if f in NUMBER_FIELDS:
        return rnd.choice(NUMBERS)
    return rnd.choice(WORDS)


def drawn(seed):
    """A made-up save: rows and items of every kind, well and badly typed"""
    _, manual_items, _, _ = modules()
    rnd = random.Random(seed)
    items = []
    for _ in range(rnd.randint(1, 5)):
        kind = rnd.choice(list(manual_items.FIELDS))
        items.append(item(kind, **{f: drawn_value(rnd, f) for f in manual_items.FIELDS[kind] if rnd.random() < 0.85}))
    rows = []
    for _ in range(rnd.choice((0, 0, 1, 3))):
        row = {"date": drawn_value(rnd, "date"), "time": drawn_value(rnd, "time"), "test": rnd.choice(WORDS),
               "value": rnd.choice(NUMBERS + ["<5", ">=60", "18.1 H", "neg"]), "unit": rnd.choice(UNITS),
               "range": rnd.choice(["", "1-5", "<5", "> 60", "x"]), "low": rnd.choice(["", "3", "9"]),
               "high": rnd.choice(["", "3", "9"]), "flag": rnd.choice(["", "H", "Low", "critical", "see note"])}
        rows.append({k: v for k, v in row.items() if v})
    return {"rows": rows, "items": items}


DRAWN = 100


def lines():
    for i, items in enumerate(ITEM_CASES):
        yield answer(f"items{i}", {"items": items})
    for i, rows in enumerate(row_cases()):
        yield answer(f"rows{i}", {"rows": rows})
    for i, sent in enumerate(save_cases()):
        yield answer(f"save{i}", sent)
    for seed in range(DRAWN):
        yield answer(f"drawn{seed}", drawn(seed))
    for i, sent in enumerate(have_cases()):
        yield answer(f"have{i}", sent)
