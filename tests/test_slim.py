#!/usr/bin/env python3
"""Tests for tools/slim.py (#1321, cold load 3a): every comment in www/js/*.js and www/css/*.css is blanked (each
comment character becomes a space, line breaks kept, trailing spaces dropped outside strings and templates), nothing else
moves, anything it can't read to its end stops it naming the file and line, and every file in www/ stays valid.

  python3 tests/test_slim.py    # needs node on the PATH for the whole-www test
"""
import os, re, shutil, subprocess, sys, tempfile, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
WWW = os.path.join(ROOT, "www")
sys.path.insert(0, ROOT)
from tools import slim   # noqa: E402
from tests import test_css_tokens, test_firm_rules   # noqa: E402


class Slim(unittest.TestCase):
    def test_a_comment_becomes_spaces_and_code_stays_in_place(self):
        self.assertEqual(
            slim.slim_js("let a = 1;   // one\nlet b = /* two */ 2;\n/* three\n   lines */ let c = 3;\n"),
            "let a = 1;\nlet b =           2;\n\n            let c = 3;\n",
        )
        self.assertEqual(
            slim.slim_css("/* head */\n.a { color: red; } /* tail */\n.b{\n  margin: 0; /* why */\n}\n"),
            "\n.a { color: red; }\n.b{\n  margin: 0;\n}\n",
        )
        # CRLF line ends are kept when a comment is at the end of a line
        self.assertEqual(slim.slim_js("let a = 1; // hi\r\nlet b = 2;\r\n"), "let a = 1;\r\nlet b = 2;\r\n")

    def test_strings_templates_and_regular_expressions_are_kept_whole(self):
        unchanged = (
            'const s = "// not a comment", t = \'/* nor this */\';\n',
            "const u = `a // b ${ x } /* c */`;\n",
            "const v = `line one   \n  ${ `in ${y}` }  \n`;\n",
            'const r = /\\/\\/x/g, q = s.replace(/[/*]/g, "");\n',
            "const w = `${/^a\\//.test(z) ? 1 : 2}`;\n",
            "const d = a / b / c;\n",
            "const d2 = (a + b) / c;\n",
            "const d3 = (a + b) /\n  c;\n",
            'const e = "one \\\n two";\n',
        )
        for src in unchanged:
            with self.subTest(src=src):
                self.assertEqual(slim.slim_js(src), src)
        self.assertEqual(slim.slim_js("f(`${ g /* c */ }`);\n"), "f(`${ g         }`);\n")

    def test_it_stops_on_what_it_cant_read(self):
        bad_js = (
            ("a();\n/* open", "line 2"),
            ('x = "open\n', "line 1"),
            ("x = `open", "line 1"),
            ("x = `${open", "line 1"),
            ("x = (/open\n);", "line 1"),
            ("if (x) /[/*]/.test(y); /* end */", "line 1"),
            ("if (x)/[/*]/.test(y); /* end */", "line 1"),
            ("a();\nif (x) /foo/.test(y);", "line 2"),
            ("const n = (a + b)/2;", "line 1"),
            ("if (x) /* c */ /a/.test(y);", "line 1"),
        )
        for src, line in bad_js:
            with self.subTest(src=src):
                with self.assertRaises(slim.SlimError) as cm:
                    slim.slim_js(src)
                self.assertIn(line, str(cm.exception))
        with self.assertRaises(slim.SlimError) as cm:
            slim.slim_css(".a/* glued */.b { color: red }")
        self.assertIn("code right against it on both sides", str(cm.exception))
        self.assertIn("line 1", str(cm.exception))
        self.assertEqual(slim.slim_css(".a /* c */.b {}"), ".a        .b {}")
        svg_url = ".a { background: url(data:image/svg+xml;utf8,/*x*/) }"
        self.assertEqual(slim.slim_css(svg_url), svg_url)

    def test_every_script_and_stylesheet_in_www(self):
        def check_positions(name, src, out):
            src_lines, out_lines = src.split("\n"), out.split("\n")
            self.assertEqual(len(out_lines), len(src_lines), name)
            for n, (sl, ol) in enumerate(zip(src_lines, out_lines), 1):
                for col, ch in enumerate(ol):
                    if ch != " ":
                        self.assertLess(col, len(sl), f"{name}:{n}:{col}")
                        self.assertEqual(ch, sl[col], f"{name}:{n}:{col}")

        def norm(code):
            return re.sub(r"\s+", " ", code).strip()

        js_dir = os.path.join(WWW, "js")
        js_names = sorted(n for n in os.listdir(js_dir) if n.endswith(".js"))
        self.assertGreater(len(js_names), 50)
        for name in js_names:
            with self.subTest(file="js/" + name):
                with open(os.path.join(js_dir, name), encoding="utf-8", newline="") as f:
                    src = f.read()
                out = slim.slim_js(src)
                check_positions("js/" + name, src, out)
                src_code, src_strings = test_firm_rules.strip_js(src)
                out_code, out_strings = test_firm_rules.strip_js(out)
                self.assertEqual(norm(out_code), norm(src_code))
                self.assertEqual(out_strings, src_strings)
                self.assertEqual([s for s in slim._spans_js(out) if s[2] == "comment"], [])

        css_dir = os.path.join(WWW, "css")
        css_names = sorted(n for n in os.listdir(css_dir) if n.endswith(".css"))
        self.assertGreater(len(css_names), 5)
        for name in css_names:
            with self.subTest(file="css/" + name):
                with open(os.path.join(css_dir, name), encoding="utf-8", newline="") as f:
                    src = f.read()
                out = slim.slim_css(src)
                check_positions("css/" + name, src, out)
                self.assertEqual(test_css_tokens.layered_rules(out), test_css_tokens.layered_rules(src))
                self.assertEqual([s for s in slim._spans_css(out) if s[2] == "comment"], [])

    @unittest.skipUnless(shutil.which("node") or os.environ.get("CI"), "needs node")   # weakened: runs on CI and wherever node is installed (same pattern as tests/test_qr.py)
    def test_every_slim_script_parses_with_node(self):
        js_dir = os.path.join(WWW, "js")
        with tempfile.TemporaryDirectory(prefix="sanguity-slim-node-") as tmp:
            for name in sorted(os.listdir(js_dir)):
                if not name.endswith(".js"):
                    continue
                with open(os.path.join(js_dir, name), encoding="utf-8", newline="") as f:
                    out = slim.slim_js(f.read())
                dest = os.path.join(tmp, name)
                with open(dest, "w", encoding="utf-8", newline="") as f:
                    f.write(out)
                r = subprocess.run(["node", "--check", dest], capture_output=True, text=True)
                self.assertEqual(r.returncode, 0, f"js/{name}: {r.stderr}")

    def test_the_command_line_rewrites_a_folder(self):
        tool = os.path.join(ROOT, "tools", "slim.py")
        with tempfile.TemporaryDirectory(prefix="sanguity-slim-cli-") as tmp:
            shutil.copytree(os.path.join(WWW, "js"), os.path.join(tmp, "js"))
            shutil.copytree(os.path.join(WWW, "css"), os.path.join(tmp, "css"))
            r = subprocess.run([sys.executable, "-I", tool, tmp], capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertRegex(r.stdout.strip(), r"^\d+ files: [\d,]+ -> [\d,]+ bytes$")
            for sub, ext, fn in (("js", ".js", slim.slim_js), ("css", ".css", slim.slim_css)):
                for name in sorted(os.listdir(os.path.join(WWW, sub))):
                    with open(os.path.join(WWW, sub, name), encoding="utf-8", newline="") as f:
                        orig = f.read()
                    with open(os.path.join(tmp, sub, name), encoding="utf-8", newline="") as f:
                        got = f.read()
                    want = fn(orig) if name.endswith(ext) else orig
                    self.assertEqual(got, want, f"{sub}/{name}")
            # growth-lms.json explicitly checked untouched
            with open(os.path.join(tmp, "js", "growth-lms.json"), "rb") as f1, \
                    open(os.path.join(WWW, "js", "growth-lms.json"), "rb") as f2:
                self.assertEqual(f1.read(), f2.read())
            bad = os.path.join(tmp, "js", "zz-bad.js")
            with open(bad, "w", encoding="utf-8") as f:
                f.write("/* open")
            r2 = subprocess.run([sys.executable, "-I", tool, tmp], capture_output=True, text=True)
            self.assertEqual(r2.returncode, 1)
            self.assertIn("js/zz-bad.js", r2.stderr)
            self.assertIn("line 1", r2.stderr)


if __name__ == "__main__":
    unittest.main(verbosity=2)
