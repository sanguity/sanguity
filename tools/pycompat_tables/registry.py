"""registry: what 0.4.2's `importers.read` answers for an upload, and `importers.ahead_of_today`. A "read" row is
[scenario] and then the answer: {"said": the dict, "found": the importer told of}, {"refused": the words, "found"}, or {"failed"} where 0.4.2
fails without words.
A scenario is {"files": [[path, text]], and of "name", "phone", "cycle", "choose", "zips", "offered", "again" and
"maps" those it gives}. An "ahead" row is [data, today], and the note or null."""
import contextlib
import datetime
import json
import os
import tempfile

from pycompat_tables._labs import ROOT, line, server

CRATE = "records"
UNICODE = "15.0.0"

FIXTURES = os.path.join(ROOT, "tests", "fixtures")
NOW = "2027-01-01T12:00:00+00:00"
LABS = "Date,Test,Value,Unit\n2026-03-02,Potassium,4.1,mmol/L\n"
BANK = "Date,Description,Amount\n03/02/2026,LAKESIDE CLINIC (FICTIONAL) COPAY,-40.00\n"
README = "Sanguity export: Robin Example (made up)\n"


def fixture(*parts):
    with open(os.path.join(FIXTURES, *parts), encoding="utf-8", newline="") as f:
        return f.read()


def uhc(**claim):
    """A UnitedHealthcare export of one medical claim, with `claim` in it"""
    entry = {"claimKey": "K1", "claimId": "UH1", "claimType": "MEDICAL", "serviceDate": "2026-03-01",
             "providerName": "Northfield", "claimStatus": "PROCESSED",
             "balance": {"totalBilledAmount": {"value": "10.00"}, "healthPlanPays": {"value": "5.00"},
                         "patientResponsibility": {"value": "5.00"}}}
    details = {"healthCareClaimDetails": claim.pop("detail", {})}
    entry.update(claim)
    return json.dumps({"list": [entry], "details": {entry.get("claimKey") or "K1": {"a": details}}})


def bcbs(**claim):
    entry = {"claimId": "BC1", "claimType": "Professional", "serviceFromDate": "2026-03-01T00:00:00",
             "claimStatus": "Processed", "isClaimDenied": False, "billedChargeAmount": 10.0, "bcbsnePaidAmount": 5.0,
             "memberPayableAmount": 5.0, "renderingProvider": {"fullName": "DR. AVERY LIN"},
             "serviceLines": [{"serviceTitle": "VISIT", "procedureCode": "99213", "billedChargeAmount": 10.0}]}
    entry.update(claim)
    return json.dumps({"details": {"C-1": entry}})


def data(events=None, **more):
    events = [{"id": 1, "t": "2026-03-02", "k": "document", "title": "Paper"}] if events is None else events
    return json.dumps({"events": events, "details": {}, **more})


def exported(**more):
    return [["data.json", data(**more)], ["README.txt", README]]


def scenarios():
    claim = "claims.json"
    # what a claim may not hold
    for bad in ({"claimId": 5}, {"claimId": True}, {"claimId": []}, {"claimId": {}}, {"claimStatus": ["a"]},
                {"claimStatus": 5}, {"providerName": 0}, {"providerName": {}}, {"providerName": False},
                {"providerName": []}, {"lastServiceDate": 0},
                {"detail": {"network": 5}}, {"detail": {"claimLines": [{"serviceDate": 5}]}},
                {"detail": {"claimLines": [{"procedureCode": 0}]}},
                {"detail": {"claimLines": [{"denialCodes": [5]}]}},
                {"claimType": "PHARMACY", "detail": {"rxNumber": 5}},
                {"claimType": "PHARMACY", "detail": {"drugName": 0}},
                {"claimType": "PHARMACY", "claimStatus": True}):
        yield {"files": [[claim, uhc(**bad)]]}
    line_ = {"serviceTitle": "VISIT", "billedChargeAmount": 10.0}
    for bad in ({"claimId": 5}, {"claimStatus": 5}, {"claimStatus": True}, {"claimStatus": {}},
                {"serviceLines": [dict(line_, deniedReasons="x")]}, {"serviceLines": [dict(line_, deniedReasons=[5])]},
                {"serviceLines": [dict(line_, serviceTitle=["a"])]}):
        yield {"files": [[claim, bcbs(**bad)]]}
    yield {"files": [[claim, uhc()]]}
    yield {"files": [[claim, bcbs()]]}
    # names: none, one unknown, and what reads a thing it was told to
    yield {"files": [["a.bin", "x"]]}
    yield {"files": [["a.bin", "x"]], "name": "nothing'such"}
    yield {"files": [["labs.csv", LABS]], "name": ""}
    # columns to match
    odd = fixture("csv", "odd_headers.csv")
    yield {"files": [["odd.csv", odd]]}
    yield {"files": [["odd.csv", odd], ["more/odd.csv", odd]]}
    yield {"files": [["odd.csv", odd]], "phone": True}
    yield {"files": [["odd.csv", odd]], "maps": [{"id": 7, "headers": "odd.csv", "columns": {"0": "date", "1": "test", "2": "value", "3": "unit"}}]}
    yield {"files": [["odd.csv", odd], ["b.csv", "a,b,c\n2026-01-02,Iron,5\n"]],
           "maps": [{"id": 7, "headers": "odd.csv", "columns": {"0": "date", "1": "test", "2": "value"}}]}
    many = [[f"f{i:02}.csv", f"h{i},x{i},y{i}\n2026-01-02,Iron,5\n"] for i in range(11)]
    yield {"files": many}
    yield {"files": [["odd.csv", odd]], "again": True}
    yield {"files": [["a.bin", "x"]], "again": True}
    yield {"files": [["notes.csv", "just words\n"]]}
    # one importer picked, the rest named
    labs = [["labs.csv", LABS]]
    for n in (1, 5, 6, 7):
        files = [["claims.json", uhc()]] + [[f"labs{i}.csv", LABS] for i in range(n)]
        yield {"files": files, "name": "uhc"}
        yield {"files": files, "name": "uhc", "phone": True}
    yield {"files": [["labs.csv", LABS], ["claims.json", uhc()], ["notes.txt", "hello"], [".hidden", "x"],
                     ["Thumbs.db", "x"], ["photo.jpg", ""], ["inner.zip", ""]]}
    yield {"files": [["claims.json", uhc()], ["b/labs.csv", LABS]], "zips": {"b/labs.csv": "b.zip"}, "name": "uhc"}
    yield {"files": [["claims.json", uhc()], ["b/labs.csv", LABS]], "zips": {"b/labs.csv": "b.zip"}, "name": "uhc",
           "offered": ["b/labs.csv"]}
    yield {"files": [["claims.json", uhc()], ["z/inner.zip", ""], ["z/x.txt", "x"]], "name": "uhc",
           "zips": {"z/inner.zip": "z.zip", "z/x.txt": "z.zip"}}
    yield {"files": [["a.csv", LABS], ["b.csv", BANK]], "name": "csv"}
    yield {"files": [["labs.csv", LABS], ["bank.csv", BANK]]}
    yield {"files": [["labs.csv", "Date,Test,Value\n"], ["claims.json", uhc()]], "name": "csv"}
    yield {"files": [["claims.json", uhc()], ["bad.csv", "Date,Test\n2026-01-02,Iron\n"]], "name": "uhc"}
    yield {"files": [["claims.json", uhc()], ["labs.csv", LABS]], "name": "csv", "phone": True}
    yield {"files": [["claims.json", "{"], ["labs.csv", LABS]], "name": "uhc"}
    yield {"files": [["claims.json", "{"], ["labs.csv", LABS]], "name": "uhc", "phone": True}
    yield {"files": [["labs.csv", LABS], ["claims.csv", fixture("importers", "claims-csv", "eob", "claims.csv")],
                     ["bad.csv", "Date,Test,Value\n,,\n"]], "name": "csv"}
    # ties: both read claims
    yield {"files": [["a.json", uhc()], ["b.json", bcbs()]]}
    # an export of its own holds another's upload
    yield {"files": exported() + [["uploads/1/claims.json", uhc()]]}
    yield {"files": exported() + [["claims.json", uhc()]]}
    apple = fixture("importers", "apple-health", "ecg", "apple_health_export", "export.xml")
    yield {"files": exported() + [["uploads/1/apple_health_export/export.xml", apple]]}
    yield {"files": exported(payments=[]) + [["uploads/1/apple_health_export/export.xml", apple],
                                             ["apple_health_export/export.xml", apple]]}
    # an export's keys
    twice = [{"id": i, "t": "2026-03-02", "k": "document", "title": "P", "key": "k", "imp": i} for i in (1, 2)]
    yield {"files": exported(events=twice), "name": "sanguity"}
    yield {"files": exported(events=[dict(e, imp=1) for e in twice]), "name": "sanguity"}
    yield {"files": exported(events=[{"id": 1, "t": "2026-03-02", "k": "document", "title": 5, "sub": 5}]), "name": "sanguity"}
    # choosing payments
    for name in ("payments-csv",):
        yield {"files": [["bank.csv", BANK]]}
        yield {"files": [["bank.csv", BANK]], "choose": {"csv": {"categories": []}}, "cycle": True}
    yield {"files": [["s.qif", "!Type:Bank\nD03/02/2026\nT-40.00\nPLAKESIDE CLINIC\n^\n"]]}
    yield {"files": [["s.qif", "!Type:Bank\nD03/02/2026\nT-40.00\nPLAKESIDE CLINIC\n^\n"], ["labs.csv", LABS]],
           "phone": True}
    # whose records
    yield {"files": exported(), "name": "sanguity", "phone": True}
    yield from left_behind()


def zipped(zip_name, files, **more):
    """The files of one zip sent with nothing else, as an upload holds them once it is unpacked"""
    return {"files": files, "zips": {rel: zip_name for rel, _ in files}, **more}


def left_behind():
    """What an upload holds beside what its importer reads"""
    claim = ["claims.json", uhc()]
    labs = ["z.csv", LABS]
    eob = fixture("importers", "claims-csv", "eob", "claims.csv")
    # the importer a little over a fifth sure, among other JSON files
    resource = json.dumps({"resourceType": "Observation", "id": "o1", "status": "final", "code": {"text": "Iron"},
                           "effectiveDateTime": "2026-03-02", "valueQuantity": {"value": 5, "unit": "mg"}})
    yield {"files": [["a.json", resource]] + [[f"b{i:02}.json", '{"a": 1}'] for i in range(24)]}
    unknown = json.dumps({"resourceType": "Widget", "id": "w1"})
    yield {"files": [["a.json", unknown]] + [[f"b{i:02}.json", '{"a": 1}'] for i in range(24)]}
    # a claims spreadsheet its importer takes and can't read: one cell past the reader's limit
    claims = "Date of service,Provider,Billed,Plan paid,You owe\n"
    yield {"files": [["good.csv", claims + "2026-03-01,Northfield,10,5,5\n"],
                     ["two.csv", claims + "2026-01-01," + "x" * 131100 + ",1,1,1\n"]], "name": "claims-csv"}
    # remembered layouts: two files, their header rows on different lines, one with nothing usable
    odd = "When,What,How much,In\n2026-03-02,Iron,5,mg\n2026-03-03,Iron,6,mg\n"
    maps = [{"id": 7, "headers": "odd.csv", "columns": {"0": "date", "1": "test", "2": "value", "3": "unit"}}]
    yield {"files": [["odd.csv", odd], ["pre.csv", "Lakeside Clinic (made up)\n\n" + odd]], "maps": maps}
    yield {"files": [["odd.csv", odd], ["zero.csv", "When,What,How much,In\nx,,,\n"]], "maps": maps}
    # a computer's own files
    for name in ("Thumbs.db", "desktop.ini"):
        yield {"files": [labs, [name, "x"]], "name": "uhc"}
    yield {"files": [["inner.zip", ""]], "zips": {"inner.zip": "a.zip"}, "name": "uhc"}
    # an export inside a dropped folder's zip, and one zipped beside another file
    inner = [["d/x/" + rel, text] for rel, text in exported()]
    yield {"files": [claim] + inner, "zips": {rel: "d/x.zip" for rel, _ in inner}, "name": "uhc"}
    yield {"files": [claim, ["export.xml", fixture("importers", "apple-health", "ecg", "apple_health_export",
                                                   "export.xml")], ["clinical-records/a.json", resource]],
           "zips": {"clinical-records/a.json": "clinical-records.zip"}, "name": "uhc"}
    # one of a zip's files offered already
    yield {"files": [claim, ["b/labs.csv", LABS], ["b/other.csv", LABS]],
           "zips": {"b/labs.csv": "b.zip", "b/other.csv": "b.zip"}, "offered": ["b/labs.csv"], "name": "uhc"}
    yield {"files": exported() + [["documents/1/a.zip", ""]], "name": "sanguity"}
    yield {"files": [claim] + [[f"a{i:03}.zip", ""] for i in range(300)] + [labs], "name": "uhc"}
    # a zip among the folders its importer holds
    apple = fixture("importers", "apple-health", "ecg", "apple_health_export", "export.xml")
    yield {"files": [["export.xml", apple], ["electrocardiograms/a.zip", ""], ["b.csv", LABS]], "name": "apple-health"}
    # a dropped folder's zip that holds an export and, outside it, a zip
    yield {"files": inner + [["d/other/n.zip", ""]],
           "zips": {rel: "d/x.zip" for rel in [*(r for r, _ in inner), "d/other/n.zip"]}, "name": "sanguity"}
    # on a phone
    # a file the importer says it can't read, which another would take by its start
    yield {"files": [["bundle.json", resource], ["bad.json", uhc()[:-2]]], "phone": True, "name": "fhir"}
    care = os.path.join("importers", "carespace", "full")
    held = [[rel, fixture(care, *rel.split("/"))] for rel in
            ("api/lab_panels.json", "api/lab_results.json", "carespace_ccd_full.xml", "documents/notes.txt")]
    yield zipped("care.zip", held, phone=True, name="carespace")
    # a document the records link, which nothing else of the read names
    yield zipped("care.zip", held + [["documents/2026-03-02_Pathology_report.pdf", "%PDF-1.4 made up"]], phone=True,
                 name="carespace")
    yield zipped("a.zip", [claim, ["inner.zip", ""], ["b.csv", LABS]], phone=True, name="uhc")
    yield {"files": [["bundle.json", resource], ["bad.json", "{"]], "phone": True, "name": "fhir"}
    yield zipped("a.zip", [["bundle.json", resource], ["bad.json", "{"], ["b.csv", LABS]], phone=True, name="fhir")
    yield {"files": [["claims.csv", eob], ["bad.csv", eob.split("\n")[0] + "\n,,,,\n"]], "phone": True,
           "name": "claims-csv"}
    yield {"files": [["labs.csv", LABS], ["claims.csv", eob]], "phone": True, "name": "csv"}
    yield zipped("a.zip", [["labs.csv", LABS], ["claims.csv", eob]], phone=True, name="csv")
    linked = [["data.json", json.dumps({
        "events": [{"id": 1, "t": "2026-03-02", "k": "document", "title": "P"}],
        "details": {"1": {"type": "file", "url": "documents/1/a.csv"}}, "labs": [], "costs": []})],
        ["README.txt", README], ["documents/1/a.csv", LABS]]
    yield zipped("s.zip", linked, phone=True, name="sanguity")
    yield zipped("a.zip", [claim] + [[f"p{i:03}.jpg", "x"] for i in range(301)] + [labs], phone=True, name="uhc")


def answer(scenario):
    server()
    from server import config
    from server.importers import columns_quoted, csv_labs, read
    found = []
    with tempfile.TemporaryDirectory() as folder:
        paths = {}
        for i, (rel, text) in enumerate(scenario["files"]):
            paths[rel] = os.path.join(folder, str(i) + os.path.splitext(rel)[1])
            with open(paths[rel], "w", encoding="utf-8", newline="") as f:
                f.write(text)
        maps = None
        if scenario.get("maps"):
            sniffed = csv_labs.sniff(paths) or {}
            maps = [{"id": m["id"], "headers": sniffed[m["headers"]]["lookup_headers"], "columns": m["columns"],
                     "created": "2026-01-01"} for m in scenario["maps"]]
            scenario["maps"] = maps
        config.PHONE = bool(scenario.get("phone"))
        try:
            # the phone app's reader quotes the columns a refusal lists
            with columns_quoted() if config.PHONE else contextlib.nullcontext():
                got = read(found.append, scenario.get("name"), paths, bool(scenario.get("cycle")),
                           choose=scenario.get("choose"), zips=scenario.get("zips"), offered=scenario.get("offered") or (),
                           match_again=bool(scenario.get("again")), csv_maps=maps)
        except ValueError as e:
            return {"refused": str(e), "found": found}
        except (AttributeError, TypeError):   # 0.4.2 fails without words
            return {"failed": True, "found": found}
        finally:
            config.PHONE = False
    watch = ((got or {}).get("data") or {}).get("watch")
    if watch and "updated" in watch:   # when it was read
        watch["updated"] = NOW
    return {"said": got, "found": found}


def ahead():
    labs = [{"name": "K", "pts": [["2026-03-02", 4], ["2026-03-04T10:00:00", 4], ["2027-01-01", 5]]},
            {"name": "Na", "txt": [["2027-01-01T09:00:00", "low"], ["2027-02-01", "x"], ["2028-01-01", "x"]]}]
    days = ("2026-03-01", "2026-03-02", "2026-03-03", "2026-12-30", "2026-12-31", "2027-01-01", "2028-01-01")
    for series in ([], labs, labs[:1]):
        for today in days:
            yield [{"labs": series}, today]


def lines():
    server()
    from server.importers import ahead_of_today
    for scenario in scenarios():
        said = answer(scenario)
        yield line("read", [scenario], said)
    for data_, today in ahead():
        yield line("ahead", [data_, today], ahead_of_today(data_, datetime.date.fromisoformat(today)))
