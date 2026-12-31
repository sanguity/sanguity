"""The comparison of two recordings (tools/recorder/compare.py): it must never say "same" when something differs, and of a
private recording it must say nothing but counts."""
import itertools, os, shutil, subprocess, sys, tempfile, unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
RECORDER = os.path.join(ROOT, "tools", "recorder")
sys.path.insert(0, RECORDER)
import canon
import compare
import record

CASE = "upload/ofx/visit"
R1, R2, R3 = "a1b2c3d4e5f60718", "0f9e8d7c6b5a4938", "77aa88bb99cc00dd"


def case_json(random=(), **more):
    return {"zone": "UTC", "instant": "2026-11-15T12:00:00Z", "files": ["a.ofx"], "choices": [],
            "random": list(random), **more}


class Recordings(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp, self.made_count = tmp.name, 0

    def recording(self, cases, made=None, random=()):
        """A recording of {case: {layer: value}}, finished, its made.json naming every layer given (None: named, not
        written). A case gets a case.json unless it names "case" itself, or is "keys"."""
        self.made_count += 1
        root = os.path.join(self.tmp, f"rec{self.made_count}")
        os.makedirs(root)
        named = {case: [x for x in layers if x != "case"] for case, layers in cases.items()}
        self.made(root, **{"cases": named, "done": True, **(made or {})})
        for case, layers in cases.items():
            for layer, value in {**({} if case == "keys" else {"case": case_json(random)}), **layers}.items():
                if value is not None:
                    self.put(root, f"{case}/{layer}.json", canon.dumps(value))
        return root

    def made(self, root, **values):
        self.put(root, "made.json", canon.dumps({"format": canon.FORMAT, **values}))

    def one(self, value, layer="assembled", random=(), made=None):
        return self.recording({CASE: {layer: value}}, made=made, random=random)

    def put(self, root, name, text):
        path = os.path.join(root, name)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8", newline="") as f:
            f.write(text)

    def copy(self, root):
        """The same recording in another folder."""
        self.made_count += 1
        return shutil.copytree(root, os.path.join(self.tmp, f"copy{self.made_count}"), symlinks=True)

    def diffs(self, a, b):
        return [(d.layer, d.path, d.kind) for d in compare.differences(a, b)]

    def values(self, a, b, **kw):
        return self.diffs(self.one(a, **kw), self.one(b, **kw))

    def run_tool(self, *args):
        p = subprocess.run([sys.executable, "-I", "-B", os.path.join(RECORDER, "compare.py"), *args],
                           capture_output=True, text=True, timeout=60)
        return p.returncode, p.stdout, p.stderr


class Label(Recordings):
    """--excuse-label: /api/me says where the code runs from, which an image and a checkout don't share."""

    def phone(self, label="a checkout", path="/api/me", method="GET", more=None):
        me = {"method": method, "path": path, "answer": {"label": label, "version": None, **(more or {})}}
        return self.recording({"phone/limits": {"requests": [{"clock": "2026-12-11T17:01:00Z"}, me]}})

    def test_the_label_of_api_me_is_excused_and_said(self):
        a, b = self.phone(), self.phone("0.4.2-dev")
        self.assertEqual(self.run_tool(a, b)[0], 1)
        code, out, err = self.run_tool(a, b, "--excuse-label")
        self.assertEqual((code, out), (0, 'excused: the label of /api/me, 1 time\nsame\n'), err)

    def test_either_way_round(self):
        self.assertEqual(self.run_tool(self.phone("0.4.2-dev"), self.phone(), "--excuse-label")[0], 0)

    def test_only_those_two_texts_are_excused(self):
        for one, two in ((True, False), (b"a checkout", b"0.4.2-dev"), ("a checkout", "0.4.3-dev"),
                         ("a checkout (abc1234)", "0.4.2-dev"), ("a checkout", ""), ("", "0.4.2-dev"),
                         ("0.4.2-dev", "0.4.2")):
            with self.subTest((one, two)):
                self.assertEqual(self.run_tool(self.phone(one), self.phone(two), "--excuse-label")[0], 1)

    def test_a_key_that_only_reads_like_the_answers_label_is_not(self):
        a, b = (self.recording({"phone/limits": {"requests": [
            {"method": "GET", "path": "/api/me", "answer.label": x, "answer": {}}]}}) for x in ("a checkout", "0.4.2-dev"))
        self.assertEqual(self.run_tool(a, b, "--excuse-label")[0], 1)

    def test_nothing_else_is(self):
        for one, two in (({}, {"label": "0.4.2-dev", "more": {"version": "0.4.2"}}),
                         ({"path": "/api/profiles"}, {"path": "/api/profiles", "label": "0.4.2-dev"}),
                         ({"method": "POST"}, {"method": "POST", "label": "0.4.2-dev"}),
                         ({}, {"label": None}),
                         ({"more": {"other": {"label": "x"}}}, {"more": {"other": {"label": "y"}}})):
            with self.subTest(two):
                self.assertEqual(self.run_tool(self.phone(**one), self.phone(**two), "--excuse-label")[0], 1)
        other = [self.one({"answer": {"label": x}}) for x in ("a", "b")]
        self.assertEqual(self.run_tool(*other, "--excuse-label")[0], 1)


class Growth(Recordings):
    """--excuse-growth: a growth percentile's last digits are the C library's erfc, and an image has another library."""

    def child(self, pct=34.70305558477589, layer="body", **more):
        return self.recording({"made/child": {layer: {"growth": {"rows": [{"pct": 50.0}, {"pct": pct, **more}]}}}})

    def excused(self, a, b):
        return self.run_tool(a, b, "--excuse-growth")

    def test_the_last_digits_are_excused_and_said(self):
        for one, two in ((34.70305558477589, 34.703055584775896), (39.087276078636016, 39.08727607863601),
                         (3.351674821760386e-08, 3.351674821760385e-08)):
            for a, b in ((one, two), (two, one)):
                with self.subTest((a, b)):
                    a, b = self.child(a), self.child(b)
                    self.assertEqual(self.run_tool(a, b)[0], 1)
                    self.assertEqual(self.excused(a, b), (0, "excused: the last digits of 1 growth percentile\nsame\n", ""))

    def test_more_than_the_last_digits_is_not(self):
        for other in (34.7030555847759 + 1e-13, 34.7, 35.0, 0.0, -34.70305558477589, 35, None, "34.703055584775896"):
            with self.subTest(other):
                self.assertEqual(self.excused(self.child(), self.child(other))[0], 1)

    def test_nothing_else_is(self):
        near = 34.703055584775896
        for a, b in ((self.child(z=34.70305558477589), self.child(z=near)),
                     (self.child(layer="page"), self.child(near, layer="page")),
                     (self.one({"growth": {"pct": 34.70305558477589}}, layer="body"),
                      self.one({"growth": {"pct": near}}, layer="body"))):
            self.assertEqual(self.excused(a, b)[0], 1)
        a, b = self.child(z="a"), self.child(near, z="b")   # beside one that is
        code, out, _ = self.excused(a, b)
        self.assertEqual(code, 1)
        self.assertIn("excused: the last digits of 1 growth percentile\n", out)


class Kinds(Recordings):
    def test_the_same_is_the_same(self):
        value = {"labs": [{"key": "k", "value": 5.0, "n": None, "set": {1, 2}, "pdf": b"x"}]}
        self.assertEqual(self.values(value, value), [])
        code, out, err = self.run_tool(self.one(value), self.one(value, made={"commit": "other"}))
        self.assertEqual((code, err), (0, ""))

    def test_each_kind(self):
        for a, b, path, kind in (
                ({"x": 1, "y": 2}, {"x": 1}, "y", "missing"),
                ({"x": 1}, {"x": 1, "y": 2}, "y", "extra"),
                ({"x": "a"}, {"x": "b"}, "x", "value"),
                ({"x": True}, {"x": False}, "x", "value"),
                ({"x": 5}, {"x": 5.0}, "x", "number"),
                ({"x": 0.0}, {"x": -0.0}, "x", "number"),
                ({"x": float("inf")}, {"x": float("nan")}, "x", "number"),
                ({"x": 1, "y": 2}, {"y": 2, "x": 1}, "", "order"),
                (["p", "q"], ["q", "p"], "", "order"),
                ({"x": 5}, {"x": "5"}, "x", "type"),
                ({"x": None}, {"x": False}, "x", "type"),
                ({"x": []}, {"x": {}}, "x", "type"),
                ({"x": b"a"}, {"x": b"b"}, "x", "value"),
                ({"x": {1, 2}}, {"x": [1, 2]}, "x", "type")):
            with self.subTest(a=a, b=b):
                self.assertEqual(self.values(a, b), [("assembled", path, kind)])

    def test_a_case_and_a_layer_on_one_side(self):
        a = self.recording({CASE: {"raw": [], "rows": []}, "demo": {"raw": []}})
        b = self.recording({CASE: {"raw": []}})
        self.assertEqual([(d.case, d.layer, d.kind) for d in compare.differences(a, b)],
                         [("demo", "", "case"), (CASE, "rows", "layer")])
        self.assertEqual([(d.case, d.kind) for d in compare.differences(b, a)],
                         [("demo", "case"), (CASE, "layer")])

    def test_a_half_written_case_is_never_the_same(self):
        whole = self.one([1])
        for half, layer in (({"case": None, "assembled": [1]}, "case"), ({"assembled": None}, "assembled")):
            with self.subTest(layer=layer):
                self.assertEqual(self.diffs(whole, self.recording({CASE: half})), [(layer, "", "layer")])
                both = [self.recording({CASE: half}) for _ in range(2)]
                self.assertEqual(self.diffs(*both), [(layer, "", "layer")])
                code, out, _ = self.run_tool(*both)
                self.assertEqual(code, 1)
                self.assertIn(f"{CASE}  {layer}  -  layer  - | -\n", out)

    def test_named_in_made_json_and_written_by_neither(self):
        both = [self.one([1], made={"cases": {CASE: ["assembled"], "demo": ["raw"]}}) for _ in range(2)]
        self.assertEqual([(d.case, d.kind) for d in compare.differences(*both)], [("demo", "case")])
        self.assertEqual([(d.case, d.kind) for d in compare.differences(*both, layer="assembled")],
                         [("demo", "case")])
        self.assertEqual(self.run_tool(*both)[0], 1)

    def test_keys_is_a_case_without_case_json(self):
        def keys(value):
            return self.recording({"keys": {"labmap.lookup": value}})
        self.assertEqual(self.diffs(keys([[["a"], "k"]]), keys([[["a"], "k"]])), [])
        self.assertEqual(self.diffs(keys([[["a"], "k"]]), keys([[["a"], "j"]])),
                         [("labmap.lookup", "[0][1]", "value")])

    def test_what_was_fed_in_differs(self):
        a = self.recording({CASE: {"raw": []}})
        b = self.recording({CASE: {"case": case_json(zone="Pacific/Auckland"), "raw": []}})
        self.assertEqual(self.diffs(a, b), [("case", "zone", "value")])

    def test_refusal(self):
        def refused(kind, words):   # (an Obj is written with its key as it is: the mark)
            return canon.Obj([("~refused", [kind, words])])
        first = refused("ValueError", "No columns")
        for other in (refused("ValueError", "No rows"), refused("KeyError", "No columns"), {"labs": []}, None):
            with self.subTest(other=other):
                for a, b in ((first, other), (other, first)):
                    self.assertEqual(self.values({"x": a}, {"x": b}, layer="read"), [("read", "x", "refusal")])
        self.assertEqual(self.values({"x": first}, {"x": first}, layer="read"), [])
        self.assertEqual(self.diffs(self.one(refused("E", R1), random=(R1,)), self.one(refused("E", R2), random=(R2,))),
                         [])

    def test_a_file_not_read_is_data(self):
        def notread(why):
            return canon.Obj([("~notread", [why, "a.csv", True])])
        self.assertEqual(self.values(notread("No columns"), notread("No rows")), [("assembled", "[0]", "value")])
        self.assertEqual(self.diffs(self.one(notread(R1), random=(R1,)), self.one(notread(R2), random=(R2,))), [])

    def test_a_removed_item_is_one_missing(self):
        for items in ([{"id": i, "v": i * 2} for i in range(6)], [{"v": i} for i in range(6)], list("abcdef"),
                      [{"date": "2026-01-01", "v": i} for i in range(6)]):
            with self.subTest(items=items):
                less = items[:2] + items[3:]
                for a, b, kind in ((items, less, "missing"), (less, items, "extra")):
                    [(_, path, got)] = self.values({"l": a}, {"l": b})
                    self.assertEqual(got, kind)
                    self.assertRegex(path, r"^l\[2[] ]")

    def test_records_are_paired_by_key_or_id(self):
        a = [{"key": "a", "v": 1}, {"key": "b", "v": 2}]
        self.assertEqual(self.values(a, [{"key": "b", "v": 3}, {"key": "a", "v": 1}]),
                         [("assembled", "", "order"), ("assembled", "[1 key=\"b\"].v", "number")])


class Random(Recordings):
    def pair(self, a, b, ra=(R1, R2), rb=(R1, R2)):
        return self.diffs(self.one(a, random=ra), self.one(b, random=rb))

    def records(self, first, second):
        return {"docs": [{"id": first, "name": "one"}, {"id": second, "name": "two"}],
                "refs": [{"of": "one", "doc": first}, {"of": "two", "doc": second}],
                "path": f"<data>/documents/{first}.pdf", "by": {first: 1, second: 2}}

    def test_given_out_in_another_order(self):
        self.assertEqual(self.pair(self.records(R1, R2), self.records(R2, R1), rb=(R2, R1)), [])
        self.assertEqual(self.pair(self.records(R1, R2), self.records(R3, R1), rb=(R1, R3)), [])

    def test_swapped_between_two_records(self):
        b = self.records(R1, R2)
        b["refs"][0]["doc"], b["refs"][1]["doc"] = R2, R1
        self.assertEqual(self.pair(self.records(R1, R2), b),
                         [("assembled", "refs[0].doc", "value"), ("assembled", "refs[1].doc", "value")])

    def test_across_layers(self):
        a = self.recording({CASE: {"rows": {"id": R1, "other": R2}, "export": [R1]}}, random=(R1, R2))
        b = self.recording({CASE: {"rows": {"id": R1, "other": R2}, "export": [R2]}}, random=(R1, R2))
        self.assertEqual(self.diffs(a, b), [("export", "[0]", "value")])
        code, out, _ = self.run_tool(a, b, "--layer", "export")
        self.assertEqual(code, 1)

    def test_one_random_value_for_two(self):
        self.assertEqual(self.pair([R1, R2], [R1, R1]), [("assembled", "[1]", "value")])
        self.assertEqual(self.pair([R1, R1], [R1, R2]), [("assembled", "[1]", "value")])

    def test_a_removed_record_with_random_ids(self):
        ids = [R1, R2, R3]
        a = [{"id": i, "v": n} for n, i in enumerate(ids)]
        self.assertEqual(self.pair(a, a[1:], ra=ids, rb=ids), [("assembled", f'[0 id="{R1}"]', "missing")])

    def test_short_or_all_digits_is_not_renumbered(self):
        for one, two in (("abc1234", "abd1234"), ("20261115", "20261116")):
            with self.subTest(one=one):
                self.assertEqual(self.pair([one], [two], ra=(one,), rb=(two,)), [("assembled", "[0]", "value")])
        self.assertEqual(self.pair(["abcd1234"], ["abce1234"], ra=("abcd1234",), rb=("abce1234",)), [])

    def test_a_literal_is_not_a_random_value(self):
        self.assertEqual(self.pair([R1], ["<r>"], ra=(R1,), rb=()), [("assembled", "[0]", "value")])
        self.assertEqual(self.pair([R1], [R1], ra=(R1,), rb=()), [("assembled", "[0]", "value")])


    def test_random_values_of_another_shape(self):
        hex32, hex8, safe32 = "0123456789abcdef" * 2, "a1b2c3d4", "Zz_-Qq9x" * 4
        for one, two in ((hex32, hex8), (hex32, safe32), (safe32, hex32), (hex8, "Zz_-Qq9x")):
            with self.subTest(one=one, two=two):
                self.assertEqual(self.pair([one], [two], ra=(one,), rb=(two,)), [("assembled", "[0]", "value")])
        for one, two in ((hex32, "f" * 32), (safe32, "Yy_-Qq9x" * 4)):
            self.assertEqual(self.pair([one], [two], ra=(one,), rb=(two,)), [])

    def test_sets_are_matched_after_what_links_them(self):
        def docs(first, second):
            return {"of": {R1, R2}, "docs": [{"name": "one", "id": first}, {"name": "two", "id": second}]}
        self.assertEqual(self.pair(docs(R1, R2), docs(R2, R1)), [])
        a = self.recording({CASE: {"raw": {R1, R2}, "export": docs(R1, R2)["docs"]}}, random=(R1, R2))
        b = self.recording({CASE: {"raw": {R1, R2}, "export": docs(R2, R1)["docs"]}}, random=(R1, R2))
        self.assertEqual(self.diffs(a, b), [])


class Lists(Recordings):
    def test_one_taken_out_beside_a_change_to_all_of_them(self):
        for named in ({"key": "glucose"}, {}):
            with self.subTest(named=named):
                a = [{**named, "date": f"2026-01-{i + 1:02}", "value": 90 + i, "unit": "mg/dL"} for i in range(20)]
                b = [{**row, "unit": "mg/dl"} for row in a[1:]]
                found = self.values(a, b)
                self.assertEqual(sorted(kind for _, _, kind in found), ["missing"] + ["value"] * 19)
                self.assertTrue(all(path.endswith(".unit") for _, path, kind in found if kind == "value"), found)

    def test_equal_items_taken_out_move_nothing(self):
        for n in (4, 5):
            for items in itertools.product("abc", repeat=n):
                for keep in itertools.product((True, False), repeat=n):
                    less = [x for x, k in zip(items, keep) if k]
                    for shape in (str, lambda x: canon.Obj([("key", "k"), ("v", x)])):
                        a, b = [list(map(shape, side)) for side in (items, less)]
                        case, found = compare._Case([], []), []
                        case.walk(canon.loads(canon.dumps(a)), canon.loads(canon.dumps(b)), "", found)
                        self.assertEqual([kind for _, kind, _, _ in found], ["missing"] * (n - len(less)),
                                         (items, keep))

    def test_a_list_too_long_to_line_up_exactly(self):
        a, b = self.one(list("abab")), self.one(list("ba"))
        with mock.patch.object(compare, "BITS", 0, create=True):
            kinds = [kind for _, _, kind in self.diffs(a, b)]
            # equal starts and ends are still taken off first
            self.assertEqual(self.values(list("abcdef"), list("abdef")), [("assembled", "[2]", "missing")])
        self.assertEqual(sorted(kinds), ["missing"] * 2 + ["order"])
        self.assertEqual([kind for _, _, kind in self.diffs(a, b)], ["missing"] * 2)

    def test_an_order_difference_names_what_moved(self):
        a = self.one([{"key": "a"}, {"key": "b"}])
        b = self.one([{"key": "b"}, {"key": "a"}])
        self.assertIn('assembled  value  order  [0 key="a"] | [1]\n', self.run_tool(a, b)[1])
        code, out, _ = self.run_tool(self.one({"x": 1, "y": 2}), self.one({"y": 2, "x": 1}))
        self.assertIn('order  [0 "x"] | [1]\n', out)


class CannotCompare(Recordings):
    def test_exit_2(self):
        good = self.one([1])
        other_format = self.one([1], made={"format": canon.FORMAT + 1})
        empty = os.path.join(self.tmp, "empty")
        os.makedirs(empty)
        cut = self.one([1])
        self.put(cut, f"{CASE}/assembled.json", "[\n 1")
        loose = self.one([1])
        self.put(loose, f"{CASE}/assembled.json", "[1]\n")
        stray = self.one([1])
        self.put(stray, f"{CASE}/notes.txt", "x")
        unlisted = self.recording({CASE: {"case": {"zone": "UTC"}, "assembled": [1]}})
        unnamed_layer = self.one([1], made={"cases": {CASE: []}})
        unnamed_case = self.one([1], made={"cases": {}})
        bad_cases = self.one([1], made={"cases": [CASE]})
        unfinished = [self.one([1], made={"done": done}) for done in (False, 1)]
        undone = self.one([1])
        self.made(undone, cases={CASE: ["assembled"]})
        no_made = self.one([1])
        os.remove(os.path.join(no_made, "made.json"))
        linked = self.one([1])
        os.symlink(os.path.join(good, "upload"), os.path.join(linked, "more"))
        for bad in (other_format, empty, unnamed_layer, unnamed_case, bad_cases, *unfinished, undone, cut, loose, stray, unlisted, no_made, linked,
                    os.path.join(self.tmp, "nowhere")):
            for args in ((good, bad), (bad, good), (bad, bad)):
                with self.subTest(args=args):
                    if args[0] == args[1] and os.path.isdir(bad):
                        args = (bad, self.copy(bad))
                    code, out, err = self.run_tool(*args)
                    self.assertEqual(code, 2, out + err)
                    self.assertNotIn("Traceback", err)

    def test_one_folder_given_twice(self):
        a = self.one([1])
        link = os.path.join(self.tmp, "link")
        os.symlink(a, link)
        for b in (a, link, a + os.sep):
            with self.subTest(b=b):
                self.assertEqual(self.run_tool(a, b)[0], 2)
                with self.assertRaises(compare.CantCompare):
                    compare.counts(a, b)

    def test_a_case_that_is_meant_to_hold_nothing(self):
        whole = self.one([1])
        for bad in (self.recording({CASE: {}}), self.recording({"keys": {}}), self.recording({})):
            for args in ((whole, bad), (bad, whole), (bad, self.copy(bad))):
                with self.subTest(args=args):
                    self.assertEqual(self.run_tool(*args)[0], 2)

    def test_a_set_not_written_as_one(self):
        for text in ('{\n "~set": [\n  2,\n  1\n ]\n}\n', '{\n "~set": 1\n}\n',
                     '[\n {\n  "~set": [\n   "b",\n   "a"\n  ]\n }\n]\n'):
            with self.subTest(text=text):
                a = self.one([1])
                self.put(a, f"{CASE}/assembled.json", text)
                self.assertEqual(self.run_tool(a, self.copy(a))[0], 2)

    def test_a_refusal_not_written_as_one(self):
        for payload in (["E", {1}], ["E"], ["E", "words", "more"], ["E", 1], "words", {"E": "words"}):
            with self.subTest(payload=payload):
                a = self.one([canon.Obj([("~refused", payload)])])
                self.assertEqual(self.run_tool(a, self.copy(a))[0], 2)

    def test_no_cases_at_all(self):
        self.assertEqual(self.run_tool(self.recording({}), self.recording({}))[0], 2)

    def test_nothing_chosen(self):
        a = self.one([1])
        b = self.copy(a)
        for args in (("--case", "demo"), ("--layer", "rows")):
            self.assertEqual(self.run_tool(a, b, *args)[0], 2)


class Printing(Recordings):
    def test_the_lines(self):
        a = self.one({"labs": [{"value": i} for i in range(8)], "one": {"id": "x7", "value": 5}})
        b = self.one({"labs": [{"value": i + 100} for i in range(8)], "one": {"id": "x7", "value": 5.0}})
        code, out, err = self.run_tool(a, b)
        self.assertEqual((code, err), (1, ""))
        self.assertIn(f"{CASE}  assembled  labs[0].value  number  0 | 100\n", out)
        self.assertNotIn("labs[5]", out)
        self.assertIn("assembled  number  9\n", out)
        self.assertIn("labs[7].value", self.run_tool(a, b, "--all")[1])

    def test_a_record_is_named(self):
        code, out, _ = self.run_tool(self.one([{"id": "x7", "value": 5}]), self.one([{"id": "x7", "value": 6}]))
        self.assertIn('[0 id="x7"].value  number  5 | 6\n', out)

    def test_long_values_show_where_they_differ(self):
        code, out, _ = self.run_tool(self.one(["a" * 500 + "LEFT"]), self.one(["a" * 500 + "RIGHT"]))
        self.assertIn("LEFT", out)
        self.assertIn("RIGHT", out)
        self.assertLess(len(out), 500)

    def test_a_closed_pipe_ends_quietly(self):
        a, b = self.one(list(range(20000))), self.one([str(i) for i in range(20000)])
        p = subprocess.Popen([sys.executable, "-I", "-B", os.path.join(RECORDER, "compare.py"), a, b, "--all"],
                             stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        p.stdout.close()
        err = p.stderr.read()
        p.stderr.close()
        self.assertEqual((p.wait(timeout=60), err), (1, b""))

    def test_control_characters_are_escaped(self):
        a = self.recording({"up\x1bload": {"assembled": {"k\x1b": "\x1b[2J"}}})
        b = self.recording({"up\x1bload": {"assembled": {"k\x1b": "\x7f"}}})
        code, out, err = self.run_tool(a, b)
        self.assertEqual(code, 1)
        self.assertNotIn("\x1b", out + err)


class Large(Recordings):
    """A layer past the limit is hashes (record.written): another seed must still compare as the same, and nothing that
    differs may."""
    W1, W2 = "1111aaaa2222bbbb", "cccc3333dddd4444"

    @staticmethod
    def value(first, second, n=1):
        return {"Patient": [{"id": first, "n": n}, {"id": second, "n": 2}], "Claim": [{"of": f"urn:{second}/{first}"}]}

    def large(self, linked, value):
        """A recording whose raw layer names the two random values, and whose export is `value`, past the limit."""
        root = self.recording({CASE: {"raw": {"a": linked[0], "b": linked[1]}, "export": None}}, random=linked)
        with mock.patch.object(record, "LARGE", 50):
            self.put(root, f"{CASE}/export.json", record.written(value, None, False, "/nowhere", list(linked)))
        return root

    def test_the_summary(self):
        with mock.patch.object(record, "LARGE", 50):
            short = canon.loads(record.written(self.value(R2, R1), None, False, "/nowhere", [R1, R2, R3]))
        short = dict(short)
        self.assertEqual(list(short), ["summarised", "sha256", "random"])
        self.assertEqual(short["random"], [R2, R1])   # in the order they appear, and only those that do

    def test_another_seed_is_the_same(self):
        a = self.large((R1, R2), self.value(R1, R2))
        b = self.large((self.W1, self.W2), self.value(self.W1, self.W2))
        self.assertEqual(self.diffs(a, b), [])

    def test_two_swapped_in_one_layer_alone(self):
        a = self.large((R1, R2), self.value(R1, R2))
        b = self.large((self.W1, self.W2), self.value(self.W2, self.W1))
        self.assertEqual({(layer, kind) for layer, _, kind in self.diffs(a, b)}, {("export", "order")})

    def test_a_changed_value(self):
        a = self.large((R1, R2), self.value(R1, R2))
        b = self.large((self.W1, self.W2), self.value(self.W1, self.W2, n=7))
        self.assertEqual({path for _, path, _ in self.diffs(a, b)}, {"summarised.Patient.sha256", "sha256"})

    def test_one_record_gone_from_a_summary_spoils_no_other_layer(self):
        def side(start, ids):
            root = self.recording({CASE: {"export": None, "fhir": [{"of": i} for i in ids[1:]]}}, random=ids)
            with mock.patch.object(record, "LARGE", 50):
                value = {"Patient": [{"id": i} for i in ids[start:]]}
                self.put(root, f"{CASE}/export.json", record.written(value, None, False, "/nowhere", ids))
            return root
        a = side(0, [f"a{n:015x}" for n in range(200)])
        b = side(1, [f"b{n:015x}" for n in range(200)])
        found = self.diffs(a, b)
        self.assertEqual({(layer, path) for layer, path, _ in found},
                         {("export", p) for p in ("summarised.Patient.count", "summarised.Patient.sha256", "sha256")})


FAILED = {"load": canon.Refused("RuntimeError", "Zebediah"), "logged": canon.Refused("Logged", "an error")}
LINE = {"logger": "sanguity.jobs", "level": "WARNING", "message": "made up", "exception": None}


class Failures(Recordings):
    def rec(self, commit="one", case=CASE, private=False, **more):
        return self.recording({case: {"case": case_json(**more), "raw": []}},
                              made={"code": {"commit": commit}, **({"private": True} if private else {})})

    def test_a_case_that_failed_is_never_the_same(self):
        good, bad = self.rec(), self.rec(failed=FAILED)
        for a, b in ((good, bad), (bad, good), (bad, self.copy(bad)), (bad, self.rec("two", failed=FAILED))):
            with self.subTest(a=a, b=b):
                code, out, err = self.run_tool(a, b)
                self.assertEqual(code, 2)
                self.assertNotIn("same", out)
                self.assertIn("1 case failed", err)
                self.assertIn(CASE, err)
                self.assertIn("load, logged", err)
        self.assertEqual(self.run_tool(bad, self.copy(bad), "--layer", "raw")[:2], (2, ""))
        self.assertEqual(self.run_tool(bad, self.copy(bad), "--case", "other/*")[0], 2)

    def two(self, failed, rows, private=False):
        """A recording of a case that may have failed and another beside it."""
        return self.recording({"a/failed": {"case": case_json(**({"failed": FAILED} if failed else {})), "raw": rows},
                               "b/other": {"raw": rows}}, made={"private": True} if private else {})

    def test_a_failed_case_hides_no_other(self):
        a, b = self.two(True, [1]), self.two(True, [2])
        code, out, err = self.run_tool(a, b)
        self.assertEqual(code, 2)
        for line in ("a/failed  raw  [0]  number", "b/other  raw  [0]  number", "raw  number  2\n"):
            self.assertIn(line, out)
        self.assertEqual(err, "can't compare: 1 case failed [case a/failed: load, logged]\n")

    def test_a_caller_that_collects_none_is_stopped(self):
        a, b = self.two(True, [1]), self.two(False, [2])
        for ask in (lambda: list(compare.differences(a, b)), lambda: compare.counts(a, b)):
            with self.assertRaisesRegex(compare.CantCompare, "1 case failed"):
                ask()
        failed = {}
        self.assertIn(("b/other", "raw"), {(d.case, d.layer) for d in compare.differences(a, b, failed=failed)})
        self.assertEqual({case: list(what) for case, what in failed.items()}, {"a/failed": ["load", "logged"]})

    def test_of_a_private_recording_only_how_many(self):
        a, b = (self.two(True, rows, private=True) for rows in ([1], [2]))
        code, out, err = self.run_tool(a, b)
        self.assertEqual(code, 2)
        self.assertNotIn("a/failed", out + err)
        self.assertIn("raw  number  2\n", out)
        self.assertEqual(err, "can't compare: 1 case failed\n")

    def test_what_was_logged(self):
        other = {**LINE, "message": "made up too"}
        a = self.rec(logged=[LINE])
        for more in ({"logged": [other]}, {}):
            with self.subTest(more=more):
                code, out, _ = self.run_tool(a, self.rec(**more))
                self.assertEqual(code, 1, out)
                self.assertIn("case  logged", out)
                code, out, err = self.run_tool(a, self.rec("two", **more))
                self.assertEqual((code, err), (0, ""))
                self.assertEqual(out, "logged differs in 1 case, not counted: the code differs\nsame\n")
        self.assertEqual(self.run_tool(a, self.rec("two", logged=[LINE]))[:2], (0, "same\n"))
        code, out, _ = self.run_tool(a, self.rec("two", logged=[other], zone="Pacific/Auckland"))
        self.assertEqual(code, 1)
        self.assertIn("zone", out)
        self.assertIn("logged differs in 1 case", out)

    def test_a_code_of_null_names_none(self):
        a = self.rec(logged=[LINE])
        for code in (None, {}):
            with self.subTest(code=code):
                b = self.recording({CASE: {"raw": []}}, made={"code": code})
                self.assertEqual(self.diffs(a, b), [("case", "logged", "missing")])
                self.assertEqual(self.diffs(b, a), [("case", "logged", "extra")])

    def test_without_a_code_named_the_log_counts(self):
        a, b = (self.one([], made={}) for _ in range(2))
        self.put(b, f"{CASE}/case.json", canon.dumps(case_json(logged=[LINE])))
        self.assertEqual(self.diffs(a, b), [("case", "logged", "extra")])


class Private(Recordings):
    PLANTED = ("Zebediah", "1931-04-17", "zeb-results")

    def private_pair(self, private_side):
        out = []
        for side, v in enumerate(("Zebediah", "1931-04-17")):
            case = "upload/zeb-results/Zebediah 1931-04-17"
            value = {v: v, "l": [{"id": v, "date": "1931-04-17", "key": "zeb-results"}]}
            root = self.recording({case: {"assembled": value, f"zeb-results {side}": [v], "rows": [v]}},
                                  made={"private": True} if side == private_side else {})
            out.append(os.rename(root, root + "-Zebediah") or root + "-Zebediah")
        return out

    def assert_silent(self, args, code):
        got, out, err = self.run_tool(*args)
        self.assertEqual(got, code, out + err)
        for word in self.PLANTED:
            self.assertNotIn(word.lower(), (out + err).lower())
        self.assertNotIn(self.tmp, out + err)
        return out

    def test_only_counts(self):
        for side in (0, 1):
            a, b = self.private_pair(side)
            for flags in ((), ("--all",), ("--layer", "assembled"), ("--case", "*")):
                with self.subTest(side=side, flags=flags):
                    out = self.assert_silent((a, b, *flags), 1)
                    for line in out.splitlines():
                        self.assertRegex(line, r"^(-|assembled|rows|other|case)  [a-z]+  \d+$")
            self.assert_silent((a, self.copy(a)), 0)

    def test_the_counts(self):
        a, b = self.private_pair(0)
        found = compare.counts(a, b)
        self.assertEqual(found[("assembled", "missing")], 1)
        self.assertNotRegex(str(found), "(?i)zeb|1931")
        self.put(a, "upload/zeb-results/Zebediah 1931-04-17/assembled.json", "Zebediah")
        with self.assertRaises(compare.CantCompare) as caught:
            compare.counts(a, b)
        self.assertEqual(caught.exception.where, [])
        self.assertNotRegex(str(caught.exception), "(?i)zeb|1931")

    def test_broken_json(self):
        for name in ("upload/zeb-results/Zebediah 1931-04-17/assembled.json",
                     "upload/zeb-results/Zebediah 1931-04-17/case.json", "made.json"):
            for text in ('{"Zebediah": "1931-04-17', '{"Zebediah": Infinity}\n', "[" * 100000, '"Zebediah"\n'):
                with self.subTest(name=name, text=text[:20]):
                    a, b = self.private_pair(1)
                    self.put(a, name, text)
                    code, out, err = self.run_tool(a, b, "--all")
                    self.assertIn(code, (1, 2))
                    for word in self.PLANTED:
                        self.assertNotIn(word, out + err)
                    self.assertNotIn(self.tmp, out + err)
                    self.assertNotIn("Traceback", err)

    def test_a_missing_folder_and_bad_arguments(self):
        a, _ = self.private_pair(0)
        self.assert_silent((a, a + "-nowhere-Zebediah"), 2)
        self.assert_silent((a, a, "Zebediah"), 2)
        self.assert_silent((a, a), 2)


if __name__ == "__main__":
    unittest.main()
