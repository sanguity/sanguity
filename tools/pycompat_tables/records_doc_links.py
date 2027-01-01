"""records_doc_links: the reference a link between a document and a record is stored by, and its hash, as 0.4.2's
doccat.canon and records.key_hashes make them, under the pepper bytes 32 to 63. A line is "canon", [reference], then
[canonical JSON, hash]. A lone surrogate, which has no UTF-8 and so no hash, is written as U+FFFD with no hash."""
import random, re

from pycompat_tables import _docs

CRATE = "records"
UNICODE = "15.0.0"
SEED, TIMES = 1401, 1
PEPPER = bytes(range(32, 64))
LONE = re.compile("[\ud800-\udfff]")

PIECES = _docs.AWKWARD + ["ccda:", "fhir:", "build:h:", "^", "#", "{", "}", "[", "]", "\x01", "\x1f", "\x08", "\U0001f600",
                          "\uffff", "\U0010ffff", "\ufffd", "<", ">", "="]
NUMBERS = [0, 1, -1, 42, 2 ** 31, 2 ** 53, 2 ** 63 - 1, 2 ** 63, -(2 ** 63), -(2 ** 63) - 1, 2 ** 64, 10 ** 40,
           -(10 ** 300), 0.0, -0.0, 1.0, 1.5, -2.25, 0.1, 1e16, 1e-7, 1e100, 123456789012345678.0, float("inf"),
           float("-inf"), float("nan"), 5e-324, True, False, None]
TYPES = ["event", "bill", "plan", "followup", "request", "med", "journal", "appeal"]


def number(r):
    return r.choice([r.choice(NUMBERS), r.randrange(-10 ** 6, 10 ** 6), r.randrange(-10 ** 25, 10 ** 25),
                     r.uniform(-1e6, 1e6), r.random() * 10.0 ** r.randrange(-30, 30)])


def key(r):
    s = _docs.text(r, 30, PIECES)
    if r.random() < 0.05:
        at = r.randrange(len(s) + 1)
        s = s[:at] + r.choice(["\ud800", "\udfff", "\udc00"]) + s[at:]
    return s


def reference(r):
    shape = r.random()
    if shape < 0.6:
        return {"type": "event", "key": key(r)}
    if shape < 0.85:
        return {"type": r.choice(TYPES[1:]), "id": r.choice([number(r), key(r)])}
    # what a damaged row may hold: more keys, other kinds, values inside each other
    out = {r.choice(["type", "key", "id", "Type", "é", "z", "_", "", key(r)]): r.choice(
        [key(r), number(r), [number(r), key(r)], {"b": number(r), "a": key(r)}, [], {}]) for _ in range(r.randrange(5))}
    return out


def lines():
    doccat, records, security = _docs.server("doccat", "records", "security")
    r = random.Random(SEED)
    written = [{"type": "event", "key": k} for k in (
        "ccda:2.16.840.1.113883.19.5.99999.30^MED-3001", "readers:4", "Zoë's “visit” \U0001f469\u200d⚕️",
        'a "quoted" \\ key', "tab\there\nand\x00nul\x7f", "é", "e\u0301")]
    written += [{"type": t, "id": 7} for t in TYPES[1:]] + [{"type": "bill", "id": n} for n in NUMBERS]
    was = security._pepper
    security.set_pepper(PEPPER)
    try:
        for ref in written + [reference(r) for _ in range(1500 * TIMES)]:
            c = doccat.canon(ref)
            mended = LONE.sub("\ufffd", c)
            hashed = None if mended != c else records.key_hashes(None, [c])[c]
            yield _docs.line("canon", [ref], [mended, hashed])
    finally:
        security.set_pepper(was)
