"""The reference recorder's matching layer (tools/recorder/layers/matching.py): each review an upload went through
before it was saved, with what it was made from and what came of it. The small cases (tools/recorder/cases/matching.py)
hold rules of a review, each with what it matches and what it doesn't, and a new database filled from a recorded
review's rows makes the same plan from what the importer gave.

  python3 -m pytest tests/test_recorder_matching.py
"""
import concurrent.futures, datetime, json, os, shutil, subprocess, sys, tempfile, time, traceback, unittest

from rebuild_rows import RECORDER, ROOT, fill, server_env

FIXTURES = os.path.join(ROOT, "tests", "fixtures")
SMALL = "upload/fhir/two-units"
CASES = ("corrected", "names", "possible", "resent", "units")
PATHS = [ROOT, RECORDER, os.path.join(ROOT, "tools")]


def replay(folder, work, *only):
    """(run in a process of its own) The plan of each review of the recorded case in folder, made again in a new database
    from its rows and what the importer gave, printed one a line as the layer writes it. Each review has a forked
    process of its own, on the same folder emptied. only: "labs", to make again the reviews that bring lab series."""
    with open(os.path.join(folder, "case.json"), encoding="ascii") as f:
        about = json.load(f)
    os.environ["TZ"] = about["zone"]
    time.tzset()
    server_env(work)
    sys.path[:0] = PATHS
    import canon, record, still
    with open(os.path.join(folder, "matching.json"), encoding="ascii") as f:
        reviews = json.loads(f.read().replace("<data>", work),
                             object_hook=lambda d: {k[1:] if k.startswith("~") else k: v for k, v in d.items()})
    still.hold(datetime.datetime.fromisoformat(about["instant"].replace("Z", "+00:00")).timestamp(), 2)
    from server import crossmatch, jobs, labmap, preview, unitreview
    matching = next(m for m in record.found("layers") if m.NAME == "matching")
    copy = lambda v: json.loads(json.dumps(v))   # noqa: E731

    def saved(db, pid, name, data, labs, units, answers):
        """What a save makes of the answers (jobs._save)."""
        labs = labmap.recheck(db, pid, labs)
        sent = answers.get("labs") or {}
        units = unitreview.recheck(units, data, labs)
        units = unitreview.without(units, unitreview.elsewhere((labs or {}).get("listed"), sent))
        picks = unitreview.choices(units, answers.get("units") or {})
        asked = {e["ref"] for e in labs.get("listed") or [] if e.get("asked")}
        stays = asked & (set(picks["keep"]) - set(picks["rename"]))
        names = labmap.choices(labs, {ref: t for ref, t in sent.items() if ref not in stays})
        named = labmap.apply(data, {**names, **picks["rename"]})
        dups = preview.keep(named, preview.find(db, pid, name, named), answers.get("keep") or [])
        return {"names": matching.plain(names), "units": matching.plain(picks), "find": matching.plain(dups)}

    def again(review):
        db, pid = fill(review["rows"], work)
        parsed = review["parsed"]
        name, data = parsed["importer"], copy(parsed["data"])
        given = labmap.plan(db, pid, name, data, keep=set(parsed.get("keep") or ()))
        first = copy(matching.plain(given))
        labs, units = unitreview.plan(db, pid, name, data, given)
        found = {}

        def noting(module, function):
            real = getattr(module, function)

            def noted(*a, **k):
                found[function] = out = real(*a, **k)
                return out
            setattr(module, function, noted)
        noting(preview, "find")
        noting(crossmatch, "for_preview")
        report = jobs._report(db, pid, name, data, parsed["watch"], labs, units, parsed["people"], None,
                              set(parsed["paths"]))
        plan = {"labmap": first, "labs": matching.plain(labs), "units": matching.plain(units),
                "find": matching.plain(found["find"]), "possible": matching.plain(found["for_preview"]),
                "report": {k: v for k, v in matching.plain(report).items() if k not in matching.STAMPS}}
        if "saved" in review["plan"]:
            plan["saved"] = saved(db, pid, name, copy(parsed["data"]), copy(plan["labs"]), copy(plan["units"]),
                                  review["answers"] or {})
        print(canon.dumps(plan).replace(work, "<data>").replace("\n", ""), flush=True)

    for review in reviews:
        if only and not review["parsed"]["data"].get("labs"):
            continue
        for child in os.listdir(work):
            path = os.path.join(work, child)
            shutil.rmtree(path) if os.path.isdir(path) else os.remove(path)
        for name in ("records", "keys"):
            os.makedirs(os.path.join(work, name))
        if not (child := os.fork()):
            code = 1
            try:
                again(review)
                code = 0
            except BaseException:
                traceback.print_exc()
            finally:
                os._exit(code)
        if os.waitpid(child, 0)[1]:
            print("null", flush=True)


if __name__ == "__main__" and sys.argv[1:2] == ["--replay"]:
    replay(*sys.argv[2:])
    sys.exit()

sys.path[:0] = PATHS
import compare, record   # noqa: E402


def read(path):
    with open(path, encoding="ascii") as f:
        return json.load(f)


def keys(value):
    if isinstance(value, dict):
        yield from value
        value = list(value.values())
    for item in value if isinstance(value, list) else []:
        yield from keys(item)


def recording(tmp, out, case, *args, recorder=RECORDER, code=0):
    out = os.path.join(tmp, out)
    run = subprocess.run([sys.executable, "-B", os.path.join(recorder, "record.py"), "--code", ROOT, "--fixtures",
                          FIXTURES, "--out", out, "--case", case, "--jobs", "1", "--whole", "--any-versions", *args],
                         capture_output=True, text=True, timeout=900)
    if run.returncode != code:
        raise AssertionError(run.stderr[-3000:])
    return out


def titles(said):
    return [x["title"] for x in said]


class Matching(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp(prefix="sanguity-rec-matching-")
        cls.addClassCleanup(shutil.rmtree, cls.tmp, True)
        with concurrent.futures.ThreadPoolExecutor(2) as pool:
            whole = pool.submit(recording, cls.tmp, "together", "together", "--layer", "matching")
            small = pool.submit(lambda: [recording(cls.tmp, out, "matching/*", "--layer", "matching") for out in "ab"])
            cls.together = os.path.join(whole.result(), "together")
            cls.first, cls.second = small.result()
        cls.small = {name: read(os.path.join(cls.first, "matching", name, "matching.json")) for name in CASES}
        cls.reviews = read(os.path.join(cls.together, "matching.json"))

    def every(self):
        for name, reviews in (*self.small.items(), ("together", self.reviews)):
            for number, review in enumerate(reviews):
                yield f"{name} {number}", review

    def plans(self, name):
        return [r["plan"] for r in self.small[name]]

    def answers(self, name):
        return [r["answers"] for r in self.small[name]]

    def test_every_review_has_its_four_parts(self):
        self.assertGreater(len(self.reviews), 10)
        for where, review in self.every():
            self.assertEqual(list(review), ["rows", "parsed", "answers", "plan"], where)
        imports = [len(r["rows"]["imports"]) for r in self.reviews]
        self.assertEqual(imports, sorted(imports))   # the rows as they were at each, not as the case ended
        self.assertEqual(imports[0], 0)

    def test_the_small_cases_are_recorded_whole(self):
        for name in CASES:
            self.assertLess(os.path.getsize(os.path.join(self.first, "matching", name, "matching.json")), record.LARGE,
                            name)

    def test_possibly_the_same_result(self):
        first, same, third, kept = self.plans("possible")
        offered = lambda plan: [x["name"] for x in plan["report"]["possible"]]   # noqa: E731
        self.assertEqual(offered(first), [])
        # noon and midnight are a day alone; not: another value, sixteen minutes, sixteen across offsets, another
        # comparator, a time a minute past noon, another code, a factor off
        self.assertEqual(offered(same), ["Value kept", "Minutes fifteen", "Offsets fifteen", "Comparator same", "Noon",
                                         "Midnight", "Linked", "Decided not", "Undecided", "Coded one elsewhere",
                                         "Factor exact"])
        # the linked pair's second is left out of the records, so the third source is too far from what's left
        self.assertEqual(offered(third), ["Decided not", "Undecided"])
        self.assertEqual([x["ref"] for x in same["possible"]], [x["ref"] for x in same["report"]["possible"]])
        self.assertTrue(all(x["key"] and x["other_key"] for x in same["possible"]))
        self.assertEqual(self.answers("possible")[1:], [{"same": ["m:0:0"]}, {}, {"keep": ["s:0"]}])
        self.assertIn("0", kept["find"]["points"])
        self.assertNotIn("0", kept["saved"]["find"]["points"])

    def test_sent_again_by_its_source(self):
        first, again, other, one, two = self.plans("resent")
        said = again["report"]["duplicates"]
        self.assertEqual([(x["title"], x.get("unsure", False)) for x in said["updated"]],
                         [("Made updated", False), ("Made unsure", True)])
        self.assertEqual(titles(said["older"]), ["Made older"])
        self.assertEqual(said["results"], 2)   # the one sent as it was, and the older
        # an event and a list's entry: the newer version changes it, the older doesn't
        # and what the newer one leaves out (the medicine's directions) isn't emptied
        self.assertEqual([(x["title"], [w[0] for w in x["what"]]) for x in said["changed"]["items"]],
                         [("Madeupine", ["status"]), ("Made-up ache", ["status"])])
        said = other["report"]["duplicates"]   # another server's under the same ids: added beside
        self.assertEqual((said["events"], said["results"], said["updated"], said["changed"]["n"]), (0, 0, [], 0))
        self.assertEqual((said["copies"], said["brings"]), (1, {"range": 1}))   # here already, kept for its range
        self.assertEqual((other["report"]["counts"]["events"], other["report"]["counts"]["results"]), (3, 2))
        self.assertEqual((two["report"]["duplicates"]["events"], two["report"]["counts"]["events"]), (1, 1))

    def test_series_and_lab_names(self):
        first, again, named, later = self.plans("names")
        # by its code now, in its unit only; the specimen's own only; a text that reads as the number only
        self.assertEqual(again["find"]["points"], {"0": [0], "2": [0], "3": [0]})
        self.assertEqual(named["labmap"]["auto"], {"s:0": "HDL"})   # not the one in mmol/L
        suggested = {e["name"]: [(s["name"], s["sure"]) for s in e["suggestions"]] for e in named["labs"]["listed"]}
        self.assertEqual(suggested["Beta made thing"], [("Alpha made thing", True)])   # the same LOINC code
        self.assertEqual(suggested["Gamma made thing"], [])
        self.assertEqual(suggested["Zorbin, level"], [("Zorbin level", True)])         # the same name written another way
        self.assertEqual(suggested["Free Madeupazolone"], [])   # alike, but a word tells the two tests apart
        self.assertEqual(suggested["Zorbinn level"], [("Zorbin level", False)])         # alike, not the same
        self.assertEqual(self.answers("names")[2], {"labs": {"s:6": "Vexin", "s:7": "Vexin"}})
        self.assertEqual(named["saved"]["names"], {"s:0": "HDL", "s:6": "Vexin", "s:7": "Vexin"})
        asked = {e["name"]: (e["before"], e.get("check")) for e in later["labs"]["listed"]}
        # "Quux B", with no choice remembered, is by now a series of its own: not asked about
        self.assertEqual(asked, {"Quux A": ({"target": "Vexin"}, None), "Quux C": (None, {"target": "Vexin"})})
        self.assertEqual(later["labmap"]["auto"], {"s:0": "Vexin"})

    def test_the_unit_question(self):
        first, asked, later = self.plans("units")
        by = {e["name"]: e for e in asked["units"]["asked"]}
        # not "Wibble", its code the same, nor "Mox"
        self.assertEqual(sorted(by), ["Aliasin", "Panelin", "QUIB", "Tarn", "Vex", "Zorbin"])
        self.assertTrue(by["Zorbin"]["codes"])
        self.assertTrue(by["QUIB"]["cased"])
        self.assertEqual(by["Panelin"]["panels"], ["Urinalysis", "Made panel"])
        self.assertTrue(by["Aliasin"]["may_alias"])
        self.assertEqual(by["Tarn"]["of"], [4, 5])
        self.assertEqual(by["Tarn"]["targets"], [{"name": "Otherin", "unit": "mmol/L"}])   # "another test"
        # in the chart's unit, as was said before: not asked about. A name with its unit is that test's other unit
        self.assertEqual([(e["name"], e["unit"], e["kind"]) for e in later["units"]["asked"]],
                         [("Splitin (g/L)", "g/L", "split"), ("Vex", "kIU/L", "chart")])
        self.assertEqual(len(later["units"]["ids"]), 2)   # "apart" and the same unit, both said before

    def test_what_an_export_corrects_here(self):
        _, medicines, edited, others = [plan["report"] for plan in self.plans("corrected")]
        named = lambda report: [(x["do"], x["title"]) for x in report["corrects"]["items"]]   # noqa: E731
        self.assertEqual(named(medicines), [("med_change", "Steadyol 5 mg tablet"), ("med_supply", "Steadyol 5 mg tablet"),
                                            ("rename", "Fictionamide 10 mg tablet")])
        self.assertEqual(titles(medicines["schedules"]), ["Fictionamide 10 mg tablet"])   # not Steadyol's
        # not the rename of one the profile has its own name for, nor one to the title it has
        self.assertEqual(named(edited), [("hide", "Annual physical (fictional)"), ("merge", "Second desk (fictional)"),
                                         ("date", "Clinic visit (fictional)"),
                                         ("kind_rule", "results letter (fictional)")])
        self.assertEqual(named(others), [("unit_alias", "Fictional titer"), ("same", "HGB-X"), ("refiled", "HGB-X"),
                                         ("mark", "Clinic visit (fictional)")])
        self.assertEqual([r["corrects"]["n"] for r in (medicines, edited, others)], [3, 4, 4])   # all of each named

    def made_again(self, folder, reviews, *only):
        work = os.path.realpath(tempfile.mkdtemp(prefix="work-", dir=self.tmp))
        run = subprocess.run([sys.executable, "-B", os.path.abspath(__file__), "--replay", folder, work, *only],
                             capture_output=True, text=True, timeout=900)
        self.assertEqual(run.returncode, 0, run.stderr[-3000:])
        made = [json.loads(line) for line in run.stdout.splitlines() if line.startswith(("{", "null"))]
        self.assertEqual(len(made), len(reviews), run.stderr[-3000:])
        for number, (again, review) in enumerate(zip(made, reviews)):
            with self.subTest(case=os.path.basename(folder), review=number):
                self.assertIsNotNone(again, run.stderr[-3000:])
                self.assertEqual(sorted(again), sorted(set(review["plan"])))
                for part, value in again.items():
                    self.assertEqual(value, review["plan"][part], part)

    def test_the_plan_can_be_made_again_from_the_recording(self):
        for name in CASES:
            self.made_again(os.path.join(self.first, "matching", name), self.small[name])
        labs = [r for r in self.reviews if r["parsed"]["data"].get("labs")]
        self.assertGreater(len(labs), 10)
        self.made_again(self.together, labs, "labs")

    def test_together_has_a_unit_question_and_a_possible_match(self):
        self.assertTrue([r for r in self.reviews if r["plan"]["units"]["asked"]])
        self.assertTrue([r for r in self.reviews if r["plan"]["report"]["possible"]])
        answered = [r for r in self.reviews if r["answers"] and r["answers"].get("units")]
        self.assertTrue(answered)
        self.assertTrue(answered[0]["plan"]["saved"]["units"])

    def test_no_job_id_or_time_leaks_in(self):
        for where, review in self.every():
            said = {k: review[k] for k in ("parsed", "answers", "plan")}
            with self.subTest(where):
                self.assertEqual({"stamp", "stamp_rev", "job_id", "upload_id"} & set(keys(said)), set())
                text = json.dumps(said)
                sent = [f["f"] for u in review["rows"]["uploads"] for f in u["manifest"] or []]   # random names
                self.assertEqual([name for name in sent if name in text], [])
                self.assertNotIn(self.tmp, text)

    def test_the_same_twice(self):
        self.assertEqual([str(d) for d in compare.differences(self.first, self.second)], [])

    def test_a_large_one_is_summed_up_by_review_and_part_of_the_plan(self):
        found = record.found("layers")
        layer = next(m for m in found if m.NAME == "matching")
        sections = layer.sections(self.small["units"])
        self.assertEqual([k for k in sections if k.startswith("1 ")],
                         ["1 rows", "1 parsed", "1 answers",
                          *(f"1 plan.{part}" for part in self.plans("units")[1])])


class Watching(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="sanguity-rec-matching-")
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def test_wrapping_changes_nothing(self):
        out = recording(self.tmp, "all", SMALL)
        self.assertTrue(read(os.path.join(out, *SMALL.split("/"), "matching.json")))
        for layer in ("review", "assembled"):   # recorded alone, nothing watches the import
            alone = recording(self.tmp, layer, SMALL, "--layer", layer)
            self.assertEqual([str(d) for d in compare.differences(alone, out, layer=layer) if d.layer == layer], [])

    def test_a_watch_that_fails_is_its_layers_failure_alone(self):
        other = os.path.join(self.tmp, "other")
        shutil.copytree(RECORDER, os.path.join(other, "recorder"), ignore=shutil.ignore_patterns("__pycache__"))
        shutil.copy(os.path.join(ROOT, "tools", "make_samples.py"), other)
        layers = os.path.join(other, "recorder", "layers")
        with open(os.path.join(layers, "matching.py"), encoding="utf-8") as f:
            source = f.read()
        last = 'wrap(preview, "keep", saved("find"))\n'
        self.assertIn(last, source)
        with open(os.path.join(layers, "matching.py"), "w", encoding="utf-8") as f:   # it fails with all wrapped
            f.write(source.replace(last, last + '        raise RuntimeError("made up")\n'))
        with open(os.path.join(layers, "zz_wrapped.py"), "w", encoding="utf-8") as f:
            f.write('NAME = "zz_wrapped"\n\n\ndef record(run):\n'
                    '    from server import jobs, labmap, preview, unitreview\n'
                    '    return [f.__module__ for f in (jobs.run, jobs._report, jobs.confirm, labmap.plan,\n'
                    '                                   unitreview.choices, preview.keep)]\n')
        out = recording(self.tmp, "broken", SMALL, recorder=os.path.join(other, "recorder"), code=1)
        case = os.path.join(out, *SMALL.split("/"))
        self.assertEqual(list(read(os.path.join(case, "case.json"))["failed"]), ["matching"])
        self.assertEqual(read(os.path.join(case, "matching.json")), {"~refused": ["RuntimeError", "made up"]})
        self.assertEqual(read(os.path.join(case, "zz_wrapped.json")),
                         ["server.jobs"] * 3 + ["server.labmap", "server.unitreview", "server.preview"])
        self.assertTrue(read(os.path.join(case, "review.json")))


if __name__ == "__main__":
    unittest.main()
