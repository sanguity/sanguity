#!/usr/bin/env python3
"""What the importers and the functions beside them are asked, call by call, and what they answer.

  python3 -B tools/recorder/calls.py capture --code ROOT [--packs DIR] [--tests FILE...]
  python3 -I -B tools/recorder/calls.py --code ROOT [--fixtures DIR] --out DIR [--packs DIR]
  python3 -I -B tools/recorder/calls.py unpack --out DIR [--packs DIR] [--fixtures DIR] [--only GLOB]

capture runs the importer tests of this checkout with parse, detect, read and the functions of WRAPPED noted, keeps
each different call's input, adds the cases made from the fixtures (importer_cases/<importer>.py) and answers each
with the code of ROOT; with --tests it notes those files' calls alone. It needs what the tests need (requirements-dev.txt). Without a word, every case already kept is
answered again by ROOT's code, written to DIR and compared: "same" and exit 0, or the ids that differ and exit 1. That
needs the server's own packages alone, so it runs inside a published image. unpack writes the kept cases in the layout
of importer.py. README.md states the packs. Exit 2: nothing was done."""
import argparse, base64, collections, concurrent.futures, contextlib, datetime, fnmatch, functools, glob, hashlib, importlib
import gzip, inspect, io, json, lzma, math, os, random, re, shutil, struct, subprocess, sys, tempfile, threading, time, types, unittest
import zipfile, zlib

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [p for p in (HERE,) if p not in sys.path]
sys.modules.setdefault("calls", sys.modules[__name__])   # importer_cases/<importer>.py imports this module
import canon, importer, made as made_json   # noqa: E402

ROOT = os.path.normpath(os.path.join(HERE, os.pardir, os.pardir))
FIXTURES = os.path.join(ROOT, "tests", "fixtures")
PACKS = os.path.join(FIXTURES, "calls")

MODULES = {"apple-health": "apple_health", "bcbs": "claims_bcbs", "carespace": "carespace", "ccda": "ccda",
           "claims-csv": "claims_csv", "epic-mychart": "epic_mychart", "fhir": "fhir", "payments-csv": "payments_csv",
           "payments-firefly": "payments_firefly", "payments-ofx": "payments_ofx", "payments-qif": "payments_qif",
           "pdf-labs": "pdf_labs", "sanguity": "sanguity", "scan-labs": "scan_labs", "uhc": "claims_uhc"}
# {pack: (the module, its functions noted)}
WRAPPED = {"read": ("server.importers", ("read",)),
           "ecg": ("server.ecg", ("from_hae", "export_files", "from_csv", "from_export", "from_record", "merge",
                                  "pack", "unpack")),
           "ocr-lines": ("server.ocr_lines", ("words", "lines", "png", "picture")),
           "photos": ("server.journal_photos", ("strip",))}
NAMES = (*MODULES, *WRAPPED)
TESTS = tuple(f"tests/test_{name}.py" for name in (
    "importer_apple_health", "importer_carespace", "importer_ccda", "importer_claims", "importer_dates",
    "importer_epic_mychart", "importer_fhir", "importer_fhir_claims", "importer_payments", "importer_pdf_labs",
    "importer_redos", "importers", "scan_labs", "ecg", "ocr", "journal", "phone_reader"))

# request.json's keys beside importer, files, call and args: csv's own and what other importers are given
FIELDS = ("mapping", "header_rows", "dates", "prefer", "saved", "reported", "edition", "now", "cycle", "choose",
          "hints", "money_out", "account_key", "scan", "org", "tag")
KEPT = 256 * 1024   # a file or an argument past this is written as its size and SHA-256 alone
MOST_FILES = 2_000
MOST_TOGETHER = 1024 ** 2   # ...and so are an upload's files where they come to more than this
PART = 700 * 1024   # a pack's part, packed, at about most
NOW = 1798804800   # 2027-01-01T12:00:00Z: where the clock stands while a case is answered
MADE_MOST = 64 * 1024   # a fixture past this isn't cut or changed
JOBS = 4   # test files run at once
# the importers that ask whether they're on the phone (its notes, its dates, its words for memory and for columns): their
# made cases are asked in both editions
PHONE_ASKS = ("apple-health", "carespace", "ccda", "claims-csv", "epic-mychart", "fhir", "payments-csv", "pdf-labs",
              "sanguity")
PAYMENTS = ("payments-csv", "payments-firefly", "payments-ofx", "payments-qif")
ACCOUNT_KEY = "ab" * 32   # made up: what OFX accounts are looked up by in a second question


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


# ------------------------------------------------------------------ the packs

def _blob(blobs, raw):
    """raw kept among the blobs: its SHA-256."""
    digest = sha(raw)
    if digest not in blobs:
        try:
            blobs[digest] = {"blob": digest, "text": raw.decode("ascii")}
        except UnicodeDecodeError:
            blobs[digest] = {"blob": digest, "base64": base64.b64encode(raw).decode("ascii")}
    return digest


def blob_bytes(blobs, digest):
    kept = blobs[digest]
    return kept["text"].encode("ascii") if "text" in kept else base64.b64decode(kept["base64"])


def read_pack(folder, name):
    found = []
    parts = glob.glob(os.path.join(glob.escape(folder), name + ".*.jsonl.xz"))
    for path in sorted(parts, key=lambda p: int(p.rsplit(".", 3)[1])):
        with lzma.open(path, "rt", encoding="ascii") as f:
            found += [json.loads(line) for line in f]
    return found


def write_pack(folder, name, records):
    """The records as <name>.<n>.jsonl.xz, as many parts as keep each one small."""
    os.makedirs(folder, exist_ok=True)
    for old in glob.glob(os.path.join(glob.escape(folder), name + ".*.jsonl.xz")):
        os.remove(old)
    lines = [json.dumps(r, ensure_ascii=True, separators=(",", ":")) + "\n" for r in records]
    parts = 1
    while True:
        share = sum(map(len, lines)) / parts
        groups, size = [[]], 0
        for line in lines:
            if size >= share and len(groups) < parts:
                groups.append([])
                size = 0
            groups[-1].append(line)
            size += len(line)
        packed = [lzma.compress("".join(g).encode("ascii"), preset=6) for g in groups]
        largest = max(map(len, packed))
        if largest <= PART or len(groups) == len(lines):
            break
        parts = max(parts + 1, math.ceil(parts * largest / PART))
    for n, data in enumerate(packed):
        with open(os.path.join(folder, f"{name}.{n}.jsonl.xz"), "wb") as f:
            f.write(data)


def read_blobs(folder):
    return {b["blob"]: b for b in read_pack(folder, "blobs")}


def case_digest(case):
    return sha(json.dumps([case["request"], case["files"], case.get("answer"), case.get("failed", False)]).encode("ascii"))


def manifest(cases, made, dropped):
    """The manifest's records: whether the fixtures' cases are among them, each pack's number of cases, each case's
    digest, and what capture dropped, {(function, reason): count}."""
    records = [{"made": made}]
    records += [{"pack": name, "cases": len(cases.get(name, ()))} for name in NAMES]
    records += [{"case": c["case"], "sha256": case_digest(c)} for name in NAMES for c in cases.get(name, ())]
    records += [{"dropped": name, "reason": why, "count": n} for (name, why), n in sorted(dropped.items())]
    return records


def held_wrong(records, cases, blobs):
    """Where the packs aren't what their manifest says, as sentences."""
    wrong = []
    counts = {r["pack"]: r["cases"] for r in records if "pack" in r}
    digests = {r["case"]: r["sha256"] for r in records if "case" in r}
    for name in NAMES:
        if len(cases[name]) != counts.get(name):
            wrong.append(f"{name}: {len(cases[name])} cases, and the manifest says {counts.get(name)}")
    held = {c["case"]: case_digest(c) for name in NAMES for c in cases[name]}
    wrong += [f"{i}: not as the manifest says" for i in sorted(held.keys() | digests.keys()) if held.get(i) != digests.get(i)]
    wrong += [f"blob {d}: other bytes than its name says" for d in blobs if sha(blob_bytes(blobs, d)) != d]
    return wrong


def uncovered(cases):
    """The noted functions that no case calls, as "<pack>.<function>"."""
    wanted = [(name, call) for name in MODULES for call in ("detect", "parse")]
    wanted += [(name, call) for name, (_, calls) in WRAPPED.items() for call in calls]
    asked = {(name, c["request"]["call"]) for name, found in cases.items() for c in found}
    return [f"{name}.{call}" for name, call in wanted if (name, call) not in asked]


# ------------------------------------------------------------------ the cases made from fixtures

def uploads(patterns, fixtures=None):
    """[(label, {name in the upload: fixture})] for each pattern: a folder is one upload of its files, a file one
    upload of itself."""
    fixtures = fixtures or FIXTURES
    found = []
    for pattern in patterns:
        for path in sorted(glob.glob(os.path.join(glob.escape(fixtures), pattern))):
            label = os.path.relpath(path, fixtures).replace(os.sep, "/")
            if label.endswith((".expected.json", ".py")) or "__pycache__" in label:
                continue
            if os.path.isfile(path):
                found.append((label, {os.path.basename(path): label}))
                continue
            files = {}
            for at, folders, names in os.walk(path):
                folders[:] = sorted(f for f in folders if f != "__pycache__")
                for n in sorted(n for n in names if not n.endswith(".pyc")):
                    rel = os.path.relpath(os.path.join(at, n), path).replace(os.sep, "/")
                    files[rel] = f"{label}/{rel}"
            found.append((label, files))
    return found


def _is_xml(raw):
    return raw.lstrip(b"\xef\xbb\xbf \t\r\n").startswith(b"<")


def reencoded(raw, encoding):
    """A UTF-8 XML file written in another encoding, saying so."""
    text = raw.decode("utf-8-sig")
    text, said = re.subn(r"""(<\?xml[^>]*?encoding=)(["'])[^"']*\2""", rf"\g<1>\g<2>{encoding}\g<2>", text, count=1)
    if not said:
        if text.startswith("<?xml"):
            end = text.index("?>")
            text = f'{text[:end].rstrip()} encoding="{encoding}"{text[end:]}'
        else:
            text = f'<?xml version="1.0" encoding="{encoding}"?>\n{text}'
    return text.encode(encoding, "xmlcharrefreplace")


def changed(raw, spec):
    """The bytes a file's spec of a fixture means."""
    if "cut" in spec:
        return raw[:spec["cut"]]
    if "byte" in spec:
        at, value = spec["byte"]
        return raw[:at] + bytes([value]) + raw[at + 1:]
    if "encoding" in spec:
        return reencoded(raw, spec["encoding"])
    return raw


def _made_case(name, label, files):
    request = {"importer": name, "files": list(files), "call": "scored-parse",
               **{k: None for k in FIELDS}, "edition": "server", "reported": None, "now": NOW, "args": {}}
    return {"case": f"{name}/made/{label}", "from": "made", "request": request, "files": files}


def made_settings(name, cases):
    """Each made case with the settings its importer reads by: the cycle setting off and on, the server and the phone."""
    if name == "apple-health":
        cases = cases + [{**c, "case": c["case"] + ",cycle", "request": {**c["request"], "cycle": True}} for c in cases]
    if name in PHONE_ASKS:
        cases = cases + [{**c, "case": c["case"] + ",phone", "request": {**c["request"], "edition": "phone"}}
                         for c in cases]
    return cases


def made(name, patterns, hand=(), *, seed, count):
    """The cases of one importer that no test makes: each upload of its fixtures whole, then each of its files of up to
    MADE_MOST cut at `count` places, with a byte changed at `count` places, and an XML one in UTF-16 and windows-1252;
    and `hand`'s own, (label, {name: text}). Seeded by the file, so the same every time."""
    cases = []
    for label, files in uploads(patterns):
        whole = {rel: {"fixture": at} for rel, at in files.items()}
        cases.append(_made_case(name, label, whole))
        for rel, at in files.items():
            with open(os.path.join(FIXTURES, at), "rb") as f:
                raw = f.read(MADE_MOST + 1)
            if not raw or len(raw) > MADE_MOST:
                continue
            rng = random.Random(f"{seed}:{at}")
            changes = [("cut", n) for n in sorted(rng.sample(range(len(raw)), min(count, len(raw))))]
            changes += [("byte", [n, (raw[n] + rng.randrange(1, 256)) % 256])
                        for n in sorted(rng.sample(range(len(raw)), min(count, len(raw))))]
            if _is_xml(raw):
                try:
                    changes += [("encoding", e) for e in ("utf-16", "windows-1252") if reencoded(raw, e)]
                except UnicodeDecodeError:
                    pass
            seen = {}
            for kind, value in changes:
                seen[kind] = seen.get(kind, 0) + 1
                what = value if kind == "encoding" else f"{kind}-{seen[kind]}"
                cases.append(_made_case(name, f"{label}/{rel}:{what}", {**whole, rel: {"fixture": at, kind: value}}))
    for label, files in hand:
        kept = {rel: {"text": text} for rel, text in files.items()}
        cases.append(_made_case(name, f"hand/{label}", kept))
    return made_settings(name, cases)


def made_calls(name, hand):
    """Cases of a function that no test calls itself: (label, call, {argument: value})."""
    return [{"case": f"{name}/made/{label}", "from": "made", "files": {},
             "request": {"importer": name, "files": [], "call": call, "args": args, "edition": "server",
                         "reported": None}} for label, call, args in hand]


def cases_of(name):
    """The made cases of one pack (importer_cases/<name>.py), [] where it has none."""
    if not os.path.exists(os.path.join(HERE, "importer_cases", f"{name}.py")):
        return []
    return importer.cases_of(name).cases()


def as_kept(case, blobs):
    """A made case as a pack keeps it: a hand-written file's text among the blobs."""
    files = {rel: ({"blob": _blob(blobs, s["text"].encode("utf-8"))} if "text" in s else s)
             for rel, s in case["files"].items()}
    return {**case, "files": files}


# ------------------------------------------------------------------ noting the tests' calls

class Skip(Exception):
    """A call whose input can't be written down."""


def large(raw):
    """What stands for an argument too large to keep."""
    return {"~large": {"size": len(raw), "sha256": sha(raw)}}


def holds_large(v):
    if type(v) is dict:
        return "~large" in v or any(map(holds_large, v.values()))
    return type(v) is list and any(map(holds_large, v))


def unanswerable(case):
    return left_out(case["files"]) or holds_large(case["request"].get("args"))


def encode(v, blobs, depth=0):
    if depth > 60:
        raise Skip("nested too deep")
    if v is None or type(v) in (bool, int):
        return v
    if type(v) is str:
        return v if len(v) <= KEPT else large(v.encode("utf-8", "surrogatepass"))
    if type(v) is float:
        return v if math.isfinite(v) else {"~float": repr(v)}
    if isinstance(v, (bytes, bytearray, memoryview)):
        if len(v) > KEPT:
            return large(bytes(v))
        return {"~blob": _blob(blobs, bytes(v))}
    if type(v) is list:
        return [encode(x, blobs, depth + 1) for x in v]
    if type(v) is tuple:
        return {"~tuple": [encode(x, blobs, depth + 1) for x in v]}
    if type(v) in (set, frozenset):
        return {"~set": sorted((encode(x, blobs, depth + 1) for x in v), key=repr)}
    if isinstance(v, dict):
        if all(type(k) is str for k in v):
            return {("~" + k if k.startswith("~") else k): encode(x, blobs, depth + 1) for k, x in v.items()}
        return {"~dict": [[encode(k, blobs, depth + 1), encode(x, blobs, depth + 1)] for k, x in v.items()]}
    if type(v).__name__ == "Element":
        from xml.etree import ElementTree
        return {"~xml": encode(ElementTree.tostring(v, encoding="unicode"), blobs)}
    if inspect.isfunction(v) and v.__module__.startswith("server.") and "<" not in v.__qualname__:
        return {"~fn": f"{v.__module__}:{v.__qualname__}"}
    raise Skip(f"a {type(v).__name__}")


def decode(v, blobs):
    if type(v) is list:
        return [decode(x, blobs) for x in v]
    if type(v) is not dict:
        return v
    if len(v) == 1:
        (key, x), = v.items()
        if key == "~float":
            return float(x)
        if key == "~blob":
            return blob_bytes(blobs, x)
        if key == "~tuple":
            return tuple(decode(y, blobs) for y in x)
        if key == "~set":
            return {decode(y, blobs) for y in x}
        if key == "~dict":
            return {decode(k, blobs): decode(y, blobs) for k, y in x}
        if key == "~xml":
            from xml.etree import ElementTree
            return ElementTree.fromstring(x)
        if key == "~fn":
            module, name = x.split(":")
            if not module.startswith("server."):
                raise ValueError("a kept case names a function that isn't the server's")
            return getattr(importlib.import_module(module), name)
    return {(k[1:] if k.startswith("~") else k): decode(x, blobs) for k, x in v.items()}


def _fixture_digests():
    found = {}
    for at, folders, names in os.walk(FIXTURES):
        folders[:] = sorted(f for f in folders if f not in ("calls", "recorded", "__pycache__"))
        for n in sorted(names):
            path = os.path.join(at, n)
            if os.path.getsize(path) <= MADE_MOST:
                with open(path, "rb") as f:
                    found.setdefault(sha(f.read()), os.path.relpath(path, FIXTURES).replace(os.sep, "/"))
    return found


def _compiled(rel, path):
    named = [rel, path if isinstance(path, str) else ""]
    return any(n.endswith(".pyc") or "__pycache__" in n.replace(os.sep, "/").split("/") for n in named)


def encode_files(files, blobs, fixtures, dropped=lambda why: None):
    """{name: spec}: a fixture by its path, another file by its blob, and a large one by its size and SHA-256."""
    from server.importers import common
    if not isinstance(files, dict) or len(files) > MOST_FILES or not all(type(k) is str for k in files):
        raise Skip("not an upload's files")
    found, together = {}, 0
    for rel, path in files.items():
        if _compiled(rel, path):
            dropped("a compiled file")
            continue
        if not isinstance(path, (str, common.Handed)):
            raise Skip("not a path")
        digest, size, start = hashlib.sha256(), 0, b""
        try:
            with common.opened(path) as f:
                while piece := f.read(1 << 16):
                    digest.update(piece)
                    size += len(piece)
                    if size <= KEPT:
                        start += piece
        except FileNotFoundError:
            found[rel] = None
            continue
        except OSError:
            raise Skip("a file that can't be read") from None
        digest = digest.hexdigest()
        together += size if size <= KEPT else 0
        if digest in fixtures:
            found[rel] = {"fixture": fixtures[digest]}
        elif size > KEPT:
            found[rel] = {"size": size, "sha256": digest}
        else:
            found[rel] = {"blob": _blob(blobs, start)}
    if together > MOST_TOGETHER:
        for rel, spec in found.items():
            if spec and "blob" in spec:
                raw = blob_bytes(blobs, spec["blob"])
                found[rel] = {"size": len(raw), "sha256": spec["blob"]}
    return found


def left_out(files):
    return any(spec and "size" in spec for spec in files.values())


class Noted:
    """The calls heard, each written once to a file as it comes (a test that ends its process loses none)."""

    def __init__(self, path):
        self.out = open(path, "a", encoding="ascii")
        self.seen, self.lock, self.inside = set(), threading.Lock(), threading.local()
        self.fixtures = _fixture_digests()

    def drop(self, name, why):
        self.out.write(json.dumps({"dropped": name, "reason": why}) + "\n")
        self.out.flush()

    def note(self, pack, call, args):
        from server import config
        from server.importers import common
        files = args.pop("files", None)
        args.pop("found", None)
        args.pop("send", None)
        function = f"{pack}.{call}"
        with self.lock:
            blobs = {}
            try:
                files = {} if files is None else encode_files(files, blobs, self.fixtures,
                                                              lambda why: self.drop(function, why))
                args = {k: encode(v, blobs) for k, v in args.items()}
                if len(json.dumps(args)) > KEPT:
                    args = {k: v if len(json.dumps(v)) <= 16 * 1024 else large(json.dumps(v).encode("ascii"))
                            for k, v in args.items()}
            except Skip as e:
                return self.drop(function, str(e))
            except (ValueError, TypeError, OSError, RecursionError) as e:
                return self.drop(function, type(e).__name__)
            request = {"importer": pack, "files": list(files), "call": call}
            if pack not in WRAPPED or call == "read":
                request.update({k: None for k in FIELDS}, now=NOW)
            # (read's "reported" is its own argument; request's is the names in force around any call)
            given = {k for k in request if k in FIELDS and k != "reported"}
            request.update({k: v for k, v in args.items() if k in given})
            request["args"] = {k: v for k, v in args.items() if k not in given}
            request["edition"] = "phone" if config.PHONE or common._QUOTED.get() else "server"
            request["reported"] = sorted(common._AS_REPORTED.get()) or None
            key = sha(json.dumps([request, files]).encode("ascii"))
            if key in self.seen:
                return
            self.seen.add(key)
            # a blob of a file that is named alone isn't kept
            wanted = json.dumps([files, args])
            self.out.write(json.dumps({"case": f"{pack}/tests/{call}-{key[:16]}", "from": "tests", "request": request,
                                       "files": files,
                                       "blobs": [b for d, b in blobs.items() if d in wanted]}) + "\n")
            self.out.flush()

    def wrap(self, module, name, pack):
        real = getattr(module, name)
        signature = inspect.signature(real)

        @functools.wraps(real)
        def noted(*args, **kwargs):
            depth = getattr(self.inside, "depth", 0)
            # a score asked in the middle of a read is the read's own business
            if not (depth and name == "detect"):
                try:
                    bound = signature.bind(*args, **kwargs).arguments
                except TypeError:
                    bound = None
                    self.drop(f"{pack}.{name}", "arguments it doesn't take")
                if bound is not None:
                    self.note(pack, name, dict(bound))
            self.inside.depth = depth + 1
            try:
                return real(*args, **kwargs)
            finally:
                self.inside.depth = depth
        setattr(module, name, noted)
        return real, noted


def rebind(module, real):
    """Each of the real functions that module's own names and tables hold, replaced by the one that notes it."""
    def swapped(v, depth):
        if inspect.isfunction(v):
            return real.get(v, v)
        if depth < 3 and type(v) is tuple:
            return tuple(swapped(x, depth + 1) for x in v)
        if depth < 3 and type(v) is dict:
            v.update({k: swapped(x, depth + 1) for k, x in v.items()})
        return v
    for name, value in list(vars(module).items()):
        if not name.startswith("__"):
            setattr(module, name, swapped(value, 0))


def pin_randomness():
    """The system's randomness drawn from one seed, so that the keys a test's install makes, and what is derived from
    them, are the same in every capture."""
    rng, lock = random.Random(1383), threading.Lock()

    def urandom(n):
        with lock:
            return rng.randbytes(n)
    os.urandom = random._urandom = urandom


class _Listed:
    """os.scandir's answer, sorted."""

    def __init__(self, entries):
        self.entries = iter(entries)

    def __iter__(self):
        return self

    def __next__(self):
        return next(self.entries)

    def __enter__(self):
        return self

    def __exit__(self, *unused):
        return None

    def close(self):
        return None


def pin_order_and_time():
    """A folder listed by name, and the time a zip or gzip stream says it was made: NOW."""
    listdir, scandir = os.listdir, os.scandir
    os.listdir = lambda *a: sorted(listdir(*a))

    def sorted_scandir(*a):
        with scandir(*a) as found:
            return _Listed(sorted(found, key=lambda e: e.name))
    os.scandir = sorted_scandir
    stopped = types.SimpleNamespace(time=lambda: float(NOW), localtime=lambda *a: time.gmtime(NOW))
    zipfile.time = gzip.time = stopped


def run_one_test(code, test, path):
    """In a process of its own: one test file run with the calls noted into path."""
    pin_randomness()
    pin_order_and_time()
    sys.path.insert(0, code)
    sys.path.insert(1, os.path.join(ROOT, "tests"))
    folder, name = os.path.split(os.path.abspath(test))
    sys.path.insert(2, folder)
    # loaded first: a test sets where the server's data and key are before anything reads them
    suite = unittest.defaultTestLoader.loadTestsFromName(name[:-3])
    noted = Noted(path)
    real = {}
    for pack, module in MODULES.items():
        for name in ("parse", "detect"):
            real.update([noted.wrap(importlib.import_module("server.importers." + module), name, pack)])
    for pack, (module, names) in WRAPPED.items():
        for name in names:
            real.update([noted.wrap(importlib.import_module(module), name, pack)])
    # a function a test's module had already taken by itself, in a table of the formats, say
    rebind(sys.modules[os.path.basename(test)[:-3]], real)
    said = io.StringIO()
    done = unittest.TextTestRunner(stream=said).run(suite)
    print(f"{os.path.basename(test)}: {done.testsRun} tests, {len(done.failures)} failed, {len(done.errors)} errors, "
          f"{len(noted.seen)} calls")
    for broken, why in done.errors + done.failures:
        print(f"  {broken.id()}: {why.strip().splitlines()[-1][:200]}")
    return 0 if done.testsRun and done.wasSuccessful() else 1


def copy_tracked(source, copy):
    """The files git tracks in source, as they are now; without git, all but what Python left compiled."""
    try:
        listed = subprocess.run(["git", "-C", source, "ls-files", "-z", "--cached"], capture_output=True, check=True,
                                text=True).stdout.split("\0")
    except (OSError, subprocess.CalledProcessError):
        shutil.copytree(source, copy, ignore=shutil.ignore_patterns("__pycache__", "*.pyc", ".git"))
        return
    for name in filter(None, listed):
        path = os.path.join(source, name)
        if os.path.isfile(path):
            os.makedirs(os.path.dirname(os.path.join(copy, name)), exist_ok=True)
            shutil.copy2(path, os.path.join(copy, name))


def capture(code, packs, tests):
    """Every test file's calls, then (for the whole list of tests) the made cases, answered and written to packs."""
    global FIXTURES
    whole = list(tests) == list(TESTS)
    cases, blobs, dropped = {name: {} for name in NAMES}, {}, collections.Counter()
    with tempfile.TemporaryDirectory(prefix="sanguity-rec-calls-") as tmp:
        tree = os.path.join(tmp, "tree")
        copy_tracked(ROOT, tree)
        FIXTURES = os.path.join(tree, "tests", "fixtures")
        own = os.path.join(tree, "tools", "recorder", "calls.py")

        def run(numbered):
            i, test = numbered
            home = os.path.join(tmp, f"run-{i}")
            os.makedirs(home)
            done = subprocess.run([sys.executable, "-B", own, "one-test", "--code", tree if code == ROOT else code,
                                   "--out", os.path.join(home, "heard.jsonl"), "--tests", os.path.join(tree, test)],
                                  cwd=tree, env={**os.environ, "PYTHONHASHSEED": "0", "TMPDIR": home},
                                  capture_output=True, text=True, errors="replace")
            return test, done, os.path.join(home, "heard.jsonl")

        with concurrent.futures.ThreadPoolExecutor(JOBS) as pool:
            ran = list(pool.map(run, enumerate(tests)))
        broke = [test for test, done, _ in ran if done.returncode]
        for test, done, _ in ran:
            print(done.stdout[-6000:], end="")
            if done.returncode:
                print(done.stderr[-6000:], file=sys.stderr)
        if broke:
            print(f"nothing was written: a test failed or didn't run in {', '.join(broke)}", file=sys.stderr)
            return 2
        for _, _, heard in ran:
            with open(heard, encoding="ascii") as f:
                for line in f:
                    case = json.loads(line)
                    if "dropped" in case:
                        dropped[case["dropped"], case["reason"]] += 1
                        continue
                    for blob in case.pop("blobs"):
                        blobs[blob["blob"]] = blob
                    cases[case["request"]["importer"]].setdefault(case["case"], case)
        kept = {name: sorted(found.values(), key=lambda c: c["case"]) for name, found in cases.items()}
        for name in NAMES if whole else ():
            kept[name] += [as_kept(case, blobs) for case in cases_of(name)]
        failed = answer_all(code, kept, blobs, FIXTURES)
    for (name, why), n in sorted(dropped.items()):
        print(f"dropped {n} of {name}: {why}")
    if whole and (missing := uncovered(kept)):
        print(f"nothing was written: no case of {', '.join(missing)}", file=sys.stderr)
        return 2
    write_all(packs, kept, blobs, whole, dropped)
    for name in failed:
        print(f"failed, and recorded so: {name}")
    return 0


def write_all(packs, cases, blobs, made, dropped):
    used = set()

    def seen(v):
        if type(v) is str and v in blobs:
            used.add(v)
        elif type(v) is list:
            for x in v:
                seen(x)
        elif type(v) is dict:
            for x in v.values():
                seen(x)
    for name, found in cases.items():
        write_pack(packs, name, found)
        seen([[c["files"], c["request"].get("args")] for c in found])
    write_pack(packs, "blobs", [blobs[d] for d in sorted(used)])
    write_pack(packs, "manifest", manifest(cases, made, dropped))


# ------------------------------------------------------------------ answering a case

def materialise(case, blobs, fixtures, folder):
    """The case's files written under folder: {name: path}. A name that would leave it is written as _<its place>."""
    paths = {}
    for i, (rel, spec) in enumerate(case["files"].items()):
        parts = rel.split("/")
        safe = all(p not in ("", ".", "..") and "\0" not in p and len(p.encode("utf-8", "replace")) < 200 for p in parts)
        path = paths[rel] = os.path.join(folder, *(parts if safe else [f"_{i}"]))
        os.makedirs(os.path.dirname(path), exist_ok=True)
        if spec is None:
            continue
        if "blob" in spec:
            raw = blob_bytes(blobs, spec["blob"])
        elif "text" in spec:
            raw = spec["text"].encode("utf-8")
        else:
            named = spec["fixture"].split("/")
            if any(p in ("", ".", "..") for p in named):
                raise ValueError("a fixture's path that leaves the fixtures")
            with open(os.path.join(fixtures, *named), "rb") as f:
                raw = changed(f.read(), spec)
        with open(path, "wb") as f:
            f.write(raw)
    return paths


def _png_unpacked(raw):
    """A PNG with its pixels unpacked, as zlib's builds pack the same pixels differently."""
    at, out, pixels = 8, [raw[:8]], b""
    while at + 12 <= len(raw):
        size = struct.unpack(">I", raw[at:at + 4])[0]
        kind, body = raw[at + 4:at + 8], raw[at + 8:at + 8 + size]
        if kind == b"IDAT":
            pixels += body
        else:
            out.append(kind + body)
        at += 12 + size
    try:
        return b"".join(out) + b"IDAT" + zlib.decompressobj().decompress(pixels, 1 << 28)
    except zlib.error:
        return raw


def plain(v, call):
    """A function's answer as canon can write it."""
    if isinstance(v, (bytes, bytearray)):
        return _png_unpacked(bytes(v)) if v[:8] == b"\x89PNG\r\n\x1a\n" else bytes(v)
    if type(v) in (list, tuple):
        return [plain(x, call) for x in v]
    if type(v) is dict:
        return {k: plain(x, call) for k, x in v.items()}
    return v


def _refused(e):
    return canon.Refused(type(e).__name__, str(e))


def _parse(mod, files, args):
    from server import importers
    from server.importers import common
    with common.reading_heard() as reading, common.whose_heard() as whom:
        out = mod.parse(files, **args)
    problems = importers.check(out, files, getattr(mod, "IMPORTS", False))
    return {**out, "took": sorted(reading.read), "told": dict(sorted(reading.told.items())),
            "passed_over": sorted(reading.own), "unsure": sorted(reading.unsure), "whose": whom,
            "problem": bool(problems)}


def ask(request, paths, args):
    """(what the call answers, whether it raised something other than a refusal)."""
    name, call = request["importer"], request["call"]
    if call not in (WRAPPED[name][1] if name in WRAPPED else ("detect", "parse", "scored-parse")):
        raise ValueError("a kept case asks what no case asks")
    from server import ecg, importers
    from server.importers import common

    def tried(what):
        try:
            return what(), False
        except ValueError as e:
            return _refused(e), False
        except Exception as e:
            return _refused(e), True

    broke = []
    def run():
        if name in MODULES:
            mod = importlib.import_module("server.importers." + MODULES[name])
            if call == "detect":
                return float(mod.detect(paths) or 0.0)
            if call == "parse":
                return _parse(mod, paths, args)
            score, first = tried(lambda: float(mod.detect(paths) or 0.0))
            out, second = tried(lambda: _parse(mod, paths, args))
            broke.extend([True] * (first or second))
            return {"detect": score, "parse": out}
        function = getattr(importlib.import_module(WRAPPED[name][0]), call)
        if call == "read":
            found, waves = [], {}

            def heard(message):
                if type(message) is tuple:
                    waves[message[1]] = ecg.unpack(message[2])
                else:
                    found.append(message)
            out, failed = tried(lambda: function(heard, files=paths, **args))
            if failed:
                raise RuntimeError(f"{out.kind}: {out.words}")
            return {"found": found, "waves": waves, "out": out}
        takes_files = "files" in inspect.signature(function).parameters
        out = function(paths, **args) if takes_files else function(**args)
        return plain(ecg.unpack(out) if call == "pack" else out, call)

    with common.as_reported(request.get("reported") or ()):
        if request["edition"] != "phone":
            out, failed = tried(run)
        else:
            with common.columns_quoted():
                out, failed = tried(run)
    return out, failed or bool(broke)


class _Any(type):
    def __instancecheck__(cls, value):   # a datetime made elsewhere is still one
        return isinstance(value, datetime.datetime)


class _Stopped(datetime.datetime, metaclass=_Any):
    @classmethod
    def now(cls, tz=None):
        return datetime.datetime.fromtimestamp(NOW, tz)


@contextlib.contextmanager
def still(code):
    """ROOT's server, with no network, no setting of the caller's, its data in a folder of its own and the clock at
    NOW."""
    importer.setup(code)
    with tempfile.TemporaryDirectory(prefix="sanguity-rec-calls-") as tmp:
        os.environ["SANGUITY_DATA"] = os.path.join(tmp, "data")
        os.environ["TZ"] = "UTC"
        time.tzset()
        from server import clock
        from server.importers import apple_health
        clock.time = lambda: NOW
        apple_health.datetime = _Stopped   # its "updated" reads the real clock
        yield tmp


def _everything(choices):
    """The choice that takes all a first read of a payments file offers."""
    choice = {}
    for offered in choices.get("lists") or []:
        names = [item["name"] for item in offered["items"]]
        choice[offered["key"]] = names[:1] if offered["key"] == "dates" else names
    for flag in choices.get("flags") or []:
        choice[flag["key"]] = True
    if choices.get("words"):
        choice["words"] = [w["word"] for w in choices["words"].get("suggested") or []]
    return choice


def further(name, case, answer_one):
    """The cases that follow from a case: a read in the other edition, and a made payments file that was read, asked
    again with everything it offered chosen. A case's id with "+" is one of these."""
    request = case["request"]
    if name == "read":
        other = "phone" if request["edition"] == "server" else "server"
        yield {**case, "case": f"{case['case']}+{other}", "request": {**request, "edition": other}}
    if name in PAYMENTS and case["from"] == "made":
        args = {"account_key": ACCOUNT_KEY} if name == "payments-ofx" else {}
        first = {**case, "request": {**request, **args, "call": "parse"}}
        answered = answer_one(first)[0]
        offered = answered.get("choices") if isinstance(answered, dict) else None
        if offered and (choice := _everything(offered)):
            yield {**first, "case": case["case"] + "+all", "request": {**first["request"], "choose": choice}}


def answer_all(code, cases, blobs, fixtures):
    """Each case whose input is all there given its answer, after the cases that follow from them are made again; the
    ids of those that raised what isn't a refusal."""
    failed = []
    with still(code) as tmp:
        from server import config
        phone = config.PHONE
        folder = os.path.join(tmp, "case")

        def answer_one(case):
            request = case["request"]
            config.PHONE = request["edition"] == "phone" or phone
            paths = materialise(case, blobs, fixtures, folder)
            args = {k: request[k] for k in FIELDS
                    if request.get(k) is not None and k not in ("edition", "reported", "now")}
            args.update(request.get("args") or {})
            said, broke = ask(request, paths, decode(args, blobs))
            config.PHONE = phone
            shutil.rmtree(folder, True)
            return said, broke

        for name, found in cases.items():
            found[:] = [c for c in found if "+" not in c["case"]]
            for case in list(found):
                if not unanswerable(case):
                    found += [dict(c) for c in further(name, case, answer_one)]
            for case in found:
                case.pop("answer", None)
                case.pop("failed", None)
                if unanswerable(case):
                    continue
                said, broke = answer_one(case)
                try:
                    text = canon.dumps(said)
                except (TypeError, ValueError) as e:
                    text, broke = canon.dumps(_refused(e)), True
                text = text.replace(folder, "<upload>").replace(tmp, "<tmp>")
                case["answer"] = text if len(text) <= 1024 ** 2 else \
                    canon.dumps({"size": len(text), "sha256": sha(text.encode("ascii"))})
                if broke:
                    case["failed"] = True
                    failed.append(case["case"])
    return failed


def check(code, packs, fixtures, out):
    blobs = read_blobs(packs)
    held = {name: read_pack(packs, name) for name in NAMES}
    records = read_pack(packs, "manifest")
    differ = held_wrong(records, held, blobs) if records else ["there is no manifest"]
    made = any(r.get("made") for r in records)
    again = {name: [dict(c) for c in found] for name, found in held.items()}
    answer_all(code, again, blobs, fixtures)
    write_all(out, again, blobs, made, {(r["dropped"], r["reason"]): r["count"] for r in records if "dropped" in r})
    for name in NAMES:
        before, after = ({c["case"]: (c.get("answer"), c.get("failed")) for c in cases[name]} for cases in (held, again))
        differ += [i for i in sorted(before.keys() | after.keys()) if before.get(i) != after.get(i)]
        if made:
            kept = [(c["case"], c["files"]) for c in held[name] if c["from"] == "made" and "+" not in c["case"]]
            if kept != [(c["case"], as_kept(c, {})["files"]) for c in cases_of(name)]:
                differ.append(f"{name}: the cases made from fixtures aren't the ones kept")
    for case in differ[:50]:
        print(case)
    print(f"{len(differ)} differ" if differ or not any(held.values()) else "same")
    return 1 if differ or not any(held.values()) else 0


def _tagged(v):
    """A request's value for canon, whose keys are written as they are: the packs' tags are already in its form."""
    if type(v) is dict:
        return canon.Obj((k, _tagged(x)) for k, x in v.items())
    return [_tagged(x) for x in v] if type(v) is list else v


def _files_for_bytes(v, blobs, folder, written):
    """v with each byte argument written as a file in folder and named: {"~file": name}."""
    if type(v) is list:
        return [_files_for_bytes(x, blobs, folder, written) for x in v]
    if type(v) is not dict:
        return v
    if list(v) == ["~blob"]:
        name = str(len(written))
        os.makedirs(folder, exist_ok=True)
        with open(os.path.join(folder, name), "wb") as f:
            f.write(blob_bytes(blobs, v["~blob"]))
        written.append(name)
        return {"~file": name}
    return {k: _files_for_bytes(x, blobs, folder, written) for k, x in v.items()}


def unpack(packs, fixtures, out, only=None, code=ROOT, leave_failed=False):
    """The kept cases that have an answer, as a recording: <out>/made.json and <out>/<case>/, the upload's files in
    <out>.inputs/<case>/ and byte arguments in <out>.args/<case>/."""
    blobs, named = read_blobs(packs), {}
    for name in NAMES:
        for case in read_pack(packs, name):
            if "answer" not in case or leave_failed and case.get("failed") \
                    or only and not fnmatch.fnmatchcase(case["case"], only):
                continue
            ident = case["case"].replace(":", "@")
            if any(part in ("", ".", "..") for part in ident.split("/")):
                raise ValueError("a case's id that leaves the folder")
            folder = os.path.join(out, *ident.split("/"))
            os.makedirs(folder)
            materialise(case, blobs, fixtures, os.path.join(out + ".inputs", *ident.split("/")))
            request = _files_for_bytes(case["request"], blobs, os.path.join(out + ".args", *ident.split("/")), [])
            importer._write(os.path.join(folder, "request.json"), _tagged(request))
            with open(os.path.join(folder, "answer.json"), "w", encoding="ascii", newline="\n") as f:
                f.write(case["answer"])
            about = {"files": list(case["files"]), "random": []}
            if case.get("failed"):
                about["failed"] = {"answer": canon.loads(case["answer"])}
            importer._write(os.path.join(folder, "case.json"), about)
            named[ident] = ["request", "answer"]
    if not named:
        return 2
    made_json.write(out, code, named, done=True)
    return 0


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("what", nargs="?", default="check", choices=("check", "capture", "unpack", "one-test"))
    parser.add_argument("--code", default=ROOT)
    parser.add_argument("--fixtures", default=os.path.join(ROOT, "tests", "fixtures"))
    parser.add_argument("--packs")
    parser.add_argument("--out")
    parser.add_argument("--only")
    parser.add_argument("--leave-failed", action="store_true")
    parser.add_argument("--tests", nargs="+", default=list(TESTS))
    args = parser.parse_args()
    global FIXTURES
    FIXTURES = os.path.abspath(args.fixtures)
    code = os.path.abspath(args.code)
    packs = args.packs or os.path.join(args.fixtures, "calls")
    if args.what == "capture":
        return capture(code, os.path.abspath(packs), args.tests)
    if not args.out:
        parser.error("--out is needed")
    if args.what == "one-test":
        return run_one_test(code, args.tests[0], args.out)
    if args.what == "unpack":
        return unpack(packs, args.fixtures, args.out, args.only, code, args.leave_failed)
    return check(code, packs, args.fixtures, args.out)


if __name__ == "__main__":
    sys.exit(main())
