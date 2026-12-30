"""What each start-up repair made of this start, read through <module>.repair_state(db): {"owed": work not tried yet,
"left": how many things were tried and can't be read or written}. Every start tries what was left again. Kept in memory
only, by the database's file: names of repairs and of rows, never what a row holds."""
_tried = {}   # (database file, repair) -> (owed, what was left)


def _at(db, name):
    return db.execute("PRAGMA database_list").fetchone()[2], name


def tried(db, name, left=(), owed=False):
    """This start ran repair name: left, a label for each thing it couldn't read or write."""
    _tried[_at(db, name)] = (owed, frozenset(left))


def was_tried(db, name):
    return _at(db, name) in _tried


def left(db, name):
    """The labels of what this start's last run of repair name left; none before it ran."""
    return _tried.get(_at(db, name), (False, frozenset()))[1]


def forget():
    """(tests) As a new process: nothing tried."""
    _tried.clear()


def state(db, untried):
    """untried {repair: a function saying whether it has work, asked while this start hasn't run it} -> the state of
    those repairs together; a thing two of them left is counted once."""
    owed, left = False, set()
    for name, waiting in untried.items():
        got = _tried.get(_at(db, name))
        if got is None:
            owed = owed or bool(waiting())
        else:
            owed, left = owed or got[0], left | got[1]
    return {"owed": owed, "left": len(left)}
