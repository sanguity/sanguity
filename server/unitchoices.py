"""Unit choices (needs-a-look 4, #1648; schema step LOOK-2): what a person said of a test's results in a unit Sanguity
can't convert to its chart's (units.name_apart names such results for their unit, "Vitamin D, 25-OH (nmol/L)", and
Waiting for you asks what they are, look.unit_items), kept so it isn't asked again and applies to later imports.

  apart   Keep them as their own chart: still named for their unit, not asked about again.
  alias   They're the same unit as the chart's, written another way (offered only where units.may_alias allows):
          charted with the test by a factor of 1, the values as reported (units.annotate's join [to, 1.0]).

The third answer, another test, is a lab name match (labmap.set_matches), kept and undone as any match is, never here.

Each row is found by lookup(), a keyed hash (security.pepper_mac) of the test (ident: its LOINC code, else its name as
labmap.norm has it) and the unit's comparable form (common.unit_key: "nmol/L" and "NMOL/l" are one); the profile is in
the table's unique index, not the hash. The rest is sealed (atrest.FIELDS, value): the test, the unit as listed, the
code, the choice, the unit it was made against (to_unit) and who, by name. Saved again, the row is changed in place
(changed, changed_by).

  An alias holds only for the unit it was made against: it applies while the chart's first series is in a unit of
  to_unit's form and units.may_alias still holds (name_apart); otherwise the results are named apart and listed again,
  and saving again replaces the row.
  A choice moves the records' revision (records._bump, by its caller in the same transaction, #1909), unlike Waiting
  for you's answers (lookmarks.py): the records are named and joined by it. So Waiting for you's list, kept per
  records revision, needs nothing more.

A choice an import's review made (needs-a-look 5) notes the import (import_id; no foreign key, as import ids are never
given again, version 37): undoing that import forgets it (history.undo, through look.forget), unless another import
has been read with it since (used(), setting used to a time; 0 never). Deleting the profile takes its choices (profile_id cascades);
nothing outside the profile reads them.

Export everything carries each by its test, unit and code, never its hash (for_export). check_export reads neither the
database nor the pepper (it runs in the importer's sandboxed child, export.check_parts); restore() hashes them with
this install's pepper, noting no import: its Undo takes them as the export's other corrections (brought.py).
"""
import json

from . import crypto, db as dbm, labmap, security as sec
from .importers import MAX_NAME, common

CHOICES = ("apart", "alias")
NOT_OFFERED = "That choice isn't offered for these results. Reload the page."
NO_TARGET = "Pick one of the tests offered."
BY_MAX = 200     # export.BY_MAX's
CODE_MAX = 40    # a LOINC code is at most 10 characters; what an export may carry


def _code(code):
    return code.strip() if isinstance(code, str) and code.strip() else None


def ident(test, code=None):
    """The test a choice is for: "loinc:<code>" when it has one, else "name:" and its name as labmap.norm has it."""
    c = _code(code)
    return "loinc:" + c if c else "name:" + labmap.norm(test)


def lookup(test, code, unit):
    """The keyed hash a choice is found by: the test (ident) and the unit's comparable form (common.unit_key), 32 hex."""
    what = json.dumps([ident(test, code), common.unit_key(unit)], ensure_ascii=False)
    return sec.pepper_mac(b"sanguity unit choice\x00" + what.encode("utf-8")).hex()[:32]


def _enc(obj):
    return crypto.enc(json.dumps(obj, separators=(",", ":"), ensure_ascii=False))


def _dec(text):
    v = json.loads(crypto.dec(text)) if text else None
    return v if isinstance(v, dict) else {}


def write(db, pid, who, test, code, unit, choice, to_unit, import_id=None):
    """Keep who's (the session's account, or None) choice for profile pid's results of test (its code, or None) in
    unit: choice one of CHOICES, made against the chart's unit to_unit; import_id the import whose review made it, or
    None. One for the same test and unit's form is changed in place, noting this import and not used since. Call inside
    the transaction that writes it, which moves the records' revision too. Raises ValueError for a choice not kept here.
    Returns the row's id."""
    if choice not in CHOICES:
        raise ValueError(f"No such unit choice: {choice!r}")
    value = {"test": test, "unit": unit, "loinc": _code(code), "choice": choice, "to_unit": to_unit,
             "by": who["username"] if who is not None else None}
    return db.execute("""INSERT INTO unit_choices(profile_id, lookup, value, import_id, used, created, created_by)
                         VALUES(?, ?, ?, ?, 0, ?, ?)
                         ON CONFLICT(profile_id, lookup) DO UPDATE SET value=excluded.value, import_id=excluded.import_id,
                             used=0, changed=excluded.created, changed_by=excluded.created_by
                         RETURNING id""",
                      (pid, lookup(test, code, unit), _enc(value), import_id, dbm.now(),
                       who["id"] if who is not None else None)).fetchone()[0]


def chosen(db, pid):
    """Profile pid's choices: {lookup: {"id", "choice", "to_unit"}} (what units.name_apart reads, once an assembly)."""
    out = {}
    for i, look_up, value in db.execute("SELECT id, lookup, value FROM unit_choices WHERE profile_id=?", (pid,)):
        v = _dec(value)
        out[look_up] = {"id": i, "choice": v.get("choice"), "to_unit": v.get("to_unit")}
    return out


def remove(db, pid, cid):
    """Take back profile pid's choice cid (Ask again, a toast's Undo): its results are asked about again. Call inside a
    transaction, which moves the records' revision too. Returns {"test", "unit", "choice", "to_unit"}, or None when the
    profile has no such choice."""
    r = db.execute("SELECT value FROM unit_choices WHERE id=? AND profile_id=?", (cid, pid)).fetchone()
    if r is None:
        return None
    db.execute("DELETE FROM unit_choices WHERE id=? AND profile_id=?", (cid, pid))
    v = _dec(r[0])
    return {k: v.get(k) for k in ("test", "unit", "choice", "to_unit")}


def listing(db, pid):
    """Your answers' unit choices, newest first: [{id, kind: "unit", test, unit, choice, to_unit, by, at (when it was
    last saved)}]."""
    out = []
    for i, value, created, changed in db.execute("SELECT id, value, created, changed FROM unit_choices WHERE profile_id=?", (pid,)):
        v = _dec(value)
        out.append({"id": i, "kind": "unit", **{k: v.get(k) for k in ("test", "unit", "choice", "to_unit", "by")},
                    "at": changed or created})
    return sorted(out, key=lambda x: (x["at"] or 0, x["id"]), reverse=True)


def forget(db, import_id):
    """Forget the choices import_id's review made and no import has used since, inside its Undo's transaction
    (history.undo, through look.forget). Returns how many."""
    return db.execute("DELETE FROM unit_choices WHERE import_id=? AND used=0", (import_id,)).rowcount


def used(db, ids):
    """Mark choices a later import was read with (jobs._save, inside its transaction): the import that made them no
    longer takes them with its Undo (forget)."""
    ids = sorted({int(i) for i in ids or ()})
    for i in range(0, len(ids), 500):
        part = ids[i:i + 500]
        db.execute(f"UPDATE unit_choices SET used=? WHERE id IN ({','.join('?' * len(part))})", (dbm.now(), *part))


# ---------------------------------------------------------------- Export everything

def _text(v, also=None):
    return isinstance(v, str) and v.strip() and len(v) <= MAX_NAME and (also is None or also(v))


def _checked(x):
    if not isinstance(x, dict) or not _text(x.get("test")):
        raise ValueError("it has no test name")
    if not _text(x.get("unit"), common.unit_key):
        raise ValueError("it has no unit")
    code = x.get("loinc")
    if code is not None and not (isinstance(code, str) and len(code) <= CODE_MAX):
        raise ValueError(f"its code isn't text of at most {CODE_MAX} characters")
    if x.get("choice") not in CHOICES:
        raise ValueError("its choice isn't one Sanguity keeps")
    if not _text(x.get("to_unit"), common.unit_key):
        raise ValueError("it has no unit it was made against")
    return x["test"], x["unit"], _code(code), x["choice"], x["to_unit"]


def for_export(db, pid):
    """Profile pid's choices for Export everything's "corrections" (export.corrections): [{test, unit, loinc, choice,
    to_unit, at, by}], by id. One an export couldn't load again (check_export: a code longer than CODE_MAX, from a file
    that gave one) is left out, so the export still loads: it stays chosen here, and is asked about again where the
    export is loaded."""
    out = []
    for value, created, changed in db.execute("SELECT value, created, changed FROM unit_choices WHERE profile_id=? ORDER BY id", (pid,)):
        v = _dec(value)
        x = {**{k: v.get(k) for k in ("test", "unit", "loinc", "choice", "to_unit")}, "at": changed or created, "by": v.get("by")}
        try:
            _checked(x)
        except ValueError:
            continue
        out.append(x)
    return out


def check_export(data):
    """An export's choices (data.json's corrections.units, for_export's), checked: [(entry, (test, unit, loinc, choice,
    to_unit))]. Raises ValueError saying which one can't be loaded and why. Reads no database and no pepper."""
    fix = data.get("corrections") if isinstance(data, dict) else None
    got = fix.get("units") if isinstance(fix, dict) else None
    if got is None:
        return []
    if not isinstance(got, list):
        raise ValueError("The export's corrections.units isn't a list, so it can't be loaded.")
    out = []
    for n, x in enumerate(got):
        try:
            out.append((x, _checked(x)))
        except ValueError as e:
            raise ValueError(f"The export's unit choice {n + 1} can't be loaded: {str(e).rstrip('.')}.") from None
    return out


def restore(db, pid, checked):
    """Put an export's choices (check_export's) back in profile pid, inside the transaction that loads it, noting no
    import (its Undo takes them, brought.py), by whom kept by name. A test and unit the profile has a choice for already is left as
    it is. Returns (added, here)."""
    added = here = 0
    for x, (test, unit, code, choice, to_unit) in checked:
        by = x["by"][:BY_MAX] if isinstance(x.get("by"), str) and x["by"].strip() else None
        at = x.get("at") if isinstance(x.get("at"), int) and not isinstance(x.get("at"), bool) and 0 <= x["at"] < 2**42 else None
        value = {"test": test, "unit": unit, "loinc": code, "choice": choice, "to_unit": to_unit, "by": by}
        n = db.execute("""INSERT INTO unit_choices(profile_id, lookup, value, import_id, used, created, created_by)
                          VALUES(?, ?, ?, NULL, 0, ?, NULL) ON CONFLICT(profile_id, lookup) DO NOTHING""",
                       (pid, lookup(test, code, unit), _enc(value), at or dbm.now())).rowcount
        added += n
        here += 1 - n
    return added, here
