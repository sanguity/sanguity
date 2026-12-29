"""What can be chosen at an export, and what an editor gets, where the profile has an editor beside its owner (nothing
elsewhere): the visit summary with conditions left out, another appointment, an earlier "since" day and labs of one's
own picking; the FHIR export with half the parts unticked, then the other half, and what each part alone takes with it
when unticked; and, as the first editor, the visit summary and Export everything (no activity log, their own Only me
items alone)."""
import collections, io, json, sys, zipfile

import canon

NAME = "choices"


def _summary(db, pid, uid, choose):
    """POST /api/profiles/{pid}/summary/preview and /pdf (routes_summary._build). choose(offered) -> the request."""
    from server import cycle_tracking, main, summary   # noqa: F401  (main: every section a feature adds is registered)
    offered = summary.options(db, pid, uid)
    if not cycle_tracking.is_on(db, pid):
        offered["sections"] = [x for x in offered["sections"] if x["id"] != "cycle"]
    asked = {"sections": [x["id"] for x in offered["sections"]][::-1], **choose(offered)}
    built = summary.build(db, pid, uid, db.execute("SELECT name FROM profiles WHERE id=?", (pid,)).fetchone()["name"], asked)
    pdf, fit = summary.render(built)
    return {"asked": asked, "summary": built, "fit": fit, "pdf": canon.pdf(pdf)}


def _some_left_out(offered):
    """A resolved condition and one whose name is part of another's left out (written untidily), the last appointment
    but one's place, the visit before last as "since", three labs beyond the key ones."""
    names = [c["name"] for c in offered["conditions"]]
    inside = next((n for n in names if any(n != other and n in other for other in names)), None)
    resolved = next((c["name"] for c in offered["conditions"] if c["status"] == "resolved" or c["status"] == "Resolved"), None)
    earlier = [v["date"] for v in offered["visits"] if v["date"] < offered["today"]]
    return {"leave_out": [f"  {n.upper()} " for n in (inside, resolved) if n],
            "appointment": min(1, len(offered["upcoming"]) - 1) if offered["upcoming"] else None,
            "since": earlier[1] if len(earlier) > 1 else None,
            "labs": [x["name"] for x in offered["labs"] if x["name"] not in offered["keyLabs"]][:3]}


def _all_left_out(offered):
    """Every condition left out, so the section goes; the first appointment."""
    return {"leave_out": [c["name"] for c in offered["conditions"]], "appointment": 0 if offered["upcoming"] else None}


def _fhir(run, keys):
    """GET /api/profiles/{pid}/export?format=fhir&include=… (main.profile_export)."""
    from server import fhir_export, settings
    db, pid, uid = run.db, run.pid, run.uid
    p = fhir_export.plan(db, pid, fhir_export.parts_of(",".join(keys)))
    now = settings.local_now(db, uid)
    zone = settings.effective(db, None, uid)["dates.timeZone"][0] or None
    username = db.execute("SELECT username FROM users WHERE id=?", (uid,)).fetchone()["username"]
    out = canon.zipped(b"".join(fhir_export.stream(p, username, now, zone)),
                       as_given=lambda name: name.startswith("documents/"))
    out["entries"], documents = sys.modules["recorder_layers_fhir"].by_mention(out["entries"])
    return {"parts": keys, "filename": fhir_export.filename(p["name"], now), "documents": documents, "zip": out}


def _without(run):
    """{part: {resource type or file folder: how many fewer}} of the FHIR export with that part alone unticked."""
    from server import fhir_export

    def counted(parts):
        p = fhir_export.plan(run.db, run.pid, set(parts))
        data = b"".join(fhir_export.stream(p, "recorder"))
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            got = collections.Counter(e["resource"]["resourceType"] for e in json.loads(z.read("bundle.json"))["entry"])
            got.update("files" for name in z.namelist() if name.startswith("documents/"))
            got.update("birthDate" for e in json.loads(z.read("bundle.json"))["entry"] if e["resource"].get("birthDate"))
        return got
    everything = counted(fhir_export.PART_KEYS)
    return {key: dict(everything - counted(k for k in fhir_export.PART_KEYS if k != key)) for key in fhir_export.PART_KEYS}


def _export(db, pid, editor):
    """GET /api/profiles/{pid}/export (main.profile_export) as an editor: no activity log."""
    from server import export, settings
    p = export.plan(db, pid, activity=False, reader=editor["id"])
    now = settings.local_now(db, editor["id"])
    data = b"".join(export.stream(p, editor["username"], now, uid=editor["id"]))
    theirs = sys.modules["recorder_layers_export"].THEIRS
    return {"filename": export.filename(p["name"], now),
            "zip": canon.zipped(data, as_given=lambda name: name.startswith(theirs))}


def sections(value):
    """A large one by each summary, each FHIR half and each zip entry, those split as the export layers split theirs, so
    that a difference is named."""
    fhir, export = (sys.modules[f"recorder_layers_{name}"].sections for name in ("fhir", "export"))
    out = {f"summary {n}": one for n, one in enumerate(value["summary"])}
    for n, half in enumerate(value["fhir"]):
        out[f"fhir {n}: parts"] = half["parts"]
        out.update({f"fhir {n}: {key}": part for key, part in fhir(half).items()})
    out["without"] = value["without"]
    out["editor summary"] = value["editor"]["summary"]
    out.update({f"editor export: {key}": part for key, part in export(value["editor"]["export"]).items()})
    return out


def record(run):
    from server import fhir_export
    db, pid, uid = run.db, run.pid, run.uid
    editor = db.execute("SELECT u.id, u.username FROM memberships m JOIN users u ON u.id=m.user_id "
                        "WHERE m.profile_id=? AND m.role='editor' ORDER BY u.id", (pid,)).fetchone()
    if editor is None:
        return None
    keys = fhir_export.PART_KEYS
    return {"summary": [_summary(db, pid, uid, choose) for choose in (_some_left_out, _all_left_out)],
            "fhir": [_fhir(run, keys[half::2]) for half in (0, 1)],
            "without": _without(run),
            "editor": {"summary": _summary(db, pid, editor["id"], lambda offered: {"appointment": 0 if offered["upcoming"] else None}),
                       "export": _export(db, pid, editor)}}
