"""The reference recorder's steps and page layers (tools/recorder/layers/steps.py, page.py): what each step of putting
a profile's records together is given and leaves, and what the page is served.

  python3 -m pytest tests/test_recorder_steps.py
"""
import ast, importlib.util, json, os, sys, types, unittest, unittest.mock

import test_recorder_record as frame
from test_recorder_record import RECORDER, ROOT, recorded, tree, value
from test_recorder_exports import copy_of_recorder
import canon, compare

STEPS = ["merged", "series", "panels", "visits", "edits", "same", "apart", "costs", "catalogue", "conditions",
         "appeals", "medications", "family", "labnames", "units"]
# filled by hand (edits, same-result links, journal), documents and payments, and two uploads
PERSON, CHOICES, UPLOAD, DEMO = "made/person", "made/choices", "upload/ccda/maple-grove-ccd", "demo"
ACTING, TOGETHER = "made/steps", "together"   # ACTING: the steps that have nothing to do in the others act
CASES = (PERSON, CHOICES, UPLOAD, ACTING)
PRIVATE = ("_labIds", "_docKeys", "_docMade", "_docLinks")   # what records.assemble takes out before it gives them


def layer(name):
    spec = importlib.util.spec_from_file_location(f"recorder_test_{name}", os.path.join(RECORDER, "layers", name + ".py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _servers(module):
    """An imported module's name within server/, or None for one that isn't the server's."""
    if module == "server" or module.startswith("server."):
        return module[len("server."):]
    return module if os.path.exists(os.path.join(ROOT, "server", *module.split(".")) + ".py") else None


def _bound(node):
    """{name: "module" or "module.function" of server/} for what an import binds."""
    out = {}
    if isinstance(node, ast.ImportFrom):
        module = (node.module or "") if node.level else _servers(node.module)
        if module is not None:
            out = {a.asname or a.name: f"{module}.{a.name}".lstrip(".") for a in node.names}
    elif isinstance(node, ast.Import):
        out = {a.asname or a.name: _servers(a.name) for a in node.names if _servers(a.name) is not None}
    return out


def calls(source):
    """The server's functions records._assemble calls in this source of records.py, as "module.name"."""
    top = ast.parse(source)
    bound = {}
    for node in top.body:
        bound.update(_bound(node))
        if isinstance(node, ast.FunctionDef):
            bound[node.name] = f"records.{node.name}"
        elif isinstance(node, ast.Assign) and isinstance(node.value, ast.Attribute):   # a module's function by another name
            bound.update({t.id: f"records.{t.id}" for t in node.targets if isinstance(t, ast.Name)})
    assemble = next(n for n in top.body if isinstance(n, ast.FunctionDef) and n.name == "_assemble")
    for node in ast.walk(assemble):
        bound.update(_bound(node))
    found = set()
    for node in ast.walk(assemble):
        if isinstance(node, ast.Call):
            parts, f = [], node.func
            while isinstance(f, ast.Attribute):
                parts.insert(0, f.attr)
                f = f.value
            if not isinstance(f, ast.Name):
                continue
            parts.insert(0, f.id)
            for n in range(len(parts), 0, -1):
                if (name := ".".join(parts[:n])) in bound:
                    called = ".".join([bound[name], *parts[n:]])
                    if "." in called:
                        found.add(called)
                    break
    return found


class Steps(unittest.TestCase):
    def test_every_step_of_assembly_is_recorded(self):
        steps = layer("steps")
        with open(os.path.join(ROOT, "server", "records.py"), encoding="utf-8") as f:
            source = f.read()
        known = set(steps.STEPS) | steps.NOT_STEPS
        self.assertEqual(sorted(calls(source) - known), [], "called by _assemble and not recorded")
        self.assertEqual(sorted(known - calls(source)), [], "listed and no longer called")
        self.assertEqual(list(dict.fromkeys(steps.STEPS.values())), STEPS)
        for added in ("labmap.apply(out, {})", "from .labmap import apply\n        apply(out, {})",
                      "import labmap as lm\n        lm.apply(out, {})",
                      "from server.labmap import apply as put\n        put(out, {})",
                      "import server.labmap\n        server.labmap.apply(out, {})"):
            with self.subTest(added):
                changed = source.replace("        _panels(labs)", f"        {added}\n        _panels(labs)")
                self.assertNotEqual(changed, source)
                self.assertEqual(sorted(calls(changed) - known), ["labmap.apply"])


class Recorded(frame.Temp):
    def record(self, out, case, name="steps", **kwargs):
        run = recorded(out, "--case", case, "--layer", name, **kwargs)
        self.assertEqual(run.returncode, 0, run.stderr)
        return out

    def test_each_the_same_twice(self):
        for name in ("steps", "page"):
            for case in CASES:
                with self.subTest(name=name, case=case):
                    one = self.record(self.path("1", name, case), case, name, seed="1")
                    two = self.record(self.path("2", name, case), case, name, seed="2")
                    self.assertEqual(tree(one), tree(two))
                    self.assertLess(len(tree(one)[f"{case}/{name}.json"]), 1024 ** 2)

    def test_other_random_ids_compare_as_the_same(self):
        recorder = copy_of_recorder(self.tmp)
        path = os.path.join(recorder, "record.py")
        with open(path, encoding="utf-8") as f:
            source = f.read()
        self.assertIn("\nSEED = 1\n", source)
        with open(path, "w", encoding="utf-8") as f:
            f.write(source.replace("\nSEED = 1\n", "\nSEED = 4\n"))
        for name in ("steps", "page"):
            with self.subTest(name):
                one = self.record(self.path("one", name), CHOICES, name)
                two = self.record(self.path("two", name), CHOICES, name, recorder=recorder, seed="3")
                self.assertEqual(list(compare.differences(one, two, layer=name)), [])

    def test_one_days_documents_out_of_order_are_kept_so(self):
        server = types.SimpleNamespace(documents=None, records=None, watch_store=None)   # by_record asks it nothing
        with unittest.mock.patch.dict(sys.modules, {"server": server}):
            by_record = layer("page").by_record
        doc = lambda i, record: {"doc": i, "events": [record]}   # noqa: E731
        a, b, old = doc("a", "2"), doc("b", "1"), doc("c", "0")
        days = {"a": "2025-02-02", "b": "2025-02-02", "c": "2025-01-01"}
        self.assertEqual(by_record([a, b, old], days), ([b, a, old], "by id"))
        for wrong in ([b, a, old], [old, a, b], [a, old, b]):
            self.assertEqual(by_record(wrong, days), (wrong, "as written"))

    def test_the_last_out_is_the_assembled_layer(self):
        seen = []
        for case in CASES:
            with self.subTest(case):
                out = self.path(case)
                run = recorded(out, "--case", case)
                self.assertEqual(run.returncode, 0, run.stderr)
                got = value(out, case, "steps")
                for name, step in got.items():
                    self.assertEqual(list(step), ["in", "out"], name)
                self.assertEqual(list(got), [s for s in STEPS if s in got])
                seen += got
                last = got["units"]["out"]
                for key in PRIVATE:
                    last.pop(key, None)
                self.assertEqual(canon.dumps(last), canon.dumps(value(out, case, "assembled")))
        self.assertEqual(sorted(set(seen)), sorted(STEPS))

    def test_a_large_case_is_a_hash_for_each_step(self):
        got = value(self.record(self.path("out"), DEMO), DEMO, "steps")
        self.assertEqual(list(got), ["summarised", "sha256", "random"])
        self.assertEqual(list(got["summarised"]), [s for s in STEPS if s in got["summarised"]])
        self.assertIn("medications", got["summarised"])

    def test_together_is_written_in_full(self):
        out = self.record(self.path("out"), TOGETHER)
        got = value(out, TOGETHER, "steps")
        self.assertNotIn("summarised", got)
        self.assertEqual(list(got), [s for s in STEPS if s in got])
        self.assertEqual(list(got["units"]), ["in", "out"])
        self.assertLess(len(tree(out)[f"{TOGETHER}/steps.json"]), 1024 ** 2)

    def test_every_import_s_meta_is_given_to_merged(self):
        out = self.path("out")
        run = recorded(out, "--case", CHOICES)
        self.assertEqual(run.returncode, 0, run.stderr)
        metas = value(out, CHOICES, "steps")["merged"]["in"]["metas"]
        self.assertEqual(len(metas), len(value(out, CHOICES, "assembled")["imports"]))
        self.assertGreater(len({json.dumps(m, sort_keys=True) for m in metas}), 1)

    def test_each_step_that_can_act_does(self):
        out = self.path("out")
        run = recorded(out, "--case", ACTING)
        self.assertEqual(run.returncode, 0, run.stderr)
        got = value(out, ACTING, "steps")
        self.assertTrue(got["series"]["out"]["joined"])   # labmap.listed
        (allergy,) = got["conditions"]["out"]["problems"]
        self.assertIs(allergy["noneKnown"], True)
        labs = got["same"]["out"]["labs"]
        self.assertTrue(any(s.get("rangeFrom") for s in labs))   # crossmatch.copies
        self.assertTrue(any(s.get("txtFlags") for s in labs))   # crossmatch.word_flags
        self.assertEqual([c["billed"] for c in got["costs"]["out"]["costs"]], [None])   # records._no_huge_money
        self.assertTrue(got["medications"]["out"]["hiddenMeds"])
        self.assertTrue(got["family"]["out"]["hiddenFamily"])
        self.assertIsNone(got["family"]["out"]["familyHistory"])
        self.assertEqual(list(got["family"]["out"]), ["hiddenFamily", "familyHistory"])   # what is gone, last
        self.assertEqual(list(got["apart"]["out"]), ["details", "labs"])   # the records' order

    def test_wrapping_changes_nothing(self):
        recorder = copy_of_recorder(self.tmp)
        with open(os.path.join(recorder, "layers", "zz_state.py"), "w", encoding="utf-8") as f:
            f.write(STATE)
        for case in CASES:
            with self.subTest(case):
                out = self.path("out", case)
                run = recorded(out, "--case", case, "--layer", "zz_state", recorder=recorder)
                self.assertEqual(run.returncode, 0, run.stderr)
                self.assertEqual(value(out, case, "zz_state"),
                                 {"assembled": True, "functions": True, "database": True})

    def planted(self, case, change):
        """(the steps that differ, the Diffs) when records.py of a copy of the server is changed."""
        code = frame.Recording.code(self)
        path = os.path.join(code, "server", "records.py")
        with open(path, encoding="utf-8") as f:
            source = f.read()
        changed = change(source)
        self.assertNotEqual(source, changed)
        with open(path, "w", encoding="utf-8") as f:
            f.write(changed)
        one = self.record(self.path("true"), case)
        two = self.record(self.path("changed"), case, code=code)
        diffs = list(compare.differences(one, two, layer="steps"))
        return {d.path.split(".")[0] for d in diffs}, diffs

    def test_a_planted_change_is_named_the_sort_left_out(self):
        found, _ = self.planted(CHOICES, lambda s: s.replace(
            'events.sort(key=lambda e: str(e.get("t") or ""))', "pass"))
        self.assertIn("series", found)   # the first step after the sort that sees events

    def test_a_planted_change_is_named_a_correction_after_matching(self):
        def change(s):
            first = 'out = edits.apply(db, pid, {**out, "events": events, "details": details, "labs": labs, "costs": costs})'
            second = "out = crossmatch.apply(db, pid, out)"
            return s.replace(second, "out = edits.apply(db, pid, out)").replace(
                first, 'out = crossmatch.apply(db, pid, {**out, "events": events, "details": details, "labs": labs, '
                       '"costs": costs})')
        _, diffs = self.planted(PERSON, change)
        # the corrections and the matching act on other parts here, so what differs is where the step comes
        (order,) = [d for d in diffs if not d.path and d.kind == "order"]
        self.assertIn('"edits"', order.left)

    def test_a_planted_change_is_named_two_panels_swapped(self):
        found, _ = self.planted(CHOICES, lambda s: s.replace(
            "def _assemble(", '''def _swapped(labs):
    a = next(s for s in labs if s.get("panel"))
    b = next(s for s in labs if s.get("panel") and s["panel"] != a["panel"])
    a["panel"], b["panel"] = b["panel"], a["panel"]


def _assemble(''').replace(
            "            s[\"panel\"] = chosen.get(s.get(\"name\")) or common.lab_panel(s.get(\"name\"))\n",
            "            s[\"panel\"] = chosen.get(s.get(\"name\")) or common.lab_panel(s.get(\"name\"))\n"
            "    _swapped(labs)\n"))
        self.assertIn("panels", found)

    def test_the_page(self):
        for case in (PERSON, CHOICES):
            with self.subTest(case):
                out = self.path(case)
                run = recorded(out, "--case", case)
                self.assertEqual(run.returncode, 0, run.stderr)
                got, records = value(out, case, "page"), value(out, case, "assembled")
                self.assertEqual(list(got), ["page", "details", "documents", "journal"])
                self.assertEqual([e["id"] for e in got["page"]["events"]], [e["id"] for e in records["events"]])
                (asked, details), = got["details"]["details"].items()
                self.assertEqual(details, records["details"][asked])
                self.assertNotIn(asked, got["page"]["details"])
                self.assertTrue(got["documents"]["docs"])
                if "journal" in records or got["journal"]:
                    self.assertEqual(got["journal"]["journal"], records.get("journal", []))


# made-up layer: what recording the steps leaves other than it found
STATE = '''import canon
import record as frame

NAME = "zz_state"


def record(run):
    from server import records
    steps = next(m for m in frame.found("layers") if m.NAME == "steps")
    functions = lambda: {name: steps.target(name) for name in steps.STEPS}
    plain, before = canon.dumps(records.assemble(run.db, run.pid)), functions()
    rows = "\\\\n".join(run.db.iterdump())
    got = steps.record(run)
    last = got["units"]["out"]
    same = canon.dumps(records.assemble(run.db, run.pid)) == plain
    last = [(k, v) for k, v in canon.loads(canon.dumps(last)) if k not in ("_labIds", "_docKeys", "_docMade", "_docLinks")]
    return {"assembled": same and canon.dumps(canon.Obj(last)) == plain, "functions": functions() == before,
            "database": "\\\\n".join(run.db.iterdump()) == rows}
'''


if __name__ == "__main__":
    unittest.main()
