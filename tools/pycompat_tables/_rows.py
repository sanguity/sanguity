"""What the tables named rows_ and then something share: 0.4.2's own functions on a database of their own, one step after
the other, with a clock that is set and each secret counted up. A line is a step's name, its arguments and what it gave,
as JSON with the keys sorted; "constraint" where SQLite refuses. Steps that any of them takes:

  sql   a statement, run as it is                                    null
  raw   a table and its rows as they are stored, put in its place    null
  rows  a table: each row, a sealed value as ["sealed", its text]

Every database starts with the profiles 1 "a" and 2 "b" and the accounts 1 "u" and 2 "v", and bytes 0 to 31 as its key."""
import base64, contextlib, json, logging, os, random, sqlite3, subprocess, sys, tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
KEY = bytes(range(32))
NOW = 1_800_000_000


class Counted:
    """In place of crypto's secrets: each token_bytes is the next number"""

    def __init__(self):
        self.n = 0

    def token_bytes(self, size):
        self.n += 1
        return self.n.to_bytes(size, "big")


def made(name, *given):
    """The lines of that table, made in a process of its own: the server reads its settings as it is imported"""
    with tempfile.TemporaryDirectory() as data:
        env = {k: v for k, v in os.environ.items() if not k.startswith(("SANGUITY_", "CONNECTED_", "NOTIFY_"))}
        key = os.path.join(data, "data_key")
        with open(key, "wb") as f:
            f.write(base64.b64encode(KEY) + b"\n")
        os.chmod(key, 0o600)
        env.update(SANGUITY_DATA=os.path.join(data, "data"), SANGUITY_KEY_FILE=key,
                   SANGUITY_BACKUPS=os.path.join(data, "backups"), SANGUITY_RECORDS=os.path.join(data, "records"),
                   PYTHONPATH=os.path.join(ROOT, "tools"), TZ="UTC")
        code = f"from pycompat_tables import _rows, {name} as table; _rows.play(table)"
        ran = subprocess.run([sys.executable, "-c", code, *map(str, given)], env=env, cwd=ROOT, check=True,
                             stdout=subprocess.PIPE, text=True, encoding="ascii")
    return ran.stdout.splitlines()


def play(table):
    """Runs the table's steps(rig, rng) and prints each: with its own seed and number of steps, or the two given"""
    seed, steps = (int(x) for x in sys.argv[1:3] or (1, table.STEPS))
    rig = Rig()
    table.steps(rig, random.Random(seed), steps)
    sys.stdout.write("".join(line + "\n" for line in rig.out))


class Rig:
    """The database, and the steps taken on it"""

    def __init__(self):
        from server import crypto, db as dbm
        logging.disable(logging.CRITICAL)   # what 0.4.2 says of a try that failed, which is the step's own doing
        crypto.secrets = Counted()
        self.now, self.out, self.dbm, self.crypto = NOW, [], dbm, crypto
        dbm.now = lambda: self.now
        dbm.init()
        self.db = dbm.connect()
        self.db.executescript("""INSERT INTO profiles(id, name, created) VALUES(1, 'a', 0), (2, 'b', 0);
                                 INSERT INTO users(id, username, pw_hash, created) VALUES(1, 'u', 'x', 0), (2, 'v', 'x', 0);""")

    def step(self, name, args, run, alone=True):
        """Takes the step, in a transaction of its own where `alone`, writes it down and returns what it gave"""
        try:
            with self.dbm.transaction(self.db) if alone else contextlib.nullcontext():
                gave = run()
        except sqlite3.IntegrityError:
            gave = "constraint"
        self.out.append("\t".join((name, json.dumps(args), json.dumps(gave, sort_keys=True))))
        return gave

    def sql(self, statement):
        def run():
            self.db.execute(statement)
        if self.step("sql", [statement], run) is not None:
            raise ValueError(statement)

    def stored(self, table):
        """(its columns, its rows) as they are stored"""
        rows = self.db.execute(f"SELECT * FROM {table} ORDER BY rowid")
        return [d[0] for d in rows.description], [list(r) for r in rows]

    def raw(self, table, columns, rows):
        def run():
            self.db.execute(f"DELETE FROM {table}")
            marks = ", ".join("?" * len(columns))
            self.db.executemany(f"INSERT INTO {table}({', '.join(columns)}) VALUES({marks})", rows)
        self.step("raw", [table, columns, rows], run)

    def rows(self, table):
        sealed = lambda v: isinstance(v, str) and v.startswith(self.crypto.FIELD)   # noqa: E731
        self.step("rows", [table], lambda: [[["sealed", self.crypto.dec(v)] if sealed(v) else v for v in r]
                                            for r in self.stored(table)[1]])
