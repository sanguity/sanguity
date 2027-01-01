"""records_doc_search: what 0.4.2 answers for searching documents' text, a download's name and saved views. A line is a
name, its arguments as a JSON list, then JSON.

  flat      [text]; ocr._flat
  snippet   [text, query, width]; ocr.snippet
  file      [title, day, ext]; documents.file_name, then documents.disposition of it
  state     [ext, state, tries, phone, available]; ocr.text_state
  views     [value]; ["ok", docviews.check's] or ["no", its words]
  map       [value]; the same of docviews.check_map"""
import random

from pycompat_tables import _docs

CRATE = "records"
UNICODE = "15.0.0"
SEED, TIMES = 1400, 1

WORDS = ["made", "up", "Résumé", "resume", "Zoë", "Łódź", "page", "NAÏVE", "İstanbul", "Straße", "ΣΟΦΟΣ", "visit"]
TITLES = ["", "   ", "...", ".hidden", "CON", "con.", "Nul ", "COM1", "COM0", "lpt9.txt", "AUX of the visit", "a" * 130,
          "é" * 125, "क\u093f" * 100, "👩\u200d👩" * 40, "क" * 79 + "a" + "\u093f" * 5, "x" * 119 + "e\u0301" + "y",
          "가" * 90, "Dr. Lin's (follow-up) & notes, 2026", "a/b\\c:d*e?f\"g<h>i|j", "\u093fleading sign",
          "a \u093f apart", "१२३ ½ ² Ⅳ", "é\u20dd circled", "trailing . . ", " . . leading", "x" * 119 + " .z",
          "क\u093f" * 39 + "क" * 3 + "\u094d\u093f"]
DAYS = [None, "2026-03-01", "2026-3-1", "2026-03-01x", "٢٠٢٦-٠٣-٠١", "", "abcd-ef-gh"]
EXTS = [None, "pdf", "png", "", "PDF", "toolongext", "p.f", "abcdefgh", "٣"]


def said(r, most=10):
    return " ".join(r.choice(WORDS) if r.random() < 0.6 else _docs.text(r, 6) for _ in range(r.randrange(most)))


def view(r):
    v = {}
    if r.random() < 0.9:
        v["name"] = r.choice(["Mine", " mine ", "MINE", "Bills  due", "", "  ", "n" * 60, "n" * 61, "Straße", "STRASSE",
                              said(r, 4), 5, None])
    if r.random() < 0.7:
        f = {}
        for key, values in (("view", ["all", "inbox", "x", None]), ("key", [True, False, 1, None]),
                            ("kind", ["bill", "letter", "nope", 1]), ("tag", [1, 2, 2, 0, True, 1.0, 2 ** 53,
                                                                              2 ** 53 + 1]),
                            ("from", ["A", "", "f" * 200, "f" * 201, said(r, 3)]),
                            ("year", ["2026", "-26", "12026", "1234567", "-", "٢", " 2026"]),
                            ("source", ["Portal", ""]), ("linked", ["none", "some"]), ("odd", [1])):
            if r.random() < (0.02 if key == "odd" else 0.2):
                f[key] = values if key in ("view", "key") and False else (
                    r.choice(values) if key in ("view", "key") else
                    r.choice([[r.choice(values) for _ in range(r.randrange(4))], [r.choice(values[:2])] * 3,
                              [r.choice(values[:2])] * 51] if r.random() < 0.2 else
                             [[r.choice(values[:2]) for _ in range(r.randrange(4))], r.choice(values)]))
        v["filters"] = r.choice([f, f, f, f, [], None]) if r.random() < 0.1 else f
    if r.random() < 0.4:
        v["q"] = r.choice(["", "  made ", "q" * 200, "  " + "q" * 200 + " ", "q" * 201, 7, None])
    if r.random() < 0.4:
        v["sort"] = r.choice(["new", "old", "title", "up", 1, None])
    if r.random() < 0.4:
        v["pin"] = r.choice([True, True, False, 1, None])
    if r.random() < 0.02:
        v["other"] = 1
    return v if r.random() > 0.02 else r.choice([None, "v", []])


def checked(docviews, function, value):
    try:
        return ["ok", function(value)]
    except docviews.ViewError as e:
        return ["no", str(e)]


def lines():
    config, documents, ocr, docviews = _docs.server("config", "documents", "ocr", "docviews")
    r = random.Random(SEED)
    for s in ["", "abc", "É É", "e\u0301", "a\n\n b", "İİİ", "\u0301", "ﬁre", "Σ ΟΔΟΣ", "क\u093f", "a\u20ddb"] + [
            _docs.text(r, 30) for _ in range(150 * TIMES)] + [said(r) for _ in range(50 * TIMES)]:
        yield _docs.line("flat", [s], ocr._flat(s))
    for i in range(160 * TIMES):
        body = said(r, 40) if i % 2 else _docs.text(r, 100)
        low = ocr._flat(body)
        q = r.choice([low[r.randrange(len(low) + 1):][:r.randrange(30)], said(r, 3), "", _docs.text(r, 8), low])
        width = r.choice([1, 5, 20, 120, 120, 300])
        yield _docs.line("snippet", [body, q, width], ocr.snippet(body, q, width))
    for body in ["x" * 300, "a" * 119 + "b", "b" + "a" * 119, "İ" + "a" * 200 + "zz", "é" * 130 + " end"]:
        for q in ["", "x", "b", "zz", "a" * 150, "nothing", "end", "a" * 250]:
            yield _docs.line("snippet", [body, q, 120], ocr.snippet(body, q, 120))
    titles = TITLES + [_docs.text(r, 40) for _ in range(120 * TIMES)] + [
        _docs.text(r, 400) for _ in range(10 * TIMES)]
    for i, t in enumerate(titles):
        day, ext = r.choice(DAYS), r.choice(EXTS)
        name = documents.file_name(t, day, ext)
        yield _docs.line("file", [t, day, ext], [name, documents.disposition(name)])
        if i < len(TITLES):
            name = documents.file_name(t, None, "pdf")
            yield _docs.line("file", [t, None, "pdf"], [name, documents.disposition(name)])
    for ext in ("pdf", "webp", "html", "PDF", ""):
        for state in (None, "reading", "found", "none", "failed"):
            for tries in (None, 0, 1, 2, 3):
                for phone in (False, True):
                    for there in (False, True):
                        if state is None and tries is not None:
                            continue
                        was = config.PHONE, ocr.TRIES, ocr.available
                        config.PHONE, ocr.TRIES, ocr.available = phone, 3 if phone else 2, lambda: there
                        try:
                            yield _docs.line("state", [ext, state, tries, phone, there],
                                             ocr.text_state(ext, state, tries))
                        finally:
                            config.PHONE, ocr.TRIES, ocr.available = was
    written = [None, {}, "x", [], [{"name": "a"}] * 2, [{"name": f"v{i}"} for i in range(20)],
               [{"name": f"v{i}"} for i in range(21)], [{"name": f"v{i}", "pin": True} for i in range(3)],
               [{"name": f"v{i}", "pin": True} for i in range(4)],
               [{"name": f"v{i}", "filters": {"from": ["é" * 190 + str(k) for k in range(9)]}} for i in range(18)],
               [{"name": f"v{i}", "filters": {"from": ["é" * 190 + str(k) for k in range(8)]}} for i in range(20)]]
    for value in written + [[view(r) for _ in range(r.choice([1, 1, 1, 2, 3]))] for _ in range(320 * TIMES)]:
        yield _docs.line("views", [value], checked(docviews, docviews.check, value))
    for value in [[], None, {}, {"": []}, {"u" * 64: []}, {"u" * 65: []}, {str(i): [] for i in range(500)},
                  {str(i): [] for i in range(501)}, {"u": "x"}, {"u": [{"name": "a"}], "v": [{"name": "b"}]},
                  {"u": [{"name": "a"}], "v": [{"name": ""}]}]:
        yield _docs.line("map", [value], checked(docviews, docviews.check_map, value))
