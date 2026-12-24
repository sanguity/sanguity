"""Waiting for you's answers (needs-a-look 2, #1671; schema step LOOK-1): what a person said of an item Waiting for you
listed (look.py), kept so it isn't asked again.

  date_ok          "The date is right": a record, or a day of an import's lab results, dated where none can be
                   (look.dates), said to be dated right. Nothing in the records changes: no date is moved.
  not_same_visit   (needs-a-look 3) two records of one appointment from two imports (look.same_visits) said not to
                   be the same: one row, found by both records' keys in either order (target("event", a, b)), its
                   other key sealed beside the first. Also a payment said not to have paid part of a claim's share
                   (look.part_payments): the payment's key and the claim's, "of" "payment". The matching on Costs heeds
                   that one (oop.annotate), so it alone moves the records' revision (routes_look.py).

Each row answers one thing, found by a keyed hash (security.pepper_mac, target()) of the key the records find it by: a
record by the key its edits find it by (edits.key_of, "event": the same hash as its item's ref, look.ref("date", key)),
a lab result by its point key (crossmatch.point_key, "result"). So an answer follows what it answers across re-imports,
an import's Undo and Export everything, as edits do, and moves with them when a record's key does (move_keys). A day of
lab results is answered result by result, one row each, all of one answer with one batch: Undo and Ask again take the
whole batch, and a result added to that day later is asked about on its own. The rest is sealed (atrest.FIELDS, value):
the key, what the item was when answered (its title, day, why and the import's label, for Your answers), who answered
and the batch. Plain: the profile, the kind and the keyed hash.

Answers belong to the profile, never to an import: undoing an import leaves them, as it leaves edits. They never move
the records' revision (records._bump): nothing in the records changes. Waiting for you keeps its list per (the records'
revision, rev()); rev() is the rows' count and highest id, which only an insert or a delete changes, and AUTOINCREMENT
never gives an id again, so a list kept under the same rev() is the one the answers give now.

Export everything carries each row by its key (for_export), never its hash. check_export reads neither the database
nor the pepper: it runs in the importer's sandboxed child (export.check_parts). restore() hashes the keys with this
install's pepper.
"""
import json, re, secrets

from . import crypto, db as dbm, security as sec

KINDS = ("date_ok", "not_same_visit")
OF = {"event": "date", "result": "date-pt", "payment": "paid"}   # what an answer finds its item by -> its hash's kind word (a pair: "event" with its other key, target())
MOST = 2000                                   # results answered at once (edits.SIMILAR_MAX's number)
KEY_MAX = 4000                                # export.KEY_MAX's (export imports this module, so not from there)
TITLE_MAX = 300                               # what's kept of a title or an import's label (edits.TITLE_MAX's number)
BY_MAX = 200                                  # export.BY_MAX's
WHY = ("ahead", "before_birth", "too_early")  # look.dates' reasons
NOT_ONE = "it isn't one Waiting for you keeps"
_BATCH = re.compile(r"^[0-9a-f]{1,32}$")
_DAY = re.compile(r"\d{4}-\d{2}-\d{2}")         # look._DAY's: a day as Waiting for you lists one (fullmatch)


def ref(kind, *parts):
    """The item's ref: a keyed hash of its kind and what identifies it, 32 hex (look.py's, which names its items so)."""
    return sec.pepper_mac(b"sanguity look\x00" + "\x1e".join([kind, *map(str, parts)]).encode("utf-8")).hex()[:32]


def target(of, key, other=None):
    """What a row is found by: ref(OF[of], key), or of both keys of a pair, in either order."""
    return ref(OF[of], key) if other is None else ref(OF[of], *sorted((key, other)))


def _enc(obj):
    return crypto.enc(json.dumps(obj, separators=(",", ":"), ensure_ascii=False))


def _dec(text):
    v = json.loads(crypto.dec(text)) if text else None
    return v if isinstance(v, dict) else {}


def _cut(v, n):
    return v[:n] if isinstance(v, str) else None


def rev(db, pid):
    """The answers' revision of profile pid: "<rows>-<highest id>"."""
    n, top = db.execute("SELECT COUNT(*), COALESCE(MAX(id), 0) FROM look_marks WHERE profile_id=?", (pid,)).fetchone()
    return f"{n}-{top}"


def said(db, pid):
    """{kind: frozenset of the targets answered} of profile pid, read from the plain columns alone."""
    out = {}
    for kind, t in db.execute("SELECT kind, target FROM look_marks WHERE profile_id=?", (pid,)):
        out.setdefault(kind, set()).add(t)
    return {k: frozenset(v) for k, v in out.items()}


def write(db, pid, who, kind, keys, shown):
    """An answer of who's (the session's account: its "id" and "username"): one row per (of, key, other) in keys, all with one batch, shown ({title,
    t, why, label}: the item as listed) sealed beside each. One answered already is left as it is (INSERT OR IGNORE).
    Call inside a transaction. Returns (the first row's id, how many were written)."""
    if kind not in KINDS:
        raise ValueError(f"No such answer: {kind!r}")
    base = {"batch": secrets.token_hex(8), "by": who["username"] if who is not None else None, "title": _cut(shown.get("title"), TITLE_MAX),
            "t": _cut(shown.get("t"), 10), "why": shown.get("why") if shown.get("why") in WHY else None,
            "label": _cut(shown.get("label"), TITLE_MAX), "n": len(keys)}
    first, n, now, uid = None, 0, dbm.now(), who["id"] if who is not None else None
    for of, key, other in keys:
        value = {"of": of, "key": key, **({"other": other} if other is not None else {}), **base}
        c = db.execute("INSERT OR IGNORE INTO look_marks(profile_id, kind, target, value, created, created_by) VALUES(?, ?, ?, ?, ?, ?)",
                       (pid, kind, target(of, key, other), _enc(value), now, uid))
        if c.rowcount:
            n += 1
            first = first or c.lastrowid
    return first, n


def about_payment(db, mid):
    """Whether answer row mid is of a payment and a claim (the module's docstring)."""
    r = db.execute("SELECT value FROM look_marks WHERE id=?", (mid,)).fetchone()
    return bool(r) and _dec(r[0]).get("of") == "payment"


def remove(db, pid, mid):
    """Take back the answer row mid of profile pid is in: the whole batch. Call inside a transaction. Returns {"kind",
    "title", "n": rows removed, and "of" for one of a payment}, or None when the profile has no such row."""
    r = db.execute("SELECT kind, value FROM look_marks WHERE id=? AND profile_id=?", (mid, pid)).fetchone()
    if not r:
        return None
    kind, value = r[0], _dec(r[1])
    gone = [mid]
    if value.get("batch"):
        gone += [i for i, v in db.execute("SELECT id, value FROM look_marks WHERE profile_id=? AND kind=? AND id<>?", (pid, kind, mid))
                 if _dec(v).get("batch") == value["batch"]]
    db.executemany("DELETE FROM look_marks WHERE id=?", [(i,) for i in gone])
    return {"kind": kind, "title": value.get("title"), "n": len(gone), **({"of": "payment"} if value.get("of") == "payment" else {})}


def listing(db, pid):
    """Your answers: one per batch, newest first, [{id (its first row's), kind, of, title, t, why, label, n (rows), by,
    at}]."""
    out = {}
    for i, kind, value, created in db.execute("SELECT id, kind, value, created FROM look_marks WHERE profile_id=? ORDER BY id", (pid,)):
        v = _dec(value)
        got = out.get((kind, v.get("batch") or i))
        if got:
            got["n"] += 1
            continue
        out[(kind, v.get("batch") or i)] = {"id": i, "kind": kind, "of": v.get("of"), "title": v.get("title"), "t": v.get("t"),
                                            "why": v.get("why"), "label": v.get("label"), "n": 1, "by": v.get("by"), "at": created}
    return sorted(out.values(), key=lambda x: (x["at"], x["id"]), reverse=True)


def move_keys(db, pid, moves, left=None):
    """Profile pid's answers about a record whose key moved ({old key: new key}, as edits.follow_rebuild and
    records.rekey_stamped move its corrections, review M5): each row of a record (of "event"), or a pair's side (a payment's claim too),
    found again under the new key, sealed. One already under the new key wins and the moved one is deleted. A result's
    answer stays: a point key isn't a record's key. With `left` (a list), a row that can't be read or moved is named there
    and the rest go on; else the error is raised. Call inside the transaction that moves the corrections, which moves
    the records' revision too: rev() doesn't see a row changed in place, so that is what reads Waiting for you's list
    again. Returns how many rows moved."""
    moves = {k: v for k, v in (moves or {}).items() if isinstance(k, str) and k.strip() and isinstance(v, str) and v.strip() and k != v}
    if not moves:
        return 0
    n = 0
    for i, value in db.execute("SELECT id, value FROM look_marks WHERE profile_id=?", (pid,)).fetchall():
        try:
            v = _dec(value)
            if v.get("of") not in ("event", "payment") or (v.get("key") not in moves and v.get("other") not in moves):
                continue
            v["key"] = moves.get(v["key"], v["key"])
            if v.get("other") is not None:
                v["other"] = moves.get(v["other"], v["other"])
            if db.execute("UPDATE OR IGNORE look_marks SET target=?, value=? WHERE id=?",
                          (target(v["of"], v["key"], v.get("other")), _enc(v), i)).rowcount:
                n += 1
            else:   # an answer under the new key already: it wins
                db.execute("DELETE FROM look_marks WHERE id=?", (i,))
        except Exception:   # weakened: it is raised unless the caller keeps a list, and then the answer is listed as waiting
            if left is None:
                raise
            left.append(f"Waiting for you answer {i}")
    return n


# ---------------------------------------------------------------- Export everything

def for_export(db, pid):
    """Profile pid's answers for Export everything's "corrections" (export.corrections), each row by its key:
    [{kind, of, key, other?, value: {batch, title, t, why, label, n}, at, by}]. One whose key is longer than an export
    carries (KEY_MAX: a text result's point key holds its text; an imported record's key can be any length) is left
    out, so the export still loads: it stays answered here, and is asked about again where the export is loaded."""
    out = []
    for kind, value, created in db.execute("SELECT kind, value, created FROM look_marks WHERE profile_id=? ORDER BY id", (pid,)):
        v = _dec(value)
        if any(isinstance(v.get(k), str) and len(v[k]) > KEY_MAX for k in ("key", "other")):
            continue
        out.append({"kind": kind, "of": v.get("of"), "key": v.get("key"), **({"other": v["other"]} if v.get("other") is not None else {}),
                    "value": {k: v.get(k) for k in ("batch", "title", "t", "why", "label", "n")}, "at": created, "by": v.get("by")})
    return out


def answers(rows):
    """How many answers for_export's rows are: one per batch (a day of lab results is a row a result, one answer)."""
    return len({x["value"].get("batch") for x in rows or () if isinstance(x, dict) and isinstance(x.get("value"), dict)})


def _key(v, what):
    if not isinstance(v, str) or not v.strip() or len(v) > KEY_MAX:
        raise ValueError(f"its {what} isn't text of at most {KEY_MAX} characters")
    return v


def _checked(x):
    if not isinstance(x, dict) or x.get("kind") not in KINDS or x.get("of") not in OF or not isinstance(x.get("value"), dict):
        raise ValueError(NOT_ONE)
    key = _key(x.get("key"), "key")
    other = None if x.get("other") is None else _key(x["other"], "other key")
    v = x["value"]
    if (not isinstance(v.get("batch"), str) or not _BATCH.match(v["batch"]) or v.get("why") not in WHY + (None,)
            or not isinstance(v.get("n"), int) or isinstance(v["n"], bool) or not 1 <= v["n"] <= MOST
            or any(v.get(k) is not None and not isinstance(v[k], str) for k in ("title", "label"))
            or v.get("t") is not None and not (isinstance(v["t"], str) and _DAY.fullmatch(v["t"]))):   # (a day, or none)
        raise ValueError(NOT_ONE)
    return x["kind"], x["of"], key, other, {"batch": v["batch"], "title": _cut(v.get("title"), TITLE_MAX), "t": v.get("t"),
                                            "why": v.get("why"), "label": _cut(v.get("label"), TITLE_MAX), "n": v["n"]}


def check_export(data):
    """An export's answers (data.json's corrections.look, for_export's), checked: [(entry, (kind, of, key, other,
    value))]. Raises ValueError saying which one can't be loaded and why. Reads no database and no pepper."""
    fix = data.get("corrections") if isinstance(data, dict) else None
    got = fix.get("look") if isinstance(fix, dict) else None
    if got is None:
        return []
    if not isinstance(got, list):
        raise ValueError("The export's corrections.look isn't a list, so it can't be loaded.")
    out = []
    for n, x in enumerate(got):
        try:
            out.append((x, _checked(x)))
        except ValueError as e:
            raise ValueError(f"The export's Waiting for you answer {n + 1} can't be loaded: {str(e).rstrip('.')}.") from None
    return out


def _stamp(v):
    return v if isinstance(v, int) and not isinstance(v, bool) and 0 <= v < 2**42 else None


def restore(db, pid, checked):
    """Put an export's answers (check_export's) back in profile pid, inside the transaction that loads it: each found
    by its key hashed with this install's pepper, by whom kept by name (their account is on the other install). One
    the profile has already is left as it is. Returns (added, here)."""
    added = here = 0
    for x, (kind, of, key, other, value) in checked:
        by = x.get("by")[:BY_MAX] if isinstance(x.get("by"), str) and x["by"].strip() else None
        sealed = {"of": of, "key": key, **({"other": other} if other is not None else {}), **value, "by": by}
        n = db.execute("INSERT OR IGNORE INTO look_marks(profile_id, kind, target, value, created, created_by) VALUES(?, ?, ?, ?, ?, NULL)",
                       (pid, kind, target(of, key, other), _enc(sealed), _stamp(x.get("at")) or dbm.now())).rowcount
        added += n
        here += 1 - n
    return added, here
