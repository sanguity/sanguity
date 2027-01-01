#!/usr/bin/env python3
"""A lab report PDF is read when other files were uploaded with it: importers.read and a real upload. Fictional
data only.

  python3 tests/test_importer_pdf_beside.py
"""
import io, json, os, struct, subprocess, sys, tempfile, unittest, zipfile, zlib
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from server import importers as reg   # noqa: E402
from server.importers import pdf_labs   # noqa: E402

FIXTURES = os.path.join(ROOT, "tests", "fixtures", "importers")


def _bytes(*parts):
    with open(os.path.join(FIXTURES, *parts), "rb") as f:
        return f.read()


def _chunk(kind, data):
    return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))


PHOTO = (b"\x89PNG\r\n\x1a\n" + _chunk(b"IHDR", struct.pack(">IIBBBBB", 1, 1, 8, 0, 0, 0, 0))
         + _chunk(b"IDAT", zlib.compress(b"\x00\x80")) + _chunk(b"IEND", b""))
NOTES = b"Fictional notes: ask about the results at the next visit.\n"
QUEST = _bytes("pdf-labs", "quest", "quest-report.pdf")
LABCORP = _bytes("pdf-labs", "labcorp", "labcorp-report.pdf")
UNKNOWN = _bytes("pdf-labs", "unrecognised.pdf")

# run in a process of its own: the server's settings are read as it's imported, and other test files share this one
UPLOAD = """
import json, os, sys
sys.path.insert(0, os.path.join(sys.argv[1], "tests"))
import test_upload_aside as a
a.setUpModule()
files = {}
for name in sorted(os.listdir(sys.argv[2])):
    with open(os.path.join(sys.argv[2], name), "rb") as f:
        files[name] = f.read()
pid = a.fresh()
j = a.read(pid, files)
out = {"state": j["state"], "importer": j["importer"], "warnings": j["warnings"], "message": j.get("message"),
       "aside": a.aside_names(pid, j["id"])}
if j["state"] == "preview":
    a.save(pid, j)
    out["saved"] = a.count(pid)
a.tearDownModule()
print("RESULT " + json.dumps(out))
"""


class _Upload(unittest.TestCase):
    def files(self, named):
        top = tempfile.TemporaryDirectory()
        self.addCleanup(top.cleanup)
        for name, data in named.items():
            path = os.path.join(top.name, *name.split("/"))
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "wb") as f:
                f.write(data)
        return reg.files_in(top.name)

    def read(self, named, **kw):
        return reg.read(lambda name: None, None, self.files(named), False, **kw)

    def assertReportRead(self, got):
        self.assertIsNotNone(got, "the upload was refused")
        self.assertEqual((got["importer"], got["problems"]), ("pdf-labs", []))
        self.assertTrue(got["data"]["labs"])


class Read(_Upload):
    def test_a_report_with_a_photo_and_a_note(self):
        for name, report in (("quest-report.pdf", QUEST), ("labcorp-report.pdf", LABCORP)):
            with self.subTest(name=name):
                got = self.read({name: report, "photo.png": PHOTO, "notes.txt": NOTES})
                self.assertReportRead(got)
                self.assertEqual((got["unread"], got["unchecked"]), ([], []))
                self.assertFalse([w for w in got["warnings"] if name in w or "Not read" in w])

    def test_a_report_in_a_folder(self):
        got = self.read({"mine/quest-report.pdf": QUEST, "mine/photo.png": PHOTO})
        self.assertReportRead(got)
        self.assertEqual(got["unread"], [])

    def test_another_pdf_is_said_once(self):
        got = self.read({"quest-report.pdf": QUEST, "other.pdf": UNKNOWN, "photo.png": PHOTO})
        self.assertReportRead(got)
        said = [w for w in got["warnings"] if "other.pdf" in w]
        self.assertEqual(len(said), 1, got["warnings"])
        self.assertTrue(said[0].startswith("Not read: "), said)
        self.assertFalse([w for w in got["warnings"] if "quest-report.pdf" in w])

    def test_no_known_report_is_refused_as_before(self):
        self.assertIsNone(self.read({"other.pdf": UNKNOWN, "photo.png": PHOTO}))

    def test_a_spreadsheet_beside_it_is_as_before(self):
        # lab results Sanguity knows are read as lab results; one it doesn't know keeps the refusal
        got = self.read({"quest-report.pdf": QUEST, "labs.csv": _bytes("csv", "us_comma", "us_comma.csv")})
        self.assertEqual(got["importer"], "csv")
        self.assertIsNone(self.read({"quest-report.pdf": QUEST, "mine.csv": b"When,What,How much\n2026-01-02,Glucose,90\n"}))

    def test_the_look_is_bounded_by_the_number_of_pdfs(self):
        others = {f"a{i:02}.pdf": UNKNOWN for i in range(20)}
        self.assertIsNone(self.read({**others, "z.pdf": QUEST, "photo.png": PHOTO}))
        del others["a00.pdf"]
        self.assertReportRead(self.read({**others, "z.pdf": QUEST, "photo.png": PHOTO}))

    def test_the_look_is_bounded_in_time(self):
        with mock.patch.object(pdf_labs, "BESIDE_SECONDS", 0):  # weakened: no time at all to look
            self.assertIsNone(self.read({"quest-report.pdf": QUEST, "photo.png": PHOTO}))


class Uploaded(_Upload):
    def upload(self, named):
        paths = self.files(named)
        top = os.path.dirname(next(iter(paths.values())))
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        p = subprocess.run([sys.executable, "-c", UPLOAD, ROOT, top], capture_output=True, text=True, timeout=300,
                           env={**os.environ, "TMPDIR": tmp.name})
        said = [line for line in p.stdout.splitlines() if line.startswith("RESULT ")]
        self.assertTrue(said, p.stderr[-4000:])
        return json.loads(said[0][7:])

    def test_a_report_with_a_photo_and_a_note(self):
        got = self.upload({"quest-report.pdf": QUEST, "photo.png": PHOTO, "notes.txt": NOTES})
        self.assertEqual((got["state"], got["importer"]), ("preview", "pdf-labs"), got)
        self.assertEqual(got["aside"], ["photo.png"])
        self.assertEqual(got["saved"]["documents"], 1)

    def test_a_zip_of_a_report_and_a_photo(self):
        packed = io.BytesIO()
        with zipfile.ZipFile(packed, "w") as z:
            z.writestr("quest-report.pdf", QUEST)
            z.writestr("photo.png", PHOTO)
        got = self.upload({"results.zip": packed.getvalue()})
        self.assertEqual((got["state"], got["importer"]), ("preview", "pdf-labs"), got)
        self.assertEqual(got["aside"], ["photo.png"])


if __name__ == "__main__":
    unittest.main()
