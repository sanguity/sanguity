"""The reference recorder's export layers (tools/recorder/layers/summary.py, export.py, fhir.py): every section the
visit summary offers, every entry of both zips in its order, a FHIR number as written, nothing written by recording
them, and the same recording whatever random ids were given out."""
import hashlib, importlib.util, json, os, re, shutil, subprocess, sys, unittest, urllib.parse

import test_recorder_record as frame
from test_recorder_record import RECORDER, ROOT, recorded, tree, value
import canon, record

# an XML record, a FHIR bundle with two documents, and Apple Health
THREE = ("upload/ccda/maple-grove-ccd", "upload/fhir/bundle", "upload/apple-health/health-records")
LAYERS = ("summary", "export", "fhir")
MANY = "made/choices"   # documents enough that no unsorted zip is in the order of their ids by luck
PERSON = "made/person"   # what a person fills in by hand: journal and card photos, cycle tracking on, an HTML document
USERS = ("documents/", "uploads/", "journal/photos/", "insurance/")
MODE, DATE = "0600", "2026-11-15T12:00:00"   # every entry's: private once unpacked, and the held clock's time


def contents(case, entries):
    """{name: content} of a zip's entries, each asserted to have the server's permissions and date; no name twice."""
    for name, _, permissions, date in entries:
        case.assertEqual((permissions, date), (MODE, DATE), name)
    out = {entry[0]: entry[1] for entry in entries}
    case.assertEqual(len(out), len(entries))
    return out


def layer(name):
    spec = importlib.util.spec_from_file_location(f"recorder_test_{name}", os.path.join(RECORDER, "layers", name + ".py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def copy_of_recorder(folder):
    """A copy of the recorder in folder/tools, to change or add to."""
    recorder = os.path.join(folder, "tools", "recorder")
    shutil.copytree(RECORDER, recorder, ignore=shutil.ignore_patterns("__pycache__"))
    shutil.copy(os.path.join(ROOT, "tools", "make_samples.py"), os.path.join(folder, "tools"))
    return recorder


class Exports(frame.Temp):
    def record(self, out, case, **kwargs):
        run = recorded(out, "--case", case, **kwargs)
        self.assertEqual(run.returncode, 0, run.stderr)
        return out

    def test_the_same_twice_and_what_is_in_them(self):
        for case in THREE:
            with self.subTest(case):
                one = self.record(self.path("1", case), case, seed="1")
                two = self.record(self.path("2", case), case, seed="2")
                self.assertEqual(tree(one), tree(two))
                self.summary(value(one, case, "summary"))
                files = value(one, case, "case")["files"]
                self.export(value(one, case, "export"), files)
                self.fhir(value(one, case, "fhir"))

    def summary(self, got):
        offered = [x["id"] for x in got["options"]["sections"]]
        self.assertIn("out_of_range", offered)
        self.assertNotIn("cycle", offered)   # tracking is off
        self.assertEqual(got["summary"]["sections"], offered)
        self.assertEqual(got["pdf"]["title"], "Visit summary for Fictional")
        self.assertEqual(len(got["pdf"]["pages"]), got["fit"]["pages"])
        self.assertEqual(got["filename"], "visit-summary-Fictional-2026-11-15.pdf")

    def export(self, got, files):
        self.assertEqual(got["filename"], "sanguity-fictional-20261115.zip")
        entries = contents(self, got["zip"]["entries"])
        names = list(entries)
        self.assertEqual((names[0], names[-1]), ("data.json", "README.txt"))
        self.assertIn("settings.json", names)
        self.assertIn("activity.json", names)   # the owner's export
        uploaded = [n.split("/", 2)[2] for n in names if n.startswith("uploads/")]
        self.assertEqual(sorted(uploaded), sorted(files))
        for name, content in entries.items():
            self.assertEqual(isinstance(content, dict) and list(content) == ["~bytes"], name.startswith(USERS), name)

    def fhir(self, got):
        self.assertEqual(got["filename"], "sanguity-fictional-20261115-fhir.zip")
        entries = contents(self, got["zip"]["entries"])
        names = list(entries)
        self.assertEqual((names[0], names[-1]), ("bundle.json", "README.txt"))
        self.assertEqual(got["documents"], "by id")
        attached = [urllib.parse.unquote(c["attachment"]["url"].split("#")[0])
                    for e in json.loads(entries["bundle.json"])["entry"] if e["resource"]["resourceType"] == "DocumentReference"
                    for c in e["resource"]["content"]]
        self.assertEqual(sorted(set(attached)), sorted(n for n in names if n.startswith(("documents/", "letters/"))))
        for name, content in entries.items():
            if name.startswith("documents/"):
                self.assertEqual(list(content), ["~bytes"], name)

    def test_the_pdf_changes_when_a_line_moves(self):
        code = frame.Recording.code(self)
        with open(os.path.join(code, "server", "summary.py"), "a", encoding="utf-8") as f:
            f.write("\nMARGIN += 1\n")
        before = value(self.record(self.path("before"), THREE[0]), THREE[0], "summary")
        after = value(self.record(self.path("after"), THREE[0], code=code), THREE[0], "summary")
        self.assertEqual(before["summary"], after["summary"])
        self.assertNotEqual(before["pdf"]["pages"][0]["content"], after["pdf"]["pages"][0]["content"])

    def test_other_random_ids_compare_as_the_same(self):
        recorder = copy_of_recorder(self.tmp)
        path = os.path.join(recorder, "record.py")
        with open(path, encoding="utf-8") as f:
            text = f.read()
        self.assertIn("\nSEED = 1\n", text)
        with open(path, "w", encoding="utf-8") as f:
            f.write(text.replace("\nSEED = 1\n", "\nSEED = 4\n"))
        import compare
        for case in (THREE[1], PERSON):
            with self.subTest(case):
                one = self.record(self.path("one", case), case)
                two = self.record(self.path("two", case), case, recorder=recorder)
                self.assertNotEqual(value(one, case, "case")["random"], value(two, case, "case")["random"])
                for name in LAYERS:
                    self.assertEqual(list(compare.differences(one, two, layer=name)), [], name)

    def test_only_ids_made_from_a_random_key_are_compared_as_random(self):
        """A FHIR id is a uuid5 of the record's key; the made person's own family entry and medicine have random ones."""
        import compare
        out = self.record(self.path("out"), PERSON)
        bundle = contents(self, value(out, PERSON, "fhir")["zip"]["entries"])["bundle.json"]
        resources = [e["resource"] for e in json.loads(bundle)["entry"]]
        random = set(value(out, PERSON, "case")["random"])
        self.assertEqual(sorted(r["resourceType"] for r in resources if r["id"] in random),
                         ["FamilyMemberHistory", "MedicationStatement"])
        other = next(r["id"] for r in resources if r["resourceType"] == "Condition")
        self.assertNotIn(other, random)
        changed = self.path("changed")
        shutil.copytree(out, changed)
        path = os.path.join(changed, PERSON, "fhir.json")
        with open(path, encoding="ascii") as f:
            text = f.read()
        self.assertIn(other, text)
        with open(path, "w", encoding="ascii", newline="\n") as f:
            f.write(text.replace(other, other[:-1] + ("0" if other[-1] != "0" else "1")))
        self.assertNotEqual(list(compare.differences(out, changed)), [])

    def test_a_server_without_these_ids_is_no_reference(self):
        """0.4.2 alone is recorded: a server that lacks what the recorder holds fails by name, and nothing is written."""
        for case, change, missing in (("no-method", lambda text: text.replace("rid(", "made_id("), "'rid'"),
                                      ("no-module", None, "'fhir_export'")):
            with self.subTest(case):
                code = frame.Recording.code(self)
                self.addCleanup(shutil.rmtree, code, ignore_errors=True)
                path = os.path.join(code, "server", "fhir_export.py")
                if change:
                    with open(path, encoding="utf-8") as f:
                        text = f.read()
                    with open(path, "w", encoding="utf-8") as f:
                        f.write(change(text))
                else:
                    os.remove(path)
                out = self.path(case)
                run = recorded(out, "--case", THREE[1], "--layer", "review", code=code)
                self.assertEqual(run.returncode, 1, run.stderr)
                self.assertIn(missing, run.stderr)
                self.assertEqual(os.listdir(out), ["made.json"])
                shutil.rmtree(code)

    def test_recording_them_writes_nothing(self):
        recorder = copy_of_recorder(self.tmp)
        with open(os.path.join(recorder, "layers", "zz_state.py"), "w", encoding="utf-8") as f:
            f.write(STATE)
        for case in (*THREE, PERSON):
            with self.subTest(case):
                out = self.path("out", case)
                run = recorded(out, "--case", case, "--layer", "zz_state", recorder=recorder)
                self.assertEqual(run.returncode, 0, run.stderr)
                self.assertEqual(value(out, case, "zz_state"), {name: [] for name in LAYERS})


# made-up layer: what of the data folder and the database each export layer leaves other than it found
STATE = '''import hashlib, os

import record as frame

NAME = "zz_state"


def state(run):
    from server import config
    seen = {"database": "\\\\n".join(run.db.iterdump())}
    for folder, _, names in os.walk(config.DATA_DIR):
        for name in names:
            if ".db" not in name:
                with open(os.path.join(folder, name), "rb") as f:
                    seen[os.path.relpath(f.name, config.DATA_DIR)] = hashlib.sha256(f.read()).hexdigest()
    return seen


def record(run):
    out = {}
    for layer in frame.found("layers"):
        if layer.NAME in ("summary", "export", "fhir"):
            assert not getattr(layer, "WRITES", False)
            before = state(run)
            layer.record(run)
            after = state(run)
            out[layer.NAME] = sorted(k for k in set(before) | set(after) if before.get(k) != after.get(k))
    return {name: out[name] for name in ("summary", "export", "fhir")}
'''


# in a process of its own: hold() replaces what draws. Prints the values given out and the ids made
IDS = """import json, secrets, sys
sys.path[:0] = [sys.argv[1], sys.argv[2]]
import still
given = still.hold(1_800_000_000.0, 1)
own = "own:" + secrets.token_hex(8)
from server import fhir_export
bundle = fhir_export.Bundle({"pid": 1, "created": 0}, None)
ids = [bundle.rid("A", own), bundle.rid("A", own), bundle.rid("B", "supply|" + own + "|x"), bundle.rid("C", "made:1", own),
       bundle.rid("A", "made:1"), bundle.rid("A", "made:1"), bundle.patient]
print(json.dumps([given.values, ids]))
"""


class Ids(frame.Temp):
    def test_an_id_made_from_a_key_that_is_or_holds_a_random_value_is_one(self):
        run = subprocess.run([sys.executable, "-I", "-B", "-c", IDS, RECORDER, ROOT], capture_output=True, text=True,
                             env=dict(os.environ, SANGUITY_DATA=self.tmp))
        self.assertEqual(run.returncode, 0, run.stderr)
        values, ids = json.loads(run.stdout)
        self.assertEqual(len(set(ids)), 7)
        self.assertEqual(values[1:], ids[:4])   # (the first is the key's own; a repeated record's "|n" among them)


class Order(unittest.TestCase):
    BUNDLE_BA = '{"url": "documents/BBBBBBBB/b.pdf"} {"url": "documents/AAAAAAAA/a.html"}'
    BUNDLE_AB = '{"url": "documents/AAAAAAAA/a.html"} {"url": "documents/BBBBBBBB/b.pdf"}'
    # (each with permissions and a date of its own, which go where their entry goes)
    A = [["documents/AAAAAAAA/a.html", "a", "0600", "2026-01-01T00:00:00"],
         ["documents/AAAAAAAA/img/p.png", "p", "0640", "2026-01-02T00:00:00"]]
    B = [["documents/BBBBBBBB/b.pdf", "b", "0644", "2026-01-03T00:00:00"]]

    def ordered(self, files, bundle):
        entries = [["bundle.json", bundle, MODE, DATE], *files, ["letters/1.html", "", MODE, DATE],
                   ["README.txt", "", MODE, DATE]]
        out, how = layer("fhir").by_mention(entries)
        self.assertEqual((out[0], out[-2:]), (entries[0], entries[-2:]))
        return out[1:-2], how

    def test_documents_the_server_wrote_by_id_go_in_the_order_the_bundle_mentions_them(self):
        a, b = self.A, self.B
        self.assertEqual(self.ordered(a + b, self.BUNDLE_BA), (b + a, "by id"))
        self.assertEqual(self.ordered(a + b, self.BUNDLE_AB), (a + b, "by id"))

    def test_another_order_than_the_ids_is_kept_and_said(self):
        a, b = self.A, self.B
        for bundle in (self.BUNDLE_BA, self.BUNDLE_AB):   # also where it is the order the bundle mentions them
            with self.subTest(bundle):
                self.assertEqual(self.ordered(b + a, bundle), (b + a, "as written"))
        apart = [a[0], b[0], a[1]]
        self.assertEqual(self.ordered(apart, self.BUNDLE_BA), (apart, "as written"))

    def test_a_document_the_bundle_never_mentions_is_loud(self):
        for files in (self.A + self.B, self.B + self.A):
            with self.assertRaisesRegex(ValueError, "never mentions"):
                self.ordered(files, '{"url": "documents/AAAAAAAA/a.html"}')

    def test_what_the_server_did_is_a_section_of_its_own(self):
        value = {"filename": "f.zip", "documents": "as written", "zip": {"entries": [["bundle.json", "{}", MODE, DATE]]}}
        self.assertEqual(layer("fhir").sections(value)["documents"], "as written")


class Unlike(frame.Temp):
    """A server that does it another way gives another recording."""

    def recordings(self, case, name, module, old, new):
        """The layer's value of the case, from this checkout and from one with old put as new in server/module."""
        code = frame.Recording.code(self)
        path = os.path.join(code, "server", module)
        with open(path, encoding="utf-8") as f:
            text = f.read()
        self.assertEqual(text.count(old), 1, old)
        with open(path, "w", encoding="utf-8") as f:
            f.write(text.replace(old, new))
        got = []
        for out, root in ((self.path("as-is"), ROOT), (self.path("changed"), code)):
            run = recorded(out, "--case", case, "--layer", name, code=root)
            self.assertEqual(run.returncode, 0, run.stderr)
            got.append(value(out, case, name))
        import compare
        self.assertNotEqual(list(compare.differences(self.path("as-is"), self.path("changed"))), [])
        return got

    def test_documents_not_sorted(self):
        one, two = self.recordings(MANY, "fhir", "fhir_export.py", "sorted(b.files.items())", "b.files.items()")
        self.assertEqual((one["documents"], two["documents"]), ("by id", "as written"))
        documents = {name.split("/")[1] for name, *_ in one["zip"]["entries"] if name.startswith("documents/")}
        self.assertGreaterEqual(len(documents), 5)

    def test_documents_sorted_the_other_way(self):
        one, two = self.recordings(MANY, "fhir", "fhir_export.py", "sorted(b.files.items())",
                                   "sorted(b.files.items(), reverse=True)")
        self.assertEqual((one["documents"], two["documents"]), ("by id", "as written"))

    def test_summary_sections_kept_in_the_order_asked(self):
        one, two = self.recordings(THREE[0], "summary", "summary.py",
                                   "wanted = [s for s, _ in sections() if s in asked]",
                                   'wanted = [s for s in opts.get("sections") or [] if s in asked]')
        offered = [x["id"] for x in one["options"]["sections"]]
        self.assertEqual(one["summary"]["sections"], offered)
        self.assertEqual(two["summary"]["sections"], offered[::-1])


class Numbers(frame.Temp):
    def test_a_real_bundles_numbers_keep_their_point(self):
        case, out = "upload/fhir/blue-button", self.path("out")
        run = recorded(out, "--case", case, "--layer", "fhir")
        self.assertEqual(run.returncode, 0, run.stderr)
        got = value(out, case, "fhir")
        bundle = contents(self, got["zip"]["entries"])["bundle.json"]
        written = re.findall(r'"value":(\d+\.0)(?=[,}])', bundle)
        self.assertIn("210.0", written)
        parts = layer("fhir").sections(got)
        kept = [n for name, part in parts.items() if name[0].isupper() and name != "README.txt"
                for n in re.findall(r'"value": (\d+\.0)(?=[,\n])', canon.dumps(part))]
        self.assertEqual(sorted(kept), sorted(written))


class Big(unittest.TestCase):
    def test_a_big_fhir_export_is_counts_and_hashes_by_resource_type(self):
        resources = ([{"resourceType": "Patient", "id": "p"}]
                     + [{"resourceType": "Observation", "valueQuantity": {"value": 2.0}, "n": n, "pad": "x" * 600}
                        for n in range(2000)])
        bundle = json.dumps({"resourceType": "Bundle", "entry": [{"resource": r} for r in resources]}, separators=(",", ":"))
        big = {"filename": "f.zip", "documents": "by id",
               "zip": {"entries": [["bundle.json", bundle, MODE, DATE], ["README.txt", "r", "0644", DATE]]}}
        fhir = layer("fhir")
        parts = fhir.sections(big)
        self.assertEqual(list(parts), ["filename", "documents", "entries", "Patient", "Observation", "bundle", "order",
                                       "README.txt"])
        self.assertEqual(parts["entries"], [["bundle.json", MODE, DATE], ["README.txt", "0644", DATE]])
        self.assertIn('"value": 2.0\n', canon.dumps(parts["Observation"]))
        short = json.loads(record.written(big, fhir.sections, False, "/nowhere"))
        counts = {name: part["count"] for name, part in short["summarised"].items()}
        self.assertEqual((counts["Patient"], counts["Observation"], counts["order"], counts["entries"]), (1, 2000, 2001, 2))
        self.assertEqual(short["summarised"]["Observation"]["sha256"],
                         hashlib.sha256(canon.dumps(parts["Observation"]).encode()).hexdigest())
        self.assertEqual(short["summarised"]["README.txt"]["sha256"], hashlib.sha256(b'"r"\n').hexdigest())
        self.assertEqual(json.loads(record.written(big, fhir.sections, True, "/nowhere")), big)

    def test_a_big_export_is_by_entry_and_by_key_of_the_records(self):
        big = {"filename": "f.zip", "zip": {"entries": [["data.json", '{"labs":[1.0,2],"events":[]}', MODE, DATE],
                                                         ["uploads/1/a", b"x", "0640", DATE],
                                                         ["uploads/1/a", b"y", MODE, "2026-01-01T00:00:00"]]}}
        parts = layer("export").sections(big)
        self.assertEqual(list(parts), ["filename", "entries", "data.json:labs", "data.json:events", "uploads/1/a",
                                       "uploads/1/a#"])
        self.assertEqual(parts["entries"], [["data.json", MODE, DATE], ["uploads/1/a", "0640", DATE],
                                            ["uploads/1/a", MODE, "2026-01-01T00:00:00"]])
        self.assertEqual((parts["uploads/1/a"], parts["uploads/1/a#"]), (b"x", b"y"))
        self.assertEqual(canon.dumps(parts["data.json:labs"]), "[\n 1.0,\n 2\n]\n")


if __name__ == "__main__":
    unittest.main()
