"""What the records page is served: its data (records.page), one record's details as asked for when it is opened
(records.details), the list of documents (documents.listing), and the data of a page that shows the journal or a watch's
records alone (records.journal_page). Each is null where the server answers with nothing.

The server lists documents newest first, those of one day by their id, which is random: the comparison renames random
values, but can't put entries back in order. So the recording says as "ties" whether one day's are sorted so ("by id") or
not ("as written"), and writes sorted ones in the order of their first records (README.md, The steps and page
layers)."""
import json

from server import documents, records, watch_store

NAME = "page"


def by_record(docs, days):
    """(docs, what the server did with those of one day); days: {document id: the day it is listed by}."""
    day = lambda d: days[d["doc"]] or ""   # noqa: E731
    newest = lambda key: sorted(sorted(docs, key=key), key=day, reverse=True)   # noqa: E731
    if newest(lambda d: d["doc"]) != docs:
        return docs, "as written"
    return newest(lambda d: d["events"][0]), "by id"


def record(run):
    db, pid = run.db, run.pid
    records.forget(pid)   # put together here, so that the layer is the same whichever ran before it
    page = records.page(db, pid)
    journal = records.journal_page(db, pid, watch_store.exists(db, pid))
    if page is None and journal is None:
        return None
    data, details = page and json.loads(page[0]), None
    if data:
        # the first record whose details the page doesn't come with, else the first with details
        ids = sorted(e["id"] for e in data["events"])
        have = json.loads(records.details(db, pid, ids[:records.DETAILS_MAX])[0])["details"]
        one = next((k for k in have if k not in data["details"]), next(iter(have), None))
        details = json.loads(records.details(db, pid, [one] if one else [])[0])
    listing = documents.listing(db, pid)
    if listing["docs"]:
        days = {doc: x["t"] for doc, x in records.document_list(db, pid)[1].items()}
        listing["docs"], listing["ties"] = by_record(listing["docs"], days)
    return {"page": data, "details": details, "documents": listing,
            "journal": journal and json.loads(journal[0])}
