"""Document rules (documents 4, #1402; documents design §5.7): a profile's rules, each "when the text or file name has
[any of these words | all of these words | this phrase] ___, add tags ___, set Kind ___, set From ___", run on the
server in order on each document when it's added and again once its text is read (step, on the OCR thread), and on
every document at once by Apply (apply, with its Undo). What a person set is never changed: each choice a rule makes
is recorded in the catalogue row's "ruled" (run). Matching has no patterns: a document's name and text are made into
words once (lower case, whitespace folded, whole words), each rule a set lookup or a search for its phrase among
them, linear in the text (#1221 item 11). A rule only ever files a document: tags, a Kind, a From; nothing of what a
document says is read for anything else, and none of it is ever logged.
"""
import hmac, itertools, json, logging, re, secrets

from . import clock, crypto, db as dbm, doccat, documents, records

log = logging.getLogger("sanguity.docrules")

MOST, WORDS_MOST, CHARS_MOST, TAGS_MOST, LABEL_MOST, BATCH = 100, 20, 200, 20, 60, 20
NAMED_MOST = 10   # the titles an Apply's dry run names, when asked
MATCHES, PLACES = ("any", "all", "phrase"), ("either", "text", "name")
NO_RULE = "That rule isn't one of this profile's."
KEY_WORDS = "A rule can't make a document a key document: that's set one document at a time, with its legal kind."
NOTHING = "There's nothing to change."
UNDO_FORGED = "That Undo isn't the one this rule's Apply gave, so nothing was changed."
UNDO_LABEL = b"sanguity rule undo\x00"
_STAMP = re.compile(r"[0-9a-f]{16}")
_WORD = re.compile(r"[^\W_]+")   # one fixed class, one pass: no rule's words are ever a pattern


class RuleError(doccat.CatalogError):
    """A rule the profile can't take, said in plain language."""


def tokens(s):
    """The words of s, lower case (casefolded), accents off (documents.unaccented), whole words of letters and digits:
    whitespace and punctuation between them folded away. [] for what isn't text."""
    return _WORD.findall(documents.unaccented(s.casefold())) if isinstance(s, str) else []


def prepared(name, text):
    """A document's name and text made into words once, for every rule: {place: (its words as a set, " a b c ")}."""
    out = {}
    for place, s in (("name", name), ("text", text)):
        w = tokens(s)
        out[place] = (frozenset(w), " " + " ".join(w) + " ")
    return out


def compiled(body, rid=None, position=0):
    """A rule as run: {"id", "position", "body", "words": its words as tokens}."""
    body = body if isinstance(body, dict) else {}
    return {"id": rid, "position": position, "body": body, "words": tokens(body.get("words"))}


def matches(rule, prep):
    """Whether the rule (compiled's) finds its words in the document (prepared's): any or all of them, each a set
    lookup in the name, the text or either; or its phrase, its words joined, among the document's words joined."""
    words, b = rule["words"], rule["body"]
    field = b.get("field", "either")
    places = ("name", "text") if field == "either" else (field,) if field in PLACES else ()
    if not words or not places:
        return False
    if b.get("match") == "phrase":
        needle = " " + " ".join(words) + " "
        return any(needle in prep[p][1] for p in places)
    hit = lambda w: any(w in prep[p][0] for p in places)   # noqa: E731
    if b.get("match") == "any":
        return any(map(hit, words))
    return b.get("match") == "all" and all(map(hit, words))


def check(change, tag_ids, was=None, named=0):
    """A rule's body: was (a rule's as kept; none, a new one's: any of its words, in either place, on) with change's
    keys (match, field, words, tags, kind, from, on) checked and made; a key given as None or "" (or tags as []) removes
    it. tag_ids: the ids of the profile's tags (a tag is checked only when tags are sent: one deleted since stays in the
    rule, Ruling 3). named: tags the rule adds by name (an export's), counted as tags it has. Words are kept as typed,
    whitespace folded and control and format characters taken out. RuleError, in the words a person reads."""
    if not isinstance(change, dict):
        raise RuleError(NOTHING)
    out = dict(was) if was else {"match": "any", "field": "either", "on": True}
    for k in ("match", "field", "words", "tags", "kind", "from", "on"):
        if k not in change:
            continue
        v = change[k]
        if k == "match":
            if not isinstance(v, str) or v not in MATCHES:
                raise RuleError("A rule looks for any of its words, all of them, or a phrase.")
        elif k == "field":
            if not isinstance(v, str) or v not in PLACES:
                raise RuleError("A rule looks in the text, the file name, or both.")
        elif k == "words":
            v = doccat._folded(v) or ""
            if len(v) > CHARS_MOST:
                raise RuleError(f"A rule's words are at most {CHARS_MOST} characters.")
        elif k == "tags":
            if v is None:
                v = []
            if not isinstance(v, list) or not all(isinstance(t, int) and not isinstance(t, bool) for t in v):
                raise RuleError(doccat.NO_TAG)
            v = list(dict.fromkeys(v))   # no repeats, in the order given
            if len(v) > TAGS_MOST:
                raise RuleError(f"A rule adds at most {TAGS_MOST} tags.")
            if any(t not in tag_ids for t in v):
                raise RuleError(doccat.NO_TAG)
        elif k == "kind":
            if v is None or v == "":
                v = ""
            elif v == "key":
                raise RuleError(KEY_WORDS)
            elif not isinstance(v, str) or v not in documents.KINDS:
                raise RuleError("A document's Kind is one of the list.")
        elif k == "from":
            if v is None:
                v = ""
            v = doccat._folded(v)
            if v is None or len(v) > doccat.FROM_MOST:
                raise RuleError(f"From is at most {doccat.FROM_MOST} characters.")
        elif k == "on":
            if not isinstance(v, bool):
                raise RuleError("On is yes or no.")
        if v in ("", []):
            out.pop(k, None)
        else:
            out[k] = v
    words = set(tokens(out.get("words")))
    if not words:
        raise RuleError("Type at least one word for the rule to look for.")
    if out.get("match") != "phrase" and len(words) > WORDS_MOST:
        raise RuleError(f"A rule looks for at most {WORDS_MOST} words.")
    if not (out.get("tags") or named or out.get("kind") or out.get("from")):
        raise RuleError("A rule adds a tag, or sets a Kind or From.")
    return out


def label(body):
    """What a rule is called where it's named (the card, the drawer's "by the rule"): its words, cut to LABEL_MOST
    characters with "…"."""
    w = (body or {}).get("words") or ""
    return w if len(w) <= LABEL_MOST else w[:LABEL_MOST - 1].rstrip() + "…"


# ---------------------------------------------------------------- what a rule may set (Spec 3-4)

def run(rules, body, prep, known, only=None):
    """The catalogue row body (a document's, {} for one with no row) as the rules (compiled's) leave it, run in order on
    the document (prepared's, or the ids of the rules found to match it before: Apply's), and what they did ({"kind": bool, "from": bool, "tags": [tag ids added]}). Each rule that
    is on (only: just that one, on or off, Apply's) and matches adds its tags (those of known, the profile's, at most
    doccat.TAGS_MOST on the document) and sets its Kind and From where it may:

    - a document in the Inbox (filed false) has nothing a person set: every change a person makes files it;
    - otherwise a field is a person's when the rule's recorded value isn't the field's value now, or when the field is
      there with nothing recorded;
    - a Key document's Kind is never changed (nor its legal kind, nor filed, by anything here), nor is Appeal's;
    - a field held by a rule earlier in the order (on or off, matching now or not) isn't replaced by a later one; one
      held by a later rule, or a deleted one, may be;
    - a tag a rule added that is missing now was taken off by a person: it's never added again.

    Each choice is recorded in the body's "ruled": "kind" and "from" [rule id, value] (Apply adds its stamp, the value
    before and what held it before), "tags" {"<tag id>": rule id} (Apply's [rule id, stamp]). The body given is never
    changed (ruled is nested: a copy)."""
    out = json.loads(json.dumps(body or {}))
    ruled = out.get("ruled") if isinstance(out.get("ruled"), dict) else {}
    held_tags = dict(ruled.get("tags")) if isinstance(ruled.get("tags"), dict) else {}
    place = {r["id"]: r["position"] for r in rules}
    inbox, did, set_now = out.get("filed") is False, {"kind": False, "from": False, "tags": []}, set()

    def free(f, r):
        if f == "kind" and (out.get("kind") == "key" or out.get("kind") == "appeal"   # (#1398) an appeal's letter stays an Appeal, in the Inbox too,
                            and not (_held(ruled.get("kind")) and ruled["kind"][1] == "appeal")):   # unless a rule set it
            return False
        h = ruled.get(f) if _held(ruled.get(f)) else None
        if h and h[0] in place and (place[h[0]], h[0]) < (r["position"], r["id"]):
            return False   # an earlier rule's (Ruling 1)
        if inbox:
            return True    # nothing in the Inbox is a person's: every change a person makes files it
        return out.get(f) == h[1] if h else f not in out

    for r in sorted(rules, key=lambda r: (r["position"], r["id"])):
        if (r["id"] != only) if only is not None else not _on(r["body"]):
            continue
        if not (r["id"] in prep if isinstance(prep, (set, frozenset)) else matches(r, prep)):
            continue
        for f in ("kind", "from"):
            v = r["body"].get(f)
            if v and f not in set_now and free(f, r):
                set_now.add(f)
                if out.get(f) != v:
                    out[f], ruled[f], did[f] = v, [r["id"], v], True
        tags = out.get("tags") if isinstance(out.get("tags"), list) else []
        for t in r["body"].get("tags") or []:
            if t in known and t not in tags and str(t) not in held_tags and len(tags) < doccat.TAGS_MOST:
                tags.append(t)
                held_tags[str(t)] = r["id"]
                did["tags"].append(t)
        if tags:
            out["tags"] = tags
    if held_tags:
        ruled["tags"] = held_tags
    if ruled:
        out["ruled"] = ruled
    return out, did


def _held(h):
    """Whether h is a ruled entry of a Kind or From: [rule id, value, ...]."""
    return isinstance(h, list) and len(h) >= 2 and isinstance(h[0], int) and not isinstance(h[0], bool)


def rid(x):
    """The rule id of a ruled tag's entry: a rule id, or Apply's [rule id, stamp]; None for anything else."""
    x = x[0] if isinstance(x, list) and x else x
    return x if isinstance(x, int) and not isinstance(x, bool) else None


def served_ruled(body, live, known):
    """What the records serve as a document's doc.ruled: {"kind"?: rule id, "from"?: rule id, "tags"?: {"<tag id>": rule
    id}}, only of rules still the profile's (live, their ids) and only where the value is still the rule's (a tag still
    on the document and the profile's: known); None when there's nothing."""
    ruled = body.get("ruled") if isinstance(body, dict) else None
    if not isinstance(ruled, dict):
        return None
    out = {}
    for f in ("kind", "from"):
        h = ruled.get(f)
        if _held(h) and h[0] in live and body.get(f) == h[1]:
            out[f] = h[0]
    have = body.get("tags") if isinstance(body.get("tags"), list) else []
    held = ruled.get("tags") if isinstance(ruled.get("tags"), dict) else {}   # (its type first, as run's)
    tags = {t: rid(x) for t, x in held.items()
            if rid(x) in live and isinstance(t, str) and t.isdigit() and int(t) in have and int(t) in known}
    if tags:
        out["tags"] = tags
    return out or None


# ---------------------------------------------------------------- a profile's rules, kept (Task 3)

def _body(text):
    """A rule's body as kept (decrypted once), {} for one that isn't an object."""
    b = json.loads(crypto.dec(text))
    return b if isinstance(b, dict) else {}


def _rows(db, pid):
    """[(id, position, body)] of the profile's rules, in the order they run."""
    return [(r["id"], r["position"], _body(r["body"]))
            for r in db.execute("SELECT id, position, body FROM doc_rules WHERE profile_id=? ORDER BY position, id", (pid,))]


def load(db, pid):
    """The profile's rules as run (compiled's), in order."""
    return [compiled(b, i, p) for i, p, b in _rows(db, pid)]


def _known(db, pid):
    """The ids of the profile's tags (no name decrypted)."""
    return {r[0] for r in db.execute("SELECT id FROM doc_tags WHERE profile_id=?", (pid,))}


def _on(body):
    return body.get("on", True) is not False


def _shown(rid, body, known):
    out = {"id": rid, "label": label(body), "match": body.get("match", "any"), "field": body.get("field", "either"),
           "words": body.get("words") or "", "tags": [t for t in body.get("tags") or [] if t in known]}
    out.update({k: body[k] for k in ("kind", "from") if body.get(k)})
    out["on"] = _on(body)
    return out


def listing(db, pid, known=None):
    """The profile's rules as GET …/doc-rules lists them, in order: each {"id", "label", "match", "field", "words",
    "tags" (those the profile still has, in the rule's order), "kind"?, "from"?, "on"}. known: the profile's tag ids."""
    known = _known(db, pid) if known is None else known
    return [_shown(i, b, known) for i, _, b in _rows(db, pid)]


def brief(db, pid):
    """[{"id", "label", "on"}] of the profile's rules, in order: what the records serve as docRules (doccat.annotate)."""
    return [{"id": i, "label": label(b), "on": _on(b)} for i, _, b in _rows(db, pid)]


def _one(db, pid, rid):
    """The profile's rule rid (its row); NotFound(NO_RULE) for any other, an id SQLite can't hold among them."""
    r = db.execute("SELECT id, position, body FROM doc_rules WHERE id=? AND profile_id=?", (rid, pid)).fetchone() \
        if doccat._an_id(rid) else None
    if r is None:
        raise doccat.NotFound(NO_RULE)
    return r


def make(db, pid, change, by):
    """A new rule of the profile, last in order: change checked (check), at most MOST a profile. Moves the records'
    revision (its label is served). Returns its id. Call inside a transaction; raises RuleError, writing nothing."""
    if db.execute("SELECT COUNT(*) FROM doc_rules WHERE profile_id=?", (pid,)).fetchone()[0] >= MOST:
        raise RuleError(f"A profile has at most {MOST} document rules.")
    body = check(change, _known(db, pid))
    pos = db.execute("SELECT COALESCE(MAX(position), 0) + 1 FROM doc_rules WHERE profile_id=?", (pid,)).fetchone()[0]
    cur = db.execute("INSERT INTO doc_rules(profile_id, position, body, created_by, created) VALUES(?, ?, ?, ?, ?)",
                     (pid, pos, records._enc(body), by, dbm.now()))
    records._bump(db, pid)
    return cur.lastrowid


def change(db, pid, rid, change, by):
    """The profile's rule rid changed in what change says (check, over the rule as kept), and/or, with "move": "up" or
    "down", swapped in order with the one before or after it (the first moved up, or the last down, stays). Moves the
    records' revision. NotFound(NO_RULE) for a rule not the profile's. Call inside a transaction."""
    r = _one(db, pid, rid)
    if not isinstance(change, dict):
        raise RuleError(NOTHING)
    move = change.get("move")
    rest = {k: v for k, v in change.items() if k != "move"}
    if move not in (None, "up", "down") or (not rest and move is None):
        raise RuleError(NOTHING)
    if rest:
        body = check(rest, _known(db, pid), _body(r["body"]))
        db.execute("UPDATE doc_rules SET body=?, changed_by=?, changed=? WHERE id=?", (records._enc(body), by, dbm.now(), rid))
    if move:
        order = [x[0] for x in db.execute("SELECT id FROM doc_rules WHERE profile_id=? ORDER BY position, id", (pid,))]
        i = order.index(rid)
        j = i - 1 if move == "up" else i + 1
        if 0 <= j < len(order):
            order[i], order[j] = order[j], order[i]
            db.executemany("UPDATE doc_rules SET position=? WHERE id=?", [(n, x) for n, x in enumerate(order, 1)])
            db.execute("UPDATE doc_rules SET changed_by=?, changed=? WHERE id=?", (by, dbm.now(), rid))
    records._bump(db, pid)


def delete(db, pid, rid):
    """The profile's rule rid deleted: what it set on documents stays, with nothing named on it (its id is no live
    rule's). Moves the records' revision. NotFound(NO_RULE) for a rule not the profile's. Call inside a transaction."""
    _one(db, pid, rid)
    db.execute("DELETE FROM doc_rules WHERE id=? AND profile_id=?", (rid, pid))
    records._bump(db, pid)


# ---------------------------------------------------------------- the background run, on the OCR thread (Task 6)

_BY_HAND = "(SELECT id FROM imports WHERE origin = 'manual' AND format = 'documents')"   # an Add's (doc_add.FORMAT)


def step(db):
    """One turn of the background run (ocr._turn, after doc_sha.step): first, when a document never run is here, every
    due document of a profile with no rules that wasn't added on Documents marked done (nothing to run), then at most BATCH due ones run: one never
    run (rules_run 0), or one run on its name whose text is settled now (read, none, failed, a type never read, or
    no Tesseract). Per profile: its listing (records.document_list) and rules read first, then each row read and
    written in one transaction (doccat.put, by nobody, one revision move). A document added on Documents, in the
    Inbox, whose text was found and that has no "suggest" yet gets docsuggest's. Returns whether more are due."""
    from . import ocr
    if not db.execute("SELECT 1 FROM documents WHERE rules_run < 2 LIMIT 1").fetchone():
        return False   # (the partial index: no write, no lock, on a turn with nothing due)
    # only with new documents here: no write lock on each turn while documents wait for their text
    if db.execute("SELECT 1 FROM documents WHERE rules_run = 0 LIMIT 1").fetchone():
        db.execute(f"""UPDATE documents SET rules_run = 2 WHERE rules_run < 2
                       AND profile_id NOT IN (SELECT profile_id FROM doc_rules)
                       AND (import_id IS NULL OR import_id NOT IN {_BY_HAND})""")
    off = 0 if ocr.available() else 1
    due = db.execute(f"""SELECT d.id, d.profile_id, d.ext, d.import_id IN {_BY_HAND} AS by_hand, t.state, t.tries
                         FROM documents d LEFT JOIN document_text t ON t.doc_id = d.id
                         WHERE d.rules_run < 2 AND (d.rules_run = 0 OR ? OR d.ext NOT IN ({ocr._TYPES_SQL})
                               OR t.state IN ('found', 'none', 'failed') OR (t.state = 'reading' AND t.tries >= ?))
                         ORDER BY d.rowid LIMIT ?""", (off, *ocr.TYPES, ocr.TRIES, BATCH + 1)).fetchall()
    for pid, docs in itertools.groupby(sorted(due[:BATCH], key=lambda r: r["profile_id"]), key=lambda r: r["profile_id"]):
        _profile(db, pid, list(docs))
    return len(due) > BATCH


def _profile(db, pid, docs):
    """step's run of the profile's due documents (docs: step's rows). Read first, outside the transaction: the profile's
    listing (records.document_list: each document's first record and its title, the "file name" a rule looks at, Owner
    question 7), its rules and tags, which of them have their text settled and found, and, only when a document added
    on Documents with text is among them, the names its records give (docsuggest.names_of). Then, in one transaction,
    each document's row read again (what a person changed meanwhile is theirs), its text read (_text: one document's at
    a time, never the batch's together), run (run) and written when it changed, and its rules_run: 2, or 1 while its
    text is still to be read. A document gone from the listing, or whose record won't read, is marked 2. An error is logged where it happened, never its message (ocr's log, main.QuietTracebacks);
    then each document of the batch is run alone, and one that fails alone is marked 2, so a broken document never runs
    again (Ruling 6) and never costs the others theirs."""
    from . import docsuggest, ocr
    ids = [d["id"] for d in docs]
    try:
        rules, known = load(db, pid), _known(db, pid)
        listed = (records.document_list(db, pid) or (None, {}))[1]
        settled = {d["id"]: ocr.text_state(d["ext"], d["state"], d["tries"]) != "waiting" for d in docs}
        found = {d["id"] for d in docs if settled[d["id"]] and d["state"] == "found"}   # (each text read as it's used)
        plan = []
        for d in docs:
            x = listed.get(d["id"]) or {}
            if not x.get("events"):
                continue
            key = records.document_key(db, pid, d["id"])
            if not key:
                continue
            plan.append((d, key, x))
        names, person = [], ""
        if any(d["by_hand"] and d["id"] in found for d, _, _ in plan):
            page = records.page(db, pid)
            names = docsuggest.names_of(json.loads(page[0])) if page else []
            person = db.execute("SELECT name FROM profiles WHERE id=?", (pid,)).fetchone()["name"]
        today = clock.today()
        with dbm.transaction(db):
            wrote = False
            for d, key, x in plan:
                if not db.execute("SELECT 1 FROM documents WHERE id=?", (d["id"],)).fetchone():
                    continue   # (deleted meanwhile)
                have = doccat.row(db, pid, key)
                body = have["body"] if have else {}
                text = _text(db, d["id"]) if d["id"] in found else None   # one at a time, never the batch's together
                out, _ = run(rules, body, prepared(x.get("title") or "", text), known)
                if d["by_hand"] and text is not None and out.get("filed") is False and "suggest" not in out:
                    got = docsuggest.suggest(text, names, today, {"title": x.get("title"), "date": x.get("t"), "from": out.get("from")}, person)
                    if got:
                        out["suggest"] = got
                if out != body:
                    doccat.put(db, pid, key, out, None, bump=False)
                    wrote = True
            ran = {d["id"] for d, _, _ in plan}
            db.executemany("UPDATE documents SET rules_run=? WHERE id=?",
                           [(2 if settled[i] or i not in ran else 1, i) for i in ids])
            if wrote:
                records._bump(db, pid)
    except Exception:   # weakened: it is logged, and the documents are marked done, so none is read again
        log.exception("document rules")   # where, never the message (main.QuietTracebacks): no document's words
        if len(docs) > 1:   # each run alone, so only a broken one is marked done unrun, never its batch-mates
            for d in docs:
                _profile(db, pid, [d])
        else:
            db.executemany("UPDATE documents SET rules_run=2 WHERE id=?", [(i,) for i in ids])


# ---------------------------------------------------------------- Apply to existing documents, and its Undo (Task 7)

def matching(db, pid, rid):
    """Apply's reading, done before its transaction so the write lock is held only for the writes: the profile's rule
    rid (NotFound(NO_RULE) for another) run on every document the records list, each by its first record (one a
    row: two documents of one record are its one row). Each document's text is read as it comes (_text), one at a time.
    Returns (the rule's body as it was run, [the first record's key of each document it matches], {key: its title})."""
    r = _one(db, pid, rid)
    body = _body(r["body"])
    rule = compiled(body, rid, r["position"])
    listed = (records.document_list(db, pid) or (None, {}))[1]
    keys = {}   # document: its row's key (doccat.row_key)
    for doc, x in listed.items():
        if x.get("events"):
            if key := records.document_key(db, pid, doc):
                keys[doc] = key
    hashes = records.key_hashes(db, list(keys.values()))
    found, seen, titles = [], set(), {}
    for doc, key in keys.items():
        h = hashes.get(key)
        if not h or h in seen:
            continue
        seen.add(h)
        if matches(rule, prepared(listed[doc].get("title") or "", _text(db, doc))):
            found.append(key)
            titles[key] = listed[doc].get("title") or "Document"
    return body, found, titles


def apply(db, pid, rid, by, dry, found=None, named=False):
    """The profile's rule rid (on or off) run on every document the records list (run, only that rule: what a person set
    and what an earlier rule holds stay), each by its first record's row (as Details writes it). found: matching's,
    worked out before the transaction (the reading never under the write lock); worked out here when it isn't given or
    the rule has changed since. dry: what it would change, {"would": {"docs", "tags", "kind", "from"}} (documents, and of
    them those it would tag, set the Kind of, set From on), nothing written; with named, also "titles", those of the first
    NAMED_MOST documents it would change (the confirm names them). Else each row read again and written
    (doccat.put, by), each choice recorded with this Apply's stamp, the value before and what held it before ([rule id,
    value, stamp, before, before's ruled]; a tag [rule id, stamp]; a row it made, "made": stamp), one revision move;
    {"changed": n, "undo": {"rule", "apply": the stamp, "sig"}}. NotFound(NO_RULE) for a rule not the profile's. Call
    the write inside a transaction."""
    r = _one(db, pid, rid)
    if found is None or found[0] != _body(r["body"]):
        found = matching(db, pid, rid)
    rules, known = load(db, pid), _known(db, pid)
    have = doccat.rows(db, pid)   # one read: {key_hash: body}
    hashes = records.key_hashes(db, found[1])
    changes = []
    for key in found[1]:
        h = hashes.get(key)
        if not h:
            continue
        was = have.get(h) or {}
        out, did = run(rules, was, {rid}, known, only=rid)
        if did["kind"] or did["from"] or did["tags"]:
            changes.append((key, h in have, was, out, did))
    if dry:
        would = {"docs": len(changes), "tags": sum(1 for c in changes if c[4]["tags"]),
                 "kind": sum(1 for c in changes if c[4]["kind"]), "from": sum(1 for c in changes if c[4]["from"])}
        return {"would": would, **({"titles": [found[2][c[0]] for c in changes[:NAMED_MOST]]} if named else {})}
    stamp = secrets.token_hex(8)
    for key, existed, was, out, did in changes:
        ruled, before = out["ruled"], was.get("ruled") if isinstance(was.get("ruled"), dict) else {}
        for f in ("kind", "from"):
            if did[f]:
                ruled[f] = [rid, out[f], stamp, was.get(f), before.get(f)]
        for t in did["tags"]:
            ruled["tags"][str(t)] = [rid, stamp]
        if not existed:
            ruled["made"] = stamp
        doccat.put(db, pid, key, out, by, bump=False)
    if changes:
        records._bump(db, pid)
    return {"changed": len(changes), "undo": {"rule": rid, "apply": stamp, "sig": _sign(db, pid, rid, stamp)}}


def _text(db, doc):
    """A document's text when it was read and found (decrypted), else None. Apply and the background run (_profile)
    read each document's as they come to it, so each holds one text at a time (each at most ocr.MAX_CHARS), never a
    profile's or a batch's together."""
    r = db.execute("SELECT body FROM document_text WHERE doc_id=? AND state='found'", (doc,)).fetchone()
    return (crypto.dec(r["body"]) or "") if r else None


# (#1880) Apply's Undo is signed, as a tag's deletion's is (doccat._undo_mac): undo takes only one this install gave
# for this profile's rule, so an editor can't craft one that takes from rows what the Apply never set. What's signed is
# the profile, the rule and the Apply's stamp; what's put back is in each row, under the stamp (ruled), never in the
# request: the API takes bodies of at most 64 KB (nginx.conf's client_max_body_size), and the rows a large Apply
# changes, sent back whole, wouldn't fit; restoring them whole would also undo what a person changed since.
def _sign(db, pid, rid, stamp):
    """The Undo's "sig", 64 hex characters: the pepper's MAC (security.pepper_mac, under UNDO_LABEL) of [pid, rid,
    stamp] as JSON."""
    from . import atrest, security as sec
    if sec._pepper is None:
        atrest.load_pepper(db)
    return sec.pepper_mac(UNDO_LABEL + json.dumps([pid, rid, stamp]).encode("ascii")).hex()


def undo(db, pid, rid, u):
    """An Apply of the profile's rule rid undone, from its undo (u: {"rule", "apply", "sig"}, apply's own): each row
    holding something of that Apply has it put back (the value before and what held it before; its tags taken off;
    a row it made deleted once nothing else is left in it) when all of it is still as the rule left it, else it's left
    whole as it is and counted kept (a person changed it since). A tag of it deleted from the profile since is off
    already: it keeps no row from being put back. One revision move. Returns {"restored", "kept"}.
    RuleError(UNDO_FORGED), writing nothing, for any undo but this rule's Apply's in this profile; NotFound(NO_RULE)
    for a rule not the profile's. Call inside a transaction."""
    _one(db, pid, rid)
    stamp = u.get("apply") if isinstance(u, dict) else None
    if not (isinstance(u, dict) and u.get("rule") == rid and not isinstance(u.get("rule"), bool)
            and isinstance(stamp, str) and _STAMP.fullmatch(stamp) and isinstance(u.get("sig"), str)
            and hmac.compare_digest(u["sig"].encode("utf-8", "surrogatepass"), _sign(db, pid, rid, stamp).encode("ascii"))):
        raise RuleError(UNDO_FORGED)
    restored, kept, known = 0, 0, _known(db, pid)
    for row_id, body in doccat._bodies(db, pid):
        ruled = body.get("ruled")
        if not isinstance(ruled, dict):
            continue
        fields = [f for f in ("kind", "from") if _held(ruled.get(f)) and len(ruled[f]) == 5 and ruled[f][0] == rid
                  and ruled[f][2] == stamp]
        held = ruled.get("tags") if isinstance(ruled.get("tags"), dict) else {}
        tags = [t for t, x in held.items() if x == [rid, stamp]]
        made = ruled.get("made") == stamp
        if not (fields or tags or made):
            continue
        on = body.get("tags") if isinstance(body.get("tags"), list) else []
        if not (all(body.get(f) == ruled[f][1] for f in fields) and all(t.isdigit() and (int(t) in on or int(t) not in known) for t in tags)):
            kept += 1   # changed since: left whole, as it is
            continue
        for f in fields:
            _, _, _, was, was_ruled = ruled[f]
            if was is None:
                body.pop(f, None)
            else:
                body[f] = was
            if was_ruled is None:
                del ruled[f]
            else:
                ruled[f] = was_ruled
        for t in tags:
            if int(t) in on:
                on.remove(int(t))
            del held[t]
        if on:
            body["tags"] = on
        else:
            body.pop("tags", None)
        if not held:
            ruled.pop("tags", None)
        if made:
            del ruled["made"]
        if not ruled:
            body.pop("ruled", None)
        if made and not any(k != "ruled" for k in body):
            db.execute("DELETE FROM doc_catalog WHERE id=?", (row_id,))
        else:
            doccat._rewrite(db, row_id, body)
        restored += 1
    if restored:
        records._bump(db, pid)
    return {"restored": restored, "kept": kept}


# ---------------------------------------------------------------- Export everything and loading it (Task 8)

def for_export(db, pid):
    """(docRules of data.json, {rule id: its place in it, from 1}): the profile's rules in order, each {"match", "field",
    "words", "tags" (by name: those the profile still has), "kind"?, "from"?, "on"}. A rule left with nothing to do (its
    tags deleted, Ruling 3) is left out: an export couldn't load it. A catalogue row's ruled names a rule by its place
    (doccat.for_export)."""
    names = {t["id"]: t["name"] for t in doccat.tags(db, pid)}
    out, places = [], {}
    for i, _, b in _rows(db, pid):
        tags = [names[t] for t in b.get("tags") or [] if t in names]
        if not (tags or b.get("kind") or b.get("from")):
            continue
        x = {"match": b.get("match", "any"), "field": b.get("field", "either"), "words": b.get("words") or "", "tags": tags}
        x.update({k: b[k] for k in ("kind", "from") if b.get(k)})
        x["on"] = _on(b)
        out.append(x)
        places[i] = len(out)
    return out, places


def from_export(x):
    """One entry of an export's docRules, checked: {"body" (check's, without tags), "tags" (names, folded, no repeats
    ignoring case, at most TAGS_MOST)}. ValueError (RuleError, CatalogError in the catalogue's words) saying why it
    can't be loaded."""
    if not isinstance(x, dict):
        raise ValueError("it isn't an object")
    names = x.get("tags") if x.get("tags") is not None else []
    if not isinstance(names, list):
        raise RuleError(f"A tag's name is 1 to {doccat.NAME_MOST} characters.")
    held = {}
    for n in names:
        n = doccat._tag_name(n)
        held.setdefault(n.casefold(), n)
    if len(held) > TAGS_MOST:
        raise RuleError(f"A rule adds at most {TAGS_MOST} tags.")
    body = check({k: x[k] for k in ("match", "field", "words", "kind", "from", "on") if k in x}, set(), named=len(held))
    return {"body": body, "tags": list(held.values())}


def _same(body):
    """What tells two rules apart when an export is loaded: what they look for and what they do (not whether on)."""
    return (body.get("match"), body.get("field"), (body.get("words") or "").casefold(), frozenset(body.get("tags") or ()),
            body.get("kind"), body.get("from"))


def restore(db, pid, rules, tag_list):
    """An export's rules put back into profile pid (export.restore, inside its transaction, before the catalogue):
    rules from_export's, tag_list doccat.tag_from_export's. The tags first: each matched to one of the profile's by name
    ignoring case, else made (docTags' with their colours, then a name only a rule holds with colour 0). Then each rule,
    after the profile's own: one like it here already (_same) is left as it is and counted "here", else added, past MOST
    with the profile's own refused (RuleError; the caller's transaction undoes what was written). Returns ({its place
    in rules, from 1: the id of the rule written or found}, added, here)."""
    have = {t["name"].casefold(): t["id"] for t in doccat.tags(db, pid)}

    def tag_id(name, colour=0):
        if name.casefold() not in have:
            have[name.casefold()] = doccat.make_tag(db, pid, name, colour)["id"]
        return have[name.casefold()]

    for t in tag_list:
        tag_id(t["name"], t["colour"])
    for x in rules:
        for n in x["tags"]:
            tag_id(n)
    mine = {}
    rows = _rows(db, pid)
    for i, _, b in rows:
        mine.setdefault(_same(b), i)
    count, places, added, here = len(rows), {}, 0, 0
    pos = max((p for _, p, _ in rows), default=0)
    for n, x in enumerate(rules, 1):
        ids = list(dict.fromkeys(have[t.casefold()] for t in x["tags"]))
        body = {**x["body"], **({"tags": ids} if ids else {})}
        if _same(body) in mine:
            places[n] = mine[_same(body)]
            here += 1
            continue
        if count >= MOST:
            raise RuleError(f"A profile has at most {MOST} document rules.")
        pos += 1
        rid_ = db.execute("INSERT INTO doc_rules(profile_id, position, body, created_by, created) VALUES(?, ?, ?, NULL, ?)",
                          (pid, pos, records._enc(body), dbm.now())).lastrowid
        mine[_same(body)] = places[n] = rid_
        count += 1
        added += 1
    if added:
        records._bump(db, pid)
    return places, added, here
