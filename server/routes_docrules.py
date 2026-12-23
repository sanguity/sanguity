"""A profile's document rules (documents 4, #1402; docrules.py). The routes:

  GET    /api/profiles/{pid}/doc-rules                  viewers and up: the profile's rules in the order they run, its
                                                        tags and the Kinds a rule can set ({"rules": [{id, label, match,
                                                        field, words, tags, kind?, from?, on}], "tags": [{id, name,
                                                        colour}], "kinds": [{id, name}]}); reads only doc_rules and
                                                        doc_tags, never the records
  POST   /api/profiles/{pid}/doc-rules                  editors and up: a rule made, last in order, {match?, field?,
                                                        words, tags?, kind?, from?, on?} (201)
  PUT    /api/profiles/{pid}/doc-rules/{rid}            editors and up: a rule changed in only what's sent (a key sent as
                                                        null or "" removes it), or moved, {move: "up" | "down"}
  DELETE /api/profiles/{pid}/doc-rules/{rid}            editors and up: a rule deleted; what it set on documents stays
                                                        Each of these answers with the rules ({"rules": [...]}), is
                                                        refused in words (400; 404 "That rule isn't one of this
                                                        profile's." for another's) and logged as a count
                                                        ({"change": "rule", "count": 1})
  POST   /api/profiles/{pid}/doc-rules/{rid}/apply      editors and up: the rule run on every document of the profile
                                                        (off or not), {dry}: with dry, what it would change ({"would":
                                                        {docs, tags, kind, from}}, nothing written; with titles, "titles", the first ten
                                                        it would change); else changed
                                                        ({"changed", "undo": {rule, apply, sig}}), logged as a count
                                                        ({"change": "rule", "count": n, "apply": true}) when one changed
  POST   /api/profiles/{pid}/doc-rules/{rid}/undo       editors and up: an Apply undone, {undo} (apply's own, signed):
                                                        what's still as the rule left it put back ({"restored", "kept"});
                                                        400 for an undo this rule's Apply didn't give, logged as a count
                                                        ({"change": "rule", "count": n, "undo": true}) when one was

What a rule may set, and that it never changes what a person set, is docrules.run's; the background runs on each
document added are the OCR thread's (docrules.step), never logged.
"""
from typing import Dict, List, Literal, Optional, Union

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field, StrictBool, StrictInt, constr

from . import activity, db as dbm, doccat, docrules, documents
from .main import _client_ip, get_db, need, user

router = APIRouter()


class RuleIn(BaseModel):
    """A rule as the card sends it: only what it says (a key left out is kept, on a change). Each text at most twice
    its cap here, so docrules.check says the cap in words rather than a 422."""
    match: Optional[str] = Field(None, max_length=10)
    field: Optional[str] = Field(None, max_length=10)
    words: Optional[str] = Field(None, max_length=docrules.CHARS_MOST * 2)
    tags: Optional[List[StrictInt]] = Field(None, max_length=docrules.TAGS_MOST * 2)
    kind: Optional[str] = Field(None, max_length=40)
    from_: Optional[str] = Field(None, alias="from", max_length=doccat.FROM_MOST * 2)
    on: Optional[StrictBool] = None


class RuleChange(RuleIn):
    move: Optional[Literal["up", "down"]] = None


def _write(db, s, pid, request, do):
    """do() in a transaction, logged as a rule change; the rules after it. Refusals in words (404 for a rule not the
    profile's)."""
    try:
        with dbm.transaction(db):
            need(db, s, pid, "editor")   # again, inside the write lock
            do()
            activity.log(db, "documents", s, pid, {"change": "rule", "count": 1}, _client_ip(request))
    except doccat.CatalogError as x:
        raise HTTPException(404 if isinstance(x, doccat.NotFound) else 400, str(x)) from None
    return {"rules": docrules.listing(db, pid)}


@router.get("/api/profiles/{pid}/doc-rules")
def doc_rules(pid: int, s=Depends(user), db=Depends(get_db)):
    need(db, s, pid, "viewer")
    tags = doccat.tags(db, pid)
    return {"rules": docrules.listing(db, pid, {t["id"] for t in tags}), "tags": tags,
            "kinds": [{"id": k, "name": n} for k, n in documents.KINDS.items() if k != "key"]}


@router.post("/api/profiles/{pid}/doc-rules", status_code=201)
def make_doc_rule(pid: int, body: RuleIn, request: Request, s=Depends(user), db=Depends(get_db)):
    need(db, s, pid, "editor")
    sent = body.model_dump(exclude_unset=True, by_alias=True)
    return _write(db, s, pid, request, lambda: docrules.make(db, pid, sent, s["id"]))


@router.put("/api/profiles/{pid}/doc-rules/{rid}")
def change_doc_rule(pid: int, rid: int, body: RuleChange, request: Request, s=Depends(user), db=Depends(get_db)):
    need(db, s, pid, "editor")
    sent = body.model_dump(exclude_unset=True, by_alias=True)
    return _write(db, s, pid, request, lambda: docrules.change(db, pid, rid, sent, s["id"]))


@router.delete("/api/profiles/{pid}/doc-rules/{rid}")
def delete_doc_rule(pid: int, rid: int, request: Request, s=Depends(user), db=Depends(get_db)):
    need(db, s, pid, "editor")
    return _write(db, s, pid, request, lambda: docrules.delete(db, pid, rid))


class Apply(BaseModel):
    dry: StrictBool = False
    titles: StrictBool = False   # with dry: also the titles of the first documents it would change


class Undo(BaseModel):
    """Apply's undo, sent back as it came: {"rule", "apply", "sig"} (docrules.undo checks it is that, signed)."""
    undo: Dict[constr(max_length=10), Union[StrictInt, constr(max_length=64)]] = Field(max_length=10)


def _refused(x):
    return HTTPException(404 if isinstance(x, doccat.NotFound) else 400, str(x))


@router.post("/api/profiles/{pid}/doc-rules/{rid}/apply")
def apply_doc_rule(pid: int, rid: int, body: Apply, request: Request, s=Depends(user), db=Depends(get_db)):
    need(db, s, pid, "editor")
    try:
        if body.dry:   # what it would change: nothing written, nothing logged
            return docrules.apply(db, pid, rid, s["id"], True, named=body.titles)
        found = docrules.matching(db, pid, rid)   # the reading (each text alone) before the write lock: only the writes hold it
        with dbm.transaction(db):
            need(db, s, pid, "editor")   # again, inside the write lock: the role may have changed while it was read
            got = docrules.apply(db, pid, rid, s["id"], False, found)
            if got["changed"]:
                activity.log(db, "documents", s, pid, {"change": "rule", "count": got["changed"], "apply": True}, _client_ip(request))
    except doccat.CatalogError as x:
        raise _refused(x) from None
    return got


@router.post("/api/profiles/{pid}/doc-rules/{rid}/undo")
def undo_doc_rule(pid: int, rid: int, body: Undo, request: Request, s=Depends(user), db=Depends(get_db)):
    need(db, s, pid, "editor")
    try:
        with dbm.transaction(db):
            need(db, s, pid, "editor")   # again, inside the write lock
            got = docrules.undo(db, pid, rid, body.undo)
            if got["restored"]:
                activity.log(db, "documents", s, pid, {"change": "rule", "count": got["restored"], "undo": True}, _client_ip(request))
    except doccat.CatalogError as x:
        raise _refused(x) from None
    return got
