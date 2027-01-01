#!/usr/bin/env python3
"""What 0.4.2 reads from the pages of made-up PDFs.

  python3 -B tools/recorder/pages.py capture --code ROOT [--packs DIR] [--tests FILE... | --features]
  python3 -I -B tools/recorder/pages.py --code ROOT [--fixtures DIR] --out DIR [--packs DIR] [--fresh]
  python3 -I -B tools/recorder/pages.py unpack --out DIR [--packs DIR] [--fixtures DIR]

capture keeps every PDF of tests/fixtures/, every PDF the tests of TESTS hand to a reader or make, and two made sets
(40 variants of the two lab reports, 20 reports printed by Chromium, which needs playwright, and features.py's nine),
and answers each with the code of ROOT; with --tests it notes those files' PDFs alone, without the made sets, and with
--features it makes features.py's set alone, beside the packs already there. Without a word, every PDF already kept is
read again by ROOT's code, written to DIR and compared: "same" and exit 0, or the ids that differ and exit 1. Each is
read in a child of this process, or with --fresh in a new Python, as the server does it. That needs the server's own
packages alone, so it runs inside a published image. unpack writes each case as a folder. README.md states the packs.
Exit 2: nothing was done."""
import argparse, concurrent.futures, glob, importlib.util, io, json, os, random, re, shutil, signal, subprocess, sys
import tempfile, types, unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [p for p in (HERE,) if p not in sys.path]
import calls, features   # noqa: E402

ROOT = calls.ROOT
PACKS = os.path.join(ROOT, "tests", "fixtures", "pages")
SETS = ("fixtures", "tests", "variants", "prints", "features")
# the test files that hand a reader a PDF, or make one
TESTS = tuple(f"tests/test_{name}.py" for name in (
    "costplan", "costs", "doc_catalog", "doc_links", "doc_rules", "documents", "documents_add", "emergency",
    "export", "family", "fhir_export", "handed", "import_history", "importer_pdf_labs", "importers", "kinds",
    "lab_aliases_change", "lab_day_pdf", "manual", "medications", "ocr", "phone_add", "phone_documents",
    "phone_keep", "phone_left", "phone_overview", "phone_reader", "phone_review", "phone_timeline", "phone_undo",
    "phone_words", "ranges", "scan_labs", "summary", "taxreport", "units", "upload_aside", "uploads"))
MOST_PAGES = 100      # pages read of one PDF (a phone's own most)
MOST_TEXT = 200_000   # characters kept of a page, as the readers of 0.4.2 keep
MEMORY = 1024 ** 3    # address space of a child that reads
SECONDS = 120
JOBS = 2
PINNED_DATE = b"D:20270101120000+00'00'"


# ------------------------------------------------------------------ the made sets

def _generator(fixtures):
    path = os.path.join(fixtures, "importers", "pdf-labs", "generate.py")
    spec = importlib.util.spec_from_file_location("pdf_labs_generate", path)
    made = importlib.util.module_from_spec(spec)
    written, sys.dont_write_bytecode = sys.dont_write_bytecode, True
    try:
        spec.loader.exec_module(made)
    finally:
        sys.dont_write_bytecode = written
    return made


def variants(fixtures):
    """{name: bytes}: the Quest and Labcorp reports of generate.py with names made longer, cells emptied, other results,
    and every fifth over more pages. Seeded, so the same rows each time."""
    generator = _generator(fixtures)
    rng, found = random.Random(1613), {}
    with tempfile.TemporaryDirectory() as folder:
        for i in range(40):
            quest = i % 2 == 0
            base = generator.QUEST_ROWS if quest else generator.LABCORP_ROWS
            rows = []
            for row in base:
                if isinstance(row, str) or row[1] is None:
                    rows.append(row)
                    continue
                row = list(row)
                if rng.random() < .25:
                    row[0] = (row[0] + " EXTENDED " * rng.randint(1, 4) + "(FICTIONAL)")[:rng.randint(30, 70)]
                for k in range(2, 5):
                    if rng.random() < .2:
                        row[k] = ""
                if rng.random() < .15:
                    row[1] = rng.choice(["<0.01", ">150", "NEGATIVE", "1,250", "12345.678", "7"])
                rows.append(tuple(row))
            if i % 5 == 0:
                rows = rows + ["PAGE"] + rows * 2
            path = os.path.join(folder, f"v{i:02d}.pdf")
            generator.write(path, generator.quest(rows) if quest else generator.labcorp(rows))
            with open(path, "rb") as f:
                found[f"v{i:02d}"] = f.read()
    return found


_SAID = re.compile(rb"/(Producer|Creator|CreationDate|ModDate|Title) \(((?:\\.|[^\\()])*)\)")


def pinned(pdf):
    """A printed PDF with what says when and by what it was made written over, each to the same length, so that every
    place in the file stays where it was."""
    def over(found):
        name, value = found.group(1), found.group(2)
        said = PINNED_DATE if name.endswith(b"Date") else b"made up"
        return b"/" + name + b" (" + said[:len(value)].ljust(len(value)) + b")"
    return _SAID.sub(over, pdf)


def prints():
    """{name: bytes}: 20 made-up reports printed by Chromium, with its embedded subset fonts. Seeded."""
    from playwright.sync_api import sync_playwright
    rng, found = random.Random(1620), {}
    names = ["GLUCOSE", "CREATININE", "Hemoglobin A1c", "Cholesterol, Total", "LDL Chol Calc (NIH)",
             "Vitamin D, 25-Hydroxy", "Alkaline Phosphatase", "Thyroid Stimulating Hormone", "eGFR",
             "White Blood Cell Count", "Potassium", "Sodium", "Ferritin", "Fibrinogen Activity",
             "Coefficient of variation"]
    units = ["mg/dL", "mmol/L", "g/dL", "%", "x10E3/uL", "uIU/mL", "ng/mL", "\u00b5mol/L", "U/L", ""]
    faces = ["'DejaVu Sans', sans-serif", "'DejaVu Serif', serif", "'Liberation Sans', sans-serif",
             "'Liberation Serif', serif", "monospace"]
    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page()
        page.route("**/*", lambda route: route.abort())
        for i in range(20):
            face, other = faces[i % 5], faces[(i + 2) % 5]
            size = [7, 8, 9, 10, 12][i % 5]
            cols = 2 if i % 4 == 3 else 1
            rows = "".join(
                f"<tr><td>{rng.choice(names)}</td>"
                f"<td>{rng.choice(['88', '1.32', '<0.01', '> 60', 'NON-REACTIVE', '12,500'])}</td>"
                f"<td><b>{rng.choice(['', '', 'H', 'L', 'High'])}</b></td><td>{rng.choice(units)}</td>"
                f"<td>{rng.choice(['65-99', '0.50-1.05', '> OR = 60', 'Not Estab.', ''])}</td></tr>"
                for _ in range(rng.randint(8, 70) // cols))
            table = ("<table><tr><th>Test Name</th><th>Result</th><th>Flag</th><th>Units</th><th>Reference Range</th>"
                     f"</tr>{rows}</table>")
            note = ("<div style='position:fixed;right:-60px;top:400px;transform:rotate(-90deg);font-size:8px'>"
                    "Fictional rotated margin note</div>") if i % 3 == 0 else ""
            page.set_content(
                f"""<meta charset="utf-8"><style>body{{font-family:{face};font-size:{size}pt}}
                h1,h2{{font-family:{other}}} table{{border-collapse:collapse;width:100%}}
                td,th{{text-align:left;padding:1px 4px}} .c{{column-count:{cols}}} small{{font-size:6pt}}</style>
                <h1>Fictional Laboratory</h1><p>Patient: Testperson, Margot &nbsp;&nbsp;&nbsp; Specimen: ZX{i:06d}
                &nbsp;&nbsp; Collected: 03/14/2026</p><h2>Panel {i} \u2014 results</h2><div class="c">{table}</div>
                <p><small>Made-up values. Office fi fl ffi ligatures; caf\u00e9; 37\u00b0C \u00b1 0.5;
                \u201cquoted\u201d.</small></p>{note}""")
            found[f"d{i:02d}"] = pinned(page.pdf(
                format="Letter", margin={k: "0.5in" for k in ("top", "bottom", "left", "right")}))
        browser.close()
    return found


def fixtures_pdfs(fixtures):
    """{path under the fixtures: bytes} of every PDF there (the recordings' own copies aside)."""
    found = {}
    for path in sorted(glob.glob(os.path.join(glob.escape(fixtures), "**", "*.pdf"), recursive=True)):
        rel = os.path.relpath(path, fixtures).replace(os.sep, "/")
        if not rel.startswith(("recorded/", "calls/", "pages/")):
            with open(path, "rb") as f:
                found[rel] = f.read()
    return found


# ------------------------------------------------------------------ noting the tests' PDFs

def noting(path):
    """A function that writes each different PDF it is given to path, as it comes (a test that ends its process loses
    none)."""
    out, seen = open(path, "a", encoding="ascii"), set()

    def note(data):
        if type(data) not in (bytes, bytearray, memoryview):
            return
        data = bytes(data)
        if b"%PDF" not in data[:1024] or (digest := calls.sha(data)) in seen:
            return
        seen.add(digest)
        kept = {"size": len(data), "sha256": digest}
        if len(data) <= calls.KEPT:
            blobs = {}
            calls._blob(blobs, data)
            kept = blobs[digest]
        out.write(json.dumps(kept) + "\n")
        out.flush()
    return note


def _hook_pypdf(note):
    import pypdf
    real = pypdf.PdfReader.__init__

    def init(self, stream, *args, **kwargs):
        if isinstance(stream, (str, os.PathLike)):
            if os.path.isfile(stream):
                with open(stream, "rb") as f:
                    note(f.read())
        elif hasattr(stream, "tell"):
            at = stream.tell()
            stream.seek(0)
            note(stream.read())
            stream.seek(at)
        real(self, stream, *args, **kwargs)
    pypdf.PdfReader.__init__ = init


def _hook_server(note):
    """The places where the server hands a PDF to a reader in another process, and where it makes one."""
    from server import ocr, pdfdoc
    from server.importers import common, pdf_labs

    def before(module, name, take):
        real = getattr(module, name)

        def noted(*args, **kwargs):
            take(*args)
            return real(*args, **kwargs)
        setattr(module, name, noted)

    def path_of(rel, path, *_):
        try:
            with common.opened(path) as f:
                note(f.read())
        except OSError as e:
            print(f"a PDF that couldn't be opened: {type(e).__name__}", file=sys.stderr)

    before(ocr, "_pdf_pages", lambda data, *_: note(data))
    before(ocr, "pdf_count", lambda data, *_: note(data))
    before(pdf_labs, "_pages", path_of)
    made = pdfdoc.Document.output

    def output(self):
        data = made(self)
        note(data)
        return data
    pdfdoc.Document.output = output


def _held(value, note, depth=0):
    """The PDFs a test module holds by name, made as it was loaded."""
    if isinstance(value, bytes):
        note(value)
    elif depth < 3 and isinstance(value, (tuple, list)):
        for x in value:
            _held(x, note, depth + 1)
    elif depth < 3 and isinstance(value, dict):
        for x in list(value.values()):
            _held(x, note, depth + 1)


def run_one_test(code, test, path):
    """In a process of its own: one test file run with its PDFs noted into path."""
    calls.pin_randomness()
    calls.pin_order_and_time()
    sys.path.insert(0, code)
    sys.path.insert(1, os.path.join(ROOT, "tests"))
    folder, name = os.path.split(os.path.abspath(test))
    sys.path.insert(2, folder)
    note = noting(path)
    _hook_pypdf(note)
    suite = unittest.defaultTestLoader.loadTestsFromName(name[:-3])
    _hook_server(note)
    for value in list(vars(sys.modules[name[:-3]]).values()):
        _held(value, note)
    said = io.StringIO()
    done = unittest.TextTestRunner(stream=said).run(suite)
    print(f"{name}: {done.testsRun} tests, {len(done.failures)} failed, {len(done.errors)} errors")
    for broken, why in done.errors + done.failures:
        print(f"  {broken.id()}: {why.strip().splitlines()[-1][:200]}")
    return 0 if done.testsRun and done.wasSuccessful() else 1


def heard_in_tests(code, tests, tmp):
    """{digest: (the first test file that had it, record)} of the PDFs the test files hand to a reader or make, or None where one of them failed."""
    tree = os.path.join(tmp, "tree")
    calls.copy_tracked(ROOT, tree)
    own = os.path.join(tree, "tools", "recorder", "pages.py")

    def run(numbered):
        i, test = numbered
        home = os.path.join(tmp, f"run-{i}")
        os.makedirs(home)
        heard = os.path.join(home, "heard.jsonl")
        done = subprocess.run([sys.executable, "-B", own, "one-test", "--code", tree if code == ROOT else code,
                               "--out", heard, "--tests", os.path.join(tree, test)],
                              cwd=tree, env={**os.environ, "PYTHONHASHSEED": "0", "TMPDIR": home},
                              capture_output=True, text=True, errors="replace")
        return test, done, heard

    with concurrent.futures.ThreadPoolExecutor(JOBS) as pool:
        ran = list(pool.map(run, enumerate(tests)))
    found, broke = {}, []
    for test, done, heard in ran:
        print(done.stdout[-6000:], end="")
        if done.returncode:
            print(done.stderr[-6000:], file=sys.stderr)
            broke.append(test)
            continue
        with open(heard, encoding="ascii") as f:
            records = [json.loads(line) for line in f]
        print(f"  {len(records)} PDFs")
        stem = os.path.basename(test)[:-3]
        for record in records:
            found.setdefault(record.get("blob") or record["sha256"], (stem, record))
    if broke:
        print(f"nothing was written: a test failed or didn't run in {', '.join(broke)}", file=sys.stderr)
        return None
    return found


# ------------------------------------------------------------------ reading a PDF

def text_read(data):
    """Each page's plain and layout text, as pypdf gives it. Only for a process of its own: it limits its memory."""
    import resource
    resource.setrlimit(resource.RLIMIT_AS, (MEMORY, MEMORY))
    import logging
    import pypdf
    logging.disable(logging.CRITICAL)
    try:
        reader = pypdf.PdfReader(io.BytesIO(data))
        if reader.is_encrypted and not reader.decrypt(""):
            return {"error": "encrypted"}
        count = len(reader.pages)
    except MemoryError:
        return {"error": "memory"}
    except Exception:   # weakened: whatever pypdf raises on a damaged file, the file is what is recorded
        return {"error": "unreadable"}
    found = {"count": count, "plain": [], "layout": []}
    for i in range(min(count, MOST_PAGES)):
        for mode in ("plain", "layout"):
            try:
                page = reader.pages[i]
                text = page.extract_text(extraction_mode="layout") if mode == "layout" else page.extract_text()
                found[mode].append((text or "")[:MOST_TEXT])
            except MemoryError:
                return {"error": "memory"}
            except Exception:   # weakened: as in 0.4.2's readers, a page that can't be read is recorded as that
                found[mode].append(None)
    return found


def forked(job):
    """(job()'s bytes, None) from a child of this process, which has its modules loaded, with a time limit of its own;
    (what it wrote, "time" or "stopped") where it didn't finish."""
    sys.stdout.flush()
    sys.stderr.flush()
    read, write = os.pipe()
    child = os.fork()
    if not child:
        status = 1
        try:
            os.close(read)
            signal.signal(signal.SIGALRM, signal.SIG_DFL)
            signal.setitimer(signal.ITIMER_REAL, SECONDS)
            with os.fdopen(write, "wb") as f:
                f.write(job())
            status = 0
        except BaseException as e:   # weakened: the child says what ended it and stops; the parent records "stopped"
            print(f"a reading stopped: {type(e).__name__}", file=sys.stderr, flush=True)
        finally:
            os._exit(status)
    os.close(write)
    with os.fdopen(read, "rb") as f:
        out = f.read()
    status = os.waitpid(child, 0)[1]
    if os.WIFSIGNALED(status) and os.WTERMSIG(status) == signal.SIGALRM:
        return out, "time"
    return out, "stopped" if status else None


def fresh_process(argv, data):
    """forked's answer from a new Python."""
    try:
        done = subprocess.run([sys.executable, "-I", "-B", *argv], input=data, capture_output=True, timeout=SECONDS)
    except subprocess.TimeoutExpired:
        return b"", "time"
    return done.stdout, "stopped" if done.returncode else None


def text_of(data, fresh):
    if fresh:
        out, why = fresh_process([os.path.abspath(__file__), "one-text"], data)
    else:
        out, why = forked(lambda: json.dumps(text_read(data)).encode("ascii"))
    return {"error": why} if why else json.loads(out)


def _as_run(code, argv, data):
    """What `python -c code *argv` writes with data on its standard input, run in this process: a forked child's."""
    written = io.BytesIO()
    sys.argv = ["-c", *argv]
    sys.stdin = types.SimpleNamespace(buffer=io.BytesIO(data))
    sys.stdout = types.SimpleNamespace(buffer=written, flush=written.flush)
    try:
        exec(compile(code, "<reader>", "exec"), {"__name__": "__main__"})
    except SystemExit:
        return written.getvalue()
    return written.getvalue()


def reader_of(ocr, data, mode, blobs, fresh):
    """What 0.4.2's _PDF_READER says of the PDF: its lines, a page's picture among the blobs."""
    argv = [*map(str, (ocr.MAX_PAGES, MEMORY, ocr.MAX_CHARS, ocr.LAYER_CHARS, ocr.MAX_PIXELS)), mode]
    if fresh:
        out, why = fresh_process(["-c", ocr._PDF_READER, *argv], data)
    else:
        out, why = forked(lambda: _as_run(ocr._PDF_READER, argv, data))
    said, stream = [], io.BytesIO(out)
    while (line := stream.readline()).endswith(b"\n"):
        head = json.loads(line)
        if size := head.get("size"):
            payload = stream.read(size)
            head["payload"] = ({"blob": calls._blob(blobs, payload)} if len(payload) <= calls.KEPT
                               else {"size": len(payload), "sha256": calls.sha(payload)})
        said.append(head)
    return [*said, {"error": why}] if why else said


def unfinished(answer):
    """Whether a reading of the PDF ran out of time or memory, or stopped: nothing to hold another reader to."""
    ran_out = ("time", "stopped", "memory")
    heads = [head for said in answer.get("reader", {}).values() for head in said]
    return answer.get("text", {}).get("error") in ran_out or any(
        head.get("error") in ran_out or head.get("none") == "memory" for head in heads)


def answered(ocr, data, blobs, fresh):
    answer = {"text": text_of(data, fresh),
              "reader": {mode: reader_of(ocr, data, mode, blobs, fresh) for mode in ("plain", "layout")}}
    if len(text := json.dumps(answer)) > 1024 ** 2 and not unfinished(answer):
        return {"size": len(text), "sha256": calls.sha(text.encode("ascii"))}
    return answer


def wrong_pypdf(code):
    """Why this Python can't answer for the code, or None."""
    import pypdf
    with open(os.path.join(code, "requirements.txt"), encoding="utf-8") as f:
        pin = re.search(r"^pypdf==([0-9.]+)", f.read(), re.M).group(1)
    return None if pypdf.__version__ == pin else f"pypdf {pin} is needed, and this Python has {pypdf.__version__}"


def bytes_of(case, blobs, fixtures):
    """A case's PDF, or None where it is named by its size and digest alone."""
    spec = case["pdf"]
    if "blob" in spec:
        return calls.blob_bytes(blobs, spec["blob"])
    if "fixture" in spec:
        named = spec["fixture"].split("/")
        if any(p in ("", ".", "..") for p in named):
            raise ValueError("a fixture's path that leaves the fixtures")
        with open(os.path.join(fixtures, *named), "rb") as f:
            return f.read()
    return None


def answer_all(code, cases, blobs, fixtures, fresh):
    """Each case whose PDF is all there given its answer."""
    with calls.still(code):
        from server import ocr

        def one(case):
            case.pop("answer", None)
            data = bytes_of(case, blobs, fixtures)
            if data is not None:
                case["answer"] = answered(ocr, data, blobs, fresh)

        every = [c for found in cases.values() for c in found]
        if fresh:
            with concurrent.futures.ThreadPoolExecutor(JOBS) as pool:
                list(pool.map(one, every))
        else:   # one at a time: a process with threads isn't safely forked
            import pypdf   # noqa: F401   (loaded once, here, for every child)
            for case in every:
                one(case)


# ------------------------------------------------------------------ the packs

def read_blobs(folder):
    """The PDFs and pictures: features.py's are in a pack of their own, so that it is made without the others."""
    return {**calls.read_blobs(folder), **{b["blob"]: b for b in calls.read_pack(folder, "feature-blobs")}}


def read_packs(folder):
    return {name: calls.read_pack(folder, name) for name in SETS}


def case_digest(case):
    return calls.sha(json.dumps([case["pdf"], case.get("answer")], sort_keys=True).encode("ascii"))


def manifest(cases, whole):
    records = [{"whole": whole}]
    records += [{"set": name, "cases": len(cases.get(name, ()))} for name in SETS]
    records += [{"case": c["case"], "sha256": case_digest(c)} for name in SETS for c in cases.get(name, ())]
    return records


def held_wrong(records, cases, blobs):
    """Where the packs aren't what their manifest says, as sentences."""
    counts = {r["set"]: r["cases"] for r in records if "set" in r}
    digests = {r["case"]: r["sha256"] for r in records if "case" in r}
    wrong = [f"{name}: {len(cases[name])} cases, and the manifest says {counts.get(name, 0)}"
             for name in SETS if len(cases[name]) != counts.get(name, 0)]
    wrong += [f"{c['case']}: not named by its PDF's digest" for c in cases["tests"]
              if c["case"].rsplit("/", 1)[-1] != (c["pdf"].get("blob") or c["pdf"].get("sha256", ""))[:16]]
    held = {c["case"]: case_digest(c) for name in SETS for c in cases[name]}
    wrong += [f"{i}: not as the manifest says" for i in sorted(held.keys() | digests.keys())
              if held.get(i) != digests.get(i)]
    wrong += [f"blob {d}: other bytes than its name says" for d in blobs
              if calls.sha(calls.blob_bytes(blobs, d)) != d]
    return wrong


def write_all(packs, cases, blobs, whole, only=SETS):
    """The sets of only, their blobs and the manifest of all."""
    for featured, pack in ((False, "blobs"), (True, "feature-blobs")):
        used, sets = set(), [name for name in only if (name == "features") == featured]
        for name in sets:
            calls.write_pack(packs, name, cases[name])
            for case in cases[name]:
                used.add(case["pdf"].get("blob"))
                for said in case.get("answer", {}).get("reader", {}).values():
                    used.update(head.get("payload", {}).get("blob") for head in said)
        if sets:
            calls.write_pack(packs, pack, [blobs[d] for d in sorted(used & blobs.keys())])
    calls.write_pack(packs, "manifest", manifest(cases, whole))


def feature_cases(blobs):
    return [{"case": f"features/{ident}", "pdf": {"blob": calls._blob(blobs, data)}}
            for ident, data in features.made().items()]


def all_finished(cases):
    """Whether every answer was read to its end; says which weren't."""
    short = [c["case"] for found in cases.values() for c in found if unfinished(c.get("answer", {}))]
    for ident in short:
        print(f"nothing was written: a reading ran out of time or memory, or stopped: {ident}", file=sys.stderr)
    return not short


def capture(code, packs, tests, fixtures):
    """The five sets (the made ones only for the whole list of tests), answered and written to packs."""
    whole = list(tests) == list(TESTS)
    blobs, cases = {}, {name: [] for name in SETS}

    def case(name, ident, data):
        cases[name].append({"case": f"{name}/{ident}", "pdf": {"blob": calls._blob(blobs, data)}})

    committed = fixtures_pdfs(fixtures)
    cases["fixtures"] = [{"case": f"fixtures/{rel}", "pdf": {"fixture": rel}} for rel in committed]
    known = {calls.sha(data) for data in committed.values()}
    if whole:
        for name, made in (("variants", variants(fixtures)), ("prints", prints())):
            for ident, data in made.items():
                case(name, ident, data)
                known.add(calls.sha(data))
        cases["features"] = feature_cases(blobs)
        known.update(c["pdf"]["blob"] for c in cases["features"])
        print("printed", flush=True)
    with tempfile.TemporaryDirectory(prefix="sanguity-rec-pages-") as tmp:
        heard = heard_in_tests(code, tests, tmp)
    if heard is None:
        return 2
    for digest, (stem, record) in sorted(heard.items(), key=lambda item: (item[1][0], item[0])):
        if digest in known:
            continue
        if "blob" in record:
            blobs[digest] = record
            record = {"blob": digest}
        cases["tests"].append({"case": f"tests/{stem}/{digest[:16]}", "pdf": record})
    answer_all(code, cases, blobs, fixtures, True)
    if not all_finished(cases):
        return 2
    write_all(packs, cases, blobs, whole)
    print(", ".join(f"{len(found)} {name}" for name, found in cases.items()))
    return 0


def capture_features(code, packs, fixtures):
    """features.py's set made and answered beside the others, which stay as they are."""
    held, records, blobs = read_packs(packs), calls.read_pack(packs, "manifest"), read_blobs(packs)
    held["features"] = []
    others = [r for r in records if r.get("set") != "features" and not r.get("case", "").startswith("features/")]
    wrong = held_wrong(others, held, blobs) if records else ["there is no manifest"]
    if wrong:
        print(f"nothing was written: the packs aren't what their manifest says: {wrong[0]}", file=sys.stderr)
        return 2
    held["features"] = feature_cases(blobs)
    made = {"features": held["features"]}
    answer_all(code, made, blobs, fixtures, True)
    if not all_finished(made):
        return 2
    write_all(packs, held, blobs, any(r.get("whole") for r in records), only=("features",))
    return 0


def check(code, packs, fixtures, out, fresh):
    blobs, held = read_blobs(packs), read_packs(packs)
    records = calls.read_pack(packs, "manifest")
    differ = held_wrong(records, held, blobs) if records else ["there is no manifest"]
    again = {name: [dict(c) for c in found] for name, found in held.items()}
    whole = any(r.get("whole") for r in records)
    answer_all(code, again, blobs, fixtures, fresh)
    write_all(out, again, blobs, whole)
    for name in SETS:
        before, after = ({c["case"]: c.get("answer") for c in cases[name]} for cases in (held, again))
        differ += [i for i in sorted(before.keys() | after.keys()) if before.get(i) != after.get(i)]
    if whole and [c["pdf"] for c in held["fixtures"]] != [{"fixture": rel} for rel in fixtures_pdfs(fixtures)]:
        differ.append("fixtures: the PDFs of the fixtures aren't the ones kept")
    for case in differ[:50]:
        print(case)
    print(f"{len(differ)} differ" if differ or not any(held.values()) else "same")
    return 1 if differ or not any(held.values()) else 0


def unpack(packs, fixtures, out):
    """Each case as <out>/<id>/: input.pdf, answer.json, and each picture the reader sent as the blob it names."""
    blobs, count = read_blobs(packs), 0
    for found in read_packs(packs).values():
        for case in found:
            data = bytes_of(case, blobs, fixtures)
            if data is None:
                continue
            parts = case["case"].split("/")
            if any(part in ("", ".", "..") for part in parts):
                raise ValueError("a case's id that leaves the folder")
            folder = os.path.join(out, *parts)
            os.makedirs(folder)
            with open(os.path.join(folder, "input.pdf"), "wb") as f:
                f.write(data)
            with open(os.path.join(folder, "answer.json"), "w", encoding="ascii", newline="\n") as f:
                json.dump(case["answer"], f, indent=1)
            for said in case["answer"].get("reader", {}).values():
                for head in said:
                    if digest := head.get("payload", {}).get("blob"):
                        with open(os.path.join(folder, calls.sha(calls.blob_bytes(blobs, digest))), "wb") as f:
                            f.write(calls.blob_bytes(blobs, digest))
            count += 1
    return 0 if count else 2


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("what", nargs="?", default="check",
                        choices=("check", "capture", "unpack", "one-test", "one-text"))
    parser.add_argument("--code", default=ROOT)
    parser.add_argument("--fixtures", default=os.path.join(ROOT, "tests", "fixtures"))
    parser.add_argument("--packs")
    parser.add_argument("--out")
    parser.add_argument("--tests", nargs="+", default=list(TESTS))
    parser.add_argument("--features", action="store_true")
    parser.add_argument("--fresh", action="store_true")
    args = parser.parse_args()
    if args.what == "one-text":
        print(json.dumps(text_read(sys.stdin.buffer.read())))
        return 0
    code, fixtures = os.path.abspath(args.code), os.path.abspath(args.fixtures)
    packs = args.packs or os.path.join(fixtures, "pages")
    if args.what in ("capture", "check"):
        sys.path.insert(0, code)
        if why := wrong_pypdf(code):
            print(why, file=sys.stderr)
            return 2
    if args.what == "capture" and args.features:
        return capture_features(code, os.path.abspath(packs), fixtures)
    if args.what == "capture":
        return capture(code, os.path.abspath(packs), args.tests, fixtures)
    if not args.out:
        parser.error("--out is needed")
    if args.what == "one-test":
        return run_one_test(code, args.tests[0], args.out)
    if args.what == "unpack":
        return unpack(packs, fixtures, args.out)
    return check(code, packs, fixtures, args.out, args.fresh)


if __name__ == "__main__":
    sys.exit(main())
