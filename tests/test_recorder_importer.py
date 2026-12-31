"""What the lab spreadsheet importer answers, recorded call by call (tools/recorder/importer.py): the same code gives the
same recording, one that lacks a case is never the same, every sentence the importer says has a case, and the largest
file it reads is found by halving. There is no Docker here: in_image.sh is run with test_recorder_image's stand-in."""
import ast, json, os, shutil, subprocess, sys, tempfile, unittest

import test_recorder_image as image
from test_recorder_record import ROOT, Temp, value

RECORDER = os.path.join(ROOT, "tools", "recorder")
IMPORTER = os.path.join(RECORDER, "importer.py")
CSV_LABS = os.path.join(ROOT, "server", "importers", "csv_labs.py")
MADE = None   # the folder of two whole recordings, a and b, and of one of the scores' cases alone, few

# runs every case in a process of its own, noting the lines of csv_labs.py that ran
_TRACED = """
import json, sys
sys.path.insert(0, sys.argv[1])
import importer
importer.setup(sys.argv[2])
from server.importers import csv_labs
ran = set()
def trace(frame, event, arg):
    if frame.f_code.co_filename != csv_labs.__file__:
        return None
    ran.add(frame.f_lineno)
    return trace
sys.settrace(trace)
importer.record(sys.argv[2], "csv", sys.argv[3], sys.argv[3] + ".inputs", importer.FIXTURES, "csv/[!bc]*")
sys.settrace(None)
print(json.dumps(sorted(ran)))
"""

# probe() with the server's child stood in for: each read ends as the next word given says
_PROBED = """
import json, sys
sys.path.insert(0, sys.argv[1])
import importer
importer.setup(sys.argv[2])
from server import sandbox
ends = {"refused": sandbox.Refused(), "crashed": sandbox.Crashed("made up"), "unknown": ValueError("There's no importer called 'csv'"),
        "read": {"problems": []}}
def run(*args, **kw):
    end = ends[reads.pop(0)]
    if isinstance(end, Exception):
        raise end
    return end
sandbox.run = run
found = []
for reads in json.loads(sys.argv[3]):
    found.append([importer.probe("upload.csv", {"memory_bytes": 1, "answer_bytes": 1, "seconds": 600})[0], reads])
print(json.dumps(found))
"""


def run(*args, script=IMPORTER):
    return subprocess.run([sys.executable, "-I", "-B", script, *args], capture_output=True, text=True, timeout=600)


def setUpModule():
    global MADE
    MADE = tempfile.mkdtemp(prefix="sanguity-rec-importer-")
    for side in "ab":
        # all but the two big ones, which are recorded once below (csv/big/: seconds and hundreds of MB each)
        done = run("--code", ROOT, "--importer", "csv", "--out", os.path.join(MADE, side), "--case", "csv/[!b]*")
        if done.returncode:
            raise AssertionError(done.stderr)
    done = run("--code", ROOT, "--importer", "csv", "--out", os.path.join(MADE, "few"), "--case", "csv/detect/score.*")
    if done.returncode:
        raise AssertionError(done.stderr)


def tearDownModule():
    shutil.rmtree(MADE, True)


def made(name, side="a"):
    return os.path.join(MADE, side, *name.split("/")) if name else os.path.join(MADE, side)


def answer(case):
    return value(made(case), ".", "answer")


def made_json(side="a"):
    return value(made("", side), ".", "made")


class Recording(Temp):
    def compare(self, b, a=None):
        return run(a or made("", "few"), b, script=os.path.join(RECORDER, "compare.py"))

    def copy(self):
        out = self.path("copy")
        shutil.copytree(made("", "few"), out)
        return out

    def test_the_same_code_twice_is_equal(self):
        done = self.compare(made("", "b"), made(""))
        self.assertEqual((done.returncode, done.stdout), (0, "same\n"), done.stderr)

    def test_a_case_missing_on_one_side_fails(self):
        out, case = self.copy(), "csv/detect/score.the_three"
        shutil.rmtree(os.path.join(out, case))
        for a, b in ((made("", "few"), out), (out, made("", "few"))):
            done = self.compare(b, a)
            self.assertEqual(done.returncode, 1, done.stdout + done.stderr)
            self.assertIn(case, done.stdout)

    def test_a_case_neither_side_holds_fails(self):
        a, b = self.copy(), self.path("other")
        shutil.rmtree(os.path.join(a, "csv/detect/score.the_three"))
        shutil.copytree(a, b)
        done = self.compare(b, a)
        self.assertEqual(done.returncode, 1, done.stdout + done.stderr)
        self.assertIn("csv/detect/score.the_three", done.stdout)

    def test_an_answer_that_is_missing_or_empty_or_another_fails(self):
        case = "csv/detect/score.the_three"
        for name, text, code in (("gone", None, 1), ("empty", "", 2), ("another", "0.6\n", 1)):
            out = self.path(name)
            shutil.copytree(made("", "few"), out)
            path = os.path.join(out, case, "answer.json")
            os.remove(path)
            if text is not None:
                with open(path, "w", encoding="ascii") as f:
                    f.write(text)
            done = self.compare(out)
            self.assertEqual(done.returncode, code, (name, done.stdout, done.stderr))
            self.assertIn(case, done.stdout + done.stderr, name)

    def test_what_a_recording_holds(self):
        value_ = made_json()
        self.assertIs(value_["done"], True)
        self.assertEqual(value_["corpus"], {"seed": 1383, "count": 1000})
        calls, editions = set(), set()
        for case, layers in value_["cases"].items():
            self.assertEqual(layers, ["request", "answer"], case)
            self.assertEqual(sorted(os.listdir(made(case))), ["answer.json", "case.json", "request.json"], case)
            request = value(made(case), ".", "request")
            self.assertEqual(sorted(request), sorted(["importer", "files", "call", "mapping", "header_rows", "dates",
                                                      "prefer", "saved", "reported", "edition"]), case)
            calls.add(request["call"])
            editions.add(request["edition"])
            for rel in request["files"]:
                there = os.path.isfile(os.path.join(made("") + ".inputs", case, rel))
                self.assertEqual(there, rel != "gone.csv", (case, rel))
        self.assertEqual(calls, {"detect", "reads", "sniff", "refusal", "parse", "match"})
        self.assertEqual(editions, {"server", "phone"})
        self.assertEqual(sum(c.startswith("csv/corpus/") for c in value_["cases"]), 2000)

    def test_mostly_empty_files_of_many_lines_are_read(self):
        """One result and then 1,040,000 rows of 12 empty cells, as a spreadsheet program leaves behind, or 2,100,000
        blank lines: made as the recording runs."""
        out = self.path("out")
        done = run("--code", ROOT, "--importer", "csv", "--out", out, "--case", "csv/big/*")
        self.assertEqual(done.returncode, 0, done.stderr)
        for name, lines, line in (("empty_rows", 1_040_000, b"," * 11 + b"\n"), ("blank_lines", 2_100_000, b"\n")):
            case = f"csv/big/{name}"
            said = value(os.path.join(out, case), ".", "answer")
            self.assertEqual(sum(e["k"] == "labitem" for e in said["data"]["events"]), 1, name)
            self.assertEqual((said["took"], said["warnings"]), (["l.csv"], []), name)
            with open(os.path.join(out + ".inputs", case, "l.csv"), "rb") as f:
                head, first, rest = f.read().split(b"\n", 2)
            self.assertEqual(len(head.split(b",")), 12, name)
            self.assertEqual(rest, line * lines, name)

    def test_only_the_cases_asked_for(self):
        out = self.path("out")
        done = run("--code", ROOT, "--importer", "csv", "--out", out, "--case", "csv/detect/score.*")
        self.assertEqual(done.returncode, 0, done.stderr)
        cases = value(out, ".", "made")["cases"]
        self.assertTrue(cases)
        self.assertTrue(all(c.startswith("csv/detect/score.") for c in cases), cases)
        for args in (("--out", out), ("--out", self.path("none"), "--case", "csv/nothing")):
            done = run("--code", ROOT, "--importer", "csv", *args)
            self.assertEqual(done.returncode, 2, args)
            self.assertIn("Not recording", done.stderr)


class Sentences(Temp):
    def test_every_refusal_sentence_has_a_case(self):
        """Every `raise` of csv_labs.py, every place a warning is said and every sentence of a refused upload is run."""
        done = subprocess.run([sys.executable, "-I", "-B", "-c", _TRACED, RECORDER, ROOT, self.path("out")],
                              capture_output=True, text=True, timeout=600)
        self.assertEqual(done.returncode, 0, done.stderr)
        ran = set(json.loads(done.stdout))
        with open(CSV_LABS, encoding="utf-8") as f:
            tree = ast.parse(f.read())

        def said(node):
            if isinstance(node, ast.Raise):
                return node.exc is not None
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and isinstance(node.func.value, ast.Name):
                return (node.func.value.id, node.func.attr) in {("warn", "add"), ("warn", "row"), ("warn", "kept"),
                                                                ("said", "append")}
            return False
        found = [n for n in ast.walk(tree) if said(n)]
        self.assertGreater(len(found), 30)
        self.assertEqual([n.lineno for n in found if not ran & set(range(n.lineno, n.end_lineno + 1))], [])

    def test_every_warning_in_the_singular_and_the_plural(self):
        words = [str(w) for case in made_json()["cases"] if case.startswith("csv/parse/said.")
                 for w in answer(case).get("warnings", [])]
        text = "\n".join(words)
        for part in ("1 value couldn't be read", "7 values couldn't", "1 range couldn't", "7 ranges couldn't",
                     "1 value isn't a number", "7 values aren't a number", "1 value may go on", " values may go on",
                     "Skipped 1 row ", "Skipped 7 rows ", "Left out 1 result ", "Left out 2 results ",
                     "with no test name", "with no date", "that couldn't be read", "with no value",
                     "repeating the column names", "no quote marks around it", "inside a quote mark",
                     "day-first and month-first", "more than one column could be",
                     "names the columns again", "above the column names", "wasn't read", "weren't read",
                     "marked cancelled", "more than one value", "Not read: "):
            self.assertIn(part, text)
        dates = "\n".join(str(w) for case in made_json()["cases"] if case.startswith("csv/parse/date.")
                          for w in answer(case).get("warnings", []))
        self.assertIn("could be read either way", dates)

    def test_the_encodings(self):
        def refused(case):
            return answer(case)["~refused"]
        for call in ("detect", "parse"):
            self.assertIn("illegal UTF-16 surrogate", refused(f"csv/{call}/encoding.half_a_surrogate")[1])
        self.assertEqual(answer("csv/sniff/encoding.half_a_surrogate"), None)
        self.assertIn("nothing Sanguity could read", answer("csv/refusal/encoding.half_a_surrogate"))
        self.assertIn("unexpected end of data", refused("csv/parse/encoding.utf16_ends_in_a_first_half")[1])
        self.assertIn("truncated data", refused("csv/parse/encoding.utf16_half_a_character")[1])
        for name in ("utf8", "utf8_one_mark", "utf8_two_marks", "utf16_little_end", "utf16_big_end",
                     "the_five_undefined_bytes", "windows_line_ends", "old_mac_line_ends"):
            self.assertEqual(len(answer(f"csv/parse/encoding.{name}")["data"]["labs"]), 1, name)
        undefined = json.dumps(answer("csv/parse/encoding.the_five_undefined_bytes"))
        self.assertIn("\\ufffd" * 5, undefined)
        cut = [c for c in made_json()["cases"] if "cut" in c and c.startswith("csv/detect/Detect.")]
        self.assertEqual(len(cut), 3, cut)
        for case in cut:
            request = value(made(case), ".", "request")
            self.assertGreater(answer(case), 0.5, case)
            with open(os.path.join(made("") + ".inputs", case, request["files"][0]), "rb") as f:
                head = f.read(16384)
            encoding = "utf-16" if head[:2] in (b"\xff\xfe", b"\xfe\xff") else "utf-8"
            self.assertRaises(UnicodeDecodeError, head.decode, encoding)

    def test_the_columns_are_quoted_on_the_phone(self):
        for case in ("csv/refusal/Refusal.the_columns_it_lacks_and_has-1", "csv/parse/raise.no_column_for_three"):
            said, phone = answer(case), answer(case + ".phone")
            said, phone = (x if isinstance(x, str) else x["~refused"][1] for x in (said, phone))
            self.assertIn("Columns found: ", said)
            self.assertNotIn("Columns found: “", said)
            self.assertIn("Columns found: “", phone)

    def test_a_remembered_layout_is_matched_by_the_same_row_alone(self):
        for name, matched in (("the_same_row", {"l.csv": 7}), ("the_later_of_two", {"l.csv": 2}),
                              ("the_signs_swapped", {}), ("a_name_cut_at_200", {}), ("not_to_be_matched", None)):
            self.assertEqual(answer(f"csv/match/layout.{name}"), matched, name)
        self.assertIn("11 different rows", answer("csv/match/layouts.11_none_kept")["~refused"][1])
        self.assertEqual(len(answer("csv/match/layouts.11_all_kept")), 11)

    def test_every_header_spelling_has_a_case(self):
        sys.path.insert(0, ROOT)
        from server.importers import csv_labs
        offered = set()
        for case in made_json()["cases"]:
            if case.startswith("csv/sniff/spelling."):
                field = case.split(".")[1]
                for one in answer(case)["l.csv"]["guess"].items():
                    header = answer(case)["l.csv"]["headers"][int(one[0])]
                    if one[1] == {"field": field, "guessed": False}:
                        offered.add((field, header))
        self.assertEqual(offered, {(f, s_) for f, names in csv_labs.FIELDS.items() for s_ in names})

    def test_names_kept_as_reported(self):
        def names(case):
            return sorted(s_["name"] for s_ in answer(f"csv/parse/reported.{case}")["data"]["labs"])
        listed = names("hgb_not_remembered")
        self.assertNotIn("HGB", listed)
        for case in ("hgb", "another_case"):
            self.assertIn("HGB", names(case), case)
        self.assertEqual(names("no_known_name"), listed)
        self.assertNotEqual(answer("csv/parse/reported.its_units_too"), answer("csv/parse/reported.its_units_not_remembered"))

    def test_the_made_up_files(self):
        texts = []
        for n in range(1000):
            path = os.path.join(made("") + ".inputs", "csv", "corpus", f"{n:04d}-parse", "l.csv")
            with open(path, "rb") as f:
                texts.append(f.read())
            with open(os.path.join(made("", "b") + path[len(made("")):]), "rb") as f:
                self.assertEqual(f.read(), texts[-1], n)
        all_ = b"".join(texts)
        for part in (b"mg/dL", b"3.5 - 5.1", b"Critical High", b'"4,1"', b'"18,1 g/dL H"', b"sep=", b"T08:30:00Z",
                     b"+01:00", b" March ", b"-Feb-", b"8:15 PM", b"31/31/2025"):
            self.assertIn(part, all_)
        said = "\n".join(json.dumps(answer(f"csv/corpus/{n:04d}-parse").get("warnings", [])) for n in range(1000))
        for part in ("names the columns again", "either way", "mixes day-first", "repeating the column names",
                     "no quote marks", "range", "isn't a number", "appeared twice"):
            self.assertIn(part, said)


def series(case):
    """{series name: (key, [(value, low, high, flag), ...])} of a parse case."""
    return {s_["name"]: (s_["key"], [tuple(p_[1:5]) for p_ in s_["pts"]]) for s_ in answer(case)["data"]["labs"]}


def said(case):
    return "\n".join(str(w) for w in answer(case)["warnings"])


class Rules(unittest.TestCase):
    """Answers of 0.4.2 that a reader written differently would most easily give another way."""

    def test_names_and_keys(self):
        self.assertEqual({n: k for n, (k, _) in series("csv/parse/reported.names_over_codes").items()},
                         {"HGB": "loinc:718-7", "Creatinine": "loinc:2161-8"})
        self.assertEqual(series("csv/parse/reported.no_code")["Hemoglobin"][0], "csv:hemoglobin|")
        for name, key in (("D-Dimer", "loinc:48065-7"), ("NRBC", "loinc:58413-6")):
            self.assertEqual(series("csv/parse/shape.the_commoner_code_second")[name][0], key)
        found = series("csv/parse/shape.a_panel_of_two_specimens")
        self.assertEqual(found["Amylase"][0], "loinc:1798-8")
        self.assertEqual(found["CKD-EPI eGFR"][0], "loinc:98979-8")
        self.assertEqual(len(found["Glucose (urine)"][1]), 2)
        self.assertIn("Hemoglobin (stool)", found)

    def test_numbers(self):
        self.assertEqual(list(series("csv/parse/split.a_unit_as_other_rows_have_it")), ["B"])
        self.assertIn("('4,1')", said("csv/parse/split.a_unit_as_other_rows_have_it"))
        self.assertIn("('2,500')", said("csv/parse/commas.a_grouping_in_two_and_three"))
        self.assertEqual(series("csv/parse/after.one_unit_for_one_test")["MCHC"][1][0][0], 33)

    def test_ranges_and_flags(self):
        found = {n: p_[0][1:] for n, (_, p_) in series("csv/parse/range.words").items()}
        self.assertEqual(found["NRBC"], (0, 0, "H"))
        self.assertEqual([found[n] for n in "EFGHIJKL"],
                         [(1, 4, "H"), (1, 4, "H"), (60, None, "L"), (None, 5, "H"), (5, None, "L"), (None, 5, "H"),
                          (None, 4, "H"), (10, 40, "H")])
        self.assertEqual(series("csv/parse/range.thousands_unread")["F"][1], [(10, None, 10, "")])

    def test_dates(self):
        def times(case):
            return {s_["name"]: s_["pts"][0][0] for s_ in answer(case)["data"]["labs"]}
        self.assertEqual(times("csv/parse/date.a_twelve_hour_clock_day_first"), {"Probe 0": "2025-03-14T13:05:00"})
        more = times("csv/parse/date.more_forms")
        self.assertEqual([more[f"Probe {i}"] for i in (10, 11, 12)],
                         ["2025-03-14T12:00:00"] * 2 + ["2025-03-14T12:00:00+00:00"])
        self.assertIn('"2025-03-14 12:00"', json.dumps(answer("csv/parse/date.more_forms")))

    def test_warnings_and_text(self):
        self.assertNotIn("comma", said("csv/parse/split.digits_of_their_own"))
        self.assertEqual(sorted(series("csv/parse/split.digits_of_their_own")), ["B", "K"])
        self.assertIn("('" + "q" * 80 + "')", said("csv/parse/said.a_quoted_cell_of_80"))
        five = said("csv/parse/said.five_rows_marked_cancelled")
        self.assertIn("5 rows are marked cancelled", five)
        self.assertNotIn("more", five)
        self.assertIn('"' + "p" * 160 + '"', json.dumps(answer("csv/parse/shape.a_subtitle_past_160")))
        self.assertEqual(list(series("csv/parse/delimiter.sep_in_capitals")), ["A"])
        self.assertEqual(sorted(series("csv/parse/mapping.the_name_in_its_own_case")), ["A"])

    def test_a_comma_left_without_quote_marks_that_nothing_is_said_of(self):
        for case, unit in (("a_no_break_space_before_the_number", "1"), ("a_flag_in_brackets_after_it", "1 (H)"),
                           ("a_letter_after_it", "")):
            found = answer(f"csv/parse/split.{case}")
            self.assertEqual([(s_["unit"], s_["pts"][0][1]) for s_ in found["data"]["labs"]], [(unit, 4)], case)
            self.assertEqual(found["warnings"], [], case)


class Largest(Temp):
    def largest(self, *limits):
        out = self.path("out")
        done = run("--code", ROOT, "--importer", "csv", "--out", out, "--largest", *limits)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(os.listdir(out), ["made.json"])
        self.assertFalse(os.path.exists(out + ".inputs"))
        return value(out, ".", "made")["largest"]

    def check(self, found, why):
        self.assertEqual(sorted(found), ["limits", "narrow", "wide"])
        for layout in ("narrow", "wide"):
            one = found[layout]
            self.assertIn(one["stopped_by"], why, one)
            self.assertGreater(one["rows"], 0, one)
            self.assertGreater(one["bytes"], one["rows"] * 10, one)
            self.assertGreater(one["answer_bytes"], 0, one)
            self.assertTrue(0 < one["refused_rows"] - one["rows"] <= max(1, one["rows"] // 200), one)
        self.assertGreater(found["narrow"]["rows"], found["wide"]["rows"])

    def test_the_largest_file_is_found_by_halving(self):
        found = self.largest("--answer-mb", "1")
        self.check(found, ("answer",))
        self.assertEqual(found["limits"], {"memory_bytes": 1536 * 1024 ** 2, "seconds": 600, "answer_bytes": 1024 ** 2,
                                           "file_bytes": 50 * 1024 ** 2})
        for layout in ("narrow", "wide"):
            self.assertLessEqual(found[layout]["answer_bytes"], 1024 ** 2)

    def test_the_limit_that_stopped_it_is_named(self):
        # (a library short of memory raises its own error; with more memory it doesn't, so it's the memory's)
        self.check(self.largest("--memory-mb", "200"), ("memory",))

    def test_nothing_read_fails_it(self):
        out = self.path("out")
        done = run("--code", ROOT, "--importer", "csv", "--out", out, "--largest", "--answer-mb", "1", "--memory-mb", "20")
        self.assertEqual(done.returncode, 1, done.stderr)
        found = value(out, ".", "made")["largest"]
        self.assertEqual((found["narrow"]["rows"], found["wide"]["rows"]), (0, 0))

    def test_a_little_too_little_memory_is_the_memorys_too(self):
        """Somewhere here the server can't load the importer and says there is none, which more memory shows to be wrong."""
        for mb in range(20, 44, 4):
            with self.subTest(mb):
                out = self.path(f"out{mb}")
                done = run("--code", ROOT, "--importer", "csv", "--out", out, "--largest", "--answer-mb", "1",
                           "--memory-mb", str(mb))
                self.assertTrue(os.path.exists(os.path.join(out, "made.json")), done.stderr)
                found = value(out, ".", "made")["largest"]
                self.assertEqual({found[x]["stopped_by"] for x in ("narrow", "wide")}, {"memory"}, found)

    def test_however_the_second_read_fails_it_was_the_memory(self):
        """A read refused, and the next, with the same memory, refused too or failing as one short of memory can."""
        cases = {("refused", "refused"): "memory", ("refused", "unknown"): "memory", ("refused", "crashed"): "memory",
                 ("refused", "read"): "answer", ("unknown", "read"): "memory", ("crashed", "crashed"): "crash"}
        done = subprocess.run([sys.executable, "-I", "-B", "-c", _PROBED, RECORDER, ROOT, json.dumps(list(cases))],
                              capture_output=True, text=True, timeout=600)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(json.loads(done.stdout), [[stopped, []] for stopped in cases.values()])

    def test_a_fault_fails_it_and_what_was_found_before_is_kept(self):
        """A copy of the code that faults on the wide layout: by an error the child raises, and by one it says."""
        for kind, raises in (("crash", "TypeError"), ("words", "ValueError")):
            code = self.path(kind)
            shutil.copytree(os.path.join(ROOT, "server"), os.path.join(code, "server"),
                            ignore=shutil.ignore_patterns("__pycache__"))
            shutil.copy(os.path.join(ROOT, "lab-aliases.json"), code)
            path = os.path.join(code, "server", "importers", "csv_labs.py")
            with open(path, encoding="utf-8") as f:
                text = f.read()
            with open(path, "w", encoding="utf-8") as f:
                f.write(text.replace("    lines = text.split(\"\\n\")\n    if header_row",
                                     f"    if \"Note 0\" in text[:200]:\n        raise {raises}(\"made up\")\n"
                                     "    lines = text.split(\"\\n\")\n    if header_row"))
            out = self.path(kind + "-out")
            done = run("--code", code, "--importer", "csv", "--out", out, "--largest", "--answer-mb", "1")
            self.assertEqual(done.returncode, 1, done.stderr)
            found = value(out, ".", "made")["largest"]
            self.assertGreater(found["narrow"]["rows"], 0, kind)
            if kind == "crash":
                self.assertEqual((found["wide"]["rows"], found["wide"]["stopped_by"]), (0, "crash"))


class InTheImage(Temp):
    run_script = image.Image.run_script

    def test_the_command(self):
        done, calls = self.run_script(image.IMAGE, self.path("out"), "--importer", "csv", "--largest")
        self.assertEqual(done.returncode, 7)
        self.assertEqual(calls, [[
            "run", "--rm", "--network", "none", "--read-only", "--tmpfs", "/tmp", "--user", f"{os.getuid()}:{os.getgid()}",
            "--entrypoint", "python3", "-v", f"{ROOT}:/repo:ro", "-v", f"{os.path.realpath(self.path('out'))}:/out",
            "-v", f"{os.path.realpath(self.path('out.inputs'))}:/out.inputs", image.IMAGE, "-I", "-B",
            "/repo/tools/recorder/importer.py", "--importer", "csv", "--largest",
            "--code", "/app", "--fixtures", "/repo/tests/fixtures", "--out", "/out"]])

    def test_it_records(self):
        out = self.path("out")
        done, _ = self.run_script(image.IMAGE, out, "--importer", "csv", "--case", "csv/parse/header.the_template",
                                  carry_out=True)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertTrue(value(out, ".", "made")["done"])
        self.assertTrue(os.path.isfile(os.path.join(out + ".inputs", "csv/parse/header.the_template/template.csv")))


def largest_workflow():
    with open(os.path.join(ROOT, ".github", "workflows", "recorder-largest.yml"), encoding="utf-8") as f:
        wf = image.yaml.safe_load(f)
    wf["on"] = wf.pop(True, wf.get("on"))
    return wf


class Workflow(unittest.TestCase):
    def runs(self, job):
        return "\n".join(str(st.get("run", "")) for st in job["steps"])

    def kept(self, job):
        return [st for st in job["steps"] if str(st.get("uses", "")).startswith("actions/upload-artifact@")]

    def test_the_image_records_it_twice_and_a_checkout_once(self):
        jobs = image.workflow()["jobs"]
        self.assertEqual(jobs["importer"]["env"]["IMAGE"], jobs["image"]["env"]["IMAGE"])
        self.assertNotRegex(self.runs(jobs["importer"]), r"docker (run|create)")
        runs = self.runs(jobs["importer"])
        for name in ("importer-image-1", "importer-image-2"):
            self.assertIn(f'in_image.sh "$IMAGE" "$RECORDINGS/{name}" --importer csv\n', runs + "\n")
        self.assertIn('--out "$RECORDINGS/importer-checkout"', runs)
        self.assertIn("refs/tags/v0.4.2", runs)
        self.assertEqual([st["with"]["path"] for st in self.kept(jobs["importer"])], ["${{ env.RECORDINGS }}"])

    def test_the_largest_file_is_looked_for_by_hand_or_when_what_runs_the_search_changes(self):
        wf = largest_workflow()
        self.assertEqual(sorted(wf["on"]), ["pull_request", "push", "workflow_dispatch"])
        for event in ("push", "pull_request"):
            self.assertEqual(wf["on"][event], {"branches": ["rust"], "paths": [
                "tools/recorder/importer.py", "tools/recorder/in_image.sh", ".github/workflows/recorder-largest.yml"]})
        self.assertEqual(wf["permissions"], {"contents": "read"})
        self.assertNotIn("secrets.", json.dumps(wf))
        (job,) = wf["jobs"].values()
        self.assertEqual(job["timeout-minutes"], 30)
        self.assertEqual(job["env"]["IMAGE"], image.workflow()["jobs"]["image"]["env"]["IMAGE"])
        self.assertIn('in_image.sh "$IMAGE" "$RECORDINGS/largest" --importer csv --largest', self.runs(job))
        self.assertNotRegex(self.runs(job), r"docker (run|create)|\|\|")
        (kept,) = self.kept(job)
        self.assertEqual((kept["with"]["path"], kept["if"]), ("${{ env.RECORDINGS }}", "${{ !cancelled() }}"))

    def test_any_difference_between_the_three_fails_it(self):
        step = next(st["run"] for st in image.workflow()["jobs"]["importer"]["steps"]
                    if "compare.py" in str(st.get("run", "")))
        pairs = (("importer-image-1", "importer-image-2"), ("importer-image-1", "importer-checkout"),
                 ("importer-image-2", "importer-checkout"))
        for differ in (None, *pairs):
            with tempfile.TemporaryDirectory() as tmp:
                os.makedirs(os.path.join(tmp, "tools", "recorder"))
                os.makedirs(os.path.join(tmp, "out"))
                os.makedirs(os.path.join(tmp, "bin"))
                os.symlink(sys.executable, os.path.join(tmp, "bin", "python"))
                with open(os.path.join(tmp, "tools", "recorder", "compare.py"), "w", encoding="utf-8") as f:
                    f.write("import os, sys\nfolders = tuple(map(os.path.basename, sys.argv[1:]))\n"
                            f"print('compared', *folders)\nsys.exit(folders == {differ!r})\n")
                done = subprocess.run(["bash", "-e", "-c", step], cwd=tmp, capture_output=True, text=True, timeout=60,
                                      env=dict(os.environ, RECORDINGS=os.path.join(tmp, "out"),
                                               PATH=os.path.join(tmp, "bin") + os.pathsep + os.environ["PATH"]))
                said = [tuple(line.split()[1:]) for line in done.stdout.splitlines() if line.startswith("compared ")]
                self.assertEqual(said, list(pairs), done.stderr)
                self.assertEqual(done.returncode != 0, differ is not None, differ)


if __name__ == "__main__":
    unittest.main()
