"""The documents' catalogue (documents 3, #1401): what a person says about each document of the records, as its Kind,
From, tags, a note, where the paper is kept and whether it's filed.

A row of doc_catalog (schema step DOC-2) is one document's: its body is encrypted JSON holding only what is set,
`kind` (one of documents.KINDS), `keyKind` (one of keydocs.KINDS, only and always with kind "key"), `from`, `tags`
(ids of the profile's doc_tags), `note`, `kept` and `filed` (false only on a row an Add wrote, until it's filed). clean()
checks a change and gives the body it makes; put() keeps it.

A row is written under the key the corrections use for the document's first record (edits.key_of of the lowest id of
the records linking to the file, records.document_events) and found by a keyed hash of it (key_hash, records.key_hashes,
which stays the same across a rotation of the data key), from any of the keys a mark finds a record by
(edits.marked_keys), so a re-pull that gives the document a new id and its record a new event id keeps it, and so does
a rename or a re-date of a document with no source key (#1190). A row whose record is gone stays, unapplied, until it
comes back.

Key documents (#1135) are rows of Kind "key" since DOC-2. annotate() gives each record holding a file its document's
`doc` and derives `keyDoc` ({"kind": keyKind, "kept"}) for a record of Kind "key", so every reader of keyDoc (the
Overview, the palette, the search words, the drawer, the emergency card, keydocs.on_card) reads it as before. Until the
move from the keyDocs setting has run (documents 3's Task 4), a mark still in that setting is read as a row of Kind
"key" and has the last word over a row for the same key.
"""
import json
import re
import unicodedata

from . import crypto, documents, edits, keydocs

MAX_TAGS, TAGS_MOST, FROM_MOST, NOTE_MOST, KEPT_MOST, NAME_MOST, COLOURS = 200, 50, 200, 2000, keydocs.KEPT_MOST, 60, 12
FIELDS = ("kind", "keyKind", "from", "tags", "note", "kept", "filed")   # what a change can say; `ruled` is a later slice's

KEY_KIND_WORDS = ("A key document is an advance directive, a power of attorney, a POLST, a DNR order, organ donation, "
                  "or another key document.")
_LINES = re.compile(r"\r\n?|[  \x85\x0b\x0c]")


class CatalogError(ValueError):
    """A change the catalogue can't take, said in plain language."""


def _plain(c):
    """Whether a character is kept in a catalogue's text: no control (Cc), format (Cf: direction marks and overrides,
    zero-width ones), private-use, unassigned or surrogate character."""
    return unicodedata.category(c) not in ("Cc", "Cf", "Co", "Cn", "Cs")


def _folded(v):
    """One line of text, whitespace folded, the characters _plain() refuses removed."""
    if not isinstance(v, str):
        return None
    return " ".join("".join(c if _plain(c) or c.isspace() else "" for c in v).split())


def _note(v):
    """A note: its line breaks kept (as \\n), other control and format characters removed, each line's trailing spaces
    and the note's trailing blank lines trimmed."""
    if not isinstance(v, str):
        return None
    lines = _LINES.sub("\n", v).split("\n")
    lines = ["".join(c for c in line if _plain(c)).rstrip() for line in lines]
    return "\n".join(lines).rstrip()


def clean(change, tag_ids, was=None):
    """The body was (a row's, or none) with change's keys (FIELDS) made, checked: a key given as None or "" (or an
    empty list of tags) removes it. A Kind other than "key" drops keyKind; Kind "key" needs one, given or kept. tag_ids:
    the ids of the profile's tags. Raises CatalogError, in the words a person reads."""
    out = dict(was or {})
    if not isinstance(change, dict):
        raise CatalogError("There's nothing to change.")
    for k in FIELDS:
        if k not in change:
            continue
        v = change[k]
        if v is None or v == "" or (k == "tags" and v == []):
            out.pop(k, None)
            continue
        if k == "kind":
            if not isinstance(v, str) or v not in documents.KINDS:
                raise CatalogError("A document's Kind is one of the list.")
        elif k == "keyKind":
            if not isinstance(v, str) or v not in keydocs.KINDS:
                raise CatalogError(KEY_KIND_WORDS)
        elif k in ("from", "kept"):
            v = _folded(v)
            most, said = (FROM_MOST, "From") if k == "from" else (KEPT_MOST, "Kept at")
            if v is None or len(v) > most:
                raise CatalogError(f"{said} is at most {most} characters.")
        elif k == "note":
            v = _note(v)
            if v is None or len(v) > NOTE_MOST:
                raise CatalogError(f"A note is at most {NOTE_MOST:,} characters.")
        elif k == "tags":
            if not isinstance(v, list) or not all(isinstance(t, int) and not isinstance(t, bool) for t in v):
                raise CatalogError("That tag isn't one of this profile's.")
            v = list(dict.fromkeys(v))   # no repeats, in the order given
            if len(v) > TAGS_MOST:
                raise CatalogError(f"A document has at most {TAGS_MOST} tags.")
            if any(t not in tag_ids for t in v):
                raise CatalogError("That tag isn't one of this profile's.")
        elif k == "filed":
            if not isinstance(v, bool):
                raise CatalogError("Filed is yes or no.")
        if v in ("", []):
            out.pop(k, None)
        else:
            out[k] = v
    if out.get("kind") != "key":
        out.pop("keyKind", None)
    elif out.get("keyKind") not in keydocs.KINDS:
        raise CatalogError(KEY_KIND_WORDS)
    return out


def key_hash(db, key):
    """The keyed hash a row of the record key is found by (records.key_hashes, keyed by the pepper)."""
    from . import records
    return records.key_hashes(db, [key])[key]


def _dec(text):
    return json.loads(crypto.dec(text))


def row(db, pid, key):
    """{"id", "key", "body"} (decrypted) of the profile's row for the record key, or None."""
    r = db.execute("SELECT id, key, body FROM doc_catalog WHERE profile_id=? AND key_hash=?",
                   (pid, key_hash(db, key))).fetchone()
    return r and {"id": r["id"], "key": crypto.dec(r["key"]), "body": _dec(r["body"])}


def rows(db, pid):
    """{key_hash: body} of the profile's rows, each decrypted once."""
    return {r["key_hash"]: _dec(r["body"])
            for r in db.execute("SELECT key_hash, body FROM doc_catalog WHERE profile_id=?", (pid,))}


def put(db, pid, key, body, by):
    """Keep body (clean()'s) as the row of the record key: inserted (created_by, created) or replaced (changed_by,
    changed); an empty body deletes the row. Moves the records' revision. Call inside a transaction."""
    from . import db as dbm, records
    h = key_hash(db, key)
    if not body:
        db.execute("DELETE FROM doc_catalog WHERE profile_id=? AND key_hash=?", (pid, h))
    else:
        now = dbm.now()
        db.execute("""INSERT INTO doc_catalog(profile_id, key_hash, key, body, created_by, created) VALUES(?, ?, ?, ?, ?, ?)
                      ON CONFLICT(profile_id, key_hash) DO UPDATE SET key=excluded.key, body=excluded.body,
                      changed_by=excluded.created_by, changed=excluded.created""",
                   (pid, h, crypto.enc(key), records._enc(body), by, now))
    records._bump(db, pid)


def tags(db, pid):
    """The profile's tags, [{"id", "name", "colour"}], by name (ignoring case)."""
    out = [{"id": r["id"], "name": crypto.dec(r["name"]), "colour": r["colour"]}
           for r in db.execute("SELECT id, name, colour FROM doc_tags WHERE profile_id=?", (pid,))]
    return sorted(out, key=lambda t: (t["name"].casefold(), t["id"]))


def _setting_marks(db, pid):
    """The keyDocs setting's marks, {key: {"kind", "kept"}}, read as rows of Kind "key" until Task 4 moves them."""
    from . import settings
    return settings.stored(db, "profile", pid).get("keyDocs") or {}


def annotate(db, pid, data):
    """Each record holding a file gets its document's "doc": {kind, keyKind?, from?, tags (a list), note?, kept?,
    filed?}: the row of the document's first record (the lowest id of those linking to it), else the Kind the record
    its title is gives it (documents.title_record, documents.default_kind with its "docType"); every record holding
    the file gets the same. A record (one that can hold a
    document, keydocs.DOC_KINDS, or holds a file) whose own row is of Kind "key" gets "keyDoc": {"kind": keyKind,
    "kept"}. data["docTags"]: the profile's tags, when it has any. Called with the events as imported, edits made
    (records._assemble): found by the keys they were imported with (edits.marked_keys, #1190). No keyed hash is
    worked out when the profile has no row and no mark."""
    events = [e for e in data.get("events") or [] if isinstance(e, dict)]
    details = data.get("details") or {}
    files = {}   # event id: the document id its details link to (or the event's own, for a file not stored)
    for e in events:
        d = details.get(str(e.get("id")))
        if isinstance(d, dict) and d.get("type") == "file" and isinstance(d.get("url"), str):
            m = documents.DOC_URL.search(d["url"])
            files[e.get("id")] = m.group(1) if m else ("event", e.get("id"))
    have, marks = rows(db, pid), _setting_marks(db, pid)
    tag_list = tags(db, pid)
    own = {}   # event id: its own body (a row's, a setting's mark over it)
    if have or marks:
        held = [e for e in events if e.get("k") in keydocs.DOC_KINDS or e.get("id") in files]
        keys = {id(e): edits.marked_keys(e) for e in held}
        hashes = {} if not have else _hashes(db, {k for ks in keys.values() for k in ks})
        for e in held:
            body = next((have[hashes[k]] for k in keys[id(e)] if hashes.get(k) in have), None)
            m = next((marks[k] for k in keys[id(e)] if k in marks), None)
            if isinstance(m, dict) and m.get("kind") in keydocs.KINDS:
                body = {**(body or {}), "kind": "key", "keyKind": m["kind"]}
                body.pop("kept", None)
                if m.get("kept"):
                    body["kept"] = m["kept"]
            if body is not None:
                own[e.get("id")] = body
    for e in events:
        body = own.get(e.get("id"))
        if body and body.get("kind") == "key" and body.get("keyKind") in keydocs.KINDS:
            e["keyDoc"] = {"kind": body["keyKind"], "kept": body.get("kept") or ""}
    if files:
        by_id = {e.get("id"): e for e in events}
        first = {}
        for eid, doc in files.items():
            if doc not in first or eid < first[doc]:
                first[doc] = eid
        bills, known = documents._bills(data), {t["id"] for t in tag_list}
        order = None   # documents.details_order, built once a pass, when a document needs a default Kind
        made = {}
        holding = {}
        for eid, doc in files.items():
            holding.setdefault(doc, []).append(eid)
        for doc, eid in first.items():
            body = own.get(eid) or {}
            kind = body.get("kind")
            if not kind:   # (lead ruling F3) worked out from the record its title is, as documents.listed's title
                if order is None:
                    order = documents.details_order(data)
                t = documents.title_record(data, by_id, holding[doc], order)
                kind = documents.default_kind(by_id[t], bills, documents.doc_type(data, t))
            made[doc] = {**body, "kind": kind, "tags": [t for t in body.get("tags") or [] if t in known]}
        for eid, doc in files.items():
            by_id[eid]["doc"] = {**made[doc], "tags": list(made[doc]["tags"])}
    if tag_list:
        data["docTags"] = tag_list


def _hashes(db, keys):
    from . import records
    return records.key_hashes(db, keys)
