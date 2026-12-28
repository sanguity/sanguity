"""A lab spreadsheet's columns, matched by hand (needs-a-look 2, #1671, schema step LOOK-1; the matching itself is
needs-a-look 7, #1383): kept per profile, so the next spreadsheet with the same header row is read with them straight
away, and its review says so.

Each is found by lookup(), a keyed hash (security.pepper_mac) of its header row evened out (letter case, width, spaces
and punctuation aside; letters in any script kept), in the file's order; the profile is in the table's unique index, not
the hash. A file is read with one only when its header row is exactly the one kept (csv_labs.same_headers). The mapping
is sealed (atrest.FIELDS): the header row as kept (each cell at most csv_labs.MAX_HEADER characters), the columns matched
({"<index>": field}, a field csv_labs.parse reads), and who matched them, by name.

A map remembered at an import's review notes the import (import_id; no foreign key, as import ids are never given
again, version 37): undoing that import forgets it (history.undo, through look.forget), unless another import has been
read with it since (used(), a time; 0 never). Matched again, the row is changed in place, noting the new import and not
used since. Deleting the profile takes its maps (profile_id cascades); nothing outside the profile reads them.

Export everything carries each map's header row and columns, never its hash (for_export). check_export reads neither
the database nor the pepper (it runs in the importer's sandboxed child, export.check_parts); restore() hashes the header
rows with this install's pepper, the maps noting no import (no Undo takes them).
"""
import json

from . import crypto, db as dbm, security as sec
from .importers import csv_labs

MAX_COLUMNS = 500
BY_MAX = 200   # export.BY_MAX's


def _even(h):
    """A header evened out for lookup(): csv_labs.even_header, shared with the sandboxed child."""
    return csv_labs.even_header(h)


def lookup(headers):
    """The keyed hash a header row is found by: each cell as far as it's kept, evened out (_even), 32 hex."""
    row = "\x1f".join(_even(h[:csv_labs.MAX_HEADER]) for h in headers)
    return sec.pepper_mac(b"sanguity csv map\x00" + row.encode("utf-8")).hex()[:32]


def _index(k, n):
    """A column's index from a key of {index: field}, an int or its digits, or None for one the file doesn't have."""
    if isinstance(k, bool):
        return None
    if isinstance(k, str) and k.isdigit() and k.isascii():
        k = int(k)
    return k if isinstance(k, int) and 0 <= k < n else None


def check_columns(headers, columns):
    """The columns matched in a header row, checked: {index: field}, in the columns' order. Pure. Raises ValueError
    saying why not, in words a person reads: no columns, more than MAX_COLUMNS, a header that isn't text of at most
    csv_labs.MAX_HEADER characters, a column the file doesn't have, a field csv_labs.parse doesn't read, two columns to
    one field, or no column for the date, the test name or the result value (csv_labs.REQUIRED)."""
    if not isinstance(headers, list) or not headers:
        raise ValueError("it has no columns")
    if len(headers) > MAX_COLUMNS:
        raise ValueError(f"it has more than {MAX_COLUMNS} columns")
    if any(not isinstance(h, str) or len(h) > csv_labs.MAX_HEADER for h in headers):
        raise ValueError(f"a column's name isn't text of at most {csv_labs.MAX_HEADER} characters")
    out = {}
    for k, field in (columns.items() if isinstance(columns, dict) else ()):
        i = _index(k, len(headers))
        if i is None:
            raise ValueError("it matches a column the file doesn't have")
        if not isinstance(field, str) or field not in csv_labs.FIELDS:
            raise ValueError("it matches a column to something Sanguity doesn't read")
        out[i] = field
    if len(set(out.values())) < len(out):
        raise ValueError("it matches two columns to one field")
    missing = [csv_labs.DESCRIBE[f] for f in csv_labs.REQUIRED if f not in out.values()]
    if missing:
        said = missing[0] if len(missing) == 1 else ", ".join(missing[:-1]) + " and " + missing[-1]
        raise ValueError(f"it doesn't match a column to {said}")
    return dict(sorted(out.items()))


def as_mapping(columns):
    """{index: field} (check_columns') as csv_labs.parse takes a mapping: {field: index}."""
    return {field: int(i) for i, field in columns.items()}


def _seal(headers, columns, by):
    return crypto.enc(json.dumps({"headers": headers, "columns": {str(i): f for i, f in columns.items()}, "by": by},
                                 separators=(",", ":"), ensure_ascii=False))


def remember(db, pid, who, headers, columns, import_id):
    """Keep the columns who (the session's account, or None) matched in a header row of profile pid's, from the review
    of import_id (None: no import's): a header row matched before is changed in place, noting this import and not used
    since. Checked first (check_columns: ValueError). Call inside a transaction. Returns the row's id."""
    headers = [h[:csv_labs.MAX_HEADER] if isinstance(h, str) else h for h in headers or []]
    columns = check_columns(headers, columns)
    return db.execute("""INSERT INTO csv_maps(profile_id, lookup, mapping, import_id, used, created, created_by) VALUES(?, ?, ?, ?, 0, ?, ?)
                         ON CONFLICT(profile_id, lookup) DO UPDATE SET mapping=excluded.mapping, import_id=excluded.import_id,
                             used=0, created=excluded.created, created_by=excluded.created_by
                         RETURNING id""",
                      (pid, lookup(headers), _seal(headers, columns, who["username"] if who is not None else None), import_id,
                       dbm.now(), who["id"] if who is not None else None)).fetchone()[0]


def find(db, pid, headers):
    """The columns profile pid matched in this header row: {"id", "headers", "columns": {index: field}, "created"}, or
    None."""
    r = db.execute("SELECT id, mapping, created FROM csv_maps WHERE profile_id=? AND lookup=?", (pid, lookup(headers))).fetchone()
    if not r:
        return None
    m = json.loads(crypto.dec(r[1]))
    return {"id": r[0], "headers": m["headers"], "columns": {int(i): f for i, f in m["columns"].items()}, "created": r[2]}


def all_for_profile(db, pid):
    """All remembered column maps for profile pid, for matching in the sandboxed child without reading uploaded bytes
    outside it (#1186): [{"id", "headers", "columns": {int: field}, "created"}]."""
    out = []
    for mid, mapping, created in db.execute("SELECT id, mapping, created FROM csv_maps WHERE profile_id=? ORDER BY id", (pid,)):
        m = json.loads(crypto.dec(mapping))
        out.append({"id": mid, "headers": m["headers"], "columns": {int(i): f for i, f in m["columns"].items()}, "created": created})
    return out


def used(db, ids):
    """Mark maps another import was read with (inside its transaction): the import that made them no longer takes them
    away when it's undone (forget)."""
    ids = sorted({int(i) for i in ids or ()})
    for i in range(0, len(ids), 500):
        part = ids[i:i + 500]
        db.execute(f"UPDATE csv_maps SET used=? WHERE id IN ({','.join('?' * len(part))})", (dbm.now(), *part))


def forget(db, import_id):
    """Forget the maps import_id's review made and no import has used since, inside its Undo's transaction (history.undo,
    through look.forget). Returns how many."""
    return db.execute("DELETE FROM csv_maps WHERE import_id=? AND used=0", (import_id,)).rowcount


# ---------------------------------------------------------------- Export everything

def for_export(db, pid):
    """Profile pid's maps for Export everything's "corrections" (export.corrections): [{headers, columns: {"<index>":
    field}, at, by}]."""
    out = []
    for mapping, created in db.execute("SELECT mapping, created FROM csv_maps WHERE profile_id=? ORDER BY id", (pid,)):
        m = json.loads(crypto.dec(mapping))
        out.append({"headers": m["headers"], "columns": m["columns"], "at": created, "by": m.get("by")})
    return out


def check_export(data):
    """An export's maps (data.json's corrections.columns, for_export's), checked: [(entry, (headers, {index: field}))].
    Raises ValueError saying which one can't be loaded and why. Reads no database and no pepper."""
    fix = data.get("corrections") if isinstance(data, dict) else None
    got = fix.get("columns") if isinstance(fix, dict) else None
    if got is None:
        return []
    if not isinstance(got, list):
        raise ValueError("The export's corrections.columns isn't a list, so it can't be loaded.")
    out = []
    for n, x in enumerate(got):
        try:
            if not isinstance(x, dict):
                raise ValueError("it has no columns")
            out.append((x, (x.get("headers"), check_columns(x.get("headers"), x.get("columns")))))
        except ValueError as e:
            raise ValueError(f"The export's spreadsheet column match {n + 1} can't be loaded: {str(e).rstrip('.')}.") from None
    return out


def restore(db, pid, checked):
    """Put an export's maps (check_export's) back in profile pid, inside the transaction that loads it, noting no import
    (no Undo takes them), by whom kept by name. A header row the profile has a map of already is left as it is. Returns
    (added, here)."""
    added = here = 0
    for x, (headers, columns) in checked:
        by = x["by"][:BY_MAX] if isinstance(x.get("by"), str) and x["by"].strip() else None
        at = x.get("at") if isinstance(x.get("at"), int) and not isinstance(x.get("at"), bool) and 0 <= x["at"] < 2**42 else None
        n = db.execute("""INSERT INTO csv_maps(profile_id, lookup, mapping, import_id, used, created, created_by)
                          VALUES(?, ?, ?, NULL, 0, ?, NULL) ON CONFLICT(profile_id, lookup) DO NOTHING""",
                       (pid, lookup(headers), _seal(headers, columns, by), at or dbm.now())).rowcount
        added += n
        here += 1 - n
    return added, here
