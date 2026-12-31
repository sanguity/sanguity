"""A new database and data folder holding only what a recorded rows layer says, for the tests that make something
again from it: server_env before the server is first imported, then fill."""
import base64, json, os

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
RECORDER = os.path.join(ROOT, "tools", "recorder")


def server_env(work):
    """What the server is told of its folders, before it's first imported."""
    at = lambda *parts: os.path.join(work, *parts)   # noqa: E731
    os.environ.update(SANGUITY_DATA=work, SANGUITY_RECORDS=at("records"), SANGUITY_BUILD=at("no-build"),
                      SANGUITY_BACKUPS=at("backups"), SANGUITY_WATCH_FILE=at("watch", "daily.json"),
                      SANGUITY_WATCH_STORE=at("watch"), SANGUITY_WATCH_KEYS=at("watch-keys", "receiver-secrets.json"),
                      SANGUITY_LEGACY_WWW=at("www"), SANGUITY_KEY_FILE=at("keys", "data_key"))
    for name in ("records", "keys"):
        os.makedirs(at(name), exist_ok=True)


def fill(rows, work):
    """A new database and the profile's files holding rows (a rows layer's value, <data> already work). Returns the
    connection and the profile's id. server_env(work) comes first, and still.hold where the clock matters."""
    import record
    from server import atrest, config, crypto, cycle_tracking, db as dbm
    with open(config.KEY_FILE, "wb") as f:
        f.write(base64.b64encode(record.KEY) + b"\n")
    dbm.init()
    crypto.keyring.load()
    db = dbm.connect()
    dbm.meta_set(db, "pepper", crypto.enc(base64.b64encode(record.PEPPER).decode()))
    atrest.load_pepper(db)
    import sys
    sys.path.insert(0, os.path.join(RECORDER, "layers"))
    import rows as layer
    sealed = {(t, c) for t, _, c in atrest.FIELDS}
    db.execute("PRAGMA foreign_keys=OFF")
    rows = dict(rows)
    files, owed = rows.pop("files"), rows.pop("cycle_owed")
    for table, found in rows.items():
        db.execute(f"DELETE FROM {table}")
        for row in found:
            row = dict(row)
            for column, value in row.items():
                if value is None:
                    continue
                if (table, column) in layer.JSON:
                    value = None if value == layer.NULL else value
                    value = json.dumps(value, separators=(",", ":"), ensure_ascii=False)
                row[column] = crypto.enc(value) if (table, column) in sealed else value
            if table == "users":
                row["pw_hash"] = "not recorded"
            db.execute(f"INSERT INTO {table}({', '.join(row)}) VALUES({', '.join('?' * len(row))})", list(row.values()))
    for entry in files:
        path, content = entry["path"], entry["content"]
        os.makedirs(os.path.dirname(path), exist_ok=True)
        if isinstance(content, dict) and list(content) == ["base64"]:
            data = base64.b64decode(content["base64"])
        else:
            data = json.dumps(content, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
        crypto.write_file(path, data)
    pid = rows["profiles"][0]["id"]
    if owed:
        cycle_tracking._set_owed(db, {pid: None})
    return db, pid
