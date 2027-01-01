"""The calls the importers and their helpers are asked, recorded (tools/recorder/calls.py): what the tests ask them and
what is made from their fixtures, each with 0.4.2's answer, kept in tests/fixtures/calls/. Answered again, each gives
the same answer.

  python3 tests/test_recorder_calls.py
"""
import base64, getpass, glob, gzip, hashlib, io, json, lzma, os, re, shutil, socket, subprocess, sys, tempfile, unittest
import zipfile, zlib

from test_recorder_record import ROOT, Temp

RECORDER = os.path.join(ROOT, "tools", "recorder")
CALLS = os.path.join(RECORDER, "calls.py")
PACKS = os.path.join(ROOT, "tests", "fixtures", "calls")
IMPORTERS = ("apple-health", "bcbs", "carespace", "ccda", "claims-csv", "epic-mychart", "fhir", "payments-csv",
             "payments-firefly", "payments-ofx", "payments-qif", "pdf-labs", "sanguity", "scan-labs", "uhc")
FUNCTIONS = ("read", "ecg", "ocr-lines", "photos")
KEPT = 256 * 1024

# a test file of calls: one upload twice, a large file, a large argument, byte arguments, what Python left compiled, a
# folder in a file's place, an argument that can't be written down, and an install's random key
_TESTS = """
import gzip, os, secrets, tempfile, unittest, zipfile
from server import ecg, importers, journal_photos, ocr_lines
from server.importers import ccda, common

TABLE = {"ccda": (ccda.detect,)}   # taken by itself, before anything notes it


class Calls(unittest.TestCase):
    def test_calls(self):
        folder = tempfile.mkdtemp()
        small, large = os.path.join(folder, "small.xml"), os.path.join(folder, "large.xml")
        compiled = os.path.join(folder, "__pycache__", "made.cpython-312.pyc")
        os.mkdir(os.path.dirname(compiled))
        for path, text in ((small, "<a/>"), (large, "<a>" + " " * 300_000 + "</a>"), (compiled, folder)):
            with open(path, "w") as f:
                f.write(text)
        for _ in range(2):
            ccda.detect({"small.xml": small})
        ccda.detect({"large.xml": large})
        ccda.detect({"beside.xml": small, "__pycache__/made.cpython-312.pyc": compiled, "made.pyc": small})
        ccda.detect({"folder.xml": folder})
        with common.as_reported(["Made Up"]), common.columns_quoted():
            TABLE["ccda"][0]({"held.xml": small})
        with common.as_reported(["Around"]):
            importers.read(lambda found: None, None, {"read.xml": small}, False, reported={"ccda": ["Inside"]},
                           account_key=secrets.token_hex(32))
        ocr_lines.words("x" * 300_000)
        ocr_lines.png(b"P5 1 1 255\\n\\x00")
        with self.assertRaises(journal_photos.PhotoError):
            journal_photos.strip(b"\\xff\\xd8\\xff\\xd9")
        ecg.from_hae({"ecg": [], "other": object()})
        ccda.detect({"gone.xml": os.path.join(folder, "gone.xml")})
        with self.assertRaises(OSError):
            ecg.unpack(b"no")
        stamped = os.path.join(folder, "stamped.zip")   # what carries the time it was made at
        with zipfile.ZipFile(stamped, "w") as z:
            z.writestr("a.xml", "<a/>")
        ccda.detect({"stamped.zip": stamped})
        with self.assertRaises(ValueError):
            ecg.unpack(gzip.compress(b"made up"))
        listed = os.path.join(folder, "listed")
        os.mkdir(listed)
        for name in "qhbzmae":
            with open(os.path.join(listed, name), "w") as f:
                f.write(name)
        ccda.detect({name: os.path.join(listed, name) for name in os.listdir(listed)})
        with os.scandir(listed) as found:
            ccda.detect({e.name: e.path for e in found})
"""

_FAILING = """
import unittest
from server.importers import ccda


class Calls(unittest.TestCase):
    def test_fails(self):
        ccda.detect({})
        self.fail("made up")
"""


def run(*args):
    return subprocess.run([sys.executable, "-B", CALLS, *args], capture_output=True, text=True, timeout=1500)


def lines(folder, name):
    """The records of one pack, whose parts are <name>.<n>.jsonl.xz."""
    found = []
    for path in sorted(glob.glob(os.path.join(folder, name + ".*.jsonl.xz"))):
        with lzma.open(path, "rt", encoding="ascii") as f:
            found += [json.loads(line) for line in f]
    return found


def capture(folder, text=_TESTS):
    """A capture of one made-up test file into folder/packs: the finished process."""
    os.makedirs(folder, exist_ok=True)
    test = os.path.join(folder, "test_made_up.py")
    with open(test, "w", encoding="ascii") as f:
        f.write(text)
    return run("capture", "--code", ROOT, "--packs", os.path.join(folder, "packs"), "--tests", test)


def setUpModule():
    global MADE, HEARD
    MADE = tempfile.mkdtemp(prefix="sanguity-rec-test-")
    HEARD = [capture(os.path.join(MADE, side)) for side in "ab"]


def tearDownModule():
    shutil.rmtree(MADE, True)


def made(side="a"):
    return os.path.join(MADE, side, "packs")


def records(folder):
    return {os.path.basename(p): lzma.open(p, "rt", encoding="ascii").read()
            for p in glob.glob(os.path.join(folder, "*.xz"))}


def opened(raw, depth=0):
    """raw, and what is packed inside it: a zip's members, gzip and zlib streams (a PDF's, a PNG's), each to 8 MB."""
    yield raw
    if depth == 2:
        return
    if raw[:2] == b"PK":
        try:
            with zipfile.ZipFile(io.BytesIO(raw)) as z:
                for item in z.infolist()[:2000]:
                    yield item.filename.encode("utf-8", "replace")
                    try:
                        with z.open(item) as f:
                            inner = f.read(1 << 23)
                    except Exception:   # weakened: a member damaged on purpose has nothing to open
                        continue
                    yield from opened(inner, depth + 1)
        except zipfile.BadZipFile:
            return
    for found in re.finditer(rb"\x1f\x8b\x08|\x78[\x01\x5e\x9c\xda]", raw):
        window = 31 if raw[found.start()] == 0x1f else 15
        try:
            inner = zlib.decompressobj(window).decompress(raw[found.start():], 1 << 23)
        except zlib.error:
            continue
        if inner:
            yield from opened(inner, depth + 1)


def real_paths(folder):
    """{where: what} of this machine's paths and names anywhere in the packs of folder."""
    needles = [ROOT.encode(), b"/home/", b"/work/", b"/tmp/", getpass.getuser().encode(),
               socket.gethostname().encode()]
    found = {}
    for name, text in records(folder).items():
        for line in text.splitlines():
            record = json.loads(line)
            if "blob" in record:
                raw = record["text"].encode() if "text" in record else base64.b64decode(record["base64"])
                where, pieces = f"{name} blob {record['blob'][:12]}", opened(raw)
            else:
                where, pieces = f"{name} {record.get('case')}", [line.encode()]
            hits = {n.decode() for piece in pieces for n in needles if n in piece}
            if hits:
                found[where] = sorted(hits)
    return found


def specs(folder):
    """Every file of every case of every pack, as the pack writes it."""
    for name in IMPORTERS + FUNCTIONS:
        for case in lines(folder, name):
            yield from case["files"].values()


class Recorded(Temp):
    def test_calls_are_the_same_twice(self):
        done = run("--code", ROOT, "--out", self.path("again"))
        self.assertEqual((done.returncode, done.stdout.splitlines()[-1:]), (0, ["same"]),
                         done.stdout[-4000:] + done.stderr[-4000:])

    def test_every_importer_has_calls(self):
        for name in IMPORTERS:
            with self.subTest(name):
                cases = lines(PACKS, name)
                self.assertTrue({"tests", "made"} <= {c["from"] for c in cases} or name == "scan-labs")
                self.assertTrue(any("~refused" in c.get("answer", "") for c in cases), "no refusal")
        for name in FUNCTIONS:
            with self.subTest(name):
                self.assertTrue(lines(PACKS, name))
        csv = os.path.join(ROOT, "tests", "fixtures", "recorded", "importer-csv", "csv", "parse")
        self.assertTrue(os.listdir(csv))

    def test_no_call_holds_a_real_path(self):
        self.assertEqual(real_paths(PACKS), {})
        self.assertEqual(real_paths(os.path.join(ROOT, "tests", "fixtures", "pages")), {})

    def heard(self, pack, side="a"):
        return [c for c in lines(made(side), pack) if c["from"] == "tests" and "+" not in c["case"]]

    def test_large_inputs_are_named_not_kept(self):
        self.assertEqual(HEARD[0].returncode, 0, HEARD[0].stdout[-4000:] + HEARD[0].stderr[-4000:])
        tests = self.heard("ccda")
        files = {name: spec for c in tests for name, spec in c["files"].items()}
        self.assertEqual(sorted(files["large.xml"]), ["sha256", "size"])
        self.assertEqual(files["large.xml"]["size"], 300_007)
        blobs = lines(made(), "blobs")
        self.assertTrue(all(len(b.get("text", b.get("base64", ""))) <= KEPT for b in blobs))
        self.assertNotIn("answer", next(c for c in tests if "large.xml" in c["files"]))
        words, = [c for c in self.heard("ocr-lines") if c["request"]["call"] == "words"]
        self.assertEqual(words["request"]["args"]["tsv"],
                         {"~large": {"size": 300_000, "sha256": hashlib.sha256(b"x" * 300_000).hexdigest()}})
        self.assertNotIn("answer", words)

    def test_a_call_is_written_once_and_as_it_was_made(self):
        tests = self.heard("ccda")
        names = sorted(",".join(c["files"]) for c in tests)
        self.assertEqual(names, ["a,b,e,h,m,q,z", "beside.xml", "gone.xml", "held.xml", "large.xml", "small.xml",
                                 "stamped.zip"],
                         "once each, and a score asked by a read not at all")
        held = next(c["request"] for c in tests if "held.xml" in c["files"])
        self.assertEqual((held["edition"], held["reported"]), ("phone", ["made up"]))
        gone = next(c for c in tests if "gone.xml" in c["files"])
        self.assertEqual(gone["files"]["gone.xml"], None)

    def test_a_reads_own_names_are_kept_apart_from_those_around_it(self):
        read = next(c for c in self.heard("read") if c["request"]["edition"] == "server")
        self.assertEqual((read["request"]["reported"], read["request"]["args"]["reported"]),
                         (["around"], {"ccda": ["Inside"]}))
        kept = [c["request"]["args"].get("reported") for c in lines(PACKS, "read")]
        self.assertIn({"scan-labs": ["GLUCOSE"]}, kept)

    def test_what_is_dropped_is_counted_and_said(self):
        dropped = {(d["dropped"], d["reason"]): d["count"] for d in lines(made(), "manifest") if "dropped" in d}
        self.assertEqual(dropped, {("ccda.detect", "a compiled file"): 2, ("ccda.detect", "a file that can't be read"): 1,
                                   ("ecg.from_hae", "a object"): 1})
        for name, reason in dropped:
            self.assertIn(f"{name}: {reason}", HEARD[0].stdout)

    def test_a_failing_test_fails_the_capture(self):
        done = capture(self.path("failing"), _FAILING)
        self.assertNotEqual(done.returncode, 0, done.stdout[-2000:])
        self.assertFalse(os.path.exists(self.path("failing", "packs")))

    def test_a_noted_function_without_a_case_is_named(self):
        calls = self.calls()
        kept = {name: lines(PACKS, name) for name in IMPORTERS + FUNCTIONS}
        self.assertEqual(calls.uncovered(kept), [])
        kept["ecg"] = [c for c in kept["ecg"] if c["request"]["call"] != "from_hae"]
        kept["uhc"] = []
        self.assertEqual(calls.uncovered(kept), ["uhc.detect", "uhc.parse", "ecg.from_hae"])

    def test_two_captures_are_equal(self):
        self.assertEqual(records(made("a")), records(made("b")))
        blobs = {b["blob"]: base64.b64decode(b["base64"]) for b in lines(made(), "blobs") if "base64" in b}
        packed, = [raw for raw in blobs.values() if raw[:2] == b"\x1f\x8b"]
        self.assertEqual(int.from_bytes(packed[4:8], "little"), 1798804800)
        zipped, = [raw for raw in blobs.values() if raw[:2] == b"PK"]
        with zipfile.ZipFile(io.BytesIO(zipped)) as z:
            self.assertEqual(z.infolist()[0].date_time[:3], (2027, 1, 1))

    def test_only_tracked_files_are_run(self):
        calls = self.calls()
        tree, copy = self.path("tree"), self.path("copy")
        os.makedirs(os.path.join(tree, "tests", "__pycache__"))
        for name in ("tests/a.py", "tests/__pycache__/a.cpython-312.pyc", "left.txt"):
            with open(os.path.join(tree, name), "w") as f:
                f.write("x")
        subprocess.run(["git", "init", "-q", tree], check=True)
        subprocess.run(["git", "-C", tree, "add", "tests/a.py"], check=True)
        calls.copy_tracked(tree, copy)
        self.assertEqual([os.path.relpath(os.path.join(at, n), copy) for at, _, names in os.walk(copy) for n in names],
                         ["tests/a.py"])

    def test_a_case_removed_added_or_emptied_and_a_changed_blob_are_seen(self):
        cases = lines(made(), "ccda")
        answered = next(c for c in cases if "answer" in c)
        changes = {"as it is": cases, "removed": [c for c in cases if c is not answered],
                   "added": cases + [{**answered, "case": "ccda/tests/more"}], "twice": cases + [answered],
                   "renamed": [{**c, "case": "ccda/tests/other"} if c is answered else c for c in cases],
                   "emptied": [{k: v for k, v in c.items() if k != "answer"} if c is answered else c for c in cases]}
        calls = self.calls()
        for what, changed in [*changes.items(), ("a blob", None)]:
            with self.subTest(what):
                packs = self.path(what.replace(" ", "-"))
                shutil.copytree(made(), packs)
                if changed is None:
                    blobs = lines(packs, "blobs")
                    blobs[0] = {"blob": blobs[0]["blob"], "text": "other"}
                    calls.write_pack(packs, "blobs", blobs)
                else:
                    calls.write_pack(packs, "ccda", changed)
                done = run("--code", ROOT, "--packs", packs, "--out", packs + ".out")
                self.assertEqual(done.returncode, 0 if what == "as it is" else 1,
                                 done.stdout[-2000:] + done.stderr[-2000:])

    def test_unpacked_cases_are_compared_whole(self):
        a, b = self.path("a"), self.path("b")
        for out in (a, b):
            done = run("unpack", "--packs", made(), "--out", out, "--leave-failed")
            self.assertEqual(done.returncode, 0, done.stderr[-2000:])
        same = subprocess.run([sys.executable, "-I", "-B", os.path.join(RECORDER, "compare.py"), a, b],
                              capture_output=True, text=True, timeout=300)
        self.assertEqual((same.returncode, same.stdout), (0, "same\n"), same.stderr)
        png = next(c for c in self.heard("ocr-lines") if c["request"]["call"] == "png")
        with open(os.path.join(a, *png["case"].split("/"), "request.json"), encoding="ascii") as f:
            named = json.load(f)["args"]["pnm"]
        self.assertEqual(list(named), ["~file"])
        with open(os.path.join(a + ".args", *png["case"].split("/"), named["~file"]), "rb") as f:
            self.assertEqual(f.read(), b"P5 1 1 255\n\x00")
        with open(os.path.join(a, "made.json"), encoding="ascii") as f:
            self.assertTrue(json.load(f)["done"])
        whole = self.path("whole")
        self.assertEqual(run("unpack", "--packs", made(), "--out", whole).returncode, 0)
        broke, = [c for c in self.heard("ecg") if c["request"]["call"] == "unpack" and c.get("failed")]
        with open(os.path.join(whole, *broke["case"].split("/"), "case.json"), encoding="ascii") as f:
            self.assertIn("failed", json.load(f))

    def test_an_arguments_tags_are_escaped_once(self):
        calls = self.calls()
        case = {"case": "ecg/tests/x", "files": {}, "answer": "null\n",
                "request": {"importer": "ecg", "call": "from_hae",
                            "args": {"d": {"~~own": 1, "n": {"~float": "inf"}, "t": {"~tuple": [2]}}}}}
        calls.write_pack(self.path("packs"), "ecg", [case])
        calls.write_pack(self.path("packs"), "blobs", [])
        self.assertEqual(calls.unpack(self.path("packs"), calls.FIXTURES, self.path("out")), 0)
        with open(self.path("out", "ecg", "tests", "x", "request.json"), encoding="ascii") as f:
            self.assertEqual(json.load(f)["args"], case["request"]["args"])

    def test_a_fixture_outside_the_fixtures_is_refused(self):
        calls = self.calls()
        for path in ("../x", "a/../../x", "/etc/hosts"):
            with self.subTest(path), self.assertRaises(ValueError):
                calls.materialise({"files": {"a": {"fixture": path}}}, {}, calls.FIXTURES, self.path("in"))

    def test_every_read_is_answered_in_both_editions(self):
        cases = [c for c in lines(PACKS, "read") if "answer" in c]
        asked = lambda c: json.dumps([c["files"], c["request"]["args"], c["request"]["reported"]], sort_keys=True)
        editions = {}
        for c in cases:
            editions.setdefault(asked(c), set()).add(c["request"]["edition"])
        self.assertEqual([k[:200] for k, v in editions.items() if v != {"server", "phone"}], [])

    def test_payments_are_asked_again_with_everything_chosen(self):
        for name in ("payments-csv", "payments-firefly", "payments-ofx", "payments-qif"):
            with self.subTest(name):
                again = [c for c in lines(PACKS, name) if c["case"].endswith("+all")]
                self.assertTrue(all(c["request"]["choose"] for c in again))
                self.assertTrue(any('"payee"' in c["answer"] for c in again), "no payment read")

    def test_the_cycle_setting_and_the_phone_have_cases_of_their_own(self):
        kept = [c for c in lines(PACKS, "apple-health") if c["from"] == "made"]
        self.assertEqual({c["request"]["cycle"] for c in kept}, {None, True})
        for name in ("apple-health", "carespace", "ccda", "claims-csv", "epic-mychart", "fhir", "payments-csv",
                     "pdf-labs", "sanguity"):
            with self.subTest(name):
                self.assertEqual({c["request"]["edition"] for c in lines(PACKS, name) if c["from"] == "made"},
                                 {"server", "phone"})
        self.assertGreaterEqual(len([c for c in lines(PACKS, "ecg") if c["request"]["call"] == "from_hae"]), 3)

    def calls(self):
        sys.path.insert(0, RECORDER)
        self.addCleanup(sys.path.remove, RECORDER)
        import calls
        return calls

    def test_a_kept_case_names_the_servers_own_alone(self):
        sys.path.insert(0, RECORDER)
        self.addCleanup(sys.path.remove, RECORDER)
        import calls
        with self.assertRaises(ValueError):
            calls.decode({"~fn": "os:getcwd"}, {})
        case = {"case": "ecg/tests/x", "files": {}, "answer": "null\n",
                "request": {"importer": "ecg", "call": "file_name"}}
        with self.assertRaises(ValueError):
            calls.ask({**case["request"], "edition": "server"}, {}, {})
        for ident in ("../x", "ecg//x", "/x"):
            with self.subTest(ident):
                calls.write_pack(self.path("packs"), "ecg", [{**case, "case": ident}])
                calls.write_pack(self.path("packs"), "blobs", [])
                with self.assertRaises(ValueError):
                    calls.unpack(self.path("packs"), calls.FIXTURES, self.path("out", "in"))

    def test_nothing_kept_is_large(self):
        for blob in lines(PACKS, "blobs"):
            self.assertLessEqual(len(blob.get("text", blob.get("base64", ""))), KEPT * 4 // 3 + 4)
        self.assertTrue(any("size" in s for s in specs(PACKS) if s), "the limit tests' files are named")
        sizes = [os.path.getsize(p) for p in glob.glob(os.path.join(PACKS, "*"))]
        self.assertLess(max(sizes), 1024 ** 2)
        self.assertLess(sum(sizes), 25 * 1024 ** 2)

    def test_the_cases_made_from_fixtures_are_seeded(self):
        sys.path.insert(0, RECORDER)
        self.addCleanup(sys.path.remove, RECORDER)
        import calls
        once, again = calls.cases_of("ccda"), calls.cases_of("ccda")
        self.assertEqual(once, again)
        ids = [c["case"] for c in once]
        self.assertEqual(len(ids), len(set(ids)))
        fixture = "importers/ccda/maple-grove-ccd/"
        changes = [re.sub(r"^(cut|byte)-[0-9]+$", r"\1", i.rsplit(":", 1)[1]) for i in ids
                   if fixture in i and ":" in i and "," not in i]
        self.assertEqual({c: changes.count(c) for c in set(changes)},
                         {"cut": 20, "byte": 20, "utf-16": 1, "windows-1252": 1})


if __name__ == "__main__":
    unittest.main()
