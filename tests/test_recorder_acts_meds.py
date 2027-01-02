"""The committed recordings of what medications, corrections and lab names write (tools/recorder/cases/acts_meds.py and
acts_fixes.py): the actions a second writer most needs are in them, and an answer whose records are written by their
keys keeps their hash. tests/test_recorder_acts.py holds the recordings to the server's and to every route and refusal.

  python3 tests/test_recorder_acts_meds.py
"""
import importlib, json, os, sys, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ACTS = os.path.join(ROOT, "tests", "fixtures", "recorded", "acts")
HANGING = {"med_reminders", "med_doses", "med_supply", "med_entries", "journal"}


def steps(area, case):
    with open(os.path.join(ACTS, area, "acts", case, "acts.json"), encoding="ascii") as f:
        return json.load(f)


def asked(area, case, method, path, status=None):
    """The case's requests of method whose path ends in path (before any ?), of status if given."""
    return [s for s in steps(area, case) if s.get("method") == method and s["path"].partition("?")[0].endswith(path)
            and (status is None or s["status"] == status)]


class Recorded(unittest.TestCase):
    def test_a_rename_takes_what_hangs_on_a_medication_and_its_undo_brings_it_back(self):
        renamed = asked("fixes", "renames", "POST", "/edits", 201)
        self.assertLessEqual(HANGING, set(renamed[0]["rows"]))
        undone = asked("fixes", "renames", "DELETE", "/edits/1", 200)[0]
        self.assertLessEqual(HANGING, set(undone["rows"]))
        with open(os.path.join(ACTS, "fixes", "acts", "renames", "rows.json"), encoding="ascii") as f:
            before = json.load(f)
        for table in HANGING:
            was = {r["id"]: r["body"] for r in before[table]}
            ids = lambda s: sorted(r["id"] for r in s["rows"][table]["changed"])   # noqa: E731
            self.assertEqual(ids(undone), ids(renamed[0]), table)
            for row in undone["rows"][table]["changed"]:
                self.assertEqual(row["body"], was[row["id"]], table)
        # onto a medication with settings of its own, those stay where they are
        self.assertEqual({"med_supply", "med_entries"} & set(renamed[1]["rows"]), set())

    def test_doses_near_another_of_the_day_or_the_day_beside_and_on_the_night_the_clocks_change(self):
        near = asked("meds", "doses", "POST", "/medications/doses", 409)
        self.assertTrue(any(s["answer"].get("unseen") and s["rows"] == {} for s in near))
        beside = asked("meds", "beside", "POST", "/medications/doses", 409)
        self.assertTrue(any(s["body"]["t"] == "2026-11-14T23:35" and s["answer"]["unseen"] for s in beside))
        night = asked("meds", "night", "POST", "/medications/doses", 201)
        self.assertIn("2026-11-01T01:30", [s["body"]["t"] for s in night])

    def test_a_schedule_changed_in_its_middle_keeps_the_days_before(self):
        for s in asked("meds", "reminders", "PUT", "/medications/reminders/1", 200)[:1]:
            kept = [r["body"] for how in ("new", "changed") for r in s["rows"]["med_reminders"][how]]
            self.assertEqual(sorted((r["from"], r["until"]) for r in kept),
                             [("2026-11-01", "2026-11-14"), ("2026-11-15", "2026-12-31")])

    def test_a_line_that_keeps_earlier_days_ends_sooner_or_goes(self):
        changed = asked("meds", "middle", "PUT", "", 200)
        self.assertTrue(any(s["answer"].get("removed") for s in changed))
        self.assertTrue(any(r.get("body") and r["body"]["until"] == "2026-11-19"
                            for s in changed for r in s["rows"].get("med_reminders", {}).get("changed", ())))

    def test_numbers_set_once_counts_are_kept_leave_them(self):
        put = asked("meds", "supply", "PUT", "/medications/supply", 200)[-1]
        self.assertEqual(len(put["rows"]["med_supply"]["changed"][0]["body"]["counts"]), 2)

    def test_a_medication_of_ones_own_is_stopped_and_started_again(self):
        for path in ("/medications/stopped", "/medications/again"):
            self.assertTrue([s for s in asked("meds", "own-taking", "POST", path, 200) if s["body"]["key"].startswith("own:")])

    def test_what_was_added_under_a_new_name_goes_back_with_its_undo_and_what_moved_since_stays(self):
        undone = asked("meds", "followed", "DELETE", "/edits/1", 200)[0]
        self.assertEqual(len(undone["rows"]["med_doses"]["changed"]), 1)
        self.assertEqual(len(undone["rows"]["med_reminders"]["changed"]), 1)

    def test_a_day_of_results_said_right_and_moved_is_taken_back_whole(self):
        marks = asked("fixes", "dated", "DELETE", "", 200)
        self.assertEqual([len(s["rows"][t]["gone"]) for s, t in zip(marks, ("look_marks", "edits"))], [3, 3])

    def test_a_lab_day_moved_over_midnight(self):
        moved = [s for s in asked("fixes", "lab-day", "POST", "/edits", 201) if s["body"]["action"] == "date"]
        self.assertEqual([(s["body"]["t"], s["rows"]["edits"]["new"][0]["value"]["tz"]) for s in moved],
                         [("2026-04-03T00:20", "America/New_York")])

    def test_a_batch_and_its_undo(self):
        made = asked("fixes", "similar", "POST", "/edits", 201)[0]
        self.assertEqual(len(made["rows"]["edits"]["new"]), 3)
        undone = asked("fixes", "similar", "DELETE", "/edits/2", 200)[0]
        self.assertEqual(len(undone["rows"]["edits"]["gone"]), 3)

    def test_a_lab_name_matched_used_by_an_import_changed_and_undone(self):
        case = steps("fixes", "imports")
        used = [r for s in case if s.get("do") == "jobs" for r in s["rows"].get("labmaps", {}).get("changed", ())
                if r["id"] == 1 and r.get("used")]
        self.assertTrue(used)
        self.assertTrue(asked("fixes", "imports", "PATCH", "/labmaps/1", 200))
        self.assertEqual([s["status"] for s in case if "/labmaps/undo/" in s.get("path", "")], [409, 200, 200])


class Brief(unittest.TestCase):
    def acts(self):
        sys.path[:0] = [p for p in (ROOT, os.path.join(ROOT, "tools", "recorder")) if p not in sys.path]
        return importlib.import_module("acts")

    def test_records_are_written_by_their_keys_with_their_hash_and_the_usual_headers_not_at_all(self):
        acts = self.acts()
        records = {"labs": [1], "events": []}
        self.assertEqual(acts.briefly({"id": 1, "records": records}, acts.digest),
                         {"id": 1, "records": {"keys_of": ["events", "labs"], "sha": acts.digest(records)}})
        self.assertNotEqual(acts.digest(records), acts.digest({"labs": [2], "events": []}))
        self.assertEqual(acts.briefly([1], acts.digest), [1])
        step, = acts.unsaid([{"answer_headers": {"x-records-rev": "4", **acts.USUAL}}])
        self.assertEqual(step["answer_headers"], {"x-records-rev": "4"})

    def test_headers_that_are_not_the_usual_ones_are_written(self):
        acts = self.acts()
        for said, written in (({**acts.USUAL, "x-frame-options": "SAMEORIGIN"}, {"x-frame-options": "SAMEORIGIN"}),
                              ({k: v for k, v in acts.USUAL.items() if k != "referrer-policy"}, {"referrer-policy": None})):
            step, = acts.unsaid([{"answer_headers": dict(said)}])
            self.assertEqual(step["answer_headers"], written)


if __name__ == "__main__":
    unittest.main()
