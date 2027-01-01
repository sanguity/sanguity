"""What the tables records_money and records_tax share: the server's own cost rules over an in-memory database of a
profile's rows, unsealed, and made-up records. A row's version is "rev-<id>"."""
import contextlib, json, os, sqlite3, sys

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
PEPPER = bytes(range(32))
TABLES = ("cost_plans", "cost_bills", "claim_appeals", "insurance_plans")
PAYEES = ["Fictivale Clinic", "Fictivale Family Clinic", "Dr. Made Up", "MADE UP PHARMACY #12", "Example Imaging",
          "Examplecare Health Plan", "The Clinic", "Fictivale", "Zorb Dental Group", "Dr. Ex Ample, MD", "", "12345",
          "Im\u017fging Center", "\u0130nstitute of Examples"]
DAYS = ["2025-12-30", "2026-01-02", "2026-01-03", "2026-01-05", "2026-01-06", "2026-01-09", "2026-02-20", "2026-07-02",
        "2026-07-03", "2026-12-31", "2027-01-04"]
AMOUNTS = [25, 25.0, 25.5, 30, 40.0, 55.01, 80, 100, 12.345, 2.675]


def modules():
    if ROOT not in sys.path:
        sys.path.insert(0, ROOT)
    from server import appeals, costplan, edits, insurance, lookmarks, oop, security, stale, taxreport
    return appeals, costplan, edits, insurance, lookmarks, oop, security, stale, taxreport


@contextlib.contextmanager
def told():
    """The made-up pepper, and versions that don't hang on how a row is sealed"""
    security, stale = modules()[6], modules()[7]
    was, rev = security._pepper, stale.rev
    security.set_pepper(PEPPER)
    stale.rev = lambda r: f"rev-{r['id']}"
    try:
        yield
    finally:
        security.set_pepper(was)
        stale.rev = rev


class Db:
    """The tables the cost rules read. `rows`: {table: [[id, body, ...]]}; each row's own columns follow."""

    def __init__(self, rows=None, marks=(), looked=()):
        self.db = sqlite3.connect(":memory:")
        self.db.row_factory = sqlite3.Row
        for table in TABLES:
            self.db.execute(f"CREATE TABLE {table}(id INTEGER PRIMARY KEY, profile_id INTEGER, kind TEXT, body TEXT,"
                            " front TEXT, front_type TEXT, back TEXT, back_type TEXT, created_name TEXT,"
                            " created INTEGER, changed_name TEXT, changed INTEGER)")
        self.db.execute("CREATE TABLE cost_marks(id INTEGER PRIMARY KEY, profile_id INTEGER, target_key TEXT,"
                        " value TEXT)")
        self.db.execute("CREATE TABLE look_marks(id INTEGER PRIMARY KEY, profile_id INTEGER, kind TEXT, target TEXT,"
                        " value TEXT, created INTEGER, created_by INTEGER)")
        self.db.execute("CREATE TABLE events(id INTEGER PRIMARY KEY, profile_id INTEGER, cost TEXT)")
        self.db.execute("CREATE TABLE documents(id TEXT PRIMARY KEY, profile_id INTEGER, path TEXT, ext TEXT)")
        for table, held in (rows or {}).items():
            for row in held:
                i, body, name, created, changed, changed_name = row[:6]
                files = row[6:] or [None] * 4
                self.db.execute(f"INSERT INTO {table} VALUES(?,1,?,?,?,?,?,?,?,?,?,?)",
                                (i, table, json.dumps(body), *files, name, created, changed_name, changed))
        for n, (key, value) in enumerate(marks, 1):
            self.db.execute("INSERT INTO cost_marks VALUES(?,1,?,?)", (n, key, json.dumps(value)))
        for n, target in enumerate(looked, 1):
            self.db.execute("INSERT INTO look_marks VALUES(?,1,'not_same_visit',?,'{}',0,NULL)", (n, target))

    def execute(self, sql, args=()):
        return self.db.execute(sql, args)


def stored(chance, i, body):
    """A stored row of the person's own"""
    changed = chance.choice([None, None, 1700000500])
    return [i, body, "sam", 1700000000 + i, changed, None if changed is None else "alex"]
