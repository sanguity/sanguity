"""The diagnostic report (#1118; diagnostic.py): what someone can copy into a bug report, for anyone signed in with
nothing left to set up (main.user), viewers too. The install's part goes to an admin with access to the admin's pages
alone; the profiles part holds only the profiles the person is on, an admin's too. Only typed fields, checked before
the answer leaves: a report that fails its check is a 500 that, like the log, says the section and field, never the
value. Each report made is an account activity entry, never with its content. Recent errors (?errors=1) are for an
admin with access to the admin's pages alone, refused as Install refuses (main.admin).

  GET /api/diagnostic?errors=0|1   -> {"fields": the field list with each fixed list, "report": the report,
                            "issue_template": the GitHub issue form the page opens}
"""
import logging

from fastapi import APIRouter, Depends, HTTPException, Query, Request

from . import activity, diagnostic
from .main import _client_ip, admin, get_db, user

router = APIRouter()
log = logging.getLogger("sanguity")

ISSUE_TEMPLATE = "bug-report.yml"


@router.get("/api/diagnostic")
def report(request: Request, errors: int = Query(0, ge=0, le=1), s=Depends(user), db=Depends(get_db)):
    if errors:
        admin(request, s, db)   # Install's rule, words and audit line: an admin with their own second factor
    try:
        made = diagnostic.build(db, s, errors=bool(errors))
    except diagnostic.Invalid as e:
        log.error("diagnostic report: a field failed its check: %s", e.where)   # the section and field, never the value
        raise HTTPException(500, "The diagnostic report couldn't be made. Try again; if it keeps failing, report that.") from None
    activity.log(db, "diagnostic", s, detail={"errors": bool(errors)}, ip=_client_ip(request))
    return {"fields": diagnostic.public_fields(), "report": made, "issue_template": ISSUE_TEMPLATE}
