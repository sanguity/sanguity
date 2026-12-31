#!/usr/bin/env python3
"""The reference recorder's phone answers (tools/recorder/phone.py, cases/phone.py): every kind of request the phone app's
own answer makers send is asked, a recording is the same twice, replaying its rows and requests in new databases,
with other random values, gives the same answers, and a wrong port of the server is named. The cases here are a chosen
set; a recording runs them all."""
import json, os, re, shutil, subprocess, sys, tempfile, unittest, urllib.parse

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
RECORDER = os.path.join(ROOT, "tools", "recorder")
FIXTURES = os.path.join(ROOT, "tests", "fixtures")
sys.path.insert(0, RECORDER)
import compare   # noqa: E402

# method, route, query keys and status of every request the app's scripts/make_*_answers.py send ("#": an id)
ASKED = """
phone/backup: GET 200, POST 200
phone/backup/done: POST 200
phone/reading/stop: POST 200
phone/scan/done: POST 200
profiles: POST 200, POST 409
profiles/#: DELETE 200, DELETE 400, DELETE 409
profiles/#/edits: POST 201, POST 400
profiles/#/edits/#: DELETE 200, DELETE 404
profiles/#/imports: GET 200
profiles/#/imports/#/undo: POST 200
profiles/#/imports/#/undo?at: POST 200, POST 404, POST 409
profiles/#/jobs/#: GET 200
profiles/#/jobs/#/add: POST 200, POST 409
profiles/#/jobs/#/discard: POST 200, POST 409
profiles/#/jobs/#/keep: POST 201, POST 400, POST 409
profiles/#/jobs/#/review: GET 200, GET 404, POST 200, POST 400, POST 409
profiles/#/jobs?state: GET 200
profiles/#/latest/seen: PUT 200
profiles/#/medications/own: POST 201, POST 400
profiles/#/medications/own/#: DELETE 200, DELETE 404, DELETE 409, PUT 200, PUT 400, PUT 409
profiles/#/news/seen: PUT 200
profiles/#/phone/add: POST 202, POST 400, POST 409
profiles/#/phone/also: GET 200
profiles/#/phone/changes: GET 200
profiles/#/phone/changes?after: GET 200
profiles/#/phone/documents: GET 200
profiles/#/phone/documents/#: GET 200, GET 404
profiles/#/phone/documents/#/copy: POST 200, POST 409
profiles/#/phone/documents/#/copy/done: POST 200
profiles/#/phone/documents/#/pages: GET 200, GET 409
profiles/#/phone/documents/#/pages/#: GET 404, GET 409
profiles/#/phone/documents?after: GET 200
profiles/#/phone/documents?kind: GET 200
profiles/#/phone/documents?kind,q: GET 200
profiles/#/phone/documents?q: GET 200
profiles/#/phone/doses: POST 201, POST 400, POST 404, POST 409
profiles/#/phone/doses/#: DELETE 200, DELETE 404
profiles/#/phone/export: DELETE 200, POST 200, POST 409, POST 500, POST 507
profiles/#/phone/export/done: POST 404
profiles/#/phone/labs: GET 200
profiles/#/phone/labs/#: GET 200, GET 404
profiles/#/phone/labs/#?after: GET 200
profiles/#/phone/labs/#?after,texts_after: GET 200
profiles/#/phone/labs/#?span: GET 200
profiles/#/phone/labs/#?texts_after: GET 200
profiles/#/phone/labs?after,show: GET 200
profiles/#/phone/labs?show: GET 200
profiles/#/phone/medications: GET 200
profiles/#/phone/medications/#: GET 200, GET 404
profiles/#/phone/medications/#/schedule: GET 200, GET 404, POST 201, POST 400
profiles/#/phone/medications/#/schedule/#: DELETE 200, DELETE 404, PATCH 200, PUT 200, PUT 400, PUT 409
profiles/#/phone/medications/#/taking: POST 201, POST 400, POST 409
profiles/#/phone/medications/#?after: GET 200
profiles/#/phone/medications/#?changes: GET 200
profiles/#/phone/medications/#?fills: GET 200
profiles/#/phone/medications/#?listings: GET 200
profiles/#/phone/medications/taking/#: DELETE 200, DELETE 404
profiles/#/phone/medications?ended: GET 200
profiles/#/phone/medications?now: GET 200
profiles/#/phone/overview: GET 200
profiles/#/phone/profile: GET 200, PUT 200, PUT 400
profiles/#/phone/records/#: GET 200, GET 404
profiles/#/phone/scan: POST 201, POST 400, POST 409, POST 507
profiles/#/phone/timeline: GET 200, GET 409
profiles/#/phone/timeline?added: GET 200, GET 404
profiles/#/phone/timeline?added,kind: GET 200
profiles/#/phone/timeline?added,q: GET 200
profiles/#/phone/timeline?after: GET 200
profiles/#/phone/timeline?kind: GET 200
profiles/#/phone/timeline?kind,q: GET 200
profiles/#/phone/timeline?q: GET 200
profiles/#/phone/type: GET 200, POST 200, POST 201, POST 400, POST 409
profiles/#/phone/words: GET 200
profiles/#/same: POST 201, POST 409
profiles/#/same/#: DELETE 200, DELETE 404
"""
_ID = re.compile(r"(profiles|jobs|imports|records|medications(?!/own|/taking)|labs|documents|pages|edits|same|taking|doses|schedule|own)"
                 r"/(?!phone$|done$|seen$|own/|own$|taking)[^/]+")


def route(path):
    path, _, query = path.partition("?")
    keys = ",".join(sorted(k for k, _ in urllib.parse.parse_qsl(query, keep_blank_values=True)))
    return _ID.sub(r"\1/#", path.removeprefix("/api/")) + ("?" + keys if keys else "")


# the cases that between them ask every kind of request, "removal" for what a removed profile leaves, and "supplies",
# which replays a line version read again after the data was changed beside the requests
CHOSEN = ("asks", "documents", "found", "handover", "imports", "kept", "labs", "meds-pages", "more", "others", "overview",
          "own", "refusals", "removal", "scans", "schedules", "supplies", "taking", "timeline", "typing", "undoing")


def record(out, *args, code=ROOT):
    return subprocess.run([sys.executable, "-B", os.path.join(RECORDER, "phone.py"), "--code", code, "--fixtures", FIXTURES,
                           "--out", out, "--any-versions", *args], env={**os.environ, "PYTHONHASHSEED": "1"},
                          capture_output=True, text=True, timeout=600)


def setUpModule():
    global TMP, OUT, RUN
    TMP = tempfile.mkdtemp(prefix="sanguity-rec-phone-test-")
    OUT = os.path.join(TMP, "out")
    RUN = record(OUT, "--jobs", "3", *(a for name in CHOSEN for a in ("--case", "phone/" + name)))


def tearDownModule():
    shutil.rmtree(TMP, ignore_errors=True)


def cases():
    top = os.path.join(OUT, "phone")
    return sorted(os.listdir(top)) if os.path.isdir(top) else []


def read(case, name, out=None):
    with open(os.path.join(out or OUT, "phone", case, name + ".json"), encoding="ascii") as f:
        return json.load(f)


def tree(out):
    found = {}
    for folder, _, names in os.walk(out):
        for name in names:
            with open(os.path.join(folder, name), "rb") as f:
                found[os.path.relpath(os.path.join(folder, name), out)] = f.read()
    return found


def requests():
    return [step for case in cases() for step in read(case, "requests") if "method" in step]


class Phone(unittest.TestCase):
    maxDiff = None

    def setUp(self):
        self.assertEqual(RUN.returncode, 0, RUN.stderr[-3000:])

    def test_every_kind_of_request_the_app_sends_is_asked(self):
        wanted = set()
        for line in ASKED.split("\n"):
            if line:
                path, kinds = line.split(": ")
                wanted |= {(path, *kind.split()) for kind in kinds.split(", ")}
        asked = {(route(s["path"]), s["method"], str(s["status"])) for s in requests()}
        self.assertEqual(sorted(wanted - asked), [])

    def test_what_a_case_holds(self):
        self.assertEqual(cases(), sorted(CHOSEN))
        for case in cases():
            with self.subTest(case):
                about = read(case, "case")
                self.assertNotIn("failed", about)
                rows, steps = read(case, "rows"), read(case, "requests")
                self.assertTrue({"profiles", "meta", "files", "sqlite_sequence", "med_reminders"} <= set(rows))
                asked = [s for s in steps if "method" in s]
                self.assertTrue(asked)
                for s in asked:
                    self.assertEqual({"method", "path", "body", "status", "answer", "reminders"} - set(s), set())
                self.assertIsNotNone(asked[0]["reminders"])
                self.assertLessEqual({"files", "folders", "temporary"}, set(read(case, "end")))
                for name in ("rows", "requests", "end"):
                    self.assertLess(os.path.getsize(os.path.join(OUT, "phone", case, name + ".json")), 1024 ** 2, name)

    def test_the_reminders_after_each_request(self):
        said = [s["reminders"] for s in requests() if s["reminders"] is not None]
        for key in ("reminders", "due", "notices", "unsure"):
            self.assertTrue(any(x[key] for x in said), key)
        self.assertIn(64, {len(x["reminders"]) for x in said})   # as many as a phone keeps
        self.assertIn(None, [s["reminders"] for s in requests()])   # unchanged by a request, and said so

    def test_replayed_from_its_rows_and_requests_alone(self):
        again = os.path.join(TMP, "replayed")
        run = record(again, "--replay", OUT, "--jobs", "3")
        self.assertEqual(run.returncode, 0, run.stderr[-3000:])
        self.assertEqual([str(d) for d in compare.differences(OUT, again)][:20], [])
        # with other random values, so what's the same isn't so by copying them
        self.assertNotEqual(read("documents", "case", again)["random"], read("documents", "case")["random"])

    def test_typing_is_the_same_twice(self):
        one, two = os.path.join(TMP, "typing-1"), os.path.join(TMP, "typing-2")
        for out in (one, two):
            run = record(out, "--case", "phone/typing")
            self.assertEqual(run.returncode, 0, run.stderr[-3000:])
        self.assertEqual(tree(one), tree(two))

    def test_another_answer_is_named(self):
        other = os.path.join(TMP, "other")
        shutil.copytree(OUT, other)
        path = os.path.join(other, "phone", "typing", "requests.json")
        with open(path, encoding="ascii") as f:
            text = f.read()
        with open(path, "w", encoding="ascii") as f:
            f.write(text.replace('"status": 409', '"status": 200', 1))
        self.assertEqual({(d.case, d.layer) for d in compare.differences(OUT, other)}, {("phone/typing", "requests")})

    def planted(self, case, name, old, new):
        """The case recorded from a copy of server/ with one wrong port in it, against the true one: the layers that differ."""
        code, out = os.path.join(TMP, "code-" + case), os.path.join(TMP, "planted-" + case)
        shutil.copytree(os.path.join(ROOT, "server"), os.path.join(code, "server"),
                        ignore=shutil.ignore_patterns("__pycache__"))
        shutil.copytree(os.path.join(ROOT, "www"), os.path.join(code, "www"))
        for n in os.listdir(ROOT):
            if n.endswith(".json") or n == "requirements.txt":
                shutil.copy(os.path.join(ROOT, n), code)
        with open(os.path.join(code, "server", name), encoding="utf-8") as f:
            text = f.read()
        self.assertEqual(text.count(old), 1, old)
        with open(os.path.join(code, "server", name), "w", encoding="utf-8") as f:
            f.write(text.replace(old, new))
        run = record(out, "--case", "phone/" + case, code=code)
        self.assertEqual(run.returncode, 0, run.stderr[-3000:])
        return {d.layer for d in compare.differences(OUT, out, case="phone/" + case)}

    def test_a_port_that_hands_over_a_short_file_is_named(self):
        old = "crypto.replace_synced(f, part, os.path.join(folder, d.name))"
        self.assertEqual(self.planted("handover", "phone_documents.py", old, "f.truncate(100); " + old), {"requests"})

    def test_a_port_that_takes_another_profiles_id_is_named(self):
        old = 'WHERE id=? AND profile_id=?", (jid, pid)).fetchone()\n    out = describe'
        new = 'WHERE id=?", (jid,)).fetchone()\n    out = describe'
        self.assertIn("requests", self.planted("others", "jobs.py", old, new))

    def test_a_port_that_leaves_a_removed_profiles_files_is_named(self):
        self.assertEqual(self.planted("removal", "profiles.py", "for d in (aside, folder):", "for d in ():"), {"end"})

    def test_a_replay_reads_no_file_past_a_recordings_size(self):
        there, out = os.path.join(TMP, "large"), os.path.join(TMP, "large-out")
        shutil.copytree(OUT, there)
        with open(os.path.join(there, "phone", "typing", "rows.json"), "a", encoding="ascii") as f:
            f.write(" " * 1024 ** 2)
        run = record(out, "--replay", there, "--case", "phone/typing")
        self.assertEqual(run.returncode, 1, run.stderr[-3000:])
        self.assertIn("failed", read("typing", "case", out))

    def test_a_replay_names_no_file_outside_its_data_folder(self):
        for n, path in enumerate(("/etc/hostname", "<data>/../escaped", "<data>/profiles/../../escaped")):
            with self.subTest(path):
                there, out = os.path.join(TMP, f"named-{n}"), os.path.join(TMP, f"named-{n}-out")
                shutil.copytree(OUT, there)
                rows = os.path.join(there, "phone", "documents", "rows.json")
                with open(rows, encoding="ascii") as f:
                    held = json.load(f)
                held["documents"][0]["path"] = path
                with open(rows, "w", encoding="ascii") as f:
                    json.dump(held, f)
                run = record(out, "--replay", there, "--case", "phone/documents")
                self.assertEqual(run.returncode, 1, run.stderr[-3000:])
                self.assertIn("outside the data folder", json.dumps(read("documents", "case", out)["failed"]))

    def test_a_replay_writes_only_in_its_own_folder(self):
        for n, path in enumerate(("../escaped", "profiles/../../escaped", os.path.join(TMP, "escaped"))):
            with self.subTest(path):
                there, out = os.path.join(TMP, f"hostile-{n}"), os.path.join(TMP, f"hostile-{n}-out")
                shutil.copytree(OUT, there)
                rows = os.path.join(there, "phone", "typing", "rows.json")
                with open(rows, encoding="ascii") as f:
                    held = json.load(f)
                held["files"] = [{"path": path, "sealed": False, "base64": "eA=="}]
                with open(rows, "w", encoding="ascii") as f:
                    json.dump(held, f)
                run = record(out, "--replay", there, "--case", "phone/typing")
                self.assertEqual(run.returncode, 1, run.stderr[-3000:])
                self.assertIn("leaves the data folder", json.dumps(read("typing", "case", out)["failed"]))
                self.assertFalse(os.path.exists(os.path.join(TMP, "escaped")))

    def test_record_py_has_none_of_these_cases(self):
        import record as recorder
        self.assertEqual([c.id for c in recorder.all_cases(FIXTURES) if c.id.startswith("phone")], [])


if __name__ == "__main__":
    unittest.main()
