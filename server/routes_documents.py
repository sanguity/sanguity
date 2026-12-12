"""The Documents tab (documents 1, #1399; documents.py). The route:

  GET    /api/profiles/{pid}/documents                  viewers and up: every document the records link to, with its
                                                        records, Kind, type, pages, text's state and size; no file is
                                                        read and nothing is logged (no document is opened)

A document itself is opened, and downloaded named by its date and title (?download=1), by
GET /api/profiles/{pid}/documents/{doc} (main.py); its text is searched by POST …/documents/search (routes_ocr.py)."""
from fastapi import APIRouter, Depends

from . import documents
from .main import get_db, need, user

router = APIRouter()


@router.get("/api/profiles/{pid}/documents")
def documents_list(pid: int, s=Depends(user), db=Depends(get_db)):
    need(db, s, pid, "viewer")
    return documents.listing(db, pid)
