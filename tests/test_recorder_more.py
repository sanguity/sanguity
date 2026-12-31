"""The reference recorder's cases and layers for what an export can be asked (tools/recorder/cases/choices.py, layers
choices and cycle) and the other files a person can take out (emergency, labday, download, tax): each choice shows in
what is recorded, the same whatever random values were given out, and nothing written. And the case that fills the
tables no other one does (cases/tables.py)."""
import base64, hashlib, json, os, shutil, sys, tempfile, unittest

import test_recorder_record as frame
from test_recorder_exports import STATE, copy_of_recorder
from test_recorder_record import recorded, tree, value

NEW = ("choices", "cycle", "emergency", "labday", "download", "tax", "tokens")
CHOICES, CYCLE, PLAIN = "made/choices", "made/cycle", "upload/ccda/maple-grove-ccd"
TABLES, OFF = "made/tables", "made/cycle-off"
# HealthKit's other reproductive-health record types (server/cycle.py REPRODUCTIVE), one of each in the health file
REPRODUCTIVE = ("Pregnancy", "PregnancyTestResult", "Contraceptive", "Lactation", "ProgesteroneTestResult",
                "IrregularMenstrualCycles", "InfrequentMenstrualCycles", "ProlongedMenstrualPeriods",
                "PersistentIntermenstrualBleeding", "BleedingDuringPregnancy", "BleedingAfterPregnancy")
# filled by made/tables, each with the fewest rows that case leaves
FILLED = {"calendar_feeds": 1, "connections": 1, "document_text": 2, "import_undos": 1, "latest_seen": 1,
          "outside_contacts": 2, "share_links": 2, "sync_changes": 2, "sync_removed": 1, "sync_skipped": 1,
          "upload_files": 2}


def names(zipped):
    return [entry[0] for entry in zipped["entries"]]


def entry(zipped, name):
    return next(e[1] for e in zipped["entries"] if e[0] == name)


class Made(unittest.TestCase):
    """Each case recorded once, and again with another hash seed and other random values."""

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp(prefix="sanguity-rec-test-")
        cls.addClassCleanup(shutil.rmtree, cls.tmp, True)
        recorder = copy_of_recorder(cls.tmp)
        path = os.path.join(recorder, "record.py")
        with open(path, encoding="utf-8") as f:
            text = f.read()
        assert "\nSEED = 1\n" in text
        with open(path, "w", encoding="utf-8") as f:
            f.write(text.replace("\nSEED = 1\n", "\nSEED = 4\n"))
        for case in (CHOICES, CYCLE, PLAIN, TABLES, OFF):
            for out, args in (("one", {"seed": "1"}), ("two", {"seed": "2"}), ("other", {"recorder": recorder})):
                run = recorded(os.path.join(cls.tmp, out, case), "--case", case, "--whole", **args)
                assert run.returncode == 0, run.stderr

    def got(self, case, layer):
        return value(os.path.join(self.tmp, "one", case), case, layer)

    def test_the_same_twice_and_whatever_values_were_drawn(self):
        import compare
        for case in (CHOICES, CYCLE, PLAIN):
            one, two, other = (os.path.join(self.tmp, out, case) for out in ("one", "two", "other"))
            with self.subTest(case):
                self.assertEqual(tree(one), tree(two))
                # compared once: every layer is walked whichever is asked for, so asking seven times took seven times as long
                found = list(compare.differences(one, other))
                for name in NEW:
                    self.got(case, name)   # recorded: without the layer there would be nothing to compare
                    self.assertEqual([d for d in found if d.layer in (name, "")], [], name)

    def test_the_new_cases_every_layer_the_same(self):
        import compare
        for case in (CHOICES, CYCLE, TABLES, OFF):
            one, two, other = (os.path.join(self.tmp, out, case) for out in ("one", "two", "other"))
            with self.subTest(case):
                self.assertEqual(tree(one), tree(two))
                self.assertEqual(list(compare.differences(one, other)), [])

    def test_the_tables_filled(self):
        rows = self.got(TABLES, "rows")
        self.assertEqual({t: len(rows[t]) >= n for t, n in FILLED.items()}, dict.fromkeys(FILLED, True))
        connection, = rows["connections"]
        self.assertEqual((connection["state"], connection["cursor"] is None, connection["failures"]), ("active", False, 0))
        self.assertEqual(connection["patient"], "made-patient")
        self.assertNotIn("immunizations", connection["kinds"])
        self.assertIn("event", [r["what"] for r in rows["sync_removed"]])
        self.assertEqual(sorted((r["state"], r["why"] or "") for r in rows["document_text"]),
                         [("failed", "unreadable"), ("found", ""), ("found", "")])
        self.assertEqual([r["detail"]["why"] for r in rows["sync_skipped"]], ["type"])
        self.assertEqual(sorted(r["count"] for r in rows["outside_contacts"]), [1, 2])
        self.assertTrue([f for f in rows["files"] if "/connections/" in f["path"].replace("\\", "/")])

    def test_every_part_has_something_to_untick(self):
        from_server = self.got(CHOICES, "choices")["without"]
        halves = self.got(CHOICES, "choices")["fhir"]
        self.assertEqual(set(from_server), set(halves[0]["parts"]) | set(halves[1]["parts"]))
        self.assertEqual([key for key, gone in from_server.items() if not gone], [])

    def test_private_things_stay_in(self):
        owner = self.got(CHOICES, "export")["zip"]
        log = json.loads(entry(owner, "activity.json"))
        self.assertTrue([e for e in log if e["action"] == "prep" and e["actor"] == "recorder"])
        self.assertEqual([e for e in log if e["action"] == "prep" and e["actor"] == "editor"], [])
        rows = self.got(CHOICES, "rows")
        self.assertIn("prep/only-me.json", json.dumps(rows["uploads"]))
        waiting, = [j["upload_id"] for j in rows["jobs"] if j["state"] == "preview"]
        editor = self.got(CHOICES, "choices")["editor"]["export"]["zip"]
        for zipped in (owner, editor):
            uploads = [n for n in names(zipped) if n.startswith("uploads/")]
            self.assertTrue(uploads)
            self.assertEqual([n for n in uploads if n.endswith("prep/only-me.json")
                              or n.startswith(f"uploads/{waiting}/")], [])
        unticked = names(self.got(CYCLE, "export")["zip"])
        self.assertIn("cycle/cycle.json", json.dumps(self.got(CYCLE, "rows")["uploads"]))
        self.assertEqual([n for n in unticked if n.endswith("cycle/cycle.json")], [])

    def test_a_condition_left_out_is_that_one_alone(self):
        some = self.got(CHOICES, "choices")["summary"][0]
        def listed(built):
            return [c["name"] for part in ("current", "other") for c in built["conditions"][part]]
        printed = listed(some["summary"])
        self.assertIn("Made-up asthma, exercise-induced", printed)
        self.assertNotIn("Made-up asthma", printed)
        self.assertNotIn("Made-up rash", printed)
        self.assertIn("Made-up rash", listed(self.got(CHOICES, "summary")["summary"]))

    def test_the_health_file_as_handed_out(self):
        def handed(zipped):
            return entry(zipped, next(n for n in names(zipped) if n.endswith("/export.xml")))["~bytes"]
        files = (base64.b64decode(f["content"]["base64"]) for f in self.got(CYCLE, "rows")["files"]
                 if "base64" in f["content"])
        stored, = [x for x in files if b"<HealthData" in x]
        for kind in (b"BasalBodyTemperature", b"Pregnancy", b"MenstrualFlow"):
            self.assertIn(kind, stored)
        self.assertNotIn(b"SexualActivity", stored)   # never kept, so never handed out
        self.assertEqual(handed(self.got(CYCLE, "cycle")["export"]), [len(stored), hashlib.sha256(stored).hexdigest()])
        private = (b"BasalBodyTemperature", b"Pregnancy", b"MenstrualFlow", b"Intermenstrual", b"Ovulation", b"CervicalMucus")
        private += tuple(name.encode() for name in REPRODUCTIVE)
        without = sum(len(line) for line in stored.splitlines(True) if not any(x in line for x in private))
        unticked = handed(self.got(CYCLE, "export")["zip"])
        self.assertLess(unticked[0], len(stored))
        self.assertLessEqual(abs(unticked[0] - without), 100)
        # the unticked file is known by its length and hash alone: written again here, it is that one, and holds none
        sys.path.insert(0, frame.ROOT)
        self.addCleanup(sys.path.remove, frame.ROOT)
        from server import cycle
        from server.importers import apple_health
        out = []
        apple_health.without([stored], out.append, cycle.HAE_NEVER | set(cycle.HAE) | cycle.HAE_ALSO)
        rest = b"".join(out)
        self.assertEqual(unticked, [len(rest), hashlib.sha256(rest).hexdigest()])
        for name in REPRODUCTIVE:
            kind = f'HKCategoryTypeIdentifier{name}"'.encode()
            self.assertIn(kind, stored)
            self.assertNotIn(kind, rest)
        off = self.got(OFF, "cycle")["export"]
        self.assertNotIn("cycle/cycle.json", names(off))
        self.assertEqual(handed(off), unticked)
        self.assertNotIn("cycle", self.got(OFF, "cycle")["summary"]["sections"])

    def test_documents_asked_for_and_their_names(self):
        download = self.got(CHOICES, "download")
        asked = download["asked"]
        self.assertEqual(len(asked["documents"]), 3)
        self.assertEqual(len(names(asked["zip"])), 3)
        everything = names(download["zip"])
        self.assertEqual(len({n.casefold() for n in everything}), len(everything))
        self.assertTrue([n for n in everything if n.endswith(" (2).txt")])
        self.assertFalse([n for n in everything if n.endswith("con.png")])

    def test_a_lab_day_hidden_and_in_ones_own_units(self):
        day = self.got(CHOICES, "labday")["days"][0]["built"]
        rows = {r["name"]: r for r in day["results"]}
        self.assertNotIn("Made-up hidden test", rows)
        self.assertEqual(rows["Glucose, Blood"]["unit"], "mmol/L")
        self.assertEqual(self.got(CHOICES, "rows")["unit_choices"][0]["value"]["choice"], "alias")

    def test_tax_duplicates_and_premiums(self):
        year, = [y["preview"] for y in self.got(CHOICES, "tax")["years"] if y["preview"]["label"] == "2026-27"]
        self.assertEqual((year["count"], year["careCount"], year["premiumCount"]), (2, 1, 1))

    def test_rows_as_the_server_leaves_them(self):
        rows = self.got(TABLES, "rows")
        connection, = rows["connections"]
        self.assertIsNotNone(connection["client_id"])
        self.assertIn("connect", [e["action"] for e in rows["activity"]])
        self.assertEqual(sorted(r["internet"] for r in rows["share_links"]), [0, 1])
        ext = {d["id"]: d["ext"] for d in rows["documents"]}
        self.assertEqual(sorted((ext[r["doc_id"]], r["state"]) for r in rows["document_text"]),
                         [("pdf", "found"), ("png", "failed"), ("png", "found")])
        choices = self.got(CHOICES, "rows")
        self.assertIn("share", [e["action"] for e in choices["activity"]])
        editor, = [u["id"] for u in choices["users"] if u["username"] == "editor"]
        self.assertIn(editor, [r["user_id"] for r in choices["news_seen"]])

    def test_the_hash_of_a_token(self):
        got = self.got(TABLES, "tokens")
        self.assertEqual([x["hash"] for x in got], [hashlib.sha256(x["token"].encode()).hexdigest() for x in got])
        self.assertTrue(got)

    def test_nothing_where_there_is_nothing(self):
        for name in ("choices", "cycle", "download", "tax"):
            self.assertIsNone(self.got(PLAIN, name), name)

    def test_the_summary_asked_otherwise(self):
        default = self.got(CHOICES, "summary")
        some, none = self.got(CHOICES, "choices")["summary"]
        offered = default["options"]
        self.assertGreaterEqual(len(offered["upcoming"]), 2)
        self.assertEqual(some["summary"]["left_out_conditions"], 2)
        self.assertNotEqual(some["summary"]["for"], none["summary"]["for"])
        self.assertEqual(some["summary"]["since"]["date"], some["asked"]["since"])
        self.assertNotEqual(some["asked"]["since"], default["summary"]["since"]["date"])
        self.assertEqual(len(some["asked"]["labs"]), 3)
        self.assertEqual(len(some["summary"]["trends"]), len(default["summary"]["trends"]) + 3)
        self.assertNotIn("conditions", none["summary"]["sections"])
        self.assertEqual(none["summary"]["left_out_conditions"], len(offered["conditions"]))

    def test_parts_unticked(self):
        halves = self.got(CHOICES, "choices")["fhir"]
        from_server = set(halves[0]["parts"]) | set(halves[1]["parts"])
        self.assertEqual((len(from_server), set(halves[0]["parts"]) & set(halves[1]["parts"])), (13, set()))
        first, second = (entry(h["zip"], "README.txt") for h in halves)
        self.assertIn("Left unticked for this export: Visits", first)
        self.assertIn("Left unticked for this export: Lab results", second)
        self.assertFalse([n for n in names(halves[0]["zip"]) if n.startswith("documents/")])
        self.assertTrue([n for n in names(halves[1]["zip"]) if n.startswith("documents/")])

    def test_an_editor_beside_the_owner(self):
        owner, editor = self.got(CHOICES, "export"), self.got(CHOICES, "choices")["editor"]
        self.assertIn("activity.json", names(owner["zip"]))
        self.assertNotIn("activity.json", names(editor["export"]["zip"]))
        for zipped, theirs, never in ((owner["zip"], "The owner's own", "The editor's own"),
                                      (editor["export"]["zip"], "The editor's own", "The owner's own")):
            only_me = entry(zipped, "prep/only-me.json")
            self.assertIn(theirs, only_me)
            for name, content, *_ in zipped["entries"]:
                self.assertNotIn(never, json.dumps(content), name)
        self.assertEqual((owner["filename"], editor["export"]["filename"]),   # the editor's is already the next day
                         ("sanguity-fictional-20261115.zip", "sanguity-fictional-20261116.zip"))
        asked = [q["text"] for q in editor["summary"]["summary"]["prep"]["questions"]]
        self.assertEqual(asked, ["A shared question", "The editor's own question"])

    def test_cycle_records_with_the_box_ticked_and_not(self):
        ticked, unticked = self.got(CYCLE, "cycle"), self.got(CYCLE, "export")
        self.assertIn("cycle/cycle.json", names(ticked["export"]))
        self.assertNotIn("cycle/cycle.json", names(unticked["zip"]))
        kept, stripped = (entry(z, "uploads/1/export.xml")["~bytes"] for z in (ticked["export"], unticked["zip"]))
        self.assertGreater(kept[0], stripped[0])
        self.assertIn("cycle_period", entry(ticked["fhir"], "bundle.json"))
        self.assertNotIn("cycle_", entry(self.got(CYCLE, "fhir")["zip"], "bundle.json"))
        self.assertIn("cycle", self.got(CYCLE, "summary")["summary"]["sections"])
        self.assertNotIn("cycle", ticked["summary"]["sections"])

    def test_the_other_files(self):
        card = self.got(CHOICES, "emergency")
        self.assertEqual([(p["paper"], p["form"]) for p in card["pdfs"]],
                         [("letter", "page"), ("a4", "page"), ("letter", "wallet")])
        self.assertTrue(card["suggestions"] and card["view"]["qr"]["on"])
        plain, six, everything = self.got(CHOICES, "labday")["days"]
        self.assertGreater(len(plain["built"]["results"]), 1)
        self.assertEqual(plain["built"]["charts"], [])
        self.assertTrue(six["built"]["charts"] and everything["built"]["charts"])
        download = self.got(CHOICES, "download")["zip"]
        self.assertGreaterEqual(len(names(download)), 8)
        self.assertEqual(len([n for n in names(download) if n.endswith("/picture.png")]), 1)   # an HTML page's folder
        for name, content, *_ in download["entries"]:
            self.assertEqual(list(content), ["~bytes"], name)
        years = self.got(CHOICES, "tax")["years"]
        self.assertEqual([(y["preview"]["label"], y["preview"]["receipts"], y["preview"]["missing"]) for y in years],
                         [("2026-27", 0, 2), ("2025-26", 1, 0)])
        self.assertIn("'=Made Pharmacy", entry(years[0]["zip"], "payments.csv"))


class Split(frame.Temp):
    def test_a_large_choices_layer_says_which_part_differs(self):
        out = self.path("out")
        run = recorded(out, "--case", CHOICES, "--layer", "choices")
        self.assertEqual(run.returncode, 0, run.stderr)
        parts = value(out, CHOICES, "choices")["summarised"]
        for name in ("summary 0", "summary 1", "fhir 0: parts", "fhir 0: Patient", "fhir 0: README.txt",
                     "fhir 1: documents", "without", "editor summary", "editor export: data.json:labs",
                     "editor export: README.txt"):
            self.assertIn(name, parts)


class Unsealed(frame.Temp):
    def test_a_value_the_server_should_have_sealed_fails_the_rows(self):
        code = frame.Recording.code(self)
        path = os.path.join(code, "server", "share_links.py")
        with open(path, encoding="utf-8") as f:
            text = f.read()
        old = "crypto.enc(label) if label else None"
        self.assertEqual(text.count(old), 1)
        with open(path, "w", encoding="utf-8") as f:
            f.write(text.replace(old, "label or None"))
        out = self.path("out")
        run = recorded(out, "--case", TABLES, "--layer", "rows", code=code)
        self.assertEqual(run.returncode, 1, run.stderr)
        self.assertIn("share_links.label", json.dumps(value(out, TABLES, "rows")))


class Unwritten(frame.Temp):
    def test_recording_them_writes_nothing(self):
        recorder = copy_of_recorder(self.tmp)
        state = STATE.replace('("summary", "export", "fhir")', repr(NEW))
        self.assertEqual(state.count(repr(NEW)), 2)
        with open(os.path.join(recorder, "layers", "zz_state.py"), "w", encoding="utf-8") as f:
            f.write(state)
        for case in (CHOICES, CYCLE):
            with self.subTest(case):
                out = self.path("out", case)
                run = recorded(out, "--case", case, "--layer", "zz_state", recorder=recorder)
                self.assertEqual(run.returncode, 0, run.stderr)
                self.assertEqual(value(out, case, "zz_state"), {name: [] for name in NEW})


if __name__ == "__main__":
    unittest.main()
