"""A profile's records as rows: imports, events, series and results (schema version 10, see db.py).

The page reads one object per profile (GET /api/profiles/{pid}/data), in the shape build.py has always written
to data.json, and each part of it has its place:

  events     [{id, t, k, title, sub, end, abn, hidden...}]   one row each in events (body); one holding a file with its
                                                             document's catalogue, "doc": {kind, tags, from...}, a key
                                                             document's with "keyDoc": {kind, kept} (doccat.py, #1401)
  details    {event id: {...}}                               events.detail; the page's data has only some (page(),
                                                             #217): the rest come when a record is opened (details())
  costs      [{id: event id, d, billed, paid, owe...}]       events.cost, the claim's own row
  labs       [{name, unit, panel, loinc, n, txt, pts}]       series, with each point of pts a row in results
  the rest   built, source, upcoming, problems, outOfPocket, milestones, clinicWeights...   imports.meta
             (milestones there are no longer what the page shows: they are a setting since #39, milestones.py)
  edits      [{id, action, found, ids...}]                   the edits table: corrections made in the app, applied
                                                             after the rows (edits.py), never part of an import
  same       [{id, same, found, sides...}]                   the same_results table: results from two sources the
  possible   [{ref, a, b}]                                   person said are the same (shown once) or not, applied
                                                             last; and the possible matches still undecided
                                                             (crossmatch.py, #96). Only when there are any
  imports    {import id: {label, origin, format, at, synced, name?}}  the imports rows: where each record came from
                                                             (#100); name: what the person calls it (#38).
                                                             Each event and lab series names its import as "imp"; a
                                                             series' results are all of its import. Sent once here,
                                                             so no row repeats its importer's label
  oop        {payments, claims}                              out-of-pocket costs worked out (oop.py, #55): where
                                                             each payment came from, HSA/FSA, the claim it paid,
                                                             and what is counted; only with payments or marks
  journal    [{id, kind, t, title, severity, note, med, by...}]  the journal table: notes, symptoms and side
                                                             effects people wrote (journal.py), never part of an
                                                             import; left out while there are none
  medications [{name, key, rxnorm, spans, changes, fills...}]  each medication's listings as spans, its dose changes
                                                             and its pharmacy fills (medications.py, #50), worked out
                                                             from the events above; left out while there are none.
                                                             With the profile's own ("own") and its changes to the
                                                             records' ("change", "listed"), the med_entries table (#1091)
  hiddenMeds [{key, name, id, start, stop}]                  the records' medications hidden by hand (#1093), their
                                                             records kept; left out while there are none
  medEntries [{id, key, own, name, ..., hidden?, by...}]     (an export's only, assemble(raw=True)) the med_entries rows
  familyHistory [{relation, name, conditions, deceased...}]  family history (family.py, #1134): the imports' entries,
                                                             those hidden by hand left out, and the profile's own ("own"),
                                                             the family_entries table; hiddenFamily [{key, relation, id}]
                                                             those hidden; familyEntries (an export's only) the rows
  reminders  [{id, med, name, times, days, from, until, tz, on, by...}]  the med_reminders table: medication reminders
                                                             for the calendar feed (med_reminders.py, #162), never part
                                                             of an import; left out while there are none
  doses      [{id, med, name, t, status, note, slot, by...}]  the med_doses table: the medication log, doses people
                                                             logged as taken, taken late or skipped (med_log.py, #235),
                                                             never part of an import; left out while there are none
  followups  [{id, text, due, said, about, show, done, by...}]  the followups table: follow-ups from a visit
                                                             (followups.py, #1138); left out while there are none
  requests   [{id, to, sent, rule, status, due, import...}]  the records_requests table: records requests, each with
                                                             its due dates worked out (rec_requests.py, #1133)

store() takes such an object apart into the rows of one import; assemble() puts a profile's imports back
together. An event's id is its row's, so the ids an import arrives with are mapped on the way in, the ones a lab
day lists (details[...].ids) included. With several imports, lists in their meta are joined and single values
come from the newest.

Everything a row holds is encrypted (crypto.enc); only ids and the links between rows are plain. The one exception
is key_hash (schema version 13) on events and series: a keyed hash of the source key the importer gave (the key
itself stays inside the encrypted body), so an import preview finds records it has seen before without decrypting
every row. '' means the record has no key; NULL, not worked out yet (backfill_key_hashes, at start-up).
"""
import collections, functools, hashlib, hmac, json, re, threading
from contextlib import contextmanager, nullcontext

from . import appeals, config, costplan, crossmatch, crypto, documents, edits, encounters, family, followups, journal, kinds, labmap, medications, oop, problems, rec_requests, steady, unitchoices, units
from .importers import NAME_RE, common

FORMAT = "sanguity-data"            # imports.format of a data.json (build.py, the demo, an export zip)
ROWS = ("events", "details", "labs", "costs")   # the parts kept as rows; the rest of the object is the meta
SERVED = ("imports", "edits", "same", "possible", "journal", "medications", "oop", "reminders", "doses", "supply",
          "hiddenMeds", "medEntries", "corrections", "costPlans", "costBills", "hiddenFamily", "familyEntries",
          "insurance", "followups", "requests", "labNames", "docCatalog", "docTags", "docLinks", "docRules", "prep", "appeals")   # parts assemble() adds: never stored from an import (an
                           # export's data.json has them, and its corrections, #589, its own medications, #1091,
                           # and its insurance plans, #1137: those go back into their own tables, export.restore;
                           # labNames, Sanguity's names for its labs, #1332, worked out again from the records; the
                           # documents' catalogue and tags, #1401, back into theirs too, as its links between
                           # documents and records, docLinks, documents 3b, and its rules, docRules, documents 4;
                           # each document's links are never served: doccat.LINKS is taken out as the records are
                           # kept, _entry, for the documents listing only; visit prep, visit-prep 8, back into its own
                           # tables, never records; each medication's supply settings, refill 3, #1667, back into
                           # med_supply)


def _enc(obj):
    """obj sealed as a stored field. (#1892) A lone surrogate in it is stored as U+FFFD (crypto.utf8): the safety net for
    records read from files and sources; text a person types in is refused before it gets here (typed, #1561)."""
    return crypto.enc(json.dumps(obj, separators=(",", ":"), ensure_ascii=False), mend=True)


def typed(value):
    """(#1561, #1892) Records a person typed in, refused when their text holds a lone surrogate (JSON's "\\ud800"): the
    UnicodeEncodeError raised is answered 400 (main.unsavable_text), as the journal's is, not stored as U+FFFD."""
    json.dumps(value, ensure_ascii=False, default=str).encode("utf-8")


def _dec(text):
    return None if text is None else json.loads(crypto.dec(text))


def dec_or_none(text):
    """A stored row's JSON, or None where it can't be read; a missing key is raised, as ever."""
    try:
        return _dec(text)
    except ValueError:
        return None


# ---------------------------------------------------------------- stored rows as they're read
# What importers.check asks of a file, asked too of what was saved without being asked it: a field that holds another kind of
# value than the table (kinds.py) says is read as not there, or as text where that loses nothing. Nothing stored is changed.
# The names the app keeps for its own notes (kinds.NOTES) are never read from one. left: a list each value left out is added to.

def body_of(text, left=None):
    """A stored event's body, as it's read; one that says nothing when it isn't an object."""
    return kinds.read("event", _dec(text), left) or kinds.read("event", {})


def detail_of(text, left=None):
    """A stored event's details, as they're read; None when they aren't an object."""
    return kinds.read("detail", _dec(text), left)


def cost_of(text, left=None):
    """A stored Costs row, as it's read; None when it isn't an object."""
    return kinds.read("cost", _dec(text), left)


def point_of(text, left=None):
    """A stored result, as it's read; None when it isn't one that can be shown (no time, or no number)."""
    return kinds.read("point", _dec(text), left)


def meta_of(text, left=None):
    """An import's stored profile-wide part, as it's read; its costs of no event, [place, row] each, too."""
    meta = kinds.read("meta", _dec(text), left) or {}
    if "costs" in meta:
        rows = [(x[0], kinds.read("cost", x[1], left)) for x in meta["costs"]
                if isinstance(x, list) and len(x) == 2 and isinstance(x[0], int)] if isinstance(meta["costs"], list) else []
        meta["costs"] = [x for x in rows if x[1] is not None]
    return meta


def _bump(db, pid):
    db.execute("UPDATE profiles SET records_rev=records_rev+1 WHERE id=?", (pid,))
    if db.in_transaction:   # (#1909) noted until it ends: _entry keeps nothing it reads of the profile meanwhile
        from . import db as dbm
        dbm._bumped.setdefault(id(db), set()).add(pid)   # (setdefault: a transaction begun by hand, not transaction())


def _set_doses(raw, doses):
    """(#1959) raw (a cached body or page JSON blob) with its "doses" replaced, or omitted when empty."""
    if raw is None:
        return None
    data = steady.loads(raw)
    if doses:
        data["doses"] = doses
    else:
        data.pop("doses", None)
    return _all(data)


_dosed = {}   # (phone mode) {(profile id, its created): the records_revs a dose's write alone moved it to, since the app started}


def rev(db, pid):
    return db.execute("SELECT records_rev FROM profiles WHERE id=?", (pid,)).fetchone()[0]


def only_dosed(db, pid, since):
    """(phone mode) Whether nothing but doses was written to the profile's records since they were at records_rev since."""
    now, created = db.execute("SELECT records_rev, created FROM profiles WHERE id=?", (pid,)).fetchone()
    with _cache_lock:
        return since <= now and all(n in _dosed.get((pid, created), ()) for n in range(since + 1, now + 1))


def keep_doses(db, pid):
    """(#1959) Advance records_rev for a dose write and update the cached entry in place after commit, so the next
    read of the records or supply counts keeps the cache warm without calling _assemble. Only keeps the entry inside
    dbm.transaction(); do not call inside a savepoint that may roll back."""
    from . import db as dbm, med_log
    r = db.execute("SELECT records_rev, created FROM profiles WHERE id=?", (pid,)).fetchone()
    _bump(db, pid)
    if not r or not db.in_transaction or dbm._after.get(id(db)) is None:
        return

    def noted():   # (once it's saved: one not noted yet reads as any other change)
        with _cache_lock:
            _dosed.setdefault((pid, r["created"]), set()).add(r["records_rev"] + 1)
    if config.PHONE:
        dbm.after_commit(db, noted)
    old_key = (r["records_rev"], r["created"])
    new_key = (r["records_rev"] + 1, r["created"])
    with _cache_lock:
        hit = _cache.get(pid)
        cached = hit is not None and hit["key"] == old_key
    if not cached:
        return
    doses = med_log.listing(db, pid)

    def update():
        with _cache_lock:
            cur = _cache.get(pid)
            if cur is None or cur["key"] != old_key:
                return
        body = _set_doses(cur["body"], doses)
        page = _set_doses(cur["page"], doses)
        with _cache_lock:
            if _cache.get(pid) is cur:
                _cache[pid] = {**cur, "key": new_key, "rev": _rev(new_key), "body": body, "page": page}
    dbm.after_commit(db, update)


def store(db, pid, data, origin, fmt=FORMAT, now=None, by=None):
    """Add data (the data.json shape, already checked to have an events list) to profile pid as one new import.
    by: the account that typed it in (imports.created_by, #325). Call inside a transaction. Returns the import's id."""
    from . import db as dbm
    assert db.in_transaction, "records.store must run inside a transaction"
    details = {str(k): v for k, v in (data.get("details") or {}).items()}
    events = [e for e in data.get("events") or [] if isinstance(e, dict)]
    meta = {k: v for k, v in data.items() if k not in ROWS and k not in SERVED}

    # the new ids, decided up front (the transaction holds the write lock), so a lab day can list them: after the
    # highest there has been (AUTOINCREMENT's count, schema version 39), so an undone import's never come again (#588)
    base = db.execute("""SELECT MAX(IFNULL((SELECT MAX(id) FROM events), 0),
                                IFNULL((SELECT seq FROM sqlite_sequence WHERE name='events'), 0))""").fetchone()[0]
    ids = {}
    for n, e in enumerate(events, start=base + 1):
        ids.setdefault(str(e.get("id")), n)   # a repeated id: its details and cost go to the first
    costs, loose = {}, []
    for seq, c in enumerate(data.get("costs") or []):
        key = str(c.get("id")) if isinstance(c, dict) else None
        if key in ids and key not in costs:
            costs[key] = (seq, c)
        else:   # a cost with no event of its own still shows on the Costs tab
            loose.append([seq, {**c, "id": None} if isinstance(c, dict) else c])
    if loose:
        meta["costs"] = loose

    number = None   # (the next one the database counts)
    if config.PHONE:
        from . import watch_store
        number = watch_store.new_number(db, pid)
    iid = db.execute("INSERT INTO imports(id, profile_id, at, origin, format, meta, created_by) VALUES(?, ?, ?, ?, ?, ?, ?)",
                     (number, pid, now or dbm.now(), origin, fmt, _enc(meta), by)).lastrowid
    rows, secret = [], _key_secret(db)
    for n, e in enumerate(events, start=base + 1):
        key = str(e.get("id"))
        first = ids[key] == n
        d = details.get(key) if first else None
        if isinstance(d, dict) and isinstance(d.get("ids"), list):
            d = {**d, "ids": list(dict.fromkeys(ids[str(i)] for i in d["ids"] if str(i) in ids))}   # (each once)
        seq, c = costs.get(key, (None, None)) if first else (None, None)
        if isinstance(d, dict) and edits.ROWS_FROM in d:
            d = {k: v for k, v in d.items() if k != edits.ROWS_FROM}
        # (what merges work out, FOLDED and ROWS_FROM, goes: an export never holds it, and brings the merges themselves)
        rows.append((n, pid, iid, _enc({k: v for k, v in e.items() if k not in ("id", "imp", edits.FOLDED)}),
                     None if d is None else _enc(d), None if c is None else _enc({**c, "id": n}), seq, _hash(secret, e.get("key"))))
    db.executemany("INSERT INTO events(id, profile_id, import_id, body, detail, cost, cost_seq, key_hash) VALUES(?, ?, ?, ?, ?, ?, ?, ?)", rows)

    loaded = fmt in (FORMAT, EXPORT_FORMAT)   # (#1549) an export, loaded or uploaded
    froms = data.get("imports") if loaded and isinstance(data.get("imports"), dict) else {}
    for s in data.get("labs") or []:
        if not isinstance(s, dict):
            continue
        body = {k: v for k, v in s.items() if k not in ("pts", "imp", labmap.SRC_FMT, *SERIES_WORKED_OUT)}
        if loaded and (src := _src_fmt(froms, s)):   # (#1549) an export's series: the importer it came from
            body[labmap.SRC_FMT] = src
        sid = db.execute("INSERT INTO series(profile_id, import_id, body, key_hash) VALUES(?, ?, ?, ?)",
                         (pid, iid, _enc(body), _hash(secret, s.get("key")))).lastrowid
        db.executemany("INSERT INTO results(profile_id, import_id, series_id, body) VALUES(?, ?, ?, ?)",
                       [(pid, iid, sid, _enc(p)) for p in s.get("pts") or []])
    _bump(db, pid)
    return iid


LAB_IDS = "_labIds"   # each lab series' units.IDENTS, in the order of "labs": taken out before anything is served
SERIES_WORKED_OUT = labmap.WORKED_OUT   # never kept from a file: worked out as the records are put together
_series_body = labmap.series_body       # a stored series' body as it's read (0.3.0 security pass)


def _src_fmt(froms, s):
    """(#1549) The importer a series of an export came from, or None: the one it first came from, where it says so (an
    export of records loaded from one: importers/sanguity.py sets it from the file's "imports" map on an upload), else
    its import's format in the file (data.json's "imports" map and the series' "imp"); only a name an importer could
    have, never a data file's."""
    of = froms.get(str(s.get("imp"))) if s.get("imp") is not None else None
    for f in (s.get(labmap.SRC_FMT), of.get("format") if isinstance(of, dict) else None):
        if isinstance(f, str) and len(f) <= 80 and f != FORMAT and NAME_RE.fullmatch(f):
            return f
    return None


# ---------------------------------------------------------------- source keys, found without decrypting (#22, #89)

def _key_secret(db):
    """The HMAC key for key_hash: derived from the pepper (atrest.load_pepper), which never changes, so the hashes
    stay valid across a rotation of the data key."""
    from . import atrest, security as sec
    if sec._pepper is None:
        atrest.load_pepper(db)
    return hashlib.sha256(b"sanguity source keys\x00" + sec._pepper).digest()


def _hash(secret, key):
    if not isinstance(key, str) or not key.strip():
        return ""
    return hmac.new(secret, key.encode("utf-8"), hashlib.sha256).hexdigest()[:32]


def key_hashes(db, keys):
    """{source key: its key_hash} for the keys given (others skipped)."""
    secret = _key_secret(db)
    return {k: _hash(secret, k) for k in keys if isinstance(k, str) and k.strip()}


def backfill_key_hashes(db):
    """Work out key_hash for rows written before schema version 13. Safe to repeat. Returns how many rows. One that can't
    be read keeps none and is left (repair_state): every start tries it again."""
    from . import db as dbm, repairs
    secret, n, left = _key_secret(db), 0, []

    def hashed(table, r):
        try:
            return _hash(secret, (_dec(r["body"]) or {}).get("key"))
        except (crypto.KeyError_, ValueError, AttributeError):
            left.append(f"{'event' if table == 'events' else table} {r['id']}")   # (as rekey_stamped names it: counted once)
            return None
    for table in ("events", "series"):
        rows = db.execute(f"SELECT id, body FROM {table} WHERE key_hash IS NULL").fetchall()
        done = [(h, r["id"]) for r in rows if (h := hashed(table, r)) is not None]
        if done:
            with dbm.transaction(db):
                db.executemany(f"UPDATE {table} SET key_hash=? WHERE id=?", done)
            n += len(done)
    repairs.tried(db, HASHES, left)
    return n


STAMPED_KEYS = "fhir_stamped_keys"   # meta, set by schema step 44: rekey_stamped hasn't run yet
_STAMPED = re.compile(r"fhir:([^|]*#[^|]*)\|([A-Za-z]+/.+)$", re.S)   # fhir:<a meta.source stamped per write>|<type>/<id>...
_NAMED = re.compile(r"fhir:(?!lab(?:item|day):)([^|#?:]+:[^|#?]+)\|[A-Za-z]+/[^|]+$")   # fhir:<a server>|<type>/<id>: an upload mixing servers


def rekey_stamped(db):
    """Once, at start-up after schema step 44 (#1032): records saved before #1022 from a server that stamps meta.source
    per write (HAPI FHIR's "#<request id>", "<base>#<request id>") were keyed by the stamp, "fhir:#<request>|<type>/<id>"
    (their "ver" lost), so each was added again as a copy when it changed at its source. Each is keyed as the FHIR
    importer keys it now: by its stable source (the part before "#", else the server of the connection whose pull saved
    it), plainly ("fhir:<type>/<id>") where that's its import's one server, "fhir:<source>|<type>/<id>" where its import
    mixes servers; its "ver" says that source where it says none. Events (their key_hash, and a lab event's rows'
    "keys"), the profile-wide lists' entries, and the corrections, Costs marks and appeals of claims (#1673) that find
    them by key, what a lab event's correction holds among them. -> how many records were keyed again

    Record by record (#1044): one it can't read or key (an event, a list's entry, an import's lists, a correction,
    Costs mark or appeal) is left as it is, named in the app's log and the install log, and the rest are keyed; the mark is
    cleared only once none was left, so each start-up tries those again, and the app starts whatever they hold. While a
    correction, mark or other row that finds a record by its key is among those left, the old keys and new are kept
    sealed (MOVES), so it moves at the start that can read it, its record keyed long before."""
    from . import activity, db as dbm, doccat, lookmarks, preview, repairs
    if not dbm.meta_get(db, STAMPED_KEYS):
        repairs.tried(db, REKEY)
        return 0
    secret, n, left = _key_secret(db), 0, []
    with dbm.transaction(db):
        moved = collections.defaultdict(dict)   # profile id -> {old key: new key}
        for imp in db.execute("""SELECT i.id, i.profile_id, i.meta, c.fhir_base FROM imports i
                                 LEFT JOIN connections c ON c.id = i.connection_id ORDER BY i.id""").fetchall():
            evs = []
            for r in db.execute("SELECT id, body, detail FROM events WHERE import_id=?", (imp["id"],)).fetchall():
                try:
                    b, d = _dec(r["body"]) or {}, _dec(r["detail"])
                    if not isinstance(b, dict):
                        raise ValueError("not a record")
                    evs.append((r["id"], b, d))
                except Exception:
                    left.append(f"event {r['id']}")
            try:
                meta = _dec(imp["meta"]) or {}
                lists = preview._meta_lists(meta)
                keys = [b.get("key") for _, b, _ in evs] + [k for _, _, d in evs if isinstance(d, dict) for k in d.get("keys") or []] + \
                    [x.get("key") for items in lists.values() for x in items if isinstance(x, dict)]
                keys = [k for k in keys if isinstance(k, str)]
            except Exception:
                left.append(f"import {imp['id']}")
                continue

            def source(k):
                m = _STAMPED.match(k)
                return (common.stable_source(m.group(1)) or imp["fhir_base"] or "").strip() if m else None
            try:
                if not any(source(k) is not None for k in keys):
                    continue
                servers = {preview._server(source(k)) for k in keys if _STAMPED.match(k)} | \
                    {preview._server(m.group(1)) for k in keys if (m := _NAMED.match(k))}
            except Exception:
                left.append(f"import {imp['id']}")
                continue
            mixed, got = len(servers - {""}) > 1, {}   # got: this record's keys moved, kept once it's saved

            def new(k):
                if not (isinstance(k, str) and (m := _STAMPED.match(k))):
                    return k
                s = source(k)
                to = f"fhir:{s}|{m.group(2)}" if mixed and s else f"fhir:{m.group(2)}"
                got.setdefault(k, to)
                return to

            def keep():
                for k, to in got.items():
                    moved[imp["profile_id"]].setdefault(k, to)
                got.clear()

            def said(x, k):   # its "ver" says its source, where it says none
                s = source(k) if isinstance(k, str) else None
                v = x.get("ver") if isinstance(x.get("ver"), dict) else {}
                if s and not common.stable_source(v.get("server")):
                    x["ver"] = {**v, "server": s}
            for eid, b, d in evs:
                got.clear()
                try:
                    first = next((k for k in [b.get("key"), *(d.get("keys") or [] if isinstance(d, dict) else [])]
                                  if isinstance(k, str) and _STAMPED.match(k)), None)
                    if first is None:
                        continue
                    if b.get("k") != "lab":
                        said(b, first)
                    b["key"] = new(b.get("key"))
                    if isinstance(d, dict) and isinstance(d.get("keys"), list):
                        d["keys"] = [new(k) for k in d["keys"]]
                    db.execute("UPDATE events SET body=?, detail=?, key_hash=? WHERE id=?",
                               (_enc(b), None if d is None else _enc(d), _hash(secret, b.get("key")), eid))
                except Exception:
                    left.append(f"event {eid}")
                    continue
                keep()
                n += 1
            changed = False
            for items in lists.values():
                for x in items:
                    if isinstance(x, dict) and isinstance(x.get("key"), str) and _STAMPED.match(x["key"]):
                        got.clear()
                        try:
                            y = dict(x)
                            said(y, y["key"])
                            y["key"] = new(y["key"])
                        except Exception:
                            left.append(f"an entry of import {imp['id']}'s lists")
                            continue
                        x.update(y)
                        keep()
                        changed, n = True, n + 1
            if changed:
                db.execute("UPDATE imports SET meta=? WHERE id=?", (_enc(meta), imp["id"]))
        kept, broken = {}, False   # kept: {profile id: {old key: new key}} from a start that left a row
        if (sealed := dbm.meta_get(db, MOVES)):
            try:
                kept = {int(p): dict(m) for p, m in json.loads(crypto.dec(sealed)).items()}
            except (ValueError, TypeError, AttributeError, crypto.KeyError_):   # weakened: left, and not written over
                left.append("the keys still to move")
                broken = True
        moves, rows_at = {p: {**moved.get(p, {}), **kept.get(p, {})} for p in {*moved, *kept}}, len(left)
        for pid, to in moves.items():
            changes = db.total_changes
            for r in db.execute("SELECT id, target_key, other_key, value FROM edits WHERE profile_id=?", (pid,)).fetchall():
                try:
                    tk, ok = crypto.dec(r["target_key"]), crypto.dec(r["other_key"]) if r["other_key"] else None
                    v = _dec(r["value"]) if r["value"] is not None else None
                    held = {f: [to.get(h, h) for h in v[f]] for f in ("holds", "other_holds")
                            if isinstance(v, dict) and isinstance(v.get(f), list) and any(h in to for h in v[f])}
                    if tk in to or ok in to or held:
                        tk, ok = to.get(tk, tk), to.get(ok, ok) if ok else None
                        db.execute("UPDATE edits SET target=?, target_key=?, other=?, other_key=?, value=? WHERE id=?",
                                   (edits.target_hash(tk), crypto.enc(tk), None if ok is None else edits.target_hash(ok),
                                    None if ok is None else crypto.enc(ok), _enc({**v, **held}) if held else r["value"], r["id"]))
                except Exception:
                    left.append(f"correction {r['id']}")
            for r in db.execute("SELECT id, target_key FROM cost_marks WHERE profile_id=?", (pid,)).fetchall():
                try:
                    if (tk := crypto.dec(r["target_key"])) in to:
                        db.execute("UPDATE OR IGNORE cost_marks SET target=?, target_key=? WHERE id=?",
                                   (oop.target_hash(to[tk]), crypto.enc(to[tk]), r["id"]))
                except Exception:
                    left.append(f"Costs mark {r['id']}")
            doccat.move_keys(db, pid, to, left)   # (#1879) the documents' catalogue rows, found by the same keys
            lookmarks.move_keys(db, pid, to, left)   # (#1671) and Waiting for you's answers about the records
            appeals.move_keys(db, pid, to, left)   # (#1673) the appeals of claims, by their claim's key
            if pid in moved or db.total_changes != changes:
                _bump(db, pid)
        if not broken and len(left) == rows_at:   # every row moved
            dbm.meta_set(db, MOVES, None)
        elif not broken and moves != kept:
            dbm.meta_set(db, MOVES, crypto.enc(json.dumps(moves, sort_keys=True)))
        if left:   # tried again at the next start-up
            print(f"Couldn't key {len(left)} record(s) saved before #1022 as they are now, so they were left as they were "
                  f"(tried again at the next start-up): {', '.join(left)}.", flush=True)
            if n or left != _last_left(db):   # (a start that finds the same ones says it only in the install log)
                activity.log(db, "records.rekey", detail={"left": left}, actor=activity.START_UP)
        else:
            dbm.meta_set(db, STAMPED_KEYS, None)
    repairs.tried(db, REKEY, left)
    return n


def _last_left(db):
    """What the app's log last said rekey_stamped left, or None."""
    r = db.execute("SELECT detail FROM activity WHERE action='records.rekey' ORDER BY id DESC LIMIT 1").fetchone()
    try:
        return json.loads(crypto.dec(r[0]))["left"] if r else None
    except (ValueError, TypeError, KeyError, crypto.KeyError_):
        return None


def repair_state(db):
    """backfill_key_hashes', rekey_stamped's and merge_copies' (repairs.py)."""
    from . import db as dbm, repairs

    def unhashed():   # (a start works them out before the copies are merged: once those are, it isn't untried)
        return not repairs.was_tried(db, MERGE) and any(
            db.execute(f"SELECT 1 FROM {t} WHERE key_hash IS NULL LIMIT 1").fetchone() for t in ("events", "series"))
    return repairs.state(db, {HASHES: unhashed,
                              REKEY: lambda: dbm.meta_get(db, STAMPED_KEYS), MERGE: lambda: dbm.meta_get(db, COPIES)})


HASHES, REKEY, MERGE = "records.hashes", "records.rekey", "records.copies"   # (repairs.py's names)
MOVES = "fhir_stamped_moves"   # meta, sealed (atrest.seal_everything): rekey_stamped's old keys and new, rows still to move
COPIES = "fhir_stamped_copies"   # meta, set by schema step 45: merge_copies hasn't run yet
LAB_KINDS = ("lab", "labitem", "labday")   # merged row by row (#1082: _merge_lab_copies), each row its own result's


def _copy_key(k):
    """Whether copies of one record of a connected source can share key k: a FHIR record's own (preview._record_key,
    not a day's or a content hash), keyed as it is now (not one rekey_stamped left stamped)."""
    from . import preview
    return isinstance(k, str) and k.startswith("fhir:") and preview._record_key(k) and not _STAMPED.match(k)


def merge_copies(db):
    """Once, at start-up after schema step 45, when rekey_stamped has run (#1068): records of one connection
    sharing one key, the copies #1022's bug made (each changed record added again at a pull, under a key of its own
    until rekey_stamped keyed them alike), are one record each, as updates in place would have left it: the earliest
    pull's, saying what the latest says, each later pull's version kept as what that pull changed (sync_changes), so
    undoing a pull puts back what the one before it brought and never takes away a record an earlier pull brought too.
    The later copies are removed (what a pull since changed of the latest goes with the record kept). Events (not lab
    events, whose rows are each their own result's), the profile-wide lists' entries, and a Costs mark the keying
    couldn't move onto the kept one's because it had one (the later of the two kept). Corrections find the kept one by
    its key already. Lab results row by row (#1082, _merge_lab_copies). Uploads' records aren't touched. Said in the
    app's log and the install log, with those counts. -> {"events", "results", "entries", "marks"}: how many removed
    or moved; None when it's not to run now

    What can't be read, or rekey_stamped couldn't key, is left as it is, and the mark is kept while anything is, so each
    start tries again. Copies are merged without it only where reading it later gives what reading all at once would
    have: one that may be a copy and lies between two others (by pull) keeps those apart, as merged without it, its
    older words would later be taken for the latest. Lab results of a connection with such a record are all left.
    Nor is an earlier copy changed by a pull later than any change of the latest, to other words than the latest's
    (_newer): merged, that change would be written over. Those are counted as left too. Copies are one record only by the
    server each names (_server_of), as _by_server says: the connection's own and another's may be two records under one
    key, and two other servers' always are; one of its own a pull has since named another's (_renamed) is one with an
    own one never so named only where that one was last written before it was brought. Nor are copies merged where a
    word one of them said, or says, would be neither in the record kept nor in its changes (_lost, _lab_words). Nor is a
    list's entry kept in an import that would still hold another of its key, where a change says whose it is only by the
    server (sync._slot): those are left, and counted.

    The kept one's changes are those of one record from the start (_timeline), so imports are undone in any order, and
    every pull that changed a copy is one of them, so the next start reads when its source last wrote it (_by_server)."""
    from . import activity, db as dbm, preview, repairs, sync
    if not dbm.meta_get(db, COPIES):
        repairs.tried(db, MERGE)
        return None
    if dbm.meta_get(db, STAMPED_KEYS) and not repairs.was_tried(db, REKEY):
        return None
    out, pids, left = {"events": 0, "results": 0, "entries": 0, "marks": 0}, set(), set()
    held = set()   # copies left apart so that no word of one is lost or written over
    with dbm.transaction(db):
        imps = db.execute("SELECT id, profile_id, connection_id, meta FROM imports WHERE connection_id IS NOT NULL "
                          "ORDER BY id").fetchall()
        bases = dict(db.execute("SELECT id, fhir_base FROM connections").fetchall())
        metas = {}   # import id -> (its meta, its lists), where they can be read
        for imp in imps:
            try:
                meta = _dec(imp["meta"]) or {}
                metas[imp["id"]] = meta, preview._meta_lists(meta)
            except Exception:   # weakened: kept as it is, counted as left, and nothing is merged across it
                left.add(f"import {imp['id']}")
        groups = collections.defaultdict(list)   # (profile, connection, key hash) -> [(import id, event id)]
        apart = set()   # (profile id, key) of keys two sources' records share, left apart
        unknown = collections.defaultdict(list)   # (profile, connection) -> [(import id, event id)]: which record, not told
        for imp in imps:
            for r in db.execute("SELECT id, key_hash, body, detail FROM events WHERE import_id=?", (imp["id"],)).fetchall():
                at = (imp["profile_id"], imp["connection_id"])
                try:
                    b = _dec(r["body"])
                    if not isinstance(b, dict):
                        raise ValueError("not a record")
                    stamped = isinstance(b.get("key"), str) and _STAMPED.match(b["key"])
                    if b.get("k") in LAB_KINDS and not stamped:
                        d = _dec(r["detail"])
                        stamped = isinstance(d, dict) and any(isinstance(k, str) and _STAMPED.match(k) for k in d.get("keys") or [])
                except Exception:   # weakened: kept as it is, counted as left, and nothing is merged across it
                    b, stamped = None, True
                if stamped:
                    unknown[at].append((imp["id"], r["id"]))   # (keyed with its import, where that can't be read)
                    left.add(f"import {imp['id']}" if b is not None and imp["id"] not in metas else f"event {r['id']}")
                elif b.get("k") not in LAB_KINDS and _copy_key(b.get("key")) and r["key_hash"]:
                    groups[(*at, r["key_hash"])].append((imp["id"], r["id"]))
        words = lambda p: {k: p[k] for k in ("body", "detail", "cost") if k in p}   # noqa: E731  an event's change's, alone
        for (pid, cid, _), rows in groups.items():
            if len(rows) < 2:
                continue
            was, past, unread = {}, {}, []
            for iid, eid in sorted(rows):
                r = db.execute("SELECT body, detail, cost FROM events WHERE id=?", (eid,)).fetchone()
                try:
                    now = {"body": _dec(r["body"]), "detail": _dec(r["detail"]), "cost": _dec(r["cost"])}
                    past[eid] = [(x["import_id"], _dec(x["previous"])) for x in
                                 db.execute("SELECT import_id, previous FROM sync_changes WHERE event_id=? ORDER BY id", (eid,))]
                    was[eid] = (r, now)
                except Exception:   # weakened: as above
                    unread.append((iid, eid))
                    left.add(f"event {eid}")
            members = sorted(x for x in rows if x[1] in was)
            newest = {eid: max((i for i, _ in past[eid]), default=0) for _, eid in members}
            renamed = {eid: _renamed([(i, p["body"]) for i, p in past[eid]] + [(None, was[eid][1]["body"])], bases.get(cid))
                       for _, eid in members}
            several = _by_server(members, lambda x: _kind(renamed[x[1]], was[x[1]][1]["body"], bases.get(cid)),
                                 lambda x: (x[0], max(x[0], renamed[x[1]][2] if renamed[x[1]] else newest[x[1]])),
                                 bool(unread or unknown[(pid, cid)]))
            if len(several) > 1:
                apart.add((pid, was[members[0][1]][1]["body"].get("key")))
            for rows in several:
                if len(rows) < 2 or any(rows[0] < x < rows[-1] for x in unknown[(pid, cid)] + unread):
                    continue
                keep, last = rows[0][1], rows[-1][1]
                newer = [eid for _, eid in rows[:-1] if _newer(newest[eid], rows[-1][0], newest[last])
                         and not sync._same(_words(was[eid][1]), _words(was[last][1]))]
                if newer:
                    held.update(f"event {eid}" for eid in newer)
                    continue
                kept_as = _timeline(rows, past, {eid: was[eid][1] for _, eid in rows}, words, lambda x: x)
                if _lost([x for _, eid in rows for x in _states(was[eid][1], past[eid], words)],
                         _states(was[last][1], kept_as, words)):
                    held.update(f"event {eid}" for _, eid in rows[1:])
                    continue
                db.execute("DELETE FROM sync_changes WHERE event_id=?", (keep,))
                for iid, previous in kept_as:
                    db.execute("INSERT INTO sync_changes(import_id, event_id, previous) VALUES(?, ?, ?)", (iid, keep, _enc(previous)))
                db.execute("UPDATE events SET body=?, detail=?, cost=? WHERE id=?",
                           (was[last][0]["body"], was[last][0]["detail"], was[last][0]["cost"], keep))
                for _, eid in rows[1:]:
                    db.execute("DELETE FROM events WHERE id=?", (eid,))   # (with its own changes)
                    out["events"] += 1
                pids.add(pid)
        barred = {at for at, rows in unknown.items() if rows}
        for pid in dict.fromkeys(imp["profile_id"] for imp in imps):
            mine = [i for i in imps if i["profile_id"] == pid and (pid, i["connection_id"]) not in barred]
            db.execute("SAVEPOINT lab_copies")
            stay = set()   # groups of copies that, merged, would lose a word
            while True:
                try:
                    got, newer = set(), set()
                    n = _merge_lab_copies(db, mine, got, newer, bases, stay)
                except _WordsLost as e:
                    db.execute("ROLLBACK TO lab_copies")
                    stay |= e.groups
                    continue
                except (ValueError, TypeError, KeyError, IndexError, AttributeError, crypto.KeyError_):   # a row unread
                    db.execute("ROLLBACK TO lab_copies")   # weakened: this profile's lab copies stay, counted as left
                    if not any(p == pid for p, _ in barred):
                        left.add(f"lab results of profile {pid}")
                else:
                    out["results"] += n
                    pids |= got
                    held |= newer
                break
            db.execute("RELEASE lab_copies")
        copies = collections.defaultdict(list)   # (profile, connection, path, key) -> [(import id, entry)]
        unread_lists = collections.defaultdict(list)   # (profile, connection) -> [import id]
        for imp in imps:
            at = (imp["profile_id"], imp["connection_id"])
            if imp["id"] not in metas:
                unread_lists[at].append(imp["id"])
                continue
            lists = metas[imp["id"]][1]
            if any(isinstance(x, dict) and isinstance(x.get("key"), str) and _STAMPED.match(x["key"])
                   for items in lists.values() for x in items):
                unread_lists[at].append(imp["id"])
                left.add(f"an entry of import {imp['id']}'s lists")   # (as rekey_stamped names it: counted once)
            for path, items in lists.items():
                for x in items:
                    if isinstance(x, dict) and _copy_key(x.get("key")):
                        copies[(imp["profile_id"], imp["connection_id"], path, x["key"])].append((imp["id"], x))
        read = {}   # import id -> {(path, key): its entry's changes}, or None where they can't all be read

        def changes_of(iid):
            if iid not in read:
                try:
                    read[iid] = collections.defaultdict(list)
                    for r in db.execute("SELECT id, import_id, previous FROM sync_changes WHERE meta_import=? ORDER BY id", (iid,)).fetchall():
                        p = _dec(r["previous"])
                        read[iid][(p.get("path"), p.get("key"))].append((r["id"], r["import_id"], p))
                except Exception:   # weakened: a change that can't be read can't be carried over, so these stay apart
                    read[iid] = None
            return read[iid]
        changed = set()
        for (pid, cid, path, k), found in copies.items():
            if len(found) < 2:
                continue
            changes = {id(x): [] for _, x in found}   # id(entry) -> its changes, or None where they can't be read
            for iid in dict.fromkeys(iid for iid, _ in found):
                got, here = changes_of(iid), [x for i, x in found if i == iid]
                if got is None:
                    changes.update({id(x): None for x in here})
                    continue
                # each to the entry it was written into (sync._slot), the newest first: an entry's server is stepped back
                # to what each change found there. One that said none then wrote the first.
                servers = [_server_of(x, bases.get(cid)) for x in here]
                for c in reversed(got.get((path, k), [])):
                    whose = c[2].get("server")
                    at = 0 if len(here) == 1 or whose is None else next((j for j, s in enumerate(servers) if s == whose), None)
                    if at is None:   # whose it is can't be told: these stay apart, as where a change can't be read
                        changes.update({id(x): None for x in here})
                        break
                    changes[id(here[at])].insert(0, c)
                    servers[at] = _server_of(c[2].get("entry"), bases.get(cid))
            newest = lambda c: max((i for _, i, _ in changes[id(c[1])] or []), default=0)   # noqa: E731
            renamed = {id(x): _renamed([(i, p["entry"]) for _, i, p in changes[id(x)] or []] + [(None, x)], bases.get(cid))
                       for _, x in found}
            several = _by_server(found, lambda c: _kind(renamed[id(c[1])], c[1], bases.get(cid)),
                                 lambda c: (c[0], max(c[0], renamed[id(c[1])][2] if renamed[id(c[1])] else newest(c))),
                                 bool(unread_lists[(pid, cid)]) or None in changes.values())
            if len(several) > 1:
                apart.add((pid, k))
            pending = []
            for group in several:
                if len(group) < 2 or any(group[0][0] < i < group[-1][0] for i in unread_lists[(pid, cid)]):
                    continue
                (keep, kept), (end, last) = group[0], group[-1]
                if any(changes[id(x)] is None for _, x in group):
                    left.add(f"changes of import {keep}'s lists")
                    continue
                newer = [i for i, x in group[:-1] if _newer(newest((i, x)), end, newest(group[-1]))
                         and not sync._same(_words({"body": x}), _words({"body": last}))]
                if newer:
                    held.update(f"an entry of import {i}'s lists" for i in newer)
                    continue
                pending.append(group)
            # an import holding another entry of the key tells their changes apart only by server (sync._slot), so these
            # go only where the one kept will be the only one: once the others have left that import, else counted as left
            def alone(group):
                return all(any(y is x for _, x in group) for y in metas[group[0][0]][1][path] if isinstance(y, dict) and y.get("key") == k)
            while (group := next((g for g in pending if alone(g)), None)):
                pending.remove(group)
                (keep, kept), (end, last) = group[0], group[-1]
                copies_ = [(iid, id(x)) for iid, x in group]
                past_ = {id(x): [(i, p) for _, i, p in changes[id(x)]] for _, x in group}
                kept_as = _timeline(copies_, past_, {id(x): x for _, x in group}, lambda p: p["entry"],
                                    lambda x: {"path": path, "key": k, "entry": x})
                said = lambda entries: [{"body": x} for x in entries]   # noqa: E731
                if _lost([x for _, e in group for x in said(_states(e, past_[id(e)], lambda p: p["entry"]))],
                         said(_states(last, kept_as, lambda p: p["entry"]))):
                    held.update(f"an entry of import {i}'s lists" for i, _ in group[1:])
                    continue
                for _, x in group:
                    for c in changes[id(x)]:
                        db.execute("DELETE FROM sync_changes WHERE id=?", (c[0],))
                for iid, previous in kept_as:
                    db.execute("INSERT INTO sync_changes(import_id, meta_import, previous) VALUES(?, ?, ?)", (iid, keep, _enc(previous)))
                for iid, x in group[1:]:   # these entries alone: another of the key may be another server's
                    items = metas[iid][1][path]
                    items[:] = [y for y in items if y is not x]
                    out["entries"] += 1
                items = metas[keep][1][path]
                items[next(i for i, y in enumerate(items) if y is kept)] = last
                changed.update(i for i, _ in group)
                pids.add(pid)
            held.update(f"an entry of import {g[0][0]}'s lists" for g in pending)
        for iid in sorted(changed):
            db.execute("UPDATE imports SET meta=? WHERE id=?", (_enc(metas[iid][0]), iid))
        waiting = dbm.meta_get(db, STAMPED_KEYS)   # a mark of a record not keyed yet stays on its own key
        for r in [] if waiting else db.execute("SELECT id, profile_id, target_key, value, created_by, at FROM cost_marks").fetchall():
            try:   # a mark rekey_stamped's UPDATE OR IGNORE left on a copy's old key, as the kept one had one
                m = _STAMPED.match(crypto.dec(r["target_key"]))
                src = m and common.stable_source(m.group(1))
                there = m and (r["profile_id"], f"fhir:{m.group(2)}") not in apart and next((t for k in (f"fhir:{m.group(2)}", *([f"fhir:{src}|{m.group(2)}"] if src else []))
                                    if (t := db.execute("SELECT id, at FROM cost_marks WHERE profile_id=? AND target=?",
                                                        (r["profile_id"], oop.target_hash(k))).fetchone())), None)
            except Exception:
                continue
            if not there:
                continue
            if r["at"] > there["at"]:
                db.execute("UPDATE cost_marks SET value=?, created_by=?, at=? WHERE id=?",
                           (r["value"], r["created_by"], r["at"], there["id"]))
            db.execute("DELETE FROM cost_marks WHERE id=?", (r["id"],))
            out["marks"] += 1
            pids.add(r["profile_id"])
        for pid in pids:
            _bump(db, pid)
        if not (left or held or waiting):
            dbm.meta_set(db, COPIES, None)
        if left:
            print(f"Couldn't read or key {len(left)} record(s) while making a connected source's copies one record each; "
                  "they were left as they were (tried again at the next start-up).", flush=True)
        if held:
            print(f"Left {len(held)} record(s) of a connected source's copies apart, as making them one would have lost or "
                  "written over what one of them says (tried again at the next start-up).", flush=True)
        if any(out.values()):
            print(f"Made the copies a connected source's changed records were saved as before #1022 one record each, the "
                  f"latest kept: {out['events']} record(s), {out['results']} lab result(s) and {out['entries']} list entries "
                  f"removed, {out['marks']} Costs mark(s) moved.", flush=True)
            activity.log(db, "records.copies", detail=out, actor=activity.START_UP)
    repairs.tried(db, MERGE, left | held)
    return out


def _server_of(x, base):
    """(merge_copies) The other server a record's (an event's body, a list's entry's) "ver" names, by its stable part;
    "" where it names none, or its connection's own (base): this source's either way, as a pull has it (sync._theirs,
    #1021)."""
    from . import preview
    v = x.get(VER) if isinstance(x, dict) and isinstance(x.get(VER), dict) else {}
    server = preview._server(common.stable_source(v.get("server")))
    return "" if server == preview._server(base) else server


def _renamed(said, base):
    """(merge_copies) A copy that named no other server when brought and was named one's by a pull since (which takes a
    copy naming none for its own, sync._theirs): said [(the import that changed it, what it said before)], oldest first,
    then (None, what it says now). -> (the first pull that named one, the server, the latest import that left it naming
    none, 0 where only the one that brought it did), or None. It was one of the connection's own for as long as it named
    none, and it says that server's words since: a kind of its own (_by_server)."""
    if _server_of(said[0][1], base):
        return None
    changes = [(i, _server_of(after, base)) for (i, _), (_, after) in zip(said, said[1:])]
    first = next(((i, server) for i, server in changes if server), None)
    return first and (*first, max((i for i, server in changes if not server), default=0))


def _kind(renamed, x, base):
    """(_by_server) (the other server a copy is of, "" for none; whether it was brought as the connection's own and a
    pull named it that server since): x what it says now, renamed as _renamed says."""
    return (renamed[1], True) if renamed else (_server_of(x, base), False)


def _by_server(copies, kind_of, span, unseen=False, also=()):
    """(merge_copies) One key's copies, oldest first, parted into those that can be one record's, by what each is
    (kind_of, as _kind says). The connection's own never named another's are one source, each other server is one,
    and its own since named a server's (the person's record, saying that server's words since) are one for each such
    server. Two of these kinds, and no other, are joined only where they name one server between them and every copy of
    the earlier was its own only in imports before the first of the later was brought: its own never named, then its
    own since named, then that server's (a server that began to say a meta.source, which a pull takes for this
    source's: sync._theirs, #1021). span(copy): (the import that brought it, the latest that wrote it as the own).
    also: [(kind, span)] of what isn't merged here and counts in this. unseen: a copy may be among what couldn't be
    read, so the own join no other's."""
    spans = collections.defaultdict(list)
    for kind, at in [*((kind_of(c), span(c)) for c in copies), *also]:
        spans[kind].append(at)
    if len(spans) < 2:
        return [copies]
    if len(spans) == 2 and len({server for server, _ in spans if server}) == 1 and not unseen:
        earlier, later = sorted(spans, key=lambda kind: 0 if not kind[0] else 1 if kind[1] else 2)
        if max(latest for _, latest in spans[earlier]) < min(brought for brought, _ in spans[later]):
            return [copies]
    return [some for kind in sorted(spans) if (some := [c for c in copies if kind_of(c) == kind])]


def _words(x):
    """(merge_copies) What a copy {"body", "detail", "cost"} says, without what differs between copies saying the same:
    its "ver", a file's link and a Costs row's event."""
    from . import sync
    strip = lambda v, *out: {k: y for k, y in v.items() if k not in out} if isinstance(v, dict) else v   # noqa: E731
    return [strip(x.get("body"), VER), sync._comparable(x.get("detail")), strip(x.get("cost"), "id")]


def _states(now, changes, words):
    """(merge_copies) Every state of a record: what it says now, what its changes [(import, previous)] keep, words(previous),
    and what they keep of its other copies."""
    return [now, *(words(p) for _, p in changes), *(x for _, p in changes for x in p.get("copies") or [])]


def _lost(was, kept):
    """(merge_copies) Whether something the states was [{"body", "detail", "cost"}, any of them absent] say is in none of
    the states kept."""
    said = lambda states: {(n, json.dumps(v, sort_keys=True, default=str))   # noqa: E731
                           for x in states for n, v in enumerate(_words(x)) if v}
    return bool(said(was) - said(kept))


def _as_of(changes, now, t):
    """(merge_copies) What a copy said before import t: what the first of its changes [(import, said before it)] from t
    on found, else what it says now."""
    return next((before for i, before in changes if i >= t), now)


def _timeline(copies, past, now, words, previous):
    """(merge_copies) The changes one record merged from these copies (oldest first, each (its import, its id)) is kept
    as, for undo, the oldest first: [(import, what sync_changes keeps of it)]. Each import says what the record said
    before it, as if it had been one record all along, so imports are undone in any order: an import that brought a
    later copy, what the copy before it said then; a pull, what the latest copy brought by then said before it (its
    own change of it, where it made one). past: {id: [(import, previous)]} each copy's changes; now: {id: what it says};
    words(previous): the words in one; previous(words): the change kept for them. Of an import's other copies the words
    go inside its change ("copies", which undo ignores), so nothing removed leaves the history; in the kept copy's own
    import each is a change of its own: undone, they all go with the record. What a rename of a medication took along
    ("moved") stays with its import's change."""
    from . import medications
    said = lambda c, t: next((words(p) for i, p in past[c] if i >= t), now[c])   # noqa: E731  (_as_of)
    first = copies[0][0]
    out = [x for x in past[copies[0][1]] if x[0] <= first]
    out += [(first, previous(said(before[1], first))) for before, c in zip(copies, copies[1:]) if c[0] == first]
    along = {}   # import -> what renames of a medication took along at it, any copy's
    for _, c in copies:
        for i, p in past[c]:
            if p.get("moved"):
                along[i] = medications.merged(along.get(i), json.loads(json.dumps(p["moved"])))
    for t in sorted({c[0] for c in copies} | {i for c in copies for i, _ in past[c[1]]}):
        if t <= first:
            continue
        seen = [c for c in copies if c[0] < t][-1][1]
        brought = [c[1] for c in copies if c[0] == t]
        at = [] if brought else [p for i, p in past[seen] if i == t]
        if not at:
            at = [previous(said(seen, t))]
            if len(brought) > 1:
                at[0]["copies"] = [said(c, t) for c in brought[:-1]]
        if t in along:
            at = [{k: v for k, v in p.items() if k != "moved"} for p in at]
            at[0]["moved"] = along[t]
        out += [(t, p) for p in at]
    return out


def _without(d, at):
    """(merge_copies) A labitem's details d without its rows at these places."""
    from . import sync
    for f in sync.ROW_FIELDS:
        if isinstance(d.get(f), list):
            d[f] = [x for j, x in enumerate(d[f]) if j not in at]


def _newer(change, last, newest):
    """(merge_copies) Whether an earlier copy's newest change (the pull's import id) came after both the latest copy
    (last, its import) and that one's newest change."""
    return change > max(last, newest)


class _WordsLost(Exception):
    """(_merge_lab_copies) These groups of copies, merged, would lose a word."""

    def __init__(self, groups):
        super().__init__()
        self.groups = groups


def _lab_words(db, pid, conn):
    """(_merge_lab_copies) What the profile's lab events of these imports, their results and their changes say:
    ({(a row's record and which of its rows, or None; the row)}, {(a result, its point)}, {("row"|"point", of another
    copy an earlier merge kept)}, {(a report's key, what it says of itself: _report_words)})."""
    from . import sync
    rows, points, others, reports = set(), set(), set(), set()
    text = lambda v: json.dumps(v, sort_keys=True, default=str)   # noqa: E731

    def of(body, d):
        if isinstance(d, dict) and isinstance(d.get("rows"), list):
            rows.update((own, text(row)) for own, row in zip(sync._row_keys(d), d["rows"]))
            reports.update((body.get("key"), text(words)) for words in _report_words(body, d))
    for e in labitems_of(db, pid, conn):
        of(_labitem_body(e), e.get("detail"))
        for r in db.execute("SELECT previous FROM sync_changes WHERE event_id=?", (e["id"],)).fetchall():
            p = _dec(r["previous"])
            of(p.get("body") or _labitem_body(e), p.get("detail"))
            points.update((rid, text(point)) for rid, point in p.get("results") or [])
            for row, point in p.get("copies") or []:
                others.update([("row", text(row)), *([("point", text(point))] if point else [])])
    sids = [r[0] for ch in _chunks(sorted(conn)) for r in
            db.execute(f"SELECT id FROM series WHERE import_id IN ({','.join('?' * len(ch))})", ch)]
    points.update((rid, text(q)) for rid, _, _, _, q in series_results(db, pid, sids))
    return rows, points, others, reports


def _labitem_body(e):
    """(_merge_lab_copies) The body of a lab event as labitems_of gives it."""
    return {k: v for k, v in e.items() if k not in ("id", "imp", "detail")}


def _report_head(d):
    """(_merge_lab_copies) A labitem's details that are its report's: not those that go row by row."""
    from . import sync
    return {k: v for k, v in d.items() if k not in sync.ROW_FIELDS}


def _report_words(body, d):
    """(_merge_lab_copies) What a lab event (its body, its details d) says of its report, beside its rows, field by
    field: its line's and its details', without its "ver" and its count of flagged rows."""
    from . import sync
    return [["line", k, v] for k, v in body.items() if k not in (VER, "abn")] + \
        [["details", k, v] for k, v in sync._comparable(_report_head(d)).items()]


def _merge_lab_copies(db, imps, pids, newer, bases, stay=()):
    """(#1082) merge_copies' lab results: a result #1022's bug doubled is one result in its own series and a row in a
    labitem, each row found by its own record (its Observation's key, the details' "keys"; sync.py, #899). The rows
    of one connection's labitems that are one record (that key, and which of its rows) are one: the earliest pull's
    result and row, saying what the latest says (the kept labitem's changes rewritten as if it had held them from the
    start, as _timeline does, with the results', sync_changes), in its labitem and lab day; the later copies' results and
    rows go, from their labitems' changes too, so no undo brings one back, a labitem left with none with them (from its
    lab days too), and a series left
    with no result. What the kept labitem says of its report, and the server it names, are what the latest copy says
    (_report_words), its changes keeping the earlier ones'. A row a pull left behind its result (while copies were
    unmerged, it wrote every result and one copy's row) is paired by what the result said before, and takes the words of
    a copy's row that agrees with the result, in every state since. A lab day is titled again for what its labitems
    hold. A labitem whose rows came from other lab events (edits.ROWS_FROM, #972) is left, as are copies of which an
    earlier one's row a later pull changed (_newer), and those of stay (each the set of its results' ids), named in
    newer. Where a row, a result's point or a report's words of before would be nowhere after, or one lab event would
    hold rows of two servers' (_by_server): _WordsLost, naming the groups, for the caller to take it all back and try
    without them. -> how many results removed"""
    import copy
    from . import sync
    n = 0
    by_pid = collections.defaultdict(dict)   # profile -> {import id: connection}
    for imp in imps:
        by_pid[imp["profile_id"]][imp["id"]] = imp["connection_id"]
    for pid, conn in by_pid.items():
        every = {e["id"]: e for e in labitems_of(db, pid, conn) if isinstance(e.get("detail"), dict)}
        items = {i: e for i, e in every.items() if isinstance(e["detail"].get("rows"), list) and not e["detail"].get(edits.ROWS_FROM)}
        if not items:
            continue
        before = _lab_words(db, pid, conn)
        history = {}   # labitem -> [(the pull, what it found)] oldest first, then (None, what it says now)
        for eid, e in items.items():
            history[eid] = [(r["import_id"], _dec(r["previous"])) for r in
                            db.execute("SELECT import_id, previous FROM sync_changes WHERE event_id=? ORDER BY id", (eid,))]
            history[eid].append((None, {"body": _labitem_body(e), "detail": copy.deepcopy(e["detail"])}))

        mapped = {}   # labitem -> ([(the pull, the results it changed, its rows then, its rows after)], its rows now), mapped once

        def mapped_of(eid):
            if eid not in mapped:
                by = [sync._by_row(was.get("detail")) for _, was in history[eid]]
                mapped[eid] = [(imp, dict(was.get("results") or []), then, after)
                               for (imp, was), then, after in zip(history[eid], by, by[1:])], by[-1]
            return mapped[eid]

        def changed_by(eid, rec, rid):
            """The pulls that changed this row of the labitem, or its result."""
            return [imp for imp, results, then, after in mapped_of(eid)[0]
                    if rid in results or not sync._same(then.get(rec), after.get(rec))]
        rows = crossmatch._rows({"events": list(items.values()), "details": {str(i): e["detail"] for i, e in items.items()}})
        sids = [r[0] for ch in _chunks(sorted(conn)) for r in
                db.execute(f"SELECT id FROM series WHERE import_id IN ({','.join('?' * len(ch))})", ch)]
        groups = collections.defaultdict(list)   # (connection, row's record, which of its rows) -> [(import, result, labitem, row)]
        of, emptied = {}, set()   # result -> its series; the series a result went from
        went = set()   # the results merged away
        earlier = collections.defaultdict(list)   # result -> [(the labitem, what it said before a change)], oldest first
        for eid in items:
            for _, p in history[eid][:-1]:
                for rid, point in p.get("results") or []:
                    earlier[rid].append((eid, point))
        paired, unpaired, stale = [], [], set()   # stale: results whose row says what they did before
        for rid, sid, imp, body, q in series_results(db, pid, sids):
            at = isinstance(q, list) and q and crossmatch._row_of(rows, {**body, "imp": imp}, q)
            if at:
                paired.append((at, rid, sid, imp, q))
            elif isinstance(q, list) and q:
                unpaired.append((rid, sid, imp, body, q))
        taken = {at for at, *_ in paired}
        for rid, sid, imp, body, q in unpaired:
            if any(crossmatch._rows_of(rows, {**body, "imp": imp}, q)):
                continue   # (rows that say it, not told apart: none is behind)
            for eid, before_ in reversed(earlier[rid]):
                at = crossmatch._row_of({k: [x for x in v if x[0] == eid] for k, v in rows.items()}, {**body, "imp": imp}, before_)
                if at and at not in taken:
                    paired.append((at, rid, sid, imp, q))
                    taken.add(at)
                    stale.add(rid)
                    break
        for at, rid, sid, imp, q in sorted(paired, key=lambda x: x[1]):
            if at[0] not in items:
                continue
            own = sync._row_keys(items[at[0]]["detail"])
            rec = own[at[1]] if at[1] < len(own) else None
            if rec and _copy_key(rec[0]):
                groups[(conn[imp], *rec)].append((imp, rid, at[0], at[1], q))
                of[rid] = sid
        def state_at(eid, t):
            """What the labitem's changes say of it before import t (None: as it is)."""
            now = history[eid][-1][1]
            return now if t is None else next((p for i, p in history[eid][:-1] if i >= t), now)

        def result_at(c, t):
            """What a copy's result said before import t (None: as it says)."""
            return c[4] if t is None else next((point for i, p in history[c[2]][:-1] if i >= t
                                                for rid, point in p.get("results") or [] if rid == c[1]), c[4])

        for key, copies in groups.items():   # a row left behind its result: in every state since, as a copy's that says it
            for c in copies:
                if c[1] not in stale:
                    continue
                since = next(n for n, (_, p) in enumerate(history[c[2]]) if any(r == c[1] for r, _ in p.get("results") or []))
                for t, p in history[c[2]][since + 1:]:
                    says = result_at(c, t)[1:]
                    # a copy there by then, its own row written: what it said at that time, else at any time it said it
                    # (a later sync may no longer have reached this one), every copy's at that time first
                    for x, u in [*((x, t) for x in reversed(copies)),
                                 *((x, i) for x in reversed(copies) for i, _ in reversed(history[x[2]]))]:
                        if x[1] in stale or u is not None and x[0] >= u or not sync._same(result_at(x, u)[1:], says):
                            continue
                        d = state_at(x[2], u).get("detail") or history[x[2]][-1][1]["detail"]
                        ids = sync._row_ids(d)
                        if key[1:] not in ids:
                            continue
                        for into in (p.get("detail"), *([items[c[2]]["detail"]] if t is None else [])):
                            if isinstance(into, dict) and key[1:] in (there := sync._row_ids(into)):
                                into["rows"][there.index(key[1:])] = copy.deepcopy(d["rows"][ids.index(key[1:])])
                        break
        gone, emptied_items = collections.defaultdict(set), set()   # labitem -> its rows that go; labitems left with none
        said = lambda c: [items[c[2]]["detail"]["rows"][c[3]], c[4]]   # noqa: E731  a copy's row and result
        found = {c[1]: (max(changed_by(c[2], key[1:], c[1]), default=0), said(c)) for key, copies in groups.items() for c in copies}   # (before any merge)
        holds, placed = collections.defaultdict(set), collections.defaultdict(set)   # (connection, record) -> labitems
        for eid, e in every.items():   # those listing it...
            for rec in sync._row_keys(e["detail"]):
                if rec:
                    holds[(conn[e["imp"]], rec[0])].add(eid)
        for key, copies in groups.items():   # ...and those a result of it was found in
            placed[key[:2]] |= {c[2] for c in copies}

        named = {}   # labitem -> (_renamed)

        def renamed(eid):
            if eid not in named:
                was = history.get(eid) or [(r["import_id"], _dec(r["previous"])) for r in db.execute(
                    "SELECT import_id, previous FROM sync_changes WHERE event_id=? ORDER BY id", (eid,))] + [(None, {})]
                said = [(i, p.get("body") or every[eid]) for i, p in was[:-1]] + [(None, every[eid])]
                named[eid] = _renamed(said, bases.get(conn[every[eid]["imp"]]))
            return named[eid]

        def kind(c):
            return _kind(renamed(c[2]), every[c[2]], bases.get(conn[every[c[2]]["imp"]]))

        def span(c):
            """(_by_server) A copy's (import, result, labitem, ...), or with no result (None) its labitem's."""
            latest = found[c[1]][0] if c[1] is not None else \
                db.execute("SELECT MAX(import_id) FROM sync_changes WHERE event_id=?", (c[2],)).fetchone()[0] or 0
            if (by := renamed(c[2])):   # (as far as it was the connection's own)
                latest = by[2]
            return c[0], max(c[0], latest)
        several = []
        for key, copies in groups.items():
            unplaced = [(every[i]["imp"], None, i) for i in holds[key[:2]] - placed[key[:2]]]   # (a text's, one not told apart)
            several += [(key[1:], some) for some in _by_server(
                sorted(copies, key=lambda c: (c[0], c[1])), kind, span, also=[(kind(c), span(c)) for c in unplaced])]

        def row_at(eid, rec, t):
            """The row of the labitem as it was before import t (None: as it is)."""
            changes, now = mapped_of(eid)
            then = now if t is None else _as_of([(i, at) for i, _, at, _ in changes], now, t)
            return then[rec] if rec in then else now.get(rec)

        def point_at(eid, rid, q, t):
            """The result's point before import t."""
            return next((then[rid] for i, then, _, _ in mapped_of(eid)[0] if i >= t and rid in then), q)
        merges = collections.defaultdict(list)   # the kept labitem -> [(the row's record, its copies, those in the chain)]
        keeper, tried = {}, []   # result merged away -> the one kept; [(the row's record, its copies' results)]
        for rec, copies in several:
            if len({c[2] for c in copies}) < 2:
                continue
            if (group := frozenset(c[1] for c in copies)) in stay:
                newer.update(f"lab result {c[1]}" for c in copies[1:])
                continue
            last = copies[-1]
            over = [c[1] for c in copies[:-1] if c[2] != last[2] and _newer(found[c[1]][0], last[0], found[last[1]][0])
                    and not sync._same(found[c[1]][1], found[last[1]][1])]
            if over:
                newer.update(f"lab result {rid}" for rid in over)
                continue
            tried.append((rec, group))
            _, rid0, e0, r0, _ = copies[0]
            keeper.update((c[1], rid0) for c in copies[1:])
            chain = [copies[0]]
            for c in copies[1:]:   # the later copies' results and rows go
                imp, rid, eid, r, _ = c
                db.execute("DELETE FROM results WHERE id=?", (rid,))
                emptied.add(of[rid])
                went.add(rid)
                n += 1
                if (eid, r) != (e0, r0):   # (#1516) a copy in the kept copy's own row: its result goes, never the row
                    chain.append(c)
                    gone[eid].add(r)
            merges[e0].append((rec, copies, chain))
        def report_at(eid, t):
            """What the labitem said before import t (None: as it says): (its body, its details)."""
            now, p = history[eid][-1][1], state_at(eid, t)
            return p.get("body") or now["body"], p.get("detail") or now["detail"]

        def lived(eid):
            """(_by_server) A labitem's (the import that brought it, the latest that wrote it as its connection's own)."""
            imp, by = every[eid]["imp"], renamed(eid)
            return imp, max(imp, by[2] if by else max((i for i, _ in history[eid][:-1]), default=0))

        for e0, held in merges.items():
            merged = [(rec, chain) for rec, _, chain in held if len(chain) > 1]
            # the lab events whose rows are one here, the earliest first, and those of them that are e0's report
            of_one = sorted({e0} | {c[2] for _, chain in merged for c in chain}, key=lambda e: (every[e]["imp"], e != e0, e))
            report = [e for e in of_one if every[e].get("key") == every[e0].get("key")]
            if len(_by_server(of_one, lambda e: _kind(renamed(e), every[e], bases.get(conn[every[e]["imp"]])), lived)) > 1:
                raise _WordsLost({frozenset(c[1] for c in copies) for _, copies, _ in held})

            def said_at(t, words=None, server=None):
                """The report's words and server before import t (None: as they are), as the latest copy by then says
                them (words, server: that copy, where the import's own is meant): (body, the report's details)."""
                brought = lambda es: [e for e in es if t is None or every[e]["imp"] < t][-1]   # noqa: E731
                body, d = report_at(words if words in report else brought(report), t)
                of = server or brought(of_one)
                ver, rows_of = report_at(of, t)[0].get(VER), (report_at(e0, t)[0].get(VER) or {}).get("rows")
                if rows_of:   # (each row's own version, #2041: e0's kept where the copy has none)
                    ver = {**(ver or {}), "rows": {**rows_of, **((ver or {}).get("rows") or {})}}
                return {**{k: v for k, v in body.items() if k != VER}, **({VER: ver} if ver is not None else {})}, _report_head(d)
            now = history[e0][-1][1]["detail"]
            first = every[e0]["imp"]
            own = history[e0][:-1]
            kept = db.execute("SELECT body, cost FROM events WHERE id=?", (e0,)).fetchone()
            body, cost = _dec(kept["body"]), _dec(kept["cost"])

            def change(t, swaps, same=(), of=None):
                """What is kept of import t: the labitem as it was before it, the rows swaps [(row's record, [row, point])]
                of the merged ones as they were then. same: those t's pull wrote on a copy no longer shown, or a copy t
                brought says, the shown one saying it already ("wrote": an undo of an earlier import goes no further than
                t, sync._rows_back).
                of: the labitem whose report words and server these are, else the latest brought before t."""
                at = [p for i, p in own if i == t]
                was = lambda f, is_now: _as_of([(i, x[f]) for i, x in own if f in x], is_now, t)   # noqa: E731
                p = at[0] if at else {"cost": was("cost", cost)}
                d = copy.deepcopy(at[0]["detail"] if at else was("detail", now))
                results = {}
                for x in at:
                    for rid, point in x.get("results") or []:
                        if rid not in went:
                            results.setdefault(rid, point)
                ids = sync._row_ids(d)
                wrote = [x for q in at for x in q.get("wrote") or []]   # (an earlier merge's, kept)
                wrote += [list(x) for x in same if list(x) not in wrote]
                others = [x for q in at for x in q.get("copies") or []]
                for rec, row, rid0, point in swaps:
                    if rec in ids and row is not None:
                        d["rows"][ids.index(rec)] = copy.deepcopy(row)
                    if point is not None:
                        results[rid0] = point
                line, head = said_at(t, of, of)
                d = {**head, **{k: v for k, v in d.items() if k in sync.ROW_FIELDS}}
                return {**{k: v for k, v in p.items() if k not in ("results", "copies", "wrote")},
                        "body": sync._with_abn(line, d.get("rows") or []), "detail": d,
                        **({"wrote": wrote} if wrote else {}), **({"copies": others} if others else {}),
                        **({"results": [[k, v] for k, v in results.items()]} if results else {})}
            out = [(i, p) for i, p in own if i <= first]
            for rec, chain in merged:   # the kept copy's import's others: one each, gone with it
                rid0 = chain[0][1]
                out += [(first, change(first, [(rec, row_at(b[2], rec, first), rid0, point_at(b[2], b[1], b[4], first))], of=b[2]))
                        for b, c in zip(chain, chain[1:]) if c[0] == first]
            times = {i for i, _ in own} | {c[0] for _, chain in merged for c in chain}
            written = []   # (each merged row) the pulls that changed any copy of it, or its result
            for rec, copies, chain in held:
                if len(chain) > 1:
                    newest_of = {i for c in copies for i in changed_by(c[2], rec, c[1])}
                    written.append(newest_of)
                    times |= newest_of
            reworded = {}   # labitem -> {"line"|"details": the pulls that changed what it says of its report there}
            for e in of_one:
                states = [(p.get("body") or history[e][-1][1]["body"], p.get("detail") or history[e][-1][1]["detail"])
                          for _, p in history[e]]
                said = [collections.defaultdict(list) for _ in states]
                for into, state in zip(said, states):
                    for part, k, v in _report_words(*state):
                        into[part].append([k, v])
                reworded[e] = {part: {i for (i, _), was_, is_ in zip(history[e], said, said[1:]) if not sync._same(was_[part], is_[part])}
                               for part in ("line", "details")}
                times |= reworded[e]["line"] | reworded[e]["details"]
            for t in sorted(x for x in times if x > first):
                swaps, others, same = [], [], []
                for (rec, chain), pulls in zip(merged, written):
                    seen = [c for c in chain if c[0] < t][-1]
                    brought = [c for c in chain if c[0] == t]
                    others += [[row_at(c[2], rec, t), point_at(c[2], c[1], c[4], t)] for c in brought[:-1]]
                    swaps.append((rec, row_at(seen[2], rec, t), chain[0][1],
                                  point_at(seen[2], seen[1], seen[4], t) if brought or t in pulls else None))
                    # (written on a copy no longer shown, or brought by a later one, the one shown saying it already)
                    if brought or t in pulls and t not in changed_by(seen[2], rec, seen[1]):
                        same.append(rec)
                shown = [e for e in report if every[e]["imp"] < t][-1]
                for part in ("line", "details"):   # (the report's words, the same way)
                    if t not in reworded[shown][part] and any(t in reworded[e][part] or every[e]["imp"] == t for e in report):
                        same.append((part,))
                p = change(t, swaps, same)
                out.append((t, {**p, "copies": [*p.get("copies", []), *others]} if others else p))
            if merged:
                db.execute("DELETE FROM sync_changes WHERE event_id=?", (e0,))
                for i, p in out:
                    db.execute("INSERT INTO sync_changes(import_id, event_id, previous) VALUES(?, ?, ?)", (i, e0, _enc(p)))
            for rec, chain in merged:
                last = chain[-1]
                ids = sync._row_ids(items[e0]["detail"])
                items[e0]["detail"]["rows"][ids.index(rec)] = copy.deepcopy(row_at(last[2], rec, None))
                db.execute("UPDATE results SET body=? WHERE id=?", (_enc(last[4]), chain[0][1]))
            if merged:
                body, head = said_at(None)
                items[e0]["detail"] = {**head, **{k: v for k, v in items[e0]["detail"].items() if k in sync.ROW_FIELDS}}
            db.execute("UPDATE events SET body=?, detail=? WHERE id=?",
                       (_enc(sync._with_abn(body, items[e0]["detail"]["rows"])), _enc(items[e0]["detail"]), e0))
            pids.add(pid)
        for eid, at in gone.items():
            d = items[eid]["detail"]
            lost = {k for j, k in enumerate(sync._row_ids(d)) if j in at}
            _without(d, at)
            if d["rows"]:
                body = _dec(db.execute("SELECT body FROM events WHERE id=?", (eid,)).fetchone()["body"])
                db.execute("UPDATE events SET body=?, detail=? WHERE id=?", (_enc(sync._with_abn(body, d["rows"])), _enc(d), eid))
                # what an undo puts back there never brings the rows merged away, or their results
                for x in db.execute("SELECT id, previous FROM sync_changes WHERE event_id=?", (eid,)).fetchall():
                    p = _dec(x["previous"])
                    then = p.get("detail")
                    if isinstance(then, dict) and isinstance(then.get("rows"), list):
                        _without(then, {j for j, k in enumerate(sync._row_ids(then)) if k in lost})
                        p["body"] = sync._with_abn(p.get("body") or body, then["rows"])
                    if p.get("results"):
                        p["results"] = [r for r in p["results"] if r[0] not in went]
                    db.execute("UPDATE sync_changes SET previous=? WHERE id=?", (_enc(p), x["id"]))
                continue
            db.execute("DELETE FROM events WHERE id=?", (eid,))   # a labitem left holding nothing: from its lab days too
            emptied_items.add(eid)
        changed_items = set(merges) | set(gone)
        for r in db.execute("SELECT id, body, detail FROM events WHERE profile_id=?", (pid,)).fetchall() if changed_items else []:
            ld = detail_of(r["detail"])
            if not (ld and ld.get("type") == "labday" and isinstance(ld.get("ids"), list) and changed_items & set(ld["ids"])):
                continue
            ids = [i for i in ld["ids"] if i not in emptied_items]
            if ids:   # titled for the rows its lab events hold now
                db.execute("UPDATE events SET body=?, detail=? WHERE id=?",
                           (_enc(sync._labday_body(db, _dec(r["body"]), ids)), _enc({**ld, "ids": ids}), r["id"]))
            else:
                db.execute("DELETE FROM events WHERE id=?", (r["id"],))
        for ch in _chunks(sorted(emptied)):   # a series a result went from, left with none
            db.execute(f"""DELETE FROM series WHERE profile_id=? AND id IN ({','.join('?' * len(ch))})
                           AND NOT EXISTS(SELECT 1 FROM results WHERE series_id=series.id)""", (pid, *ch))
        if not tried:
            continue
        after = _lab_words(db, pid, conn)
        there = {"row": {row for _, row in after[0]}, "point": {point for _, point in after[1]}}
        rows_gone = [(own, row) for own, row in before[0] - after[0] if ("row", row) not in after[2]]
        points_gone = [(rid, point) for rid, point in before[1]
                       if (keeper.get(rid, rid), point) not in after[1] and ("point", point) not in after[2]]
        others_gone = [(what, v) for what, v in before[2] - after[2] if v not in there[what]]
        reports_gone = before[3] - after[3]
        if rows_gone or points_gone or others_gone or reports_gone:
            recs, rids = {own for own, _ in rows_gone}, {rid for rid, _ in points_gone}
            of_reports = {key for key, _ in reports_gone}
            bad = {group for rec, group in tried if rec in recs or group & rids}
            bad |= {frozenset(c[1] for c in copies) for held in merges.values() for _, copies, _ in held
                    if of_reports & {every[c[2]].get("key") for c in copies}}
            raise _WordsLost(bad or {group for _, group in tried})   # (not told whose: all of them)
    return n


EDGES = "lab_edges_kept"   # meta: backfill_edges has run (#812)
EDGES_REPAIR = "records.edges"   # (repairs.py's name)


def backfill_edges(db):
    """Once, at start-up (#812): a lab result imported before #780 has no edge on its point (pts[7]), so a value at the
    limit of a one-sided range that leaves it out (5 against "<5") read in range. Each such point gets the edge its lab
    event's row printed, as the importers read it now (common.range_edge, with the point's own low and high: only where
    the printed number, read by the file's decimal commas, is its one limit); a point with an edge, or whose row prints
    none, is left as it is. Said in the app's log. -> how many results were given one; None when it has run before"""
    from . import db as dbm, repairs
    if dbm.meta_get(db, EDGES):
        repairs.tried(db, EDGES_REPAIR)
        return None
    left = set()

    def opened(v, what):   # (a row that can't be read is left as it is, and counted: start-up goes on, #1044)
        try:
            return _dec(v)
        except (crypto.KeyError_, ValueError, TypeError):   # not its key or damaged; not base64, UTF-8 or JSON
            left.add(what)
            return None
    n = 0
    with dbm.transaction(db):
        for (pid,) in db.execute("SELECT DISTINCT profile_id FROM results").fetchall():
            items = [{**b, "id": r["id"], "imp": r["import_id"], "detail": opened(r["detail"], f"event {r['id']}")}
                     for r in db.execute("SELECT id, import_id, body, detail FROM events WHERE profile_id=? AND detail IS NOT NULL", (pid,))
                     if isinstance(b := opened(r["body"], f"event {r['id']}"), dict) and b.get("k") == "labitem"]
            details = {str(e["id"]): e["detail"] for e in items}
            rows = crossmatch._rows({"events": items, "details": details})
            if not rows:
                continue
            bodies = {r["id"]: (r["import_id"], _series_body(opened(r["body"], f"series {r['id']}")))
                      for r in db.execute("SELECT id, import_id, body FROM series WHERE profile_id=?", (pid,))}
            changed = 0
            for r in db.execute("SELECT id, series_id, body FROM results WHERE profile_id=?", (pid,)).fetchall():
                p, (imp, s) = opened(r["body"], f"result {r['id']}"), bodies.get(r["series_id"], (None, None))
                if not (isinstance(p, list) and len(p) > 3 and isinstance(s, dict)) or (len(p) > 7 and p[7]):
                    continue
                lo, hi = crossmatch._num(p[2]), crossmatch._num(p[3])
                at = (lo is None) != (hi is None) and crossmatch._row_of(rows, {**s, "imp": imp}, p)
                row = details[str(at[0])]["rows"][at[1]] if at else None
                # read by its file's decimal commas, which aren't kept: those its limit was read by ("<1,250" is a
                # high of 1250 in a comma-delimited spreadsheet, 1.25 in a semicolon-delimited one); not known, first
                text = row[3] if isinstance(row, list) and len(row) > 3 and isinstance(row[3], str) else ""
                edge = next((e for dc in (None, False, True) if text and (e := common.range_edge(text, lo, hi, dc))), "")
                if edge:
                    q = p + [None] * (8 - len(p))
                    q[7] = edge
                    db.execute("UPDATE results SET body=? WHERE id=?", (_enc(q), r["id"]))
                    changed += 1
            if changed:
                _bump(db, pid)
                n += changed
        dbm.meta_set(db, EDGES, "1")
    repairs.tried(db, EDGES_REPAIR, left)
    if n:
        print(f"Kept the edge of {n} lab result(s)' one-sided ranges from their printed range, as imports have since #780: "
              "a value at a limit that leaves it out (5 against \"<5\") is now flagged.", flush=True)
    return n


def known_event_keys(db, pid, hashes):
    """Which of these key hashes the profile's events already have."""
    return _known(db, "events", pid, hashes)


def known_series(db, pid, hashes):
    """{key hash: [series id]} for the profile's series with these key hashes."""
    out = {}
    for h in _chunks(sorted(set(hashes))):
        q = f"SELECT id, key_hash FROM series WHERE profile_id=? AND key_hash IN ({','.join('?' * len(h))})"
        for r in db.execute(q, (pid, *h)):
            out.setdefault(r["key_hash"], []).append(r["id"])
    return out


def _known(db, table, pid, hashes):
    found = set()
    for h in _chunks(sorted(set(hashes))):
        q = f"SELECT DISTINCT key_hash FROM {table} WHERE profile_id=? AND key_hash IN ({','.join('?' * len(h))})"
        found.update(r[0] for r in db.execute(q, (pid, *h)))
    return found


def _chunks(items, n=500):
    for i in range(0, len(items), n):
        yield items[i:i + n]


def series_points(db, pid, series_ids):
    """The results (pts) of these series, and their text results (txt), as stored."""
    pts, txt = [], []
    for ids in _chunks(sorted(set(series_ids))):
        marks = ",".join("?" * len(ids))
        pts += [p for r in db.execute(f"SELECT body FROM results WHERE profile_id=? AND series_id IN ({marks})", (pid, *ids))
                if (p := point_of(r["body"])) is not None]
        for r in db.execute(f"SELECT body FROM series WHERE profile_id=? AND id IN ({marks})", (pid, *ids)):
            txt += (_series_body(_dec(r["body"])) or {}).get("txt") or []
    return pts, txt


def series_results(db, pid, series_ids):
    """The results of these series with where each is: [(result id, series id, import id, the series' body, point)],
    for a result its source sends again to be updated in place (preview.py, #869)."""
    out = []
    for ids in _chunks(sorted(set(series_ids))):
        marks = ",".join("?" * len(ids))
        bodies = {r["id"]: _series_body(_dec(r["body"])) or {} for r in db.execute(f"SELECT id, body FROM series WHERE profile_id=? AND id IN ({marks})", (pid, *ids))}
        out += [(r["id"], r["series_id"], r["import_id"], bodies.get(r["series_id"]) or {}, p)
                for r in db.execute(f"SELECT id, series_id, import_id, body FROM results WHERE profile_id=? AND series_id IN ({marks})", (pid, *ids))
                if (p := point_of(r["body"])) is not None]
    return out


def series_texts(db, pid, series_ids):
    """The text results of these series, by the import that has them: [(series id, import id, its txt)]."""
    out = []
    for ids in _chunks(sorted(set(series_ids))):
        out += [(r["id"], r["import_id"], (_series_body(_dec(r["body"])) or {}).get("txt") or []) for r in
                db.execute(f"SELECT id, import_id, body FROM series WHERE profile_id=? AND id IN ({','.join('?' * len(ids))})", (pid, *ids))]
    return out


def events_with_keys(db, pid, keys):
    """The profile's events with these source keys, as the page's records have them (with "imp" and their details
    as "detail"), for the rows of a result its source sends again (preview.py, #869)."""
    hashes = key_hashes(db, keys)
    out = []
    for h in _chunks(sorted(set(hashes.values()))):
        q = f"SELECT id, import_id, body, detail FROM events WHERE profile_id=? AND key_hash IN ({','.join('?' * len(h))}) ORDER BY id"
        out += [{**(_dec(r["body"]) or {}), "id": r["id"], "imp": r["import_id"], "detail": _dec(r["detail"])} for r in db.execute(q, (pid, *h))]
    return out


def labitems_of(db, pid, import_ids):
    """The labitems these imports brought, as events_with_keys gives them: where a result of theirs has its row, for an
    Observation found by its id under another labitem key than its upload's (preview.py, #879)."""
    out = []
    for ch in _chunks(sorted(set(import_ids))):
        q = f"SELECT id, import_id, body, detail FROM events WHERE profile_id=? AND import_id IN ({','.join('?' * len(ch))}) ORDER BY id"
        for r in db.execute(q, (pid, *ch)):
            b = _dec(r["body"]) or {}
            if b.get("k") == "labitem":
                out.append({**b, "id": r["id"], "imp": r["import_id"], "detail": _dec(r["detail"])})
    return out


EXPORT_FORMAT = "sanguity"   # an export (or data.json) uploaded on the import page (importers/sanguity.py)


def keyless(db, pid, fmt):
    """Events and series without a source key that imports of format fmt brought: ([event body], [series body
    with its pts]). For the duplicate check's fallback (same importer, date, kind and content); importers give keys
    nowadays, so these are few. (#1190) For an export uploaded (fmt "sanguity"), those of every import: an export holds
    the records of every source of the profile it came from (the setup build's, "sanguity-data", have no keys)."""
    every = fmt == EXPORT_FORMAT
    events = [_dec(r["body"]) for r in db.execute("""SELECT e.body FROM events e JOIN imports i ON i.id = e.import_id
                                                     WHERE e.profile_id=? AND (? OR i.format=?) AND e.key_hash=''""", (pid, every, fmt))]
    series = []
    for r in db.execute("""SELECT s.id, s.body FROM series s JOIN imports i ON i.id = s.import_id
                           WHERE s.profile_id=? AND (? OR i.format=?) AND s.key_hash=''""", (pid, every, fmt)):
        b = _series_body(_dec(r["body"]))
        if b is None:
            continue
        pts = [_dec(p["body"]) for p in db.execute("SELECT body FROM results WHERE series_id=?", (r["id"],))]
        series.append({**b, "pts": pts})
    return events, series


def series_of_format(db, pid, fmt):
    """(#1337) The series imports of format fmt brought, keyed or not: [(series id, its body)]. For the duplicate check
    of a series keyed by a LOINC code lab-aliases.json has given its name since it was saved (keyed by its name then)."""
    out = []
    for r in db.execute("""SELECT s.id, s.body FROM series s JOIN imports i ON i.id = s.import_id
                           WHERE s.profile_id=? AND (? OR i.format=?)""", (pid, fmt == EXPORT_FORMAT, fmt)):
        b = _series_body(_dec(r["body"]))
        if b is not None:
            out.append((r["id"], b))
    return out


def metas(db, pid):
    """The profile-wide part (imports.meta) of each of its imports, merged as assemble() does."""
    out = {}
    for r in db.execute("SELECT meta FROM imports WHERE profile_id=? ORDER BY id", (pid,)):
        meta = meta_of(r["meta"])
        meta.pop("costs", None)
        _merge(out, meta)
    return out


def imports(db, pid, origin=None):
    """The ids of a profile's imports, oldest first; only those of one origin when given."""
    q = "SELECT id FROM imports WHERE profile_id=?" + (" AND origin=?" if origin else "") + " ORDER BY id"
    return [r[0] for r in db.execute(q, (pid, origin) if origin else (pid,))]


def drop(db, pid, import_ids):
    """Remove imports with everything they brought in: events, series, results and documents (by cascade)."""
    if import_ids:
        db.executemany("DELETE FROM imports WHERE id=? AND profile_id=?", [(i, pid) for i in import_ids])
        _bump(db, pid)


VER = "ver"   # (#955) which version of its record an event or a list's entry is (its server, its lastUpdated, the date
             # of the upload it came in): kept for the import's preview, never served (an export keeps it: raw)


def _unversioned(meta):
    """An import's meta without its lists' entries' VER (the problem list's, upcoming visits'...), one level down as
    preview._meta_lists reads them."""
    def strip(v):
        return [{k: y for k, y in x.items() if k != VER} if isinstance(x, dict) else x for x in v] if isinstance(v, list) else v
    return {k: ({k2: strip(v2) for k2, v2 in v.items()} if isinstance(v, dict) else strip(v)) for k, v in meta.items()}


def _merge(into, meta):
    for k, v in meta.items():
        have = into.get(k)
        if isinstance(have, list) and isinstance(v, list):
            into[k] = have + v
        elif isinstance(have, dict) and isinstance(v, dict):
            into[k] = _merge(dict(have), v)
        else:
            into[k] = v
    return into


@contextmanager
def _snapshot(db):
    """Read everything from one state of the database, so an import committed meanwhile isn't half seen."""
    if db.in_transaction:
        yield
        return
    db.execute("BEGIN")
    try:
        yield
    finally:
        db.execute("COMMIT")


def assemble(db, pid, raw=False, left=None, marks=True):
    """The profile's records in the shape the page reads, or None when nothing was ever imported into it and it has no
    medication, follow-up or records request of its own (#1091, #1138, #1133: with one, records of no events, those listed as ever). raw: as they
    were imported, for Export everything (#589): not tidied, no correction or same-result link applied (the export
    carries those apart, to be applied again once loaded), and nothing worked out from them (medications,
    out-of-pocket, units); the journal, doses and reminders listed as ever. left: a list each value that couldn't be read,
    and isn't there, is added to (kinds.read). marks: False without those and the supply settings."""
    with _snapshot(db):
        data = _assemble(db, pid, raw, left, marks=marks)
    from . import doccat
    if data is not None:
        data.pop(LAB_IDS, None)
    doccat.settle_links(data)   # (documents 3b) each document's links: the listing's (_entry), never served
    return data


def source_label(origin, fmt):
    """What the page calls an import's source: the importer's label, or how the records got there."""
    from . import history
    return history.label(fmt, origin)


def _source(r):
    name = crypto.dec(r["name"]) if r["name"] else None
    return {"label": source_label(r["origin"], r["format"]), "origin": r["origin"], "format": r["format"],
            "at": r["at"], "synced": r["synced"], **({"name": name} if name else {})}


NAME_MAX = 80


def rename_import(db, pid, iid, name):
    """Give import iid of profile pid its own name (#38), or take it away (name empty or None: the importer's label
    again). Call inside a transaction. Returns (the import's label, the name kept or None); None when there's no
    such import. Raises ValueError for a name that's too long."""
    r = db.execute("SELECT origin, format FROM imports WHERE id=? AND profile_id=?", (iid, pid)).fetchone()
    if r is None:
        return None
    name = " ".join((name or "").split()) or None
    if name and len(name) > NAME_MAX:
        raise ValueError(f"A source's name can be at most {NAME_MAX} characters.")
    label = source_label(r["origin"], r["format"])
    if name == label:
        name = None
    db.execute("UPDATE imports SET name=? WHERE id=?", (crypto.enc(name) if name else None, iid))
    _bump(db, pid)
    return label, name


def _panel_key(p):
    return " ".join(p.split()).lower()


def _panels(labs):
    """(#994) Each lab series whose import gave it no panel is put in one: the panel another import gave a series of the
    same name, else the one lab-aliases.json's "panels" names for it (importers.common.lab_panel), so a lab typed in or
    from a spreadsheet is grouped as the pages group it (labGroups) with the rest of its panel, not under Other.
    (#1695) And every series of one name is put in one panel, whichever import came first (the pages group a name by
    its first series'): of the panels its imports gave it that hold another test too, the one most of its results
    came in; else the one most came in. ALT ordered on its own three times (its "panel" its own name, alone: Other)
    and once in a metabolic panel is under the metabolic panel. A panel two reports spell two ways (letter case,
    spacing) is one, by the spelling most of its results came with, so the pages don't list it twice. A watch's
    metric and a visit's Vitals keep theirs. The records as stored keep what each import gave."""
    lab = lambda s: isinstance(s, dict) and not s.get("watch") and s.get("panel") != "Vitals"   # noqa: E731
    size = lambda s: sum(len(s[k]) for k in ("pts", "txt") if isinstance(s.get(k), list))       # noqa: E731
    votes, spelled = collections.defaultdict(collections.Counter), collections.defaultdict(collections.Counter)
    for s in labs:
        p = s.get("panel") if lab(s) else None
        if isinstance(p, str) and p.strip():
            votes[s.get("name")][_panel_key(p)] += size(s)
            spelled[_panel_key(p)][p] += size(s)
    held = collections.Counter(k for v in votes.values() for k in v)   # how many tests' series each panel holds
    chosen = {}
    for name, v in votes.items():
        pool = [kv for kv in v.items() if held[kv[0]] > 1] or list(v.items())
        k = max(pool, key=lambda kv: kv[1])[0]   # (a tie: the first import's)
        chosen[name] = spelled[k].most_common(1)[0][0]
    for s in labs:
        if lab(s) and (isinstance(s.get("panel"), str) or not s.get("panel")):
            s["panel"] = chosen.get(s.get("name")) or common.lab_panel(s.get("name"))


def _assemble(db, pid, raw=False, left=None, lines=None, marks=True):
    imps = db.execute("SELECT id, at, origin, format, synced, meta, name FROM imports WHERE profile_id=? ORDER BY id", (pid,)).fetchall()
    if not imps and (raw or not (any(r["own"] for r in medications.listing(db, pid))
                                 or any(r["own"] for r in family.listing(db, pid)) or followups.any_(db, pid)
                                 or rec_requests.any_(db, pid) or costplan.any_(db, pid) or appeals.any_(db, pid))):
        return None   # (#1091, #1134, #1138, #1133, #1236) nothing imported, but medications, family history, follow-ups,
                      # records requests or Costs' bills and plan years of its own, or appeals of claims (#1673): records
                      # of those alone (as imported: none)
    left = [] if left is None else left
    out, costs, pay_imps = {}, [], []   # costs: (import, place in its list, row)
    for r in imps:
        meta = meta_of(r["meta"], left)
        costs += [(r["id"], seq, c) for seq, c in meta.pop("costs", [])]
        for k in SERVED:
            meta.pop(k, None)
        pays = (meta.get("outOfPocket") or {}).get("payments") if isinstance(meta.get("outOfPocket"), dict) else None
        pay_imps += [r["id"]] * (len(pays) if isinstance(pays, list) else 0)   # which import each payment came from (#55)
        _merge(out, meta if raw else _unversioned(meta))
    out["imports"] = {str(r["id"]): _source(r) for r in imps}
    events, details = [], {}
    for r in db.execute("SELECT id, import_id, body, detail, cost, cost_seq FROM events WHERE profile_id=? ORDER BY id", (pid,)):
        body = body_of(r["body"], left)
        events.append({"id": r["id"], **{k: v for k, v in body.items() if raw or k != VER}, "imp": r["import_id"],
                       **({} if raw else {edits.IDENT: edits.keys_of(body)})})   # (#1190) found by these, whatever changes it
        if (detail := detail_of(r["detail"], left)) is not None:
            details[str(r["id"])] = detail
        if not raw:
            kinds.shown(events[-1], detail)
        if (cost := cost_of(r["cost"], left)) is not None:
            if not cost.get("d"):
                cost = {**cost, "d": body.get("t", "")[:10]}   # (its event's day)
            costs.append((r["import_id"], r["cost_seq"], cost))
    costs.sort(key=lambda c: c[:2])   # as each import listed them
    costs = [c for _, _, c in costs]
    if len(imps) > 1:   # one import keeps its own order; several are interleaved by time
        events.sort(key=lambda e: str(e.get("t") or ""))
        costs.sort(key=lambda c: str(c.get("d") or "") if isinstance(c, dict) else "")
    pts = {}
    for r in db.execute("SELECT series_id, body FROM results WHERE profile_id=? ORDER BY id", (pid,)):
        if (p := point_of(r["body"], left)) is not None:
            pts.setdefault(r["series_id"], []).append(p)
    def series_of(body):
        b = _series_body(_dec(body), left)
        if b is None and not raw:   # (a series that isn't one, beside the values kinds.read left out: the visit summary says so)
            left.append(("series",))
        return b
    saved = [(r["id"], r["import_id"], b.get(labmap.SRC_FMT) or r["format"], b)
             for r in db.execute("""SELECT s.id, s.import_id, s.body, i.format FROM series s LEFT JOIN imports i ON i.id = s.import_id
                                    WHERE s.profile_id=? ORDER BY s.id""", (pid,))
             if (b := series_of(r["body"])) is not None]
    # (#1097) a series re-filed under another test, charted there; (#1695) one saved under a spelling lab-aliases.json
    # learned since ("ALT (SGPT)"), charted as its lab where that's charted under another name too (labmap.listed)
    refiled = {} if raw else labmap.refiled_as(db, pid)
    joined = {} if raw else labmap.listed(db, pid, refiled, saved)
    shown = {**refiled, **joined}   # (labmap.charted's)
    labs = [{**{k: v for k, v in b.items() if raw or k != labmap.SRC_FMT}, "imp": iid, "pts": pts.get(sid, []),
             **({} if raw else {units.IDENTS: [[labmap._reported(b), units._loinc(b) or "", str(b.get("unit") or ""), str(fmt or "")]]}),
             **({"name": shown[sid], units.SAVED_AS: b["name"]} if sid in shown else {}),
             **({labmap.JOINED_FROM: str(refiled.get(sid, b["name"]))} if sid in joined else {})}   # (for a share link made before, #1695)
            for sid, iid, fmt, b in saved]
    if raw:   # #589: the rows as stored, for an export to load again exactly
        oop.stamp(out, pay_imps)   # (#1190) each payment with the import it came from, so an export's are still compared
        out = {**out, "events": events, "details": details, "labs": labs, "costs": costs}
    else:
        _panels(labs)   # (#994) a series whose report gave no panel: its name's from another report, else lab-aliases.json's
        encounters.tidy(events, details)   # chart activity, plain visit titles, reminders (#236); corrections have the last word
        out = edits.apply(db, pid, {**out, "events": events, "details": details, "labs": labs, "costs": costs})
        hidden = out.pop(edits.UNLISTED, None)   # (#950) the lab events hidden by hand
        for e in out.get("events") or []:
            e.pop("orig", None)            # what tidy() changed, kept only for the corrections to find their events
        out = crossmatch.apply(db, pid, out)
        crossmatch.copies(out, crossmatch.not_same(db, pid))   # one result twice, not linked: each copy with the one
                                                               # result's range and flag (#825), never two said not the same (#833)
        crossmatch.unlisted(out, hidden)   # their results, on no lab day (#950)
        crossmatch.word_flags(out, hidden)   # (#1236) the results in words their own reports flag
        for s in out.get("labs") or []:
            s.pop(units.SAVED_AS, None)
        out[LAB_IDS] = [s.pop(units.IDENTS, None) if isinstance(s, dict) else None for s in out.get("labs") or []]
        _name_units(db, pid, out)   # (#1648) a test's results in a unit it can't convert to its chart's, named for it
        _row_series(out)   # each result row's series, for the drawer to read its flag from (#782)
        out = oop.annotate(db, pid, out, pay_imps)   # out-of-pocket: sources, HSA/FSA, matched to claims, counted once (#55)
        _no_huge_money(out)   # (release 0.3.0) the page adds the rows up itself: 1e308 twice was "$∞"
        from . import doccat
        doccat.annotate(db, pid, out)   # (#1401) each document's catalogue and the key ones' keyDoc (#1135), found by
                                        # their keys before IDENT goes; after oop: a bill's file is Kind "bill"
        if isinstance(out.get("problems"), list):   # (#2140) which allergy records say only that none is known, for the Overview's count
            out["problems"] = problems.marked(out["problems"])
        appeals.annotate(db, pid, out)   # (#1673) each appeal's claim found by its key, before IDENT goes
        for e in out.get("events") or []:
            e.pop(edits.IDENT, None)       # (#1190) the keys as imported, kept only for what finds events by key
    if marks and (entries := journal.listing(db, pid)):   # only when there are some, like edits
        out["journal"] = entries
    if raw:   # (#1091) the profile's own medications and changes to the records', as kept
        if (mine := medications.listing(db, pid)):
            out["medEntries"] = mine
        if (typed := costplan.plans(db, pid)):   # (#1127) the plan years typed in on Costs
            out["costPlans"] = typed
        if (kept := costplan.bills(db, pid)):   # (#1128) and the bills
            out["costBills"] = kept
        if (apl := appeals.for_export(db, pid)):   # (#1673) the appeals of claims, as kept
            out["appeals"] = apl
        if (fam := family.listing(db, pid)):   # (#1134)
            out["familyEntries"] = fam
    else:   # #50: each medication's spans and fills, only when there are some; with the profile's own and changes (#1091)
        meds, hidden = medications.assembled(db, pid, out)
        if meds:
            out["medications"] = meds
        if hidden:
            out["hiddenMeds"] = hidden
        fam, hidden = family.assembled(db, pid, out)   # (#1134) the records' family history and the profile's own
        out.pop("familyHistory", None)
        if fam:
            out["familyHistory"] = fam
        if hidden:
            out["hiddenFamily"] = hidden
    from . import med_reminders
    if marks and (rem := med_reminders.listing(db, pid) if lines is None else lines):   # #162: reminders for the calendar feed, only when there are some
        out["reminders"] = rem
    from . import med_log
    if marks and (doses := med_log.listing(db, pid)):   # #235: the medication log, only when there's something in it
        out["doses"] = doses
    from . import med_supply
    if marks and (sup := med_supply.listing(db, pid)):   # (refill 3, #1667) each medication's supply settings, only when there are some
        out["supply"] = sup
    if (fus := followups.listing(db, pid)):   # #1138: follow-ups from a visit, only when there are some
        out["followups"] = fus
    if (reqs := rec_requests.listing(db, pid, raw)):   # #1133: records requests, only when there are some
        out["requests"] = reqs
    if raw:
        return out
    out["labNames"] = _lab_names(out)   # (#1332) Sanguity's names for its labs, which the page shows unless renamed
    return units.annotate(out)   # which series can be shown in other units, exactly (#41)


# (#1334) the names the page charts a watch's or a phone app's daily metrics by (store.js storeWatch, from the watch
# summary's names, which the records don't hold): never a lab's Sanguity name either, so a lab "HEART RATE" stays as it
# is beside a watch's "Heart rate". The summary's names are watch/receiver.py's (the Apple Health importer's META and
# VITALS_META, glucose.META, and the few below only the receiver has) and three the page gives its own charts.
WATCH_ONLY = ("HRV (RMSSD)", "Skin temperature change", "Bone mass", "Body water", "Basal metabolic rate")   # receiver.py's
WATCH_PAGE = ("Heart rate", "Sleep", "Body weight")   # store.js storeWatch's own


@functools.lru_cache(maxsize=None)
def watch_charts():
    """The names a watch's metrics can be charted by on the page (see WATCH_ONLY), as a frozenset."""
    from . import glucose
    from .importers import apple_health
    return frozenset([*(m[0] for d in (apple_health.META, apple_health.VITALS_META, glucose.META) for m in d.values()),
                      *WATCH_ONLY, *WATCH_PAGE])


def _lab_names(data, also=()):
    """(#1332) Sanguity's names for the profile's labs (common.lab_names): {name: the name shown}, for its lab series
    as charted (a watch's metrics and a visit's Vitals aren't labs) and the names the drawer's result rows were reported
    under (the rows of any event whose details are a result, as drawer.js resultTable lists them: a lab result's, or a
    study's or procedure's with results in it, Epic MyChart's; but those of a Vitals or watch series; a row's name is no
    test of its own, so it never takes a series' name away). A pure function of the records, so the cached body is
    right for everyone who reads it; a user's own names (labNicknames) are applied over it wherever a name is shown.
    (#1334) A name the list doesn't know has the tidy rules' name here (common.tidy_lab_name), never a watch's or a
    Vitals series'; and their names, with those the page charts a watch's metrics by (watch_charts), are reserved: no
    lab's Sanguity name reads as one ("TEMPERATURE" stays as it is beside a visit's "Temperature").
    also: more names read as a row's are, for a page that names labs the profile has no results for (presets.offer: a
    condition's labs, by lab-aliases.json's names), so none takes a series' name away or reads as one."""
    labs = [s for s in data.get("labs") or [] if isinstance(s, dict) and isinstance(s.get("name"), str)]
    other = {s["name"] for s in labs if s.get("watch") or s.get("panel") == "Vitals"}
    names = [s["name"] for s in labs if s["name"] not in other]
    details, rows = data.get("details") or {}, []
    for e in data.get("events") or []:
        d = details.get(str(e.get("id"))) if isinstance(e, dict) else None
        if not isinstance(d, dict) or d.get("type") != "result" or not isinstance(d.get("rows"), list):
            continue
        # (a row's series name as _row_series gives it, text or None; anything else an uploaded data.json put there is
        # none, never hashed against other)
        at = [x if isinstance(x, str) else None for x in d["series"]] if isinstance(d.get("series"), list) else []
        for r, row in enumerate(d["rows"]):
            if isinstance(row, list) and row and isinstance(row[0], str) and row[0] not in other and (r >= len(at) or at[r] not in other):
                rows.append(row[0])
    return common.lab_names(names, [*rows, *also], other | watch_charts())


MONEY_KEYS = ("billed", "paid", "owe", "ded", "amount")


def _no_huge_money(data):
    """The claims' and payments' rows as served with each amount past common.MAX_MONEY (1e308 kept by an import before
    such were refused) as none, as oop and costplan read it: the page sums them (Costs, the Overview), and their sums
    were Infinity ("$∞", bars of NaN width). Their copies in a claim's details too. The rows as stored are unchanged
    (an export keeps them)."""
    def clean(row):
        if isinstance(row, dict):
            for k in MONEY_KEYS:
                v = row.get(k)
                if isinstance(v, (int, float)) and not isinstance(v, bool) and (not common.finite(v) or common.too_much_money(v)):
                    row[k] = None
    for c in data.get("costs") or []:
        clean(c)
    oop_ = data.get("outOfPocket")
    for p in (oop_.get("payments") or [] if isinstance(oop_, dict) and isinstance(oop_.get("payments"), list) else []):
        clean(p)
    for d in (data.get("details") or {}).values():
        if isinstance(d, dict) and d.get("type") == "claim":
            clean(d)
            for ln in d.get("lines") or [] if isinstance(d.get("lines"), list) else []:
                clean(ln)


def _name_units(db, pid, data):
    """(needs-a-look 4, #1648) units.name_apart, with the profile's unit choices (unitchoices.py), read only when a series
    needs one: after crossmatch (its pairs and keys are by the test's name: units.test_of) and before the drawer's rows
    are named (_row_series), so every reader has the name."""
    kept = []

    def choice_of(test, code, unit):
        if not kept:
            kept.append(unitchoices.chosen(db, pid))
        return kept[0].get(unitchoices.lookup(test, code, unit))
    units.name_apart(data, choice_of)


def _row_series(data):
    """Each result row the drawer lists named with the lab series its result is in (#782): a result's details get
    "series", one series name (or None) for each of its rows, by the match the same results use (crossmatch._row_of:
    the same import and day, the same value, the row's name or its canonical one, else the one row in the series'
    unit). The page reads a row's flag from that result, as Labs shows it, whatever the report called the test: a
    report's "Glucose" is the series "Glucose, Blood". A row two series' results both match is no series'."""
    drawer = crossmatch._rows(data)
    if not drawer:
        return
    found = {}   # (event id, row index) -> series name, or None where two series claim it
    for s in data.get("labs") or []:
        if not isinstance(s, dict) or s.get("watch"):
            continue
        for p in s.get("pts") or []:
            if isinstance(p, list) and p and (at := crossmatch._row_of(drawer, s, p)):
                found[at] = s.get("name") if found.get(at, s.get("name")) == s.get("name") else None
    details, by = data.get("details") or {}, collections.defaultdict(dict)
    for (eid, r), name in found.items():
        by[eid][r] = name
    for eid, names in by.items():
        d = details.get(str(eid))
        if isinstance(d, dict) and isinstance(d.get("rows"), list):
            details[str(eid)] = {**d, "series": [names.get(r) for r in range(len(d["rows"]))]}
    # (#972) a lab event others were merged into: each of those named with the series its rows' results are in, so its
    # lab day's badge counts them (util-app.js labDraws, crossmatch._draws), not their own import's other lab day of that day
    for e in data.get("events") or []:
        if isinstance(e, dict) and e.get(edits.FOLDED) and e.get("k") == "labitem":
            at, names = edits.rows_from(e, details.get(str(e["id"]))), collections.defaultdict(set)
            for r, (imp, t) in enumerate(at):
                if by[e["id"]].get(r):
                    names[(imp, t)].add(by[e["id"]][r])
            e[edits.FOLDED] = [[imp, t, sorted(names[(imp, t)])] for imp, t, *_ in edits.folded(e)]
    # (#2041) and of two lab days with lab events of one import and day (an export's, one of them corrected, so not made
    # one as it was loaded: one_import.py), each lab event the same way: its results are the lab day's that lists it
    at, own = {str(e["id"]): e for e in data.get("events") or [] if isinstance(e, dict) and e.get("k") == "labitem"}, collections.defaultdict(dict)
    for e in data.get("events") or []:
        if isinstance(e, dict) and e.get("k") == "lab":
            ids = d.get("ids") if isinstance(d := details.get(str(e["id"])), dict) else None   # (a stored file's may be another kind)
            for x in (at[str(i)] for i in ids if str(i) in at) if isinstance(ids, list) else ():
                own[(x.get("imp"), str(x.get("t") or "")[:10])].setdefault(e["id"], []).append(x)
    for e in (x for of in own.values() if len(of) > 1 for xs in of.values() for x in xs):
        came = edits.rows_from(e, details.get(str(e["id"])))
        names = {n for r, n in by[e["id"]].items() if n and r < len(came) and came[r] == (e.get("imp"), e.get("t"))}
        if names:
            e[edits.FOLDED] = [*edits.folded(e), [e.get("imp"), e.get("t"), sorted(names)]]


# the page asks for a profile's records on every load; putting them together decrypts every row, so the result
# is kept for a few profiles until their records change (profiles.records_rev): whole, as the server's own readers
# parse it, as the records page reads it (page(): without most of each record's details, #217), and each record's
# details on their own (details())
_cache, _cache_lock, CACHED_PROFILES = {}, threading.Lock(), 4

# ---- a record's details when it's opened (#217)
# The records page reads a record's details (a result's rows, a claim's lines, a message, a letter) when it's opened,
# GET .../details?ids=, not with every record: with ten years of records they were 40% of its data, mostly for records
# nobody opens. What the page reads of details without opening anything stays in its data: a lab day's list of
# results (how many, search, the drawer's list) whole, and of an immunization what the Overview lists. One cut short
# says so ("partial": true), so the page loads the rest when it's opened. The server's own readers (the visit summary,
# share links, the exports, medications) read served() or assemble(), with every record's details.
LISTED = {"labday": None, "immunization": ("dose", "where", "performer")}   # type: the fields kept (None: all)
DETAILS_MAX = 500   # ids in one request: a lab day lists a few dozen at most


def _listed(d):
    """What the page's data keeps of one record's details, or None."""
    if not isinstance(d, dict) or not isinstance(d.get("type"), str) or d["type"] not in LISTED:   # (whatever was stored)
        return None
    keep = LISTED[d["type"]]
    return d if keep is None else {"type": d["type"], **{k: d[k] for k in keep if k in d}, "partial": True}


def _dumps(obj):
    return crypto.utf8(json.dumps(obj, separators=(",", ":"), ensure_ascii=False))   # (#1892)


def _all(data):
    """_dumps(), of all of a profile's records."""
    return crypto.utf8(steady.dumps(data, separators=(",", ":"), ensure_ascii=False))


_held = {}   # {id(connection): {profile id: its entry}} while once() lasts


@contextmanager
def once(db):
    """Inside, a profile's records are put together once for this connection however often they're asked for, though they're
    those of its open transaction, which _entry doesn't keep (phone_try.py)."""
    _held[id(db)] = {}
    try:
        yield
    finally:
        del _held[id(db)]


_making, MAKING_WAIT = {}, 30   # {what: (the thread that makes it, set once it has)}; seconds


@contextmanager
def _one_makes(what):
    """(phone mode) Inside, one thread makes what is to be kept; any other that wants the same waits for it first, and then
    looks whether it's there. As the app opens, its screens and its reminders ask for the same records at once: each putting
    them together took three times as long as one. A wait has an end, and who waited in vain makes it too, as ever."""
    me = threading.get_ident()
    with _cache_lock:
        other = _making.get(what)
        if other is None:
            mine = _making[what] = (me, threading.Event())
    if other and other[0] != me:
        other[1].wait(MAKING_WAIT)
    try:
        yield
    finally:
        if other is None:
            with _cache_lock:
                del _making[what]
            mine[1].set()


def _entry(db, pid):
    """What's kept for the profile (_put_together()), or None when there's no such profile."""
    from . import db as dbm
    if not config.PHONE or id(db) in _held or pid in (dbm._bumped.get(id(db)) or ()):   # (the last two: this connection's alone)
        return _put_together(db, pid)
    r = db.execute("SELECT records_rev, created FROM profiles WHERE id=?", (pid,)).fetchone()   # (nothing is held open while it waits)
    if not r:
        return None
    key = (r["records_rev"], r["created"])
    with _cache_lock:
        hit = _cache.get(pid)
    if hit and hit["key"] == key:
        return _put_together(db, pid)   # (most recently used)
    with _one_makes(("records", pid, key)):
        return _put_together(db, pid)


def _put_together(db, pid):
    """What's kept for the profile: {key, rev, body, page, details: {event id: its details as JSON}}, or None when
    there's no such profile; body and page are None when nothing was ever imported into it."""
    with _snapshot(db):
        r = db.execute("SELECT records_rev, created FROM profiles WHERE id=?", (pid,)).fetchone()
        if not r:
            return None
        key = (r["records_rev"], r["created"])   # created: a new profile may be given a deleted one's id
        held = _held.get(id(db))
        if held and pid in held and held[pid]["key"] == key:
            return held[pid]
        with _cache_lock:
            hit = _cache.get(pid)
            if hit and hit["key"] == key:
                _cache[pid] = _cache.pop(pid)   # most recently used last
                return hit
        data = _assemble(db, pid)
    entry = {"key": key, "rev": _rev(key), "body": None, "page": None, "details": {}, "docs": {}, "doc_events": {}, "doc_keys": {},
             "doc_list": {}, "bill_events": frozenset(), "doc_links": {}, "appeals": [], "appeal_provs": {}, "lab_ids": [], "made": {}}
    if data is not None:
        from . import doccat
        made, entry["doc_keys"] = {}, data.get(doccat.KEYS) or {}
        entry["lab_ids"] = data.pop(LAB_IDS, None) or []   # (made's: never served)
        links = doccat.settle_links(data, made)   # (documents 3b) taken out before anything is served: the listing's only
        entry["doc_links"] = links
        entry["appeals"] = data.get("appeals") or []   # (#1673) appeal_list's
        entry["appeal_provs"] = appeals.claim_providers(data)   # (claim appeals 2) who each appeal's claim was from: the feed's words
        entry["body"] = _all(data)
        details = data.get("details") or {}
        entry["page"] = _all({**data, "events": kinds.listed(data.get("events") or []), "details": {k: x for k, v in details.items() if (x := _listed(v)) is not None}})
        entry["details"] = {str(k): _dumps(v) for k, v in details.items() if v is not None}
        doc_list = documents.listed(data)   # one walk over the details for the titles, the events and the list
        for d, x in doc_list.items():
            x["links"] = links.get(d, [])
            x["made"] = made.get(d, frozenset())   # (documents 3b) the import's links, hidden ones too: never listed
        cats = {e.get("id"): e.get("doc") for e in data.get("events") or [] if isinstance(e, dict)}
        for x in doc_list.values():   # (#1402) its catalogue as these records serve it: the page tells its copy is older
            x["cat"] = cats.get(x["events"][0])
        entry["doc_list"] = doc_list
        entry["docs"] = {d: x["title"] for d, x in doc_list.items() if x["title"]}
        entry["doc_events"] = {d: x["events"] for d, x in doc_list.items()}
        entry["bill_events"] = frozenset(documents._bills(data))   # (documents 2) whatever Kind a document is shown as
    if held is not None:
        held[pid] = entry
    from . import db as dbm
    moved = dbm._bumped.get(id(db))
    if moved is not None:   # (#1909) read after this connection's open transaction moved the rev: served, not kept
        if db.in_transaction:
            if pid in moved:
                return entry
        else:   # a transaction begun by hand has ended, committed or rolled back: nothing of it was kept
            dbm._bumped.pop(id(db), None)
    with _cache_lock:
        _cache.pop(pid, None)
        _cache[pid] = entry
        while len(_cache) > CACHED_PROFILES:
            _cache.pop(next(iter(_cache)))
    return entry


def document_list(db, pid):
    """(the records' revision, {document id: {"events", "title", "t", "kind"}} as documents.listed gives it) of
    profile pid, kept with its records (documents 1: what GET /api/profiles/{pid}/documents starts from); None when
    there's no such profile, (rev, {}) when it has no records."""
    e = _entry(db, pid)
    return (e["rev"], e["doc_list"]) if e else None


def bill_events(db, pid):
    """The ids of profile pid's records a bill or a payment's receipt on Costs points at (documents._bills), kept with
    its records: a document one of them links to is a bill's file, whatever its Kind (doc_add.why_not, #1400)."""
    e = _entry(db, pid)
    return e["bill_events"] if e else frozenset()


def document_events(db, pid, docs):
    """The ids of profile pid's records that link to any of the documents docs, in order (#1129, ocr.search)"""
    e = _entry(db, pid)
    return sorted({i for d in docs for i in (e["doc_events"].get(d, ()) if e else ())})


def document_key(db, pid, doc):
    """The key document doc of profile pid has its catalogue row and links under (doccat.row_key), or None"""
    e = _entry(db, pid)
    return e["doc_keys"].get(doc) if e else None


def document_title(db, pid, doc):
    """The title of the record a document of profile pid belongs to, as the page shows it, or None (#342): what the
    activity log says was opened, rather than the stored file's name"""
    e = _entry(db, pid)
    return e["docs"].get(doc) if e else None


def visits(db, pid):
    """(the records' revision, a function giving their visits [(event id, title as the page shows it)], read from them
    only when it's called), or None when there's no such profile: what its workout rules are matched against
    (settings.visit_workouts_kept, #1468)."""
    e = _entry(db, pid)
    if not e:
        return None
    page = e["page"]
    return e["rev"], lambda: [] if page is None else [
        (x["id"], x["title"]) for x in json.loads(page).get("events") or []
        if isinstance(x, dict) and x.get("k") == "visit" and isinstance(x.get("title"), str)]


def appeal_list(db, pid):
    """(#1673) The profile's appeals as the records list them (appeals.annotate), from the entry kept; [] when none."""
    e = _entry(db, pid)
    return (e and e["appeals"]) or []


def appeal_providers(db, pid):
    """(claim appeals 2) {appeal id: who its claim was from} (appeals.claim_providers), from the entry kept; {} when none."""
    e = _entry(db, pid)
    return (e and e["appeal_provs"]) or {}


def served(db, pid):
    """assemble() as JSON bytes, every record's details with it (what the server's own readers parse), or None."""
    e = _entry(db, pid)
    return e and e["body"]


def served_with(db, pid, lines):
    """served(), with these as its schedule lines, and not kept: for the phone's reminders when one of its own can't be
    decrypted (phone_reminders.py)."""
    with _snapshot(db):
        data = _assemble(db, pid, lines=lines)
    return data and _all(data)


def cached_body(pid, key):
    """(#1669) served()'s body when it's kept for the profile with key ((records_rev, created)), else None: read without
    putting anything together, and without making it the most recently used."""
    with _cache_lock:
        hit = _cache.get(pid)
        return hit["body"] if hit and hit["key"] == key else None


def _rev(key):
    return f"{key[0]}.{key[1]}"


def stamp(response, db, pid):
    """Say on a change's reply what the records' revision is now, as page() and details() say it (X-Records-Rev): a
    change to a list the page puts in place (the journal, the doses, the reminders, a Costs mark) moves it, and the
    offline copy the page keeps takes the change with it, so it keeps the details opened after it too (#405)."""
    r = db.execute("SELECT records_rev, created FROM profiles WHERE id=?", (pid,)).fetchone()
    response.headers["X-Records-Rev"] = _rev((r["records_rev"], r["created"])) if r else ""


def page(db, pid):
    """(the records page's data as the API sends it: assemble() with only the details in LISTED, the records'
    revision, which changes whenever they do), or None when the profile has no records (#217)."""
    e = _entry(db, pid)
    return None if not e or e["page"] is None else (e["page"], e["rev"])


def made(db, pid, what, stamp, make):
    """What a reader works out of the records page's data, make(page()'s bytes, LAB_IDS' list), kept with the records, so
    it goes when they change or are forgotten; made again when stamp, all else it depends on, isn't what it was made
    with. what names it and whose it is. None when the profile has no records."""
    e = _entry(db, pid)
    if not e or e["page"] is None:
        return None
    hit = e["made"].get(what)
    if hit is None or hit[0] != stamp:
        with _one_makes(("made", id(e), what)) if config.PHONE else nullcontext():
            hit = e["made"].get(what)
            if hit is None or hit[0] != stamp:
                hit = e["made"][what] = (stamp, make(e["page"], e["lab_ids"]))
    return hit[1]


def journal_page(db, pid, watch=False):
    """(the records page's data for a profile with journal entries but nothing imported: no records but the journal,
    the records' revision), or None when it has no entries either (#472: the records page shows the Timeline's
    Journal view for it, and the command palette finds its entries, rather than "no records yet"). watch: the
    profile has a watch summary (#477: a phone connected first, nothing imported), so its data is this too, with no
    entries, and the page shows Body and activity."""
    e = _entry(db, pid)
    entries = e and journal.listing(db, pid)
    if not e or not (entries or watch):
        return None
    return _dumps(units.annotate({"imports": {}, "events": [], "details": {}, "labs": [], "costs": [], "journal": entries,
                                  "labNames": {}})), e["rev"]   # (no labs: none of Sanguity's names, #1332)


def page_reply(db, pid, reply):
    """(reply, a change's answer, with the records page's data as "records" (null when there are none) as JSON bytes,
    the records' revision). For a change any record may show, an edit or a link between results: the page puts these
    records in place of its own, rather than loading them again (#271)."""
    got = page(db, pid)
    head = _dumps(reply)[:-1] + (b"," if reply else b"")
    return head + b'"records":' + (got[0] if got else b"null") + b"}", got[1] if got else ""


def details(db, pid, ids):
    """({"details": {event id: its details}} as JSON bytes, for those of the ids that have details; the records'
    revision), or None when the profile has no records (#217)."""
    e = _entry(db, pid)
    if not e or e["page"] is None:
        return None
    have = e["details"]
    parts = [b'"' + k.encode() + b'":' + have[k] for k in dict.fromkeys(str(i) for i in ids) if k in have]
    return b'{"details":{' + b",".join(parts) + b"}}", e["rev"]


def forget(pid=None):
    """Drop what served() kept for a profile (one being deleted), or for all, and then what's known of doses' revisions too: restored
    records can have the same ones for other changes."""
    with _cache_lock:
        if pid is None:
            _cache.clear()
            _dosed.clear()
        else:   # (as something in it wasn't saved, too: that takes no dose back)
            _cache.pop(pid, None)
    from . import household, look, whats_new
    look.forget_total(pid)   # (#1671) and how many are waiting there
    household.forget(pid)   # (#1669) and what Household kept of it
    whats_new.forget(pid)   # (#1670) and the flagged counts What's new kept of it
