"""The browser check's parts each run alone (tests/browser_check.py --part NAME, a CI job each): read from its source,
without a browser. An `import` inside main() makes the name main()'s own in every part, so a part that uses a module
another part imports stops at once when run alone ("cannot access local variable 'io'", found when the parts were
cut finer). Every name main() binds only by importing it is imported in the shared code or earlier in each part that
uses it."""
import ast, os, unittest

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


if __name__ == "__main__":
    unittest.main()
