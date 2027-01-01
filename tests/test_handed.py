#!/usr/bin/env python3
"""A person's file given as a span of an open file (common.Handed, the server's handed.Handed), as the phone app's reader has it, which can't
open anything by its path.

- Every upload the importers' own tests make or keep in fixtures reads the same from spans as from paths: records,
  warnings, messages and refusals.
- No importer opens a file but through common.opened: their source is walked, and what may open something itself is named here.
- A span that can't be read stops the import. It never makes a shorter one.
- A span ends where it ends, and two readers of one don't move each other.
- A lab report's PDF read from a span keeps the limits a path's has, and its text is never taken for another's.

Fictional data only.

  python3 tests/test_handed.py
"""
import ast, contextlib, fcntl, functools, gc, importlib, io, os, shutil, subprocess, sys, tempfile, types, unittest, zipfile
from datetime import datetime, timezone
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FIXTURES = os.path.join(ROOT, "tests", "fixtures")
IMPORTERS = os.path.join(ROOT, "server", "importers")
sys.path[:0] = [ROOT, os.path.join(ROOT, "tests")]

from server import ecg, handed, importers as reg   # noqa: E402
from server.importers import apple_health, common, csv_labs, payments_qif, pdf_labs   # noqa: E402

# the importers' own tests, run once here to collect the files they make (test_importers has fixture folders, taken
# as they are, and test_importer_redos texts made to be slow)
SUITES = ["apple_health", "carespace", "ccda", "claims", "csv", "epic_mychart", "fhir", "fhir_claims", "payments", "pdf_labs",
          "csv_limits", "csv_numbers", "ccda_negated", "pdf_beside"]   # (a new one last: test_phone_reader takes every so many of these, and keeps the ones it has)
SLOW = ("bounded", "one_at_a_time", "200k", "counted_in_the_tree")   # their tests of time and memory: files past MOST
MOST = 2 * 1024 ** 2   # an upload larger than this is a test of a limit, not a sample
FILLER = b"\xff%PDF-<HealthData>{\"resourceType\"\n"   # between the spans: what a read past an end would trip over


def _contents(files):
    """((path in the upload, bytes), ...) of an upload whose files are there and small, else None."""
    out, n = [], 0
    for rel, path in sorted(files.items()):
        if not isinstance(path, str) or not os.path.isfile(path) or (n := n + os.path.getsize(path)) > MOST:
            return None
        with open(path, "rb") as f:
            out.append((rel, f.read()))
    return tuple(out) or None


@functools.lru_cache(maxsize=None)
def samples():
    """[upload] as _contents has them, each once: every fixture folder's, and every one the importers' tests read."""
    found = {}

    def keep(files):
        if isinstance(files, dict) and (c := _contents(files)):
            found.setdefault(c)

    for name in sorted(os.listdir(os.path.join(FIXTURES, "importers"))):
        for case in sorted(os.scandir(os.path.join(FIXTURES, "importers", name)), key=lambda e: e.name):
            if case.is_dir():
                keep(reg.files_in(case.path))

    def spy(real):
        @functools.wraps(real)
        def heard(files, *args, **kw):
            keep(files)
            return real(files, *args, **kw)
        return heard

    with contextlib.ExitStack() as stack:
        for m in reg.importers():
            for what in ("parse", "detect"):
                stack.enter_context(mock.patch.object(m, what, spy(getattr(m, what))))   # weakened: wraps the real one to note its files
        for suite in SUITES:
            before = len(found)
            loader = unittest.TestLoader()
            loader.getTestCaseNames = lambda c: [n for n in unittest.TestLoader().getTestCaseNames(c) if not any(x in n for x in SLOW)]
            tests = loader.loadTestsFromModule(importlib.import_module("test_importer_" + suite))
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                tests.run(unittest.TestResult())   # (whether they pass is their own run's to say)
            assert len(found) > before, f"test_importer_{suite} gave no upload"
    return list(found)


class Noon(datetime):
    """The clock held still, for two readings a second may pass between."""
    @classmethod
    def now(cls, tz=None):
        return cls(2026, 6, 1, 12, tzinfo=timezone.utc).astimezone(tz)


class Files(unittest.TestCase):
    def setUp(self):
        still = mock.patch.object(apple_health, "datetime", Noon)   # weakened: only its now() is held, the "updated" it writes
        still.start()
        self.addCleanup(still.stop)
        self.tmp = tempfile.mkdtemp(prefix="sanguity-handed-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.n, self.fds = 0, []
        self.addCleanup(self.let_go)

    def let_go(self):
        while self.fds:
            os.close(self.fds.pop())

    def fd(self, raw):
        """An open file holding raw, its name gone, as the phone's reader is given one."""
        self.n += 1
        path = os.path.join(self.tmp, f"blob{self.n}")
        with open(path, "wb") as f:
            f.write(raw)
        fd = os.open(path, os.O_RDONLY)
        os.unlink(path)
        self.fds.append(fd)
        return fd

    def spans(self, upload):
        """The upload as spans of one open file, filler before, between and after them."""
        blob, at = bytearray(FILLER), []
        for _, raw in upload:
            at.append(len(blob))
            blob += raw + FILLER
        fd = self.fd(blob)
        return {rel: handed.Handed(fd, a, len(raw), rel) for (rel, raw), a in zip(upload, at)}

    def paths(self, upload):
        out = {}
        for rel, raw in upload:
            self.n += 1
            d = os.path.join(self.tmp, f"d{self.n}")
            os.mkdir(d)
            out[rel] = os.path.join(d, rel.rsplit("/", 1)[-1])
            with open(out[rel], "wb") as f:
                f.write(raw)
        return out


def reading(files, name=None):
    """All that importers.read says of an upload: what it returned or refused, and its messages on the way."""
    said = []
    try:
        return "read", reg.read(said.append, name, files, True), said
    except handed.Unreadable:
        raise
    except Exception as e:
        return "refused" if isinstance(e, ValueError) else "crashed", type(e).__name__, str(e), said


def a_pdf(pages=1, text="Hello"):
    """A made-up PDF of so many pages, each with one line of text."""
    objs = [b"<</Type/Catalog/Pages 2 0 R>>",
            b"<</Type/Pages/Count %d/Kids[%s]>>" % (pages, b" ".join(b"%d 0 R" % (4 + 2 * i) for i in range(pages))),
            b"<</Type/Font/Subtype/Type1/BaseFont/Courier>>"]
    for i in range(pages):
        line = b"BT /F1 12 Tf 72 700 Td (%s %d) Tj ET" % (text.encode(), i + 1)
        objs += [b"<</Type/Page/Parent 2 0 R/MediaBox[0 0 612 792]/Resources<</Font<</F1 3 0 R>>>>/Contents %d 0 R>>" % (5 + 2 * i),
                 b"<</Length %d>>stream\n%s\nendstream" % (len(line), line)]
    out, at = bytearray(b"%PDF-1.4\n"), []
    for n, o in enumerate(objs, 1):
        at.append(len(out))
        out += b"%d 0 obj\n%s\nendobj\n" % (n, o)
    xref = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objs) + 1) + b"".join(b"%010d 00000 n \n" % a for a in at)
    return bytes(out + b"trailer<</Size %d/Root 1 0 R>>\nstartxref\n%d\n%%%%EOF\n" % (len(objs) + 1, xref))


class Same(Files):
    def test_same_records_from_handed_files(self):
        read = set()
        for i, upload in enumerate(samples()):
            with self.subTest(i=i, files=[rel for rel, _ in upload][:5]):
                paths = reading(self.paths(upload))
                self.assertEqual(reading(self.spans(upload)), paths)
                if paths[0] == "read" and paths[1] and "data" in paths[1]:
                    read.add(paths[1]["importer"])
            self.let_go()
        # a scanned document's importer is only ever named, for one document
        pdf = next(raw for u in samples() for rel, raw in u if rel.endswith(".pdf") and pdf_labs.detect(self.spans(((rel, raw),))) == 0.9)
        upload = (("document-7.pdf", pdf),)
        name = next(m.NAME for m in reg.importers() if getattr(m, "READS_SCAN", False))
        paths = reading(self.paths(upload), name)
        self.assertEqual(paths[0], "read", paths)
        self.assertEqual(reading(self.spans(upload), name), paths)
        read.add(name)
        self.assertEqual(read, {m.NAME for m in reg.importers()}, "an importer that no sample is read by")

    def test_an_exports_ecgs(self):
        head = "Name,A\nDate of Birth,1 Jan 1980\nRecorded Date,2026-03-01 08:00:00 -0600\nClassification,Sinus Rhythm\n" \
               "Symptoms,\nSoftware Version,2.0\nDevice,\"Watch6,1\"\nSample Rate,512 hertz\n\n\nLead,Lead I\nUnit,µV\n\n"
        upload = (("apple_health_export/electrocardiograms/ecg_2026-03-01.csv", (head + "1.5\n2.5\n" * 40).encode()),)
        events, waves, warnings = ecg.from_export(self.paths(upload))
        self.assertEqual((len(events), len(waves), warnings), (1, 1, []))
        self.assertEqual(ecg.from_export(self.spans(upload)), (events, waves, warnings))
        with self.assertRaises(handed.Unreadable):
            ecg.from_export({rel: handed.Handed(self.fd(b""), 0, 9, rel) for rel, _ in upload})

    def test_a_file_too_large_is_named_the_same(self):
        upload = (("a/labs.csv", b"Date,Test,Result\n" * 20),)
        said = []
        for files in (self.paths(upload), self.spans(upload)):
            with (mock.patch.object(csv_labs, "MAX_BYTES", 100),   # weakened: a cap a small file passes; the reading is real
                  self.assertRaises(ValueError) as e):
                csv_labs._read_text(files["a/labs.csv"])
            said.append(str(e.exception))
        self.assertEqual(said[0], said[1])
        self.assertIn("labs.csv is larger", said[0])
        upload = (("a.qif", b"!Type:Bank\nD1/2/2026\nT-5\n^\n" * 20),)
        for files in (self.paths(upload), self.spans(upload)):
            with (mock.patch.object(csv_labs, "MAX_BYTES", 100),   # weakened: a cap a small file passes; the reading is real
                  self.assertRaises(ValueError) as e):
                payments_qif._files(files)
            said.append(str(e.exception))
        self.assertEqual(said[2], said[3])

    def test_what_is_set_aside_and_an_exports_head(self):
        from server import jobs
        upload = (("a.pdf", a_pdf()), ("b.txt", b"words"), ("c.png", b"\x89PNG\r\n\x1a\n" + b"0" * 2000), ("d.pdf", b""), ("e/f.pdf", a_pdf()))
        paths, spans = self.paths(upload), self.spans(upload)
        self.assertEqual(jobs.aside_candidates(paths), ["a.pdf", "c.png"])
        self.assertEqual(jobs.aside_candidates(spans), ["a.pdf", "c.png"])
        with mock.patch.object(jobs.doc_add, "max_bytes", lambda: 1000):
            self.assertEqual(jobs.aside_candidates(spans), jobs.aside_candidates(paths))
        for rel in paths:
            self.assertEqual(jobs._plain_head(spans[rel]), jobs._plain_head(paths[rel]))
        self.assertEqual(jobs._head(spans["b.txt"]), b"words")
        broken = {"a.pdf": handed.Handed(self.fd(b""), 0, 50, "a.pdf")}
        for read in (jobs.aside_candidates, lambda f: jobs._plain_head(f["a.pdf"]), lambda f: jobs._head(f["a.pdf"])):
            with self.assertRaises(handed.Unreadable):
                read(broken)


# ------------------------------------------------------------------ who opens a file

# what opens, or looks at, a file by its path: every name of these modules but the harmless ones said here
HARMLESS = {"os": ("os.environ", "os.strerror", "os.SEEK_SET", "os.SEEK_CUR", "os.SEEK_END", "os.sep", "os.pardir", "os.path.join", "os.path.dirname", "os.path.abspath", "os.path.normpath", "os.path.relpath"),
            "io": ("io.StringIO", "io.BytesIO", "io.RawIOBase", "io.BufferedReader", "io.TextIOWrapper"),
            "codecs": ("codecs.getincrementaldecoder",),
            "zipfile": ("zipfile.BadZipFile", "zipfile.LargeZipFile"),
            "subprocess": ("subprocess.DEVNULL", "subprocess.TimeoutExpired"),
            "xml": ("xml.parsers.expat", *("xml.etree.ElementTree." + x for x in ("Element", "ParseError", "XMLParser", "TreeBuilder", "fromstring"))),
            **dict.fromkeys(("pathlib", "shutil", "glob", "gzip", "bz2", "lzma", "tarfile", "mmap", "fileinput", "linecache",
                             "tempfile", "sqlite3", "pypdf", "posix", "builtins", "runpy"), ())}
HARMLESS = {k: tuple(v) for k, v in HARMLESS.items()}
# (file, function, what it names) that may: common's own, and those never given a Handed
EXCEPTIONS = {
    ("common.py", "opened", "open"),   # what the others open, size and name a file by: a path here, or a Handed's span
    ("common.py", "readinto", "os.pread"),
    ("common.py", "file_size", "os.path.getsize"),
    ("common.py", "is_file", "os.path.isfile"),
    ("common.py", "file_name", "os.path.basename"),
    ("common.py", "_aliases_file", "open"),   # lab-aliases.json, the app's own
    ("__init__.py", "files_in", "os.walk"),   # what makes the paths, from a folder
    ("__init__.py", "files_in", "os.path.isfile"),
    ("__init__.py", "files_in", "os.path.islink"),
    ("pdf_labs.py", "_from_path", "os.stat"),   # a path's PDF alone: its time, for the cache, and the process that reads it
    ("pdf_labs.py", "_from_path", "subprocess.run"),
    ("apple_health.py", "_stream", "xml.etree.ElementTree.iterparse"),   # an open file: _Guarded's
}


class Opens(ast.NodeVisitor):
    """{(function, name)} of what a module's source names that opens a file by its path."""

    def __init__(self, source):
        tree = ast.parse(source)
        self.names, self.found, self.where, self.ok = {"open": "open"}, set(), ["<module>"], set()
        self.opened = set()   # what common.opened is called here
        for n in ast.walk(tree):
            if isinstance(n, ast.Import):
                for a in n.names:
                    self.names[a.asname or a.name.split(".")[0]] = a.name if a.asname else a.name.split(".")[0]
            elif isinstance(n, ast.ImportFrom) and n.level:
                self.opened |= {a.asname or a.name for a in n.names if n.module == "common" and a.name == "opened"}
                self.opened |= {f"{a.asname or a.name}.opened" for a in n.names if not n.module and a.name == "common"}
            elif isinstance(n, ast.ImportFrom):
                for a in n.names:
                    self.names[a.asname or a.name] = f"{n.module}.{a.name}"
                    self.check(f"{n.module}.{a.name}", imported=True)
        self.visit(tree)

    def check(self, name, imported=False):
        mod = name.split(".")[0]
        if name == "open" or mod in HARMLESS and name not in (mod, "os.path", "xml.etree.ElementTree") and \
                not any(name == h or name.startswith(h + ".") for h in HARMLESS[mod]):
            self.found.add(("import" if imported else self.where[-1], name))

    def dotted(self, node):
        if isinstance(node, ast.Name):
            return self.names.get(node.id)
        if isinstance(node, ast.Attribute) and (of := self.dotted(node.value)):
            return f"{of}.{node.attr}"
        return None

    def visit_FunctionDef(self, node):
        self.where.append(node.name)
        self.generic_visit(node)
        self.where.pop()

    def visit_With(self, node):
        """zipfile.ZipFile(f) where f is what common.opened gave in the same with."""
        opened = set()
        for item in node.items:
            c = item.context_expr
            if isinstance(c, ast.Call) and c.args and isinstance(c.args[0], ast.Name) and c.args[0].id in opened \
                    and self.dotted(c.func) == "zipfile.ZipFile":
                self.ok.add(c.func)
            if isinstance(c, ast.Call) and ast.unparse(c.func) in self.opened and isinstance(item.optional_vars, ast.Name):
                opened.add(item.optional_vars.id)
        self.generic_visit(node)

    def visit_Call(self, node):
        first, name = node.args[0] if node.args else None, self.dotted(node.func)
        if name == "sqlite3.connect" and isinstance(first, ast.Constant) and first.value == ":memory:" or \
                name == "pypdf.PdfReader" and isinstance(first, ast.Call) and self.dotted(first.func) == "io.BytesIO":
            self.ok.add(node.func)
        self.generic_visit(node)

    def visit_Name(self, node):
        if node not in self.ok and (name := self.dotted(node)):
            self.check(name)

    def visit_Attribute(self, node):
        if node in self.ok:
            return
        if name := self.dotted(node):
            self.check(name)
        else:
            self.generic_visit(node)


class Openers(unittest.TestCase):
    def test_no_importer_opens_a_path_itself(self):
        found, seen = set(), 0
        for d, _, names in os.walk(IMPORTERS):
            for n in names:
                if n.endswith(".py"):
                    seen += 1
                    with open(os.path.join(d, n), encoding="utf-8") as f:
                        rel = os.path.relpath(os.path.join(d, n), IMPORTERS).replace(os.sep, "/")
                        found |= {(rel, *x) for x in Opens(f.read()).found}
        self.assertGreater(seen, 20)
        self.assertEqual(found - EXCEPTIONS, set(), "opens a file by its path: use common.opened, file_size or is_file")
        self.assertEqual(EXCEPTIONS - found, set(), "an exception nothing needs any more")

    def test_the_walk_sees_the_ways_round_it(self):
        for source in ("open(p)", "f = open", "import os\nos.stat(p)", "import os as o\no.path.getsize(p)", "from os import path\npath.isfile(p)",
                       "from os.path import getsize as g", "import os.path\nos.path.exists(p)", "import zipfile\nzipfile.ZipFile(p)",
                       "from zipfile import ZipFile\nZipFile(p)", "import io\nio.open(p)", "from pathlib import Path", "import codecs\ncodecs.open(p)",
                       "import zipfile\nwith open(p) as f, zipfile.ZipFile(f) as z: pass", "import xml.etree.ElementTree as ET\nET.parse(p)",
                       "import sqlite3\nsqlite3.connect(p)", "import gzip\ngzip.open(p)", "import pypdf\npypdf.PdfReader(p)",
                       "import subprocess\nsubprocess.run([p])", "def f(g=open): pass",
                       "import zipfile\nwith opened(p) as f, zipfile.ZipFile(f) as z: pass", "import os\nmap(os.lstat, x)"):
            self.assertTrue(Opens(source).found, source)
        for source in ("from . import common\nimport zipfile\nwith common.opened(p) as f, zipfile.ZipFile(f) as z: z.open(i)",
                       "from .common import opened\nimport zipfile\nwith opened(p) as f, zipfile.ZipFile(f) as z: pass",
                       "import sqlite3\nsqlite3.connect(':memory:')", "import os\nos.path.join(a, b)"):
            self.assertEqual(Opens(source).found, set(), source)


# ------------------------------------------------------------------ a span that can't be read
def closed_fd():
    """The number of a file that's closed, high enough that no file these tests open gets it."""
    fd = os.open(os.devnull, os.O_RDONLY)
    high = fcntl.fcntl(fd, fcntl.F_DUPFD, 700)
    os.close(fd)
    os.close(high)
    return high


class Unreadable(Files):
    def test_a_file_that_cant_be_opened_stops_the_import(self):
        """Each file of an upload in turn, and all of them: Unreadable, or, where the importer never reads that file (a
        document it only links), all the records. Up to three uploads of each importer."""
        tried, stopped = {}, set()
        shut = closed_fd()
        for upload in sorted(samples(), key=lambda u: -len(u)):
            self.let_go()   # (or the closed file's number would be taken in the end)
            whole = reading(self.spans(upload))
            if whole[0] != "read" or not whole[1] or "data" not in whole[1] or len(upload) > 20:
                continue
            name = whole[1]["importer"]
            if tried.setdefault(name, 0) >= 3:
                continue
            tried[name] += 1
            for how in ("closed", "half"):
                def broken(rel, raw):
                    return handed.Handed(shut, 0, len(raw), rel) if how == "closed" else \
                        handed.Handed(self.fd(raw[:len(raw) // 2]), 0, len(raw), rel)
                with self.subTest(importer=name, how=how, files="all"), self.assertRaises(handed.Unreadable):
                    reading({rel: broken(rel, raw) for rel, raw in upload})
                for rel, raw in upload:
                    with self.subTest(importer=name, how=how, file=rel):
                        try:
                            got = reading({**self.spans(upload), rel: broken(rel, raw)})
                        except handed.Unreadable:
                            stopped.add((name, how))
                        else:
                            self.assertEqual(got, whole)
            with self.assertRaises(OSError):
                os.fstat(shut)
        names = {m.NAME for m in reg.importers() if not getattr(m, "READS_SCAN", False)}
        self.assertEqual(stopped, {(n, how) for n in names for how in ("closed", "half")})
        name = next(m.NAME for m in reg.importers() if getattr(m, "READS_SCAN", False))
        for fd in (shut, self.fd(a_pdf()[:100])):
            with self.assertRaises(handed.Unreadable):
                reading({"document-7.pdf": handed.Handed(fd, 0, len(a_pdf()), "document-7.pdf")}, name)

    def test_what_is_raised(self):
        self.assertFalse(issubclass(handed.Unreadable, (OSError, ValueError)))
        self.assertEqual(str(handed.Unreadable()), "A file couldn't be read on this phone.")
        r, w = os.pipe()
        self.addCleanup(os.close, r)
        self.addCleanup(os.close, w)
        for fd, at in ((closed_fd(), 0), (-1, 0), (r, 0), (self.fd(b"abc"), 3), (self.fd(b"abc"), 1 << 70)):
            with self.subTest(fd=fd, at=at):
                for mode, encoding in (("rb", None), ("r", "utf-8-sig")):
                    with self.assertRaises(handed.Unreadable), handed.opened(handed.Handed(fd, at, 5, "x"), mode, encoding) as f:
                        f.read()

    def test_a_span_below_nothing_is_refused(self):
        fd = self.fd(b"abc")
        for at, size in ((-1, 3), (0, -1), (-1, -1)):
            with self.subTest(at=at, size=size), self.assertRaises(ValueError):
                handed.Handed(fd, at, size, "x")

    def test_a_detect_that_cant_read_isnt_a_low_score(self):
        def detect(files):
            raise handed.Unreadable
        with self.assertRaises(handed.Unreadable):
            reg.scores({}, [types.SimpleNamespace(NAME="made-up", detect=detect)])


# ------------------------------------------------------------------ the span
class Span(Files):
    def test_two_readers_of_one_span(self):
        fd = self.fd(b"....0123456789....")
        h = handed.Handed(fd, 4, 10, "x")
        with h.open() as a, handed.opened(h) as b:
            self.assertEqual((a.read(3), b.read(5), a.read(3), b.read()), (b"012", b"01234", b"345", b"56789"))
            a.seek(-2, os.SEEK_END)
            self.assertEqual((a.tell(), a.read(), b.read()), (8, b"89", b""))
        self.assertEqual(os.lseek(fd, 0, os.SEEK_CUR), 0)   # the file's own position never moved, and it's still open
        self.assertEqual(h.open().read(), b"0123456789")

    def test_a_span_ends_where_it_ends(self):
        h = handed.Handed(self.fd(b"before" + b"mine" + b"the next file's"), 6, 4, "x")
        with h.open() as f:
            self.assertTrue(f.readable() and f.seekable() and not f.writable())
            self.assertEqual((f.read(100), f.read(100), f.read()), (b"mine", b"", b""))
            self.assertEqual(f.seek(9), 9)
            self.assertEqual(f.read(), b"")
            for off, whence in ((-1, os.SEEK_SET), (-5, os.SEEK_END)):   # as a file has it, never the file before's
                with self.assertRaises((OSError, ValueError)):
                    f.seek(off, whence)
        with h.open() as f:
            self.assertEqual(list(f), [b"mine"])
        self.assertEqual(handed.size(h), 4)
        with handed.Handed(self.fd(b"x"), 1, 0, "empty").open() as f:
            self.assertEqual(f.read(), b"")

    def test_a_zip_in_a_span(self):
        b = io.BytesIO()
        with zipfile.ZipFile(b, "w", zipfile.ZIP_DEFLATED) as z:
            z.writestr("a.xml", b"<a/>" * 5000)
        with handed.opened(self.spans((("x", b"1"), ("a.zip", b.getvalue())))["a.zip"]) as f, zipfile.ZipFile(f) as z:
            self.assertEqual(z.read("a.xml"), b"<a/>" * 5000)

    def test_text_and_bom(self):
        text = "\ufeffé\r\nzwei\n"
        upload = (("t.json", text.encode("utf-8")),)
        for encoding in ("utf-8", "utf-8-sig"):
            got = []
            for files in (self.paths(upload), self.spans(upload)):
                with handed.opened(files["t.json"], "r", encoding) as f:
                    got.append(list(f))
            self.assertEqual(got[0], got[1])
        self.assertEqual(got[1], ["é\n", "zwei\n"])
        for files in (self.paths(upload), self.spans(upload)):
            for mode, encoding in (("rb", "utf-8"), ("q", None)):
                with self.assertRaises(ValueError):
                    handed.opened(files["t.json"], mode, encoding)
            with self.assertRaises(UnicodeDecodeError), handed.opened(files["t.json"], "r", "ascii") as f:
                f.read()
        with self.assertRaises(ValueError):   # a span is only ever read
            handed.opened(self.spans(upload)["t.json"], "wb")

    def test_the_servers_names_are_commons(self):
        for name, of in (("Handed", "Handed"), ("Unreadable", "Unreadable"), ("opened", "opened"), ("size", "file_size")):
            self.assertIs(getattr(handed, name), getattr(common, of))

    def test_a_path_is_as_open_has_it(self):
        path = self.paths((("a.txt", b"abc"),))["a.txt"]
        with handed.opened(path) as f:
            self.assertEqual(f.read(), b"abc")
        self.assertEqual((handed.size(path), common.is_file(path), common.is_file(self.tmp)), (3, True, False))
        for call in (handed.opened, handed.size):
            with self.assertRaises(FileNotFoundError):
                call(path + "x")


# ------------------------------------------------------------------ PDFs
class Pdfs(Files):
    def one(self, raw, rel="r.pdf"):
        return self.spans(((rel, raw),))[rel]

    def both(self, raw, **kw):
        """What _pages says of a PDF at a path and in a span: its pages, or why not."""
        out = []
        upload = (("r.pdf", raw),)
        for files in (self.paths(upload), self.spans(upload)):
            try:
                out.append(pdf_labs._pages("r.pdf", files["r.pdf"], **kw))
            except ValueError as e:
                out.append(str(e))
        self.assertEqual(out[0], out[1])
        return out[1]

    def test_the_same_limits(self):
        self.assertEqual([p.strip() for p in self.both(a_pdf(3))], ["Hello 1", "Hello 2", "Hello 3"])
        self.assertEqual(len(self.both(a_pdf(3), read=1)), 1)
        self.assertIn("can be read", self.both(b"%PDF-1.4 nothing more"))
        self.assertIn("can be read", self.both(b""))
        self.assertIn(f"has {pdf_labs.MAX_PAGES + 1} pages", self.both(a_pdf(pdf_labs.MAX_PAGES + 1)))
        with mock.patch.object(pdf_labs, "MAX_PAGE_CHARS", 4):   # weakened: a cap a short page passes; the reading is real
            self.assertEqual({len(p) for p in self.both(a_pdf(2, "Longer words"))}, {4})
        with mock.patch.object(pdf_labs, "MAX_BYTES", 100):   # weakened: a cap a small PDF passes
            self.assertIn("too big for a lab report", self.both(a_pdf()))

    def test_encrypted(self):
        import pypdf
        w, out = pypdf.PdfWriter(clone_from=io.BytesIO(a_pdf())), io.BytesIO()
        w.encrypt("secret", algorithm="RC4-128")
        w.write(out)
        self.assertIn("password-protected", self.both(out.getvalue()))

    def test_time_is_looked_at_between_pages(self):
        import pypdf
        clock, read, real = [0.0], [], pypdf.PageObject.extract_text

        def slow(page, *args, **kw):
            clock[0] += 12
            read.append(1)
            return real(page, *args, **kw)
        with (mock.patch.object(pypdf.PageObject, "extract_text", slow),   # weakened: wraps the real one, 12 s a page on the clock below
              mock.patch.object(pdf_labs, "_spent", lambda: clock[0])):   # weakened: a clock the test moves, so it needn't take 30 s
            with self.assertRaises(ValueError) as e:
                pdf_labs._pages("r.pdf", self.one(a_pdf(9)))
            self.assertEqual(str(e.exception), "r.pdf took more than 30 seconds to read, so it was left out.")
            self.assertEqual(len(read), 3)
            self.assertEqual(len(pdf_labs._pages("r.pdf", self.one(a_pdf(2)))), 2)

    def test_no_pypdf(self):
        with mock.patch.dict(sys.modules, {"pypdf": None}), self.assertRaisesRegex(ValueError, "needs the pypdf package"):
            pdf_labs._pages("r.pdf", self.one(a_pdf()))

    def test_one_page_that_cant_be_read(self):
        import pypdf
        with mock.patch.object(pypdf.PageObject, "extract_text", side_effect=RecursionError):
            self.assertEqual(pdf_labs._pages("r.pdf", self.one(a_pdf(2))), [None, None])

    def test_no_page_taken_for_anothers(self):
        a, b = a_pdf(text="Aaaaa"), a_pdf(text="Bbbbb")
        self.assertEqual(len(a), len(b))
        fd = self.fd(a + b)
        for at, first in ((0, "Aaaaa 1"), (len(a), "Bbbbb 1")):   # two spans of one file, of one size and name
            self.assertEqual(pdf_labs._pages("r.pdf", handed.Handed(fd, at, len(a), "r.pdf"))[0].strip(), first)
        path = os.path.join(self.tmp, "again")
        for raw, first in ((a, "Aaaaa 1"), (b, "Bbbbb 1")):   # one upload after another, given the same number
            with open(path, "wb") as f:
                f.write(raw)
            fd = os.open(path, os.O_RDONLY)
            high = fcntl.fcntl(fd, fcntl.F_DUPFD, 800)
            os.close(fd)
            self.assertEqual(high, 800)
            self.assertEqual(pdf_labs._pages("r.pdf", handed.Handed(high, 0, len(raw), "r.pdf"))[0].strip(), first)
            os.close(high)

    def test_a_page_read_once_and_let_go_with_its_file(self):
        import pypdf
        h = self.one(a_pdf())
        with mock.patch.object(pypdf, "PdfReader", wraps=pypdf.PdfReader) as reader:
            self.assertEqual(pdf_labs._pages("r.pdf", h), pdf_labs._pages("r.pdf", h))
            self.assertEqual(reader.call_count, 1)
            self.assertIn(h, pdf_labs._kept)
        del h
        gc.collect()
        self.assertEqual(len(pdf_labs._kept), 0)


class InsideAZip(unittest.TestCase):
    """The phone app may keep the engine's source in one zip, where lab-aliases.json has no path to open."""

    def run_it(self, first, code, **env):
        env = {**{k: v for k, v in os.environ.items() if k != "SANGUITY_LAB_ALIASES"}, **env}
        return subprocess.run([sys.executable, "-I", "-B", "-c", f"import sys; sys.path.insert(0, {first!r})\n{code}"],
                              env=env, capture_output=True, text=True, timeout=120)

    def test_the_lab_names_come_from_the_zip(self):
        tmp = tempfile.mkdtemp(prefix="sanguity-handed-")
        self.addCleanup(shutil.rmtree, tmp, True)
        engine = os.path.join(tmp, "engine.zip")
        with zipfile.ZipFile(engine, "w", zipfile.ZIP_DEFLATED) as z:
            z.write(os.path.join(ROOT, "lab-aliases.json"), "lab-aliases.json")
            for d, _, names in os.walk(os.path.join(ROOT, "server")):
                for n in names:
                    if n.endswith(".py"):
                        z.write(os.path.join(d, n), os.path.relpath(os.path.join(d, n), ROOT))
        code = "from server.importers import common\nprint(common.__file__, len(common.lab_defs()))"
        p = self.run_it(engine, code)
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertTrue(p.stdout.startswith(engine), p.stdout)
        self.assertEqual(int(p.stdout.split()[-1]), len(common.lab_defs()))
        for first in (engine, ROOT):   # another file named by whoever installed it, and missing: said, never passed over
            p = self.run_it(first, code, SANGUITY_LAB_ALIASES=os.path.join(tmp, "none.json"))
            self.assertIn("No such file or directory", p.stderr)
            self.assertIn("none.json", p.stderr)


if __name__ == "__main__":
    unittest.main()
