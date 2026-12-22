"""The Documents tab (documents 1, #1399; documents.py). The route:

  GET    /api/profiles/{pid}/documents                  viewers and up: every document the records link to, with its
                                                        records, Kind, type, pages, text's state and size; no file is
                                                        read and nothing is logged (no document is opened)
  POST   /api/profiles/{pid}/documents/{doc}/read-results
                                                        editors and up: the document's lab results read again as an
                                                        import (jobs.read_results, scanned lab results 2, #1672);
                                                        202 {"id": the job's}, logged as the document opened
  POST   /api/profiles/{pid}/documents/add              editors and up: the named files of a ready upload of the
                                                        profile added as documents (doc_add.add, documents 2, #1400):
                                                        201 {"added", "skipped"}; refused in words with its status, an
                                                        "Already here" with what it matched ("known"); logged as a count.
                                                        With link ({type, id}, documents 3b, #1766), each document added
                                                        is linked to that record, and with skip_known each one already
                                                        here too; the reply's "linked" names them
  DELETE /api/profiles/{pid}/documents/{doc}            editors and up: a document added on its own deleted with every
                                                        copy of it, its import undone (doc_add.delete, documents 2,
                                                        #1400): 200 {"deleted"}; one that came with other records, or a
                                                        bill's file, refused (409) in words; logged without its title

A document itself is opened, and downloaded named by its date and title (?download=1), by
GET /api/profiles/{pid}/documents/{doc} (main.py); its text is searched by POST …/documents/search (routes_ocr.py)."""
from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field, constr, field_validator

from . import config, crypto, doc_add, documents, jobs, uploads
from .main import _client_ip, _opened, get_db, need, user
from .routes_doccat import RecRef

router = APIRouter()


@router.get("/api/profiles/{pid}/documents")
def documents_list(pid: int, s=Depends(user), db=Depends(get_db)):
    need(db, s, pid, "viewer")
    return documents.listing(db, pid)


@router.post("/api/profiles/{pid}/documents/{doc}/read-results", status_code=202)
def read_results(pid: int, doc: str, request: Request, s=Depends(user), db=Depends(get_db)):
    """Read a stored document again for a Quest or Labcorp results table: a copy of it made an upload and read in the
    background, to the ordinary import review (#1672). Editors and up; the document's open is logged as any."""
    need(db, s, pid, "editor")
    try:   # (jobs.read_results answers 404 for no such document of this profile, as main._document does)
        jid = jobs.read_results(db, pid, doc[:64], s["id"], _client_ip(request), recheck=lambda: need(db, s, pid, "editor"))
    except jobs.Refused as e:
        raise HTTPException(e.status, str(e)) from None
    row = db.execute("SELECT path FROM documents WHERE id=? AND profile_id=?", (doc[:64], pid)).fetchone()
    _opened(db, s, pid, doc, {"path": crypto.dec(row["path"]) if row else doc}, request)
    return {"id": jid}


class AddBody(BaseModel):
    """An Add (documents 2, #1400): the ready upload's id, its files' names in their order, each a document of its own or,
    one, one document of them as pages titled title; skip_known: the files already here skipped, not refused; at: the
    browser's local time (doc_add._when takes it only within a day of today)."""
    upload: int
    files: List[constr(min_length=1, max_length=1024)] = Field(min_length=1)
    one: bool = False
    title: Optional[constr(max_length=200)] = None
    skip_known: bool = False
    at: Optional[constr(max_length=32)] = None
    link: Optional[RecRef] = None   # (documents 3b, #1766) an Add from a record's drawer: the record each is linked to

    @field_validator("files")
    @classmethod
    def _at_most_an_uploads(cls, files):   # the setting in force when it's asked (an upload holds no more)
        if len(files) > config.setting("UPLOAD_MAX_FILES"):
            raise ValueError(f"An upload holds at most {config.setting('UPLOAD_MAX_FILES')} files.")
        return files


@router.post("/api/profiles/{pid}/documents/add", status_code=201)
def documents_add(pid: int, body: AddBody, request: Request, s=Depends(user), db=Depends(get_db)):
    """Add the files of an upload as documents. A plain def, so it runs in the server's worker threads: doc_add.add reads
    the files and opens each PDF in the PDF reader's own process, which can take a while (Task 5's review). Every
    refusal is answered in words with its status, never a 500; one already here also says what it matched (known)."""
    need(db, s, pid, "editor")
    try:
        return doc_add.add(db, pid, s, body.upload, body.files, one=body.one, title=body.title,
                           skip_known=body.skip_known, at=body.at, ip=_client_ip(request),
                           link=body.link.model_dump() if body.link else None,
                           recheck=lambda: need(db, s, pid, "editor"))
    except doc_add.Refused as e:
        return JSONResponse({"detail": str(e), "known": e.known if e.status == 409 else None}, status_code=e.status)
    except uploads.UploadError as e:
        raise HTTPException(e.status, str(e)) from None


@router.delete("/api/profiles/{pid}/documents/{doc}")
def documents_delete(pid: int, doc: str, request: Request, s=Depends(user), db=Depends(get_db)):
    """Delete a document added on its own, with its record, its text and its upload's file (doc_add.delete). Refused in
    words with its status: no such document 404, one that isn't its import's alone 409."""
    need(db, s, pid, "editor")
    try:
        return doc_add.delete(db, pid, doc[:64], s, ip=_client_ip(request), recheck=lambda: need(db, s, pid, "editor"))
    except doc_add.Refused as e:
        raise HTTPException(e.status, str(e)) from None
