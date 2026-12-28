"""Whether a row of the database is still the one it was: its columns opened (opened: those atrest.FIELDS seals), and a
short print of what they say (of), the same whatever key the row is sealed under and whatever changed in the columns a
caller leaves out."""
import hashlib, json

from . import atrest, crypto


def sealed(table):
    """The columns of table that are encrypted."""
    return {col for t, _, col in atrest.FIELDS if t == table}


def opened(table, row):
    """row (its columns by name) with those encrypted read."""
    cols = sealed(table)
    return {k: crypto.dec(v) if k in cols and v is not None else v for k, v in row.items()}


def of(row, loose=()):
    """The print of row (opened), but for its columns in loose."""
    said = {k: v for k, v in row.items() if k not in loose}
    return hashlib.sha256(json.dumps(said, sort_keys=True).encode("utf-8", "surrogatepass")).hexdigest()
