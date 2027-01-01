"""records_doc_rules: what 0.4.2's docrules.py, doccat.py and keydocs.py answer for the rules that file a document and
for what a catalogue entry takes. A line is a name, its arguments as a JSON list, then JSON; where Python refuses, the
answer is ["no", its words], else ["ok", the answer].

  tokens    [text]; docrules.tokens
  match     [rule body, name, text]; docrules.matches
  run       [[[id, position, body]], row body, name, text, known tags, only]; docrules.run
  ruled     [row body, rules, tags]; docrules.served_ruled
  label     [rule body]; docrules.label
  check     [change, tags, was, named]; docrules.check
  clean     [change, tags, was]; doccat.clean
  folded    [text]; [doccat._folded, doccat._note]
  rule, entry, tag, link, suggestion, keydocs   [value]; docrules.from_export, doccat.from_export,
            doccat.tag_from_export, doccat.link_from_export, docsuggest.from_export, keydocs.check"""
import random

from pycompat_tables import _docs

CRATE = "records"
UNICODE = "15.0.0"
SEED, TIMES = 1402, 1

WORDS = ["made", "up", "Résumé", "resume", "pharmacy", "visit", "note", "receipt", "Łódź", "lodz", "İnvoice", "Straße",
         "strasse", "labs", "2026", "x_y", "a-b", "ǅ", "ﬁle", "१२"]
KINDS = ["letter", "report", "bill", "appeal", "other", "key", "nope", "", None, 3]


def said(r, most=8):
    return " ".join(r.choice(WORDS) if r.random() < 0.85 else _docs.text(r, 5) for _ in range(r.randrange(most)))


def maybe(r, p, out, key, values):
    if r.random() < p:
        out[key] = r.choice(values)


def body(r):
    """A rule's body"""
    b = {"words": said(r, r.choice([2, 3, 4]))}
    maybe(r, 0.8, b, "match", ["any", "all", "phrase", "any", "all", "phrase", "some", None])
    maybe(r, 0.8, b, "field", ["either", "text", "name", "either", "both", None, ["text"]])
    maybe(r, 0.4, b, "on", [True, True, False, None])
    maybe(r, 0.5, b, "kind", ["letter", "report", "bill", "appeal", "other"])
    maybe(r, 0.5, b, "from", ["Maple Grove", "Dr. Lin", ""])
    maybe(r, 0.5, b, "tags", [[1], [2, 3], [1, 9], [], list(range(1, 25))])
    return b


def held(r):
    return r.choice([[r.randrange(1, 6), r.choice(["letter", "appeal", "Dr. Lin", "Maple Grove", "bill"])],
                     [r.randrange(1, 6), "letter", "0123456789abcdef", None, None], [1], "x", [True, "letter"],
                     [2 ** 70, "letter"]])


def row(r):
    """A catalogue row's body"""
    b = {}
    maybe(r, 0.5, b, "kind", ["letter", "report", "bill", "appeal", "key", "other"])
    maybe(r, 0.4, b, "from", ["Dr. Lin", "Maple Grove", "Own words"])
    maybe(r, 0.4, b, "filed", [False, False, True])
    maybe(r, 0.4, b, "tags", [[], [1], [2, 1], [1, 1.0, True, 7], list(range(100, 149)), list(range(100, 150))])
    if r.random() < 0.5:
        ruled = {}
        maybe(r, 0.6, ruled, "kind", [held(r)])
        maybe(r, 0.6, ruled, "from", [held(r)])
        if r.random() < 0.6:
            ruled["tags"] = {r.choice(["1", "2", "3", "9", "x", "١"]): r.choice(
                [1, 2, [1, "0123456789abcdef"], True, "1", []]) for _ in range(r.randrange(4))}
        b["ruled"] = ruled
    maybe(r, 0.1, b, "note", ["a note"])
    return b


def change(r):
    c = {}
    maybe(r, 0.4, c, "match", ["any", "all", "phrase", "some", 1, None, ""])
    maybe(r, 0.4, c, "field", ["either", "text", "name", "both", 1, None, ""])
    maybe(r, 0.8, c, "words", [said(r), said(r, 30), "", "  ", "w" * 200, "w" * 201, "!!!", 4, None, "a\u200eb\x07c"])
    maybe(r, 0.5, c, "tags", [[1], [2, 2, 1], [], None, [9], list(range(1, 21)), list(range(1, 22)), [True], [1.0], "",
                              [2 ** 70]])
    maybe(r, 0.5, c, "kind", KINDS)
    maybe(r, 0.4, c, "from", ["Dr.  Lin", "", None, "f" * 200, "f" * 201, 5])
    maybe(r, 0.3, c, "on", [True, False, None, 1])
    return c if r.random() > 0.03 else r.choice([None, [], "x"])


def filing(r):
    """A change to a catalogue row"""
    c = {}
    maybe(r, 0.4, c, "kind", KINDS)
    maybe(r, 0.4, c, "keyKind", ["dnr", "poa", "no", "", None, 1])
    maybe(r, 0.3, c, "from", ["Dr.  Lin", "", None, "f" * 200, "f" * 201, 5, " \u200b "])
    maybe(r, 0.3, c, "kept", ["in the  desk", "", None, "k" * 200, "k" * 201, [1]])
    maybe(r, 0.3, c, "note", ["two\r\nlines  \r\n\n", "n" * 2000, "n" * 2001, "", None, 3, "\x07", "a\u2028b\x0bc"])
    maybe(r, 0.3, c, "tags", [[1], [2, 2, 1], [], None, [9], list(range(1, 51)), list(range(1, 52)), "x", [True]])
    maybe(r, 0.3, c, "filed", [True, False, "", None, 1])
    maybe(r, 0.1, c, "suggest", [False, False, True, None, {}])
    return c if r.random() > 0.03 else r.choice([None, [], "x"])


def names(r):
    return r.choice([None, [], ["Tax"], ["Tax", "TAX", " tax "], ["Straße", "STRASSE"], [""], ["t" * 61], [1], "x",
                     [f"t{i}" for i in range(20)], [f"t{i}" for i in range(21)], [f"t{i}" for i in range(51)],
                     [said(r, 3)]])


def entry(r):
    e = filing(r)
    if not isinstance(e, dict):
        return e
    e.pop("suggest", None)
    e["key"] = r.choice(["k", "readers:4", "", "  ", "k" * 4000, "k" * 4001, 5, None])
    e["tags"] = names(r)
    maybe(r, 0.4, e, "filed", [None, True, False])
    maybe(r, 0.3, e, "suggest", [False, None, suggestion(r), suggestion(r)])
    maybe(r, 0.4, e, "ruled", [None, ruled(r), ruled(r), ruled(r)])
    if r.random() < 0.5:   # most entries with nothing refused before the parts at the end
        e = {k: e[k] for k in ("key", "tags", "suggest", "ruled") if k in e}
    return e


def ruled(r):
    place = r.choice([0, 1, 100, 101, -1, True, "1", 1.0])
    one = r.choice([[place, "letter"], [1, "key"], [1, "nope"], [1, "Dr.  Lin"], [1, ""], [1, "f" * 201], [1], "x",
                    [1, 5]])
    out = {}
    maybe(r, 0.4, out, "kind", [one])
    maybe(r, 0.4, out, "from", [one])
    maybe(r, 0.4, out, "tags", [[["Tax", place]], [["", 1]], [["Tax"]], "x", [["a", 1]] * 200, [["a", 1]] * 201])
    return out if r.random() > 0.05 else r.choice([{"other": 1}, [], 3])


def suggestion(r):
    s = {}
    maybe(r, 0.5, s, "date", ["2026-03-01", "2026-02-30", "2026-3-1", "2026-W01-1", "20260301xx", None, 5])
    maybe(r, 0.5, s, "title", ["A  title", "", "t" * 80, "t" * 81, 4])
    maybe(r, 0.5, s, "from", ["Dr. Lin", "", "f" * 201])
    return s if r.random() > 0.05 else r.choice([True, {"other": 1}, [], "x", None, False])


def lines():
    doccat, docrules, docsuggest, keydocs = _docs.server("doccat", "docrules", "docsuggest", "keydocs")
    r = random.Random(SEED)

    def answered(function, *args):
        try:
            return ["ok", function(*args)]
        except ValueError as e:
            return ["no", str(e)]

    for s in [""] + [_docs.text(r, 30) for _ in range(80 * TIMES)] + [said(r) for _ in range(50 * TIMES)]:
        yield _docs.line("tokens", [s], docrules.tokens(s))
        yield _docs.line("folded", [s], [doccat._folded(s), doccat._note(s)])
    for s in ["❤\ufe0f\u200d🔥", "👩\u200d⚕️", "👩🏽\u200d🔬", "a\u200db", "\u200d🔥", "🔥\u200d", "a  \r\n \n\r\n", "x \ny\u00a0\n"]:
        yield _docs.line("folded", [s], [doccat._folded(s), doccat._note(s)])
    for _ in range(220 * TIMES):
        b, name, text = body(r), said(r), r.choice([None, said(r, 20), said(r, 20)])
        if r.random() < 0.5:   # words taken from the document, so that rules find them
            pool = (name + " " + (text or "")).split()
            if pool:
                at = r.randrange(len(pool))
                b["words"] = " ".join(pool[at:at + r.randrange(1, 4)])
        yield _docs.line("match", [b, name, text], docrules.matches(docrules.compiled(b), docrules.prepared(name, text)))
    for _ in range(100 * TIMES):
        ids = r.sample(range(1, 7), r.randrange(1, 5))
        rules = [[i, r.randrange(1, 4), body(r)] for i in ids]
        for rule in rules:   # most of them find the word every document has
            if r.random() < 0.7:
                rule[2].update(words="made", field="either", match="any")
        was, known = row(r), [1, 2, 3]
        only = r.choice([None, None, ids[0]])
        name, text = "made " + said(r, 3), r.choice([None, said(r)])
        compiled = sorted((docrules.compiled(b, i, p) for i, p, b in rules), key=lambda x: (x["position"], x["id"]))
        out, did = docrules.run(compiled, was, docrules.prepared(name, text), set(known), only)
        yield _docs.line("run", [rules, was, name, text, known, only], [out, did])
        live = r.sample(range(1, 7), r.randrange(6))
        for b in (was, out):
            yield _docs.line("ruled", [b, live, known], docrules.served_ruled(b, set(live), set(known)))
    for words in ["", "w" * 60, "w" * 61, "w" * 58 + " xyz", "é" * 70, "a " * 40]:
        yield _docs.line("label", [{"words": words}], docrules.label({"words": words}))
    for _ in range(150 * TIMES):
        c, tags, named = change(r), list(range(1, 25)), r.choice([0, 0, 1])
        was = r.choice([None, None, {}, body(r), body(r)])
        yield _docs.line("check", [c, tags, was, named], answered(docrules.check, c, set(tags), was, named))
    for _ in range(220 * TIMES):
        c, tags = filing(r), list(range(1, 60))
        was = r.choice([None, None, {}, {"kind": "key", "keyKind": "dnr"}, {"kind": "letter", "from": "Dr. Lin"},
                        {"tags": [1], "ruled": {"kind": [1, "bill"]}, "suggest": {"date": "2026-03-01"}}])
        yield _docs.line("clean", [c, tags, was], answered(doccat.clean, c, set(tags), was))
    for _ in range(60 * TIMES):
        e = change(r)
        if isinstance(e, dict):
            e["tags"] = names(r)
        yield _docs.line("rule", [e], answered(docrules.from_export, e))
    for _ in range(100 * TIMES):
        e = entry(r)
        yield _docs.line("entry", [e], answered(doccat.from_export, e))
    for _ in range(60 * TIMES):
        t = r.choice([None, [], {"name": r.choice(["Tax", "  ", "t" * 60, "t" * 61, 5, None]),
                                 "colour": r.choice([0, 11, 12, -1, True, 1.0, None])}])
        yield _docs.line("tag", [t], answered(doccat.tag_from_export, t))
    for _ in range(100 * TIMES):
        rec = r.choice([None, [], {"type": r.choice(["event", "bill", "appeal", "lab", 1, None]),
                                   "key": r.choice(["k", "", "  ", "k" * 4001, 4, None]),
                                   "id": r.choice([1, 2 ** 63 - 1, 2 ** 63, 0, -1, True, 1.0, "1", None]),
                                   "more": 1}])
        x = r.choice([None, {"doc": r.choice(["d", "d", "d", "", "d" * 4001, 5]), "rec": rec,
                             "state": r.choice(["linked", "unlinked", "x", None])}])
        yield _docs.line("link", [x], answered(doccat.link_from_export, x))
    for _ in range(80 * TIMES):
        s = suggestion(r)
        yield _docs.line("suggestion", [s], answered(docsuggest.from_export, s))
    mark = lambda: r.choice([{"kind": "dnr"}, {"kind": "poa", "kept": "  in  the desk "}, {"kind": "no"}, [], "x",
                             {"kind": "organ", "kept": 5}, {"kind": "organ", "kept": 0}, {"kind": "dnr", "kept": "k" * 200},
                             {"kind": "dnr", "kept": "k" * 201}, {}])
    for value in [None, [], {}, {str(i): {"kind": "dnr"} for i in range(100)},
                  {str(i): {"kind": "dnr"} for i in range(101)}]:
        yield _docs.line("keydocs", [value], answered(keydocs.check, value))
    for _ in range(60 * TIMES):
        value = {r.choice(["k", "k2", "", "  ", "k" * 400, "k" * 401]): mark() for _ in range(r.randrange(1, 3))}
        yield _docs.line("keydocs", [value], answered(keydocs.check, value))
