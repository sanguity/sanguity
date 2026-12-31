"""The reference recorder's layers for what reads the records (tools/recorder/layers/prep.py, share.py, home.py,
body.py, texts.py, charts.py, search.py) and their cases (cases/readers.py, cases/child.py): each reader has a case
that fills it, the same whatever random values were given out, an Only me item in its maker's view alone, growth with
and without its tables, and a change to any reader named by its layer."""
import concurrent.futures, os, shutil, unittest

from test_recorder_record import ROOT, recorded, value
from test_recorder_cases import Recorded
import compare

LAYERS = ("prep", "share", "home", "body", "texts", "charts", "search")
READERS, GIRL, BOY, CYCLE = "made/readers", "made/child", "made/child-boy", "made/cycle"
YOUNG = "made/child-young"
OWNERS = "A made-up question for the owner alone"
EDITORS = "A made-up question for the editor alone"


def rows(growth):
    return [r for r in growth["rows"] if r["pct"] is not None]


class Readers(Recorded):
    def one(self, name, case, layer, code=ROOT):
        out = self.path(name)
        run = recorded(out, "--case", case, "--layer", layer, code=code)
        self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
        return out

    def test_each_reader_has_a_case_that_fills_it(self):
        out = self.twice(READERS)
        prep = value(out, READERS, "prep")["people"]
        self.assertEqual([p["role"] for p in prep], ["owner", "editor"])
        owner = prep[0]
        self.assertTrue(owner["view"]["general"]["items"])
        self.assertEqual(len(owner["view"]["preps"]), 3)
        self.assertTrue(any(c["results"] and c["journal"] and c["followups"] for c in owner["candidates"].values()))
        self.assertTrue(any(owner["offers"].values()))
        self.assertTrue(any(p["rows"]["questions"] and p["rows"]["mention"] for p in owner["print"]))

        share = value(out, READERS, "share")
        made = share["made"]
        self.assertTrue(made["whole"]["insurance"])
        self.assertNotIn("insurance", made["without insurance"])
        for section in ("visits", "results", "medications", "appointments", "journal", "costs", "about"):
            self.assertTrue(made["whole"].get(section), section)
        self.assertTrue(made["ranged"]["results"])
        self.assertEqual(len(share["kept"]), 1)

        home = value(out, READERS, "home")
        self.assertTrue(home["household"][0]["appointments"])
        self.assertTrue(home["look"]["said"] or any(home["look"]["counts"].values()))
        news = {n["role"]: n for n in home["news"]}
        self.assertTrue(news["owner"]["news"]["imports"] and news["editor"]["news"]["imports"])
        self.assertTrue(news["editor"]["count"]["imports"])
        self.assertTrue(home["imports"] and home["history"])

        self.prep_branches(prep)
        self.household_branches(home)
        self.news_branches(news)
        self.share_branches(made)

        texts = value(out, READERS, "texts")
        self.assertTrue(texts["explanations"]["labs"] and texts["pages"]["pages"] and texts["offer"]["conditions"])
        self.assertFalse(texts["offer"]["child"])
        names, first = texts["explanations"]["names"], texts["first names"]
        self.assertEqual([names[name] for name in first], list(range(len(texts["explanations"]["labs"]))))
        self.assertEqual(first[98], "CD4 %")   # that entry's title, which is not its first name in order
        self.assertTrue(texts["suggestions"])

        charts = value(out, READERS, "charts")
        self.assertEqual(len(charts), 2)
        self.assertNotEqual(charts[0]["zone"], charts[1]["zone"])
        self.assertNotEqual(charts[0]["units"], charts[1]["units"])
        self.assertNotEqual(charts[0]["series"], charts[1]["series"])

        search = value(out, READERS, "search")
        found = {s["q"]: s for s in search["queries"]}
        self.assertTrue(found["resume"]["texts"] and found["resume"]["events"])
        self.assertIn("R\u00e9sum\u00e9", found["resume"]["texts"][0]["snippet"])
        self.assertTrue(any(hit for r in search["rules"] for hit in r["matches"]))
        for key in ("date", "from", "title"):
            self.assertTrue([x for x in search["suggested"] if key in x["suggest"]], key)
        self.assertIn("Maple Grove Clinic", [body.get("from") for body, _, _ in search["kept"]])
        # both documents hold the clinic's name; the one a kept rule has set it on already isn't offered it again
        self.assertEqual(sorted(x["suggest"].get("from", "") for x in search["suggested"]), ["", "Maple Grove Clinic"])

        self.assertIn("_display", str(value(out, READERS, "export")))

    def prep_branches(self, people):
        owner, editor = people
        items = [i for p in owner["view"]["preps"] for i in p["items"]]
        gone = {i.get("gone") for i in items}
        self.assertLessEqual({"No longer in the records", "Its date was changed; add it again",
                              "No longer in the journal"}, gone)
        self.assertTrue([i for i in items if (i.get("ref") or {}).get("words") and i.get("target")])
        self.assertTrue([i for i in items if i["carried_from"]])
        self.assertIn("missing", [p["status"] for p in owner["view"]["preps"]])
        self.assertTrue([i for p in editor["view"]["preps"] for i in p["items"] if "on" in (i.get("target") or {})])
        for key in ("results_more", "journal_more"):
            self.assertTrue([c for c in owner["candidates"].values() if c[key]], key)

    def household_branches(self, home):
        part = home["household"][0]
        self.assertTrue([d for d in part["doses"] if d["logged"]])
        self.assertTrue([m for m in part["asneeded"] if m["logged"]])
        self.assertTrue(part["also"])
        self.assertTrue(home["opens_first"])

    def news_branches(self, news):
        for role in ("owner", "editor"):
            got = news[role]["news"]
            self.assertTrue(got["flagged_more"] and got["imports_more"], role)
            self.assertTrue([f for f in got["flagged"] if f.get("words")], role)
            self.assertIn("settings", [f["source"] for f in got["flagged"]])

    def share_branches(self, made):
        chosen = made["chosen labs"]["results"]
        self.assertEqual(sorted(x["name"] for x in chosen), ["Glucose", "Made-up test 1"])
        self.assertLess(len(chosen), len(made["whole"]["results"]))
        self.assertTrue([x for x in made["whole"]["results"] if x.get("renamed")])
        self.assertTrue(made["whole"]["notJudged"])
        self.assertTrue([m for m in made["whole"]["medications"] if m.get("strength")])

    def test_the_young_child_reaches_the_ends_of_the_growth_charts(self):
        out = self.twice(YOUNG)
        body, texts = value(out, YOUNG, "body"), value(out, YOUNG, "texts")
        found = rows(body["growth"])
        self.assertTrue([r for r in found if r["measure"] == "bmi" and r["age"]["days"] > 730 and r["pct"] > 95])
        who = [r["pct"] for r in found if r["measure"] == "weight" and r["age"]["days"] <= 730]
        self.assertTrue(min(who) < 0.135 and max(who) > 99.865)   # beyond 3 SD either way
        said = {r["text"] for r in found}
        self.assertLessEqual({"below the 1st", "above the 99th"}, said)
        self.assertTrue(texts["offer"]["child"])
        self.assertTrue([c for c in texts["offer"]["conditions"] if c["adultOnly"]])

    def test_the_indexes_are_recorded_once_and_other_offers_as_a_hash(self):
        texts = value(self.one("cycle", CYCLE, "texts"), CYCLE, "texts")
        self.assertEqual((texts["explanations"], texts["pages"], texts["first names"]), (None, None, None))
        self.assertEqual(list(texts["offer"]), ["sha256"])
        self.assertIn("suggestions", texts)

    def test_a_childs_growth_needs_the_tables(self):
        code = self.code("tables", "growth", "")
        os.remove(os.path.join(code, "www", "js", "growth-lms.json"))
        out = self.path("out")
        run = recorded(out, "--case", GIRL, "--layer", "body", code=code)
        self.assertEqual(run.returncode, 1, run.stdout + run.stderr)
        self.assertIn("body", value(out, GIRL, "case")["failed"])
        with_them = value(self.one("body", GIRL, "body"), GIRL, "body")
        self.assertRegex(with_them["tables"], "^[0-9a-f]{64}$")

    def test_the_child_and_cycle_cases_fill_the_body_layer(self):
        for case in (GIRL, BOY):
            with self.subTest(case):
                out = self.twice(case) if case == GIRL else self.one("boy", case, "body")
                body = value(out, case, "body")
                self.assertTrue(body["page"]["hrZones"]["workouts"])
                self.assertIn("glucose_own_in", [m["key"] for m in body["page"]["metrics"]])
                weights = [r for r in body["growth"]["rows"] if r["measure"] == "weight"]
                born = "2006-03-01"
                days = {r["day"]: r["age"] for r in weights}
                self.assertEqual(days[born], None)   # before the due date
                self.assertTrue(days["2007-03-01"]["corrected"])
                self.assertTrue(days["2008-02-29"]["corrected"])    # 730 days
                self.assertFalse(days["2008-03-01"]["corrected"])   # 731
                self.assertEqual(days["2026-03-01"], None)          # 20 years
                self.assertTrue(rows(body["growth"]))
                self.assertTrue(body["growth"]["bmi"]["rows"])
        out = self.one("cycle", CYCLE, "body")
        cycle = value(out, CYCLE, "body")["cycle"]
        self.assertTrue(cycle["status"]["spans"] and cycle["summary"] and cycle["export"])

    def test_an_only_me_item_is_in_its_makers_view_alone(self):
        out = self.one("prep", READERS, "prep")
        owner, editor = value(out, READERS, "prep")["people"]
        for person, mine, theirs in ((owner, OWNERS, EDITORS), (editor, EDITORS, OWNERS)):
            self.assertIn(mine, str(person["view"]))
            self.assertIn(mine, str(person["print"]))
            self.assertNotIn(theirs, str(person))
        out = self.one("share", READERS, "share")
        for name in (OWNERS, EDITORS):
            self.assertNotIn(name, str(value(out, READERS, "share")))

    def test_growth_is_none_without_the_tables(self):
        body = value(self.one("body", GIRL, "body"), GIRL, "body")
        without = body["without tables"]
        self.assertEqual(len(without["rows"]), len(body["growth"]["rows"]))
        self.assertEqual(rows(without), [])
        self.assertEqual({r[3] for r in without["bmi"]["rows"]}, {""})
        self.assertEqual([r["age"] for r in without["rows"]], [r["age"] for r in body["growth"]["rows"]])

    def code(self, name, module, planted):
        """A copy of this checkout's server with lines put at the end of one module."""
        code = self.path("code-" + name)
        shutil.copytree(os.path.join(ROOT, "server"), os.path.join(code, "server"),
                        ignore=shutil.ignore_patterns("__pycache__"))
        for f in os.listdir(ROOT):
            if f.endswith(".json") or f == "requirements.txt":
                shutil.copy(os.path.join(ROOT, f), code)
        os.makedirs(os.path.join(code, "www", "js"))
        shutil.copy(os.path.join(ROOT, "www", "js", "growth-lms.json"), os.path.join(code, "www", "js"))
        with open(os.path.join(code, "server", module + ".py"), "a", encoding="utf-8") as f:
            f.write("\n\n" + planted)
        return code

    def test_planted_changes_are_named(self):
        plants = {
            "prep": (READERS, "visitprep", "RESULTS_MOST = 1\n"),
            "share": (READERS, "share_links", "SHORT = {**SHORT, 'results': 'planted'}\n"),
            "home": (READERS, "household", "APPOINTMENTS = 0\n"),
            "body": (GIRL, "hrzones", "ESTIMATE = 221\n"),
            "texts": (READERS, "presets", "_offer = offer\n\n\ndef offer(*a):\n    out = _offer(*a)\n"
                                          "    out['conditions'].reverse()\n    return out\n"),
            "charts": (READERS, "series", "_ready = ready\n\n\ndef ready(*a, **k):\n    return _ready(*a, **k)[::-1]\n"),
            "search": (READERS, "ocr", "_snippet = snippet\n\n\ndef snippet(text, q, width=110):\n"
                                       "    return _snippet(text, q, width)[1:]\n"),
        }
        self.assertEqual(tuple(plants), LAYERS)

        def check(layer):
            case, module, planted = plants[layer]
            as_it_is = self.one(layer + "-a", case, layer)
            changed = self.one(layer + "-b", case, layer, code=self.code(layer, module, planted))
            return [(d.case, d.layer) for d in compare.differences(as_it_is, changed)]
        with concurrent.futures.ThreadPoolExecutor(2) as pool:
            for layer, found in zip(plants, pool.map(check, plants)):
                with self.subTest(layer):
                    self.assertEqual(set(found), {(plants[layer][0], layer)})


if __name__ == "__main__":
    unittest.main()
