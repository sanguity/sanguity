#!/usr/bin/env python3
"""Writes crates/store/src/schema.sql: the statements that leave an empty database as server/db.py's schema steps do,
for the Rust store to make a new install from. The statements are the ones SQLite keeps in sqlite_master, in the order
the objects were made, and then the id counters the steps leave.

  python3 tools/store_schema.py

Of the rows the steps leave in meta, each marks a repair as owed that a first start runs on the empty database and then
removes, so none is written. A step that leaves any other row stops the tool: the store would have to write it too.
"""
import contextlib, os, sqlite3, sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from server import db as dbm   # noqa: E402

OUT = os.path.join(ROOT, "crates", "store", "src", "schema.sql")
MARKS = {"labitem_keys", "labmaps_scope", "fhir_stamped_keys", "fhir_stamped_copies", "keydocs_moved"}
HEAD = """-- The tables of Sanguity's database, schema version {}, as server/db.py's steps leave them.
-- Written by tools/store_schema.py: run it again rather than editing this.
"""


def text():
    """The file's text"""
    with contextlib.closing(sqlite3.connect(":memory:")) as db:
        for step in dbm.SCHEMA:
            db.executescript(step)
        objects = db.execute("SELECT name, sql FROM sqlite_master WHERE sql IS NOT NULL ORDER BY rowid").fetchall()
        for kind, name in db.execute("SELECT type, name FROM sqlite_master WHERE type='table'").fetchall():
            if name == "sqlite_sequence":
                continue
            rows = db.execute(f'SELECT * FROM "{name}"').fetchall()
            if rows and not (name == "meta" and {k for k, _ in rows} <= MARKS):
                sys.exit(f"A schema step leaves rows in {name} that a new install of the Rust store wouldn't have.")
        counters = db.execute("SELECT name, seq FROM sqlite_sequence ORDER BY rowid").fetchall()
    # (sqlite_sequence is SQLite's own, made with the first table that counts its ids)
    made = [f"{sql};\n" for name, sql in objects if name != "sqlite_sequence"]
    made += [f"INSERT INTO sqlite_sequence(name, seq) VALUES('{name}', {int(seq)});\n" for name, seq in counters]
    return HEAD.format(len(dbm.SCHEMA)) + "\n".join(made)


if __name__ == "__main__":
    with open(OUT, "w", encoding="utf-8", newline="\n") as f:
        f.write(text())
