"""folder/<name>: whole data folders, for the folder layer (layers/folder.py), which builds each in a folder and
processes of its own; the case's own profile stays empty. Made-up data only.

new            a new install after its first start
old-<version>  each packed old install (tests/fixtures/old-installs/), settled by one start
full           a folder with every sealed column written by the server's own functions, then a row in every table
restores       that folder's backup restored over each kind of database a restore can find today
stops          a restore stopped after each step it notes, and put back"""
from datetime import datetime, timezone

from record import Case

AT = datetime(2026, 11, 15, 12, tzinfo=timezone.utc).timestamp()
OLD = ("0.2.0", "0.2.1", "0.3.0", "0.3.7", "0.4.0")


def cases(fixtures):
    def case(name):
        def load(run):
            run.folder_case = {"name": name, "fixtures": fixtures}
        return Case(f"folder/{name}", "UTC", AT, load)
    return [case(name) for name in ("new", *(f"old-{v}" for v in OLD), "full", "restores", "stops")]
