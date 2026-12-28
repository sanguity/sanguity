"""The browser check's parts each run alone (tests/browser_check.py --part NAME, a CI job each): read from its source,
without a browser. An `import` inside main() makes the name main()'s own in every part, so a part that uses a module
another part imports stops at once when run alone ("cannot access local variable 'io'", found when the parts were
cut finer). Every name main() binds only by importing it is imported in the shared code or earlier in each part that
uses it.

And the replay (--checks, --until, #86 of the suggestion box): which check functions it knows, the names it takes, in
their order, the close matches it offers for a name it doesn't know, the parts --until may stop in, the arguments it
calls a check with, and the stop after --until's check. Imports browser_check (Playwright installed), never starts it."""
import ast, os, shutil, sys, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SOURCE = os.path.join(ROOT, "tests", "browser_check.py")


def unbound_imports(src):
    """[(name, part, first line used)] for names main() binds only by import that a part uses before importing."""
    tree = ast.parse(src)
    parts = next(ast.literal_eval(n.value) for n in tree.body
                 if isinstance(n, ast.Assign) and getattr(n.targets[0], "id", None) == "PARTS")
    main = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "main")
    blocks = []   # (first line, last line, parts) of each try block that starts with start_part(...)
    for n in ast.walk(main):
        if isinstance(n, ast.Try) and n.body and isinstance(n.body[0], ast.Expr) and isinstance(n.body[0].value, ast.Call) \
                and getattr(n.body[0].value.func, "id", "") == "start_part":
            blocks.append((n.lineno, n.end_lineno, {a.value for a in n.body[0].value.args}))

    def runs_in(line, part):
        inner = [b for b in blocks if b[0] <= line <= b[1]]
        return not inner or part in min(inner, key=lambda b: b[1] - b[0])[2]

    imported, other_binds, loads = {}, set(), {}

    def scan(node, nested):
        for ch in ast.iter_child_nodes(node):
            inner = nested or isinstance(ch, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda, ast.ClassDef,
                                              ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp))
            if not nested and isinstance(ch, (ast.Import, ast.ImportFrom)):
                for a in ch.names:
                    imported.setdefault((a.asname or a.name).split(".")[0], []).append(ch.lineno)
            elif isinstance(ch, ast.Name):
                if isinstance(ch.ctx, ast.Load):
                    loads.setdefault(ch.id, []).append(ch.lineno)
                elif not nested:
                    other_binds.add(ch.id)
            elif not nested and isinstance(ch, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                other_binds.add(ch.name)
            scan(ch, inner)
    scan(main, False)
    found = []
    for name, at in imported.items():
        if name in other_binds:
            continue
        for part in parts:
            used = [ln for ln in loads.get(name, []) if runs_in(ln, part) and not any(b <= ln and runs_in(b, part) for b in at)]
            if used:
                found.append((name, part, min(used)))
    return found


class Parts(unittest.TestCase):
    def test_each_part_imports_what_it_uses(self):
        with open(SOURCE, encoding="utf-8") as f:
            src = f.read()
        self.assertEqual(unbound_imports(src), [], "import it at the top of browser_check.py, or in that part before its use")

    def test_it_finds_one(self):
        """(the check bites) a module used in one part and imported only in another"""
        src = '''PARTS = ("a", "b")
def main():
    try:
        start_part("a")
        import io
        io.BytesIO()
    except Skip:
        pass
    try:
        start_part("b")
        io.StringIO()
    except Skip:
        pass
'''
        self.assertEqual(unbound_imports(src), [("io", "b", 11)])
        self.assertEqual(unbound_imports(src.replace("def main():\n", "def main():\n    import io\n")), [], "imported in the shared code")



sys.path.insert(0, os.path.join(ROOT, "tests"))
import browser_check as bc   # noqa: E402  (its import makes a temporary folder, removed below)
shutil.rmtree(bc.TMP, ignore_errors=True)


class Replay(unittest.TestCase):
    def test_knows_the_check_functions_in_source_order(self):
        known = list(bc.check_functions())
        for name in ("general_security_check", "general_backups_check", "general_about_check", "oidc_check", "meds_stopped_check"):
            self.assertIn(name, known)
        for name in ("axe_check", "fresh_check", "main", "start_app", "check_line"):   # helpers, not checks main() calls with a sign-in
            self.assertNotIn(name, known)
        lines = [bc.check_functions()[n].__code__.co_firstlineno for n in known]
        self.assertEqual(lines, sorted(lines))

    def test_names_in_the_order_given(self):
        self.assertEqual(bc.select_checks(checks="oidc_check, general_about_check,oidc_check"),
                         (["oidc_check", "general_about_check", "oidc_check"], None))

    def test_unknown_name_refused_with_close_matches(self):
        with self.assertRaises(ValueError) as e:
            bc.select_checks(checks="general_about_check,general_about")
        self.assertIn("general_about", str(e.exception))
        self.assertIn("general_about_check", str(e.exception).split("general_about", 1)[1])
        with self.assertRaises(ValueError) as e:
            bc.select_checks(checks="")
        self.assertIn("no check named", str(e.exception))

    def test_until_in_a_part_that_calls_it(self):
        self.assertEqual(bc.parts_calling("general_about_check"), {"opening"})
        self.assertEqual(bc.parts_calling("oidc_check"), {"pages-5"})
        self.assertEqual(bc.parts_calling("meds_stopped_check"), {"records-3", "pages", "pages-2"})
        self.assertEqual(bc.select_checks(until="general_about_check", part="opening"), (None, "general_about_check"))
        self.assertEqual(bc.select_checks(until="oidc_check"), (None, "oidc_check"))   # a whole run, up to it
        with self.assertRaises(ValueError) as e:
            bc.select_checks(until="oidc_check", part="opening")
        self.assertIn("pages-5", str(e.exception))
        with self.assertRaises(ValueError) as e:
            bc.select_checks(until="oidc", part="pages-5")
        self.assertIn("oidc_check", str(e.exception))

    def test_checks_alone(self):
        for kw in ({"part": "opening"}, {"until": "oidc_check"}):
            with self.assertRaises(ValueError):
                bc.select_checks(checks="oidc_check", **kw)

    def test_arguments_as_main_passes_them(self):
        jar = [{"name": "sg_session", "value": "s"}, {"name": "sg_theme", "value": "dark"}]

        def browser_first(browser, base, cookies, check, db_path, pw=None):
            pass

        def check_first(check, browser, base, cookies):
            pass
        got = bc.check_args(browser_first, "CHECK", "BROWSER", "BASE", jar)
        self.assertEqual(got, {"browser": "BROWSER", "base": "BASE", "cookies": jar[:1], "check": "CHECK",
                               "db_path": os.path.join(bc.TMP, "sanguity.db")})
        self.assertEqual(bc.check_args(check_first, "CHECK", "BROWSER", "BASE", jar),
                         {"check": "CHECK", "browser": "BROWSER", "base": "BASE", "cookies": jar})

    def test_until_stops_after_its_check(self):
        calls, checked = [], []

        def fake_check(check, browser, base, cookies):
            calls.append(browser)
            return ["script error: x"]
        bc.fake_check = fake_check
        try:
            bc.stop_after("fake_check")
            self.assertFalse(bc.STOP)
            bc.start_part("records")   # (a whole run: every part runs till then)
            with self.assertRaises(bc.Skip):
                bc.fake_check(lambda name, ok, detail="": checked.append((name, ok)), "b", "u", [])
            self.assertEqual(calls, ["b"])
            self.assertEqual(checked, [("…and no script fails in fake_check", False)], "its script errors still checked")
            self.assertTrue(bc.STOP)
            with self.assertRaises(bc.Skip):
                bc.start_part("records")
        finally:
            del bc.fake_check
            bc.STOP = False


if __name__ == "__main__":
    unittest.main()
