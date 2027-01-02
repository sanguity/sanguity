"""The snapshot the other writer reads: every table of the profile as the database holds it, sealed values opened and
JSON columns parsed, rows by primary key; whether a deletion of cycle records is owed; and under "files" the profile's
files, opened. What is in it
and what is left out: README.md, "The rows layer"."""
import base64, json, os

from server import atrest, config, crypto, cycle_tracking, db as dbm, export, profiles as prof

NAME = "rows"

# (table, column) holding JSON, parsed. Any other column is recorded as the text or number it holds
JSON = {(table, column) for table, columns in {
    "activity": "detail", "claim_appeals": "body", "connect_pending": "kinds",
    "connections": "secret report cursor pending_cursor kinds attach", "cost_bills": "body", "cost_marks": "value",
    "cost_plans": "body", "csv_maps": "mapping", "doc_catalog": "body", "doc_links": "body", "doc_rules": "body",
    "edits": "value", "events": "body detail cost", "family_entries": "body", "followups": "body",
    "import_undos": "entry", "imports": "meta note", "insurance_plans": "body",
    "jobs": "warnings summary keep labs same units", "journal": "body", "labmap_changes": "value", "labmaps": "source",
    "look_marks": "value", "med_doses": "body", "med_entries": "body", "med_reminders": "body", "med_supply": "body",
    "records_requests": "body", "results": "body", "same_results": "value", "series": "body",
    "settings": "value sealed", "share_links": "scope", "sync_changes": "previous", "sync_removed": "row",
    "sync_skipped": "detail", "unit_choices": "value", "uploads": "manifest", "visit_prep_items": "body",
    "visit_preps": "body"}.items() for column in columns.split()}
# a JSON value that holds sealed values of its own: an events row set aside whole, as stored (sync.py)
NESTED = {("sync_removed", "row")}

# a stored JSON null, so that it isn't read as SQL NULL
NULL = {"~null": "json"}

MEMBERS = "(SELECT user_id FROM memberships WHERE profile_id=:pid)"
# tables whose rows are the profile's without a profile_id of their own, or not only by it
WHERE = {
    "profiles": "id=:pid",
    "users": f"id IN {MEMBERS} OR id IN (SELECT value FROM json_each(:named))",
    "notify_topics": f"user_id IN {MEMBERS}",
    # and the time zone of whoever corrected something of it, who may no longer be a member
    "settings": f"profile_id=:pid OR (profile_id IS NULL AND (user_id IS NULL OR user_id IN {MEMBERS} OR "
                "(key='dates.timeZone' AND user_id IN (SELECT created_by FROM edits WHERE profile_id=:pid))))",
    "labmaps": "profile_id=:pid OR profile_id IS NULL",
    "document_text": "doc_id IN (SELECT id FROM documents WHERE profile_id=:pid)",
    "upload_files": "upload_id IN (SELECT id FROM uploads WHERE profile_id=:pid)",
    "sync_changes": "import_id IN (SELECT id FROM imports WHERE profile_id=:pid)",
    "sync_removed": "import_id IN (SELECT id FROM imports WHERE profile_id=:pid) OR "
                    "home_import IN (SELECT id FROM imports WHERE profile_id=:pid)",
}
# a key that is text may be a random id or a hash, so these tables' rows are in the order they were added, never by it
ORDER = {"documents": "rowid", "connect_pending": "rowid",
         "document_text": "(SELECT d.rowid FROM documents d WHERE d.id=doc_id)"}
# keyed by ids and a text that isn't random: a file's name as sent, a fixed word
BY_TEXT = {"upload_files", "notify_optins"}
# table -> (the columns recorded, those left out). One in neither stops the recording
COLUMNS = {"users": (("id", "username", "is_admin", "disabled", "created"),
                     ("pw_hash", "must_change_pw", "totp_secret", "totp_pending", "totp_last_step", "totp_fails",
                      "pw_short", "webauthn_handle", "temp_pw_expires"))}
# tables that are no profile's. One that is neither here, in WHERE nor has a profile_id stops the recording
LEFT_OUT = {
    **dict.fromkeys(("sessions", "devices", "passkeys", "recovery_codes", "signin_failures", "oidc_identities"),
                    "signing in"),
    **dict.fromkeys(("meta", "smart_clients", "backup_runs", "offsite_copies", "offsite_runs", "update_runs"),
                    "the server's own set-up and upkeep"),
    "sqlite_sequence": "SQLite's own",
}


def _is_sealed(value):
    return isinstance(value, str) and value.startswith(crypto.FIELD)


def _open(value, where):
    """A stored value as the server would read it; where: "table.column", to name what can't be."""
    if isinstance(value, bytes):
        raise ValueError(f"{where}: bytes the rows layer doesn't know how to write")
    if not isinstance(value, str) or not value.startswith(crypto.FIELD):
        return value
    try:
        return crypto.dec(value)
    except Exception:
        raise ValueError(f"{where}: a sealed value that can't be opened") from None


def _parsed(text, where):
    try:
        return json.loads(text)
    except ValueError:
        raise ValueError(f"{where}: not JSON") from None


def _inside(value, where, nested):
    """value with the sealed values inside it opened where there are some to be (nested), else refused."""
    if isinstance(value, dict):
        return {k: _inside(v, where, nested) for k, v in value.items()}
    if isinstance(value, list):
        return [_inside(v, where, nested) for v in value]
    if isinstance(value, str) and value.startswith(crypto.FIELD):
        if not nested:
            raise ValueError(f"{where}: a sealed value inside the value")
        return _json(_open(value, where), where, nested)
    return value


def _json(text, where, nested):
    """A stored JSON text, parsed (_inside); one that is null as NULL."""
    value = _parsed(text, where)
    if value == NULL:
        raise ValueError(f"{where}: a value that reads as the mark of a stored null")
    return NULL if value is None else _inside(value, where, nested)


def _value(table, column, value, sealed):
    where = f"{table}.{column}"
    if (table, column) in sealed and value not in (None, "") and not _is_sealed(value):
        raise ValueError(f"{where}: a value that isn't sealed, in a column atrest.FIELDS names")
    if isinstance(value, str) and value.startswith(crypto.FIELD) and (table, column) not in sealed:
        raise ValueError(f"{where}: a sealed value that atrest.FIELDS doesn't name")
    value = _open(value, where)
    if (table, column) in JSON and isinstance(value, str):
        return _json(value, where, (table, column) in NESTED)
    return _inside(value, where, False)


def _columns(db, table):
    """What to select of a table: all of it, or the columns COLUMNS records, which with those it leaves out have to be
    all there are."""
    if table not in COLUMNS:
        return "*"
    kept, left = COLUMNS[table]
    for column in (c["name"] for c in db.execute(f"PRAGMA table_info({table})")):
        if column not in (*kept, *left):
            raise LookupError(f"{table}.{column}: the rows layer doesn't know whether to record it")
    return ", ".join(kept)


def _table(db, table, args, sealed):
    columns = db.execute(f"PRAGMA table_info({table})").fetchall()
    if not (where := WHERE.get(table)):
        if not any(c["name"] == "profile_id" for c in columns):
            raise LookupError(f"table {table}: the rows layer doesn't know whether its rows are a profile's")
        where = "profile_id=:pid"
    keys = [c for c in sorted(columns, key=lambda c: c["pk"]) if c["pk"]]
    if table not in ORDER and table not in BY_TEXT and any(c["type"] != "INTEGER" for c in keys):
        raise LookupError(f"table {table}: its key is text, and the rows layer doesn't know what order its rows are in")
    order = ORDER.get(table) or ", ".join(c["name"] for c in keys) or "rowid"
    rows = db.execute(f"SELECT {_columns(db, table)} FROM {table} WHERE {where} ORDER BY {order}", args)
    return [{column: _value(table, column, value, sealed) for column, value in dict(row).items()} for row in rows]


def _named(db, tables):
    """The accounts the rows name (who made or changed something, whose own it is), members or not any more."""
    out = set()
    for table, rows in tables.items():
        for link in db.execute(f"PRAGMA foreign_key_list({table})"):
            if link["table"] == "users":
                out.update(row[link["from"]] for row in rows if row.get(link["from"]) is not None)
    return sorted(out)


def _content(path, as_json):
    try:
        data = b"".join(crypto.iter_file(path))
        if not as_json:
            return {"base64": base64.b64encode(data).decode("ascii")}
        return json.loads(data)
    except Exception:
        raise ValueError(f"files: {path} can't be opened") from None


def _parts(path):
    """The pictures and stylesheets an HTML record links to, as export.py finds them."""
    try:
        return [os.path.join(os.path.dirname(path), *rel.split("/")) for rel in export._parts(path)]
    except Exception:
        raise ValueError(f"files: {path} can't be opened") from None


def _strings(value):
    """Every text in a value, in the order it is written."""
    if isinstance(value, str):
        yield value
    elif isinstance(value, (dict, list)):
        for item in value.values() if isinstance(value, dict) else value:
            yield from _strings(item)


def _in_order(paths, tables, random):
    """paths by where the tables' rows first mention each (its whole path, or its name), then those none mentions; among
    equals by the path with every random value in it as *. An order that leaves open is refused: no random value may
    decide it."""
    mentioned = {}
    for n, said in enumerate(_strings(tables)):
        mentioned.setdefault(said, n)
    masked = sorted((v for v in random if len(v) >= 8), key=len, reverse=True)   # a shorter one is ordinary text too

    def place(path):
        at = min((mentioned[s] for s in (path, os.path.basename(path)) if s in mentioned), default=len(mentioned) + 10**9)
        plain = os.path.relpath(path, config.DATA_DIR)
        for value in masked:
            plain = plain.replace(value, "*")
        return at, plain
    out = sorted(paths, key=place)
    for a, b in zip(out, out[1:]):
        if place(a) == place(b):
            raise ValueError(f"files: the order of {a} and {b} can't be told without their random names")
    return out


def _files(db, pid, tables, random):
    """[{"path", "content"}], in _in_order's order: the profile's folder, and what is kept for it outside: the watch
    file, the ECG
    samples beside it, cycle.json, the documents and what an HTML one links to. The watch data's JSON is parsed; any
    other file, the ECG samples (.json.gz) among them, is {"base64": its bytes}."""
    documents, top = tables["documents"], prof.profile_dir(pid)
    watch = db.execute("SELECT watch_file FROM profiles WHERE id=?", (pid,)).fetchone()[0]
    cycle = cycle_tracking.path(db, pid)
    paths = {os.path.join(folder, name) for folder, _, names in os.walk(top) for name in names}
    paths |= {p for p in [watch, cycle, *(d["path"] for d in documents)] if p and os.path.isfile(p)}
    if watch:
        waves = os.path.join(os.path.dirname(watch), "ecg")
        paths |= {os.path.join(waves, name) for name in (os.listdir(waves) if os.path.isdir(waves) else ())
                  if name.endswith(".json.gz")}
    paths |= {part for d in documents if d["ext"] in prof.HTML_DOCS and os.path.isfile(d["path"])
              for part in _parts(d["path"])}
    summaries = os.path.join(top, "watch", "")
    ordered = _in_order(paths, tables, random)
    originals = {d["path"] for d in documents}
    originals |= {part for d in documents if d["ext"] in prof.HTML_DOCS and os.path.isfile(d["path"])
                  for part in _parts(d["path"])}
    for path in ordered:
        _sealed(path, path in originals, path == watch, top)
    return [{"path": path, "content": _content(path, (path in (watch, cycle) or path.startswith(summaries))
                                               and path.endswith(".json"))}
            for path in ordered]


def _sealed(path, original, watch, top):
    """Refuse a file that is stored plain: the server seals what it writes, and crypto.iter_file would read a plain one
    all the same, so nothing else would tell. An original document kept outside the profile's folder is as it came."""
    inside = os.path.realpath(path).startswith(os.path.realpath(top) + os.sep)
    if not os.path.isfile(path) or crypto.file_is_encrypted(path) or original and not inside:
        return
    table = "documents" if original else "profiles.watch_file" if watch else "files"
    raise ValueError(f"{table}: {path} is a plain file, which the server should have sealed")


def _owed(db, pid):
    """Whether the app still owes this profile a deletion of cycle records. cycle_tracking reads a note it can't open as
    none, so it is opened here first."""
    where = "meta.cycle_owed"
    if stored := dbm.meta_get(db, cycle_tracking.OWED):
        _parsed(_open(stored, where), where)
    return cycle_tracking.owed(db, pid)


def record(run):
    sealed = {(table, column) for table, _, column in atrest.FIELDS}
    names = set(r[0] for r in run.db.execute("SELECT name FROM sqlite_master WHERE type='table'")) - set(LEFT_OUT)
    args = {"pid": run.pid}
    out = {name: _table(run.db, name, args, sealed) for name in sorted(names - {"users"})}
    out["users"] = _table(run.db, "users", {**args, "named": json.dumps(_named(run.db, out))}, sealed)
    tables = {name: out[name] for name in sorted(out)}
    out = {**tables, "cycle_owed": _owed(run.db, run.pid),
           "files": _files(run.db, run.pid, tables, run.given.values)}
    return out
