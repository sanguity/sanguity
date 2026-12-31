#!/usr/bin/env python3
"""crates/store/src/schema.sql, the tables of a new install of the Rust store, is what tools/store_schema.py writes from
server/db.py's schema steps, and running it makes what the steps make.

  python3 tests/test_store_schema.py
"""
import contextlib, os, sqlite3, sys, unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "tools"))
import store_schema   # noqa: E402
from server import db as dbm   # noqa: E402

WRITTEN = os.path.join(ROOT, "crates", "store", "src", "schema.sql")
OBJECTS = "SELECT type, name, tbl_name, sql FROM sqlite_master ORDER BY type, name"
COLUMNS = ("SELECT m.name, x.* FROM sqlite_master m, pragma_table_xinfo(m.name) x WHERE m.type='table' "
           "ORDER BY m.name, x.cid")


def written():
    with open(WRITTEN, encoding="utf-8", newline="") as f:
        return f.read()


class Schema(unittest.TestCase):
    def test_schema_sql_is_what_the_tool_writes(self):
        self.assertEqual(written(), store_schema.text(), "run python3 tools/store_schema.py")

    def test_it_makes_what_the_steps_make(self):
        with contextlib.closing(sqlite3.connect(":memory:")) as steps, \
                contextlib.closing(sqlite3.connect(":memory:")) as once:
            for step in dbm.SCHEMA:
                steps.executescript(step)
            once.executescript(written())
            for query in (OBJECTS, COLUMNS, "SELECT name, seq FROM sqlite_sequence ORDER BY name"):
                self.assertEqual(once.execute(query).fetchall(), steps.execute(query).fetchall())
            # a new install's marks are the store's to write, not the schema's
            self.assertEqual(once.execute("SELECT * FROM meta").fetchall(), [])

    def test_a_step_that_leaves_rows_it_does_not_know_stops_it(self):
        for step in ("INSERT INTO meta(k, v) VALUES('another', '1');",
                     "INSERT INTO settings(key, value, changed) VALUES('k', '1', 0);"):
            with self.subTest(step), mock.patch.object(dbm, "SCHEMA", [*dbm.SCHEMA, step]):
                with self.assertRaises(SystemExit):
                    store_schema.text()


if __name__ == "__main__":
    unittest.main()
