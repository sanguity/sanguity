"""The documents' words: what the searches find for a list of made-up queries (ocr.search, snippet, words_found), which
documents the profile's rules and made-up rules of every kind match (docrules), and what is suggested for each document
with text (docsuggest); nothing where the records list no document. Documents are in the order they were added: the
server's own searches take whatever order the database gives."""
import json

NAME = "search"
QUERIES = ("a", "made", "made-up", "Made UP", "a  made-up\npage", "page", "resume", "R\u00c9SUM\u00c9", "zoe", "zoe lodz",
           "naive facade", "visit note", "receipt pharmacy", "nothing has this", "made-up " * 30)
WORDS = ("made", "resume", "pharmacy visit")


def record(run):
    from server import clock, doccat, docrules, docsuggest, ocr, records
    db, pid = run.db, run.pid
    listed = (records.document_list(db, pid) or (None, {}))[1]
    order = [r[0] for r in db.execute("SELECT id FROM documents WHERE profile_id=? ORDER BY rowid", (pid,))]
    docs = [d for d in order if d in listed]
    if not docs:
        return None
    at = {d: n for n, d in enumerate(order)}
    queries = []
    for q in QUERIES:
        texts = sorted(ocr.found_texts(db, pid, q), key=lambda t: at[t[0]])
        words = ocr.words_found(db, pid, q)
        queries.append({"q": q, "events": ocr.search(db, pid, q),
                        "texts": [{"doc": d, "snippet": ocr.snippet(t, q), "short": ocr.snippet(t, q, 20)}
                                  for d, t in texts],
                        "words": {"events": words["events"],
                                  "documents": [{"doc": d, "words": words["words"][d], "snippet": words["snippets"][d]}
                                                for d in sorted(words["words"], key=at.get)]}})
    made = [docrules.compiled({"match": match, "field": field, "words": text})
            for match in ("any", "all", "phrase") for field in ("name", "text", "either") for text in WORDS]
    kept = docrules.load(db, pid)
    body = records.served(db, pid)
    names = docsuggest.names_of(json.loads(body) if body else {})
    person = db.execute("SELECT name FROM profiles WHERE id=?", (pid,)).fetchone()["name"]
    known = docrules._known(db, pid)
    matched, suggested = [], []
    for d in docs:
        x, text = listed[d], docrules._text(db, d)
        prep = docrules.prepared(x.get("title") or "", text)
        matched.append({"doc": d, "matches": [docrules.matches(r, prep) for r in (*kept, *made)]})
        if text is not None:
            key = records.document_key(db, pid, d)
            row = doccat.row(db, pid, key) if key else None
            ruled, _ = docrules.run(kept, row["body"] if row else {}, prep, known)   # "from" as the rules leave it
            have = {"title": x.get("title"), "date": x.get("t"), "from": ruled.get("from")}
            suggested.append({"doc": d, "suggest": docsuggest.suggest(text, names, clock.today(), have, person)})
    return {"queries": queries, "names": names,
            "rules": matched, "kept": [docrules.matching(db, pid, r["id"]) for r in kept], "suggested": suggested}
