#!/usr/bin/env python3
"""The lab spreadsheet importer in Rust against this checkout's Python: each call is recorded from server.importers in
the recorder's canonical form, answered by crates/records/examples/import, and the two recordings are compared with
tools/recorder/compare.py. Everything is made up.

  python3 tests/test_rust_import.py

The importer's whole recording (tools/recorder/importer.py) is compared too where there is one: its folder is named by
SANGUITY_IMPORTER_RECORDING (the uploads' files are in <folder>.inputs); with SANGUITY_PARITY=1 and the recorder there,
it is recorded from this checkout, and without the recorder that fails. Without either, the output says what wasn't
compared.

Needs cargo and the Python with Unicode 15.0 (3.12); without them it is skipped, or fails where SANGUITY_PARITY=1, as
CI's rust job sets it. A call the command doesn't answer yet is named in the output, and must still differ from Python
in a recorded case: one that no longer does comes off the list."""
import datetime, json, os, re, resource, shutil, socket, subprocess, sys, tempfile, unicodedata, unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
RECORDER = os.path.join(ROOT, "tools", "recorder")
sys.path[:0] = [ROOT, os.path.join(ROOT, "tools"), RECORDER]

import canon   # noqa: E402
import importer   # noqa: E402
import made   # noqa: E402
import run_tests   # noqa: E402
from server import sandbox   # noqa: E402

REQUIRED = os.environ.get("SANGUITY_PARITY") == "1"
EXE = None
_SOCKETS = None

CALLS = ("detect", "reads", "sniff", "refusal", "parse", "match")
NOT_WRITTEN = ()   # the calls the command doesn't answer yet
# fewer recorded cases than this and the folder given is part of a recording, not the importer's
LEAST_CASES = 3000
# recorded cases the command can't be asked: a place before the first column has no form in the crate's request (an
# accepted difference: 0.4.2 says the column isn't in the file). Each must still be unanswered
NOT_ASKED = ("csv/parse/raise.a_column_before_the_first", "csv/parse/raise.a_column_before_the_first.phone")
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


def sheet(head, *rows, delimiter=","):
    """A spreadsheet of the cells given, a cell quoted where it has the delimiter, a quote or a line break."""
    def cell(c):
        return '"' + c.replace('"', '""') + '"' if any(x in c for x in (delimiter, '"', "\n")) else c
    return ("".join(delimiter.join(map(cell, row)) + "\n" for row in (head, *rows))).encode()


def whole_reads():
    """{name: (files, choices)}: a made-up upload for each sentence and rule of the whole read."""
    from server.importers import csv_labs
    d, abc = "2025-01-01", ["Date", "Test", "Value"]
    found = {}

    def one(name, head, *rows, delimiter=",", **choices):
        found[name] = ({"a.csv": sheet(head, *rows, delimiter=delimiter)}, choices)

    # one and several of each thing kept, and of each kind of row left out
    ranged = [*abc, "Unit", "Reference range"]
    for n in (1, 2, 7):
        one(f"kept-{n}", ranged, [d, "Ok", "4.5", "", ""], *[[d, f"V{i}", "0,500", "", ""] for i in range(n)],
            *[[d, f"R{i}", "5", "", "<0,500"] for i in range(n)], *[[d, f"T{i}", "abc", "", ""] for i in range(n)],
            *[[d, "", f"{i}", "", ""] for i in range(n)], *[["", f"D{i}", "1", "", ""] for i in range(n)])
        one(f"maybe-split-{n}", [*abc, "Unit"], *[[d, f"C{i}", "4", "1"] for i in range(n)])
        found[f"split-{n}"] = ({"a.csv": b"Date,Test,Value,Unit\n2025-01-01,Ok,4.5,mg\n"
                                        + b"".join(f"{d},C{i},4,1,mg\n".encode() for i in range(n))}, {})
        one(f"twice-{n}", abc, *[[d, "A", "1"]] * (n + 1))
        found[f"above-{n}"] = ({"a.csv": b"a,b,c\n" * n + b"Date,Test,Value\n2025-01-01,A,1\n"},
                               {"header_rows": {"a.csv": {"line": n, "headers": abc}}})
    found["above-6"] = ({"a.csv": b"a,b,c\n" * 6 + b"Date,Test,Value\n2025-01-01,A,1\n"}, {})
    one("text-beside-an-unread-range", ranged, [d, "A", "Negative", "", "see note 2"])
    one("unsure-about-another-number-than-the-commas", ["Date", "Test", "Value", "Range"], [d, "A", "5", "1.250"],
        delimiter=";")
    one("thousands-where-the-comma-is-decimal", abc, [d, "A", "4,5"], [d, "B", "1,250,000"])
    # a split value in a row no longer than the names: told by what the other rows have there
    found["a-split-told-by-the-other-rows"] = ({"a.csv": b"Date,Test,Value,Lab,Note\n2025-01-01,A,5,Northfield,n\n"
                                                       b"2025-01-01,B,4,1,Northfield\n"}, {})
    one("only-a-header", abc)
    found["a-long-cell-split"] = ({"a.csv": f"Date,Test,Value,Unit\n{d},A,4.5,mg\n{d},B,{' ' * 90}4,1,mg\n".encode()}, {})
    found["not-read-before-the-rest"] = ({"a.csv": sheet(abc, [d, "", "1"], [d, "A", "1"]), "b.csv": b""}, {})

    # cells with spaces about them, and rows and columns of spaces alone
    one("spaces", [*abc, "Note"], [f" {d} ", " A ", " 1 ", "  "], ["  ", " ", "  ", " "])

    # more than one column for a field
    two = [*abc, "Unit", "Units"]
    one("a-second-unit", two, [d, "A", "1", "mg", "g"])
    one("two-more-units", [*two, "UOM"], [d, "A", "1", "mg", "g", "kg"])
    for n in (13, 14):
        one(f"{n}-more-units", [*abc, "Unit", *["Units"] * n], [d, "A", "1", "mg", *["g"] * n])
    one("an-empty-second-unit", two, [d, "A", "1", "mg", ""])
    one("a-second-unit-named-only-where-the-names-repeat", two, [d, "A", "1", "mg", ""], two)
    one("a-second-unit-and-one-chosen", two, [d, "A", "1", "mg", "g"], mapping={"unit": "Units"})
    mine = {"a.csv": {"date": "Date", "test": "Test", "value": "Value"}}
    one("chosen-for-the-file", [*two, "Low", "Einheit"], [d, "A", "1", "mg", "g", "0", "x"], mapping=mine)
    one("chosen-for-another-file", two, [d, "A", "1", "mg", "g"], mapping={"b.csv": mine["a.csv"]})
    every = {f: "" for f in csv_labs.FIELDS}
    one("every-field-chosen", [*abc, "Einheit"], [d, "A", "1", "x"], mapping={**every, "date": "Date"})
    one("chosen-over-the-known-names", [*abc, "Einheit", "Units", "Note"], [d, "A", "1", "mg", "g", "n"],
        mapping={"unit": "Einheit"})

    # other columns that aren't read, and columns without a name
    one("another-column", [*abc, "Einheit"], [d, "A", "1", "x"])
    one("a-column-without-a-name", [*abc, "\u202e", "Einheit"], [d, "A", "1", "x", "y"])
    one("one-column-without-a-name", [*abc, ""], [d, "A", "1", "x"])
    for n in (13, 14):
        one(f"{n}-other-columns", [*abc, *[f"Note {i}" for i in range(n)]], [d, "A", "1", *["x"] * n])

    # a result's status and whose it is: each name the importer knows
    for i, name in enumerate(sorted(csv_labs._STATUS | csv_labs._PATIENT)):
        one(f"column-{i}", ["Date", "Analyte", "Value", name], [d, "A", "1", "cancelled"], [d, "B", "1", "final"])
    one("a-name-column-beside-a-chosen-test", ["Date", "What", "Value", "Name"], [d, "A", "1", "Robin"],
        mapping={"test": "What"})
    one("a-name-column", ["Date", "Analyte", "Value", "Name"], [d, "A", "1", "Robin"])
    one("an-empty-status", [*abc, "Status"], [d, "A", "1", ""])
    one("a-status-read-as-the-panel", [*abc, "Status"], [d, "A", "1", "final"], mapping={"panel": "Status"})
    one("a-status-with-notes", [*abc, "Status (final)"], [d, "A", "1", "cancelled"])
    for n in (1, 2, 5, 6):
        one(f"{n}-cancelled", [*abc, "Status"], *[[d, f"T{i}", "1", "CANCELLED"] for i in range(n)],
            [d, "Z", "1", "Not cancelled"])
    one("marked-in-one-of-two", [*abc, "Status", "Lab status"], [d, "A", "1", "withdrawn", "final"])
    one("marked-at-the-200th-character", [*abc, "Status"], [d, "A", "1", "y" * 190 + " withdrawn"],
        [d, "B", "1", "y" * 191 + " withdrawn"])
    one("one-patient-written-two-ways", [*abc, "Patient"], [d, "A", "1", "Robin Example"],
        [d, "B", "1", "Example, Robin"], [d, "C", "1", ""])
    one("two-patients", [*abc, "Patient"], [d, "A", "1", "Robin"], [d, "B", "1", "Sam"])
    one("two-patient-columns", [*abc, "Patient", "MRN"], [d, "A", "1", "Robin", "1"], [d, "B", "1", "Sam", "2"])
    one("patients-alike-for-200-characters", [*abc, "Patient"], [d, "A", "1", "y" * 200 + "a"],
        [d, "B", "1", "y" * 200 + "b"])
    one("patients-unlike-at-the-200th", [*abc, "Patient"], [d, "A", "1", "y" * 199 + "a"],
        [d, "B", "1", "y" * 199 + "b"])
    one("13-patient-columns", [*abc, *["Patient"] * 13], [d, "A", "1", *["Robin"] * 13])

    # dates
    either = [["03/04/2025", "A", "1"], ["05/06/2025", "B", "1"]]
    one("dates-either-way", abc, *either)
    one("dates-chosen", abc, *either, dates={"a.csv": {"/": "day first"}})
    one("dates-preferred", abc, *either, prefer="day first")
    one("dates-mixed", abc, ["14/03/2025", "A", "1"], ["03/14/2025", "B", "1"], ["05/06/2025", "C", "1"])

    # a second table, lines inside a quote mark before and after it
    moved = ["Test", "Date", "Value", "Note"]
    note = "x\n2025-01-02,B,2,y"
    found["a-second-table-and-open-quotes"] = ({"a.csv": sheet([*abc, "Note"], [d, "A", "1", note], moved,
                                                               ["C", d, "3", note]) + b'"D,2025-01-01,4\n'}, {})
    one("a-second-table-whose-names-span-lines", [*abc, "Note"], [d, "A", "1", ""], [*moved[:3], "Note\n" + d + ",B,2"])

    # what a comma is
    one("a-decimal-comma-in-the-first-row-alone", abc, [d, "A", "4,5"], [d, "B", "1,250"])
    one("a-decimal-comma-shown-by-the-ranges", ["Date", "Test", "Value", "Range"], [d, "A", "1,250", "3,5 - 5"],
        delimiter=";")
    one("unsure", abc, [d, "A", "1,250"], delimiter=";")
    for i, value in enumerate(("1.250.000", "1,25,0", "1,2,3", "<1,250 x", "1,250,5", "12,500.5")):
        one(f"unread-number-{i}", abc, [d, "A", value], delimiter=";")
    # every sentence of a file at once, in two files: their order
    head = [*abc, "Unit", "Units", "Status", "Einheit"]
    everything = (b"Lab export;for;Robin\n" + sheet(
        head, ["14/03/2025", "A", "1,250", "mg", "g", "cancelled", "x"], ["03/14/2025", "B", "abc", "", "", "", ""],
        ["03.04.2025", "", "1", "", "", "", ""], ["03.04.2025", "D", "1", "", "", "", ""],
        ["05/06/2025", "E", "1", "", "", "", ""], [d, "F", "1.250.000,5,5", "", "", "", ""],
        ["Test", "Date", "Value", "", "", "", ""], [d, "G", "1", "", "", "", ""], delimiter=";") + b'"open\n')
    found["everything-at-once"] = ({"a.csv": everything, "b.csv": everything, "c.csv": b""},
                                   {"header_rows": {n: {"line": 1, "headers": head} for n in ("a.csv", "b.csv")}})
    # which rows and cells each rule about the columns looks at
    named = [*abc, "Lab", "Note"]
    one("a-split-before-a-second-table", named, [d, "B", "4", "1", "Northfield"],
        ["Test", "Date", "Value", "Lab", "Note"], ["C", d, "5", "Northfield", "n"])
    found["splits-about-repeated-names"] = ({"a.csv": b"Date,Test,Value,Note\n2025-01-01,A,4,1,\n"
                                                     b"Date,Test,Value,Note\n2025-01-01,B,5,2,\n"}, {})
    one("a-status-only-where-no-result-is", [*abc, "Status"], [d, "A", "4", ""], ["", "B", "4", "cancelled"])
    one("a-status-in-brackets", [*abc, "(Status)"], [d, "A", "4", "cancelled"])
    one("words-like-cancelled", [*abc, "Status"], [d, "A", "1", "uncancelled"], [d, "B", "1", "cancelledx"])
    one("cancelled-as-other-writers-spell-it", [*abc, "Status"], [d, "A", "1", "Canceled"],
        [d, "B", "1", "entered-in-error"])
    one("a-patient-beside-a-status", [*abc, "Status", "Patient"], [d, "A", "1", "final", "Robin"],
        [d, "B", "1", "final", "Sam"])
    one("an-empty-choice-for-the-file", [*abc, "Einheit"], [d, "A", "1", "x"], mapping={"a.csv": {}})
    two_rows = sheet(abc, [d, "A", "1"], ["When", "What", "How"], ["2025-01-02", "B", "2"])
    for name, line in (("the-second-row-of-names-matched", 2), ("another-row-of-names-than-matched", 0)):
        found[name] = ({"a.csv": two_rows}, {"mapping": {"date": "When", "test": "What", "value": "How"},
                                             "header_rows": {"a.csv": {"line": line, "headers": ["When", "What", "How"]}}})
    one("low-alone", [*abc, "Low"], [d, "A", "1", "2"])
    one("high-alone", [*abc, "High"], [d, "A", "3", "2"])

    # a time's offset, which importers.check holds to under a day
    for i, offset in enumerate(("+24:00", "-24:00", "+99:99", "+23:59", "+02:60", "+23:60")):
        for kind, value in (("number", "1"), ("text", "negative")):
            one(f"offset-{i}-{kind}", abc, [f"{d}T08:30{offset}", "A", value])
    return found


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
            "dates": None, "prefer": None, "saved": [], "reported": None, "edition": "server", **said}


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
        if call == "parse":   # as tools/recorder/importer.py asks it
            with common.reading_heard() as reading:
                out = csv_labs.parse(files, said["mapping"], said["header_rows"], said["dates"], said["prefer"])
            return {**out, "took": sorted(reading.read), "problem": bool(importers.check(out))}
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
        with common.as_reported(said["reported"] or ()):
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


def compare_recording(recording, work, least=LEAST_CASES):
    """compare.py's answer for every case of an importer's recording against the command's: (its exit code, its words).
    A recording of fewer than `least` cases fails."""
    with open(os.path.join(recording, "made.json"), encoding="ascii") as f:
        cases = len(json.load(f)["cases"])
    if cases < least:
        raise AssertionError(f"a recording of {cases} cases, and the importer's has at least {least}")
    return compare(*replay(recording, work))


def replay(recording, work):
    """Answers each case of an importer's recording with the command: (the folder to compare with, the folder of those
    answers, laid out alike). A case the command can't answer but for NOT_ASKED, or a recording without every call,
    fails."""
    with open(os.path.join(recording, "made.json"), encoding="ascii") as f:
        said = json.load(f)
    cases = sorted(said["cases"])
    if not said.get("done") or not cases:
        raise AssertionError("an unfinished or empty recording")
    folders, calls = [], set()
    for case in cases:
        with open(os.path.join(recording, case, "request.json"), encoding="ascii") as f:
            asked = json.load(f)
        calls.add(asked["call"])
        folder = os.path.join(work, "in", case)
        os.makedirs(folder)
        for rel in asked["files"]:   # linked, as some are large; one that isn't there stays missing
            source = os.path.join(recording + ".inputs", case, rel)
            if os.path.exists(source):
                path = os.path.join(folder, rel)
                os.makedirs(os.path.dirname(path), exist_ok=True)
                os.symlink(source, path)
        shutil.copyfile(os.path.join(recording, case, "request.json"), os.path.join(folder, "request.json"))
        folders.append(folder)
    if calls != set(CALLS):
        raise AssertionError(f"the recording has no case of {sorted(set(CALLS) - calls)}")
    out = os.path.join(work, "rust")
    unanswered = []
    for start in range(0, len(cases), 100):
        batch = folders[start:start + 100]
        r = run_command(batch)
        if r.returncode:   # one by one, to say which
            runs = [run_command([folder]) for folder in batch]
            answers = [x.stdout.decode("ascii") if x.returncode == 0 else None for x in runs]
        else:
            answers = split_answers(r.stdout.decode("ascii"))
        if len(answers) != len(batch):
            raise AssertionError(f"{len(batch)} cases and {len(answers)} answers")
        for case, answer in zip(cases[start:start + 100], answers):
            if answer is None:
                unanswered.append(case)
                continue
            os.makedirs(os.path.join(out, case))
            for layer in ("request", "case"):
                shutil.copyfile(os.path.join(recording, case, layer + ".json"), os.path.join(out, case, layer + ".json"))
            with open(os.path.join(out, case, "answer.json"), "w", encoding="ascii", newline="\n") as f:
                f.write(answer)
    expected = [case for case in NOT_ASKED if case in cases]
    if unanswered != expected:
        raise AssertionError(f"not answered: {unanswered[:10]}, expected: {expected}")
    if expected:   # compared without them
        reference = os.path.join(work, "reference")
        shutil.copytree(recording, reference)
        for case in expected:
            shutil.rmtree(os.path.join(reference, case))
            del said["cases"][case]
        with open(os.path.join(reference, "made.json"), "w", encoding="ascii") as f:
            f.write(canon.dumps(said))
        recording = reference
    shutil.copyfile(os.path.join(recording, "made.json"), os.path.join(out, "made.json"))
    print(f"import: {len(cases) - len(expected)} recorded cases answered, {len(expected)} not asked", flush=True)
    return recording, out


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

    def test_the_whole_read_answers_as_python_does(self):
        head = b"Date,Test,Value,Unit,Reference range,LOINC\n"
        files = {**uploads(), "reported": {"a.csv": head + b"2025-01-01,HGB,14,g/dL,13 - 17,\n"
                                                           b"2025-01-02,Hemoglobin,15,g/dL,,718-7\n"}}
        cases = {f"{name}-{edition}": (of, request(of, "parse", edition=edition))
                 for name, of in files.items() for edition in ("server", "phone")}
        cases["reported-as-written"] = (files["reported"], request(files["reported"], "parse", reported=["hgb"]))
        cases.update({name: (of, request(of, "parse", **choices)) for name, (of, choices) in whole_reads().items()})
        self.same(cases)

    def test_the_pages_pattern_matches_what_rust_says(self):
        """tests/test_importer_csv.py's test_the_review_shows_what_was_skipped, over the sentences Rust says:
        import-jobs.js opens the notes where one says something wasn't kept."""
        with open(os.path.join(ROOT, "www", "js", "import-jobs.js"), encoding="utf-8") as f:
            pattern = re.search(r"const SAYS_LEFT_OUT = /(.+)/i;", f.read()).group(1)
        files = {
            "n.csv": b"Date,Test,Value,Einheit\n2025-01-01,Potassium,4.4,mmol/L\n,A,1,\n2025-01-01,,1,\n",
            "l.csv": b"Exported,for,you\nDate,Test,Value\n2025-01-01,A,Negative\n2025-01-01,B,\n",
        }
        folder = os.path.join(self.work, "said")
        os.makedirs(folder)
        header = {"n.csv": {"line": 0, "headers": ["Date", "Test", "Value", "Einheit"]},
                  "l.csv": {"line": 1, "headers": ["Date", "Test", "Value"]}}
        write_case(folder, files, request(files, "parse", header_rows=header))
        r = run_command([folder])
        self.assertEqual(r.returncode, 0, r.stderr)
        said = [w for w in json.loads(r.stdout)["warnings"]]
        kept = [w for w in said if "kept as a text result" in w]
        left = [w for w in said if w not in kept]
        self.assertEqual((len(left), len(kept)), (5, 1), said)
        for warning in left:
            self.assertRegex(warning, re.compile(pattern, re.I))
        self.assertNotRegex(kept[0], re.compile(pattern, re.I))

    def test_every_recorded_case_answers_as_python_did(self):
        recording = os.environ.get("SANGUITY_IMPORTER_RECORDING")
        recorder = os.path.join(RECORDER, "importer.py")
        if not recording:
            if REQUIRED:   # the proof records itself there, and without the recorder there is none
                self.assertTrue(os.path.isfile(recorder), f"{recorder} isn't there, so nothing records the cases")
            else:
                why = "no importer recording, so its cases weren't compared: set SANGUITY_IMPORTER_RECORDING"
                print(f"import: {why}", flush=True)
                self.skipTest(why)   # weakened: the cases above are still compared
            recording = os.path.join(self.work, "recording")
            subprocess.run([sys.executable, "-I", "-B", recorder, "--code", ROOT, "--importer", "csv", "--out",
                            recording], check=True, timeout=600)
        code, said = compare_recording(os.path.abspath(recording), self.work)
        self.assertEqual(code, 0, said)

    def test_parity_without_the_recorder_fails(self):
        recorded = Comparison("test_every_recorded_case_answers_as_python_did")
        recorded.work = self.work
        with mock.patch.dict(os.environ), mock.patch.object(sys.modules[__name__], "REQUIRED", True), \
                mock.patch.object(sys.modules[__name__], "RECORDER", self.work):
            os.environ.pop("SANGUITY_IMPORTER_RECORDING", None)
            with self.assertRaisesRegex(AssertionError, "nothing records the cases"):
                recorded.test_every_recorded_case_answers_as_python_did()

    def test_rows_of_empty_cells_are_no_rows_against_the_limit(self):
        """A sheet saved with all its rows: two such files are over the limit of 2,000,000 rows if empty ones count."""
        rest = b",,\n" * 1_048_574
        files = {f"{n}.csv": b"Date,Test,Value\n2025-01-01," + n.encode() + b",1\n" + rest for n in "ab"}
        self.same({"empty-rows": (files, request(files, "parse"))})

    def made_up_recording(self):
        """A recording in the importer recorder's layout, of a case for each call over NO_SPREADSHEET."""
        root = os.path.join(self.work, "made-up")
        cases = {f"csv/{call}": call for call in CALLS}
        for case, call in cases.items():
            os.makedirs(os.path.join(root, case))
            write_case(os.path.join(root + ".inputs", case), NO_SPREADSHEET, {})
            said = request(NO_SPREADSHEET, call)
            paths = {rel: os.path.join(root + ".inputs", case, rel) for rel in NO_SPREADSHEET}
            for layer, content in (("request", said), ("case", {"files": list(NO_SPREADSHEET), "random": []}),
                                   ("answer", python_answer(paths, said))):
                with open(os.path.join(root, case, layer + ".json"), "w", encoding="ascii", newline="\n") as f:
                    f.write(canon.dumps(content))
        made.write(root, ROOT, {case: ["request", "answer"] for case in cases}, done=True)
        return root

    def replayed(self, change=None):
        """compare_recording of the made-up recording after change(its folder)"""
        work = tempfile.mkdtemp(dir=self.work)
        root = os.path.join(work, "recording")
        shutil.copytree(self.made_up_recording(), root)
        shutil.copytree(os.path.join(self.work, "made-up.inputs"), root + ".inputs")
        shutil.rmtree(os.path.join(self.work, "made-up"))
        shutil.rmtree(os.path.join(self.work, "made-up.inputs"))
        if change:
            change(root)
        return compare_recording(root, work, least=len(CALLS))

    def read_under_a_data_limit(self, name, files, kb=1_000_000, options=()):
        """The files read by the command in a process that may take no more than `kb` KB of data."""
        folder = os.path.join(self.work, name)
        os.makedirs(folder)
        write_case(folder, files, request(files, "parse"))

        def limited():
            resource.setrlimit(resource.RLIMIT_DATA, (kb * 1024,) * 2)

        r = subprocess.run([EXE, *options, folder], capture_output=True, preexec_fn=limited, timeout=600)
        self.assertEqual(r.returncode, 0, r.stderr[-300:])
        return r.stdout

    def assert_read(self, said):
        self.assertNotIn(b"~refused", said[:100])
        self.assertIn(b'"data": {', said[:100])

    def test_the_largest_files_the_server_reads_are_read(self):
        """What `tools/recorder/importer.py --largest` found 0.4.2 reading, by layout, and the same search's answer for
        a new test in each row, for results in words and for a new day in each row."""
        def day(i, first=1900):
            return (datetime.date(first, 1, 1) + datetime.timedelta(days=i)).isoformat()

        for name, head, row, rows in (
                ("narrow", b"Date,Test,Value\n", lambda i: importer.narrow_row(i).encode(), 262_000),
                ("wide", importer.LAYOUTS["wide"][0].encode(), lambda i: importer.wide_row(i).encode(), 113_538),
                ("tests", b"Date,Test,Value\n", lambda i: f"2024-01-01,t{i},{i}\n".encode(), 205_000),
                ("tests of neg", b"Date,Test,Value\n", lambda i: f"2024-01-01,t{i},neg\n".encode(), 222_000),
                ("words", b"Date,Test,Value\n", lambda i: f"{day(i % 45000)},a,n{i}\n".encode(), 293_000),
                ("neg", b"Date,Test,Value\n", lambda i: f"{day(i % 45000)},t{i % 7},neg\n".encode(), 294_100),
                ("days", b"Date,Test,Value\n", lambda i: f"{day(i, 1000)},a,{i}\n".encode(), 209_000),
                ("days of neg", b"Date,Test,Value\n", lambda i: f"{day(i, 1000)},a,neg\n".encode(), 216_800)):
            with self.subTest(name):
                files = {"a.csv": head + b"".join(row(i) for i in range(rows))}
                self.assert_read(self.read_under_a_data_limit(name, files))

    def test_a_big_file_is_read_and_written_in_half_of_0_4_2s_memory(self):
        """0.4.2's peaks for these were 783, 932 and 624 MB (tools/import_speed.py, 2026-12-31). The whole answer is
        never held: it is made a part at a time as it is written."""
        head = b"Date,Test,Value,Unit,Reference range,Flag\n"

        def labs_row(i):
            day = datetime.date(2015, 1, 1) + datetime.timedelta(days=(i // 20) % 3650)
            return f"{day.isoformat()},Analyte number {i % 40},{i % 1000}.{i % 7},mg/dL,10 - 20,\n".encode()

        for name, of, row, rows, kb in (
                ("200,000 rows", head, labs_row, 200_000, 400_000),
                ("narrow", b"Date,Test,Value\n", lambda i: importer.narrow_row(i).encode(), 262_000, 477_000),
                ("wide", importer.LAYOUTS["wide"][0].encode(), lambda i: importer.wide_row(i).encode(), 113_538,
                 319_000)):
            with self.subTest(name):
                files = {"a.csv": of + b"".join(row(i) for i in range(rows))}
                # --runs 0 holds the answer to what the app can load before it is written, as the server does
                self.assert_read(self.read_under_a_data_limit(name.split()[0], files, kb, ("--runs", "0")))

    def test_a_refused_files_long_row_of_names_doesnt_end_the_process(self):
        files = {"a.csv": b"Date,Test" + b",b" * 8_500_000 + b"\n2025-01-01,A\n",
                 "b.csv": b"Date,Test,Value\n2025-01-01,A,1\n"}
        said = self.read_under_a_data_limit("names", files)
        self.assert_read(said)
        self.assertIn(b"Not read: a.csv has no column for the result value.", said)

    def test_a_file_too_large_to_read_is_refused_in_words_and_never_ends_the_process(self):
        for name, row, rows in (("narrow", lambda i: importer.narrow_row(i).encode(), 700_000),
                                ("tests", lambda i: f"2024-01-01,t{i},{i}\n".encode(), 300_000),
                                ("same", lambda i: b"2025-01-01,A,1\n", 2_000_000)):
            with self.subTest(name):
                files = {"a.csv": b"Date,Test,Value\n" + b"".join(row(i) for i in range(rows))}
                said = self.read_under_a_data_limit(name, files)
                self.assertEqual(json.loads(said), {"~refused": ["ValueError", sandbox.REFUSED]})

    def test_a_recording_with_too_few_cases_or_a_wrong_one_fails(self):
        def answer(text, layer="answer"):
            def change(root):
                with open(os.path.join(root, "csv", "parse", layer + ".json"), "w", encoding="ascii") as f:
                    f.write(text)
            return change

        code, said = self.replayed()
        self.assertEqual(code, 0, said)
        with self.assertRaisesRegex(AssertionError, "at least 3000"):
            compare_recording(self.made_up_recording(), self.work)
        shutil.rmtree(os.path.join(self.work, "made-up"))
        shutil.rmtree(os.path.join(self.work, "made-up.inputs"))
        with self.assertRaises(OSError):   # a case made.json names and the folder lacks
            self.replayed(lambda root: shutil.rmtree(os.path.join(root, "csv", "parse")))
        code, said = self.replayed(answer("null\n"))
        self.assertEqual(code, 1, said)
        failed = '{"failed": {"answer": {"~refused": ["KeyError", "x"]}}, "files": [], "random": []}\n'
        code, said = self.replayed(answer(failed, "case"))
        self.assertEqual(code, 2, said)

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
        self.same({call: (NO_SPREADSHEET, request(NO_SPREADSHEET, call)) for call in CALLS})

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

    def test_a_measured_run_answers_the_same_and_says_what_each_read_took(self):
        """tools/import_speed.py's --runs: one read more than asked, each timed, then the answer of the last."""
        folder = self.case("measured", SPREADSHEETS, request(SPREADSHEETS, "parse"))
        plain = run_command([folder])
        for runs in (0, 3):
            r = run_command(["--runs", str(runs), folder])
            self.assertEqual((r.returncode, r.stdout), (0, plain.stdout), r.stderr)
            said = json.loads(r.stderr.splitlines()[-1])
            self.assertEqual(len(said["reads"]), runs + 1)
            self.assertGreater(min(said["reads"]), 0)
            self.assertGreater(said["peak_kb"], 500)
        other = self.case("detect", SPREADSHEETS, request(SPREADSHEETS, "detect"))
        for args in (["--runs", "Kalium", folder], ["--runs", "1"], ["--runs", "1", other], ["--runs", "1", folder, folder]):
            r = run_command(args)
            self.assertEqual((r.returncode, r.stdout), (2, b""), args)
            self.assertNotIn(b"Kalium", r.stderr)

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
