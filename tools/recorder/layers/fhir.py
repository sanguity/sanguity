"""The FHIR export with every part ticked, cycle records not.

The server writes the documents' files sorted by path, and a path begins with the document's id, which is random: the
comparison renames random values, but can't put entries back in order. So the recording says as "documents" whether the
server wrote them sorted ("by id") or not ("as written"), and writes sorted ones in the order bundle.json first mentions
them (README.md, The export layers)."""
import re

import canon

NAME = "fhir"

_DOCUMENT = re.compile(r"documents/([^/]+)/")


def record(run):
    from server import fhir_export, settings
    db, pid, uid = run.db, run.pid, run.uid
    p = fhir_export.plan(db, pid, fhir_export.parts_of(""))
    now = settings.local_now(db, uid)
    zone = settings.effective(db, None, uid)["dates.timeZone"][0] or None
    username = db.execute("SELECT username FROM users WHERE id=?", (uid,)).fetchone()["username"]
    data = b"".join(fhir_export.stream(p, username, now, zone))
    out = canon.zipped(data, as_given=lambda name: name.startswith("documents/"))
    out["entries"], documents = by_mention(out["entries"])
    return {"filename": fhir_export.filename(p["name"], now), "documents": documents, "zip": out}


def by_mention(entries):
    """(entries, what the server did). "by id": each document's files are together and the documents sorted by id; they
    are then put in the order bundle.json first mentions documents/<id>/. "as written": anything else, and the entries
    are left as they are. ValueError for a document bundle.json doesn't mention."""
    at = {i: m[1] for i, entry in enumerate(entries) if (m := _DOCUMENT.match(entry[0]))}
    if not at:
        return entries, "by id"
    bundle = {entry[0]: entry[1] for entry in entries}["bundle.json"]
    mentioned = {doc: bundle.find(f"documents/{doc}/") for doc in at.values()}
    if unmentioned := sum(n < 0 for n in mentioned.values()):
        raise ValueError(f"bundle.json never mentions {unmentioned} of the zip's documents")
    ids = list(at.values())
    if ids != sorted(ids):
        return entries, "as written"
    out = list(entries)
    for i, j in zip(at, sorted(at, key=lambda j: mentioned[at[j]])):   # (stable: a document's own files stay in order)
        out[i] = entries[j]
    return out, "by id"


def sections(value):
    """A large one by resource type, and each other entry of the zip. The bundle's numbers keep their text."""
    entries = value["zip"]["entries"]
    out = {"filename": value["filename"], "documents": value["documents"],
           "entries": [[name, *rest] for name, _, *rest in entries]}
    for name, content, *_ in entries:
        if name != "bundle.json":
            out[name] = content
            continue
        head, order = [], []
        for key, part in canon.loads(content):
            if key != "entry":
                head.append((key, part))
                continue
            for item in part:
                kind = dict(dict(item)["resource"])["resourceType"]
                order.append(kind)
                out.setdefault(kind, []).append(item)
        out["bundle"], out["order"] = canon.Obj(head), order
    return out
