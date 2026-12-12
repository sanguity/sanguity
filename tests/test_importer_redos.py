#!/usr/bin/env python3
"""(#1186) No import file can hold the server with its regular expressions: an import is read in the server's own
process, and a regular expression keeps the interpreter while it runs, so one that backtracks (a run of spaces in a
spreadsheet's Time cell tried three ways at once, "<p>" * 66,666 in a FHIR narrative searched for its end from each)
stopped every account's requests for seconds, minutes or days.

Every pattern in the importers and what they share is timed here, as it's used (match, search, sub...), on text made
to make it backtrack, each in a child process with a time limit (tests/bounded.py): a new pattern that backtracks
fails this test, and is either written so it doesn't or listed in BOUNDED with the length its text is held to. Then
the crafted files the closing check made are read whole by their importers, under the same limit.

  python3 tests/test_importer_redos.py
"""
import ast, glob, importlib, json, math, os, re, resource, sys, tempfile, time, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import bounded   # noqa: E402
from server import encounters   # noqa: E402
from server.importers import claims_csv, common, csv_labs, epic_mychart, fhir, payments_csv   # noqa: E402

FILES = sorted(glob.glob(os.path.join(ROOT, "server", "importers", "**", "*.py"), recursive=True)) + \
    [os.path.join(ROOT, "server", f) for f in ("encounters.py", "fhir_export.py", "preview.py", "units.py",
                                               # and what records._assemble reads an import's fields with, each time (#1186)
                                               "costplan.py", "crossmatch.py", "edits.py", "family.py", "followups.py",
                                               "journal.py", "keydocs.py", "labmap.py", "medications.py", "oop.py",
                                               "rec_requests.py", "records.py")]
N = 200_000         # the length of each crafted text: a pattern linear in it takes milliseconds, a quadratic one minutes
SECONDS = 5.0       # of the child's own processor time (not the clock, which a busy machine stretches) for every crafted text
BACKSTOP = 120.0    # the clock's limit, for a child that never gets the processor at all
# patterns that do backtrack on some text, with the length their text is held to before they see it
BOUNDED = {
    ("csv_labs.py", "_NOTES"): csv_labs.MAX_HEADER,   # a header's notes; a longer header cell names no field
}
METHODS = ("search", "match", "fullmatch", "findall", "finditer", "sub", "subn", "split")
# A busy machine stretches processor time too (shared caches and cores, a slower clock): 4 browser parts beside this
# test took a 1.2 s pattern past SECONDS. A pattern over SECONDS is tried once more against a reference measured in the
# same child just before it and again after it (the smaller counts), so the load counts the same on both: a pattern that can't backtrack, swept over the same
# texts, takes 0.86 s where SECONDS was set; a pattern may take RATIO times that. The slowest pattern here takes 2 times
# it, and one that backtracks on these texts 25 times or more (a "\s+$" search: 21 s on one text of the 200,000).
# The second try's budget is never more than BUDGET, however slow the reference.
REFERENCE = re.compile(r"\w+")
RATIO = 6
BUDGET = 2 * SECONDS


def _flags(node, mod):
    flags, at = 0, {"compile": 1, "sub": 4, "subn": 4}.get(node.func.attr, 2)   # where re.<method>() takes its flags
    for e in node.args[at:at + 1] + [k.value for k in node.keywords if k.arg == "flags"]:
        flags |= eval(compile(ast.Expression(e), "<flags>", "eval"), {"re": re, **vars(mod)})   # noqa: S307  our own source
    return flags


def patterns():
    """[(file, name, compiled, {methods it's used with})]: each module's compiled patterns (also in a list of tuples, as
    encounters._PLAIN), and each literal pattern given to re.<method>() in its code."""
    found, uses = {}, {}
    for path in FILES:
        rel = os.path.relpath(path, os.path.join(ROOT, "server")).replace(os.sep, "/")
        mod = importlib.import_module("server." + rel[:-3].replace("/", "."))
        base = os.path.basename(path)
        for k, v in vars(mod).items():
            for x in [v] + [t[0] for t in v if isinstance(t, tuple) and t] if isinstance(v, (list, tuple)) else [v]:
                if isinstance(x, re.Pattern):
                    found.setdefault((x.pattern, x.flags), (base, k, x))
        with open(path, encoding="utf-8") as f:
            tree = ast.parse(f.read())
        for node in ast.walk(tree):
            if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and isinstance(node.func.value, ast.Name)):
                continue
            if node.func.value.id == "re" and node.args and isinstance(node.args[0], ast.Constant) and \
                    isinstance(node.args[0].value, (str, bytes)):
                rx = re.compile(node.args[0].value, _flags(node, mod))
                found.setdefault((rx.pattern, rx.flags), (base, f"line {node.lineno}", rx))
                if node.func.attr != "compile":
                    uses.setdefault((rx.pattern, rx.flags), set()).add(node.func.attr)
            elif node.func.attr in METHODS and isinstance(getattr(mod, node.func.value.id, None), re.Pattern):
                v = getattr(mod, node.func.value.id)
                uses.setdefault((v.pattern, v.flags), set()).add(node.func.attr)
    return [(f, name, rx, uses.get(key) or set(METHODS)) for key, (f, name, rx) in found.items()]


def texts(n):
    """Text made to make a pattern backtrack: runs of one character or two, and runs between a start and an end that
    almost match (a time, a value and its unit, a tag, a reference)."""
    for c in [" ", "\t", "\n", "a", "A", "0", ".", ",", "-", "/", ":", "<", "(", "[", "{", "&", "\"", "\\", "e", "#", "_", "|",
              "x ", "a ", "A ", "1 ", "a/", "0.", "1,", "1-", "a-", "a.", "Aa", "a\n", ", ", "1/", "1:", "1e", "a_", "<p>", "<a",
              "<br>", "1.1 "]:
        yield (c * (n // len(c) + 1))[:n]
    for pre, mid, end in [("10:30", " ", "x"), ("5x", " ", "y"), ("a", " ", "b"), ("1", " ", "x"), ("2024-01-01", " ", "x"),
                          ("Jan", " ", "x"), ("<p>", "x", ""), ("1 ", "a ", "!"), ("a", "1", "!"), ("1", "0", "x"),
                          ("x", ".", "!"), ("5 ", "mg ", "!"), ("PR ", " ", "a"), ("x for", " ", "1/1/1"), ("<", "a", ""),
                          ("Patient/", "a", "/_history/"), ("x", "a", "/"), ("2024", "0", "x"), ("5", " ", "a\nb"),
                          ("", "A/b/_history/", "\nx/")]:
        yield pre + mid * (n // len(mid)) + end
    # a run that ends a line with more after it: a "$" or a "." that can't cross the newline fails there, and a pattern
    # that tries every shorter run before it (a date's "[T ]+(.*)$") scans to it from each
    for pre in ["", "2024-01-01", "01/02/2024", "1 Jan 2024", "Jan 1, 2024", "10:30", "5", "a"]:
        for mid in [" ", ",", "T", "a", "0"]:
            yield pre + mid * (n // len(mid)) + "\nx"


def sweep(rx, methods, n):
    for s in texts(n):
        if isinstance(rx.pattern, bytes):
            s = s.encode()
        for m in methods:
            if m in ("sub", "subn"):
                getattr(rx, m)(s[:0], s)
            elif m in ("findall", "finditer", "split"):
                list(getattr(rx, m)(s)) if m == "finditer" else getattr(rx, m)(s)
            else:
                getattr(rx, m)(s)
    return True


def _reference():
    t0 = time.process_time()
    sweep(REFERENCE, METHODS, N)
    return time.process_time() - t0


def _against_reference(rx, methods, n):
    """In the child: the reference's processor time, the pattern's, and the reference's again (the load may change
    meanwhile: the smaller of the two counts). The limit set before the pattern: RATIO times the first reference, never
    more than BUDGET, with room for the second reference after it (SIGXCPU ends a pattern that goes far past it)."""
    ref1 = _reference()
    t1 = time.process_time()
    limit = math.ceil(t1 + min(RATIO * ref1, BUDGET) + 3 * ref1 + 1)
    resource.setrlimit(resource.RLIMIT_CPU, (limit, limit + 1))
    sweep(rx, methods, n)
    took = time.process_time() - t1
    return min(ref1, _reference()), took


def too_slow(rx, methods, n, cap=SECONDS):
    """Why the pattern is too slow on the crafted texts, or None: over the cap, and then over RATIO times the reference
    (or BUDGET, whichever is less)."""
    r = bounded.run(sweep, rx, methods, n, cpu_seconds=cap, seconds=BACKSTOP)
    if r.ok:
        return None
    if not r.why.startswith("used more than"):   # it raised: no second try
        return r.why
    again = bounded.run(_against_reference, rx, methods, n, seconds=BACKSTOP)
    if again.ok and again.value[1] <= min(RATIO * again.value[0], BUDGET):
        return None
    took = f"{again.value[1]:.2f} s, the reference {again.value[0]:.2f} s" if again.ok else \
        (again.why if not again.why.startswith("the child ended") else f"over {RATIO} times the reference or {BUDGET:g} s")
    return f"{r.why}; tried again against the reference: {took}"


class Patterns(unittest.TestCase):
    def test_a_backtracking_pattern_still_fails_and_a_slow_linear_one_passes(self):
        """The second try lets a machine's load through, never a pattern that backtracks."""
        self.assertIsNotNone(too_slow(re.compile(r"\s+$"), ["search"], N))
        # the slowest pattern here (linear: 1.7 s on N, 2.6 s on 1.5 N), over a 1 s cap as a busy machine would take
        # it past its own: the first try fails, the second passes
        slowest = [rx for f, name, rx, _ in patterns() if (f, name) == ("common.py", "_QUALIFIERS")][0]
        self.assertFalse(bounded.run(sweep, slowest, METHODS, 3 * N // 2, cpu_seconds=1).ok)
        self.assertIsNone(too_slow(slowest, METHODS, 3 * N // 2, cap=1))

    def test_none_backtracks(self):
        found = patterns()
        self.assertGreater(len(found), 80)   # the scan found them (a broken scan must not pass for no patterns)
        names = {(f, name) for f, name, _, _ in found}
        for f, name in BOUNDED:
            self.assertIn((f, name), names, "BOUNDED names a pattern that's gone")
        slow = []
        for f, name, rx, methods in found:
            n = BOUNDED.get((f, name), N)
            why = too_slow(rx, sorted(methods), n)
            if why:
                slow.append(f"{f} {name} {rx.pattern[:80]!r} ({'/'.join(sorted(methods))}): {why}")
        self.assertEqual(slow, [], "patterns that backtrack on long crafted text:\n" + "\n".join(slow))


def _parse(parse, files, kw):
    """Read, or refused in words (a ValueError): either way, done."""
    try:
        parse(files, **kw)
    except ValueError:
        pass


def _tidy(events):
    details = {str(e["id"]): {} for e in events}
    encounters.tidy(events, details)
    return [(e["k"], e["title"]) for e in events], details


def _write(d, files):
    out = {}
    for rel, data in files.items():
        p = os.path.join(d, *rel.split("/"))
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "wb") as f:
            f.write(data if isinstance(data, bytes) else data.encode())
        out[rel] = p
    return out


class SameReadings(unittest.TestCase):
    """The patterns written so they don't backtrack read what they read before, on text as files hold it."""

    def test_spreadsheet_values_times_and_flags(self):
        old_value = re.compile(rf"\s*({common.BOUNDS})?\s*({common.NUMBER})\s*(.*?)\s*$")
        old_flag = re.compile(r"^(?:(.*?)\s+)?(HH|LL|H|L|(?i:high|low))\s*\*?$")
        old_time = re.compile(r"(\d{1,2})[:.h](\d{2})(?:[:.](\d{2}))?(?:[.,]\d+)?\s*([AaPp]\.?[Mm]\.?)?\s*(Z|[+-]\d{2}:?\d{2})?\s*$")
        for s in ["5", " 5.2 mg/dL ", "<0.5", "> OR = 60 mL/min", "18.1 H", "18.1 g/dL H", "4,5", "1,250 HH", "7 x  y",
                  "5\nmg", "=<5 *", "1.2E-3 mmol/L L*", "Negative", "", "  ", "12 high", "12 LOW *", "3 Hb"]:
            m = old_value.match(s.strip())
            want = (m.group(1), m.group(2), m.group(3)) if m else None
            n = csv_labs._VALUE_RE.match(s.strip())
            self.assertEqual((n.group(1), n.group(2), n.group(3)) if n else None, want, s)
            rest = (m.group(3) if m else s.strip())
            f, g = old_flag.match(rest), csv_labs._TRAILING_FLAG.search(rest)
            self.assertEqual((g.group(1), rest[:g.start()].rstrip() or None) if g else None,
                             (f.group(2), f.group(1) or None) if f else None, rest)
        for s in ["08:30", "8:30 PM", "8.30pm", "08:30:15+01:00", "08:30:15.250Z", "8h30", "10:30 a.m.", "10:30   +0100", "10:30 x",
                  "25:00", "8:3"]:
            m, n = old_time.match(s), csv_labs._TIME.match(s)
            self.assertEqual(n.groups() if n else None, m.groups() if m else None, s)

    def test_fhir_tails_and_paragraphs(self):
        old_tail, old_ref = re.compile(r"([A-Za-z]+/[^/]+)$"), re.compile(r"([A-Za-z]+/[^/]+?)(?:/_history/.*)?$")
        for s in ["Patient/1", "http://x/fhir/Patient/1", "urn:uuid:1234", "urn:x:Patient/1", "http://x/fhir/Patient/1/_history/2",
                  "Patient/1/_history/2", "a/b/c", "fhirPatient/1", "1/2", "Patient/", "x/Patient-a/1"]:
            for old, new in ((old_tail, fhir._TAIL), (old_ref, fhir._REF_TAIL)):
                m, n = old.search(s), new.search(s)
                self.assertEqual(n.group(1) if n else None, m.group(1) if m else None, (s, new.pattern))
        for div in ["<div><p>a</p><p>Procedures: x; y</p></div>", "<p>a\nb</p>", "<p><p>x</p>", "<p>open", "x</p><p>y</p>",
                    "<p></p><p>z</p>trailing</p>"]:
            self.assertEqual(fhir._paragraphs(div), re.findall(r"<p>(.*?)</p>", div, re.S), div)


class CraftedFiles(unittest.TestCase):
    """The closing check's files (#1186), read by their importers in a child given a few seconds."""

    def read(self, parse, files, seconds=SECONDS, **kw):
        with tempfile.TemporaryDirectory() as d:
            t = time.monotonic()
            r = bounded.run(_parse, parse, _write(d, files), kw, cpu_seconds=seconds, seconds=BACKSTOP)
            self.assertTrue(r.ok, f"{r.why} (after {time.monotonic() - t:.1f} s)")

    def test_spreadsheet_cells(self):
        # a Time cell of "10:30", spaces and "x" (cubic: 2,500 spaces held the server 7.8 s, 20,000 over an hour); a
        # value cell "5x", spaces, "y"; a flag after spaces; a header cell of "(" (claims and payments read it too)
        sp = " " * 40_000   # csv reads a cell of at most 131,072 characters
        rows = ["Date,Time,Test,Value,Unit", f'2024-03-01,"10:30{sp}x",Glucose,90,mg/dL', f'2024-03-02,08:00,Glucose,"5x{sp}y",mg/dL',
                f'2024-03-03,08:00,Glucose,"5 1{" a" * 40_000}!",mg/dL', f'2024-03-04,08:00,Glucose,"{sp}5{sp}H{sp}",mg/dL',
                "2024-03-05,08:00,Glucose,95,mg/dL"]
        self.read(csv_labs.parse, {"labs.csv": "\r\n".join(rows) + "\r\n"})
        # a Date cell of a date, spaces, a newline and "x" (a 40 KB file held the server 12.8 s), in each date form
        nl = "".join(f'"{d}{sp}\nx",Glucose,90\r\n' for d in ("2024-03-01", "01/03/2024", "1 Mar 2024", "Mar 1, 2024"))
        self.read(csv_labs.parse, {"labs.csv": "Date,Test,Value\r\n" + nl + "2024-03-05,Glucose,95\r\n"})
        self.read(claims_csv.parse, {"claims.csv": "Date,Provider,Billed\r\n" + nl + "2024-03-05,Clinic,90\r\n"})
        self.read(payments_csv.parse, {"payments.csv": "Date,Payee,Amount\r\n" + nl + "2024-03-05,Clinic,90\r\n"})
        head = '"' + "(" * 100_000 + '",' + '"' + "[" * 100_000 + '"'
        self.read(csv_labs.parse, {"labs.csv": head + "\r\nDate,Test,Value\r\n2024-03-01,Glucose,90\r\n"})
        self.read(claims_csv.parse, {"claims.csv": head + "\r\nDate,Provider,Billed\r\n2024-03-01,Clinic,90\r\n"})
        self.read(payments_csv.parse, {"payments.csv": head + "\r\nDate,Payee,Amount\r\n2024-03-01,Clinic,90\r\n"})

    def test_fhir_narrative_and_references(self):
        # an Encounter's narrative of "<p>" (196 KB held the server 26 s); a 1 MB fullUrl and reference of letters
        enc = {"resourceType": "Encounter", "id": "e1", "status": "finished", "class": {"code": "AMB"},
               "type": [{"text": "Office visit"}], "period": {"start": "2024-03-01T09:00:00Z", "end": "2024-03-01T09:30:00Z"},
               "text": {"status": "additional", "div": "<p>" * 200_000}, "subject": {"reference": "a" * 1_000_000}}
        obs = {"resourceType": "Observation", "status": "final", "code": {"text": "Glucose"}, "effectiveDateTime": "2024-03-01",
               "valueQuantity": {"value": 90, "unit": "[" * 200_000 + "{" * 200_000}, "encounter": {"reference": "a" * 1_000_000}}
        bundle = {"resourceType": "Bundle", "type": "collection",
                  "entry": [{"fullUrl": "a" * 1_000_000, "resource": enc}, {"fullUrl": "urn:" + "a" * 1_000_000, "resource": obs}]}
        self.read(fhir.parse, {"bundle.json": json.dumps(bundle)})
        # references of "A/b/_history/" * 8,000 and a newline, that the index doesn't hold (3.5 s each)
        near = {"reference": "A/b/_history/" * 8_000 + "\nx/"}
        obs = {"resourceType": "Observation", "status": "final", "code": {"text": "Glucose"}, "effectiveDateTime": "2024-03-01",
               "valueQuantity": {"value": 90, "unit": "mg/dL"}, "encounter": near, "subject": near, "performer": [near]}
        self.read(fhir.parse, {"bundle.json": json.dumps({"resourceType": "Bundle", "type": "collection",
                                                          "entry": [{"resource": obs}] * 3})})

    def test_mychart_html(self):
        # a letter's bodyHTML of "<" (195 KB held the server 6.3 s), a study report's of "<a"
        letters = {"departments": {}, "letters": [{"dateISO": "2024-03-01", "depId": "1", "detail": {"bodyHTML": "<" * 1_000_000}}]}
        study = {"impression": {"hasContent": True, "contentAsHtml": "<a" * 500_000}}
        results = {"results": [{"orderName": "X-ray", "resultDate": "2024-03-01", "studyResult": study, "components": []}]}
        self.read(epic_mychart.parse, {"letters/x_letters.json": json.dumps(letters),
                                       "messages/x_messages.json": '{"details": {}, "users": {}, "list": {}}',
                                       "test-results/x_test_results_raw.json": json.dumps(results)})

    def test_stored_titles(self):
        # encounters.tidy runs on every stored event each time a profile's records are put together: a visit titled
        # 50,000 spaces and "a" held the server 5 s each time, until its import was undone
        long = [" " * 1_000_000 + "a", " " * 1_000_000 + "OFFICE VISIT MDM", "PR " + " " * 1_000_000 + "a",
                "appointment reminder" + " " * 1_000_000 + "for 3/27/26x", "Chart review" + " " * 1_000_000 + "!"]
        events = [{"id": i * 2 + j, "k": k, "t": "2026-03-27", "title": t} for i, t in enumerate(long)
                  for j, k in enumerate(("visit", "appt_msg"))]
        r = bounded.run(_tidy, events, cpu_seconds=SECONDS, seconds=BACKSTOP)
        self.assertTrue(r.ok, r)
        self.assertEqual(r.value[0], [(e["k"], e["title"]) for e in events], "a title that long is left as it is")
        r = bounded.run(_tidy, [{"id": 1, "k": "visit", "t": "2026-03-27", "title": " PR OFFICE/OUTPATIENT ESTABLISHED HIGH MDM 40 MIN"},
                                {"id": 2, "k": "visit", "t": "2026-03-27", "title": "Chart review"},
                                {"id": 3, "k": "auto_msg", "t": "2026-03-27", "title": "Appointment reminder  for 3/27/26  "}],
                        cpu_seconds=SECONDS, seconds=BACKSTOP)
        self.assertEqual(r.value[0], [("visit", "Office visit"), ("contact", "Chart review"), ("appt_msg", "Appointment reminder")])
        self.assertEqual(r.value[1]["1"], {"billed": " PR OFFICE/OUTPATIENT ESTABLISHED HIGH MDM 40 MIN"})

    def test_lab_names_of_a_long_row_name(self):
        # common.lab_names runs on every records assembly, on each row name an import kept (held to 1 MiB): reading
        # "a (((...)" as "<lab> (<org>)" copied and looked up each prefix ending at a " (", quadratic in its length (a
        # 400,000-character name took 13 s each time the profile was read)
        for name in ("a" + " (" * 500_000 + ")", "Alkaline Phosphatase" + " (" * 500_000 + ")", " (" * 500_000 + "Sodium (Lab)"):
            r = bounded.run(common.lab_names, [name], rows=[name], cpu_seconds=2, seconds=BACKSTOP)
            self.assertTrue(r.ok, r)
        n = "Alkaline Phosphatase (Northfield Lab (East))"   # a lab in a second unit is still read so
        self.assertEqual(common.lab_names([n]), {n: "Alkaline phosphatase (Northfield Lab (East))"})

    def test_tidy_lab_name(self):
        # (#1622, CodeQL py/polynomial-redos) a lab name is an imported file's author's: tidying one of 200,000
        # characters of spaces, " -" or ":" takes no time; one over 200 characters (lab names are short) has its
        # spacing collapsed and nothing else, and the trailing ":" or " -" goes from a name within it, with the spaces
        # before it
        for name, want in ((" " * N, ""), ("a" + " " * N + ":", "a"), ("SPECIMEN" + " " * N + "-", "Specimen"),
                           (" -" * (N // 2), None), (":" * N, None), ("a" + " -" * (N // 2), None),
                           ("a" + " :" * (N // 2), None), ("Neutrophils" + " -" * (N // 2) + " %", None)):
            r = bounded.run(common.tidy_lab_name, name, cpu_seconds=2, seconds=BACKSTOP)
            self.assertTrue(r.ok, r)
            self.assertEqual(r.value, " ".join(name.split()) if want is None else want)
        for name, want in (("SPECIMEN TYPE:", "Specimen type"), ("Specimen Type  \t -", "Specimen Type"),
                           ("Glucose :", "Glucose"), ("Glucose-", "Glucose-"), ("Glucose -  -", "Glucose - -"),
                           ("Lymphocytes, Absolute :", "Lymphocytes (absolute)"), (" -", "-"), ("a:", "a")):
            self.assertEqual(common.tidy_lab_name(name), want, name)
        for n in (200, 201):
            name = "a" * (n - len(" Specimen Type:")) + " Specimen  Type:"
            self.assertEqual(len(" ".join(name.split())), n)
            self.assertEqual(common.tidy_lab_name(name), " ".join(name.split()) if n > 200 else
                             "a" * (n - len(" Specimen Type:")) + " Specimen Type", n)

    def test_strip_html(self):
        for s in ("<" * 2_000_000, "<a" * 1_000_000, "<a " * 700_000 + ">"):
            r = bounded.run(common.strip_html, s, cpu_seconds=SECONDS, seconds=BACKSTOP)
            self.assertTrue(r.ok, r)
        self.assertEqual(common.strip_html("<p>a &amp; b</p><br/>c"), " a & b  c")
        self.assertEqual(common.strip_html("1 < 2 <b>x</b>"), "1 < 2  x ")   # a stray "<" stays; the tag after it goes


if __name__ == "__main__":
    unittest.main()
