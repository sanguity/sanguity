"""The reference recorder's other cases (tools/recorder/cases/): the files an importer turns down and the ones it takes
that are in no upload case, every upload in one profile, the demo, the ten years of --big, and some of these again in
other time zones. Each is the same recording with other random values and another hash seed, and nothing in it failed.
--big twice takes minutes and much memory, so it is only here with RECORDER_BIG=1 in the environment (recorder.yml's to
set); once, with one layer, it always is."""
import concurrent.futures, fnmatch, json, os, shutil, subprocess, sys, unittest

from test_recorder_record import FIXTURES, RECORDER, ROOT, Temp, recorded, value
sys.path.insert(0, RECORDER)
import compare, made, record   # noqa: E402

NY, AUCKLAND = "America/New_York", "Pacific/Auckland"
ZONED = ("upload/epic-mychart/willowbrook-export", "upload/fhir/portal-everything",
         "upload/apple-health/health-records", "demo")


def cases_module(name):
    record.all_cases(FIXTURES)
    return sys.modules[f"recorder_cases_{name}"]


class Recorded(Temp):
    def other_seed(self):
        """A copy of the recorder that gives out other random values: its record.py."""
        other = self.path("other-seed")
        if not os.path.isdir(other):
            shutil.copytree(RECORDER, os.path.join(other, "recorder"), ignore=shutil.ignore_patterns("__pycache__"))
            shutil.copy(os.path.join(ROOT, "tools", "make_samples.py"), other)
            script = os.path.join(other, "recorder", "record.py")
            with open(script, encoding="utf-8") as f:
                source = f.read()
            self.assertIn("\nSEED = 1\n", source)
            with open(script, "w", encoding="utf-8") as f:
                f.write(source.replace("\nSEED = 1\n", "\nSEED = 2\n"))
        return os.path.join(other, "recorder")

    def record(self, name, case, *args, **kwargs):
        out = self.path(name)
        run = recorded(out, "--case", case, "--jobs", "1", *args, **kwargs)
        self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
        return out

    def twice(self, case):
        """The cases matching, recorded twice side by side with other random values and hash seeds: the first one's
        folder."""
        other = self.other_seed()
        with concurrent.futures.ThreadPoolExecutor(2) as pool:
            one = pool.submit(self.record, "1", case, seed="1")
            two = pool.submit(self.record, "2", case, seed="2", recorder=other)
            first, second = one.result(), two.result()
        self.assertEqual([str(d) for d in compare.differences(first, second)], [])
        for one in value(first, ".", "made")["cases"]:
            about = value(first, one, "case")
            self.assertNotIn("failed", about, one)
        return first


class Fixtures(unittest.TestCase):
    def test_every_fixture_is_an_upload_case_refused_accepted_or_left_out(self):
        refused, accepted = cases_module("refused"), cases_module("accepted")
        files = []
        for folder, folders, names in os.walk(FIXTURES):
            folders[:] = [f for f in folders if f != "__pycache__"]
            files += [os.path.relpath(os.path.join(folder, n), FIXTURES).replace(os.sep, "/") for n in names]
        others = [f for f in files if not (f.startswith("importers/") and f.count("/") > 2)]   # not in a case's folder
        used = (*refused.REFUSED, *refused.ASKED)

        def matching(listed, name):
            return [k for k in listed if (name.startswith(k) if k.endswith("/") else fnmatch.fnmatchcase(name, k))]
        used = (*used, *accepted.ACCEPTED)
        for name in others:
            self.assertEqual(len(matching(used, name)) + len(matching(refused.LEFT_OUT, name)), 1,
                             f"{name}: in REFUSED, ACCEPTED or LEFT_OUT, once")
        for listed in (used, refused.LEFT_OUT):   # nothing listed that is gone
            self.assertEqual(sorted(set(listed) - {k for n in others for k in matching(listed, n)}), [])
        self.assertTrue(all(refused.LEFT_OUT.values()))


class Refused(Recorded):
    def test_the_same_twice_with_the_words_recorded(self):
        out = self.twice("refused/*")

        def saved(name):
            return value(out, f"refused/{name}", "review")["saved"]
        for name, words in (("importers/pdf-labs/scanned.pdf", "looks like a scan"),
                            ("importers/pdf-labs/unrecognised.pdf", "isn't a lab report layout"),
                            ("csv/not_labs.csv", "no column for the date"),
                            ("ccda/billion-laughs.xml", "DOCTYPE or ENTITY"),
                            ("ccda/external-entity.xml", "DOCTYPE or ENTITY"),
                            ("ocr/scan.jpg", "didn't recognise"),
                            ("ocr/quest-scan.png", "didn't recognise"),
                            ("directory/epic_brands_sample.json", "no records Sanguity can show"),
                            ("directory/oracle_millennium_sample.json", "no records Sanguity can show")):
            self.assertEqual(saved(name)["state"], "failed", name)
            self.assertIn(words, saved(name)["message"], name)
        asked = saved("csv/odd_headers.csv")
        self.assertEqual(asked["state"], "preview")
        self.assertTrue(asked["columns"])


class Accepted(Recorded):
    def test_the_same_twice_with_what_only_these_hold(self):
        out = self.twice("accepted/*")
        ids = sorted(value(out, ".", "made")["cases"])
        self.assertEqual(ids, ["accepted/apple_health", "accepted/build/mychart-20261101", "accepted/export/before-names.zip",
                               "accepted/family/family-ccda.xml", "accepted/family/family-fhir.json"])
        for case in ids:
            review = value(out, case, "review")
            self.assertEqual(review["saved"]["state"], "done", case)
            self.assertNotIn("earlier", review)   # one upload: as it was
        for case in ids[-2:]:   # family history, from C-CDA and from FHIR
            self.assertTrue(value(out, case, "raw")["familyHistory"], case)
        read = value(out, "accepted/apple_health", "read")["apple-health"]
        self.assertEqual(len(read["cycle off"]["data"]["watch"]["heights"]), 2)   # the latest of each day
        self.assertTrue(read["cycle on"]["data"]["watch"]["cycle"])
        self.assertTrue(value(out, "accepted/build/mychart-20261101", "raw")["events"])


class Together(Recorded):
    def test_the_same_twice_and_holds_every_upload(self):
        out = self.twice("together")
        uploads = [c for c in record.all_cases(FIXTURES) if c.id.startswith("upload/") and "@" not in c.id]
        rows = value(out, "together", "rows")["summarised"]
        self.assertEqual((rows["uploads"]["count"], rows["jobs"]["count"]), (len(uploads), len(uploads)))
        # one Firefly III export holds nothing the other didn't: no import of its own
        self.assertEqual(rows["imports"]["count"], len(uploads) - 1)
        about = value(out, "together", "case")
        self.assertIn({"units": {"u:2": {"choice": "together"}}}, about["choices"])   # the other unit's question, answered
        review = value(out, "together", "review")
        self.assertEqual(review["saved"]["state"], "done")
        self.assertEqual(len(review["earlier"]), len(uploads) - 1)   # every upload's reviews, not only the last one's
        self.assertTrue(all(one["reviews"] and one["saved"] for one in review["earlier"]))
        said = [r for one in review["earlier"] for r in one["reviews"] if any((r.get("duplicates") or {}).values())]
        self.assertTrue(said)   # what an import found it already had


class Demo(Recorded):
    def test_the_same_twice_and_ends_on_the_day(self):
        out = self.twice("demo")
        records = value(out, "demo", "assembled")
        days = [p[0][:10] for s in records["labs"] for p in s["pts"]]
        self.assertGreater(len(days), 100)
        self.assertLessEqual(max(days), "2026-11-15")
        self.assertGreater(max(days), "2026-09-01")


class Big(Recorded):
    def test_loads(self):
        out = self.record("1", "big", "--layer", "plans")
        self.assertNotIn("failed", value(out, "big", "case"))
        self.assertGreater(len(value(out, "big", "plans")["years"]), 5)

    @unittest.skipUnless(os.environ.get("RECORDER_BIG") == "1", "--big twice: set RECORDER_BIG=1 (recorder.yml does)")   # weakened: a new test, 1 GB and minutes: recorder.yml runs it
    def test_the_same_twice(self):
        out = self.twice("big")
        rows = value(out, "big", "rows")["summarised"]
        self.assertGreater(rows["results"]["count"], 4000)
        self.assertLess(sum(os.path.getsize(os.path.join(out, "big", n)) for n in os.listdir(os.path.join(out, "big"))),
                        3 * 1024 ** 2)


class Summarised(Recorded):
    def test_a_small_change_in_a_large_layer_is_reported(self):
        code = self.path("code")
        for name in ("server", "demo"):
            shutil.copytree(os.path.join(ROOT, name), os.path.join(code, name),
                            ignore=shutil.ignore_patterns("__pycache__"))
        for name in os.listdir(ROOT):
            if name.endswith(".json") or name == "requirements.txt":
                shutil.copy(os.path.join(ROOT, name), code)
        with open(os.path.join(code, "demo", "generate.py"), "a", encoding="utf-8") as f:
            f.write("\n\n# one full stop more in one event's title\n"
                    "import json, os, sys\n"
                    "_path = os.path.join(sys.argv[1], 'data.json')\n"
                    "with open(_path, encoding='utf-8') as _f:\n"
                    "    _data = json.load(_f)\n"
                    "_data['events'][0]['title'] += '.'\n"
                    "with open(_path, 'w', encoding='utf-8') as _f:\n"
                    "    json.dump(_data, _f)\n")
        before = self.record("before", "demo")
        after = self.record("after", "demo", code=code)
        said = [str(d) for d in compare.differences(before, after)]
        # rows is large, so only its hashes say that events changed; the others are whole
        self.assertIn("summarised", value(before, "demo", "rows"))
        self.assertTrue([d for d in said if "rows" in d and "events" in d], said)
        for layer in ("raw", "assembled", "export", "fhir"):
            self.assertTrue([d for d in said if layer in d], f"{layer}: {said}")


class Code(Temp):
    def test_the_demo_generator_is_part_of_the_code(self):
        code = self.path("code")
        for name in ("server", "demo"):
            os.makedirs(os.path.join(code, name))
        generator = os.path.join(code, "demo", "generate.py")

        def write(path, text):
            with open(path, "w", encoding="utf-8") as f:
                f.write(text)
        write(os.path.join(code, "server", "app.py"), "A = 1\n")
        write(generator, "B = 1\n")
        digest = made._code(code)["digest"]
        write(generator, "B = 2\n")
        self.assertNotEqual(made._code(code)["digest"], digest)

        def git(*args):
            subprocess.run(["git", "-C", code, "-c", "user.name=t", "-c", "user.email=t@example.org", *args],
                           check=True, capture_output=True)
        git("init", "-q")
        git("add", "-A")
        git("commit", "-qm", "made up")
        self.assertIn("commit", made._code(code))
        write(generator, "B = 3\n")
        self.assertIn("digest", made._code(code))


class Zones(Recorded):
    def test_the_same_twice_and_the_zone_gets_in(self):
        # the zoned cases, and willowbrook's in UTC to set beside its own
        first = self.twice("[ud]*@*")   # not made/…@…, which have tests of their own
        plain = self.record("utc", "upload/epic-mychart/willowbrook-export")
        self.assertEqual(sorted(value(first, ".", "made")["cases"]),
                         sorted(f"{case}@{zone}" for case in ZONED for zone in (NY, AUCKLAND)))

        def summary(out, case):
            return value(out, case, "summary")["summary"]
        willowbrook = ZONED[0]
        utc, new_york = summary(plain, willowbrook), summary(first, f"{willowbrook}@{NY}")
        self.assertEqual((utc["since"]["date"], utc["results"]["since"]), ("2026-03-09", 1))
        self.assertEqual((new_york["since"]["date"], new_york["results"]["since"]), ("2026-03-08", 4))
        for case in ZONED:   # still the 15th in New York, the 16th in Auckland
            self.assertEqual(value(first, f"{case}@{NY}", "case")["zone"], NY)
            self.assertEqual(summary(first, f"{case}@{NY}")["prepared"], "2026-11-15", case)
            self.assertEqual(summary(first, f"{case}@{AUCKLAND}")["prepared"], "2026-11-16", case)


if __name__ == "__main__":
    unittest.main()
