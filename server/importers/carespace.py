"""CareSpace / OncoEMR patient-portal export: the reader build.py has had since the start, as an importer.

The export is a folder (often zipped, sometimes inside a folder of its own) laid out like this:

    api/lab_results.json        {"data": [lab result, ...]}: one result per test, with its panel's id
    api/lab_panels.json         {"data": [{"id", "testName"}, ...]}: the panels (orders) the results belong to
    carespace_ccd_full.xml      the full-range C-CDA (preferred), or carespace_ccd.xml (the portal's default window)
    documents/<date>_<type>_<title>.pdf

Lab results become one hidden `labitem` per panel and day under a `lab` day event, and a chart series for each test,
named as lab-aliases.json names it where it knows the test and as the export does where it doesn't (#851: those were
left in the drawer alone), a value that isn't a number among its text results. The C-CDA's narrative tables give visits (future ones become `upcoming`), medications,
problems and vitals, its entries allergies, vaccines and family history, and any other section is named as left out; a
medication without a date is named as left out too;
weights go to `clinicWeights`. build.py reads a CareSpace export through this module, with
the clinic's name and tag from sources.json (parse's org= and tag=).

The organisation is the C-CDA's custodian (or its author's organisation). An export that names neither is
labelled DEFAULT_ORG, with a warning asking the person to rename the source. Encounters dated after the C-CDA was
made are upcoming (build.py compares with today; the export's own date keeps the output the same every time).

Keys: "carespace:labitem:<day>|<panel lower-cased>" (results are grouped by day and panel name, so no single
source record owns a labitem), "carespace:labday:<day>", "carespace:document/<file name>", and "carespace:h:" plus a
hash of the identifying fields for visits, upcoming visits, medications and problems, which have no ids in the
export. A document says whose it is where the export names its clinic ("ver": {"source": the clinic}, #968), as
another clinic's export can have a document of the same name. Series: "loinc:<code>" or "carespace:name|<name lower-cased>", with "|<unit>" when a test is split by unit.
"""
import collections, hashlib, json, posixpath, re

from . import ccda, common
from .common import opened, text_results, under
from .common import (JSON_MEMORY, NUMBER, comparator, fahrenheit, iso, json_cost, json_too_large, kept_flag, lab_day_sub, lab_day_title, loinc_of, number_text,
                     pounds, range_edge, range_text, real, says_a_date, says_impossible_dates, series_name, unit_split, units_not_known,
                     value_number, ymd)

NAME = "carespace"
LABEL = "CareSpace / OncoEMR portal export"
DEFAULT_ORG = "CareSpace clinic"

RESULTS, PANELS = "api/lab_results.json", "api/lab_panels.json"
CCDS = ("carespace_ccd_full.xml", "carespace_ccd.xml")   # first found wins
MAX_BYTES = ccda.MAX_BYTES   # each file, as a C-CDA (#1218: parsed at about 22 times its size)
H = "{urn:hl7-org:v3}"
NS = {"h": "urn:hl7-org:v3"}

TABLES = ("ENCOUNTERS", "PROCEDURES", "MEDICATIONS", "PROBLEMS", "VITAL SIGNS", "RESULTS")   # sections read by their tables; the results are the api/'s

VITALS = [("Body weight", "Weight", "lb"), ("Body height", "Height", "in"), ("Body temperature", "Temperature", "°F"),
          ("Heart rate", "Heart rate (clinic)", "bpm"), ("Systolic", "Blood pressure, systolic", "mmHg"),
          ("Diastolic", "Blood pressure, diastolic", "mmHg"),
          # LOINC's long names, as some exports write them ("Intravascular systolic Arterial system Pres Pt Qn")
          ("Intravascular systolic", "Blood pressure, systolic", "mmHg"),
          ("Intravascular diastolic", "Blood pressure, diastolic", "mmHg"), ("Oxygen saturation", "SpO2 (clinic)", "%"),
          ("Respiratory rate", "Respiratory rate (clinic)", "/min"), ("Body mass index", "BMI", "kg/m²")]
VISIT_RENAME = {"Chart Check, patient results": "Chart review", "CALL OUT TO PATIENT": "Phone call",
                "PCM RN 30min": "Nurse care management", "RN Lab Fax": "Chart review"}
CHART_NOTE = ("No visit took place: the clinic's system logs chart activity, such as reviewing results sent from other "
              "hospitals, as an encounter. Most of these fall within a few days after a lab draw.")
DOC_RE = re.compile(r"(\d{4}-\d{2}-\d{2})_([^_]+)_(.+?)(?:_\d+)?\.pdf$", re.ASCII)


def hkey(*fields):
    return NAME + ":h:" + hashlib.sha256("\x1f".join(str(f or "").strip().lower() for f in fields).encode()).hexdigest()[:16]


# ------------------------------------------------------------------ finding the export

def _root(files):
    """The folder inside the upload that holds api/lab_results.json and api/lab_panels.json ("" or "x/"), or None."""
    hits = sorted((p[:-len(RESULTS)] for p in files if p == RESULTS or p.endswith("/" + RESULTS)),
                  key=lambda r: (r.count("/"), r))
    for r in hits:
        if r + PANELS in files:
            return r
    return None


def exports(files):
    """(importers.unread) {root: files} of each export: its own folders and visit records."""
    roots = {p[:-len(RESULTS)] for p in files if p == RESULTS or p.endswith("/" + RESULTS)}
    roots = {r for r in roots if r + PANELS in files}
    return under(files, roots, lambda _, below: below.startswith(("api/", "documents/")) or below in CCDS)


def reads(files):
    """(importers.unread) parse() reads one export (_root)."""
    return exports(files).get(_root(files), set())


def _head(path, n=4096):
    try:
        with opened(path) as f:
            return f.read(n).decode("utf-8", "replace")
    except OSError:
        return ""


def detect(files):
    """1.0 with the api/ JSON pair and a carespace_ccd*.xml beside it, 0.97 with the pair alone (above the C-CDA
    importer's 0.95, which a CareSpace C-CDA would get), 0 otherwise."""
    root = _root(files)
    if root is None or not _head(files[root + RESULTS]).lstrip().startswith("{"):
        return 0.0
    return 1.0 if any(root + c in files for c in CCDS) else 0.97


# ------------------------------------------------------------------ reading

def _json(files, rel):
    if json_cost(files[rel]) > JSON_MEMORY:   # read whole, into objects (#1186)
        raise json_too_large(rel)
    with opened(files[rel]) as f:
        raw = f.read(MAX_BYTES + 1)
    if len(raw) > MAX_BYTES:
        raise ValueError(f"{rel} is larger than {MAX_BYTES // 1024 ** 2} MB, too large for a portal export.")
    try:
        doc = common.json_loads(raw.decode("utf-8-sig"), rel)
    except common.TooDeep:
        raise
    except (UnicodeDecodeError, ValueError):
        raise ValueError(f"{rel} isn't readable JSON. The export may be cut short; try downloading it again.") from None
    rows = doc.get("data") if isinstance(doc, dict) else None
    if not isinstance(rows, list):
        raise ValueError(f"{rel} doesn't look like a CareSpace export: it has no \"data\" list.")
    return [r for r in rows if isinstance(r, dict)]


def _ccd(files, rel):
    """The CCD's root, read by ccda's loader with its refusals: a declaration, a document over 25 MB, more tags or a
    larger tree than a health summary has (#1186: read with ET.fromstring, 16 MB of "<a/>" was a tree of 400 MB)."""
    with opened(files[rel]) as f:
        raw = f.read(ccda.MAX_BYTES + 1)
    return ccda.load_bytes(rel, raw)


def _text(el):
    return " ".join("".join(el.itertext()).split()) if el is not None else ""


def _org(ccd):
    for path in ("h:custodian/h:assignedCustodian/h:representedCustodianOrganization/h:name",
                 "h:author/h:assignedAuthor/h:representedOrganization/h:name"):
        name = _text(ccd.find(path, NS))
        if name:
            return name
    return None


def _table(root, title):
    """The rows of a C-CDA section's narrative table, as {header: cell text}."""
    for sec in root.iter(H + "section"):
        t = sec.find("h:title", NS)
        if t is not None and (t.text or "").strip().upper() == title.upper():
            tb = sec.find("h:text//h:table", NS)
            if tb is None:
                return []
            hdr = [" ".join("".join(th.itertext()).split()) for th in tb.iter(H + "th")]
            rows = []
            for tr in tb.iter(H + "tr"):
                tds = [" ".join("".join(td.itertext()).split()) for td in tr.findall("h:td", NS)]
                if tds:
                    rows.append(dict(zip(hdr, tds)))
            return rows
    return []


def _cda_time(v):
    m = re.match(r"(\d{4})(\d{2})(\d{2})(\d{2})?(\d{2})?", v or "", re.ASCII)
    if not m:
        return None
    y, mo, d, hh, mi = m.groups()
    return real(f"{y}-{mo}-{d}T{hh or '12'}:{mi or '00'}:00")   # None for 20260230: not another day (#1360)


# ------------------------------------------------------------------ parse

@says_impossible_dates
def parse(files, org=None, tag=None):
    """`org` names the clinic instead of the C-CDA's custodian, and `tag` is the source tag on lab points and lab days
    instead of the clinic's name: build.py takes both from sources.json."""
    root = _root(files)
    if root is None:
        raise ValueError(f"This isn't a CareSpace export: there's no {RESULTS} with {PANELS} beside it.")
    results, panels = _json(files, root + RESULTS), _json(files, root + PANELS)
    panels = {p.get("id"): p for p in panels}
    ccd_rel = next((root + c for c in CCDS if root + c in files), None)
    ccd = _ccd(files, ccd_rel) if ccd_rel else None
    common.passed_over(*(r for r in reads(files) if r[len(root):] not in CCDS and not r.lower().endswith((".csv", ".tsv"))))   # (those hold records)
    common.took(root + RESULTS, root + PANELS, *([ccd_rel] if ccd_rel else []))
    warnings = []
    left = common.LeftOut(warnings)
    if ccd is not None:
        ccda.whose(ccd)
    said = _org(ccd) if ccd is not None else None   # (#968) the clinic as the export names it
    org = org or said
    if not org:
        org = DEFAULT_ORG
        warnings.append(f'The export doesn\'t name the clinic, so its records are labelled "{DEFAULT_ORG}". '
                        "Rename the source to the clinic's name.")
    tag = tag or org   # source tag on lab points and lab days, as the other importers use the organisation's name

    events, details, labs = [], {}, {}
    panel_votes = collections.defaultdict(collections.Counter)
    clinic_w = {}
    keys, dupes = set(), collections.Counter()

    def add(t, kind, title, sub="", detail=None, key=None, **extra):
        if key in keys:
            dupes[kind] += 1
            return None
        keys.add(key)
        e = {"id": len(events) + 1, "t": t, "k": kind, "title": title, "sub": sub}
        e.update({k: v for k, v in extra.items() if v not in (None, "", [])})
        e["key"] = key
        if detail:
            details[e["id"]] = detail
        events.append(e)
        return e["id"]

    # ---- lab results
    by_day = collections.defaultdict(lambda: collections.defaultdict(list))
    first_t = {}
    no_date, no_name = [], 0
    for r in results:
        v, ref = r.get("value") or {}, r.get("referenceRange") or {}
        if not isinstance(v, dict):
            v = {"value": v}
        t = r.get("observationDateTz") or r.get("observationDate")
        if not t or not says_a_date(t):
            no_date.append(r.get("name"))
            continue
        if not ymd(t) or not iso(t):   # not on the calendar or the clock (#1360): left out, said once by the parse's own warning
            continue
        if not r.get("name"):
            no_name += 1
            continue
        first_t.setdefault(t[:10], t)
        lo, hi = ref.get("lowerLimit"), ref.get("upperLimit")
        if lo is None and hi is None:   # a range only displayed ("<5"): the one parser of a range as text (#836: dropped)
            lo, hi, _ = range_text(r.get("referenceRangeDisplay"))
        edge = range_edge(r.get("referenceRangeDisplay"), lo, hi)   # its limits as displayed: "<5" leaves 5 out (#780)
        x = value_number(v.get("value"))   # "4.1", "<0.5", "4,5": the one reader of a number (#870)
        # by the one rule (common.kept_flag, #817): H or L as coded; "A" or "AA" by the range, else kept so; uncoded,
        # against the range ("<0.5" against a low of 0.5 is low, #752)
        flag = kept_flag(r.get("interpretationCode"), x, lo, hi, comparator(v.get("value")), edge)
        unit = v.get("unit") or ref.get("unit") or ""
        pan = (panels.get(r.get("labPanelRecordId")) or {}).get("testName") or "Lab panel"
        by_day[t[:10]][pan].append([r["name"], v.get("value"), unit, r.get("referenceRangeDisplay") or "", flag])
        # its series: lab-aliases.json's name where it knows the test, else the export's own, as every other importer
        # names one (#851: one it didn't know was in the drawer alone, with no word); a value that isn't a number is
        # its series' text result, as theirs are
        canon = series_name(r["name"], None, pan).strip()
        raw = str(v.get("value") if v.get("value") is not None else "").strip()
        if x is None and not raw:
            continue
        name = canon
        if name in labs and unit_split(labs[name]["unit"]) != unit_split(unit) and (x is not None or unit and labs[name]["unit"]):
            name = f"{canon} ({org})"
        s = labs.setdefault(name, {"unit": unit, "pts": [], "txt": [], "base": canon})
        if x is not None:
            s["pts"].append([iso(t), x, lo, hi, flag, str(v.get("value")), tag] + ([edge] if edge else []))
        else:
            s["txt"].append([iso(t), raw])
        panel_votes[name][pan] += 1
    if n := len(no_date):
        left.add(f"{n} lab result{'s' if n != 1 else ''} had no date and {'were' if n != 1 else 'was'} left out.",
                 n, "result has no date", "results have no date", each=no_date)
    if no_name:
        left.add(f"{no_name} lab result{'s' if no_name != 1 else ''} had no test name and {'were' if no_name != 1 else 'was'} left out.",
                 no_name, "result has no test name", "results have no test name")
    for day, pans in by_day.items():
        ids = []
        for pan, rows in pans.items():
            i = add(iso(first_t[day]), "labitem", pan, org,
                    {"type": "result", "order": pan, "name": pan, "lab": org, "rows": rows, "report": [], "comments": []},
                    key=f"{NAME}:labitem:{day}|{pan.strip().lower()}", abn=sum(1 for r in rows if r[4]) or None, hidden=1)
            if i:
                ids.append(i)
        n = sum(len(r) for r in pans.values())
        add(iso(first_t[day]), "lab", lab_day_title(n, org), lab_day_sub(sorted(pans)), {"type": "labday", "ids": ids},
            key=f"{NAME}:labday:{day}", abn=sum(1 for rows in pans.values() for r in rows if r[4]) or None, src=tag)

    # ---- the C-CDA: weights in its entries, then its narrative tables
    upcoming, problems, family = [], [], []
    if ccd is None:
        warnings.append("The export has no carespace_ccd.xml, so only its lab results and documents were read "
                        "(no visits, medications, problems or vitals).")
    else:
        odd_units = set()   # (what was measured, its unit, its day, its value) of readings in a unit not known
        made_el = ccd.find("h:effectiveTime", NS)
        made = ymd(made_el.get("value")) if made_el is not None else None   # no date: every encounter is a past visit
        for obs in ccd.iter(H + "observation"):
            code = obs.find("h:code", NS)
            if code is None or code.get("code") != "29463-7":
                continue
            val, et = obs.find("h:value", NS), obs.find("h:effectiveTime", NS)
            if val is None or et is None:
                continue
            low = et.find("h:low", NS)
            t = _cda_time(et.get("value") or (low.get("value") if low is not None else None))
            x = number_text(val.get("value"))
            lb = pounds(x, val.get("unit"))
            if x is None or lb is None:
                if x is not None and t:
                    odd_units.add(("weight", val.get("unit") or "", t[:10], x))
                continue
            if t and 1 < lb < 600:   # from 1 lb: a baby's weight too (#196)
                clinic_w.setdefault(t[:16], [t, round(lb, 1), org])

        procs_by_day = collections.defaultdict(list)
        for r in _table(ccd, "PROCEDURES"):
            d = ymd(r.get("Date and Time (Range)"))
            if d:
                procs_by_day[d].append(r.get("Description", ""))
        up_keys = set()
        for r in _table(ccd, "ENCOUNTERS"):
            d = ymd(r.get("Encounter date"))
            if not d:
                continue
            procs = [p for p in procs_by_day.get(d, []) if p]
            where = r.get("Location") or ""
            main = next((p for p in procs if re.search(r"^(MD |RN Visit|PT )|Eval|Infusion|Inj", p)), "") or (procs[0] if procs else "")
            enc = r.get("Encounter") or ""
            title = ("Hospital visit" if "hospital care" in enc.lower() or enc.startswith("9922") or enc.startswith("9923") else
                     "Physical therapy" if "Occupational Therapy" in where or main.startswith("PT") else
                     "Doctor visit" if main.startswith("MD") else "Nurse visit" if main.startswith("RN") else
                     "Cancellation" if main.startswith("Cancel") else "No-show" if main.startswith("No Show") else
                     main if main else ("Clinic visit" if where else "Chart review"))
            dx = "; ".join(dict.fromkeys(x.strip() for x in (r.get("Diagnosis") or "").split(";") if x.strip()))
            procs = list(dict.fromkeys(procs))
            title = VISIT_RENAME.get(title, title)
            key = hkey("encounter", d, enc, r.get("Performer"), where, dx)
            if made and d > made:
                if key in up_keys:
                    dupes["upcoming"] += 1
                    continue
                up_keys.add(key)
                upcoming.append({"t": d, "title": title, "who": r.get("Performer", ""), "where": where, "dx": dx, "procs": procs, "key": key})
                continue
            add(iso(d), "visit", title, " · ".join(x for x in [r.get("Performer"), org] if x),
                {"type": "visit", "where": where, "who": r.get("Performer", ""), "dx": dx, "procs": procs, "src": org,
                 "note": CHART_NOTE if title == "Chart review" else ""}, key=key)
        undated, unread_date = [], []
        for r in _table(ccd, "MEDICATIONS"):
            if ccda._in_error(r.get("Status")):
                continue
            d = ymd(r.get("Date"))
            if d:
                add(iso(d), "med", r.get("Medications", "Medication"), " · ".join(x for x in [r.get("Instructions"), r.get("Status")] if x),
                    {"type": "med", "instructions": r.get("Instructions"), "status": r.get("Status"), "src": org},
                    key=hkey("med", d, r.get("Medications"), r.get("Instructions"), r.get("Status")))
            elif (name := r.get("Medications") or r.get("Instructions")) and not says_a_date(r.get("Date")):   # (one not on the calendar is said by the parse's own warning)
                (unread_date if (r.get("Date") or "").strip() else undated).append(name)
        for names, unread in ((undated, False), (unread_date, True)):
            if names:
                warnings.append(ccda.undated_said(ccd_rel, names, unread))
        doc, coded = ccda.Doc(ccd_rel, ccd), ccda._Out()   # allergies, vaccines and family history: where they have entries
        doc.org = doc.src = org
        for read in (ccda._allergies, ccda._immunizations, ccda._family):
            read(doc, coded)
        for x in coded.events + coded.problems + coded.family:
            # (its key the C-CDA importer's: that file added by itself holds the same record)
            if said and ":h:" not in x["key"]:   # (#968) named by its own id: whose it is
                x["ver"] = {"source": said}
        for e in coded.events:
            add(e["t"], e["k"], e["title"], e["sub"], coded.details.get(e["id"]), key=e["key"], ver=e.get("ver"))
        family = coded.family
        read = {k for k, had in (("allergies", coded.problems), ("immunizations", coded.events), ("family", family)) if had}
        unread = {t: n for t, n in ccda.unread_sections(doc, read | {"results"}).items() if t.upper() not in TABLES}
        for sec in ccd.iter(H + "section"):   # a section of weights alone is read, whatever its title
            if any(c.get("code") == "29463-7" for at in ("h:entry/h:observation/h:code", "h:entry/h:organizer/h:component/h:observation/h:code")
                   for c in sec.iterfind(at, NS)):
                unread.pop(_text(sec.find("h:title", NS))[:60], None)
        if unread:
            warnings.append(f"The export's sections Sanguity doesn't read were left out: {ccda.sections_said(unread)}. "
                            "Add what you need from them by hand.")
        prob_keys = set()
        for r in _table(ccd, "PROBLEMS"):
            if ccda._in_error(r.get("Status")):
                continue
            p = {"name": r.get("Problem"), "type": r.get("Problem Type"), "date": ymd(r.get("Date Observed")),
                 "status": r.get("Status"), "src": org,
                 "key": hkey("problem", r.get("Problem"), r.get("Problem Type"), r.get("Date Observed"), r.get("Status"))}
            if p["key"] in prob_keys:
                dupes["problem"] += 1
                continue
            prob_keys.add(p["key"])
            problems.append(p)
        problems += coded.problems
        for r in _table(ccd, "VITAL SIGNS"):
            obs, d = r.get("Observation", ""), ymd(r.get("Date Recorded"))
            m = re.match(rf"\s*({NUMBER})\s*((?:deg(?:rees)?\s*)?[^\s\d(),;]*)", r.get("Value", ""))   # "72 bpm", "98,6 F": by number_text (#870)
            hit = next((v for v in VITALS if obs.lower().startswith(v[0].lower())), None)
            x, u = (number_text(m.group(1)), m.group(2)) if m else (None, "")
            if not (d and x is not None and hit):
                continue
            if u and hit[1] in ("Weight", "Temperature"):   # with no unit: in lb or °F, as the table's are
                said_x, x = x, (pounds if hit[1] == "Weight" else fahrenheit)(x, u)
                if x is None:
                    odd_units.add((hit[1].lower(), u, d, said_x))
                    continue
                x = said_x if x == said_x else round(x, 1)   # as given where nothing was converted
            if hit[1] == "Weight":   # charted with the scale's weights, not as a series
                clinic_w.setdefault(iso(d)[:16], [iso(d), x, org])
                continue
            if hit[1] == "Height" and u.lower() == "cm":
                x = round(x / 2.54, 1)
            s = labs.setdefault(hit[1], {"unit": hit[2], "pts": [], "base": hit[1], "vital": True})
            s["pts"].append([iso(d), x, None, None, "", r.get("Value", ""), tag])
            panel_votes[hit[1]]["Vitals"] += 1
        if odd_units:
            warnings.append(units_not_known(odd_units))

    # ---- documents/<date>_<type>_<title>.pdf
    for rel in sorted(p for p in files if p.startswith(root + "documents/") and "/" not in p[len(root + "documents/"):]):
        name = posixpath.basename(rel)
        mm = DOC_RE.match(name)
        if mm and iso(mm.group(1)):   # a name's date that isn't on the calendar: left out, said (#1360)
            d, typ, title = mm.groups()
            add(iso(d), "document", title, f"{typ} · {org}", {"type": "file", "url": rel, "ext": "pdf"},
                key=f"{NAME}:document/{name}", ver={"source": said} if said else None)   # (#968) whose, as the export says
    upcoming.sort(key=lambda x: x["t"])

    # ---- lab series: one value repeated at one time counts once (two of a day are two)
    by_base = collections.Counter(s["base"] for s in labs.values())
    series = []
    for name, s in labs.items():
        seen, pts = set(), []
        for p in s["pts"]:
            k = (p[0][:16], round(p[1], 4))
            if k not in seen:
                seen.add(k)
                pts.append(p)
        pts.sort()
        loinc = loinc_of(name) or loinc_of(s["base"])
        key = (f"loinc:{loinc}" if loinc else f"{NAME}:{'vital' if s.get('vital') else 'name'}|{s['base'].lower()}")
        if by_base[s["base"]] > 1:
            key += f"|{s['unit']}"
        panel = panel_votes[name].most_common(1)[0][0] if panel_votes[name] else ""
        series.append({"name": name, "unit": s["unit"], "panel": panel, "n": len(pts),
                       **({"loinc": loinc_of(name)} if loinc_of(name) else {}), "key": key, "pts": pts,
                       "txt": text_results(s.get("txt"))})   # its text results, as the other importers keep them
    series.sort(key=lambda s: (-s["n"], s["name"]))

    if dupes:
        n = sum(dupes.values())
        left.add(f"{n} entr{'ies' if n != 1 else 'y'} repeated another exactly and {'were' if n != 1 else 'was'} left out.",
                 n, "entry repeats another exactly", "entries repeat others exactly", so=("it's added once", "each is added once"))
    left.say()
    order = sorted(events, key=lambda e: e["t"])
    return {"data": {"source": f"CareSpace export · {org}", "events": order, "details": details, "labs": series,
                     "upcoming": upcoming, "problems": problems, "costs": [],
                     "clinicWeights": sorted(clinic_w.values()), **({"familyHistory": family} if family else {})},
            "warnings": warnings}
