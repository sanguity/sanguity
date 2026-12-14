"""Key documents (#1135): a document in the records marked as an advance directive, a power of attorney, a POLST and
the like, so it's one tap away (the Overview's Key documents, the palette) and the emergency card can say it's on file.

A mark is the profile's: owners and editors make, change and remove it in the document's drawer, with an optional
"kept at" note ("original in the hall desk; copy with Dr Lee"). Since DOC-2 (documents 3, #1401) a mark is a row of
the documents' catalogue (doccat.py) of Kind "key", its legal kind the row's keyKind, found by the record's key
(edits.key_of: its source key, else a content key), so it finds its document again after a re-import and goes with
the profile into the export and the backups. Marks made before are in the profile setting keyDocs (settings.py,
sealed, not on the Settings screen: {event key: {"kind", "kept"}}) until they're moved into the catalogue; until then
both are read (marks(), doccat.annotate), the setting's having the last word. A mark whose document is gone stays
stored, unapplied, until it comes back. doccat.annotate gives each marked event "keyDoc": {"kind", "kept"} as the
records are put together (records._assemble), and every reader of keyDoc reads it as it did.

The emergency card (emergency.py) says each "<kind>: on file (kept at ...)", never the document itself; the
lock-screen image doesn't.
"""

KINDS = {"advance_directive": "Advance directive or living will", "poa": "Healthcare power of attorney",
         "polst": "POLST or MOLST", "dnr": "DNR order", "organ": "Organ donation", "other": "Other key document"}
SAID = {**KINDS, "other": "Key document"}   # as the card says it
DOC_KINDS = ("document", "letter", "imaging", "study", "procedure", "visit", "contact", "message")   # what can hold a file
MOST, KEY_MOST, KEPT_MOST = 100, 400, 200


class KeyDocError(ValueError):
    """A mark that can't be made, said in plain language."""


def check(v):
    """The setting's value, cleaned: {key: {"kind", "kept"}}."""
    if not isinstance(v, dict):
        raise KeyDocError("Key documents must be a list of marks.")
    if len(v) > MOST:
        raise KeyDocError(f"At most {MOST} key documents.")
    out = {}
    for k, m in v.items():
        if not isinstance(k, str) or not k.strip() or len(k) > KEY_MOST or not isinstance(m, dict):
            raise KeyDocError("Each key document names its record.")
        if m.get("kind") not in KINDS:
            raise KeyDocError("A key document is an advance directive, a power of attorney, a POLST, a DNR order, "
                              "organ donation, or another key document.")
        kept = m.get("kept") or ""
        if not isinstance(kept, str):
            raise KeyDocError("Where it's kept is text.")
        kept = " ".join(kept.split())
        if len(kept) > KEPT_MOST:
            raise KeyDocError(f"Where it's kept is at most {KEPT_MOST} characters.")
        out[k] = {"kind": m["kind"], "kept": kept}
    return out


def marks(db, pid):
    """The profile's marks, {event key: {"kind", "kept"}}: the catalogue's rows of Kind "key" (doccat), and the keyDocs
    setting's marks not moved yet, which have the last word."""
    import json
    from . import crypto, doccat
    out = {}
    for r in db.execute("SELECT key, body FROM doc_catalog WHERE profile_id=?", (pid,)):
        b = json.loads(crypto.dec(r["body"]))
        if b.get("kind") == "key" and b.get("keyKind") in KINDS:
            out[crypto.dec(r["key"])] = {"kind": b["keyKind"], "kept": b.get("kept") or ""}
    return {**out, **doccat._setting_marks(db, pid)}


def on_card(data):
    """The emergency card's Key documents: [{"kind", "kept", "line"}], one line per kind, in KINDS' order."""
    seen = {}
    for e in (data or {}).get("events") or []:
        m = isinstance(e, dict) and not e.get("hidden") and e.get("keyDoc")
        if m and m["kind"] not in seen:
            seen[m["kind"]] = m
        elif m and m["kept"] and not seen[m["kind"]]["kept"]:
            seen[m["kind"]] = m
    return [{"kind": k, "kept": m["kept"], "line": f"{SAID[k]}: on file" + (f" (kept at {m['kept']})" if m["kept"] else "")}
            for k in KINDS if (m := seen.get(k))]
