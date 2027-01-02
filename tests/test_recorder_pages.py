"""What 0.4.2 reads from the pages of made-up PDFs (tools/recorder/pages.py): the fixtures', those the tests make and two
made sets and one of hand-written features, each with each page's plain and layout text and the page reader's answer, kept in tests/fixtures/pages/.
Read again, each gives the same answer.

  python3 tests/test_recorder_pages.py
"""
import glob, json, os, shutil, subprocess, sys, tempfile, unittest

from test_recorder_record import ROOT, Temp

RECORDER = os.path.join(ROOT, "tools", "recorder")
PAGES = os.path.join(RECORDER, "pages.py")
FIXTURES = os.path.join(ROOT, "tests", "fixtures")
PACKS = os.path.join(FIXTURES, "pages")
sys.path.insert(0, RECORDER)
import calls, features, pages   # noqa: E402

# a test file with PDFs: one read by pypdf here, one handed to the counting child, one a module constant that nothing
# reads, one the server's writer makes, one too large to keep, and one of the fixtures'
_TESTS = """
import io, os, unittest
import pypdf
from server import ocr, pdfdoc


def written(text):
    doc = pdfdoc.Document(title=text)
    doc.page().text(50, 700, text, size=12)
    return doc.output()


HELD = {"held.pdf": (b"%PDF-1.4 made up, held", "a title")}


class Pages(unittest.TestCase):
    def test_pages(self):
        with self.assertRaises(Exception):
            pypdf.PdfReader(io.BytesIO(b"%PDF-1.4 made up, read here"))
        ocr.pdf_count(b"%PDF-1.4 made up, counted")
        written("A made-up letter with more words than a scan's stray ones")
        ocr.pdf_count(b"%PDF-1.4 " + b"x" * 300_000)
        with open(os.path.join(os.path.dirname(__file__), "fixture.pdf"), "rb") as f:
            ocr.pdf_count(f.read())
"""


def run(*args):
    return subprocess.run([sys.executable, "-B", PAGES, *args], capture_output=True, text=True, timeout=1500)


def setUpModule():
    global MADE, HEARD
    MADE = tempfile.mkdtemp(prefix="sanguity-rec-test-")
    shutil.copy(os.path.join(FIXTURES, "importers", "pdf-labs", "unrecognised.pdf"), os.path.join(MADE, "fixture.pdf"))
    test = os.path.join(MADE, "test_made_up.py")
    with open(test, "w", encoding="ascii") as f:
        f.write(_TESTS)
    HEARD = run("capture", "--code", ROOT, "--packs", made(), "--tests", test)


def tearDownModule():
    shutil.rmtree(MADE, True)


def made():
    return os.path.join(MADE, "packs")


def kept(name, folder=PACKS):
    return calls.read_pack(folder, name)


class Pages(Temp):
    def test_the_pages_are_read_the_same_again(self):
        done = run("--code", ROOT, "--out", self.path("again"))
        self.assertEqual((done.returncode, done.stdout.splitlines()[-1:]), (0, ["same"]),
                         done.stdout[-4000:] + done.stderr[-4000:])

    def test_the_five_sets(self):
        self.assertEqual([c["pdf"]["fixture"] for c in kept("fixtures")], list(pages.fixtures_pdfs(FIXTURES)))
        self.assertEqual({name: len(kept(name)) for name in pages.SETS},
                         {"fixtures": 12, "tests": 1146, "variants": 40, "prints": 20, "features": 10})
        self.assertEqual([c["case"] for c in kept("variants")], [f"variants/v{i:02d}" for i in range(40)])
        self.assertEqual([c["case"] for c in kept("prints")], [f"prints/d{i:02d}" for i in range(20)])
        for name in ("variants", "prints"):
            for case in kept(name):
                text, reader = case["answer"]["text"], case["answer"]["reader"]
                self.assertEqual({len(text["plain"]), len(text["layout"])}, {text["count"]}, case["case"])
                self.assertTrue(all(page for page in text["layout"] + text["plain"]), case["case"])
                self.assertEqual(reader["layout"][0], {"count": text["count"]}, case["case"])
                self.assertIn("text", reader["plain"][1], case["case"])

    def test_the_readers_answers_hold_pictures_and_refusals(self):
        heads = [head for name in pages.SETS for case in kept(name) if "answer" in case
                 for head in case["answer"]["reader"]["plain"]]
        self.assertTrue({"jpg", "pbm", "pgm"} <= {head.get("image") for head in heads})
        self.assertTrue({"encrypted", "unreadable"} <= {head.get("error") for head in heads})
        self.assertIn("no picture", {head.get("none") for head in heads})
        self.assertNotIn("time", {head.get("error") for head in heads})

    def test_the_features_are_what_the_maker_writes(self):
        once = features.made()
        self.assertEqual(once, features.made())
        blobs = pages.read_blobs(PACKS)
        self.assertEqual({c["case"].split("/")[1]: calls.blob_bytes(blobs, c["pdf"]["blob"]) for c in kept("features")},
                         once)

    def test_the_features_hold_every_kind_of_picture_and_encryption(self):
        answers = {c["case"].split("/")[1]: c["answer"] for c in kept("features")}
        heads = answers["pictures"]["reader"]["plain"]
        self.assertEqual(len(heads), 21)
        self.assertEqual({head["image"] for head in heads if "image" in head}, {"ppm", "pgm", "pbm", "tif"})
        self.assertEqual({head["none"] for head in heads if "none" in head}, {"not a kind read", "too big", "short"})
        for name in features.ENCRYPTIONS:
            with self.subTest(name):
                self.assertIn(name, answers[name.lower()]["text"]["layout"][0])
        pages_of = answers["filtered"]["text"]["plain"]
        self.assertIn("written over too", pages_of[1])
        self.assertTrue(all("a second line" in page for page in pages_of[2:]), pages_of)
        self.assertIn("rows under a predictor", answers["compact"]["text"]["layout"][0])

    def test_the_features_are_captured_alone(self):
        packs = self.path("packs")
        shutil.copytree(made(), packs)
        before = self.files(packs)
        done = run("capture", "--features", "--code", ROOT, "--packs", packs)
        self.assertEqual(done.returncode, 0, done.stdout[-2000:] + done.stderr[-2000:])
        after = self.files(packs)
        own = ("features.", "feature-blobs.", "manifest.")
        self.assertEqual({n: raw for n, raw in after.items() if not n.startswith(own)},
                         {n: raw for n, raw in before.items() if not n.startswith(own)})
        self.assertEqual(len(kept("features", packs)), 10)
        again = run("--code", ROOT, "--packs", packs, "--out", self.path("again"))
        self.assertEqual(again.returncode, 0, again.stdout[-2000:] + again.stderr[-2000:])
        calls.write_pack(packs, "tests", kept("tests", packs)[1:])
        refused = run("capture", "--features", "--code", ROOT, "--packs", packs)
        self.assertEqual(refused.returncode, 2, "packs that aren't what their manifest says aren't signed again")

    def files(self, folder):
        found = {}
        for name in os.listdir(folder):
            with open(os.path.join(folder, name), "rb") as f:
                found[name] = f.read()
        return found

    def test_a_tests_case_is_named_by_its_pdf(self):
        cases = kept("tests", made())
        renamed = [{**cases[0], "case": "tests/test_made_up/0000000000000000"}, *cases[1:]]
        held = {**pages.read_packs(made()), "tests": renamed}
        wrong = pages.held_wrong(pages.manifest(held, False), held, pages.read_blobs(made()))
        self.assertEqual(len(wrong), 1, wrong)
        self.assertIn("0000000000000000", wrong[0])

    def test_an_answer_that_did_not_finish(self):
        for answer in ({"text": {"error": "time"}}, {"text": {"error": "stopped"}}, {"text": {"error": "memory"}},
                       {"reader": {"plain": [{"error": "time"}]}},
                       {"reader": {"plain": [], "layout": [{"count": 1}, {"page": 0, "none": "memory"}]}},
                       {"reader": {"plain": [{"error": "stopped"}]}}):
            self.assertTrue(pages.unfinished(answer), answer)
        self.assertFalse(pages.unfinished({"text": {"error": "unreadable"},
                                           "reader": {"plain": [{"error": "encrypted"}, {"none": "short"}]}}))
        # a capture whose reading runs out of time writes nothing
        done = subprocess.run(
            [sys.executable, "-B", "-c",
             "import sys; sys.path.insert(0, sys.argv[1]); import pages; pages.SECONDS = 0.001; "
             "sys.exit(pages.capture(pages.ROOT, sys.argv[2], [sys.argv[3]], pages.calls.FIXTURES))",
             RECORDER, self.path("packs"), os.path.join(MADE, "test_made_up.py")],
            capture_output=True, text=True, timeout=600)
        self.assertEqual(done.returncode, 2, done.stdout[-2000:] + done.stderr[-2000:])
        self.assertFalse(os.path.exists(self.path("packs")))

    def test_forked_and_fresh_processes_read_alike(self):
        done = run("--code", ROOT, "--packs", made(), "--out", self.path("fresh"), "--fresh")
        self.assertEqual((done.returncode, done.stdout.splitlines()[-1:]), (0, ["same"]),
                         done.stdout[-2000:] + done.stderr[-2000:])

    def test_a_forked_reading_is_held_to_its_own_time_and_memory(self):
        limits = ("import resource, sys, time; sys.path.insert(0, sys.argv[1]); import pages; pages.SECONDS = 0.5\n"
                  "def small():\n"
                  "    resource.setrlimit(resource.RLIMIT_AS, (300 * 1024 ** 2,) * 2)\n"
                  "    return bytes(500 * 1024 ** 2)\n"
                  "print(pages.forked(lambda: time.sleep(60)), pages.forked(small), pages.forked(lambda: b'done'),\n"
                  "      len(bytes(400 * 1024 ** 2)))\n")
        done = subprocess.run([sys.executable, "-B", "-c", limits, RECORDER], capture_output=True, text=True,
                              timeout=60)
        self.assertEqual(done.stdout, "(b'', 'time') (b'', 'stopped') (b'done', None) 419430400\n", done.stderr)

    def test_a_printed_pdf_says_neither_when_nor_by_what(self):
        before = (b"<</Title (x\\)y) /Creator (Mozilla \\(X11\\)) /Producer (Skia/PDF m140)\n"
                  b"/CreationDate (D:20300304050607+01'00')\n/ModDate (D:20300304050607+01'00')>>")
        after = pages.pinned(before)
        self.assertEqual(len(after), len(before))
        for gone in (b"Mozilla", b"Skia", b"2030", b"x\\)y"):
            self.assertNotIn(gone, after)
        for case in kept("prints"):
            raw = calls.blob_bytes(pages.read_blobs(PACKS), case["pdf"]["blob"])
            self.assertEqual(pages.pinned(raw), raw)
            self.assertIn(b"/CreationDate (D:20270101120000+00'00')", raw)

    def test_the_variants_are_seeded(self):
        once = pages.variants(FIXTURES)
        self.assertEqual(once, pages.variants(FIXTURES))
        self.assertEqual(len(set(once.values())), 40)

    def test_what_a_test_hands_over_is_kept_once(self):
        self.assertEqual(HEARD.returncode, 0, HEARD.stdout[-4000:] + HEARD.stderr[-4000:])
        blobs = pages.read_blobs(made())
        found = [calls.blob_bytes(blobs, c["pdf"]["blob"]) for c in kept("tests", made()) if "blob" in c["pdf"]]
        self.assertEqual(sorted(raw.split(b", ")[-1] for raw in found if raw.startswith(b"%PDF-1.4 made up")),
                         [b"counted", b"held", b"read here"])
        self.assertEqual(len(found), 4, "and the one the server's writer made; the fixture's isn't kept twice")
        large, = [c for c in kept("tests", made()) if "size" in c["pdf"]]
        self.assertEqual(large["pdf"]["size"], 300_009)
        self.assertNotIn("answer", large)
        self.assertEqual((kept("variants", made()), kept("prints", made())), ([], []))

    def test_a_changed_case_or_answer_is_seen(self):
        cases = kept("tests", made())
        first = next(c for c in cases if "answer" in c)
        changes = {"as it is": cases, "removed": [c for c in cases if c is not first],
                   "emptied": [{k: v for k, v in c.items() if k != "answer"} if c is first else c for c in cases],
                   "another answer": [{**c, "answer": {}} if c is first else c for c in cases]}
        for what, changed in changes.items():
            with self.subTest(what):
                packs = self.path(what.replace(" ", "-"))
                shutil.copytree(made(), packs)
                calls.write_pack(packs, "tests", changed)
                if what == "another answer":   # the manifest says the same: reading again is what tells
                    held = {**pages.read_packs(packs), "tests": changed}
                    calls.write_pack(packs, "manifest", pages.manifest(held, False))
                done = run("--code", ROOT, "--packs", packs, "--out", packs + ".out")
                self.assertEqual(done.returncode, 0 if what == "as it is" else 1,
                                 done.stdout[-2000:] + done.stderr[-2000:])

    def test_a_failing_test_fails_the_capture(self):
        test = self.path("test_failing.py")
        with open(test, "w", encoding="ascii") as f:
            f.write("import unittest\nclass Pages(unittest.TestCase):\n    def test_fails(self):\n        self.fail()\n")
        done = run("capture", "--code", ROOT, "--packs", self.path("packs"), "--tests", test)
        self.assertEqual(done.returncode, 2, done.stdout[-2000:] + done.stderr[-2000:])
        self.assertFalse(os.path.exists(self.path("packs")))

    def test_another_pypdf_is_not_asked(self):
        with open(self.path("requirements.txt"), "w", encoding="ascii") as f:
            f.write("pypdf==0.0.1 \\\n")
        done = run("--code", self.path(), "--out", self.path("out"))
        self.assertEqual(done.returncode, 2, done.stdout[-2000:] + done.stderr[-2000:])
        self.assertIn("0.0.1", done.stderr)
        self.assertFalse(os.path.exists(self.path("out")))

    def test_unpacked_cases_are_folders(self):
        done = run("unpack", "--packs", made(), "--out", self.path("out"))
        self.assertEqual(done.returncode, 0, done.stderr[-2000:])
        case = next(c for c in kept("fixtures", made()) if c["case"].endswith("scanned.pdf"))
        folder = self.path("out", *case["case"].split("/"))
        with open(os.path.join(folder, "answer.json"), encoding="ascii") as f:
            picture = json.load(f)["reader"]["plain"][1]["payload"]["blob"]
        self.assertEqual(sorted(os.listdir(folder)), sorted(["answer.json", "input.pdf", picture]))
        for spec in ("../x", "/etc/hosts"):
            with self.subTest(spec), self.assertRaises(ValueError):
                pages.bytes_of({"pdf": {"fixture": spec}}, {}, FIXTURES)

    def test_nothing_kept_is_large(self):
        sizes = [os.path.getsize(p) for p in glob.glob(os.path.join(PACKS, "*"))]
        self.assertLess(max(sizes), 1024 ** 2)
        calls_too = glob.glob(os.path.join(FIXTURES, "calls", "*"))
        self.assertLess(sum(sizes) + sum(map(os.path.getsize, calls_too)), 25 * 1024 ** 2)


if __name__ == "__main__":
    unittest.main()
