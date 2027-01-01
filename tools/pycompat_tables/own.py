"""own: what 0.4.2's importers/sanguity makes of an upload, then checked as importers.check checks it. Each row is
"parse" and [files], each file [path, text], and what is said: {"refused": words} or {"detect", "reads", "exports",
"data" (as json.dumps writes it), "warnings" [kind, words], "took", "whose"}. The repository's fixtures first, then
uploads that each say one thing. A file that isn't text is written with none: nothing here reads inside one."""
import json
import os
import tempfile
import zipfile

from pycompat_tables._labs import ROOT, line, server

CRATE = "records"
UNICODE = "15.0.0"

FIXTURES = os.path.join(ROOT, "tests", "fixtures")
TEXTS = ("data.json", "README.txt", "settings.json")
README = "Sanguity export: Robin Example (made up)\nExported 2026-11-15 09:00 by robin.\n"


def answer(files):
    """What parse and the calls beside it give of {path: text}"""
    server()
    from server import config
    from server.importers import check, common, sanguity
    with tempfile.TemporaryDirectory() as folder:
        paths = {}
        for i, (rel, text) in enumerate(files.items()):
            paths[rel] = os.path.join(folder, str(i))
            with open(paths[rel], "w", encoding="utf-8", newline="") as f:
                f.write(text)
        config.PHONE = False
        said = {"detect": sanguity.detect(paths), "reads": sorted(sanguity.reads(paths)),
                "exports": {root: sorted(held) for root, held in sanguity.exports(paths).items()}}
        with common.reading_heard() as reading, common.whose_heard() as whose:
            try:
                got = sanguity.parse(paths)
            except ValueError as e:
                return {**said, "refused": str(e)}
        problems = check(got, paths, imports=True)
        if problems:
            return {**said, "refused": "The Sanguity data or export importer returned records Sanguity can't load: "
                                       + "; ".join(problems[:5])}
    return {**said, "data": json.dumps(got["data"]),
            "warnings": [[type(w).__name__, str(w)] for w in got["warnings"]],
            "took": sorted(reading.read), "whose": [[name, born] for name, born in whose]}


def folder(path):
    """{path: text} of a folder of fixtures"""
    out = {}
    for at, dirs, names in os.walk(path):
        dirs.sort()
        for name in sorted(names):
            full = os.path.join(at, name)
            text = ""
            if name in TEXTS:
                with open(full, encoding="utf-8", newline="") as f:
                    text = f.read()
            out[os.path.relpath(full, path).replace(os.sep, "/")] = text
    return out


def zipped(path):
    with zipfile.ZipFile(path) as z:
        return {n: z.read(n).decode("utf-8") if os.path.basename(n) in TEXTS else "" for n in z.namelist()}


def fixtures():
    yield folder(os.path.join(FIXTURES, "importers", "sanguity", "export"))
    yield folder(os.path.join(FIXTURES, "importers", "sanguity", "folder"))
    yield zipped(os.path.join(FIXTURES, "export", "before-names.zip"))


def event(i, **more):
    return {"id": i, "t": "2026-03-02", "k": "document", "title": f"Paper {i}", **more}


def data(events=None, **more):
    return json.dumps({"events": [event(1)] if events is None else events, "details": {}, **more})


def export(text, **beside):
    return {"data.json": text, "README.txt": README, **beside}


def links():
    """A document for each way a link can point"""
    urls = ["documents/a/one.pdf", "documents/a/one.pdf#page=2", "./documents//a/../a/one.pdf#", "documents/b/lost.pdf",
            "../data.json", "https://example.org/a.pdf", "/etc/hosts", "records/x/y.pdf", "api/profiles/1/documents/z",
            "#page=2", "", None, "outside.pdf"]
    return data([event(i) for i in range(len(urls))],
                details={str(i): {"type": "file", "url": url, "ext": "pdf"} for i, url in enumerate(urls)})


def lab(**more):
    return {"name": "Sodium", "unit": "mmol/L", "pts": [["2026-03-02", 140]], **more}


def photos(names):
    entry = {"kind": "note", "t": "2026-03-02T08:30", "title": "Note", "note": "Fine",
             "photos": [{"file": n} for n in names]}
    plan = {"name": "Example Health Plan", "front": names[0], "back": names[-1]}
    return data(journal=[entry], insurance=[plan])


def hand():
    yield {"data.json": '{"app":"sanguity"}'}
    yield {"notes.txt": "nothing"}
    yield {"data.json": "not JSON"}
    yield {"data.json": '{"events": [], '}
    yield {"data.json": "[1]"}
    yield {"data.json": '{"events": {}, "details": {}}'}
    yield {"data.json": '{"events": [], "details": {}, "amount": NaN}'}
    yield {"data.json": '{"events": [], "details": {}, "amount": 1e999}'}
    yield {"data.json": data()}
    yield {"x/data.json": data()}
    yield {"x/y/data.json": data()}
    yield {"x/data.json": data(), "data.json": data([event(2)])}
    yield {"data.json": '{"events": []}', "README.txt": "Notes of my own"}
    yield export(data(oop={"x": 1}))
    yield export(links(), **{"documents/a/one.pdf": ""})
    yield {"x/data.json": links(), "x/documents/a/one.pdf": "", "outside.pdf": ""}
    for settings in ('{"_format": "sanguity-settings/3", "_display": {}}', '{"milestones": []}',
                     '{"emergency": {"notes": "x"}}', '{"person": {"bloodType": "O+", "birthDate": "1980-02-03"}}',
                     '{"person": {"contacts": [], "birthDate": 5}}', "[1]", "not JSON", '{"a": NaN}'):
        yield export(data(), **{"settings.json": settings})
    yield export(data(), **{"watch/daily.json": "{}", "settings.json": '{"milestones": []}'})
    yield {"data.json": data(), "watch/daily.json": "{}", "settings.json": '{"milestones": []}'}
    yield {"data.json": data(), "README.txt": "Notes\n", "settings.json": '{"person": {"birthDate": "1980-02-03"}}'}
    yield export(data(), **{"uploads/3/bloods.csv": "", "cycle/cycle.json": "", "elsewhere.csv": "",
                            "documents/a": "", "uploads/x/a": "", "watch/ecg/0123456789abcdef.json": "",
                            "watch/ecg/0123.json": "", "journal/photos/1.png": "", "insurance/2-back.webp": "",
                            "insurance/2-side.webp": "", "prep/only-me.json": "", "activity.json": ""})
    yield {"a/b/data.json": data(), "a/b/README.txt": README, "a/b/uploads/1/data.json": data(),
           "a/b/uploads/1/README.txt": README, "c/data.json": data(), "c/README.txt": README, "d/data.json": data()}
    series = [lab(imp=1), lab(imp=2, key="k2"), lab(imp="3", src_fmt="ccda"), lab(imp=4), lab(imp=5), lab()]
    yield export(data([event(1, imp=1, key="a"), event(2, imp=2, key="a")], labs=series,
                      imports={"1": {"format": "fhir"}, "2": {"format": "sanguity-data"}, "3": {"format": "csv"},
                               "4": {"format": 7}, "5": "x"}))
    yield export(data([event(1, imp=7), event(2, imp=7)], labs=[lab(imp="7")], imports=[1]))
    yield export(data([event(1, imp=True), event(2, imp=2**70), event(3, imp=[1]), event(4, imp="True")]))
    yield export(data([event(1, key="a"), event(2, key="a")]))
    yield export(data([event(1, imp=1, key="a"), event(2, imp=1, key="a")]))
    yield export(data([event(1, key=" ")], labs=[lab(key=5)], problems=[{"key": "p"}, {"key": "p"}],
                      upcoming=[{"key": ""}]))
    yield export(data([event(1), event(1)]))
    yield export(data([event(1), event(1.0)]))
    yield export(data([event(1), event(True)]))
    yield export(data([event(1), event("1")]))
    yield export(data([{"id": 1, "t": "2026-03-02", "k": "lab"}, 5]))
    yield export(data(details={"9": {}, "1": "x"}))
    yield export(data(labs=[{"pts": []}, {"name": None}, {"name": "A", "pts": 3}, {"name": "B"}]))
    yield export(data(labs={}, costs={}, watch=None, problems={}))
    yield export(data([event(1, title=5)]))
    yield export(data([event(1, title="x" * 4097)]))
    yield export(data(labs=[lab(unit="u" * 4097)]))
    yield export(data(journal=[5]))
    yield export(data(insurance=[{"kind": 5}]))
    yield export(data(requests=[{"rule": []}]))
    yield export(photos(["journal/photos/1.jpg", "journal/photos/2.jpg", "../data.json"]),
                 **{"journal/photos/1.jpg": ""})
    yield {"x/data.json": photos(["journal/photos/1.jpg", "../../etc/passwd", "../other.png"]),
           "x/README.txt": README, "x/journal/photos/1.jpg": "", "other.png": ""}


def lines():
    for files in list(fixtures()) + list(hand()):
        listed = [[rel, text] for rel, text in files.items()]
        yield line("parse", [listed], answer(files))
