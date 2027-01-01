"""Each file under tests/fixtures that an importer turns down, uploaded as a person would: the words it is turned down
with are in the review (saved.message), and a spreadsheet whose columns have to be matched waits with what it offers.
The files taken that are in no upload case are in accepted.py; every other file there that isn't part of an upload case
is in LEFT_OUT, with why."""
import os
from datetime import datetime, timezone

from record import Case

BASE = datetime(2026, 11, 15, 12, tzinfo=timezone.utc).timestamp()
# files under tests/fixtures, each uploaded alone
REFUSED = (
    "ccda/billion-laughs.xml", "ccda/external-entity.xml", "ccda/not-ccda.xml", "ccda/notes.xml", "ccda/truncated.xml",
    "csv/not_labs.csv", "directory/epic_brands_sample.json", "directory/oracle_millennium_sample.json",
    "fhir/malformed/Observation-broken.json", "importers/pdf-labs/scanned.pdf", "importers/pdf-labs/unrecognised.pdf",
    "ocr/quest-scan.png", "ocr/scan.jpg",
)
# ...and those that wait for their columns to be matched
ASKED = ("csv/odd_headers.csv",)
_PICTURE = "a picture, turned down in the same words as the two in REFUSED"
# the rest: a file, or a folder ("…/") with everything in it
LEFT_OUT = {
    "build/all-sources.json": "a setup build's settings, for tests/test_importers.py",
    "build/expected-all.json": "what tests/test_importers.py expects of a setup build",
    "build/expected.json": "what tests/test_importers.py expects of a setup build",
    "build/sources.json": "a setup build's settings, for tests/test_importers.py",
    "build/otherclinic-20261020/": "the setup build's second portal: taken as an upload too, by the Epic importer, as "
                                   "the first folder is, which is a case",
    "ccda/maple-grove-ccd.xml": "the same file as an upload case's",
    "ccda/riverbend-visit.xml": "the same file as an upload case's",
    "calls/": "the importers' calls and what they gave, for tests/test_recorder_calls.py",
    "csv/ambiguous_dates.csv": "the same file as an upload case's",
    "csv/european_semicolon.csv": "the same file as an upload case's",
    "csv/excel_utf16.txt": "the same file as an upload case's",
    "csv/tab_iso.tsv": "the same file as an upload case's",
    "csv/us_comma.csv": "the same file as an upload case's",
    "fakefhir/": "what tests/fakefhir.py, the made-up FHIR server, serves",
    "fhir-r4/": "a part of the FHIR schema, to check what is exported",
    "lab-name-tidy.json": "a table of names for a test of the page's JavaScript and Python",
    "ocr/blank.png": _PICTURE,
    "ocr/scan.pbm": _PICTURE,
    "ocr/scan.png": _PICTURE,
    "ocr/make_quest_scan.py": "makes the scan",
    "ocr/quest-scan-tesseract-lines.json": "what text recognition read, for a test",
    "pages/": "PDFs of made-up words and what their pages hold, for tests/test_recorder_pages.py",
    "recorded/": "what the recorder wrote in the image of 0.4.2, for tests/test_recorder_recorded.py",
    "recorder_keys_blind.json": "values the server stores keyed or hashed, for tests/test_recorder_keys.py",
    "phone-review/": "the phone app's reviews as checked by hand, for tests/test_phone_review.py",
    "phone-review-notes.json": "a table of an import's notes, for tests/test_phone_review.py",
    "schema-layout.json": "what each schema step creates, for tests/test_phone_restore.py",
    "server-routes.txt": "the routes a server is expected to answer, for tests/test_phone_off.py",
    "old-installs/": "an install of each older release, packed, for tests/test_recorder_old.py: a data folder, never an upload",
    "payments-choose/": "taken: an Actual Budget export for the tests of choosing from a payments file, with the columns "
                        "of the upload case payments-csv/actual-budget",
    "today_doses.json": "a table of doses for a test",
    "unit-after.json": "a table of units for a test",
    "importers/pdf-labs/generate.py": "makes the two PDF reports",
    # beside each upload case: what its test expects of it
    "importers/*.expected.json": "an upload case's expected output",
}


def cases(fixtures):
    def case(rel, state):
        return Case(f"refused/{rel}", "UTC", BASE, _load(os.path.join(fixtures, *rel.split("/")), state))
    return [case(rel, "failed") for rel in REFUSED] + [case(rel, "preview") for rel in ASKED]


def _load(path, state):
    def load(run):
        job = run.upload(path)
        if job["state"] != state or (state == "preview" and not job["columns"]):
            raise RuntimeError(f"the upload ended {job['state']}, not as it should ({state}): {job.get('message')}")
    return load
