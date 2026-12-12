#!/usr/bin/env python3
"""The Documents page (documents 1, #1399; server/documents.py, server/routes_documents.py): every document the
records link to, listed once however many records link to it, with its Kind as the records alone say it, its text's
state and its size (no file read to say so); hidden and renamed records followed at once; the list for viewers and up
(another profile's is a 404), not logged; a download named by the record's day and title, made on the server and safe
in a header whatever the title says; and the text search's snippets, only when asked and never logged.
Fictional data only.

  python3 tests/test_documents.py
"""
import datetime, os, sys, tempfile, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TMP = tempfile.mkdtemp(prefix="sanguity-documents-test-")
os.environ.pop("SANGUITY_SAVED_SETTINGS", None)
os.environ.update(SANGUITY_DATA=TMP, SANGUITY_RECORDS=os.path.join(TMP, "records"), SANGUITY_BUILD=os.path.join(TMP, "no-build"),
                  SANGUITY_WATCH_FILE=os.path.join(TMP, "watch", "daily.json"), SANGUITY_LEGACY_WWW=os.path.join(TMP, "www"),
                  SANGUITY_BACKUPS=os.path.join(TMP, "backups"), PASSWORD_MIN_LENGTH="12",
                  SANGUITY_KEY_FILE=os.path.join(TMP, "keys", "data_key"),
                  SANGUITY_TESSERACT=os.path.join(TMP, "bin", "no-tesseract"), SANGUITY_TESSDATA=os.path.join(TMP, "tessdata"))
for d in ("records", "keys", "bin", "tessdata", "backups"):
    os.makedirs(os.path.join(TMP, d))
sys.path.insert(0, ROOT)

from server import documents  # noqa: E402


class Pure(unittest.TestCase):
    def test_default_kind(self):
        e = lambda **x: {"id": 1, "k": "document", "title": "T", **x}   # noqa: E731
        self.assertEqual(documents.default_kind(e(keyDoc={"kind": "poa", "kept": ""}), {1}), "key")
        self.assertEqual(documents.default_kind(e(), {1}), "bill")
        self.assertEqual(documents.default_kind(e(key="pdf-labs:file:0123456789abcdef"), set()), "lab")
        for k, want in (("letter", "letter"), ("message", "letter"), ("visit", "report"), ("procedure", "report"),
                        ("contact", "report"), ("imaging", "imaging"), ("study", "imaging"), ("document", "other")):
            self.assertEqual(documents.default_kind(e(k=k), set()), want, k)

    def test_listed(self):
        data = {"events": [{"id": 1, "t": "2026-10-26T09:00:00", "k": "letter", "title": "Letter from Dr. Lin"},
                           {"id": 2, "t": "2026-10-27T09:00:00", "k": "visit", "title": "Office visit"},
                           {"id": 3, "t": "2026-03-03T09:00:00", "k": "document", "title": "Receipt: Maple Grove"}],
                "details": {"1": {"type": "file", "url": "api/profiles/1/documents/AAA"},
                            "2": {"type": "file", "url": "api/profiles/1/documents/AAA#page=2"},
                            "3": {"type": "file", "url": "api/profiles/1/documents/BBB"},
                            "9": {"type": "file", "url": "api/profiles/1/documents/CCC"}},   # no such event: not listed
                "oop": {"bills": [], "payments": [{"receipt": 3}]}}
        self.assertEqual(documents.listed(data), {
            "AAA": {"events": [1, 2], "title": "Letter from Dr. Lin", "t": "2026-10-26", "kind": "letter"},
            "BBB": {"events": [3], "title": "Receipt: Maple Grove", "t": "2026-03-03", "kind": "bill"}})

    def test_listed_takes_the_first_titled_record(self):
        data = {"events": [{"id": 1, "t": "2026-01-02T09:00:00", "k": "visit", "title": "  "},
                           {"id": 2, "t": "2026-01-03T09:00:00", "k": "letter", "title": "Letter"}],
                "details": {"1": {"type": "file", "url": "api/profiles/1/documents/AAA"},
                            "2": {"type": "file", "url": "api/profiles/1/documents/AAA"}}}
        self.assertEqual(documents.listed(data)["AAA"], {"events": [1, 2], "title": "Letter", "t": "2026-01-03", "kind": "letter"})

    def test_file_name(self):
        D = "2026-10-26"
        for title, day, ext, want in (
                ("Letter from Dr. Lin", D, "pdf", "2026-10-26 Letter from Dr. Lin.pdf"),
                ('Say "hi"/bye\\now', D, "pdf", "2026-10-26 Say hi bye now.pdf"),
                ("Line\r\nbreak", D, "pdf", "2026-10-26 Line break.pdf"),
                ("\U0001F4C4 Scan", D, "png", "2026-10-26 Scan.png"),
                ("‮abc‏", D, "pdf", "2026-10-26 abc.pdf"),
                ("Café visit", D, "pdf", "2026-10-26 Café visit.pdf"),
                (".htaccess", None, "pdf", "htaccess.pdf"),
                ("", D, "pdf", "2026-10-26 Document.pdf"),
                (None, None, "jpg", "Document.jpg"),
                ("A" * 300, D, "pdf", "2026-10-26 " + "A" * 109 + ".pdf"),
                ("Ends with dots...", D, "pdf", "2026-10-26 Ends with dots.pdf"),
                ("Report", D, "p/df", "2026-10-26 Report"),
                ("Report", "2026", "pdf", "Report.pdf")):
            self.assertEqual(documents.file_name(title, day, ext), want, title)

    def test_disposition(self):
        h = documents.disposition("2026-10-26 Café visit.pdf")
        self.assertEqual(h, "attachment; filename=\"2026-10-26 Caf_ visit.pdf\"; filename*=UTF-8''2026-10-26%20Caf%C3%A9%20visit.pdf")
        self.assertNotRegex(h, r"[\r\n]")
        self.assertNotRegex(documents.disposition('a"b\r\nc\\d'), r'[\r\n\\]|filename="a"')


if __name__ == "__main__":
    unittest.main(verbosity=2)
