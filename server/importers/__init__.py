"""Importers: one module per record format, and the registry that picks the one that can read an upload.

The contract (docs/importers.md has the full version, with an example):

    server/importers/<any_file_name>.py
        NAME  = "<name>"             short id: lower-case letters, digits, dashes; unique among the importers
        LABEL = "Human name"         shown to whoever is importing
        def detect(files) -> float   0.0 (not this format) to 1.0 (certain); read only what you need
        def parse(files) -> {"data": <data.json shape>, "warnings": [str, ...]}
                                     raise ValueError("plain-language reason") for input it can't read
        CHOOSES = "firefly"          optional: its rows are chosen from (#1164); parse(files, choose=None, hints=())
        ACCOUNT_LOOKUPS = True       optional, with CHOOSES: parse(..., account_key=None), the profile's key for its accounts' lookups (#1164)
        ALL_FIRST = True             optional, with CHOOSES: a first read with no choice is given {} and keeps every row; the review offers to choose (finance 7)
        REMEMBERS = ("categories",)     optional, with CHOOSES: only these keys of a confirmed choice are remembered, each over the one remembered before; an emptied list forgets it; a file is read with only these of the remembered choice (jobs._remember_choice, _remembered, #1164)
        common.took(rel)             called in parse for each file it took something from (told, passed_over and unsure: the others)
        common.whose(name, born)     called in parse, optional: whose records the files say they are, for the review alone (_people.py)
        ("withdrawn": [{"key", "server"?, "at"?}] beside "data", optional: the records its source takes back, preview.withdrawn)
        IMPORTS = True               optional (#2041), Sanguity's own alone: its records say which of an export's imports each came
                                     from ("imp"), and two imports' may share a key (check(imports=True))
        def own(files) -> set        optional (#2042): the files that are an export of its own, uploads of other formats among
                                     them; with a tie, it's the importer where no other matches the rest as well (match)
        def refusal(files) -> str or None   optional (#1383): why it can't read an upload no importer recognises, when the
                                     files are its kind

`files` is {relative POSIX path inside the upload: absolute path on disk}, as files_in() builds it, or a span of an open
file (common.Handed) for the path: open either with common.opened(), never open().
Events and lab series may carry "key": a stable source id, "<NAME>:..." (or "loinc:<code>" for a series), the same
every time the same source data is parsed and unique within one parse's output.

Standard library only here, so build.py can import common.py through this package.
"""
import collections, importlib, logging, math, os, pkgutil, re, sys, posixpath

from .common import NotRead, columns_quoted, load_json, Unreadable

log = logging.getLogger("sanguity.importers")

THRESHOLD = 0.2      # a best score below this means no importer matched
NOT_IMPORTERS = {"common", "scan_read"}   # modules in this package that hold shared code, not a format

REQUIRED_KEYS = {"events": list, "details": dict, "labs": list, "costs": list}
OPTIONAL_KEYS = {"upcoming": list, "problems": list, "milestones": list, "clinicWeights": list, "familyHistory": list, "outOfPocket": dict,
                 "imports": dict, "watch": dict}   # a daily watch summary (watch_store.py), saved apart from the records
# (#1186) an event's title, a lab series' name and its unit, at most: no record has a longer one, and what's put
# together from the records each time they change (encounters.tidy, the lab pages) needn't read megabytes of one
MAX_NAME = 4096
# ... and any other text a record holds (a visit's sub, a letter's body, a detail's fields), at most: the longest a
# portal writes is a note of some kilobytes, and what the child sends back is unpickled whole in the server
MAX_TEXT = 1024 ** 2
# how many of an export's imports may share one source key (#2041). A person's own can be many: each lab typed in and each
# connected source's pull with a new result is an import, all with that test's key, so a save or a pull of one test every day
# for 13 years still loads; a file made by hand with more is refused before it's compared with what's here
KEY_SHARED = 5_000
_LARGEST = sys.float_info.max   # an int past it can't be a float (1e999 written as 400 digits, #1217)


NAME_RE = re.compile(r"^[a-z][a-z0-9-]*$")


def importers():
    """Every importer module in this package, sorted by NAME. A module that fails to import or lacks part of the
    contract is logged and left out, so one broken importer doesn't stop the others."""
    found = []
    for info in pkgutil.iter_modules(__path__):
        if info.name.startswith("_") or info.name in NOT_IMPORTERS or info.ispkg:
            continue
        try:
            found.append(importlib.import_module(f"{__name__}.{info.name}"))
        except Exception:
            log.exception("importer %s failed to load", info.name)
    return accept(found)


def accept(mods):
    """The modules that keep to the contract, sorted by NAME: NAME, LABEL, detect and parse present, NAME matching
    NAME_RE, and no NAME shared with another module (every module claiming a shared NAME is left out, since neither
    can be told apart in a key or a fixture folder). The rest are logged."""
    ok = []
    for mod in mods:
        missing = [a for a in ("NAME", "LABEL", "detect", "parse") if not hasattr(mod, a)]
        if missing:
            log.warning("importer %s left out: no %s", mod.__name__, ", ".join(missing))
        elif not isinstance(mod.NAME, str) or not NAME_RE.match(mod.NAME):
            log.warning("importer %s left out: NAME %r isn't lower-case letters, digits and dashes", mod.__name__, mod.NAME)
        else:
            ok.append(mod)
    counts = collections.Counter(m.NAME for m in ok)
    for name in sorted(n for n, c in counts.items() if c > 1):
        log.error("importers %s all have NAME %r: all left out", ", ".join(sorted(m.__name__ for m in ok if m.NAME == name)), name)
    return sorted((m for m in ok if counts[m.NAME] == 1), key=lambda m: m.NAME)


def chooses():
    """(#1164) The NAMEs of the importers whose rows are chosen from (CHOOSES): their files aren't kept once saved."""
    return tuple(m.NAME for m in importers() if getattr(m, "CHOOSES", None))


def get(name):
    """The importer whose NAME is `name`, or None."""
    return next((m for m in importers() if m.NAME == name), None)


def files_in(root):
    """The `files` dict for an upload unpacked into the folder `root`: {"a/b.json": "/abs/root/a/b.json"}."""
    root = os.path.abspath(root)
    out = {}
    for d, dirs, names in os.walk(root):
        dirs.sort()
        for n in sorted(names):
            p = os.path.join(d, n)
            if os.path.isfile(p) and not os.path.islink(p):
                out[os.path.relpath(p, root).replace(os.sep, "/")] = p
    return out


def scores(files, modules=None):
    """[(score, module)] for every importer, best first; ties in NAME order. A detect() that raises scores 0, but for a
    file handed over that can't be read (common.Unreadable), which stops the import."""
    out = []
    for m in importers() if modules is None else modules:
        try:
            s = float(m.detect(files) or 0.0)
        except Unreadable:   # not this importer's fault, and no other could read the file either
            raise
        except Exception:
            log.exception("importer %s: detect failed", m.NAME)
            s = 0.0
        out.append((min(max(s, 0.0), 1.0), m))
    return sorted(out, key=lambda x: (-x[0], x[1].NAME))


def match(files, modules=None, threshold=THRESHOLD):
    """The importer for these files: {"importer": module or None, "score": float, "tied": [other modules with the
    same best score]}. With a tie the first by NAME wins, so the outcome never depends on file-system order; but an
    importer whose own export holds what another matched (own(), #2042: an Apple Health upload in an Export everything
    zip) wins over it, and the other isn't one of the tied."""
    ranked = scores(files, modules)
    if not ranked or ranked[0][0] < threshold or ranked[0][0] == 0.0:
        return {"importer": None, "score": ranked[0][0] if ranked else 0.0, "tied": []}
    best = ranked[0][0]
    ties = [m for s, m in ranked if s == best]
    if (mod := next((m for m in ties if callable(getattr(m, "own", None))), None)) and len(ties) > 1 and (held := mod.own(files)):
        rest = {p: a for p, a in files.items() if p not in held}
        ties = [m for m in ties if m is mod or rest and scores(rest, [m])[0][0] == best]
    return {"importer": ties[0], "score": best, "tied": ties[1:]}


def run(files, name=None, modules=None):
    """Parse an upload with the named importer, or the best match. Returns {"importer": NAME, "label": LABEL,
    "data": ..., "warnings": [...]}; raises ValueError (a message to show as it is) when nothing can read it."""
    if not files:
        raise ValueError("The upload is empty.")
    if name:
        mod = next((m for m in (importers() if modules is None else modules) if m.NAME == name), None)
        if not mod:
            raise ValueError(f"There's no importer called {name!r}.")
        tied = []
    else:
        hit = match(files, modules)
        mod, tied = hit["importer"], hit["tied"]
        if not mod:
            labels = ", ".join(m.LABEL for m in (importers() if modules is None else modules))
            raise ValueError("None of the importers recognised these files." + (f" Sanguity can read: {labels}." if labels else ""))
    out = mod.parse(files)
    problems = check(out, files, getattr(mod, "IMPORTS", False))
    if problems:
        raise ValueError(f"The {mod.LABEL} importer returned records Sanguity can't load: " + "; ".join(problems[:5]))
    warnings = [str(w) for w in out.get("warnings") or []]
    if tied:
        warnings.insert(0, f"These files also look like {', '.join(m.LABEL for m in tied)}; read them as {mod.LABEL}.")
    return {"importer": mod.NAME, "label": mod.LABEL, "data": out["data"], "warnings": warnings}


def ahead_of_today(data, today=None):
    """The import review's note on lab results dated after today (#1356: a year typed wrong, 2028 for 2026, went in
    with no word and became the latest draw), with a day's slack for a time zone ahead, as Type them in's home
    readings have it (manual_items._home_when): [] or [one warning]. today: a date (the app's clock.today() when None)."""
    from datetime import timedelta
    from .. import clock
    after = ((today or clock.today()) + timedelta(days=1)).isoformat()
    ahead = sorted(str(p[0])[:10] for s in data.get("labs") or [] if isinstance(s, dict)
                   for part in ("pts", "txt") for p in (s[part] if isinstance(s.get(part), list) else []) if isinstance(p, (list, tuple)) and p and isinstance(p[0], str) and p[0][:10] > after)
    if not ahead:
        return []
    n, days = len(ahead), sorted(set(ahead))
    return [f"{n} lab result{'s are' if n != 1 else ' is'} dated after today ({', '.join(days[:3])}"
            f"{', …' if len(days) > 3 else ''}). If {'those dates are' if n != 1 else 'that date is'} a typo, "
            f"cancel and correct the file: saved, {'they' if n != 1 else 'it'} would be shown as dated ahead of today."]


def check(out, files=None, imports=False):
    """Problems with what a parse() returned, as plain sentences; [] when it keeps to the contract. Checks the shape
    the app relies on, not the medical content. With `files`, document links must name a file in the upload. imports
    (#2041, an IMPORTS importer's): each event and lab series says which import it came from ("imp"), and a key is used
    twice only by two of one import; any other importer's upload is one import, whatever its records say."""
    from .. import kinds
    if not isinstance(out, dict) or not isinstance(out.get("data"), dict):
        return ['parse() must return {"data": {...}, "warnings": [...]}']
    p = []
    if not isinstance(out.get("warnings", []), list):
        p.append("warnings must be a list of strings")
    data = out["data"]
    for k, typ in {**REQUIRED_KEYS, **OPTIONAL_KEYS}.items():
        if k in data and not isinstance(data[k], typ):
            p.append(f"data[{k!r}] must be a {typ.__name__}")
        elif k in REQUIRED_KEYS and k not in data:
            p.append(f"data has no {k!r}")
    if p:
        return p
    ids, event_keys, lab_keys = set(), set(), set()
    shared = collections.Counter()   # (events or lab series, key) -> how many have it

    def key_ok(what, x, seen):
        """The optional stable source key: a non-empty string, unique among the events (or among the lab series)."""
        if "key" not in x:
            return
        k = x["key"]
        if not isinstance(k, str) or not k.strip():
            p.append(f"{what}: key must be a non-empty string")
        elif (of := (repr(x.get("imp")) if imports else None, k)) in seen:
            p.append(f"{what}: key {k!r} is used twice")
        else:
            seen.add(of)
            shared[(id(seen), k)] += 1
            if shared[(id(seen), k)] == KEY_SHARED + 1:   # (said once)
                p.append(f"{what}: key {k[:80]!r} is shared by more than {KEY_SHARED:,} imports")

    for i, e in enumerate(data["events"]):
        if not isinstance(e, dict) or any(k not in e for k in ("id", "t", "k", "title")):
            p.append(f"event {i} needs id, t, k and title")
            continue
        if len(str(e["title"])) > MAX_NAME:
            p.append(f"event {e['id']!r}: its title is longer than {MAX_NAME:,} characters")
        if isinstance(e["id"], (list, dict)):   # (said by kinds.wrong, below)
            continue
        if e["id"] in ids:
            p.append(f"event id {e['id']!r} is used twice")
        ids.add(e["id"])
        key_ok(f"event {e['id']!r}", e, event_keys)
    keys = {str(i) for i in ids}
    for k, d in data["details"].items():
        if str(k) not in keys:
            p.append(f"details[{k!r}] belongs to no event")
        if d is not None and not isinstance(d, dict):
            p.append(f"details[{k!r}] must be an object")
        if isinstance(d, dict) and d.get("type") == "file" and files is not None:
            if not isinstance(d.get("url") or "", str):   # (said by kinds.wrong, below)
                continue
            url = (d.get("url") or "").split("#", 1)[0]
            if url and url not in files:
                p.append(f"document {url!r} isn't in the upload")
    for i, s in enumerate(data["labs"]):
        if not isinstance(s, dict) or "name" not in s or not isinstance(s.get("pts", []), list):
            p.append(f"lab series {i} needs a name and a pts list")
            continue
        if s["name"] is None:
            p.append(f"lab series {i}: its name must be text")
            continue
        if len(str(s["name"])) > MAX_NAME or len(str(s.get("unit") or "")) > MAX_NAME:
            p.append(f"lab series {i}: its name or unit is longer than {MAX_NAME:,} characters")
            continue
        key_ok(f"lab series {s['name']!r}", s, lab_keys)
    p += kinds.wrong(data)   # each field holding what the pages and the server read there, what is stored read by the same table
    for k in data:   # any text, at any depth (walked, not recursed: a crafted file may nest deeply)
        stack = [data[k]]
        while stack:
            x = stack.pop()
            if isinstance(x, str):
                if len(x) > MAX_TEXT:
                    p.append(f"data[{k!r}] holds a text longer than {MAX_TEXT:,} characters")
                    break
            elif isinstance(x, float):   # 1e999 is read as infinity, and written as Infinity, which no browser reads
                if not math.isfinite(x):
                    p.append(f"data[{k!r}] holds a number too large to keep, or not a number")
                    break
            elif isinstance(x, int) and not isinstance(x, bool) and abs(x) > _LARGEST:   # (#1217) 1e999 as 400 digits
                p.append(f"data[{k!r}] holds a number too large to keep, or not a number")
                break
            elif isinstance(x, dict):
                stack += x.keys()
                stack += x.values()
            elif isinstance(x, (list, tuple)):
                stack += x
    for k in ("problems", "upcoming"):   # entries may carry keys too, unique within their own list
        seen = set()
        for i, x in enumerate(data.get(k) or []):
            if isinstance(x, dict):
                key_ok(f"{k} {i}", x, seen)
    return p


# (phone mode) What each importer's records may hold beside events, details, labs and costs, and the kinds of its events
# (None: any). An answer from the phone app's reader that names an importer holds nothing else (beyond): a file that took
# the reader over can't pass off records its own kind never has. Sanguity's own brings all there is, checked by
# export.check_parts as it's shown and as it's saved.
_CHART = {"source", "upcoming", "problems", "milestones", "clinicWeights", "outOfPocket", "familyHistory"}
_LABS = {"lab", "labitem"}
BRINGS = {
    "apple-health": (_CHART | {"watch"}, None), "fhir": (_CHART | {"watch"}, None), "ccda": (_CHART, None),
    "carespace": (_CHART, None), "epic-mychart": (_CHART, None),
    "csv": (set(), _LABS), "pdf-labs": (set(), _LABS | {"document"}), "scan-labs": (set(), _LABS),
    **{n: (set(), {"claim", "rx"}) for n in ("bcbs", "claims-csv", "uhc")},
    **{n: ({"outOfPocket"}, set()) for n in ("payments-csv", "payments-firefly", "payments-ofx", "payments-qif")},
}


def beyond(name, data):
    """Whether data (check()'s shape) holds what the importer called name never brings (BRINGS)."""
    if name == "sanguity":
        return False
    keys, kinds = BRINGS.get(name, (set(), set()))
    return bool(set(data) - set(REQUIRED_KEYS) - keys) or kinds is not None and (
        any(e["k"] not in kinds for e in data["events"]) or "outOfPocket" in keys and bool(data["labs"] or data["costs"]))


# ------------------------------------------------------------------ what was chosen and not read (#1671)
# An upload is read by one importer. What the person chose (a zip, a loose file, a dropped export's folder) and that
# importer read nothing of is named, when some importer would read it by itself, so it can be added again by itself.

_BESIDE = ("thumbs.db", "desktop.ini")   # (and a name starting with a dot) what a computer leaves beside files
# what no importer reads, by its name: skipped before anything is counted, so an ordinary folder isn't said unchecked
_NEVER = (".jpg", ".jpeg", ".png", ".gif", ".heic", ".tif", ".tiff", ".bmp", ".webp", ".mp4", ".mov", ".avi", ".mp3",
          ".wav", ".m4a", ".doc", ".docx", ".xls", ".xlsx", ".ppt", ".pptx", ".odt", ".ods", ".xsl", ".xslt", ".css",
          ".js", ".gpx", ".dcm", ".htm", ".html", ".rtf")
PROBE_MAX = 300   # things not read that are tried against every importer, at most; past it, said not to be checked
PDF_PROBE_MAX = 5   # ...and those of PDFs alone, each read in a process of its own
SAID_UNREAD = 5   # names in the warning, the rest counted; and importers' own notes shown open beside it
# what becomes of a thing not read when it's added by itself: read, read once its columns are matched (#1383), refused by
# the importer that takes it (a claims spreadsheet without a column it needs), or not known, being a zip inside a zip
ALONE, COLUMNS, UNFIT, ZIP = "alone", "columns", "unfit", "zip"


def _beside(rel):
    name = rel.rsplit("/", 1)[-1].lower()
    return name.startswith(".") or name in _BESIDE


def _items(files, mod, zips, mods):
    """What was chosen, as [(name, the folder it was in, {rel: path})]: each export's own files (an importer's
    exports(), one by one; Sanguity's first, which holds other formats' uploads), then each zip and each other file.
    zips: {rel: the zip it was unpacked from}; a zip with no folder in its name, or that is the whole upload, was
    chosen itself, and is one thing whatever it holds, while one found in a dropped folder is part of the export around
    it."""
    whole = len(zips) == len(files) and len(set(zips.values())) == 1
    chosen = {r for r, z in zips.items() if whole or "/" not in z}
    pool = {r: p for r, p in files.items() if r not in chosen and not _beside(r)}
    items = []
    for m in sorted((m for m in mods if hasattr(m, "exports")), key=lambda m: (not hasattr(m, "own"), m is not mod, m.NAME)):
        for root, held in m.exports(pool).items():
            # an export found inside a dropped folder's zip is that zip's, which is what can be added again
            held = {r for r in held if r not in zips or zips[r].startswith(root)}
            if not held:
                continue
            items.append((root.rstrip("/") or min(held, key=lambda r: (r.count("/"), r)), root, {r: pool[r] for r in held}))
            for r in held:
                del pool[r]
    zipped, loose = {}, []
    for rel, path in files.items():
        if rel in chosen or rel in pool and rel in zips:
            zipped.setdefault(zips[rel], {})[rel] = path
        elif rel in pool:
            loose.append((rel, rel[:rel.rfind("/") + 1], {rel: path}))
    items += [(z, z[:-4] + "/", held) for z, held in zipped.items()]
    # a zip left inside a zip is loose here too, for unread() to say
    return [x for x in items + loose if not all(r.lower().endswith(_NEVER) for r in x[2])]


def _alone(at, its):
    """A thing's files as they'd be uploaded by themselves: without the folder it was in."""
    return {r[len(at):] if at and r.startswith(at) else r: p for r, p in its.items()}


def _hit(alone, mods, pdf):
    """(the importer that would take a thing uploaded by itself, what becomes of it there: ALONE, COLUMNS or UNFIT), or
    (None, None)."""
    from .. import config
    from . import csv_labs, pdf_labs
    if config.PHONE and not pdf and pdf_labs.any_known(alone, pdf_labs.DETECT_PDFS):   # (read beside whatever else is there: read())
        return pdf_labs, ALONE
    # a PDF only when a lab report's layout is recognised: any PDF scores low, to be told why it can't be read
    s, m = scores(alone, mods)[0]
    if s >= (0.9 if pdf else THRESHOLD):
        return m, ALONE if not hasattr(m, "reads") or m.reads(alone) else UNFIT
    if all(r.lower().endswith((".csv", ".tsv")) for r in alone) and csv_labs.sniff(alone):
        return get("csv"), COLUMNS
    return None, None


def unread(files, mod, zips=None, done=(), offered=(), refused=()):
    """([(name, its paths, how, told)] not read, by name, paths not checked): what was chosen that `mod` read nothing of
    and that some importer would take by itself. how: ALONE, COLUMNS, UNFIT or ZIP; told: `mod` is the importer that would
    take it, and says itself what the file lacks. A thing is read when mod.reads(files) names a file of it, or, for an
    importer without reads(), when mod.detect finds it to be its kind; an upload of one thing is never said to be another
    kind of file. done: files read some other way (a spreadsheet's matched columns); offered: those offered as documents
    already (jobs.aside_candidates); refused: those parse() left out with a note of why (common.NotRead), though reads()
    or done named them. A zip left inside a zip, which nothing opens, is told apart, but not one in an export
    that was read."""
    if getattr(mod, "READS_SCAN", False):
        return [], []
    from . import pdf_labs
    mods, offered = importers(), set(offered)
    reads = getattr(mod, "reads", None)
    ours = set(done) | (set(reads(files)) if reads else set())
    refused = ours & set(refused)
    ours -= refused
    out, left, unchecked, probes, pdfs = [], [], [], 0, 0

    def zips_in(its):
        out.extend((r.rsplit("/", 1)[-1], [r], ZIP, False) for r in its
                   if r.lower().endswith(".zip") and r not in ours and r not in offered and len(files) > 1)

    items = _items(files, mod, zips or {}, mods)
    for name, at, its in items:
        if set(its) <= offered:
            continue
        alone = _alone(at, its)
        if len(items) == 1 or any(r in ours for r in its) or not reads and scores(alone, [mod])[0][0] >= THRESHOLD:
            if any(r.lower().endswith(".zip") for r in its) and not (hasattr(mod, "exports") and mod.exports(its)):
                zips_in(its)
        elif set(its) <= refused:
            out.append((name, sorted(its), UNFIT, True))
        else:
            left.append((name, its, alone))
    # plain text last: what a cap leaves unchecked is then the least likely to be records
    left.sort(key=lambda x: (all(r.lower().endswith(".txt") for r in x[1]), x[0]))
    for name, its, alone in left:
        if all(r.lower().endswith(".zip") for r in its):
            zips_in(its)
            continue
        pdf = all(r.lower().endswith(".pdf") for r in its)
        if (pdfs >= PDF_PROBE_MAX) if pdf else (probes >= PROBE_MAX):
            unchecked += its
            continue
        pdfs, probes = pdfs + pdf, probes + (not pdf)
        hit, how = _hit(alone, mods, pdf)
        if hit is mod and refused & set(its):
            how = UNFIT
        if hit is not None:
            out.append((name, sorted(its), how, hit is mod and how != ALONE))
        elif pdf and len(its) > pdf_labs.DETECT_PDFS:   # not all of them were looked at
            unchecked += its
        else:
            zips_in(its)
    return sorted(out), sorted(unchecked)


# what's a picture or a paper by its name, not data (an Apple Health export's routes are)
_PAPERS = tuple(x for x in _NEVER if x != ".gpx") + (".pdf", ".txt", ".pages")


def paper(rel):
    """Whether a file is a picture or a paper by its name, and holds no table or measurement of its own (a scan's own format)."""
    return rel.lower().endswith(_PAPERS) and not rel.lower().endswith((".xls", ".xlsx", ".ods", ".dcm"))


# what a health summary's zip has around it by the standard portals write it to (IHE XDM): how to open it, its list and its looks
_XDM = re.compile(r"(?:readme\.txt|index\.html?|ihe_xdm/[^/]+/(?:metadata\.xml|[^/]+\.(?:xsl|css)))", re.I)


def _wrapping(files):
    """Those of files that are only an XDM zip's wrapping."""
    at = {r: m.end(1) if (m := re.search(r"(^|/)ihe_xdm/", r, re.I)) else r.rfind("/") + 1 for r in files}   # where each's folder of it ends
    roots = {r[:i] for r, i in at.items() if r[i:i + 8].lower() == "ihe_xdm/"}
    return {r for r, i in at.items() if r[:i] in roots and _XDM.fullmatch(r[i:])}


def _left_by(files, mod, reading, data, notes, zips):
    """(phone mode) What `mod` left of an upload, by what it said as it read (reading: common.Reading; its notes: its warnings) and
    what its records link; never by looking at its files again. Only what would become of a file that wasn't read, added by itself, is looked at:
    {"unread": [[name, its paths, how, told]], what was picked that nothing was read of and that some importer would take
    (unread()'s); "left": {path: ALONE, "none", or "late" where that wasn't looked into}, every other file that wasn't read; "told": those of which a note
    of mod's says so; "unsure": those of all these that may be one a record names, or that weren't each looked into; "reasons": mod's notes that each
    say why one file wasn't read}, and the warnings that are left. One that said nothing of its reading leaves nothing: it isn't known."""
    from . import pdf_labs
    why = {w.file: w for w in notes if isinstance(w, NotRead) and w.why}
    told = {**reading.told, **why}.keys() & files.keys()
    # the pictures and PDFs a note of several names: what can be done with each is said too
    many = {r for r, words in reading.told.items() if words is None and r not in why and r.lower().endswith((".pdf", ".jpg", ".jpeg", ".png"))}
    read = (reading.read | {d["url"].split("#", 1)[0] for d in data["details"].values()
                            if isinstance(d, dict) and d.get("type") == "file" and isinstance(d.get("url"), str)}) - told
    if not read:
        return {"unread": [], "left": {}, "told": [], "unsure": [], "reasons": []}, notes
    around = {r for r in reading.own if not r.lower().endswith(_PAPERS)} | _wrapping(files)
    # a PDF its reader looked at and took nothing from holds no lab report, and nothing else reads one
    empty = {r for r in files if r not in read and r.lower().endswith(".pdf")} if mod is pdf_labs else set()
    mods, picked, probed = importers(), {}, {True: 0, False: 0}
    things, left, taken, unsure = [], {}, set(), set(reading.unsure)   # taken: those a note is of that another importer would take

    def becomes(at, its):
        """(the importer that would take these by themselves, how), or (None, "none") or (None, "late")."""
        its = {r: p for r, p in its.items() if r not in empty}
        if all(_beside(r) or r.lower().endswith((*_NEVER, ".zip")) for r in its):
            return None, "none"
        pdf = all(r.lower().endswith(".pdf") for r in its)
        if probed[pdf] >= (PDF_PROBE_MAX if pdf else PROBE_MAX):
            return None, "late"
        probed[pdf] += 1
        alone, pdfs = _alone(at, its), {r for r in its if r.lower().endswith(".pdf")}
        hit, how = _hit(alone, mods, False) if not pdf else (pdf_labs, ALONE) if pdf_labs.any_known(alone, pdf_labs.DETECT_PDFS) else (None, None)
        if hit is None and len(pdfs) > pdf_labs.DETECT_PDFS:   # not all of them were looked at
            return None, "late"
        if hit is None:
            empty.update(pdfs)
        return hit, how or "none"

    for rel in files:
        picked.setdefault((zips or {}).get(rel) or rel, {})[rel] = files[rel]
    # plain text last: what a cap leaves unchecked is then the least likely to be records
    for name, its in sorted(picked.items(), key=lambda x: (all(r.lower().endswith(".txt") for r in x[1]), x[0])):
        some = not read.isdisjoint(its)
        if not some and told.isdisjoint(its):   # nothing of it was read, nor said
            hit, how = becomes(name[:-4] + "/" if name not in its else name[:name.rfind("/") + 1], its)
            if hit is not None:
                pdfs = [r for r in its if r.lower().endswith(".pdf")]
                if len(pdfs) > (1 if hit is pdf_labs else pdf_labs.DETECT_PDFS):   # (the look ends at the first report it knows)
                    unsure.update(pdfs)
                things.append([name, sorted(its), how, hit is mod and how != ALONE])
                continue
            if name in its or how == "late" or len(its) == 1 and not min(its).lower().endswith(".zip"):
                left.update(dict.fromkeys(its, how))
                continue
        for rel in sorted(its):
            if rel in read or some and rel in around:
                continue
            if rel in told - many and rel not in why:   # (what's said of it stands)
                continue
            if rel.lower().endswith(".zip"):
                things.append([rel.rsplit("/", 1)[-1], [rel], ZIP, False])
                continue
            hit, how = becomes(rel[:rel.rfind("/") + 1], {rel: its[rel]})
            if rel in told - many and (hit in (None, mod) or how == UNFIT):
                continue
            taken.add(rel)
            if rel == name and hit is not None:
                things.append([name, [rel], how, False])
            else:
                left[rel] = ALONE if how in (ALONE, COLUMNS) else "none" if how == UNFIT else how
    notes = [w for w in notes if not isinstance(w, NotRead) or w.why and w.file not in taken]
    said = [str(w) for w in notes if isinstance(w, NotRead) or w in reading.told.values()]
    left_ = set(left).union(told - taken, *(x[1] for x in things))
    return {"unread": sorted(things), "left": left, "told": sorted(told - (taken - many)), "unsure": sorted(unsure & left_), "reasons": said}, notes


def unread_said(things, unchecked=False):
    """The warning naming what unread() found, with what to do. things: [(name, how)]."""
    from .csv_labs import _file

    def listed(names):
        more = len(names) - SAID_UNREAD
        return ", ".join(_file(n) for n in names[:SAID_UNREAD]) + (f" and {more:,} more" if more > 0 else "")

    names, unfit, inner = ([n for n, how in things if how in hows] for hows in ((ALONE, COLUMNS), (UNFIT,), (ZIP,)))
    out = []
    if names:
        said = listed(names)
        if unchecked:
            said += (", and" if len(names) > SAID_UNREAD else " and") + " other files that weren't checked"
        one = len(names) == 1 and not unchecked
        out.append(f"Not read in this import: {said}. Sanguity reads one kind of file at a time: add "
                   f"{'it again by itself' if one else 'them again by themselves'}.")
    elif unchecked:
        out.append("Some files weren't checked, so some may not have been read. Sanguity reads one kind of file at a "
                   "time: add any you're missing again by themselves.")
    if unfit:
        it = "it" if len(unfit) == 1 else "them"
        out.append(f"{'Also not read' if names else 'Not read in this import'}: {listed(unfit)}. Something "
                   f"about {it}, such as a missing column, keeps Sanguity from reading {it}.")
    if inner:
        one = len(inner) == 1
        out.append(f"{listed(inner)} {'is a zip' if one else 'are zips'} inside a zip, so {'it wasn' if one else 'they weren'}'t "
                   f"opened: add {'it by itself if it holds' if one else 'them by themselves if they hold'} records.")
    return " ".join(out)


def _notes(mod, things, warnings):
    """(things, the warnings to keep, those of them to show open) with an importer's own notes of files it didn't read
    (common.NotRead) put with what unread() found, so nothing is said twice. A note that says what the file lacks is
    kept, unless the file is read as it is when added by itself, or it's the lab spreadsheet importer's of a file another
    importer would take: it offers to match its columns, which that file wouldn't get. The first SAID_UNREAD are shown
    open where the note says it all (told): the importer that left it is the one that would take the file, or none can
    read it as it is. The others stay among the closed notes, their files named by unread_said()."""
    of, kept, shown, noted = {r: x for x in things for r in x[1]}, [], [], set()
    for w in warnings:
        thing = of.get(getattr(w, "file", None))
        if thing and (thing[2] == ALONE or not w.why or mod.NAME == "csv" and not thing[3]):
            continue
        kept.append(w)
        if thing and (thing[3] or thing[2] == UNFIT) and len(shown) < SAID_UNREAD:
            shown.append(w)
            noted.add(thing[0])
    return [(n, its, how, n in noted) for n, its, how, _ in things], kept, shown


# ------------------------------------------------------------------ read in a child process (server.sandbox, #1186)

CHOSE_NOTHING = "it returned payments before anything was chosen"


def _match_csv_maps(sniffed, csv_maps):
    """Match sniffed CSV files against a profile's remembered csv_maps by header row. Pure (no DB/pepper). Returns {rel:
    map_dict} for every entry of csv_labs.sniff's whose header row is exactly a remembered map's (csv_labs.same_headers)."""
    if not csv_maps:
        return {}
    from . import csv_labs
    by_hdr = {}
    for m in csv_maps:
        if isinstance(m, dict) and isinstance(m.get("headers"), list) and isinstance(m.get("columns"), dict):
            by_hdr[tuple(m["headers"])] = m
    matched = {}
    for rel, info in sniffed.items():
        m = by_hdr.get(tuple(info["lookup_headers"]))
        if m and csv_labs.same_headers(m["headers"], info["lookup_headers"]):
            matched[rel] = m
    return matched


def read(found, name, files, cycle, money_out=None, reported=None, choose=None, hints=None, scan=None, account_key=None,
         csv_maps=None, csv_columns=None, match_again=False, csv_rows=None, zips=None, offered=(), dates=None, prefer=None):
    """What a job reads of an upload, run in a child process: the importer named (or the one match() picks), found(its
    NAME) once it's picked, its parse (with cycle=True where cycle is and it READS_CYCLE; with money_out, the review's
    reread, where it has MONEY_OUT, #1199; reported, {importer: [name]}, the lab names it reads as reported,
    labmap.as_reported, #1337; choose, {format key: choice}, what a CHOOSES importer is given for its format, None
    for a first read, and hints, the profile's own care words, #1164; scan, a scanned document's pages as plain
    values, only to an importer that READS_SCAN, #1672; account_key, the profile's key for a payments file's accounts'
    lookups, jobs._account_key, only to a CHOOSES importer with ACCOUNT_LOOKUPS, #1164; csv_maps, the profile's
    remembered lab spreadsheet column maps, matched inside the child against csv_labs.sniff (#1383); csv_columns,
    {rel: {field: index}} chosen by hand on reread, and csv_rows, {rel: {"line", "headers"}}, the header row each was
    chosen for: read with that row alone, csv_labs.parse; match_again, True to re-enter column matching; dates, {rel:
    {separator: "month first" or "day first"}} chosen in the review, and prefer, the uploader's date format as one of those, only to
    an importer that ASKS_DATES, #2032) and check(), as
    plain values: {"importer", "problems"} with problems, else {"importer", "tied" (NAMEs), "problems": [], "cycle"
    (whether it was asked to read cycle records), "data", "warnings" (strings), "signs" (a MONEY_OUT importer's, a
    dict, or None), "dates" (an ASKS_DATES importer's, a dict, or None), "choices" and "choice" (a CHOOSES importer's, dicts, else None), and for a READS_SCAN importer
    "scan" ({"rows", "unread"}, shape-checked by _scan_ok: SCAN_SHAPE the problem when it isn't)}; or {"importer":
    "csv", "problems": [], "columns": sniffed} when unrecognised spreadsheets go to column matching (#1383), one entry for the files with the
    same header row (ValueError past csv_labs.MAX_LAYOUTS of them); None when
    no importer recognises the files and none refuses them as its kind (an importer's optional refusal(files), #1383:
    spreadsheets alone are the lab spreadsheet importer's, raised as its ValueError after found(its NAME))."""
    from .. import config
    from . import pdf_labs
    tied, csv_map_used = [], None
    if match_again:
        from . import csv_labs
        found("csv")
        sniffed = csv_labs.sniff(files)
        if not sniffed:
            why = csv_labs.refusal(files)
            raise ValueError(str(why) if why else "These files can't be matched as a lab spreadsheet.")
        return {"importer": "csv", "problems": [], "columns": sniffed}
    if name:
        mod = get(name)
        if not mod:
            raise ValueError(f"There's no importer called {name!r}.")
    else:
        hit = match(files)
        mod, tied = hit["importer"], hit["tied"]
        if not mod:   # (#1383) unrecognised spreadsheets go to column matching or remembered map, else refusal
            from . import csv_labs
            sniffed = csv_labs.sniff(files)
            if sniffed:
                matched = _match_csv_maps(sniffed, csv_maps)
                if len(matched) == len(sniffed):
                    mod = get("csv")
                    csv_columns = {rel: {f: int(i) for i, f in matched[first]["columns"].items()}
                                   for first, x in sniffed.items() for rel in x["files"]}
                    csv_rows = csv_labs.header_rows(sniffed)
                    csv_map_used = {rel: {"id": m["id"], "headers": m["headers"],
                                          "columns": {str(i): f for i, f in m["columns"].items()}, "created": m["created"]}
                                    for rel, m in matched.items()}
                else:
                    if len(sniffed) > csv_labs.MAX_LAYOUTS:
                        found("csv")
                        raise ValueError(csv_labs.too_many(len(sniffed)))
                    for rel, m in matched.items():
                        sniffed[rel]["guess"] = {str(i): {"field": f, "guessed": False} for i, f in m["columns"].items()}
                    found("csv")
                    return {"importer": "csv", "problems": [], "columns": sniffed,
                            **({"matched_maps": {rel: m["id"] for rel, m in matched.items()}} if matched else {})}
            elif config.PHONE and pdf_labs.any_known(files):   # beside pictures, or what isn't read: those are said to be left
                mod = pdf_labs
            else:
                for m in importers():
                    why = m.refusal(files) if callable(getattr(m, "refusal", None)) else None
                    if why:
                        found(m.NAME)
                        raise ValueError(str(why))
                return None
    found(mod.NAME)
    its = pdf_labs.alone(files) if config.PHONE and mod is pdf_labs else files   # (phone mode) the lab reports of an upload that holds others too
    reads = bool(cycle and getattr(mod, "READS_CYCLE", False))
    money = money_out if getattr(mod, "MONEY_OUT", False) else None
    from . import _people
    from .common import Check, as_reported, reading_heard, whose_heard
    with as_reported((reported or {}).get(mod.NAME)), whose_heard() as whom, reading_heard() as reading:
        kw = ({"scan": scan} if getattr(mod, "READS_SCAN", False) else {"cycle": True} if reads
              else {"money_out": money} if money else {})
        if mod.NAME == "csv" and csv_columns:
            kw.update(mapping=csv_columns, header_rows=csv_rows)
        if getattr(mod, "ASKS_DATES", False):
            kw.update(dates=dates, prefer=prefer)
        chooses = getattr(mod, "CHOOSES", None)
        if chooses:
            picked = (choose or {}).get(chooses)
            if picked is None and getattr(mod, "ALL_FIRST", False):
                picked = {}   # (finance 7) a payments spreadsheet's first read keeps every row; its review offers to choose
            kw.update(choose=picked, hints=list(hints or []))
            if getattr(mod, "ACCOUNT_LOOKUPS", False):
                kw["account_key"] = account_key
        try:
            out = mod.parse(its, **kw)
        except ValueError as e:   # (#1671) a failed read names the others too
            missed, unchecked = unread(files, mod, zips, csv_columns or (its if its is not files else ()), offered)
            said = unread_said([(n, how) for n, _, how, told in missed if not told], bool(unchecked))
            if not said:
                raise
            raise ValueError(f"{e} {said}") from None
    scanned = getattr(mod, "READS_SCAN", False)
    if scanned and not _scan_ok(out.get("scan") if isinstance(out, dict) else None):
        return {"importer": mod.NAME, "problems": [SCAN_SHAPE]}
    problems = check(out, files, getattr(mod, "IMPORTS", False))
    if chooses and kw["choose"] is None and ((out.get("data") or {}).get("outOfPocket") or {}).get("payments"):
        return {"importer": mod.NAME, "problems": [CHOSE_NOTHING]}
    if problems:
        return {"importer": mod.NAME, "problems": problems[:5]}
    _waves_apart(found, out["data"])
    signs = out.get("signs") if getattr(mod, "MONEY_OUT", False) and isinstance(out.get("signs"), dict) else None
    asked = out.get("dates") if getattr(mod, "ASKS_DATES", False) and isinstance(out.get("dates"), dict) else None
    refused = [w.file for w in out.get("warnings") or [] if getattr(w, "why", False)]
    if config.PHONE:
        left, notes = _left_by(files, mod, reading, out["data"], out.get("warnings") or [], zips)
        unchecked, shown = [], ()   # (the job has "reasons" open)
    else:
        missed, unchecked = unread(files, mod, zips, csv_columns or (), offered, refused)
        missed, notes, shown = _notes(mod, missed, out.get("warnings") or [])
        left = {"unread": [list(x) for x in missed]}
    return {"importer": mod.NAME, "tied": [m.NAME for m in tied], "problems": [], "cycle": reads, "data": out["data"],
            "withdrawn": out.get("withdrawn") or [],
            **left, "unchecked": unchecked,
            "warnings": [str(w) for w in notes], "signs": signs or None, "dates": asked or None, "people": _people.distinct([{"name": n, "born": b} for n, b in whom]),
            "check": [str(w) for w in notes if isinstance(w, Check) or w in shown],
            "choices": out["choices"] if chooses and isinstance(out.get("choices"), dict) else None,
            "choice": out["choice"] if chooses and isinstance(out.get("choice"), dict) else None,
            **({"scan": out["scan"]} if scanned else {}),
            **({"csv_map_used": csv_map_used} if csv_map_used else {})}


SCAN_SHAPE = "The scan's rows weren't in the expected shape."
MAX_SCAN_ITEMS = 5_000   # rows, and lines not read, of one document's scan
_ROW_KEYS = {"ref", "page", "line", "name", "value", "flag", "unit", "range", "panel", "t", "source", "checks", "span"}
_UNREAD_KEYS = {"ref", "page", "line", "text", "why"}
_REPORT_KEYS = {"layout", "provider", "specimen"}
_WHEN = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:[+-]\d{2}:\d{2})?", re.ASCII)   # pdf_labs._when's


def _scan_ok(scan):
    """Whether a READS_SCAN importer's `scan` has the addendum's shape (§4.3), small: {"rows": [...], "unread": [...],
    "report": {...}}, rows and lines each at most MAX_SCAN_ITEMS; each row exactly its keys, its words strings of at
    most 200 characters (source "ocr" or "layer"), page and line ints, "t" an ISO time (pdf_labs._when's) on a real
    day (one read ahead of today isn't refused: the review's header questions it, ahead_of_today), at most 6 checks {"code" in scan_read.CODES, "words" at most 300
    characters} and span two ints; each line not read exactly its keys, its text at most 2,000 characters and why
    {"code" in scan_read.WHY, "words" at most 300 characters}; the report (scanned lab results 3, preflight P1) its
    layout's NAME, a layout there is, and the provider and specimen read, each at most 200 characters, the specimen
    as that layout prints one (scan_read.specimen_ok)."""
    from datetime import datetime
    from . import pdf_layouts
    from .scan_read import CODES, WHY, specimen_ok

    def when(v):
        if not isinstance(v, str) or not _WHEN.fullmatch(v):
            return False
        try:
            datetime.fromisoformat(v)
        except ValueError:
            return False
        return True

    def report(r):
        lay = next((x for x in pdf_layouts.layouts() if x.NAME == r.get("layout")), None) if isinstance(r, dict) else None
        return (lay is not None and set(r) == _REPORT_KEYS and text(r["provider"], 200) and text(r["specimen"], 200)
                and specimen_ok(lay, r["specimen"]))

    def text(v, most):
        return isinstance(v, str) and len(v) <= most

    def num(v):
        return isinstance(v, int) and not isinstance(v, bool)

    def said(c, codes):
        return isinstance(c, dict) and set(c) == {"code", "words"} and c["code"] in codes and text(c["words"], 300)

    def row(r):
        return (isinstance(r, dict) and set(r) == _ROW_KEYS and num(r["page"]) and num(r["line"])
                and all(text(r[k], 200) for k in ("ref", "name", "value", "flag", "unit", "range", "panel")) and when(r["t"])
                and r["source"] in ("ocr", "layer")
                and isinstance(r["checks"], list) and len(r["checks"]) <= 6 and all(said(c, CODES) for c in r["checks"])
                and isinstance(r["span"], list) and len(r["span"]) == 2 and all(num(x) for x in r["span"]))

    def unread(u):
        return (isinstance(u, dict) and set(u) == _UNREAD_KEYS and text(u["ref"], 200) and num(u["page"])
                and num(u["line"]) and text(u["text"], 2_000) and said(u["why"], WHY))

    return (isinstance(scan, dict) and set(scan) == {"rows", "unread", "report"}
            and isinstance(scan["rows"], list) and isinstance(scan["unread"], list)
            and len(scan["rows"]) <= MAX_SCAN_ITEMS and len(scan["unread"]) <= MAX_SCAN_ITEMS and report(scan["report"])
            and all(row(r) for r in scan["rows"]) and all(unread(u) for u in scan["unread"]))


SCAN_UNLISTED = "It held a result that isn't among the values listed to check."
HEADER_REF = "h1"   # (scanned lab results 3) the report's header, one item to decide (jobs.decide): no row's or line's ref
_SCAN_DATA = {"events", "details", "labs", "costs"}   # all scan_labs.parse's data (pdf_labs._build) holds


def _scan_covers(data, scan):
    """Whether every result a READS_SCAN importer's data would save is one of its scan's rows (scan in _scan_ok's
    shape), so nothing is saved that wasn't listed to check (#1672: the server's check of the child's answer,
    jobs._read). The scan's rows each at a (page, line) of its own, and every ref of a row or a line not read its own (a decision
    keyed on a ref can then never cover two values: refused whole, where reassigning refs on the server would answer for the child); each row of a lab detail one of them
    ([name, value, unit, range, flag], at most as many times as the scan lists it); each value of a series (a point
    [time, number, .., value as read, ..] or a text [time, value]) one of those detail rows' values, used once, in
    its test's series (its name as read or lab-aliases.json's, with " (unit)" after it for a second unit), a point's
    number the one its value reads as. Nothing but lab results and lab days."""
    from .common import canonical_lab, value_number
    from . import pdf_layouts
    rows = scan["rows"]
    if not isinstance(data, dict) or set(data) - _SCAN_DATA or data.get("costs") \
            or len({(r["page"], r["line"]) for r in rows}) != len(rows) \
            or len({x["ref"] for x in rows + scan["unread"]}) != len(rows) + len(scan["unread"]) \
            or any(x["ref"] == HEADER_REF for x in rows + scan["unread"]):   # a ref names one item; the report's header its own
        return False
    events, details, labs = data.get("events") or [], data.get("details") or {}, data.get("labs") or []
    if not (isinstance(events, list) and isinstance(details, dict) and isinstance(labs, list)) \
            or any(not isinstance(e, dict) or e.get("k") not in ("labitem", "lab") for e in events) \
            or any(not isinstance(d, dict) or d.get("type") not in ("result", "labday") for d in details.values()):
        return False
    saved = collections.Counter()
    for d in details.values():
        got = d.get("rows") if d["type"] == "result" else []
        if not isinstance(got, list):
            return False
        for r in got:
            if not (isinstance(r, list) and len(r) == 5 and all(isinstance(x, str) for x in r)):
                return False
            saved[tuple(r)] += 1
    if saved - collections.Counter((r["name"], r["value"], r["unit"], r["range"], r["flag"]) for r in rows):
        return False
    left, at = collections.Counter(), collections.defaultdict(list)   # (detail row, value as read): how many not yet used
    for (name, value, *_), n in saved.items():
        k = (frozenset({name.lower(), str(canonical_lab(name) or name).lower()}), value)
        left[k] += n
        for b in k[0]:
            at[(b, value)].append(k)
    marks = {getattr(lay, "DECIMAL_COMMA", None) for lay in pdf_layouts.layouts()} | {None}
    for s in labs:
        if not isinstance(s, dict) or not isinstance(s.get("pts") or [], list) or not isinstance(s.get("txt") or [], list):
            return False
        sname, values = str(s.get("name")).lower(), []
        for p in s.get("pts") or []:
            if not (isinstance(p, list) and len(p) >= 6 and isinstance(p[5], str)
                    and p[1] in [x for x in (value_number(p[5], m) for m in marks) if x is not None]):
                return False
            values.append(p[5])
        for t in s.get("txt") or []:
            if not (isinstance(t, list) and len(t) == 2 and isinstance(t[1], str)):
                return False
            values.append(t[1])
        if len(sname) > 2 * 200 + 3:   # a name and a unit as a row holds them, at most
            return False
        bases = [sname] + [sname[:m.start()] for m in re.finditer(r" \(", sname)]   # "b", or "b (unit)" for a second unit
        for v in values:
            hit = None
            for b in bases:
                ks = at.get((b, v)) or []
                while ks and left[ks[-1]] <= 0:   # used up: dropped, so a crafted list is gone through once
                    ks.pop()
                if ks:
                    hit = ks[-1]
                    break
            if hit is None:
                return False
            left[hit] -= 1
    return True


def parse_with(found, name, files, reported=None):
    """The importer named's parse of files, run in a child process (sync's pull): {"data", "warnings" (strings)}.
    reported: the lab names it reads as reported (read's)."""
    from .common import as_reported
    with as_reported((reported or {}).get(name)):
        out = get(name).parse(files)
    _waves_apart(found, out["data"])
    return {"data": out["data"], "warnings": [str(w) for w in out.get("warnings") or []]}


# Each ECG recording's samples are sent on their own, not in what read and parse_with return: a 30-second recording is
# 15,360 numbers, about 132 KB of a pickle, so an export with some 485 of them (an ECG a day for 16 months) was past
# what the child may send back at once (sandbox.MAX_RESULT) and refused. Sent as ecg.pack's bytes (gzipped JSON, a
# few bytes a sample), one recording to a message, and kept so in the server (ecg.as_text: each unpacked only to check
# it, as it comes): held as numbers, all of them at once, they took about 47 bytes a sample, so 100 crafted recordings
# in a 1.3 MB upload raised the server by 800 MB. At most this many samples in all, about 4,000 such recordings (as
# many as the 512 MB a result could be before MAX_RESULT, #1186), and at most MAX_WAVE_BYTES of them packed (a real
# recording packs to about 48 KB: some 2,700 of them, past the 2,500 the child reads within its memory).
MAX_WAVE_SAMPLES = 60_000_000
MAX_WAVE_BYTES = 128 * 1024 * 1024
_WAVE = "ecg_wave"


def _waves_apart(send, data):
    """In the child: data's watch summary's "ecg_waves" ({key: waveform}) sent a recording at a time, send((_WAVE, key,
    ecg.pack(waveform))), and left as {} for in_child to fill again. (phone mode) One already packed goes as it is; a server
    refuses it: only a made-up data.json holds one, and in_child would unpack what it says."""
    from .. import config, ecg
    watch = data.get("watch") if isinstance(data, dict) else None
    waves = watch.get("ecg_waves") if isinstance(watch, dict) else None
    if not isinstance(waves, dict) or not waves:
        return
    watch["ecg_waves"] = {}
    while waves:
        k, w = waves.popitem()   # (each let go of as it's sent)
        send((_WAVE, k, ecg.packed(w) if config.PHONE else ecg.pack(w)))


def as_text(send, target, args):
    """In the phone app's reader: read or parse_with (target), its records' details under their events' ids as text, as
    JSON has them and as they're kept."""
    with columns_quoted():
        out = getattr(sys.modules[__name__], target.split(":")[1])(send, *args)
    data = out.get("data") if isinstance(out, dict) else None
    if isinstance(data, dict) and isinstance(data.get("details"), dict):
        data["details"] = {str(k): d for k, d in data["details"].items()}
    return out


def whole_json(send, file, rel):
    """In the phone app's reader: a JSON file of an upload, read whole (load_json)."""
    return load_json(file, rel)


def in_child(target, *args, found=None):
    """sandbox.run of read or parse_with, as the server reads an upload or a pull: found(NAME) as read finds its
    importer, and each ECG recording's samples it sent apart (_waves_apart) put back in its watch summary's
    "ecg_waves", in the order they were in, packed (ecg.as_text; ecg.waveform reads one). Refused (sandbox.Refused)
    past MAX_WAVE_SAMPLES or MAX_WAVE_BYTES. In phone mode, through the phone app's reader (as_text), whose recordings are
    checked to be ones (ecg.sound), and refused where they come any other way."""
    from .. import config, ecg, sandbox
    waves, counted = {}, [0, 0]   # samples, packed bytes

    def heard(message):
        if isinstance(message, (tuple, list)) and len(message) == 3 and message[0] == _WAVE:
            raw = message[2] if isinstance(message[2], bytes) else None
            counted[1] += len(raw or b"")
            if raw is None or counted[1] > MAX_WAVE_BYTES:
                raise sandbox.Refused()
            if config.PHONE:
                n = ecg.sound(message[1], raw) if isinstance(message[1], str) and message[1] not in waves else None
                if n is None:
                    raise sandbox.Refused()
                counted[0] += n
            else:
                try:   # unpacked only to check it and count its samples, then let go (#1186)
                    w = ecg.unpack(raw)
                except (OSError, EOFError, ValueError):
                    w = None
                if w is None:
                    raise sandbox.Refused()
                counted[0] += len(w["samples"])
                del w
            if counted[0] > MAX_WAVE_SAMPLES:
                raise sandbox.Refused()
            waves[message[1]] = ecg.as_text(raw)
        elif found:
            found(message)
    if config.PHONE:
        out = sandbox.run("server.importers:as_text", target, args, on_message=heard, most=sandbox.MAX_RESULT + MAX_WAVE_BYTES)
    else:
        out = sandbox.run(target, *args, on_message=heard)
    if config.PHONE and not _apart(out):
        raise sandbox.Refused()
    watch = ((out or {}).get("data") or {}).get("watch") if isinstance(out, dict) else None
    if waves and isinstance(watch, dict) and watch.get("ecg_waves") == {}:
        watch["ecg_waves"] = dict(reversed(waves.items()))   # sent last first (popitem)
    return out


def _apart(out):
    """(phone mode) Whether a reader's answer has read's shape as far as its recordings: none in it, as they come apart."""
    if out is None:
        return True
    data = out.get("data") if isinstance(out, dict) else 0
    watch = data.get("watch") if isinstance(data, dict) else None
    return (data is None or isinstance(data, dict)) and (
        watch is None or isinstance(watch, dict) and watch.get("ecg_waves", {}) == {})
