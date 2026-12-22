#!/usr/bin/env python3
"""The project's firm rules, as tests (#1341): read from the source, so a new file that breaks one fails here rather
than waiting for a review to notice.

  www/js/*.js and www/sw.js, with comments gone and strings', templates' and regular expressions' text emptied: no
  markup from a string (innerHTML, outerHTML, insertAdjacentHTML, document.write, srcdoc, parseFromString,
  createContextualFragment, setHTMLUnsafe, or one of those names as a string: el["innerHTML"]), no eval or
  Function (called or not), and no string as setTimeout's or setInterval's first argument.
  server/ and watch/, by their syntax tree (ast), an import alias, a name assigned (m = p), getattr(m, "name"),
  import_module("m") and a star import followed:
  - an XML parse (ElementTree's fromstring, parse, XMLParser, iterparse and the like, expat's ParserCreate, minidom,
    sax, pulldom, lxml) only in the hardened readers XML_READERS names;
  - a pickle read (pickle.load, pickle.loads, Unpickler, shelve) only in server/sandbox.py's restricted unpickler;
  - no shell=True, os.system, os.popen, eval(), exec() or yaml anywhere.
Each rule's allowed places are a table here with a reason each, and one listed but gone fails too. Each rule has a
negative case: a line planted in a temporary copy of a real file makes its check fail.

What it can't see, read from the source as it is: a name built as the code runs, by joining strings
(el["inner" + "HTML"], getattr(pickle, "lo" + "ads")) or held in a variable (el[key], import_module(name)). The
browser's policy (no eval, script-src 'self') and the network guard (tests/netguard.py) hold some of that at run time;
review the rest.

When a review finds the same kind of bug twice, its pattern is added here (CONTRIBUTING.md says so).

  python3 tests/test_firm_rules.py
"""
import ast, glob, os, re, shutil, tempfile, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


# ------------------------------------------------------------------ www/js: no markup from strings

# name -> what it matches in a script's code (comments gone, strings', templates' and regular expressions' text emptied)
JS_RULES = {
    "innerHTML": r"\binnerHTML\b",
    "outerHTML": r"\bouterHTML\b",
    "insertAdjacentHTML": r"\binsertAdjacentHTML\b",
    "document.write": r"\bdocument\s*\.\s*write(?:ln)?\b|\bdocument\s*\[",   # document["write"] too
    "srcdoc": r"\bsrcdoc\b",
    "parseFromString": r"\bparseFromString\b",
    "createContextualFragment": r"\bcreateContextualFragment\b",
    "setHTMLUnsafe": r"\bsetHTMLUnsafe\b",
    "eval": r"(?<![\w$])eval\b",              # called, or kept to call later: (0, eval)(x), const e = eval
    "Function": r"(?<![\w$])Function\b",      # new Function, Function(x), window.Function
    "a string to setTimeout or setInterval": r"\b(?:setTimeout|setInterval)\s*\(\s*['\"`]",
}
# ... and a string whose whole text is one of these names: el["innerHTML"] = ..., Reflect.set(el, "srcdoc", ...)
JS_NAMES = ("innerHTML", "outerHTML", "insertAdjacentHTML", "srcdoc", "setHTMLUnsafe")

# (file, rule, the line's code as the check reads it) -> why it may
JS_ALLOWED = {
    ("www/js/drawer.js", "srcdoc", "f.srcdoc = `${html}`;"):
        "docFrame: a record's own HTML (a C-CDA or FHIR narrative) shown in an <iframe sandbox=\"allow-popups\">, where no "
        "script runs and the page's origin isn't its",
}

JS_KEYWORDS = {"return", "typeof", "case", "do", "else", "in", "of", "new", "delete", "void", "throw", "instanceof",
               "yield", "await"}


def strip_js(src):
    """(code, strings): src with comments gone and the text of each string, template and regular expression emptied
    (its quotes, a template's ${...} code and every line break kept), and each string's and template piece's text.
    Raises SyntaxError for a comment, string, template or regular expression that doesn't end: read wrong, the rest
    of the file would hide in it."""
    out, texts = [], []
    _js_code(src, 0, out, texts, nested=False)
    return "".join(out), texts


def _js_code(src, i, out, texts, nested):
    depth, n = 0, len(src)
    while i < n:
        c = src[i]
        if src.startswith("//", i):
            j = src.find("\n", i)
            i = n if j < 0 else j
        elif src.startswith("/*", i):
            j = src.find("*/", i + 2)
            if j < 0:
                raise SyntaxError(f"a comment at {i} doesn't end")
            out.append("\n" * src.count("\n", i, j) or " ")
            i = j + 2
        elif c in "'\"":
            j = i + 1
            while j < n and src[j] != c:
                if src[j] == "\n":
                    raise SyntaxError(f"a string at {i} doesn't end on its line")
                j += 2 if src[j] == "\\" else 1
            if j >= n:
                raise SyntaxError(f"a string at {i} doesn't end")
            texts.append(src[i + 1:j])
            out.append(c + "\n" * src.count("\n", i, j) + c)
            i = j + 1
        elif c == "`":
            out.append("`")
            i, start = i + 1, i + 1
            while True:
                if i >= n:
                    raise SyntaxError(f"a template at {start - 1} doesn't end")
                if src[i] == "\\":
                    i += 2
                elif src[i] == "`":
                    texts.append(src[start:i])
                    out.append("\n" * src.count("\n", start, i) + "`")
                    i += 1
                    break
                elif src.startswith("${", i):
                    texts.append(src[start:i])
                    out.append("\n" * src.count("\n", start, i) + "${")
                    i = start = _js_code(src, i + 2, out, texts, nested=True)
                else:
                    i += 1
        elif c == "/" and _regex_may_start(out):
            j, in_class = i + 1, False
            while True:
                if j >= n or src[j] == "\n":
                    raise SyntaxError(f"a regular expression at {i} doesn't end on its line")
                if src[j] == "\\":
                    j += 2
                    continue
                if src[j] == "[":
                    in_class = True
                elif src[j] == "]":
                    in_class = False
                elif src[j] == "/" and not in_class:
                    break
                j += 1
            j += 1
            while j < n and (src[j].isalnum() or src[j] in "_$"):
                j += 1
            out.append("/r/")
            i = j
        else:
            if nested and c == "{":
                depth += 1
            elif nested and c == "}":
                if depth == 0:
                    out.append("}")
                    return i + 1
                depth -= 1
            out.append(c)
            i += 1
    if nested:
        raise SyntaxError("a template's ${ doesn't end")
    return i


def _regex_may_start(out):
    """Whether a / here starts a regular expression rather than dividing: after an operator, an opening bracket, a
    statement's end or start, or a keyword such as return."""
    tail, k = "", len(out) - 1
    while k >= 0 and len(tail.strip()) < 12:
        tail, k = out[k] + tail, k - 1
    tail = tail.rstrip()
    if not tail or tail[-1] in "(,=:[!&|?{};+-*%<>~^}":
        return True
    word = re.search(r"[\w$]+$", tail)
    return bool(word) and word.group() in JS_KEYWORDS


def js_findings(root):
    """{(file, rule, the line's code)} for every script under root's www/js and its sw.js."""
    found = set()
    paths = sorted(glob.glob(os.path.join(root, "www", "js", "*.js"))) + [os.path.join(root, "www", "sw.js")]
    for path in paths:
        if not os.path.exists(path):
            continue
        rel = os.path.relpath(path, root).replace(os.sep, "/")
        with open(path, encoding="utf-8") as f:
            code, texts = strip_js(f.read())
        lines = code.split("\n")
        for rule, pattern in JS_RULES.items():
            for m in re.finditer(pattern, code):
                found.add((rel, rule, lines[code.count("\n", 0, m.start())].strip()))
        for t in texts:
            if t in JS_NAMES:
                found.add((rel, t, f'"{t}" as a string'))
    return found


# ------------------------------------------------------------------ server/ and watch/: XML, pickles, shells, code

XML_PARSE = tuple("xml.etree.ElementTree." + n for n in ("fromstring", "fromstringlist", "XML", "XMLID", "parse",
                                                          "iterparse", "XMLParser", "XMLPullParser",
                                                          "ElementTree(file=)", "ElementTree().parse")) + (
    "xml.parsers.expat.ParserCreate", "pyexpat.ParserCreate", "xml.dom.minidom", "xml.dom.pulldom",
    "xml.dom.expatbuilder", "xml.sax", "lxml", "xmlrpc")
XML_NOT_A_PARSE = ("xml.sax.saxutils",)   # escaping text for XML, nothing read
PICKLE_READ = tuple(f"{m}.{n}" for m in ("pickle", "_pickle") for n in ("load", "loads", "Unpickler")) + ("shelve", "dill")
SHELL_OR_CODE = ("os.system", "os.popen", "subprocess.getoutput", "subprocess.getstatusoutput",
                 "asyncio.create_subprocess_shell", "builtins.eval", "builtins.exec", "yaml", "ruamel")

# (file, function, what) -> why it may: the hardened readers (#1535, #1186)
XML_READERS = {
    ("server/importers/common.py", "refuse_xml_decls", "xml.parsers.expat.ParserCreate"):
        "an XML document's prolog read to its root element, a DOCTYPE or entity declaration refused (#1535): C-CDA's "
        "and OFX 2's",
    ("server/importers/ccda.py", "load_bytes", "xml.etree.ElementTree.XMLParser"):
        "C-CDA's reader, after _refuse (size, tags, _prolog's declarations), its tree held to MAX_TREE (_Budget)",
    ("server/importers/ccda.py", "header_org", "xml.etree.ElementTree.XMLParser"):
        "a C-CDA's header alone, after _refuse, held to HEADER_ELEMENTS and HEADER_TREE (_Header)",
    ("server/importers/_ofx.py", "read_xml", "xml.etree.ElementTree.XMLParser"):
        "OFX 2's reader, after statements()' refusals (size, common.refuse_xml_decls, tags), into _Target: no tree, the "
        "statement fields only, depth and leaf held",
    ("server/importers/apple_health.py", "stripped", "xml.parsers.expat.ParserCreate"):
        "Apple Health's export.xml rewritten as it streams: parameter entities never parsed, an entity declaration "
        "refused, what waits unwritten held to UNWRITTEN",
    ("server/importers/apple_health.py", "_stream", "xml.etree.ElementTree.iterparse"):
        "Apple Health's export.xml streamed from parse()'s _Guarded reader, which refuses \"<!ENTITY\" before the parser "
        "sees it, each element cleared once read",
    ("server/offsite_s3.py", "_xml", "xml.parsers.expat.ParserCreate"):
        "an S3 answer of at most XML_MOST bytes, a DOCTYPE or ENTITY refused (_Unreadable), into (path, text) pairs: no "
        "tree (offsite 3, #156)",
    ("server/offsite_webdav.py", "_safe_xml_tree", "xml.parsers.expat.ParserCreate"):
        "a WebDAV answer of at most XML_MOST bytes read once for its declarations: a DOCTYPE, entity or notation refused "
        "(_Unreadable) (offsite 7, #156)",
    ("server/offsite_webdav.py", "_safe_xml_tree", "xml.etree.ElementTree.fromstring"):
        "the same bytes, only after that read refused nothing, into a tree (offsite 7, #156)",
}
# ... the restricted unpickler
PICKLE_READERS = {
    ("server/sandbox.py", "_Plain", "pickle.Unpickler"):
        "what the importers' child process sends back: plain values and sandbox.VALUES only, any other class refused",
}
# ... and no shell, no code run from a string, no YAML: none
SHELL_OR_CODE_ALLOWED = {}

XML, PICKLE, SHELL = "an XML parse", "a pickle read", "a shell, eval, exec or yaml"
PY_RULES = {   # rule -> (what it forbids, its table); and SHELL: a call's shell= anything but False
    XML: (XML_PARSE, XML_READERS),
    PICKLE: (PICKLE_READ, PICKLE_READERS),
    SHELL: (SHELL_OR_CODE, SHELL_OR_CODE_ALLOWED),
}
BUILTINS = {"eval", "exec", "getattr", "__import__"}
ET_TREE = "xml.etree.ElementTree.ElementTree"


def _text(node):
    return node.value if isinstance(node, ast.Constant) and isinstance(node.value, str) else None


def _is(name, forbidden):
    return any(name == p or name.startswith(p + ".") for p in forbidden)


def _rule_of(name):
    if _is(name, XML_NOT_A_PARSE):
        return None
    return next((rule for rule, (forbidden, _) in PY_RULES.items() if _is(name, forbidden)), None)


class _Reader:
    """One module's syntax tree, each forbidden name it imports or uses found with the function (or class) it's in."""

    def __init__(self, rel, src):
        self.rel, self.found = rel, set()
        tree = ast.parse(src, rel)
        self.names = {}   # a name bound by an import, anywhere in the module -> what it is
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for a in node.names:
                    self.names[a.asname or a.name.split(".")[0]] = a.name if a.asname else a.name.split(".")[0]
            elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                for a in node.names:
                    self.names[a.asname or a.name] = f"{node.module}.{a.name}"
        for _ in range(3):   # ... and by an assignment to a name, a chain of them too: p = __import__("pickle"); m = p
            for node in ast.walk(tree):
                target = node.targets if isinstance(node, ast.Assign) else [node.target] \
                    if isinstance(node, ast.AnnAssign) and node.value is not None else []
                if len(target) == 1 and isinstance(target[0], ast.Name) and target[0].id not in self.names:
                    name = self.resolve(node.value)
                    if name:
                        self.names[target[0].id] = name
        self.visit(tree, "<module>")

    def resolve(self, node):
        """What an expression names, as a dotted name from its module (an alias, getattr with a name written out and
        import_module("...") followed), or None."""
        if isinstance(node, ast.Name):
            name = self.names.get(node.id) or ("builtins." + node.id if node.id in BUILTINS else None)
        elif isinstance(node, ast.Attribute):
            base = self.resolve(node.value)
            name = base and f"{base}.{node.attr}"
        elif isinstance(node, ast.Call):
            fn, args = self.resolve(node.func), node.args
            if fn == ET_TREE:   # an ElementTree: given a file, it parses it; else what it does is its method's
                name = ET_TREE + ("(file=)" if len(args) > 1 or any(k.arg == "file" for k in node.keywords) else "()")
            elif fn in ("importlib.import_module", "builtins.__import__") and args and _text(args[0]) is not None:
                name = _text(args[0])
            elif fn == "builtins.getattr" and len(args) >= 2 and _text(args[1]) is not None:
                base = self.resolve(args[0])
                name = base and f"{base}.{_text(args[1])}"
            else:
                return None
        else:
            return None
        return name and name.replace("xml.etree.cElementTree", "xml.etree.ElementTree")

    def add(self, scope, name, rule=None):
        rule = rule or _rule_of(name)
        if rule:
            self.found.add((rule, (self.rel, scope, name)))

    def visit(self, node, scope):
        for child in ast.iter_child_nodes(node):
            s = scope
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                s = child.name if scope == "<module>" else f"{scope}.{child.name}"
            if isinstance(child, ast.Import):
                for a in child.names:
                    self.add(s, a.name)
            elif isinstance(child, ast.ImportFrom) and child.level == 0 and child.module:
                for a in child.names:
                    if a.name != "*":
                        self.add(s, f"{child.module}.{a.name}")
                        continue
                    rule = next((r for r, (forbidden, _) in PY_RULES.items()   # every name of a module with one
                                 if any(_is(f, (child.module,)) for f in forbidden)), None)
                    if rule:
                        self.add(s, child.module + ".*", rule)
            if isinstance(child, ast.Call):
                for k in child.keywords:   # shell=anything but False, or **{"shell": ...}
                    if k.arg == "shell" and not (isinstance(k.value, ast.Constant) and k.value.value is False) or \
                            k.arg is None and isinstance(k.value, ast.Dict) and any(
                                isinstance(key, ast.Constant) and key.value == "shell" for key in k.value.keys):
                        self.add(s, "shell=", SHELL)
                if self.resolve(child.func) == "builtins.getattr" and len(child.args) >= 2 and not (
                        isinstance(child.args[1], ast.Constant)):   # getattr(os, name): any of the module's names
                    base = self.resolve(child.args[0])
                    rule = base and next((r for r, (forbidden, _) in PY_RULES.items()
                                          if any(f.startswith(base + ".") for f in forbidden)), None)
                    if rule:
                        self.add(s, f"getattr({base}, ...)", rule)
            name = self.resolve(child) if isinstance(child, (ast.Name, ast.Attribute, ast.Call)) else None
            if name:
                self.add(s, name)
                if not isinstance(child, ast.Call):
                    continue   # (xml.sax.saxutils.escape: not xml.sax as well)
            self.visit(child, s)


def py_findings(root):
    """{rule: {(file, function, what)}} for every module under root's server/ and watch/."""
    found = {rule: set() for rule in PY_RULES}
    for top in ("server", "watch"):
        for folder, dirs, files in os.walk(os.path.join(root, top)):
            dirs[:] = [d for d in dirs if d != "__pycache__"]
            for f in sorted(files):
                if not f.endswith(".py"):
                    continue
                path = os.path.join(folder, f)
                rel = os.path.relpath(path, root).replace(os.sep, "/")
                with open(path, encoding="utf-8") as fh:
                    for rule, item in _Reader(rel, fh.read()).found:
                        found[rule].add(item)
    return found


def _planted(rel, line, *, replace=None):
    """A temporary root holding a copy of the real file rel, line appended (or, with replace, put in its place)."""
    tmp = tempfile.mkdtemp(prefix="sanguity-firm-rules-")
    dest = os.path.join(tmp, rel)
    os.makedirs(os.path.dirname(dest))
    shutil.copy(os.path.join(ROOT, rel), dest)
    with open(dest, encoding="utf-8") as f:
        src = f.read()
    with open(dest, "w", encoding="utf-8") as f:
        f.write(src.replace(replace, line, 1) if replace else src + "\n" + line + "\n")
    return tmp


class MarkupFromStrings(unittest.TestCase):
    def test_no_markup_from_a_string_in_the_pages_scripts(self):
        found = js_findings(ROOT)
        self.assertEqual(sorted(found - set(JS_ALLOWED)), [],
                         "build markup with el() and textContent, never from a string, and run no code from one")
        self.assertEqual(sorted(set(JS_ALLOWED) - found), [], "listed in JS_ALLOWED but gone: take it off")

    def test_every_script_is_read_to_its_end(self):
        """Read wrong (a division taken for a regular expression, say), part of a file would hide in a string: every
        script's code keeps its lines and its brackets in pairs, and a line planted at its end is found."""
        scripts = sorted(glob.glob(os.path.join(ROOT, "www", "js", "*.js"))) + [os.path.join(ROOT, "www", "sw.js")]
        self.assertGreater(len(scripts), 50)
        for path in scripts:
            with open(path, encoding="utf-8") as f:
                src = f.read()
            code, _ = strip_js(src)
            self.assertEqual(code.count("\n"), src.count("\n"), path)
            self.assertEqual([code.count(a) - code.count(b) for a, b in ("{}", "()", "[]")], [0, 0, 0], path)
            self.assertRegex(strip_js(src + "\nx.innerHTML = y;\n")[0], r"\nx\.innerHTML = y;\n$", path)

    def test_a_planted_line_fails_it(self):
        for line, rule in (("box.innerHTML = name;", "innerHTML"), ("row.outerHTML = `<b>${x}</b>`;", "outerHTML"),
                           ("list.insertAdjacentHTML('beforeend', x);", "insertAdjacentHTML"),
                           ("document.write(x);", "document.write"), ("document . writeln(x);", "document.write"),
                           ("frame.srcdoc = x;", "srcdoc"), ("el('iframe', {srcdoc: x});", "srcdoc"),
                           ("new DOMParser().parseFromString(x, 'text/html');", "parseFromString"),
                           ("document.createRange().createContextualFragment(x);", "createContextualFragment"),
                           ("box.setHTMLUnsafe(x);", "setHTMLUnsafe"), ("const v = eval(x);", "eval"),
                           ("window.eval(x);", "eval"), ("(0, eval)(x);", "eval"), ("const e = eval;", "eval"),
                           ("const f = new Function('a', x);", "Function"), ("const f = Function(x);", "Function"),
                           ("window.Function(x);", "Function"), ("new window.Function(x);", "Function"),
                           ("document['write'](x);", "document.write"),
                           ("setTimeout('go()', 10);", "a string to setTimeout or setInterval"),
                           ("setInterval(`tick(${n})`, 10);", "a string to setTimeout or setInterval"),
                           ('box["innerHTML"] = x;', "innerHTML"), ("Reflect.set(f, 'srcdoc', x);", "srcdoc")):
            with self.subTest(line):
                tmp = _planted("www/js/latest.js", line)
                try:
                    bad = js_findings(tmp) - set(JS_ALLOWED)
                finally:
                    shutil.rmtree(tmp)
                self.assertIn(rule, {r for _, r, _ in bad})

    def test_words_in_comments_strings_and_regular_expressions_are_only_words(self):
        for line in ("// nothing goes into innerHTML", "/* eval(x) */", "const s = 'setTimeout(\"x\")';",
                     "const t = `innerHTML ${a / 2} document.write`;", "const r = /innerHTML|eval\\(/g;",
                     "const q = a / b / c; // innerHTML", "if (x) return /srcdoc/.test(y);",
                     "setTimeout(go, 10); setInterval(() => tick(), 10);", "const said = 'innerHTML is never used';"):
            with self.subTest(line):
                tmp = _planted("www/js/latest.js", line)
                try:
                    self.assertEqual(sorted(js_findings(tmp) - set(JS_ALLOWED)), [])
                finally:
                    shutil.rmtree(tmp)


class HardenedReaders(unittest.TestCase):
    def check(self, rule):
        found = py_findings(ROOT)[rule]
        table = PY_RULES[rule][1]
        return sorted(found - set(table)), sorted(set(table) - found)

    def test_xml_only_in_the_hardened_readers(self):
        outside, gone = self.check(XML)
        self.assertEqual(outside, [], "parse XML only through ccda.load_bytes or apple_health's readers (XML_READERS)")
        self.assertEqual(gone, [], "listed in XML_READERS but gone: take it off")

    def test_pickles_only_through_the_sandboxs_unpickler(self):
        outside, gone = self.check(PICKLE)
        self.assertEqual(outside, [], "read a pickle only through server/sandbox.py's restricted unpickler")
        self.assertEqual(gone, [], "listed in PICKLE_READERS but gone: take it off")

    def test_no_shell_no_code_from_strings_no_yaml(self):
        outside, gone = self.check(SHELL)
        self.assertEqual(outside, [], "no shell=True, os.system, os.popen, eval, exec or yaml: run a list of arguments, read JSON")
        self.assertEqual(gone, [])

    def test_a_planted_line_fails_it(self):
        """In a module that may not, by the name, an alias, getattr or import_module; and in an allowed reader's own
        module, outside the reader."""
        fhir = "server/importers/fhir.py"
        for rel, line, rule in (
                (fhir, "import xml.etree.ElementTree as ET\ndef planted(b):\n    return ET.fromstring(b)", XML),
                (fhir, "from xml.etree.ElementTree import fromstring as fs\ndef planted(b):\n    return fs(b)", XML),
                (fhir, "from xml.etree import ElementTree\nx = getattr(ElementTree, 'parse')", XML),
                (fhir, "import importlib\nx = importlib.import_module('xml.etree.ElementTree').iterparse", XML),
                (fhir, "from xml.parsers import expat as e\np = e.ParserCreate()", XML),
                (fhir, "import xml.dom.minidom", XML), (fhir, "from xml.dom import pulldom", XML),
                (fhir, "from xml import sax\nsax.parseString(b'', None)", XML),
                (fhir, "import xml.etree.ElementTree as ET\nt = ET.ElementTree(file='x')", XML),
                (fhir, "import xml.etree.ElementTree as ET\nt = ET.ElementTree()\nt.parse('x')", XML),
                (fhir, "import importlib\nm = importlib.import_module('xml.etree.ElementTree')\nr = m.fromstring(b'')", XML),
                (fhir, "from xml.etree.ElementTree import *", XML),
                ("server/importers/ccda.py", "def planted(raw):\n    return ET.fromstring(raw)", XML),
                ("server/importers/apple_health.py", "def planted(f):\n    return ET.parse(f)", XML),
                ("watch/receiver.py", "import xml.etree.ElementTree as X\ndef planted(b):\n    return X.XML(b)", XML),
                (fhir, "import pickle\ndef planted(b):\n    return pickle.loads(b)", PICKLE),
                (fhir, "from pickle import loads as x\ndef planted(b):\n    return x(b)", PICKLE),
                (fhir, "import pickle\nx = getattr(pickle, 'load')", PICKLE),
                (fhir, "x = __import__('pickle').Unpickler", PICKLE),
                (fhir, "x = __import__('pickle')\ndef planted(b):\n    return x.loads(b)", PICKLE),
                (fhir, "import pickle as p\nm = p\nn: object = m\ndef planted(b):\n    return n.load(b)", PICKLE),
                (fhir, "from pickle import *", PICKLE),
                (fhir, "import shelve", PICKLE),
                ("server/sandbox.py", "def planted(b):\n    return pickle.loads(b)", PICKLE),
                ("server/jobs.py", "import subprocess\nsubprocess.run('ls', shell=True)", SHELL),
                ("server/jobs.py", "import subprocess\nsubprocess.run('ls', **{'shell': True})", SHELL),
                ("server/jobs.py", "import os\nos.system('ls')", SHELL),
                ("server/jobs.py", "import os as o\nf = o.popen", SHELL),
                ("server/jobs.py", "import os\nf = getattr(os, 'sys' + 'tem')", SHELL),
                ("server/jobs.py", "x = eval('1')", SHELL),
                ("server/jobs.py", "import builtins\nbuiltins.exec('x = 1')", SHELL),
                ("server/jobs.py", "import yaml", SHELL),
                ("watch/receiver.py", "from yaml import safe_load", SHELL)):
            with self.subTest(rel=rel, line=line):
                tmp = _planted(rel, line)
                try:
                    found = py_findings(tmp)[rule]
                finally:
                    shutil.rmtree(tmp)
                self.assertNotEqual(sorted(found - set(PY_RULES[rule][1])), [])

    def test_what_isnt_a_rule_is_left_alone(self):
        fhir = "server/importers/fhir.py"
        for line in ("import pickle\nraw = pickle.dumps(1)", "from xml.sax.saxutils import escape\ns = escape('<')",
                     "import ast\nv = ast.literal_eval('1')", "import subprocess\nsubprocess.run(['ls'], shell=False)",
                     "import xml.etree.ElementTree as ET\nclass T(ET.TreeBuilder):\n    pass",
                     "s = 'pickle.loads(b) eval(x) shell=True'",
                     "import xml.etree.ElementTree as ET\nET.ElementTree(ET.Element('a')).write('x')",
                     "from xml.etree.ElementTree import Element\nimport pickle as p\nm = p\nraw = m.dumps(1)"):
            with self.subTest(line):
                tmp = _planted(fhir, line)
                try:
                    found = py_findings(tmp)
                finally:
                    shutil.rmtree(tmp)
                self.assertEqual({r: sorted(f - set(PY_RULES[r][1])) for r, f in found.items()},
                                 {r: [] for r in PY_RULES})

    def test_the_tables_say_why(self):
        for table in (JS_ALLOWED, XML_READERS, PICKLE_READERS, SHELL_OR_CODE_ALLOWED):
            for key, why in table.items():
                self.assertGreater(len(why), 20, key)


if __name__ == "__main__":
    unittest.main(verbosity=2)
