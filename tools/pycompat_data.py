#!/usr/bin/env python3
"""Writes down exactly what Python does, so that the Rust in crates/ can be held to it: one table a file,
crates/<crate>/tests/data/<name>.tsv, which that crate's test reads. Run it from anywhere, with the table's name:

  python3 tools/pycompat_data.py float_repr

Each table is a module, tools/pycompat_tables/<name>.py (one whose name starts with _ is what tables share, and no
table), with:

  CRATE      the folder in crates/ whose test reads it
  lines()    the table's lines, ASCII, without their line ends
  UNICODE    only for a table that depends on Python's Unicode: the unicodedata.unidata_version that writes it. With
             another, nothing is written (exit 2), and the table's test is skipped, or fails where SANGUITY_TABLES=1
  GZIP       only for a large table: true, and it is written packed, as <name>.tsv.gz. Its test compares the lines
             unpacked, as the packed bytes depend on the machine's zlib

A table is the same byte for byte whichever Python (3.11 or later, with its Unicode where the table names one) and
machine writes it: fixed values and a seeded random, lines ending in a line feed. Commit what it writes;
tests/test_table_<name>.py fails if the committed file and the tool disagree."""
import gzip, importlib, os, pkgutil, sys, unicodedata, unittest

import pycompat_tables

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def names():
    """Every table's name, sorted"""
    return sorted(m.name for m in pkgutil.iter_modules(pycompat_tables.__path__) if not m.name.startswith("_"))


def table(name):
    return importlib.import_module("pycompat_tables." + name)


def wrong_unicode(name):
    """Why this Python can't write the table, or None if it can"""
    wanted = getattr(table(name), "UNICODE", None)
    if wanted in (None, unicodedata.unidata_version):
        return None
    return f"{name} needs the Python with Unicode {wanted}, and this one has {unicodedata.unidata_version}"


def require(name):
    """For a table's test: skips it where this Python can't write the table, or fails it where SANGUITY_TABLES=1, as
    CI sets it, so that no table goes unchecked there"""
    why = wrong_unicode(name)
    if why is None:
        return
    if os.environ.get("SANGUITY_TABLES") == "1":
        raise AssertionError(why)
    raise unittest.SkipTest(why)   # weakened: only outside CI, where the Python's Unicode can't write this table


def path(name, root=ROOT):
    ending = ".tsv.gz" if getattr(table(name), "GZIP", False) else ".tsv"
    return os.path.join(root, "crates", table(name).CRATE, "tests", "data", name + ending)


def data(name):
    """The table's file, as bytes"""
    return "".join(line + "\n" for line in table(name).lines()).encode("ascii")


def main(args, root=ROOT):
    if len(args) != 1 or args[0] not in names():
        print(f"usage: python3 tools/pycompat_data.py TABLE, one of: {', '.join(names())}", file=sys.stderr)
        return 2
    why = wrong_unicode(args[0])
    if why:
        print(why, file=sys.stderr)
        return 2
    written, target = data(args[0]), path(args[0], root)   # made first: a table that fails leaves the old file
    if target.endswith(".gz"):
        written = gzip.compress(written, 9, mtime=0)   # (no time stamp: the same lines pack the same)
    os.makedirs(os.path.dirname(target), exist_ok=True)
    with open(target, "wb") as f:
        f.write(written)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
