"""The reference recorder's uploads are kept as the upload route keeps one that's finished (routes_uploads.finish_upload:
an Apple Health export without what isn't to be kept, an export of Sanguity's without its activity log), and one that
can't be written again is removed, as there."""
import base64, json, os, unittest

import test_recorder_record as frame
from test_recorder_record import recorded, value

CASE = "accepted/apple_health"
OFF = "made/choices"   # tracking off
# HealthKit's other reproductive-health record types (server/cycle.py REPRODUCTIVE)
REPRODUCTIVE = ("Pregnancy", "PregnancyTestResult", "Contraceptive", "Lactation", "ProgesteroneTestResult",
                "IrregularMenstrualCycles", "InfrequentMenstrualCycles", "ProlongedMenstrualPeriods",
                "PersistentIntermenstrualBleeding", "BleedingDuringPregnancy", "BleedingAfterPregnancy")
NOT_WRITTEN = "1 uploaded Apple Health export(s) couldn't be written again without the records they mustn't keep "


def stored_files(out, case):
    files = value(out, case, "rows")["files"]
    return [base64.b64decode(f["content"]["base64"]) for f in files
            if isinstance(f["content"], dict) and "base64" in f["content"]]


class Kept(frame.Temp):
    def test_a_health_export_is_kept_without_what_isnt(self):
        out = self.path("out")
        run = recorded(out, "--case", CASE, "--layer", "rows", "--whole")
        self.assertEqual(run.returncode, 0, run.stderr)
        stored, = [x for x in stored_files(out, CASE) if b"<HealthData" in x]
        for kind in (b"BloodPressure", b"MenstrualFlow", b"BasalBodyTemperature"):   # the case has tracking on
            self.assertIn(kind, stored)
        self.assertNotIn(b"SexualActivity", stored)   # never kept

    def test_with_tracking_off_no_reproductive_record_is_kept(self):
        def made(out, **kwargs):
            run = recorded(out, "--case", OFF, "--layer", "rows", "--whole", **kwargs)
            self.assertEqual(run.returncode, 0, run.stderr)
            stored, = [x for x in stored_files(out, OFF) if b'sourceName="Made Phone"' in x]   # the case's own export
            self.assertIn(b"StepCount", stored)
            return stored

        out, planted = self.path("out"), self.path("planted")
        stored = made(out)
        for name in REPRODUCTIVE:
            self.assertNotIn(f'HKCategoryTypeIdentifier{name}"'.encode(), stored)
        code = self.changed("def _left_out(on):\n"
                            "    every = set(cycle.HAE) | cycle.HAE_ALSO - {'hkcategorytypeidentifierlactation'}\n"
                            "    return cycle.HAE_NEVER | (set() if on else every)\n", "def _left_out(on):")
        self.assertIn(b'HKCategoryTypeIdentifierLactation"', made(planted, code=code))
        import compare
        self.assertNotEqual(list(compare.differences(out, planted, layer="rows")), [])

    def changed(self, again, head):
        """A copy of the code whose cycle_tracking defines again the function that starts with head."""
        code = frame.Recording.code(self)
        path = os.path.join(code, "server", "cycle_tracking.py")
        with open(path, encoding="utf-8") as f:
            text = f.read()
        self.assertEqual(text.count(head), 1)
        with open(path, "w", encoding="utf-8") as f:
            f.write(text + "\n\n" + again)
        return code

    def refused(self, failed, words):
        """An upload that can't be written again, as server/cycle_tracking.py's NotRewritten(failed) says it."""
        head = "def strip_uploads(db, pid, upload_id=None, on=False, upto=None, skip=()):"
        code = self.changed(f"{head}\n    raise NotRewritten({failed}, [REFUSED])\n", head)
        out = self.path("out")
        run = recorded(out, "--case", CASE, "--layer", "rows", "--whole", code=code)
        self.assertEqual(run.returncode, 1, run.stderr)
        rows = value(out, CASE, "rows")
        self.assertEqual([u["state"] for u in rows["uploads"]], ["discarded"])
        self.assertEqual(rows["jobs"], [])
        about = value(out, CASE, "case")
        self.assertIn(NOT_WRITTEN + words, json.dumps(about["failed"]["load"]))
        self.assertEqual(about["files"], ["apple_health_export/export.xml"])

    def test_one_refused_more_memory_or_time_is_removed_with_those_words(self):   # 422
        self.refused("[REFUSED]", "(Refused): the file needed more time or memory than this server allows. "
                     "The upload wasn't kept.")

    def test_one_there_is_no_room_for_is_removed_with_those_words(self):   # 507
        self.refused("['OSError']", "(OSError): most often there isn't room on the server's disk for the copy. "
                     "The upload wasn't kept: try again once there's room.")


if __name__ == "__main__":
    unittest.main()
