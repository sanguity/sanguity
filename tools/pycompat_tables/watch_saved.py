"""watch_saved: two sealed watch.db files, one saved by watch/receiver.py and one by crates/store, each opened here by the
receiver. A line is which (python or rust), the file in base64, and as JSON what the receiver made of it: the moment it
says it was saved at, whether it knows each upload it was made of, its tables and indexes, and its rows. The key is bytes
0 to 31.

The files hold a random nonce and SQLite's version, so they are kept as they are in the table: lines() opens those, and
keep() puts others in their place. The store's is what its test python_opens_what_rust_saved writes to the path that
WATCHDB_KEEP names, and keep() is then given, in the tools folder:
  python3 -c 'import sys; from pycompat_tables import watch_saved; watch_saved.keep(rust=sys.argv[1])' FILE"""
import base64, gzip, json, os

from pycompat_tables import _watch

CRATE = "store"
GZIP = True

TABLE = os.path.join(_watch.ROOT, "crates", "store", "tests", "data", "watch_saved.tsv.gz")
SEED = 1   # the scenario of watch_rows whose uploads both were made of


def uploads():
    draw = _watch.Draw(SEED)
    return [draw.upload() for _ in range(draw.r.randint(3, 9))]


def made():
    """A file the receiver saves, of the uploads in the order drawn"""
    with _watch.receiver() as rx:
        store = rx.Store("")
        for payload in uploads():
            store.ingest(payload, _watch.digest_of(_watch.body_of(payload)))
        store.save()
        with open(store.path, "rb") as f:
            return f.read()


def opened(by, sealed):
    """The table's line of a file"""
    with _watch.receiver() as rx:
        with open(os.path.join(rx.DATA, "watch.db"), "wb") as f:
            f.write(sealed)
        store = rx.Store("")
        if not store.loaded or os.listdir(rx.DATA) != ["watch.db"]:
            raise ValueError(f"the receiver doesn't open the file of {by}")
        rows = _watch.dump(store.db)
        known = [store.ingest(p, _watch.digest_of(_watch.body_of(p))) == "duplicate" for p in uploads()]
        said = {"saved": store.meta("saved"), "known": known, "schema": _watch.schema(store.db), "rows": rows}
        store.summary()   # it works its figures out
    return "\t".join((by, base64.b64encode(sealed).decode("ascii"), json.dumps(said)))


def files():
    """Each file in the table, by who saved it"""
    with gzip.open(TABLE, "rt", encoding="ascii") as f:
        return {by: base64.b64decode(sealed) for by, sealed, _ in (line.split("\t") for line in f)}


def keep(rust):
    """Writes the table anew, with a file the receiver saves now and the store's at the path"""
    with open(rust, "rb") as f:
        both = {"python": made(), "rust": f.read()}
    written = "".join(opened(by, sealed) + "\n" for by, sealed in both.items())
    with open(TABLE, "wb") as f:
        f.write(gzip.compress(written.encode("ascii"), 9, mtime=0))


def lines():
    return [opened(by, sealed) for by, sealed in files().items()]
