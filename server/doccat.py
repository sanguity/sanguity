"""The documents' catalogue (documents 3, #1401): what a person says about each document of the records, as its Kind,
From, tags, a note, where the paper is kept and whether it's filed.

A row of doc_catalog (schema step DOC-2) is one document's: its body is encrypted JSON holding only what is set,
`kind` (one of documents.KINDS), `keyKind` (one of keydocs.KINDS, only and always with kind "key"), `from`, `tags`
(ids of the profile's doc_tags), `note`, `kept` and `filed` (false only on a row an Add wrote, until it's filed). clean()
checks a change and gives the body it makes; put() keeps it.

A row is written under the key the corrections use for the document's first record (edits.key_of of the lowest id of
the records linking to the file, one hidden or merged into another included, so hiding or merging it changes nothing here:
row_key) and found by a keyed hash of it (key_hash, records.key_hashes,
which stays the same across a rotation of the data key), from any of the keys a mark finds a record by
(edits.marked_keys), so a re-pull that gives the document a new id and its record a new event id keeps it, and so does
a rename or a re-date of a document with no source key (#1190). A row whose record is gone stays, unapplied, until it
comes back.

Key documents (#1135) are rows of Kind "key" since DOC-2. annotate() gives each record holding a file its document's
`doc` and derives `keyDoc` ({"kind": keyKind, "kept"}) for a record of Kind "key", so every reader of keyDoc (the
Overview, the palette, the search words, the drawer, the emergency card, keydocs.on_card) reads it as before. The marks
made before were the profile setting keyDocs: move_keydocs() makes them rows once (step DOC-2 sets the meta marker
MOVE), at the app's start and before a manage command that checks the key, and settings.put moves a mark stored in that
setting since (an old page, a settings import, a restore, the demo) as it's stored (move_profile). Nothing else reads
the setting.

Linked records (documents 3b, #1766). A reference names a record: {"type": "event", "key"} for an event (the key it was
stored with, edits.event_key), {"type": one of REC_TYPES, "id"} for one Sanguity keeps itself (a bill, a plan year, a
follow-up, a records request, a medication of the person's own, a journal entry, an appeal of a claim). A row of
doc_links is a person's only: 'linked' (a link made here) or 'unlinked' (hiding a link Sanguity made); its body,
encrypted, is {"doc": the document's key, "rec": the reference}. It's found by doc_hash, the document's key_hash (its
first record's key, as the catalogue's row), and rec_hash, the same keyed hash over the reference's canonical JSON
(rec_hash), both kept as they are across a rotation of the data key and a re-pull. The links Sanguity made (the records
holding the file, the results read from it, a typed bill whose file it is) are worked out, never stored. link() and
unlink() write the rows, within LINKS_MOST a document and PROFILE_LINKS_MOST a profile.
"""
import base64
import binascii
import collections
import contextvars
import hmac
import json
import os
import re
import unicodedata
import zipfile
import zlib

from . import crypto, db as dbm, documents, edits, keydocs

MAX_TAGS, TAGS_MOST, FROM_MOST, NOTE_MOST, KEPT_MOST, NAME_MOST, COLOURS = 200, 50, 200, 2000, keydocs.KEPT_MOST, 60, 12
MOVE_REPAIR = "doccat.keydocs"   # (repairs.py's name)
MOVE = "keydocs_moved"   # meta: the keyDocs settings' marks aren't moved into the catalogue yet (step DOC-2 sets it)
FIELDS = ("kind", "keyKind", "from", "tags", "note", "kept", "filed")   # what a change can say; `ruled` and `suggest` are the server's own (docrules.py), never a change's

KEY_KIND_WORDS = ("A key document is an advance directive, a power of attorney, a POLST, a DNR order, organ donation, "
                  "or another key document.")
_LINES = re.compile(r"\r\n?|[  \x85\x0b\x0c]")


class CatalogError(ValueError):
    """A change the catalogue can't take, said in plain language."""


class NotFound(CatalogError):
    """A document, a record or a link this profile hasn't (404): NO_SUCH, NO_REC or NO_LINK."""


def _plain(v, i):
    """Whether v's character i is kept in a catalogue's text: no control (Cc), format (Cf: direction marks and overrides,
    zero-width ones, but for an emoji's joiners), private-use, unassigned or surrogate character."""
    return unicodedata.category(v[i]) not in ("Cc", "Cf", "Co", "Cn", "Cs") or documents.joins_emoji(v, i)


def _folded(v):
    """One line of text, whitespace folded, the characters _plain() refuses removed."""
    if not isinstance(v, str):
        return None
    return " ".join("".join(c if _plain(v, i) or c.isspace() else "" for i, c in enumerate(v)).split())


def _note(v):
    """A note: its line breaks kept (as \\n), other control and format characters removed, each line's trailing spaces
    and the note's trailing blank lines trimmed."""
    if not isinstance(v, str):
        return None
    lines = _LINES.sub("\n", v).split("\n")
    lines = ["".join(c for i, c in enumerate(line) if _plain(line, i)).rstrip() for line in lines]
    return "\n".join(lines).rstrip()


def clean(change, tag_ids, was=None):
    """The body was (a row's, or none) with change's keys (FIELDS) made, checked: a key given as None or "" (or an
    empty list of tags) removes it. A Kind other than "key" drops keyKind; Kind "key" needs one, given or kept. tag_ids:
    the ids of the profile's tags. (documents 4, #1402) "suggest" takes only false (the suggestions from the document's
    text put away); what was's "ruled" and "suggest" hold is kept by any other change. Raises CatalogError, in the
    words a person reads."""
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
    if "suggest" in change:   # (documents 4) Not these, or Use these: the suggestions put away, never sent back in
        if change["suggest"] is not False:
            raise CatalogError("There's nothing to change.")
        out["suggest"] = False
    if out.get("kind") != "key":
        out.pop("keyKind", None)
    elif out.get("keyKind") not in keydocs.KINDS:
        raise CatalogError(KEY_KIND_WORDS)
    return out


NO_SUCH = "There's no such document in this profile's records."


def key_hash(db, key):
    """The keyed hash a row of the record key is found by (records.key_hashes, keyed by the pepper). A key that's empty
    or only spaces finds no record: NotFound(NO_SUCH), in words."""
    from . import records
    got = records.key_hashes(db, [key]).get(key) if isinstance(key, str) else None
    if not got:
        raise NotFound(NO_SUCH)
    return got


def row_key(db, pid, doc):
    """The key the document's catalogue row and links are kept under (annotate's, kept with the records): its first
    record's, hidden or merged away or not. NotFound(NO_SUCH) when no record shown holds it."""
    from . import records
    key = records.document_key(db, pid, doc) if isinstance(doc, str) else None
    if not key:
        raise NotFound(NO_SUCH)
    return key


def scan_key(db, pid, doc):
    """(#1398) The key of the document's first record (edits.key_of), kept beside its id in the details of results read from
    it, so they find it again when the documents get new ids; None when no record of the profile holds it."""
    try:
        return edits.key_of(first_event(db, pid, doc))
    except NotFound:
        return None


def first_event(db, pid, doc):
    """The stored body (edits._event, as imported) of the document's first record, the lowest id of the profile's
    records linking to it (records.document_events), with its "id": what its Title and Date corrections are kept
    under (its catalogue row: row_key). NotFound(NO_SUCH) when no record of the profile links to it."""
    from . import records
    ids = records.document_events(db, pid, [doc]) if isinstance(doc, str) else []
    if not ids:
        raise NotFound(NO_SUCH)
    try:
        e = edits._event(db, pid, ids[0])
    except edits.EditError:
        raise NotFound(NO_SUCH) from None
    return {**e, "id": ids[0]}


def _tag_moves(said, was, known):
    """(#1398) The tags a change names as add_tags and remove_tags (taken out of said), applied to the tags of the row as it
    is now: said["tags"] is then the whole list. A tag not of the profile's is refused, in words. -> (added, taken off)."""
    add, drop = said.pop("add_tags", None) or [], said.pop("remove_tags", None) or []
    for t in add:
        if not isinstance(t, int) or isinstance(t, bool) or t not in known:
            raise CatalogError(NO_TAG)
    drop = [t for t in drop if isinstance(t, int) and not isinstance(t, bool) and t in known]   # one deleted since, or not this profile's: nothing to take off
    if add or drop:
        held = [t for t in was.get("tags") or [] if t in known]
        said["tags"] = [t for t in held + [t for t in add if t not in held] if t not in drop]
    return add, drop


def _personal(body, said, added=()):
    """(#1398) A person's change that names a Kind or From, or adds a tag, is theirs even where it equals a rule's: that
    field's or tag's "ruled" entry is dropped from body (a copy), so a rule's Undo or a later Apply leaves it as chosen."""
    ruled = body.get("ruled")
    if not isinstance(ruled, dict):
        return body
    ruled = dict(ruled)
    for f in ("kind", "from"):
        if f in said:
            ruled.pop(f, None)
    if isinstance(ruled.get("tags"), dict):
        held = {t: v for t, v in ruled["tags"].items() if not (t.isdigit() and int(t) in set(added))}
        if held:
            ruled["tags"] = held
        else:
            ruled.pop("tags")
    out = {k: v for k, v in body.items() if k != "ruled"}
    if ruled:
        out["ruled"] = ruled
    return out


def _unchosen(was, said):
    """was, a row's body, as a change saying said files it: the Kind Other a document added on Documents waits in the
    Inbox with (doc_add) goes when it's filed with no Kind chosen, so it isn't taken for a person's and a rule may still
    set one (docrules.run); it's shown as the Kind its record gives, mostly Other. One a rule set stays."""
    if was.get("filed") is not False or was.get("kind") != "other" or "kind" in said or said.get("filed") is not True \
            or "kind" in (was.get("ruled") or {}):
        return was
    return {k: v for k, v in was.items() if k != "kind"}


def change(db, pid, key, change, by):
    """The row of the record key changed: change(was) gives the change (clean()'s keys) from the row's body now ({}
    when none), cleaned over it and kept (put). A document becoming a key document is refused past keydocs.MOST of
    them, as move_profile refuses a setting that would make more (so a later settings import or restore is never
    refused for it). Returns the body kept. Call inside a transaction; raises CatalogError, writing nothing."""
    have = row(db, pid, key)
    was = have["body"] if have else {}
    known = {t["id"] for t in tags(db, pid)}
    said = dict(change(was))
    add, _ = _tag_moves(said, was, known)   # (#1398) ticked and unticked tags, applied to the row as it is now
    body = clean(said, known, _unchosen(was, said))
    from . import docrules
    ruled, have = was.get("ruled") if isinstance(was.get("ruled"), dict) else {}, set(was.get("tags") or [])
    same = {f for f in ("kind", "from") if f in said and docrules._held(ruled.get(f)) and body.get(f) == ruled[f][1]}
    body = _personal(body, same, [t for t in body.get("tags") or [] if t in add or t not in have])   # (#1398) a choice equal to a rule's is the person's
    if body.get("kind") == "key" and was.get("kind") != "key":
        if sum(b.get("kind") == "key" for b in rows(db, pid).values()) >= keydocs.MOST:
            raise CatalogError(f"At most {keydocs.MOST} key documents.")
    put(db, pid, key, body, by)
    return body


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


def put(db, pid, key, body, by, bump=True):
    """Keep body (clean()'s) as the row of the record key: inserted (created_by, created) or replaced (changed_by,
    changed); an empty body deletes the row. Moves the records' revision (bump: not when the caller moves it once for
    several rows, docrules). Call inside a transaction."""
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
    if bump:
        records._bump(db, pid)


def move_keys(db, pid, moves, left=None):
    """(#1879) The profile's rows, and its doc_links' both sides (the document's: doc_hash and body.doc; documents 3b,
    an event record's: rec_hash and body.rec.key), under a key of moves ({old key: new key}, as edits.follow_rebuild
    and records.rekey_stamped move corrections) moved to the new key: its key_hash and its sealed key, so a document
    keeps its Kind, From, tags, note, Kept at, filed state and links, and a link keeps its record. A row already under
    the new key wins and the old one is deleted, as is a link left so (else rows() would still count it among the tags
    and key documents, and Export everything would carry its note). With `left` (a list), a row that can't be read or
    moved is named there and the rest go on; else the error is raised. Call inside the transaction that moves the
    corrections. Returns how many rows moved (catalogue rows, and links moved on their record side)."""
    from . import records
    moves = {k: v for k, v in (moves or {}).items() if isinstance(k, str) and k.strip() and isinstance(v, str) and v.strip() and k != v}
    if not moves:
        return 0
    hashes = records.key_hashes(db, [*moves, *moves.values()])
    old = {hashes[k]: k for k in moves}
    n, gone = 0, False
    for r in db.execute("SELECT id, key_hash FROM doc_catalog WHERE profile_id=?", (pid,)).fetchall():
        if r["key_hash"] not in old:
            continue
        to = moves[old[r["key_hash"]]]
        try:
            if db.execute("UPDATE OR IGNORE doc_catalog SET key_hash=?, key=? WHERE id=?",
                          (hashes[to], crypto.enc(to), r["id"])).rowcount:
                n += 1
            else:   # a row under the new key already: it wins
                db.execute("DELETE FROM doc_catalog WHERE id=?", (r["id"],))
                gone = True
        except Exception:   # weakened: re-raised unless a re-key collects it in `left`, as corrections are
            if left is None:
                raise
            left.append(f"catalogue row {r['id']}")
    for r in db.execute("SELECT id, doc_hash, body FROM doc_links WHERE profile_id=?", (pid,)).fetchall():
        if r["doc_hash"] not in old:
            continue
        to = moves[old[r["doc_hash"]]]
        try:
            body = _dec(r["body"])
            if isinstance(body, dict) and "doc" in body:
                body["doc"] = to
            if not db.execute("UPDATE OR IGNORE doc_links SET doc_hash=?, body=? WHERE id=?",
                              (hashes[to], records._enc(body), r["id"])).rowcount:
                db.execute("DELETE FROM doc_links WHERE id=?", (r["id"],))   # the link under the new key wins
            gone = True
        except Exception:   # weakened: re-raised unless a re-key collects it in `left`, as corrections are
            if left is None:
                raise
            left.append(f"document link {r['id']}")
    # (documents 3b) the record side: a link to an event under an old key moves to the new one, found by the hash of
    # its reference (no row decrypted to find them), after the document side so a row moved on both ends with both
    refs = {k: canon({"type": "event", "key": k}) for k in {*moves, *moves.values()}}
    rh = records.key_hashes(db, list(refs.values()))   # every reference's hash at once
    olds = {rh[refs[k]]: k for k in moves}
    for r in db.execute("SELECT id, rec_hash, body FROM doc_links WHERE profile_id=?", (pid,)).fetchall():
        if r["rec_hash"] not in olds:
            continue
        new_key = moves[olds[r["rec_hash"]]]
        to = {"type": "event", "key": new_key}
        try:
            body = _dec(r["body"])
            if not isinstance(body, dict):
                raise ValueError("not a link")
            body["rec"] = to
            if db.execute("UPDATE OR IGNORE doc_links SET rec_hash=?, body=? WHERE id=?",
                          (rh[refs[new_key]], records._enc(body), r["id"])).rowcount:
                n += 1
            else:   # the link under the new key wins
                db.execute("DELETE FROM doc_links WHERE id=?", (r["id"],))
            gone = True
        except Exception:   # weakened: re-raised unless a re-key collects it in `left`, as corrections are
            if left is None:
                raise
            left.append(f"document link {r['id']}")
    if n or gone:
        records._bump(db, pid)
    return n


def tags(db, pid, counts=False):
    """The profile's tags, [{"id", "name", "colour"}], by name (ignoring case); counts: each with "count", the number of
    the profile's catalogue rows holding it (the Profile page's Document tags card asks with it, lead ruling F10)."""
    out = [{"id": r["id"], "name": crypto.dec(r["name"]), "colour": r["colour"]}
           for r in db.execute("SELECT id, name, colour FROM doc_tags WHERE profile_id=?", (pid,))]
    if counts:
        held = [t for b in rows(db, pid).values() for t in set(b.get("tags") or [])]
        for t in out:
            t["count"] = held.count(t["id"])
    return sorted(out, key=lambda t: (t["name"].casefold(), t["id"]))


# ---------------------------------------------------------------- the profile's tags (documents 3's Task 6)

NO_TAG = "That tag isn't one of this profile's."


class TagConflict(CatalogError):
    """A tag that can't come back (restore_tag): its name taken since, or its id held by a tag of this profile (409)."""


def _tag_name(v):
    """A tag's name, folded (_folded); 1 to NAME_MOST characters, else CatalogError in words."""
    v = _folded(v)
    if not v or len(v) > NAME_MOST:
        raise CatalogError(f"A tag's name is 1 to {NAME_MOST} characters.")
    return v


def _colour(v):
    if not isinstance(v, int) or isinstance(v, bool) or not 0 <= v < COLOURS:
        raise CatalogError(f"A tag's colour is one of the {COLOURS}.")
    return v


def _named(db, pid, name, but=None):
    """The profile's tag (other than the id but) whose name is name ignoring case, or None."""
    return next((t for t in tags(db, pid) if t["id"] != but and t["name"].casefold() == name.casefold()), None)


def _an_id(tid):
    """Whether tid can be a tag's id: an integer SQLite holds (a larger one would be an OverflowError, a 500)."""
    return isinstance(tid, int) and not isinstance(tid, bool) and 1 <= tid < 2 ** 63


def _tag(db, pid, tid):
    """The profile's tag tid, {"id", "name", "colour"}; CatalogError(NO_TAG) when it isn't one of the profile's."""
    r = db.execute("SELECT id, name, colour FROM doc_tags WHERE id=? AND profile_id=?", (tid, pid)).fetchone() \
        if _an_id(tid) else None
    if r is None:
        raise CatalogError(NO_TAG)
    return {"id": r["id"], "name": crypto.dec(r["name"]), "colour": r["colour"]}


def make_tag(db, pid, name, colour, tid=None):
    """A new tag of the profile, {"id", "name", "colour"}: its name folded and unique on the profile ignoring case, its
    colour 0-11, at most MAX_TAGS. tid: restore_tag's, the id it had (never one another profile's tag holds:
    restore_tag refuses that first), refused (TagConflict) when a tag holds it or its name is taken since. Moves the records' revision. Call inside a transaction; raises CatalogError,
    in words, writing nothing."""
    name, colour = _tag_name(name), _colour(colour)
    if tid is not None:
        taken = _named(db, pid, name)
        if taken or db.execute("SELECT 1 FROM doc_tags WHERE id=?", (tid,)).fetchone():
            # the name of the tag made since, when it's this profile's; else the undo's own (never another profile's)
            raise TagConflict(f"A tag named {(taken or {}).get('name') or name} was made since, so this one can't come back.")
    elif _named(db, pid, name):
        raise CatalogError(f"There's a tag named {name} already.")
    if db.execute("SELECT COUNT(*) FROM doc_tags WHERE profile_id=?", (pid,)).fetchone()[0] >= MAX_TAGS:
        raise CatalogError(f"A profile has at most {MAX_TAGS} tags.")
    from . import records
    cur = db.execute("INSERT INTO doc_tags(id, profile_id, name, colour, created) VALUES(?, ?, ?, ?, ?)",
                     (tid, pid, crypto.enc(name), colour, dbm.now()))
    records._bump(db, pid)
    return {"id": cur.lastrowid, "name": name, "colour": colour}


def change_tag(db, pid, tid, name=None, colour=None):
    """The profile's tag tid renamed and/or recoloured (what's None is kept), checked as make_tag; returns it.
    CatalogError(NO_TAG) for a tag not the profile's. Moves the records' revision. Call inside a transaction."""
    was = _tag(db, pid, tid)
    if name is None and colour is None:
        raise CatalogError("There's nothing to change.")
    new = {**was}
    if name is not None:
        new["name"] = _tag_name(name)
        if _named(db, pid, new["name"], but=tid):
            raise CatalogError(f"There's a tag named {new['name']} already.")
    if colour is not None:
        new["colour"] = _colour(colour)
    from . import records
    db.execute("UPDATE doc_tags SET name=?, colour=? WHERE id=? AND profile_id=?",
               (crypto.enc(new["name"]), new["colour"], tid, pid))
    records._bump(db, pid)
    return new


def _bodies(db, pid, ids=None):
    """[(row id, body)] of the profile's catalogue rows (only those of ids, when given)."""
    rs = db.execute("SELECT id, body FROM doc_catalog WHERE profile_id=? ORDER BY id", (pid,))
    return [(r["id"], _dec(r["body"])) for r in rs if ids is None or r["id"] in ids]


def _rewrite(db, rid, body):
    """A row's body written again as it is otherwise (key, filed and who changed it kept: a tag's coming off or back
    is the tag's change, not the document's)."""
    from . import records
    db.execute("UPDATE doc_catalog SET body=? WHERE id=?", (records._enc(body), rid))


def delete_tag(db, pid, tid):
    """The profile's tag tid deleted and taken off every catalogue row holding it (each row read, changed, written,
    its filed kept: untagging is not filing). Returns {"undo": {"id", "name", "colour", "docs": [the rows' ids]}},
    what restore_tag takes. CatalogError(NO_TAG) for a tag not the profile's. Call inside a transaction."""
    from . import records
    t = _tag(db, pid, tid)
    docs = []
    for rid, body in _bodies(db, pid):
        if tid in (body.get("tags") or []):
            body["tags"] = [x for x in body["tags"] if x != tid]
            if not body["tags"]:
                del body["tags"]
            _rewrite(db, rid, body)
            docs.append(rid)
    db.execute("DELETE FROM doc_tags WHERE id=? AND profile_id=?", (tid, pid))
    records._bump(db, pid)
    return {"undo": {**t, "docs": docs, "sig": _undo_sign(db, pid, t, docs)}}


# (#1880) delete's undo is signed: restore_tag takes only one this install gave for this profile, so an editor can't
# craft one that puts the tag on rows it never held. The key is the pepper, as records.key_hash's and doc_sha's are
# (security.pepper_mac, under a label of its own); what's signed is the profile, the tag's id, name and colour, and
# the rows, which the signature carries (packed): the rows put back are those, never the ones sent beside it.
UNDO_LABEL = b"sanguity tag undo\x00"
UNDO_FORGED = "That Undo isn't the one this tag's deletion gave, so nothing was changed."


def _undo_mac(db, pid, tid, name, colour, packed):
    """The undo's MAC, 64 hex characters: profile, id, name and colour (as JSON, so no two read alike) and the packed
    rows."""
    from . import atrest, security as sec
    if sec._pepper is None:
        atrest.load_pepper(db)
    head = json.dumps([pid, tid, name, colour], ensure_ascii=False, separators=(",", ":"))
    return sec.pepper_mac(UNDO_LABEL + head.encode("utf-8", "surrogatepass") + b"\x00" + packed).hex()


def _undo_sign(db, pid, t, docs):
    """The "sig" of delete's undo: the rows packed (JSON, zlib, base64url), a dot, their MAC with the rest."""
    packed = zlib.compress(json.dumps(docs, separators=(",", ":")).encode("ascii"))
    return base64.urlsafe_b64encode(packed).decode("ascii") + "." + _undo_mac(db, pid, t["id"], t["name"], t["colour"], packed)


def _undo_docs(db, pid, undo):
    """The rows a genuine undo of the profile's signed (a list of ids); CatalogError(UNDO_FORGED) for any other: no
    signature, one altered, another profile's, or its id, name or colour changed. The MAC is checked before the rows
    are unpacked, so only what this install packed is ever unpacked."""
    sig, name, colour = undo.get("sig"), undo.get("name"), undo.get("colour")
    if not isinstance(sig, str) or sig.count(".") != 1 or not isinstance(name, str) \
            or not isinstance(colour, int) or isinstance(colour, bool):
        raise CatalogError(UNDO_FORGED)
    rows, mac = sig.split(".")
    try:
        packed = base64.urlsafe_b64decode(rows.encode("ascii"))
    except (ValueError, binascii.Error):   # not base64, or not ASCII: not a signature this install made
        raise CatalogError(UNDO_FORGED) from None
    if not hmac.compare_digest(mac.encode("utf-8", "surrogatepass"),
                               _undo_mac(db, pid, undo.get("id"), name, colour, packed).encode("ascii")):
        raise CatalogError(UNDO_FORGED)
    return json.loads(zlib.decompress(packed))


def restore_tag(db, pid, undo):
    """A deleted tag made again from delete_tag's undo, with its id, name and colour (TagConflict, writing nothing, when
    a tag named so was made since or one of the profile's holds its id), and put back, last, on those of undo's rows still the profile's
    (a row gone since skipped, as one holding TAGS_MOST tags already); CatalogError(NO_TAG) for an id
    no tag ever had or another profile's tag holds, whatever the name, CatalogError(UNDO_FORGED) for an undo not signed by delete_tag for this profile, or one whose
    docs name a row of the profile it doesn't (#1880; rows not the profile's are skipped, as before). Returns the tag.
    Call inside a transaction."""
    if not isinstance(undo, dict) or not isinstance(undo.get("docs"), list):
        raise CatalogError("There's nothing to change.")
    tid = undo.get("id")
    seq = db.execute("SELECT seq FROM sqlite_sequence WHERE name='doc_tags'").fetchone()
    if not _an_id(tid) or not seq or tid > seq[0] \
            or db.execute("SELECT 1 FROM doc_tags WHERE id=? AND profile_id<>?", (tid, pid)).fetchone():
        # an id AUTOINCREMENT never handed out was never a deleted tag's: made with it, a made-up undo would move the
        # table's sequence (to its end, 2**63-1, and no profile could make a tag again). Another profile's tag's id
        # reads the same, before the name is looked at, so it says nothing of that profile
        raise CatalogError(NO_TAG)
    t = make_tag(db, pid, undo.get("name"), undo.get("colour"), tid=tid)
    # (#1880) checked after make_tag's refusals, which say why a tag can't come back whatever the undo; a refusal
    # here leaves the tag just made to the caller's transaction, which undoes it
    signed = set(_undo_docs(db, pid, undo))
    sent = {d for d in undo["docs"] if isinstance(d, int) and not isinstance(d, bool)}
    if any(rid not in signed for rid, _ in _bodies(db, pid, sent)):   # one of the profile's rows it never held
        raise CatalogError(UNDO_FORGED)
    for rid, body in _bodies(db, pid, signed):
        have = body.get("tags") or []
        if tid not in have and len(have) < TAGS_MOST:
            body["tags"] = have + [tid]
            _rewrite(db, rid, body)
    return t


def annotate(db, pid, data):
    """Each record holding a file gets its document's "doc": {kind, keyKind?, from?, tags (a list), note?, kept?,
    filed?}: the row of the document's first record (the lowest id of those linking to it), else the Kind the record
    its title is gives it (documents.title_record, documents.default_kind with its "docType"); every record holding
    the file gets the same. A record holding a file whose document is of Kind "key" gets "keyDoc": {"kind": keyKind,
    "kept"}, all of them the same (from the first record's row, never a later record's own); a record with no file that
    can hold a document (keydocs.DOC_KINDS) gets it from its own row. data["docTags"]: the profile's tags, when it has any.
    (documents 4, #1402) A document's "doc" also has "ruled", what a rule set and still holds ({kind?, from?, tags?: {"<tag
    id>": rule id}}, docrules.served_ruled: only the profile's rules, only values still the rule's), and, in the Inbox
    only, "suggest" (its date, From and title suggested from its text); data["docRules"]: [{"id", "label", "on"}] of the
    profile's rules, when it has any (docrules.brief, one query). Called with the events as imported, edits made
    (records._assemble): found by the keys they were imported with (edits.marked_keys, #1190). No keyed hash is
    worked out when the profile has no row. (documents 3b) Then each document's links, as data[LINKS] (_links), which
    records._entry and assemble take out (settle_links) before anything is served."""
    events = [e for e in data.get("events") or [] if isinstance(e, dict)]
    details = data.get("details") or {}
    files = {}   # event id: the document id its details link to (or the event's own, for a file not stored)
    for e in events:
        d = details.get(str(e.get("id")))
        if isinstance(d, dict) and d.get("type") == "file" and isinstance(d.get("url"), str):
            m = documents.DOC_URL.search(d["url"])
            files[e.get("id")] = m.group(1) if m else ("event", e.get("id"))
    first = {}   # document id: the id of its first record (the lowest of those linking to it)
    for eid, doc in files.items():
        if doc not in first or eid < first[doc]:
            first[doc] = eid
    by_id = {e.get("id"): e for e in events}
    of = {doc: by_id[eid] for doc, eid in first.items() if isinstance(doc, str)}   # document id: the record its row and links are kept under
    kept = {}
    for e, url in data.pop(edits.FILES, None) or []:   # one of the records hidden or merged away: the first as imported
        if (m := documents.DOC_URL.search(url)) and m.group(1) in of:
            kept.setdefault(m.group(1), e)
    have = rows(db, pid)
    if kept:   # but where only the record shown has a row or a link (an earlier version kept them under it): that one
        said = {*have, *(r["doc_hash"] for r in link_rows(db, pid))}
        marks = {id(e): edits.marked_keys(e) for doc, k in kept.items() for e in (k, of[doc])} if said else {}
        its = _hashes(db, {k for ks in marks.values() for k in ks}) if said else {}
        has = lambda e: any(its.get(k) in said for k in marks.get(id(e), ()))   # noqa: E731
        kept = {doc: e for doc, e in kept.items() if has(e) or not has(of[doc])}
    of.update(kept)
    data[KEYS] = {doc: edits.key_of(e) for doc, e in of.items()}
    tag_list = tags(db, pid)
    from . import docrules
    brief = docrules.brief(db, pid)   # (documents 4) the rules, by their labels
    live = {r["id"] for r in brief}
    own = {}   # event id: its own body
    held = [e for e in events if e.get("k") in keydocs.DOC_KINDS or e.get("id") in files]
    if (seen := _SEEN.get()) is not None:   # (move_profile) the keys each record is found by, and the one it's kept under:
        # its document's first record's, for a record holding a file (its row is the document's)
        its = {e.get("id"): of.get(files.get(e.get("id")), e) for e in held}
        seen.extend((edits.marked_keys(e), edits.key_of(its[e.get("id")]), its[e.get("id")].get("id") != e.get("id")) for e in held)
    if have:
        held += list(kept.values())
        keys = {id(e): edits.marked_keys(e) for e in held}
        hashes = _hashes(db, {k for ks in keys.values() for k in ks})
        for e in held:
            body = next((have[hashes[k]] for k in keys[id(e)] if hashes.get(k) in have), None)
            if body is not None:
                own[e.get("id")] = body
    for e in events:   # a record holding a file: its document's mark, below
        body = None if e.get("id") in files else own.get(e.get("id"))
        if body and body.get("kind") == "key" and body.get("keyKind") in keydocs.KINDS:
            e["keyDoc"] = {"kind": body["keyKind"], "kept": body.get("kept") or ""}
    if files:
        bills, known = documents._bills(data), {t["id"] for t in tag_list}
        order = None   # documents.details_order, built once a pass, when a document needs a default Kind
        made = {}
        holding = {}
        for eid, doc in files.items():
            holding.setdefault(doc, []).append(eid)
        for doc, eid in first.items():
            body = own.get(of[doc]["id"] if doc in of else eid) or {}
            kind = body.get("kind")
            if not kind:   # (lead ruling F3) worked out from the record its title is, as documents.listed's title
                if order is None:
                    order = documents.details_order(data)
                t = documents.title_record(data, by_id, holding[doc], order)
                kind = documents.default_kind(by_id[t], bills, documents.doc_type(data, t))
            made[doc] = {**body, "kind": kind, "tags": [t for t in body.get("tags") or [] if t in known]}
            made[doc].pop("ruled", None)   # (documents 4) the server's own record, served only as served_ruled says
            sg = made[doc].pop("suggest", None)
            if (ruled := docrules.served_ruled(body, live, known)) is not None:
                made[doc]["ruled"] = ruled
            if isinstance(sg, dict) and sg and body.get("filed") is False:   # (only in the Inbox)
                made[doc]["suggest"] = sg
        for eid, doc in files.items():
            by_id[eid]["doc"] = {**made[doc], "tags": list(made[doc]["tags"])}
            if made[doc]["kind"] == "key" and made[doc].get("keyKind") in keydocs.KINDS:
                by_id[eid]["keyDoc"] = {"kind": made[doc]["keyKind"], "kept": made[doc].get("kept") or ""}
    if tag_list:
        data["docTags"] = tag_list
    if brief:
        data["docRules"] = brief
    _links(db, pid, data, events, details, files, of)


LINKS = "_docLinks"   # (documents 3b) each document's links, in the assembled data only until records._entry/assemble pop it
KEYS = "_docKeys"   # {document id: row_key's}, popped as LINKS is
MADE = "_docMade"   # (documents 3b) each document's links Sanguity made, hidden ones too: their rec_hashes, popped as LINKS is


def _links(db, pid, data, events, details, files, of):
    """(annotate's, documents 3b) data[LINKS] = {document id: its links}, each {"h" (the record's rec_hash), "type",
    "id"? (an event's served id, or the own row's), "from"?: "import", "gone"?: True, "hidden"?: True}: the links Sanguity made, in
    record order (each record holding the file, each whose details' scan.doc is the document's id, #1672), then each
    typed bill whose file is a record holding it; then the profile's rows of the document (found by its first record's
    edits.marked_keys, as the catalogue's row is): an 'unlinked' one hides the made link of its rec_hash, a 'linked' one
    adds a person's, oldest first. An event a person linked that the records no longer hold (its import undone) is
    "gone", with no id; one hidden on the Timeline (edits.apply's data[edits.HIDDEN], popped here) is "hidden", with no
    id, still a link (#1905); an own record's gone is settle_links'. Nothing (no keyed hash) for a profile with no
    document."""
    hidden = data.pop(edits.HIDDEN, None) or set()
    docs = {d for d in files.values() if isinstance(d, str)}
    if not docs:
        return
    made = {d: [] for d in docs}   # doc: [(reference, link)]
    by_key = None   # the key of each record holding a file: its document (built when a scanned result needs it)
    for e in events:
        eid = e.get("id")
        doc = files.get(eid)
        if doc in made:
            made[doc].append(({"type": "event", "key": edits.key_of(e)}, {"type": "event", "id": eid}))
        d = details.get(str(eid))
        scan = d.get("scan") if isinstance(d, dict) else None
        sdoc = scan.get("doc") if isinstance(scan, dict) else None
        if isinstance(scan, dict) and not (isinstance(sdoc, str) and sdoc in made) and isinstance(scan.get("key"), str):
            # (#1398) the document's id changed (an export, an import undone and loaded again): found by its first record's key
            if by_key is None:
                by_key = {}
                for x in events:
                    if x.get("id") in files:
                        k = edits.key_of(x)
                        by_key[k] = files[x["id"]] if by_key.get(k, files[x["id"]]) == files[x["id"]] else None   # a key naming two documents names none
            sdoc = by_key.get(scan["key"])
            if isinstance(sdoc, str) and sdoc in made:
                details[str(eid)] = {**d, "scan": {**scan, "doc": sdoc}}   # the drawer opens what is resolved here
        if isinstance(sdoc, str) and sdoc in made and sdoc != doc:
            made[sdoc].append(({"type": "event", "key": edits.key_of(e)}, {"type": "event", "id": eid}))
    oop = data.get("oop") if isinstance(data.get("oop"), dict) else {}
    for b in oop.get("bills") or []:
        doc = files.get(b.get("file")) if isinstance(b, dict) else None
        if doc in made and isinstance(b.get("id"), int):
            made[doc].append(({"type": "bill", "id": b["id"]}, {"type": "bill", "id": b["id"]}))
    hashes = _hashes(db, [canon(ref) for ms in made.values() for ref, _ in ms])
    out = {}
    for doc, ms in made.items():
        seen, out[doc] = set(), []
        for ref, x in ms:
            h = hashes[canon(ref)]
            if h not in seen:
                seen.add(h)
                out[doc].append({"h": h, **x, "from": "import"})
    data[MADE] = {doc: [x["h"] for x in ls] for doc, ls in out.items() if ls}   # before a person's rows hide any
    rows = link_rows(db, pid)
    if rows:
        doc_of = {}   # doc_hash: document, by any key its first record is found by
        keys = {doc: edits.marked_keys(of[doc]) for doc in docs}
        kh = _hashes(db, {k for ks in keys.values() for k in ks})
        for doc, ks in keys.items():
            for k in ks:
                if kh.get(k):
                    doc_of.setdefault(kh[k], doc)
        found = None   # an event's key: its id (built only when a person linked an event)
        for r in rows:
            doc = doc_of.get(r["doc_hash"])
            if doc is None:
                continue
            if r["state"] == "unlinked":
                out[doc] = [x for x in out[doc] if not (x["h"] == r["rec_hash"] and x.get("from"))]
                continue
            ref = r["rec"] if isinstance(r["rec"], dict) else {}
            if any(x["h"] == r["rec_hash"] for x in out[doc]):
                continue
            if ref.get("type") == "event" and isinstance(ref.get("key"), str):
                if found is None:
                    found = {}
                    for e in events:
                        for k in edits.marked_keys(e):
                            found.setdefault(k, e.get("id"))
                eid = found.get(ref["key"])
                mark = {"id": eid} if eid is not None else {"hidden": True} if ref["key"] in hidden else {"gone": True}
                out[doc].append({"h": r["rec_hash"], "type": "event", **mark})
            elif ref.get("type") in REC_TYPES and _an_id(ref.get("id")):
                out[doc].append({"h": r["rec_hash"], "type": ref["type"], "id": ref["id"]})
    data[LINKS] = out


def settle_links(data, made=None):
    """(documents 3b) data[LINKS] popped (none: {}): each link to a record Sanguity keeps itself marked "gone" when the
    assembled records no longer hold it (a bill or plan year in data["oop"], a follow-up, a records request, a journal
    entry, a medication of the person's own in data["medications"], or an appeal of a claim in data["appeals"]). Returns {document id: its links}. data[MADE]
    popped too; made (a dict): filled with {document id: frozenset of the rec_hashes of the links Sanguity made, the
    ones a person hid included} (what tells a hidden link the import still makes from one it no longer does)."""
    got = data.pop(MADE, None) if isinstance(data, dict) else None
    if isinstance(data, dict):
        data.pop(KEYS, None)   # (records._entry reads it first)
    if isinstance(made, dict) and isinstance(got, dict):
        made.update({d: frozenset(hs) for d, hs in got.items()})
    links = data.pop(LINKS, None) if isinstance(data, dict) else None
    if not links:
        return {}
    oop = data.get("oop") if isinstance(data.get("oop"), dict) else {}
    ids = lambda xs: {x.get("id") for x in xs or [] if isinstance(x, dict)}
    held = {"bill": ids(oop.get("bills")), "plan": ids(oop.get("plans")), "followup": ids(data.get("followups")),
            "request": ids(data.get("requests")), "journal": ids(data.get("journal")), "appeal": ids(data.get("appeals")),
            "med": {m["own"].get("id") for m in data.get("medications") or [] if isinstance(m, dict) and isinstance(m.get("own"), dict)}}
    for ls in links.values():
        for x in ls:
            if x["type"] in held and x["id"] not in held[x["type"]]:
                x["gone"] = True
    return links


def _hashes(db, keys):
    from . import records
    return records.key_hashes(db, keys)


# ---------------------------------------------------------------- several documents at once (documents 3's Task 7)

BULK_MOST = 500
BULK_FIELDS = ("add_tags", "remove_tags", "kind", "from", "filed")   # what a bulk can say


def bulk(db, pid, docs, change, by):
    """Several of the profile's documents changed at once (the Documents page's bulk bar): each document of docs still
    in the records (records.document_list) has its first record's row (as Details writes it, under edits.key_of)
    changed in only what change says, change being BULK_FIELDS' keys as sent (a key left out is kept): add_tags put
    on, last, where missing; remove_tags taken off; kind; from (None or "" removes it); and filed, which every bulk
    sets. A Key document keeps its Kind and legal kind (a bulk Kind passes it by; its tags, From and filed still
    change), so a bulk re-kind never takes one off the emergency card. A document no longer listed (its import undone since the page loaded, or never the profile's) is counted in
    "missing", its row never written. by: who. Returns {"changed": n, "missing": [those docs, as sent], "undo": change_undo's}.

    Refused (CatalogError, in words, writing nothing; every row is worked out before one is written): Kind "key" (a
    Key document needs its legal kind, set one document at a time); more than BULK_MOST documents; a change that says
    nothing, or no documents; a tag id, added or taken off, not one of the profile's; and what clean() refuses (a
    Kind not of the list, From too long, a document left with more than TAGS_MOST tags). Call inside a transaction."""
    from . import records
    if not isinstance(change, dict):
        raise CatalogError("There's nothing to change.")
    if change.get("kind") == "key":
        raise CatalogError("Key document is set one document at a time, with its legal kind.")
    if not isinstance(docs, list):
        raise CatalogError("There's nothing to change.")
    docs = list(dict.fromkeys(d for d in docs if isinstance(d, str)))
    if len(docs) > BULK_MOST:
        raise CatalogError(f"Choose at most {BULK_MOST} documents.")
    add, drop = change.get("add_tags") or [], change.get("remove_tags") or []
    said = {k: change[k] for k in ("kind", "from", "filed") if k in change}
    if "filed" in said and not isinstance(said["filed"], bool):
        raise CatalogError("Filed is yes or no.")
    if not docs or not (add or drop or said):
        raise CatalogError("There's nothing to change.")
    known = {t["id"] for t in tags(db, pid)}
    for t in (*add, *drop):
        if not isinstance(t, int) or isinstance(t, bool) or t not in known:
            raise CatalogError(NO_TAG)
    listed = (records.document_list(db, pid) or (None, {}))[1]
    have = rows(db, pid)   # one read: {key_hash: body}
    found = {}   # doc: its row's key (row_key)
    for d in docs:
        found[d] = records.document_key(db, pid, d) if d in listed else None
    hashes = records.key_hashes(db, [k for k in found.values() if isinstance(k, str)])
    missing = [d for d in docs if not hashes.get(found[d])]
    made = {}
    for d in docs:
        key = found[d]
        h = hashes.get(key)
        if not h or h in made:   # (gone; or two documents of one record: its one row)
            continue
        was = have.get(h) or {}
        was = {**was, "tags": [t for t in was.get("tags") or [] if t in known]} if "tags" in was else was
        step = {**said, "filed": True}
        if was.get("kind") == "key":   # (lead ruling) a Key document keeps its Kind and legal kind: never demoted in bulk
            step.pop("kind", None)
        if add or drop:
            held = was.get("tags") or []
            step["tags"] = [t for t in held + [t for t in add if t not in held] if t not in drop]
        made[h] = (key, _personal(clean(step, known, _unchosen(was, step)), step, add))
    for key, body in made.values():
        put(db, pid, key, body, by)
    return {"changed": len(docs) - len(missing), "missing": missing,
            "undo": change_undo(db, pid, [(h, have.get(h) or {}, body) for h, (_, body) in made.items()])}


# A change's Undo (Mark filed, and any change by the bulk bar). What undoes it is what each row held, which the page
# hasn't (whether nothing was set, what a rule had), so the reply gives it, packed and signed as a deleted tag's is
# (_undo_mac): an editor can't craft one that writes a row anything it never held.
CHANGE_LABEL = b"sanguity documents undo\x00"
CHANGE_FORGED = "That Undo isn't the one this change gave, so nothing was changed."
CHANGE_UNDO_MOST = 48_000   # characters: the API takes bodies of at most 64 KB; one longer isn't given


def _change_mac(db, pid, packed):
    from . import atrest, security as sec
    if sec._pepper is None:
        atrest.load_pepper(db)
    return sec.pepper_mac(CHANGE_LABEL + json.dumps([pid]).encode("ascii") + b"\x00" + packed).hex()


def change_undo(db, pid, changed):
    """The undo of rows just written, changed: [(key_hash, the body before ({}: no row), the body now)]: for each row that
    changed its id and {key: [before, now]} (None: not there), packed (JSON, zlib, base64url), a dot, and its MAC. A row
    going back to the Inbox names its Kind and From too, and which of them a rule set, changed or not: there a rule may
    replace them, so one set since keeps it filed, also the same one a rule had set. None when nothing changed or it would be longer than CHANGE_UNDO_MOST."""
    ids = {r["key_hash"]: r["id"] for r in db.execute("SELECT id, key_hash FROM doc_catalog WHERE profile_id=?", (pid,))}
    out = []
    for h, was, now in changed:
        keys = {k for k in {*was, *now} if was.get(k) != now.get(k)}
        if keys and h in ids:
            out.append([ids[h], {k: [was.get(k), now.get(k)] for k in sorted(keys | ({"kind", "from", "ruled"} if was.get("filed") is False else set()))}])
    if not out:
        return None
    packed = zlib.compress(json.dumps(out, separators=(",", ":")).encode("ascii"))
    token = base64.urlsafe_b64encode(packed).decode("ascii") + "." + _change_mac(db, pid, packed)
    return token if len(token) <= CHANGE_UNDO_MOST else None


def undo_change(db, pid, token):
    """A change undone, from change_undo's: each row still as the change left it, in what it changed, gets back what it
    held (deleted when it held nothing); one changed in that since is left whole and counted kept; one gone is passed by.
    A tag deleted since counts for nothing, and isn't put back. Returns {"restored", "kept"}. CatalogError(CHANGE_FORGED),
    writing nothing, for one this install didn't give for this profile. Call inside a transaction."""
    from . import records
    packed, _, mac = token.partition(".") if isinstance(token, str) else ("", "", "")
    try:
        packed = base64.urlsafe_b64decode(packed.encode("ascii"))
    except (ValueError, binascii.Error):   # not base64, or not ASCII: not one this install made
        raise CatalogError(CHANGE_FORGED) from None
    if not hmac.compare_digest(mac.encode("utf-8", "surrogatepass"), _change_mac(db, pid, packed).encode("ascii")):
        raise CatalogError(CHANGE_FORGED)
    known = {r[0] for r in db.execute("SELECT id FROM doc_tags WHERE profile_id=?", (pid,))}
    real = lambda k, v: ([t for t in v or [] if t in known] or None) if k == "tags" else v   # noqa: E731
    rows_ = dict(json.loads(zlib.decompress(packed)))
    restored = kept = 0
    for rid, body in _bodies(db, pid, rows_):
        if any(real(k, body.get(k)) != real(k, now) for k, (_, now) in rows_[rid].items()):
            kept += 1
            continue
        for k, (was, _) in rows_[rid].items():
            if (v := real(k, was)) is None:
                body.pop(k, None)
            else:
                body[k] = v
        if body:
            _rewrite(db, rid, body)
        else:
            db.execute("DELETE FROM doc_catalog WHERE id=?", (rid,))
        restored += 1
    if restored:
        records._bump(db, pid)
    return {"restored": restored, "kept": kept}


# ---------------------------------------------------------------- several documents as one zip (documents 3's Task 8)

ZIP_MOST = 200


def zip_names(listed, docs, exts):
    """[(doc, its name in the zip)] in the order of docs: documents.file_name of the title and day the page shows
    (listed: records.document_list's {doc: {"title", "t"}}) and the file's ext (exts: {doc: ext}), never anything a
    request sends, so a name has no folder, no "..", no control character (#1401: path traversal). A name met again,
    ignoring case (a zip opened on a case-blind file system), gets " (2)", " (3)" before its extension."""
    out, seen = [], set()
    for d in docs:
        x = listed.get(d) or {}
        whole = documents.file_name(x.get("title"), x.get("t"), exts.get(d))
        stem = documents.file_name(x.get("title"), x.get("t"), None)
        ext = whole[len(stem):]   # "" or ".pdf": file_name adds it only when it's a safe one
        name, n = whole, 1
        while name.casefold() in seen:
            n += 1
            name = f"{stem} ({n}){ext}"
        seen.add(name.casefold())
        out.append((d, name))
    return out


ZIP_FILES_MOST = 2000   # every file of the zip: the documents and the pictures and styles their HTML links (#1881)


def _safe_part(rel):
    """Whether an HTML record's part (export._parts' path relative to its folder) is fit for a zip entry: every step a
    plain name, never "..", ".", a hidden name, a backslash, a colon, any of <>"|*?, a control character, a name Windows
    keeps for a device (documents._DEVICES, whatever follows a dot) or one ending in a dot or a space, so the zip opens
    the same on any system and nothing lands outside the record's folder (#1881)."""
    def plain(x):
        return (x and not x.startswith(".") and not x.endswith((".", " ")) and not any(c in x for c in '\\:<>"|*?')
                and not any(ord(c) < 32 or ord(c) == 127 for c in x)
                and x.split(".", 1)[0].rstrip(" ").upper() not in documents._DEVICES)
    return all(plain(x) for x in rel.split("/"))


def zip_files(named, found):
    """[(name, path, ext)] the zip holds, from zip_names' [(doc, name)] and found ({doc: {"path", "ext"}}). An HTML
    record linking pictures or styles in its own folder (export._parts, as Export everything reads them: nothing outside
    it, no address elsewhere) goes in a folder of its own, named as the file without its extension, with them at the
    paths its links name, so it opens styled and with its pictures (#1881); every other document as it was."""
    from . import export, profiles as prof
    parts = {d: [r for r in export._parts(found[d]["path"]) if _safe_part(r)] if found[d]["ext"] in prof.HTML_DOCS else []
             for d, _ in named}
    taken = {name.casefold() for _, name in named}
    out = []
    for d, name in named:
        path, ext = found[d]["path"], found[d]["ext"]
        if not parts[d]:
            out.append((name, path, ext))
            continue
        stem = name.rsplit(".", 1)[0]   # (an HTML record's name always ends in .html or .htm: documents.file_name)
        folder, n = stem, 1
        while folder.casefold() in taken:
            n += 1
            folder = f"{stem} ({n})"
        taken.add(folder.casefold())
        out.append((f"{folder}/{name}", path, ext))
        base = os.path.dirname(path)
        for rel in parts[d]:
            out.append((f"{folder}/{rel}", os.path.join(base, *rel.split("/")), os.path.splitext(rel)[1].lstrip(".").lower()))
    return out


def zip_stream(files, now=None):
    """The zip of files ([(name, path, ext)]), a piece at a time as export.stream writes its own (export._Sink): each
    file decrypted through crypto.iter_file a chunk at a time and handed on as it's read, so neither the zip nor a file
    ever sits in memory whole, nor on disk. Stored as it is for export.STORED exts (already compressed), else deflated."""
    from . import clock, export
    stamp = (now or clock.now()).timetuple()[:6]
    sink = export._Sink()
    zf = zipfile.ZipFile(sink, "w", zipfile.ZIP_DEFLATED, compresslevel=6)
    for name, path, ext in files:
        i = zipfile.ZipInfo(name, stamp)
        i.compress_type = zipfile.ZIP_STORED if ext in export.STORED else zipfile.ZIP_DEFLATED
        i.external_attr = 0o600 << 16
        with zf.open(i, "w", force_zip64=True) as dst:
            for piece in crypto.iter_file(path):
                dst.write(piece)
                yield sink.take()
        yield sink.take()
    zf.close()
    yield sink.take()


# ---------------------------------------------------------------- Linked records (documents 3b)

REC_TYPES = ("bill", "plan", "followup", "request", "med", "journal", "appeal")   # a record Sanguity keeps itself (#1673: appeals of claims)
LINKS_MOST, PROFILE_LINKS_MOST = 200, 20000   # a person's rows (linked and unlinked) a document, and a profile
NO_REC = "There's no such record in this profile's records."
REC_WORDS = ("A record is an event, a bill, a plan year, a follow-up, a records request, a medication of your own, a "
             "journal entry or an appeal.")
NO_LINK = "That link isn't one of this document's."
LINKED_ALREADY = "That record is linked to this document already."
_REC_TABLES = {"bill": "cost_bills", "plan": "cost_plans", "followup": "followups", "request": "records_requests",
               "med": "med_entries", "journal": "journal", "appeal": "claim_appeals"}
_HEX32 = re.compile(r"[0-9a-f]{32}")


class LinkConflict(CatalogError):
    """A link there already (409)."""


def status_of(err):
    """The HTTP status of a link's CatalogError (#1904): 409 for LinkConflict, 404 for NotFound, else 400."""
    return 409 if isinstance(err, LinkConflict) else 404 if isinstance(err, NotFound) else 400


def check_rec_hash(h):
    """NotFound(NO_LINK) unless h is a rec_hash as rec_hash gives it (32 lowercase hex characters)."""
    if not isinstance(h, str) or not _HEX32.fullmatch(h):
        raise NotFound(NO_LINK)


def canon(ref):
    """A reference's canonical JSON: keys sorted, no spaces, as typed (it starts with "{", which a source key doesn't)."""
    return json.dumps(ref, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def rec_hash(db, ref):
    """The keyed hash a link's record is found by: records.key_hashes over canon(ref), so it stays the same across a
    rotation of the data key, and a reference never hashes as a record's source key does."""
    from . import records
    c = canon(ref)
    return records.key_hashes(db, [c])[c]


def ref_of(db, pid, rec):
    """A route's {type, id} checked and made the reference a link stores: an event's {"type": "event", "key"} (the key
    it was stored with, edits.event_key), else {"type", "id"} of the profile's own row (a medication only when it's one
    of the person's own). CatalogError(REC_WORDS) for what isn't a reference (400); NotFound(NO_REC) for a record this
    profile hasn't (404), whoever else's it is."""
    t = rec.get("type") if isinstance(rec, dict) else None
    rid = rec.get("id") if isinstance(rec, dict) else None
    if not isinstance(t, str) or t not in ("event", *REC_TYPES) or not _an_id(rid):
        raise CatalogError(REC_WORDS)
    if t == "event":
        try:
            return {"type": "event", "key": edits.event_key(db, pid, rid)}
        except edits.EditError:
            raise NotFound(NO_REC) from None
    r = db.execute(f"SELECT body FROM {_REC_TABLES[t]} WHERE id=? AND profile_id=?", (rid, pid)).fetchone()
    if r is None or (t == "med" and not (_dec(r["body"]) or {}).get("own")):
        raise NotFound(NO_REC)
    return {"type": t, "id": rid}


def link_rows(db, pid, doc_hash=None):
    """The profile's doc_links rows (only one document's, by its doc_hash, when given), oldest first, each body
    decrypted once: [{"id", "doc_hash", "rec_hash", "state", "doc" (its key), "rec" (its reference)}]."""
    sql, args = "SELECT id, doc_hash, rec_hash, body, state FROM doc_links WHERE profile_id=?", [pid]
    if doc_hash is not None:
        sql, args = sql + " AND doc_hash=?", args + [doc_hash]
    out = []
    for r in db.execute(sql + " ORDER BY created, id", args):
        body = _dec(r["body"]) or {}
        out.append({"id": r["id"], "doc_hash": r["doc_hash"], "rec_hash": r["rec_hash"], "state": r["state"],
                    "doc": body.get("doc"), "rec": body.get("rec")})
    return out


def _link_row(db, pid, dh, h):
    return db.execute("SELECT id, state FROM doc_links WHERE profile_id=? AND doc_hash=? AND rec_hash=?", (pid, dh, h)).fetchone()


def link_state(db, pid, doc_key, h):
    """The person's row of the document of the record key doc_key and the record of rec_hash h: 'linked', 'unlinked'
    (an import's link hidden) or None."""
    r = _link_row(db, pid, key_hash(db, doc_key), h)
    return r["state"] if r else None


def _room(db, pid, dh):
    """CatalogError, in words, when one more row would be past LINKS_MOST for the document or PROFILE_LINKS_MOST for
    the profile."""
    if db.execute("SELECT COUNT(*) FROM doc_links WHERE profile_id=? AND doc_hash=?", (pid, dh)).fetchone()[0] >= LINKS_MOST:
        raise CatalogError(f"A document links to at most {LINKS_MOST:,} records.")
    if db.execute("SELECT COUNT(*) FROM doc_links WHERE profile_id=?", (pid,)).fetchone()[0] >= PROFILE_LINKS_MOST:
        raise CatalogError(f"A profile keeps at most {PROFILE_LINKS_MOST:,} links between documents and records.")


def _add_link(db, pid, dh, h, doc_key, ref, state, by):
    from . import records
    _room(db, pid, dh)
    db.execute("INSERT INTO doc_links(profile_id, doc_hash, rec_hash, body, state, created_by, created) VALUES(?, ?, ?, ?, ?, ?, ?)",
               (pid, dh, h, records._enc({"doc": doc_key, "rec": ref}), state, by, dbm.now()))


def link(db, pid, doc_key, ref, by, made):
    """The document of the record key doc_key (its first record's, as first_event gives it) linked to the record of
    the reference ref (ref_of's). made: whether Sanguity makes this link itself, hidden or not (the listing's "made").
    A link the import made that a person hid (an 'unlinked' row) is shown again, the row deleted (Unlink's Undo), and
    when the import no longer makes it a person's 'linked' row is written in its place (else nothing would be linked);
    a link there already, made by Sanguity or a person, is LinkConflict; else a person's 'linked' row is written (by:
    who), within LINKS_MOST and PROFILE_LINKS_MOST. Returns the record's rec_hash. Moves the records' revision. Call inside a
    transaction; raises CatalogError, writing nothing. A link to an appeal makes a document of no Kind, or Other, an
    Appeal (#1673)."""
    from . import records
    dh, h = key_hash(db, doc_key), rec_hash(db, ref)
    r = _link_row(db, pid, dh, h)
    if r is not None and r["state"] == "unlinked":
        db.execute("DELETE FROM doc_links WHERE id=?", (r["id"],))
        if not made:   # hiding a link the import no longer makes: the person's own in its place
            _add_link(db, pid, dh, h, doc_key, ref, "linked", by)
    elif r is not None or made:
        raise LinkConflict(LINKED_ALREADY)
    else:
        _add_link(db, pid, dh, h, doc_key, ref, "linked", by)
    if ref.get("type") == "appeal":   # (#1673, design 5.3) a document linked to an appeal is an Appeal, unless a person set its Kind
        r = row(db, pid, doc_key)
        if (r["body"] if r else {}).get("kind") in (None, "other"):
            put(db, pid, doc_key, clean({"kind": "appeal"}, (), r["body"] if r else None), by)
    records._bump(db, pid)
    return h


def link_or_show(db, pid, doc_key, ref, by, made):
    """(#1904) The document of the record key doc_key linked to the record of ref as link does, saying what happened:
    "here" when it's linked already (a person's row, or the import's link not hidden), nothing written; "shown" when
    it was the import's link a person hid, shown again (Unlink's Undo); else "new", a person's row written. made as
    link's. Call inside a transaction; raises link's CatalogError (past the caps), writing nothing."""
    state = link_state(db, pid, doc_key, rec_hash(db, ref))
    if state == "linked" or state is None and made:
        return "here"
    link(db, pid, doc_key, ref, by, made)
    return "shown" if state == "unlinked" and made else "new"


def unlink(db, pid, doc_key, h, made, by=None):
    """The document of the record key doc_key's link to the record of rec_hash h taken off: a person's ('linked' row)
    deleted; and one Sanguity made (made: that link, {"h", "rec": its reference}, worked out on the server from the
    records, never sent) hidden by an 'unlinked' row, within the caps, also when a person's row of the same record was
    deleted (linked before the import made it: else the import's link would still be listed, and Unlink would look as
    if it did nothing). Returns whether it was the import's. NotFound(NO_LINK) when it's neither. Moves the records'
    revision. Call inside a transaction; raises CatalogError, writing nothing."""
    from . import records
    dh = key_hash(db, doc_key)
    check_rec_hash(h)
    r = _link_row(db, pid, dh, h)
    mine = r is not None and r["state"] == "linked"
    hides = isinstance(made, dict) and made.get("h") == h and isinstance(made.get("rec"), dict)
    if not mine and (r is not None or not hides):
        raise NotFound(NO_LINK)
    if mine:
        db.execute("DELETE FROM doc_links WHERE id=?", (r["id"],))
    if hides:
        _add_link(db, pid, dh, h, doc_key, made["rec"], "unlinked", by)
    records._bump(db, pid)
    return hides


def drop_links(db, pid, doc_key=None, ref=None):
    """(owner question 3) The profile's rows of a record or a document deleted: those of the record of reference ref
    (by its rec_hash: a person's Remove of a record Sanguity keeps itself) and/or of the document of the record key
    doc_key (by its doc_hash: a document's Delete). An import undone keeps them (a re-import brings its records back).
    Moves the records' revision only when it deleted one. Call inside the deletion's transaction. Returns how many."""
    from . import records
    n = 0
    if ref is not None:
        n += db.execute("DELETE FROM doc_links WHERE profile_id=? AND rec_hash=?", (pid, rec_hash(db, ref))).rowcount
    if doc_key is not None:
        n += db.execute("DELETE FROM doc_links WHERE profile_id=? AND doc_hash=?", (pid, key_hash(db, doc_key))).rowcount
    if n:
        records._bump(db, pid)
    return n


RELINK_MOST = BULK_MOST   # (#1897) the documents a Remove's reply names, and its Undo links again, at most


def links_to(db, pid, ref):
    """(#1897) The documents of profile pid linked to the record of reference ref, as the listing gives them
    (records.document_list): [{"doc": its id}], in the listing's order, the first RELINK_MOST (500) only, as many as
    the Undo's POST takes back. What a Remove's reply says, for its Undo (relink_plan, relink); called in its
    transaction before any write (drop_links)."""
    from . import records
    h = rec_hash(db, ref)
    out = [{"doc": doc} for doc, x in ((records.document_list(db, pid) or (None, {}))[1]).items()
           if any(y.get("h") == h for y in x.get("links") or [])]
    return out[:RELINK_MOST]


def relink_plan(db, pid, docs):
    """(#1897) A Remove's Undo, read before the add writes anything (a read of the records after a write in the same
    transaction would keep records built from it under the moved revision, there still when a refusal rolls it back):
    [(the document's key, the rec_hashes of the links Sanguity makes to it)] of each of docs (document ids, links_to's
    as the page sent them back) that's still a document of profile pid, read from the listing and row_key. One
    deleted since, or not of this profile, is left out without a word."""
    from . import records
    listed = (records.document_list(db, pid) or (None, {}))[1]
    out = []
    for doc in dict.fromkeys(d for d in docs if isinstance(d, str) and d in listed):
        try:
            key = row_key(db, pid, doc)
        except CatalogError:   # listed by no record now
            continue
        out.append((key, frozenset(listed[doc].get("made") or ())))
    return out


def relink(db, pid, ref, plan, by):
    """(#1897) relink_plan's documents linked to the record of reference ref (the add's new row), through link_or_show,
    which reads only doc_links and writes, never the records: whether a link is the import's is the plan's to say for
    this record (a record typed here is never the import's: its links come back as the person's, by). Returns how
    many were linked anew. Call inside the add's transaction, after the add; raises link's CatalogError past the caps."""
    h, n = rec_hash(db, ref), 0
    for key, made in plan:
        n += link_or_show(db, pid, key, ref, by, h in made) != "here"
    return n


# ---------------------------------------------------------------- Export everything and loading it (documents 3's Task 9)

KEY_MAX = 4000   # a row's key in an export, as export.KEY_MAX


def for_export(db, pid, rules=None):
    """(docCatalog, docTags) of data.json: [{key, kind?, keyKind?, from?, tags?, note?, kept?, filed?, suggest?, ruled?}]
    in row order, each row's tags by name (a tag gone left out; none: no "tags"), every row, its record still here or
    not; and [{name, colour}] of the profile's tags, by name. (documents 4, #1402) A row's "ruled" names each rule by its
    place in docRules (docrules.for_export; 0 for one gone) and each tag by name: {"kind"?: [place, value], "from"?:
    [place, value], "tags"?: [[name, place]]}, an Apply's stamp and before values left out; "suggest" as it is. rules:
    docrules.for_export's, read once by the export for docRules too (so the places are of the list it carries)."""
    from . import docrules
    tag_list = tags(db, pid)
    names = {t["id"]: t["name"] for t in tag_list}
    places = (rules or docrules.for_export(db, pid))[1]
    cat = []
    for r in db.execute("SELECT key, body FROM doc_catalog WHERE profile_id=? ORDER BY id", (pid,)):
        body = _dec(r["body"])
        held = [names[t] for t in body.pop("tags", None) or [] if t in names]
        ruled = _ruled_out(body.pop("ruled", None), places, names)
        cat.append({"key": crypto.dec(r["key"]), **body, **({"tags": held} if held else {}), **({"ruled": ruled} if ruled else {})})
    return cat, [{"name": t["name"], "colour": t["colour"]} for t in tag_list]


def _ruled_out(ruled, places, names):
    """A row's ruled as an export carries it (for_export), or None."""
    from . import docrules
    if not isinstance(ruled, dict):
        return None
    out = {f: [places.get(h[0], 0), h[1]] for f in ("kind", "from") if docrules._held(h := ruled.get(f))}
    held = ruled.get("tags") if isinstance(ruled.get("tags"), dict) else {}
    tags = [[names[int(t)], places.get(docrules.rid(x), 0)] for t, x in held.items() if t.isdigit() and int(t) in names]
    if tags:
        out["tags"] = tags
    return out or None


RULED_WORDS = "its rules' record isn't one Sanguity makes"


def _ruled_from_export(v):
    """An export's row's "ruled", checked: {"kind"?: [place, a Kind not "key"], "from"?: [place, From], "tags"?: [[a
    tag's name, place]]}, each place 0 to docrules.MOST; else ValueError(RULED_WORDS)."""
    from . import docrules
    place = lambda p: isinstance(p, int) and not isinstance(p, bool) and 0 <= p <= docrules.MOST   # noqa: E731
    if not isinstance(v, dict) or set(v) - {"kind", "from", "tags"}:
        raise ValueError(RULED_WORDS)
    out = {}
    for f in ("kind", "from"):
        if f not in v:
            continue
        h = v[f]
        if not (isinstance(h, list) and len(h) == 2 and place(h[0])):
            raise ValueError(RULED_WORDS)
        val = h[1] if f == "kind" else _folded(h[1])
        if not (isinstance(val, str) and val in documents.KINDS and val != "key" if f == "kind" else val and len(val) <= FROM_MOST):
            raise ValueError(RULED_WORDS)
        out[f] = [h[0], val]
    if "tags" in v:
        if not isinstance(v["tags"], list) or len(v["tags"]) > MAX_TAGS:
            raise ValueError(RULED_WORDS)
        out["tags"] = []
        for t in v["tags"]:
            if not (isinstance(t, list) and len(t) == 2 and place(t[1])):
                raise ValueError(RULED_WORDS)
            try:
                out["tags"].append([_tag_name(t[0]), t[1]])
            except CatalogError:
                raise ValueError(RULED_WORDS) from None
    return out


def from_export(x):
    """One entry of an export's docCatalog, checked: {"key", "body" (clean()'s, without tags, with its "suggest",
    docsuggest.from_export's), "tags" (names, folded, 1 to NAME_MOST characters, no repeats ignoring case, at most
    TAGS_MOST), "ruled" (_ruled_from_export's, or None)}. ValueError (CatalogError in the catalogue's words) saying why
    it can't be loaded."""
    if not isinstance(x, dict):
        raise ValueError("it isn't an object")
    key = x.get("key")
    if not isinstance(key, str) or not key.strip() or len(key) > KEY_MAX:
        raise ValueError(f"its key isn't text of at most {KEY_MAX} characters")
    names = x.get("tags") if x.get("tags") is not None else []
    if not isinstance(names, list):
        raise CatalogError(f"A tag's name is 1 to {NAME_MOST} characters.")
    held = {}
    for n in names:
        n = _tag_name(n)
        held.setdefault(n.casefold(), n)
    if len(held) > TAGS_MOST:
        raise CatalogError(f"A document has at most {TAGS_MOST} tags.")
    change = {k: x[k] for k in FIELDS if k in x and k != "tags"}
    if "filed" in change and change["filed"] is None:
        change.pop("filed")
    ruled = _ruled_from_export(x["ruled"]) if x.get("ruled") is not None else None   # (documents 4)
    body = clean(change, set())
    if x.get("suggest") is not None:
        from . import docsuggest
        body["suggest"] = docsuggest.from_export(x["suggest"])
    return {"key": key, "body": body, "tags": list(held.values()), "ruled": ruled}


def tag_from_export(x):
    """One entry of an export's docTags, checked: {"name", "colour"}, or ValueError in the catalogue's words."""
    if not isinstance(x, dict):
        raise ValueError("it isn't an object")
    return {"name": _tag_name(x.get("name")), "colour": _colour(x.get("colour"))}


def restore(db, pid, cat, tag_list, places=None):
    """An export's catalogue put back into profile pid (export.restore, inside its transaction): cat from_export's
    entries, tag_list tag_from_export's. Tags first: each matched to one of the profile's by name ignoring case (the
    profile's kept as it is), else made (make_tag: at most MAX_TAGS); a name a row holds that the list hasn't is made
    with colour 0. Then each row by its key: one the profile has already (or met earlier in cat) is left as it is and
    counted "here", else written (put, by nobody), its tags the profile's ids, its ruled's rules the ids places gives
    (docrules.restore's {place: id}; 0, no rule, for one it hasn't) and its tags the profile's (a name it hasn't left
    out). Refused (CatalogError, in words; the caller's transaction undoes what was written) when the rows would make
    the profile hold more than keydocs.MOST key documents. Returns (rows added, rows here)."""
    have = {t["name"].casefold(): t["id"] for t in tags(db, pid)}

    def tag_id(name, colour=0):
        if name.casefold() not in have:
            have[name.casefold()] = make_tag(db, pid, name, colour)["id"]
        return have[name.casefold()]

    for t in tag_list:
        tag_id(t["name"], t["colour"])
    for x in cat:
        for n in x["tags"]:
            tag_id(n)
    rows_now = rows(db, pid)
    keys = sum(b.get("kind") == "key" for b in rows_now.values())
    hashes = _hashes(db, [x["key"] for x in cat])
    seen, new = set(rows_now), []
    cat = [x for x in cat if x["body"] or x["tags"] or x.get("ruled")]   # (an entry that says nothing makes no row)
    for x in cat:
        h = hashes.get(x["key"])
        if not h:
            raise NotFound(NO_SUCH)
        if h in seen:
            continue
        seen.add(h)
        new.append(x)
    if new and keys + sum(x["body"].get("kind") == "key" for x in new) > keydocs.MOST:
        raise CatalogError(f"At most {keydocs.MOST} key documents.")
    places = places or {}
    for x in new:
        ids = list(dict.fromkeys(have[n.casefold()] for n in x["tags"]))
        body = {**x["body"], **({"tags": ids} if ids else {})}
        r = x.get("ruled") or {}
        ruled = {f: [places.get(r[f][0], 0), r[f][1]] for f in ("kind", "from") if f in r}
        held = {str(have[n.casefold()]): places.get(p, 0) for n, p in r.get("tags") or () if n.casefold() in have}
        if held:
            ruled["tags"] = held
        put(db, pid, x["key"], {**body, **({"ruled": ruled} if ruled else {})}, None)
    return len(new), len(cat) - len(new)


def links_for_export(db, pid):
    """(documents 3b) docLinks of data.json: [{"doc" (the document's key), "rec" (its record's reference), "state"}],
    every row of the profile in link_rows' order, its record still here or not. A record Sanguity keeps itself keeps its
    row id, as its own part of data.json lists it (journal, followups...), so restore_links finds the row it's written
    as."""
    return [{"doc": r["doc"], "rec": r["rec"], "state": r["state"]} for r in link_rows(db, pid)
            if isinstance(r["doc"], str) and isinstance(r["rec"], dict)]


def link_from_export(x):
    """One entry of an export's docLinks, checked: {"doc", "rec" (only what a reference holds), "state"}, or ValueError
    (CatalogError in the links' words for a record that isn't a reference) saying why it can't be loaded."""
    if not isinstance(x, dict):
        raise ValueError("it isn't an object")
    doc = x.get("doc")
    if not isinstance(doc, str) or not doc.strip() or len(doc) > KEY_MAX:
        raise ValueError(f"its document's key isn't text of at most {KEY_MAX} characters")
    rec = x.get("rec") if isinstance(x.get("rec"), dict) else {}
    t = rec.get("type")
    if t == "event":
        key = rec.get("key")
        if not isinstance(key, str) or not key.strip() or len(key) > KEY_MAX:
            raise CatalogError(REC_WORDS)
        ref = {"type": "event", "key": key}
    elif isinstance(t, str) and t in REC_TYPES and _an_id(rec.get("id")):
        ref = {"type": t, "id": rec["id"]}
    else:
        raise CatalogError(REC_WORDS)
    if x.get("state") not in ("linked", "unlinked"):
        raise ValueError("its state isn't linked or unlinked")
    return {"doc": doc, "rec": ref, "state": x["state"]}


def restore_links(db, pid, links, idmap):
    """An export's links put back into profile pid (export.restore, inside its transaction, after the parts they name):
    links link_from_export's. An event's reference is written as it is (by its key: its record here or not, as the
    catalogue's rows are); one of a record Sanguity keeps itself through idmap ({(type, the id the export lists it by):
    the id of the row written, or of the one found here}), none there: dropped and counted, never an error. A row of the
    same document and record already (the profile's, or met earlier in links) is left as it is and counted "here". Within
    LINKS_MOST a document and PROFILE_LINKS_MOST a profile, else CatalogError in words (the caller's transaction undoes
    what was written). Returns (added, here, dropped)."""
    from . import records
    keep = []
    dropped = 0
    for x in links:
        ref = x["rec"]
        if ref["type"] != "event":
            got = idmap.get((ref["type"], ref["id"]))
            if got is None:
                dropped += 1
                continue
            ref = {"type": ref["type"], "id": got}
        keep.append((x["doc"], ref, x["state"]))
    if not keep:
        return 0, 0, dropped
    docs = _hashes(db, [d for d, _, _ in keep])
    recs = records.key_hashes(db, [canon(r) for _, r, _ in keep])
    seen = {(r["doc_hash"], r["rec_hash"]) for r in db.execute("SELECT doc_hash, rec_hash FROM doc_links WHERE profile_id=?", (pid,))}
    per_doc = collections.Counter(dh for dh, _ in seen)
    total, added, here, now = len(seen), 0, 0, dbm.now()
    for doc, ref, state in keep:
        dh, h = docs[doc], recs[canon(ref)]
        if (dh, h) in seen:
            here += 1
            continue
        if per_doc[dh] >= LINKS_MOST:
            raise CatalogError(f"A document links to at most {LINKS_MOST:,} records.")
        if total >= PROFILE_LINKS_MOST:
            raise CatalogError(f"A profile keeps at most {PROFILE_LINKS_MOST:,} links between documents and records.")
        db.execute("INSERT INTO doc_links(profile_id, doc_hash, rec_hash, body, state, created_by, created) VALUES(?, ?, ?, ?, ?, NULL, ?)",
                   (pid, dh, h, records._enc({"doc": doc, "rec": ref}), state, now))
        seen.add((dh, h))
        per_doc[dh] += 1
        total += 1
        added += 1
    if added:
        records._bump(db, pid)
    return added, here, dropped


# ---------------------------------------------------------------- the Key documents' move (documents 3's Task 4)

_SEEN = contextvars.ContextVar("doccat_seen", default=None)   # move_profile's: what annotate saw of the records


def _kept_under(db, pid, marks):
    """{mark key: the key its row is written under}: edits.key_of of the record the mark finds (as annotate finds it:
    the first of a record's edits.marked_keys a mark is under), so a mark of a keyless record kept under the content
    key it's shown by (renamed since) becomes a row under the key its record was stored with, the key a Delete takes
    the row by (doc_add._drop_catalogue). A mark of a record holding a file goes under the key of the file's first
    record (the lowest id linking to it), the document's row, as a mark made since is (routes_keydocs). A mark no record
    answers to keeps its own key. The records are put together to tell (a move is once, or a stored setting's). Also
    returns the set of marks found on such a later record (move_profile merges those into a row already there)."""
    from . import records
    seen = []
    token = _SEEN.set(seen)
    try:
        records.assemble(db, pid)
    finally:
        _SEEN.reset(token)
    out, rank, later = {}, {}, {}
    for keys, own, is_later in seen:
        for i, k in enumerate(keys):
            if k in marks and (k not in rank or i < rank[k]):
                out[k], rank[k], later[k] = own, i, is_later
    return {k: out.get(k, k) for k in marks}, {k for k in marks if later.get(k)}


def _also_marked(body, marks):
    """(#1398) body with a line added to its note for each of marks, the key document marks that a document's one legal kind
    couldn't hold ("Also marked as <the kind's words> (kept at <place>) before this version."), each only where the note
    stays within NOTE_MOST (the person's own words are never cut) and doesn't say it already. -> (body, put in, left out)."""
    note, put_in, left = body.get("note") or "", 0, 0
    for m in marks:
        line = f"Also marked as {keydocs.KINDS.get(m.get('kind'), m.get('kind'))}" + (f" (kept at {m['kept']})" if m.get("kept") else "") + " before this version."
        if line in note.split("\n"):
            continue
        more = f"{note}\n{line}" if note else line
        if len(more) > NOTE_MOST:
            left += 1
        else:
            note, put_in = more, put_in + 1
    return ({**body, "note": note} if note else body), put_in, left


def move_profile(db, pid, marks=None, merge_later=False):
    """The profile's keyDocs setting (marks: its value, keydocs.check's; else read) made rows of the catalogue, each
    {"kind": "key", "keyKind", "kept", "filed": true}, and the setting put to {}. A key that has a row already keeps
    that row exactly as it is (spec 5.1), but, with merge_later (the start-up move only, move_keydocs), for a mark of a
    later record holding a file whose first record's row isn't of Kind "key": merged into it (see below). An import's
    marks (settings.put, export.restore, the demo) never change a row already here, as docs/security-review.md says. Returns the number of rows written. Call inside a transaction; raises
    CatalogError (before writing anything) on a mark the catalogue can't take, or when the profile would hold more than
    keydocs.MOST key documents: the setting held at most that many, and is emptied by each move."""
    from . import settings
    if marks is None:
        marks = settings.stored(db, "profile", pid).get("keyDocs") or {}
    if not marks:
        return 0
    under, later = _kept_under(db, pid, marks)
    made, merge, also = {}, set(), {}   # merge: keys made only by a later record's mark (one holding the file, not the first)
    for k in sorted(marks, key=lambda k: k != under[k]):   # a mark under the record's own key before one found otherwise
        m = marks[k]
        if under[k] not in made:
            made[under[k]] = clean({"kind": "key", "keyKind": m.get("kind"), "kept": m.get("kept") or "", "filed": True}, set())
            if k in later:
                merge.add(under[k])
        elif (m.get("kind"), m.get("kept") or "") != (made[under[k]]["keyKind"], made[under[k]].get("kept") or ""):
            also.setdefault(under[k], []).append(m)   # (#1398) a document has one legal kind: this mark goes in its note
    new, noted, unplaced = {}, 0, 0
    for key, body in made.items():
        have = row(db, pid, key)
        if have is None:
            body, put_in, left = _also_marked(body, also.get(key) or [])
            new[key] = body
            noted, unplaced = noted + put_in, unplaced + left
        elif merge_later and key in merge and have["body"].get("kind") != "key":
            # (coordinator ruling) a later record's mark is never lost: the first record's row (an Add's Inbox row, say)
            # becomes the key document, its legal kind and Kept at the mark's, filed (a person made it), the rest kept.
            # A row of Kind "key" already is the first record's own mark, which wins: the later one adds nothing.
            new[key] = clean(body, {t["id"] for t in tags(db, pid)}, have["body"])
            new[key], put_in, left = _also_marked(new[key], also.get(key) or [])
            noted, unplaced = noted + put_in, unplaced + left
    if new and sum(b.get("kind") == "key" for b in rows(db, pid).values()) + len(new) > keydocs.MOST:
        raise CatalogError(f"At most {keydocs.MOST} key documents.")   # (the setting's own cap, now that it's emptied each time)
    for key, body in new.items():
        put(db, pid, key, body, None)
    if noted or unplaced:
        print(f"Profile {pid}: {noted} key document mark(s) put in a note, {unplaced} left out for want of room in it.", flush=True)
    settings.put(db, "keyDocs", {}, "profile", pid)   # empty: settings.put moves nothing more
    return len(new)


def move_keydocs(db):
    """Once (while the meta marker MOVE is set): every profile's keyDocs setting moved into the catalogue
    (move_profile), in one transaction, each profile in a savepoint of its own, and the marker cleared. A setting that
    can't be read, that the catalogue can't take, or whose move fails any other way is left as it is (its savepoint
    rolled back, so no half of a move stays), said in the log by profile number and the error's type, never what it
    says; the app still starts. Returns the rows written."""
    from . import repairs, settings
    if not dbm.meta_get(db, MOVE):
        repairs.tried(db, MOVE_REPAIR)
        return 0
    n, left = 0, []
    with dbm.transaction(db):
        for r in db.execute("SELECT profile_id, value, sealed FROM settings WHERE key='keyDocs' AND profile_id IS NOT NULL "
                            "ORDER BY profile_id").fetchall():
            db.execute("SAVEPOINT keydocs_move")
            try:
                marks = keydocs.check(settings._load(r))
                got = move_profile(db, r["profile_id"], marks, merge_later=True)
            except Exception as e:   # weakened: (KeyDocError and CatalogError are ValueErrors) one profile's never stops the rest
                db.execute("ROLLBACK TO keydocs_move")
                db.execute("RELEASE keydocs_move")
                left.append(f"profile {r['profile_id']}")
                print(f"The key document marks of profile {r['profile_id']} were left in its settings, not moved into "
                      f"the documents' catalogue: {type(e).__name__}", flush=True)
            else:
                db.execute("RELEASE keydocs_move")
                n += got
        dbm.meta_set(db, MOVE, None)
    repairs.tried(db, MOVE_REPAIR, left)
    return n
