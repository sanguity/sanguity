#!/usr/bin/env python3
"""The reference recorder's startup layer (tools/recorder/layers/startup.py, cases/startup.py): what a start of the
server does to old data, started once and once more. Every repair server/ready.py knows has a case that it changes, the
second start changes nothing, a folder that may not start is left as it was (but for what a start does before it finds
out: the ready row goes, and an old install is migrated first), the folders a case starts on are kept beside the
recording, and a server whose start differs is named by the comparison. Made-up data only.

A chosen set of the cases is recorded here, each in a process of its own, three at once; a whole recording holds all.

  python3 tests/test_recorder_startup.py
"""
import concurrent.futures, gzip, hashlib, importlib.util, io, json, os, shutil, subprocess, sys, tarfile, tempfile, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
RECORDER = os.path.join(ROOT, "tools", "recorder")
FIXTURES = os.path.join(ROOT, "tests", "fixtures")
OLD = ("0.2.0", "0.2.1", "0.3.0", "0.3.7", "0.4.0")
REPAIRS = ("profile numbers", "environment settings", "encryption", "record keys", "medication keys",
           "lab name matches", "lab result keys", "records files", "lab range limits", "settings files", "watch data",
           "connected sources", "lab names", "key documents", "corrections", "milestones", "uploaded exports",
           "uploaded health data")
ROWS = ("row-wrong-schema", "row-older-by", "row-owed", "row-junk", "row-not-an-object")
# a folder that may not start and is left byte for byte
UNTOUCHED = ("refused-missing-key", "refused-newer-schema", "refused-unfinished-restore",
             "refused-unfinished-restore-moved")
# ...and those a start changes before it finds out
CHANGED = ("refused-missing-key-settled", "refused-lost-older-key", "refused-old-missing-key")
CHOSEN = (*("repair-" + name.replace(" ", "-") for name in REPAIRS), "old-0.2.0", "damaged-rows", "owed",
          "cycle-owed", "housekeeping", "interrupted-job", "deleting-profile", "records-file-range-limits",
          "row-older-by", "row-junk", "linked-build", *UNTOUCHED, *CHANGED)
# recorded a second time, and compared
TWICE = ("repair-record-keys", "repair-encryption", "old-0.2.0", "housekeeping", "cycle-owed",
         "refused-lost-older-key")


def record(out, case, code=ROOT, seed="1"):
    return subprocess.run([sys.executable, "-I", "-B", os.path.join(RECORDER, "record.py"), "--code", code,
                           "--fixtures", FIXTURES, "--out", out, "--case", "startup/" + case, "--layer", "startup",
                           "--jobs", "1", "--any-versions"], env={**os.environ, "PYTHONHASHSEED": seed},
                          capture_output=True, text=True, timeout=600)


def record_all(folder, cases, seed="1"):
    """Each case recorded into folder/<case>, three at once: {case: the run}."""
    with concurrent.futures.ThreadPoolExecutor(3) as pool:
        return dict(zip(cases, pool.map(lambda c: record(os.path.join(folder, c), c, seed=seed), cases)))


def compare(a, b):
    return subprocess.run([sys.executable, "-I", "-B", os.path.join(RECORDER, "compare.py"), a, b, "--all"],
                          capture_output=True, text=True, timeout=300)


def repairs():
    """The names of server/ready.py's own list, asked in a process of its own."""
    r = subprocess.run([sys.executable, "-B", "-c", "import json; from server import ready; print(json.dumps(list(ready.REPAIRS)))"],
                       cwd=ROOT, capture_output=True, text=True, timeout=120, check=True)
    return json.loads(r.stdout)


class Startup(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp(prefix="sanguity-startup-test-")
        cls.out = os.path.join(cls.tmp, "a")
        cls.runs = record_all(cls.out, CHOSEN)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def got(self, name):
        run = self.runs[name]
        self.assertEqual(run.returncode, 0, run.stderr[-4000:])
        with open(os.path.join(self.out, name, "startup", name, "startup.json"), encoding="ascii") as f:
            return json.load(f)

    def unchanged(self, start, name):
        self.assertEqual(start["tables"], {}, name)
        self.assertEqual({k: v for k, v in start["files"].items() if v}, {}, name)
        self.assertEqual((start["rewritten"], start["sql"]), ([], {}), name)

    def names(self, listed):
        """The names in a list of files."""
        return [name for name, _ in listed]

    def rows(self, start, table):
        return {r["key"]: r["values"] for r in start["tables"].get(table, {}).get("rows", [])}

    def test_every_case_there_is(self):
        r = subprocess.run([sys.executable, "-B", "-c", "import json, sys; sys.path[:0] = ['tools/recorder', 'tools']; "
                            "import record; print(json.dumps([c.id for c in record.all_cases('tests/fixtures')]))"],
                           cwd=ROOT, capture_output=True, text=True, timeout=120, check=True)
        there = {c for c in json.loads(r.stdout) if c.startswith("startup/")}
        wanted = {*CHOSEN, *ROWS, *("old-" + v for v in OLD), "lost-key-one-value", "refused-wrong-key",
                  "refused-damaged-pepper", "refused-damaged-database", "refused-unknown-folder",
                  "refused-old-wrong-key"}
        self.assertEqual(there, {"startup/" + name for name in wanted})

    def test_recorded_and_small(self):
        for name in CHOSEN:
            self.got(name)
            path = os.path.join(self.out, name, "startup", name, "startup.json")
            self.assertLess(os.path.getsize(path), 1024 ** 2, name)
            with open(path, encoding="ascii") as f:
                self.assertNotIn("sanguity-rec-", f.read(), name)

    def test_only_planted_damage_cant_be_opened(self):
        for name in CHOSEN:
            if name != "damaged-rows" and not name.startswith("refused-lost"):
                self.assertNotIn('"unreadable"', json.dumps(self.got(name)), name)

    def test_the_same_twice(self):
        again = os.path.join(self.tmp, "b")
        for name, run in record_all(again, TWICE, seed="2").items():
            with self.subTest(name):
                self.assertEqual(run.returncode, 0, run.stderr[-4000:])
                c = compare(os.path.join(self.out, name), os.path.join(again, name))
                self.assertEqual((c.returncode, c.stdout), (0, "same\n"), c.stdout[-4000:] + c.stderr)

    def test_the_folder_a_case_starts_on_is_kept_beside_the_recording(self):
        for name in ("repair-encryption", "old-0.2.0", "refused-missing-key"):
            with self.subTest(name):
                out = os.path.join(self.out, name)
                with gzip.open(os.path.join(out + ".inputs", name + ".tar.gz"), "rb") as f:
                    packed = f.read()
                self.assertEqual(hashlib.sha256(packed).hexdigest(), self.got(name)["before"]["input"]["sha256"])
                with tarfile.open(fileobj=io.BytesIO(packed)) as tar:
                    members = tar.getnames()
                self.assertIn("sanguity.db", members)
                with tarfile.open(fileobj=io.BytesIO(packed)) as tar:   # which SQLite wrote it isn't part of the folder
                    self.assertEqual(tar.extractfile("sanguity.db").read(100)[96:], bytes(4))
                self.assertEqual("keys/data_key" in members, name != "refused-missing-key")
                self.assertEqual(sorted(os.listdir(out)), ["made.json", "startup"])

    def test_a_case_whose_folder_cant_be_kept_fails(self):
        out = os.path.join(self.tmp, "unkept")
        with open(out + ".inputs", "w", encoding="utf-8"):   # a file where the folder would be
            pass
        run = record(out, "repair-encryption")
        self.assertEqual(run.returncode, 1, run.stderr[-4000:])
        with open(os.path.join(out, "startup", "repair-encryption", "startup.json"), encoding="ascii") as f:
            self.assertIn("couldn't be kept", f.read())

    def test_each_profiles_old_files_are_loaded(self):
        for name, words in (("repair-records-files", "records of 2 profile(s)"),
                            ("repair-settings-files", "settings.json of 2 profile(s)")):
            with self.subTest(name):
                self.assertIn(words, "\n".join(self.got(name)["first"]["said"]))

    def test_what_has_only_just_come_stays(self):
        got = self.got("housekeeping")
        said = "\n".join(got["first"]["said"])
        self.assertIn("Removed 1 upload(s)", said)
        self.assertIn("Discarded 1 payments", said)
        fresh = "profiles/1/journal/made-up-fresh.img"
        self.assertIn(fresh, [name for name, _ in got["before"]["files"]])
        self.assertNotIn(fresh, json.dumps(got["first"]["files"]))

    def test_a_linked_setup_build_is_loaded(self):
        self.assertIn("events", self.got("linked-build")["first"]["tables"])

    def test_old_inputs_are_refused_and_nothing_is_left_behind(self):
        out = os.path.join(self.tmp, "again")
        os.makedirs(os.path.join(out + ".inputs", "old"))
        run = record(out, "row-junk")
        self.assertEqual(run.returncode, 2, run.stderr[-4000:])
        self.assertFalse(os.path.exists(out))
        self.assertFalse(os.path.exists("/tmp/sanguity-recorder-startup/row-junk"))

    def test_every_repair_has_a_case_that_it_changes(self):
        self.assertEqual(sorted(repairs()), sorted(REPAIRS))
        for name in REPAIRS:
            case = "repair-" + name.replace(" ", "-")
            with self.subTest(name):
                got = self.got(case)
                self.assertIsNone(got["before"]["ready"])
                self.assertIn("not known", got["before"]["version"]["beside"])
                self.assertIsNone(got["first"]["refused"])
                self.assertIn(name, got["first"]["repaired"])
                self.assertEqual(got["first"]["stands"]["owed"], [])
                self.assertNotIn(name, got["first"]["stands"]["left"])
                self.assertEqual(got["first"]["ready"]["words"], "Ready for 0.5.0: yes")
                self.assertEqual(got["first"]["version"]["beside"], "Ready for 0.5.0: yes\n")
                self.assertEqual([x for x in got["first"]["logged"] if x["level"] in ("ERROR", "CRITICAL")], [])
                # more than a mark set: a row or a file it is about
                self.assertTrue(set(got["first"]["tables"]) - {"meta", "sqlite_sequence"}
                                or any(got["first"]["files"].values()))

    def test_nothing_owed_says_it_is_ready_before_a_start(self):
        for name in ("damaged-rows", "owed", "records-file-range-limits"):
            self.assertIsNone(self.got(name)["before"]["ready"], name)

    def test_an_old_install(self):
        got = self.got("old-0.2.0")
        self.assertIsNone(got["before"]["ready"])
        self.assertEqual((got["before"]["schema"], got["first"]["schema"]), (59, 78))
        self.assertEqual(got["first"]["ready"]["words"], "Ready for 0.5.0: yes")
        # the tables an install can have rows in, and the demo's has none: filled, and kept by the schema's steps
        for table in ("passkeys", "connections", "same_results", "smart_clients", "sessions", "notify_sent"):
            self.assertTrue(got["before"]["tables"][table]["rows"], table)
            self.assertEqual(got["first"]["tables"].get(table, {}).get("removed", []), [], table)
        made = {(kind, name) for kind, name, _, _ in got["first"]["sql"]["new"]}
        self.assertIn("index", {kind for kind, _ in made})
        # as an older version left it, then the app's own user alone
        self.assertEqual({e["mode"] for _, e in got["before"]["files"]}, {"644", "755"})
        self.assertEqual({e["mode"] for _, e in got["first"]["files"]["changed"]} - {"600", "700"}, set())

    def test_the_schema_is_recorded(self):
        said = self.got("repair-record-keys")["before"]["sql"]
        self.assertTrue([s for s in said if s[0] == "trigger"] and [s for s in said if s[0] == "index" and s[3]])

    def test_the_second_start_changes_nothing(self):
        for name in CHOSEN:
            got = self.got(name)
            if got["first"]["refused"]:
                continue
            with self.subTest(name):
                self.unchanged(got["second"], name)
                self.assertEqual(got["second"]["repaired"], [])
                self.assertEqual(got["second"]["ready"], got["first"]["ready"])

    def test_what_is_left_byte_for_byte(self):
        for name in UNTOUCHED:
            with self.subTest(name):
                got = self.got(name)
                for start in (got["first"], got["second"]):
                    self.assertTrue(start["refused"]["words"])
                    self.assertTrue(start["untouched"])
                    self.unchanged(start, name)

    def test_a_restore_under_way_says_not_known_though_the_row_is_there(self):
        got = self.got("refused-unfinished-restore")
        self.assertEqual(got["before"]["ready"]["row"]["owed"], [])
        self.assertIn("not known", got["before"]["version"]["beside"])
        moved = self.got("refused-unfinished-restore-moved")
        self.assertEqual(moved["before"]["tables"], {})
        self.assertNotIn("sanguity.db", self.names(moved["before"]["files"]))

    def test_a_refused_start_of_a_ready_folder_takes_the_row_away(self):
        got = self.got("refused-missing-key-settled")
        self.assertIsNotNone(got["before"]["ready"])
        self.assertIsNone(got["first"]["ready"]["row"])
        self.assertEqual(got["first"]["tables"]["meta"]["removed"], ["ready_for_0.5.0"])
        self.unchanged(got["second"], "second")

    def test_what_a_start_does_before_it_refuses(self):
        old = self.got("refused-old-missing-key")
        self.assertEqual((old["before"]["schema"], old["first"]["schema"]), (59, 78))
        self.assertFalse(old["first"]["untouched"])
        self.assertIn("No encryption key", old["first"]["refused"]["words"])
        lost = self.got("refused-lost-older-key")
        self.assertIn("Put that key's line back", lost["first"]["refused"]["words"])
        one = self.got("damaged-rows")
        self.assertIsNone(one["first"]["refused"])

    def test_the_ready_row_of_the_rule(self):
        for name, words in (("row-older-by", "Ready for 0.5.0: not known: start this version once"),
                            ("row-junk", "Ready for 0.5.0: not known: start this version once")):
            got = self.got(name)
            self.assertEqual(got["before"]["ready"]["words"], words, name)
            self.assertEqual(got["first"]["ready"]["words"], "Ready for 0.5.0: yes", name)

    def test_a_cycle_deletion_owed_is_finished(self):
        got = self.got("cycle-owed")
        owed = [r for r in got["before"]["tables"]["meta"]["rows"] if r["key"] == "cycle_owed"]
        self.assertEqual(len(owed), 1)
        self.assertIn("cycle_owed", got["first"]["tables"]["meta"]["removed"])
        self.assertTrue(got["first"]["files"]["changed"])

    def test_what_a_start_tidies(self):
        got = self.got("housekeeping")
        files = got["first"]["files"]
        gone = " ".join(self.names([[n, 0] for n in files["removed"]]))
        for part in ("/uploads/", "/journal/", "/insurance/", "/imported/", "/previews/", "tmp/sanguity-upload-"):
            self.assertIn(part, "/" + gone.replace(" ", " /"), part)
        for table, state in (("backup_runs", "failed"), ("offsite_runs", "failed"), ("document_text", "failed")):
            self.assertIn(state, [v["state"] for v in self.rows(got["first"], table).values()], table)
        self.assertIn("update.freeze", got["first"]["tables"]["meta"]["removed"])
        self.assertTrue(got["first"]["tables"]["share_links"])
        self.assertTrue(got["first"]["tables"]["calendar_feeds"]["removed"])

    def test_an_interrupted_import(self):
        got = self.got("interrupted-job")
        states = sorted(v["state"] for v in self.rows(got["first"], "jobs").values())
        self.assertEqual(states, ["failed", "preview"])

    def test_a_live_profiles_folder_is_put_back(self):
        got = self.got("deleting-profile")
        self.assertTrue([n for n in self.names(got["before"]["files"]) if n.startswith("profiles/.deleting-1/")])
        files = got["first"]["files"]
        self.assertTrue([to for was, to in files["moved"] if was.startswith("profiles/.deleting-1/")
                         and to.startswith("profiles/1/")])

    def test_results_from_a_records_file_get_their_edges(self):
        got = self.got("records-file-range-limits")
        self.assertIn('"<"', json.dumps(got["first"]["tables"]["results"]))

    def test_a_damaged_row_is_left_and_counted(self):
        got = self.got("damaged-rows")
        self.assertEqual(got["first"]["stands"]["owed"], [])
        self.assertTrue(got["first"]["stands"]["left"])
        damaged = [(t, r["key"]) for t, table in got["before"]["tables"].items() for r in table["rows"]
                   if any(isinstance(v, dict) and "unreadable" in v for v in r["values"].values())]
        self.assertTrue(damaged)
        for table, key in damaged:
            self.assertNotIn(f"{table} {key}", got["first"]["rewritten"])
            self.assertNotIn(key, self.rows(got["first"], table))

    def test_what_is_still_owed_says_no(self):
        got = self.got("owed")
        self.assertEqual(got["first"]["ready"]["row"]["owed"], ["corrections", "milestones"])
        self.assertEqual(got["first"]["ready"]["words"], "Ready for 0.5.0: no: corrections, milestones")

    def copied(self, case, path=None, was=None, now=None):
        """A copy of the code, one line of it changed or none, recorded for case: (its folder, its recording's)."""
        code = tempfile.mkdtemp(prefix="code-", dir=self.tmp)
        shutil.copytree(os.path.join(ROOT, "server"), os.path.join(code, "server"),
                        ignore=shutil.ignore_patterns("__pycache__"))
        for name in os.listdir(ROOT):
            if name.endswith((".json", ".txt")) and os.path.isfile(os.path.join(ROOT, name)):
                shutil.copy(os.path.join(ROOT, name), code)
        if path:
            with open(os.path.join(code, path), encoding="utf-8") as f:
                source = f.read()
            self.assertEqual(source.count(was), 1, was)
            with open(os.path.join(code, path), "w", encoding="utf-8") as f:
                f.write(source.replace(was, now))
        out = os.path.join(code, "out")
        r = record(out, case, code=code)
        self.assertEqual(r.returncode, 0, r.stderr[-4000:])
        return out

    def test_a_copy_of_the_code_is_the_same(self):
        self.got("repair-record-keys")
        c = compare(os.path.join(self.out, "repair-record-keys"), self.copied("repair-record-keys"))
        self.assertEqual(c.returncode, 0, c.stdout[-4000:] + c.stderr)

    def test_only_a_whole_database_header_is_masked(self):
        sys.path.insert(0, RECORDER)   # (_pack imports old_installs)
        self.addCleanup(sys.path.remove, RECORDER)
        spec = importlib.util.spec_from_file_location("startup_layer", os.path.join(RECORDER, "layers", "startup.py"))
        startup = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(startup)
        folder = os.path.join(self.tmp, "headers")
        os.makedirs(folder)
        magic = b"SQLite format 3\0"
        files = {"short": magic + b"made-up", "almost": magic + b"x" * 83, "whole": magic + b"x" * 84}
        for name, body in files.items():
            with open(os.path.join(folder, name), "wb") as f:
                f.write(body)
        with tarfile.open(fileobj=io.BytesIO(startup._pack(folder))) as tar:
            got = {name: tar.extractfile(name).read() for name in files}
        self.assertEqual(got, {**files, "whole": magic + b"x" * 80 + bytes(4)})

    def test_a_database_beside_the_records_is_hashed_as_it_is_packed(self):
        """Without which SQLite wrote it last: the image and a checkout have their own."""
        name = "refused-unfinished-restore-moved"
        entries = dict(self.got(name)["before"]["files"])
        with tarfile.open(os.path.join(self.out, name + ".inputs", name + ".tar.gz")) as tar:
            packed = {n: tar.extractfile(n).read() for n in tar.getnames() if n in entries and not n.endswith("/")
                      and tar.getmember(n).isfile()}
        databases = {n: body for n, body in packed.items() if body.startswith(b"SQLite format 3\0")}
        self.assertTrue(databases)
        for n, body in databases.items():
            self.assertEqual(body[96:100], bytes(4), n)
            self.assertEqual(entries[n]["sha256"], hashlib.sha256(body).hexdigest(), n)

    def test_a_start_that_differs_is_named(self):
        wrong = (
            # a repair left out, its work done twice, its note missing
            ("repair-record-keys", "server/main.py", "step(records.backfill_key_hashes, db)", "pass",
             "first.tables.events"),
            ("repair-corrections", "server/edits.py", 'for x in corr.get("not_hospital_stays") or []:',
             'for x in (corr.get("not_hospital_stays") or []) * 2:', "first.tables.edits"),
            ("repair-records-files", "server/main.py",
             'print(f"Moved the records of {moved} profile(s) into the database.", flush=True)', "pass", "first.said"),
            # what the app's user alone may read
            ("old-0.2.0", "server/main.py", "atrest.keep_private()   #", "pass   #", "first.files"),
        )

        def differs(case):
            name, path, was, now, at = case
            return compare(os.path.join(self.out, name), self.copied(name, path, was, now)), at
        for name in {case[0] for case in wrong}:
            self.got(name)
        with concurrent.futures.ThreadPoolExecutor(3) as pool:
            for c, at in pool.map(differs, wrong):
                with self.subTest(at):
                    self.assertEqual(c.returncode, 1, c.stdout[-4000:] + c.stderr)
                    self.assertIn(at, c.stdout)


if __name__ == "__main__":
    unittest.main()
