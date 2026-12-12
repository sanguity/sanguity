"""The Documents tab (documents 1, #1399; documents.py). The route:

  GET    /api/profiles/{pid}/documents                  viewers and up: every document the records link to, with its
                                                        records, Kind, type, pages, text's state and size; no file is
                                                        read and nothing is logged (no document is opened)
  POST   /api/profiles/{pid}/documents/{doc}/read-results
                                                        editors and up: the document's lab results read again as an
                                                        import (jobs.read_results, scanned lab results 2, #1672);
                                                        202 {"id": the job's}, logged as the document opened

A document itself is opened, and downloaded named by its date and title (?download=1), by
GET /api/profiles/{pid}/documents/{doc} (main.py); its text is searched by POST …/documents/search (routes_ocr.py)."""
from fastapi import APIRouter, Depends, HTTPException, Request

from . import crypto, documents, jobs
from .main import _client_ip, _opened, get_db, need, user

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
        jid = jobs.read_results(db, pid, doc[:64], s["id"], _client_ip(request))
    except jobs.Refused as e:
        raise HTTPException(e.status, str(e)) from None
    row = db.execute("SELECT path FROM documents WHERE id=? AND profile_id=?", (doc[:64], pid)).fetchone()
    _opened(db, s, pid, doc, {"path": crypto.dec(row["path"]) if row else doc}, request)
    return {"id": jid}
