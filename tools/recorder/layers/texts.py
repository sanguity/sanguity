"""The words the app keeps about labs and conditions: the explanations and the lab test pages as the records page reads
them, what "Start from a condition" offers this profile, and the conditions its problems suggest; nothing where the
profile has no records.

The two indexes are the same in every case, so only made/readers has them. The offer depends on the profile: it is in
full in made/readers and the child cases, and elsewhere a hash of it. The names of an explanation come in a set's order
but for its first, which the glossary titles it by (www/js/words.js): "first names" holds that one for each, and the
indexes' names are written sorted."""
import hashlib, json

import canon

NAME = "texts"


def _by_name(index):
    return {**index, "names": dict(sorted(index["names"].items()))}


def record(run):
    from server import explanations, lab_pages, presets, records
    db, pid, uid = run.db, run.pid, run.uid
    body = records.served(db, pid)
    if not body:
        return None
    offer = presets.offer(db, pid, uid)
    if not (run.case == "made/readers" or run.case.startswith("made/child")):
        offer = {"sha256": hashlib.sha256(canon.dumps(offer).encode("ascii")).hexdigest()}
    out = {"explanations": None, "pages": None, "first names": None, "offer": offer,
           "suggestions": presets.suggestions(presets.load(), json.loads(body).get("problems"))}
    if run.case == "made/readers":
        index = explanations.index()
        first = {}
        for name, n in index["names"].items():
            first.setdefault(n, name)
        out.update({"explanations": _by_name(index), "pages": _by_name(lab_pages.index()),
                    "first names": [first[n] for n in range(len(index["labs"]))]})
    return out
