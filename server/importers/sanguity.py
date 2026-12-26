"""Sanguity's own records: a data.json folder (what build.py or demo/generate.py writes) or an unpacked export zip.

The smallest importer that keeps to the contract, and the one to copy when writing a new one (docs/importers.md).
The records are already in the shape Sanguity loads, so parse() only finds data.json, checks it, and points each
document link at the file in the upload. Source keys ("key" on events and lab series) pass through unchanged, so
records that first came from a FHIR or C-CDA import keep the key that importer gave them. An export's corrections,
journal, medication log and reminders (#589) are checked here (export.check_parts) and put back when the import is
saved (jobs._save, export.restore), each journal photo pointing at its file in the upload.

An export holds the records of every import of its profile, which load as one (#2041): two imports' lab days of a date
become one (one_import.join), and where the records came from more than one, each keeps which ("imp", numbered here), as
their keys are unique only within it (IMPORTS, importers.check).

In phone mode an export's settings, watch data and home readings come with its records (phone_move.read).
"""
import json, posixpath

from .. import config
from .common import Check, NOT_FINITE, finite_json, load_json, opened, took, under, whose

NAME = "sanguity"
LABEL = "Sanguity data or export"

IMPORTS = True   # (#2041) its events and lab series say which of the export's imports each came from

SIGNATURE = ('"events":', '"details":')
DATA_FILE = "sanguity-data"   # an import of a data file loaded from the command line (records.FORMAT)
SRC_FMT = "src_fmt"           # a lab's importer where it first came from (labmap.SRC_FMT, #1549)


def _data_file(files):
    """The upload's data.json: at the top, or one folder down (a zip that unpacks into a folder of its own)."""
    hits = sorted((p for p in files if posixpath.basename(p) == "data.json" and p.count("/") <= 1), key=lambda p: (p.count("/"), p))
    return hits[0] if hits else None


def _mentions(path, words):
    """Which of words the file has, read a megabyte at a time: in a big record's data.json (an export of years of
    records, #201) the events come after the profile-wide lists, the payments among them, far past the first 64 KB."""
    found, tail = set(), b""
    with opened(path) as f:
        while len(found) < len(words) and (piece := f.read(1 << 20)):
            chunk = tail + piece
            found.update(w for w in words if w.encode() in chunk)
            tail = chunk[-16:]
    return found


def _exported(files, rel):
    """Whether the data.json at rel is an Export everything's: Sanguity's own README.txt beside it."""
    readme = posixpath.join(posixpath.dirname(rel), "README.txt")
    if readme not in files:
        return False
    with opened(files[readme]) as f:
        return f.read(64).startswith(b"Sanguity export")


def own(files):
    """(#2042) The files of the upload's Export everything, by the names one gives them, the uploads it holds with
    them; none where data.json isn't an export's."""
    rel = _data_file(files)
    if not rel or not _exported(files, rel):
        return set()
    from .. import export
    base = posixpath.dirname(rel) + "/" if posixpath.dirname(rel) else ""
    return {p for p in files if p.startswith(base) and export.ALLOWED.match(p[len(base):])}


def exports(files):
    """(importers.unread) {folder: files} of each Export everything, by the names one gives its files, at any depth; one
    inside another's (an upload it holds) is that one's."""
    from .. import export
    roots = set()
    for rel in sorted((p for p in files if posixpath.basename(p) == "data.json"), key=lambda p: p.count("/")):
        base = rel[:rel.rfind("/") + 1]
        parts = base.split("/")[:-1]
        if any("".join(x + "/" for x in parts[:i]) in roots for i in range(len(parts))) or not _exported(files, rel):
            continue
        roots.add(base)
    return under(files, roots, lambda _, below: bool(export.ALLOWED.match(below)))


def reads(files):
    """(importers.unread) data.json, and the files of its export."""
    rel = _data_file(files)
    return {rel} | own(files) if rel else set()


def detect(files):
    rel = _data_file(files)
    if not rel:
        return 0.0
    with opened(files[rel]) as f:
        head = f.read(64 * 1024).decode("utf-8", "replace")
    if not head.lstrip().startswith("{"):
        return 0.0
    found = _mentions(files[rel], SIGNATURE)
    if SIGNATURE[0] not in found:
        return 0.0
    if _exported(files, rel):
        return 1.0
    return 0.9 if SIGNATURE[1] in found else 0.6


def _numbered(data):
    """(#2041) Each event's and lab series' "imp", the exporting install's import, which the record isn't (#1190: never
    compared or kept): gone, but where they come from more than one, a number of this upload's own, 1, 2 ... in the order
    met (none: 0), for what tells two imports' records of one key apart until it's saved (records.store drops it)."""
    recs = [x for x in data["events"] + (data["labs"] if isinstance(data["labs"], list) else []) if isinstance(x, dict)]
    from .. import one_import
    said, nums = [one_import.imp_of(x.pop("imp", None)) for x in recs], {None: 0}
    for v in said:
        nums.setdefault(v, len(nums))
    if len(set(said)) > 1:
        for x, v in zip(recs, said):
            x["imp"] = nums[v]


def _left_out(files, base):
    """What an export holds that an upload of it doesn't bring (the command line does), in words; "" with none."""
    out = []
    if posixpath.join(base, "watch", "daily.json") in files:
        out.append("watch and phone data and home readings (steps, sleep, blood pressure and the like)")
    rel, own = posixpath.join(base, "settings.json"), {}
    if rel in files:
        try:
            own = load_json(files[rel], rel, **finite_json([0]))
        except (ValueError, RecursionError):   # (not read: there, so said; never what stops the records)
            own = {"?": None}
    if isinstance(own, dict) and set(own) - {"_format", "_display"}:
        person = own.get("person") if isinstance(own.get("person"), dict) else {}
        card = own.get("emergency") or person.get("bloodType") or person.get("contacts")
        out.append("settings (milestones and the like" + (", and its emergency card)" if card else ")"))
    return " and its ".join(out)


def _whose(files, base):
    """Notes the profile an export says it's of (common.whose): its README's first line, and its settings' birth date."""
    name, own = "", {}
    try:
        with opened(files[posixpath.join(base, "README.txt")], "r", "utf-8") as f:
            first = f.readline(1000)
        name = first.partition(":")[2] if first.startswith("Sanguity export:") else ""
        own = load_json(files[posixpath.join(base, "settings.json")], "settings.json", **finite_json([0]))
    except (KeyError, OSError, ValueError, RecursionError):   # (none, or not read: nothing is said of it)
        pass
    of = own.get("person") if isinstance(own, dict) else None
    whose(name, of.get("birthDate") if isinstance(of, dict) else "")


def parse(files):
    rel = _data_file(files)
    if not rel:
        raise ValueError("There's no data.json in this upload.")
    left, spent = [0], [0]
    try:   # refused if it would take too much memory (#1186)
        data = load_json(files[rel], rel, spent, **finite_json(left))
    except (UnicodeDecodeError, json.JSONDecodeError) as e:
        raise ValueError(f"{rel} isn't readable JSON ({e.__class__.__name__}).") from None
    if left[0]:   # (#1217) NaN, Infinity or 1e999 (a payment's amount, say), which no browser's JSON.parse reads
        raise ValueError(f"{rel} holds {NOT_FINITE}, so it wasn't read.")
    if not isinstance(data, dict) or not isinstance(data.get("events"), list):
        raise ValueError(f"{rel} isn't Sanguity data: it has no list of events.")
    for k, empty in (("details", {}), ("labs", []), ("costs", [])):
        data.setdefault(k, empty)
    data.pop("oop", None)   # an export's out-of-pocket working (#55, oop.py): worked out again once loaded
    froms = data.get("imports") if isinstance(data.get("imports"), dict) else {}
    for s in data["labs"] if isinstance(data["labs"], list) else []:   # (#1549) a lab's importer, for its name matches
        of = froms.get(str(s.get("imp"))) if isinstance(s, dict) and s.get("imp") is not None else None
        fmt = of.get("format") if isinstance(of, dict) else None
        if isinstance(fmt, str) and fmt != DATA_FILE and SRC_FMT not in s:   # (one it came with first is kept)
            s[SRC_FMT] = fmt   # (checked as it's saved: records.store)

    base, warnings, missing, outside = posixpath.dirname(rel), [], 0, 0
    for d in data["details"].values() if isinstance(data["details"], dict) else []:
        if not isinstance(d, dict) or d.get("type") != "file" or not d.get("url") or not isinstance(d["url"], str):
            continue   # (one that isn't text: importers.check refuses it)
        url, _, frag = d["url"].partition("#")
        if "://" in url or url.startswith(("/", "records/", "api/")):
            outside += 1      # build.py's records/... links and the app's own links point outside the upload
            d["url"] = None
            continue
        inside = posixpath.normpath(posixpath.join(base, url)) if base else posixpath.normpath(url)
        if inside not in files:
            missing += 1
            d["url"] = None
            continue
        d["url"] = inside + ("#" + frag if frag else "")
    # an export's corrections, journal, medication log and reminders (#589): checked now, put back when it's saved
    # (export.restore); each journal photo names its file in the upload
    from .. import export, kinds, one_import
    if problems := kinds.wrong({"events": [], "details": {}, "labs": [], "costs": [], **{k: data[k] for k in kinds.KEPT if isinstance(data.get(k), list)}}):
        raise ValueError(f"{rel} can't be loaded: " + "; ".join(problems[:5]) + ".")   # (before their own checks, which count on these kinds)
    if config.PHONE:
        from .. import phone_move
        warnings += phone_move.too_fine(data)
    export.check_parts(data)
    one_import.join(data)   # (#2041) before the records' imports go
    _numbered(data)
    gone = 0
    for e in data.get("journal") or []:
        for ph in e.get("photos") or []:
            if isinstance(ph, dict) and isinstance(ph.get("file"), str):
                inside = posixpath.normpath(posixpath.join(base, ph["file"])) if base else posixpath.normpath(ph["file"])
                ph["file"] = inside if inside in files and not inside.startswith("../") else None
                gone += ph["file"] is None
    cards = 0
    for c in data.get("insurance") or []:   # (#1137) each insurance card's photos, the same way
        for side in ("front", "back"):
            if isinstance(c, dict) and isinstance(c.get(side), str):
                inside = posixpath.normpath(posixpath.join(base, c[side])) if base else posixpath.normpath(c[side])
                c[side] = inside if inside in files and not inside.startswith("../") else None
                cards += c[side] is None
    if cards:
        warnings.append(f"{cards} photo{'s' if cards != 1 else ''} of insurance cards {'are' if cards != 1 else 'is'} named in "
                        f"{rel} but not in the upload; the plans are kept without them.")
    if gone:
        warnings.append(f"{gone} photo{'s' if gone != 1 else ''} of the journal {'are' if gone != 1 else 'is'} named in "
                        f"{rel} but not in the upload; the entries are kept without them.")
    if config.PHONE:   # what an export holds besides comes too
        warnings += phone_move.read(files, base, data, spent, _exported(files, rel))
    elif _exported(files, rel) and (out := _left_out(files, base)):   # (#2042) said, never left out quietly
        warnings.append(Check(f"This export's {out} aren't added by an upload. The command in the export's README.txt "
                              "brings them back; keep the zip until then."))
    if missing:
        warnings.append(f"{missing} document{'s are' if missing != 1 else ' is'} linked in {rel} but not in the upload; "
                        "the records are kept without them.")
    if outside:
        warnings.append(f"{outside} document link{'s point' if outside != 1 else ' points'} outside the upload (to the "
                        "server's record folders); upload an export from the app to bring the documents along.")
    _whose(files, base)
    # an export whole, its uploads of other formats among it, which went out with it so as not to be lost; else what the records name
    took(rel, *own(files), *(ph["file"] for e in data.get("journal") or [] for ph in e.get("photos") or [] if isinstance(ph, dict) and isinstance(ph.get("file"), str)),
         *(c[side] for c in data.get("insurance") or [] if isinstance(c, dict) for side in ("front", "back") if isinstance(c.get(side), str)))
    return {"data": data, "warnings": warnings}
