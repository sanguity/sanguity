"""The table re_patterns (tools/pycompat_tables/re_patterns.py): the server's own patterns, which crates/pycompat's
Regex must take or say that it can't. It must be byte for byte what the tool finds in server/ today.

  python3 tests/test_table_re_patterns.py
"""
import ast, json, os, sys, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools"))
import pycompat_data

TABLE = os.path.join(ROOT, "crates", "pycompat", "tests", "data", "re_patterns.tsv")


def committed():
    with open(TABLE, "rb") as f:
        return f.read()


class RePatterns(unittest.TestCase):
    def test_the_committed_table(self):
        data = committed()
        self.assertNotIn(b"\r", data)
        self.assertTrue(data.endswith(b"\n"))
        rows = [tuple(json.loads(part) for part in line.split("\t")) for line in data.decode("ascii").splitlines()]
        self.assertGreater(len(rows), 700)
        self.assertEqual(rows, sorted(set(rows)))
        # one written as it stands, one made of another module's constant, one with a flag
        self.assertIn(("server/series.py", "", r"e([+-])0*"), rows)
        self.assertTrue(any(row[0] == "server/importers/ccda.py" and "(?a:[-+]?" in row[2] for row in rows))
        self.assertTrue(any(row[0] == "server/plainwords.py" and row[1] == "i" for row in rows))

    def test_what_the_source_says_is_read_without_running_it(self):
        import pycompat_tables.re_patterns as table
        module = object.__new__(table.Module)
        module.path, module.cache, module.values, module.assigned, module.imported = "x.py", {}, {}, {}, {}
        module.tree = ast.parse("A = 'a'\nB = f'{A}|b'\nC = [re.escape(x) for x in ('.', B)]\nD = open('x')\n")
        for node in module.tree.body:
            module._note(node)
        self.assertEqual(module.value("C"), [r"\.", r"a\|b"])
        with self.assertRaises(table.Unknown):
            module.value("D")

    def test_the_committed_table_is_what_the_tool_writes(self):
        self.assertTrue(committed() == pycompat_data.data("re_patterns"),
                        "run python3 tools/pycompat_data.py re_patterns and commit what it writes")


if __name__ == "__main__":
    unittest.main()
