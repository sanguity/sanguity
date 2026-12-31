#!/usr/bin/env python3
"""The lab spreadsheet importer in Rust against this checkout's Python: each call is recorded from server.importers in
the recorder's canonical form, answered by crates/records/examples/import, and the two recordings are compared with
tools/recorder/compare.py. Everything is made up.

  python3 tests/test_rust_import.py

Needs cargo and the Python with Unicode 15.0 (3.12); without them it is skipped, or fails where SANGUITY_PARITY=1, as
CI's rust job sets it. A call the command doesn't answer yet is named in the output, and must still differ from Python
in a recorded case: one that no longer does comes off the list."""
import json, os, re, shutil, socket, subprocess, sys, tempfile, unicodedata, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
RECORDER = os.path.join(ROOT, "tools", "recorder")
sys.path[:0] = [ROOT, os.path.join(ROOT, "tools"), RECORDER]

import canon   # noqa: E402
import made   # noqa: E402
import run_tests   # noqa: E402

REQUIRED = os.environ.get("SANGUITY_PARITY") == "1"
EXE = None
_SOCKETS = None

CALLS = ("detect", "reads", "sniff", "refusal", "parse", "match")
NOT_WRITTEN = ("parse",)   # the calls the command doesn't answer yet
HEADER_RS = os.path.join(ROOT, "crates", "records", "src", "import", "csv", "header.rs")

SPREADSHEETS = {
    "labs.csv": b"Date,Test,Value,Unit,Reference range\n2025-03-14,Kalium,\"4,1\",mmol/L,3.5 - 5.1\n",
    "other.csv": b"When;What;How much\n03/04/2025;Kalium;4.2\n",
}
NO_SPREADSHEET = {"notes.pdf": b"%PDF-1.7 Kalium"}
# a layout remembered for other.csv, so that matching has something to find
SAVED = [{"id": 3, "headers": ["When", "What", "How much"], "columns": {"0": "date", "1": "test", "2": "value"},
          "created": "2025-01-01"}]


ROW = b"2025-03-14,Kalium,4.1\n"
ALL_PARTS = b"Date,Test,Value,Unit,Low,Flag\n" + ROW


def uploads():
    """{name: files}: a made-up upload for each thing that decides what detect, reads and refusal answer"""
    one = {   # a file alone
        "every-part": ALL_PARTS,
        "range": b"Collected,Analyte,Result,Ref. range\n" + ROW,
        "high": b"Draw Date,Component,Your value,Upper limit,Abnormal flag\n" + ROW,
        "two-of-three": b"When,Test,Value\n" + ROW,
        "one-of-three": b"When,What,Value\n" + ROW,
        "notes-in-brackets": "Date (UTC),Test [name],Value (numeric),Units (\u00b5)\n".encode() + ROW,
        "a-header-too-long-for-notes": b"Date (" + b"x" * 200 + b"),Test,Value\n" + ROW,
        "semicolons": b"Date;Test;Value\n2025-03-14;Kalium, serum;4,1\n",
        "tabs-and-returns": b"Date\tTest\tValue\r\n2025-03-14\tKalium\t4,1\r",
        "a-sep-line": b'"SEP=|"\nDate|Test|Value\n2025-03-14|Kalium, serum|4,1\n',
        "a-title": b"Lab export for Robin (fictional),,\n\n,,\n" + ALL_PARTS,
        "rows-of-nothing": b",,,\n" * 40 + ALL_PARTS,
        "ten-rows-above": b"a note\n" * 10 + ALL_PARTS,
        "nine-rows-above": b"a note\n" * 9 + ALL_PARTS,
        "a-stray-quote": b'a 5" note\n' + ALL_PARTS + ROW * 12,
        "a-name-over-two-lines": b'"Date\nof the test",Test,"Value"\n' + ROW,
        "a-cell-too-long": b"Note," + b"x" * 131_073 + b"\nDate,Test,Value\n" + ROW,
        "results-and-no-names": b"2025-03-14,Kalium,4.1\n2025-03-15,Kalium,low\n",
        # two rows naming two required columns each: the one naming more columns, not the wider one
        "the-row-naming-more": b"Date,Value,a,b,c\nDate,Test,Unit\n",
        "the-wider-row-naming-less": b"Date,Value,Kalium,b\nx|y\nTest,Low,Unit\n",
        "a-result-says-low": b"Datum,Analyse,Ergebnis,Low\n2025-03-14,Kalium,negativ,low\n",
        "names-above-a-wider-row": b"Name,Robin,Born\nWhen,What,How much,Note\n2025-03-14,Kalium,4,x\n",
        "numbers-alone": b"a,b,c\n<= 5,or,x\n> OR = 60,y,z\n",
        "columns-without-names": b";Analyse;Ergebnis;\n2025-03-14;Kalium;4,1;\n",
        "a-title-with-a-date": b"Born,1990-01-01\nWhen,What,How much\nx,2025-03-14,4\n",
        "nothing": b"",
        "delimiters-alone": b"\n\n,,,\n",
        "windows-1252": b"Date,Test,Value\n2025-03-14,H\xe4moglobin,14\n",
        "a-mark": b"\xef\xbb\xbfDate,Test,Value\n" + ROW,
        "utf-16": "Date\tTest\tValue\n2025-03-14\tKalium\t4\n".encode("utf-16"),
        "not-utf-16": b"\xff\xfe\x00\xd8A\x00,\x00",
        "a-half-line-past-16-kb": b"x" * 16_380 + b"\n" + ALL_PARTS,
        "a-character-cut-at-16-kb": b"Date,Test,Value,Note\n" + b"x" * 16_362 + "\u00fc,1\n".encode(),
        "names-only-past-16-kb": b"note\n" * 4_000 + ALL_PARTS,
        "long-names": ",".join(["N" * 60, *(f"Col {i}" for i in range(20))]).encode() + b"\n1\n",
    }
    found = {name: {"a.csv": data} for name, data in one.items()}
    other = b"When,What\n1,2\n"
    found.update({
        "a-hidden-bom": {"a\u202egpj.csv": "When,\u202eWhat\x1b\u2066\n1,2\n".encode()},
        "a-long-path": {"folder/" + "n" * 100 + " end.csv": other},
        "five-files": {f"{n}.csv": other for n in "edcba"},
        "one-file-unreadable-as-text": {"a.csv": ALL_PARTS, "b.csv": one["not-utf-16"]},
        "left-beside": {"a.csv": other, "._a.csv": b"\x00\x05", "sub/Thumbs.db": b"x"},
        "not-spreadsheets-alone": {"a.csv": other, "b.pdf": b"%PDF-1.4"},
        "one-known-one-not": {"A.CSV": ALL_PARTS, "b.tsv": other, "c.txt": b"Date,Test,Value\n"},
    })
    return found


def _rows(head, row="2025-03-14,A,1\n", times=1):
    return (head + "\n" + row * times).encode()


def offers():
    """{name: files}: a made-up upload for each thing that decides what sniff answers"""
    one = {
        "guesses": _rows("Colection date,Test namee,Resullt,Unit,Unit,Referance range,Ref. Lo [x],Value (numeric),Flag"),
        "a-guess-without-the-notes": _rows("When,What,Resullt (as printed by the machine)"),
        "two-columns": _rows("When,What"),
        "500-columns": _rows(",".join(f"c{i}" for i in range(500))),
        "501-columns": _rows(",".join(f"c{i}" for i in range(501))),
        "long-names-and-cells": _rows("n" * 201 + ",What,How much", "c" * 61 + ",A,1,past the names\n", 7),
        "signs-and-controls": _rows("When\u202e,Result #,Result %\x07", "a\u2066b,\x1b,\xa0  c\n"),
        "rows-of-nothing": _rows("When,What,How much", "\n,,\n\x07, ,\t\n"),
        "a-quoted-name-over-two-lines": _rows('"When\ndrawn",What,How much', '"a\nb",c,d\n'),
        "semicolons-and-returns": b"Wann;Was;Wieviel\r\n14.03.2025;Kalium;4,1\r15.03.2025;Kalium;4,2",
        "utf-16": "When\tWhat\tHow much\n2025-03-14\tKalium\t4\n".encode("utf-16"),
        "a-sep-line": b"sep=|\nWhen|What|How much\nx|y|z\n",
        "a-cell-too-long-in-the-header": _rows("When,What," + "x" * 131_073),
    }
    found = {name: {"a.csv": data} for name, data in one.items()}
    same = _rows("When,What,How much", "d,B,2\n", 4)
    found["one-row-in-two-files"] = {"b.csv": b"a title\n" + same, "a.csv": same, "c.csv": _rows("x,y,z")}
    long = "When,What," + "N" * 80 + " (100) "
    found["names-that-differ-past-80"] = {"a.csv": _rows(long + "mg"), "b.csv": _rows(long + "%")}
    for name, head in (("over-200-characters", "When,What,Resullt" + "." * 200),
                       ("accents-under-200-characters", "When,What,Resullt" + "\u00e9" * 150),
                       ("not-close-enough", "When,What,Reportedxyz"), ("a-fourth-closest", "High,Range,reference rangeh"),
                       ("close-only-with-its-notes", "Test,Low,refehrence range low (mg)")):
        found[name] = {"a.csv": _rows(head)}
    found["one-file-without-data"] = {"a.csv": same, "b.csv": b"When,What,How much\n"}
    found["a-file-left-beside"] = {"a.csv": same, "._a.csv": b"\x00\x05"}
    for n in (10, 11):
        found[f"{n}-layouts"] = {f"{i:02d}.csv": _rows(f"When,What,Note {i}") for i in range(n)}
    return found


def layouts(files):
    """The saved layouts each of `files` is matched with: none, its own rows' and near misses"""
    from server.importers import csv_labs
    with tempfile.TemporaryDirectory() as work:
        write_case(work, files, {})
        sniffed = csv_labs.sniff({rel: os.path.join(work, rel) for rel in files}) or {}
    own = [x["lookup_headers"] for x in sniffed.values()]

    def kept(rows, first=1):
        return [{"id": first + i, "headers": h, "columns": {"0": "date"}, "created": "2025-01-01"}
                for i, h in enumerate(rows)]
    return {"none": [], "own": kept(own), "twice": kept(own) + kept(own, 50), "one": kept(own[:1]),
            "near": kept([h[::-1] for h in own] + [h[:-1] for h in own])}


def _no_network(*args, **kwargs):
    raise OSError("no network in this test")


def setUpModule():
    global EXE, _SOCKETS
    why = None
    try:
        run_tests.find_cargo()
    except run_tests.CantRun as e:
        why = str(e)
    if unicodedata.unidata_version != "15.0.0":
        why = "needs the Python with Unicode 15.0.0"
    if why:
        if REQUIRED:
            raise AssertionError(why)
        raise unittest.SkipTest(why)   # weakened: only outside CI's rust job, which sets SANGUITY_PARITY=1
    _SOCKETS = socket.socket.connect, socket.create_connection
    socket.socket.connect = socket.create_connection = _no_network
    EXE = build()


def tearDownModule():
    if _SOCKETS:
        socket.socket.connect, socket.create_connection = _SOCKETS


def build():
    """Builds the command and gives where it is"""
    r = subprocess.run([run_tests.find_cargo(), "build", "--release", "--locked", "-p", "records", "--example",
                        "import", "--message-format=json-render-diagnostics"],
                       cwd=os.path.join(ROOT, "crates"), stdout=subprocess.PIPE, text=True)
    if r.returncode:
        raise RuntimeError("the command didn't build")
    for line in r.stdout.splitlines():
        message = json.loads(line)
        if message.get("reason") == "compiler-artifact" and message["target"]["name"] == "import":
            return message["executable"]
    raise RuntimeError("cargo built no import example")


def request(files, call, **said):
    return {"importer": "csv", "files": list(files), "call": call, "mapping": None, "header_rows": None,
            "dates": None, "prefer": None, "saved": [], "edition": "server", **said}


def write_case(folder, files, said):
    for rel, data in files.items():
        path = os.path.join(folder, rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "wb") as f:
            f.write(data)
    with open(os.path.join(folder, "request.json"), "w", encoding="ascii") as f:
        json.dump(said, f)


def python_answer(files, said):
    """What server.importers gives for one request, files being {rel: path}"""
    from server import importers
    from server.importers import common, csv_labs
    call = said["call"]

    def answer():
        if call == "parse":
            return csv_labs.parse(files, said["mapping"], said["header_rows"], said["dates"], said["prefer"])
        if call == "match":   # as tools/recorder/importer.py asks it
            sniffed = csv_labs.sniff(files)
            if not sniffed:
                return None
            saved = [{**m, "columns": {int(i): f for i, f in m["columns"].items()}} for m in said["saved"]]
            matched = importers._match_csv_maps(sniffed, saved)
            if len(matched) != len(sniffed) and len(sniffed) > csv_labs.MAX_LAYOUTS:
                raise ValueError(csv_labs.too_many(len(sniffed)))
            return {rel: m["id"] for rel, m in matched.items()}
        return getattr(csv_labs, call)(files)
    try:
        if said["edition"] == "phone":
            with common.columns_quoted():
                return answer()
        return answer()
    except ValueError as e:
        return canon.Refused(type(e).__name__, str(e))


def write_recording(out, answers):
    """A recording compare.py reads: {case: the answer's canonical text}"""
    for name, text in answers.items():
        os.makedirs(os.path.join(out, name))
        for layer, content in (("case", canon.dumps({"random": []})), ("answer", text)):
            with open(os.path.join(out, name, layer + ".json"), "w", encoding="ascii", newline="\n") as f:
                f.write(content)
    made.write(out, ROOT, {name: ["answer"] for name in answers}, done=True)


def record_cases(work, cases):
    """Makes each of `cases` ({name: (files, request)}) a folder the command reads, and records what Python answers:
    ([the case folders], the recording's folder). The one place the recording is made."""
    folders, answers = [], {}
    for name, (files, said) in cases.items():
        folder = os.path.join(work, "in", name)
        os.makedirs(folder)
        write_case(folder, files, said)
        folders.append(folder)
        paths = {rel: os.path.join(folder, rel) for rel in files}
        answers[name] = canon.dumps(python_answer(paths, said))
    reference = os.path.join(work, "python")
    os.makedirs(reference)
    write_recording(reference, answers)
    return folders, reference


def run_command(folders):
    return subprocess.run([EXE, *folders], capture_output=True, timeout=600)


def split_answers(text):
    """The canonical texts one after another"""
    out, at = [], 0
    while at < len(text):
        end = json.JSONDecoder().raw_decode(text, at)[1]
        out.append(text[at:end + 1])
        at = end + 1
    return out


def record_rust(work, folders):
    r = run_command(folders)
    if r.returncode:
        raise AssertionError(f"exit {r.returncode}: {r.stderr.decode()}")
    answers = split_answers(r.stdout.decode("ascii"))
    if len(answers) != len(folders):
        raise AssertionError(f"{len(folders)} cases and {len(answers)} answers")
    out = os.path.join(work, "rust")
    os.makedirs(out)
    write_recording(out, {os.path.basename(folder): text for folder, text in zip(folders, answers)})
    return out


def compare(a, b, *options):
    r = subprocess.run([sys.executable, "-I", "-B", os.path.join(RECORDER, "compare.py"), a, b, *options],
                       capture_output=True, text=True)
    return r.returncode, r.stdout + r.stderr


class Comparison(unittest.TestCase):
    def setUp(self):
        self.work = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.work)

    def same(self, cases):
        folders, reference = record_cases(self.work, cases)
        code, said = compare(reference, record_rust(self.work, folders))
        self.assertEqual(code, 0, said)

    def test_each_call_answers_as_python_does_or_is_listed_as_not_written(self):
        self.assertLessEqual(set(NOT_WRITTEN), set(CALLS))
        print(f"import: not written yet: {', '.join(NOT_WRITTEN) or 'none'}", flush=True)
        folders, reference = record_cases(self.work, {
            f"{call}-{edition}": (SPREADSHEETS, request(SPREADSHEETS, call, edition=edition, saved=SAVED))
            for call in CALLS for edition in ("server", "phone")})
        rust = record_rust(self.work, folders)
        for call in CALLS:
            with self.subTest(call):
                code, said = compare(reference, rust, "--case", call + "-*")
                if call in NOT_WRITTEN:
                    self.assertEqual(code, 1, f"{call} answers as Python does: take it off NOT_WRITTEN\n{said}")
                else:
                    self.assertEqual(code, 0, said)

    def test_recognising_and_refusing_answer_as_python_does(self):
        self.same({f"{call}-{edition}-{name}": (files, request(files, call, edition=edition))
                   for name, files in uploads().items() for call in ("detect", "reads", "refusal")
                   for edition in ("server", "phone")})

    def test_offering_and_matching_columns_answer_as_python_does(self):
        cases = {}
        for name, files in {**uploads(), **offers()}.items():
            cases[f"sniff-{name}"] = (files, request(files, "sniff"))
            for kind, saved in layouts(files).items():
                cases[f"match-{kind}-{name}"] = (files, request(files, "match", saved=saved))
        self.same(cases)

    def test_every_spelling_of_a_column_name_is_the_importers(self):
        from server.importers import csv_labs
        with open(HEADER_RS, encoding="utf-8") as f:
            table = f.read().split("const SPELLINGS", 1)[1].split("];", 1)[0]
        rust = [(s, field.lower()) for s, field in re.findall(r'\("([^"]*)", Field::(\w+)\)', table)]
        self.assertEqual(rust, [(s, field) for field, spellings in csv_labs.FIELDS.items() for s in spellings])

    def test_an_upload_without_a_spreadsheet_is_answered_alike(self):
        calls = [c for c in CALLS if c != "parse" or c not in NOT_WRITTEN]
        self.same({call: (NO_SPREADSHEET, request(NO_SPREADSHEET, call)) for call in calls})

    def test_a_difference_and_a_missing_case_are_said(self):
        calls = ("detect", "refusal")
        folders, reference = record_cases(self.work, {c: (NO_SPREADSHEET, request(NO_SPREADSHEET, c)) for c in calls})
        rust = record_rust(self.work, folders)
        answer = os.path.join(rust, "detect", "answer.json")
        with open(answer, "w", encoding="ascii") as f:
            f.write("0.5\n")
        code, said = compare(reference, rust)
        self.assertEqual(code, 1, said)
        self.assertIn("detect", said)
        self.assertIn("0.5", said)
        shutil.rmtree(os.path.join(rust, "detect"))
        code, said = compare(reference, rust)
        self.assertNotEqual(code, 0, said)
        self.assertIn("detect", said)
        empty = os.path.join(self.work, "empty")
        os.makedirs(empty)
        self.assertEqual(compare(reference, empty)[0], 2)


class Command(unittest.TestCase):
    def setUp(self):
        self.work = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.work)

    def case(self, name, files, said):
        folder = os.path.join(self.work, name)
        os.makedirs(folder)
        write_case(folder, files, said)
        return folder

    def test_every_call_is_taken_with_every_choice(self):
        files = {**SPREADSHEETS, "sub/more.csv": SPREADSHEETS["labs.csv"]}
        choices = [
            {},
            {"edition": "phone", "prefer": "day first", "dates": {"labs.csv": {"/": "month first"}},
             "mapping": {"date": "When", "test": 1, "value": "How much", "unit": "", "panel": None, "other": "x"},
             "header_rows": {"other.csv": {"line": 0, "headers": ["When", "What", "How much"]}},
             "saved": [{"id": 3, "headers": ["When"], "columns": {"0": "date"}, "created": "2025-01-01"}]},
            {"mapping": {"other.csv": {"date": "When"}}},
        ]
        folders = [self.case(f"{call}-{n}", files, request([*files, "gone.csv"], call, **said))
                   for n, said in enumerate(choices) for call in CALLS]
        r = run_command(folders)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(len(split_answers(r.stdout.decode("ascii"))), len(folders))

    def test_a_date_choice_that_isnt_a_known_one_is_passed_over(self):
        said = request(SPREADSHEETS, "parse", prefer="maybe",
                       dates={"labs.csv": {"/": "maybe", ";;": "day first", "": "day first", ".": 1}})
        r = run_command([self.case("dates", SPREADSHEETS, said)])
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(len(split_answers(r.stdout.decode("ascii"))), 1)

    def test_a_request_that_cant_be_answered_is_2(self):
        good = request(SPREADSHEETS, "detect")
        bad = [{**good, "call": "Kalium"}, {**good, "importer": "Kalium"}, {**good, "files": "Kalium"},
               {**good, "files": ["../Kalium.csv"]}, {**good, "edition": "Kalium"},
               {**good, "mapping": {"date": -1}}, {**good, "header_rows": {"a.csv": "Kalium"}}, ["Kalium"]]
        folders = [self.case(str(n), SPREADSHEETS, said) for n, said in enumerate(bad)]
        folders.append(os.path.join(self.work, "no-such-folder"))
        for folder in folders:
            r = run_command([folder])
            self.assertEqual((r.returncode, r.stdout), (2, b""), folder)
            self.assertNotIn(b"Kalium", r.stderr)
        self.assertEqual(run_command([]).returncode, 2)


if __name__ == "__main__":
    unittest.main()
