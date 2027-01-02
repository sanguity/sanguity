"""Around a restore (backup.restore, run with the app stopped, as server.manage does): the activity line, what is kept of
today's access, the cycle records today's tracking doesn't keep and what is still owed of deleting them, and the
settings that come back, with today's database there and with none."""
import contextlib, datetime, errno, importlib.util, os, types

HERE = os.path.dirname(os.path.abspath(__file__))
_spec = importlib.util.spec_from_file_location("recorder_acts_cycle_steps", os.path.join(HERE, "acts_cycle.py"))
cycle = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(cycle)
imports = cycle.imports

MODULES = ()   # backup.py's refusals: folder/restores, which also covers who may get in (access)
ROUTES = ()
UNREACHED = {}
AT = datetime.datetime(2026, 11, 15, 12, tzinfo=datetime.timezone.utc).timestamp()


def cases(fixtures):
    return []   # record.py's cases: none of these is one


NAME = "sanguity-backup-20261115-110000.tar.gz"


@contextlib.contextmanager
def held():
    """backup's own clock, which names the folder a restore moves today's data to, at AT."""
    from server import backup as made

    class Held(datetime.datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime.datetime.fromtimestamp(AT, tz)
    shim = types.SimpleNamespace(datetime=Held, timedelta=datetime.timedelta, timezone=datetime.timezone, date=datetime.date)
    with imports.replaced(made, "datetime", shim):
        yield


def backup(s):
    """A backup of the data folder as it is, written where nothing is recorded -> its path."""
    from server import backup as made
    folder = os.path.join(s.work_dir, "tmp", "backups")
    return s.step("backup", lambda db: made.create(dest=folder, name=NAME))


def restore(s, archive):
    """The app stopped, the backup restored over the data folder, the app's database opened again; what the restore
    says of who may get in and of the settings is kept beside the step."""
    from server import backup as made, db as dbm
    said = {}

    def run(db):
        db.close()
        with held():
            manifest, aside = made.restore(archive)
        s.db = dbm.connect()
        said.update(access=manifest["access"], unsealed=manifest["unsealed"], aside=aside and os.path.basename(aside))
    s.step("restore", run)
    imports.note(s, restored=said)


def signed_in(s):
    """Everyone was signed out: the old sign-in is refused, then each signs in again."""
    from acts import NAMES, PEOPLE, _sign_in
    s.ask("owner", "GET", "imports", want=401)

    def run(db):
        for who in PEOPLE:
            s._cookies[who] = _sign_in(s.loop, s.app, NAMES.get(who, who))
    s.step("sign_in", run)


def server_setting(s, name):
    """One of the server's settings saved (instance.name), as its page does."""
    from server import db as dbm, settings
    imports.note(s, setting={"instance.name": name})

    def put(db):
        with dbm.transaction(db):
            settings.put(db, "instance.name", name)
    s.step("setting", put)


def settle(s):
    """Records, a saved export with cycle records, a setting of the profile's and one of the server's."""
    cycle.mounted(s)
    cycle.turn(s, True)
    jid = cycle.reviewed(s, cycle.export("2026-10-01"))
    imports.confirm(s, jid)
    s.ask("owner", "PUT", "settings/labNicknames", {"value": {"Made marker": "One"}})
    server_setting(s, "Made install")


def later(s):
    s.clock(AT + 86400)
    s.ask("owner", "PUT", "settings/labNicknames", {"value": {"Made marker": "Two"}})
    server_setting(s, "Made install, renamed")


def look(s):
    s.ask("owner", "GET", "cycle")
    s.ask("owner", "GET", "imports")
    s.ask("owner", "GET", "settings")


def _connection(db, pid, source):
    from server import crypto
    db.execute("INSERT INTO connections(profile_id, source, issuer, fhir_base, state, secret, created) VALUES(?, ?, ?, ?, "
               "'active', ?, ?)", (pid, source, "https://made.example", "https://made.example/r4", crypto.enc("{}"), int(AT)))


def _built(s, text, at):
    from server import config
    os.makedirs(os.path.join(config.DATA_DIR, "build"), exist_ok=True)
    path = os.path.join(config.DATA_DIR, "build", "made.txt")
    with open(path, "w") as f:
        f.write(text)
    os.utime(path, (at, at))


def access(s):
    """Before the first step: two more accounts, another profile one of them sees, a connected source and a build file
    -> their ids."""
    from server import accounts, profiles
    from server import db as dbm
    spare = accounts.create(s.db, "spare", password="a made up passphrase one")[0]
    other = accounts.create(s.db, "other", password="a made up passphrase two")[0]
    second = profiles.create_profile(s.db, "Another", other)
    s.db.execute("INSERT INTO memberships(user_id, profile_id, role) VALUES(?, ?, 'viewer')", (spare, second))
    _connection(s.db, s.pid, "first")
    dbm.meta_set(s.db, "offsite.uid", "made-install-one")
    _built(s, "as backed up", AT - 500)
    return spare, other, second


def changed_since(s, spare, other, second):
    """An account removed, a password changed, the two-factor rule lifted, another connected source, and the other
    profile's number now another person's."""
    from server import accounts
    from server import db as dbm
    imports.note(s, changed=["the spare account removed", "the other's password", "require_2fa lifted", "a second source",
                             "offsite.uid", "the second profile another's", "build/made.txt"])

    def run(db):
        accounts.remove(db, spare)
        accounts.set_temp_password(db, other, pw="a made up passphrase three")
        with dbm.transaction(db):
            dbm.meta_set(db, "require_2fa", None)
            dbm.meta_set(db, "offsite.uid", "made-install-two")
            _connection(db, s.pid, "second")
            db.execute("UPDATE profiles SET uid=? WHERE id=?", ("another-person", second))
        _built(s, "as of today", AT - 100)
    s.step("access.changed", run)


def kept(s):
    """Tracking turned off since the backup: today's access and tracking stay, and what the backup brings back of the
    cycle records goes."""
    from server import config
    from server import db as dbm
    ids = access(s)
    settle(s)
    imports.note(s, rule={"require_2fa": "1"})
    s.step("rule", lambda db: dbm.meta_set(db, "require_2fa", "1"))   # the rule as the backup holds it, then lifted
    archive = backup(s)
    changed_since(s, *ids)   # the rule lifted, before anything else is asked
    later(s)
    cycle.turn(s, False)
    restore(s, archive)
    built = os.path.join(config.DATA_DIR, "build", "made.txt")
    imports.note(s, build_file={"modified": int(os.path.getmtime(built))})   # the backup's own time
    signed_in(s)
    imports.start(s)
    look(s)


def owed(s):
    """The same with no room to write the export again: owed until a start that has it."""
    from server import uploads
    settle(s)
    archive = backup(s)

    def refuse(*a, **k):
        raise OSError(errno.ENOSPC, "made up")
    imports.note(s, fault="disk.rewrite", on=True)
    with imports.replaced(uploads, "rewrite", refuse), imports.replaced(uploads, "rewrite_file", refuse):
        cycle.turn(s, False)   # what the restore sets aside still holds them
        restore(s, archive)
        signed_in(s)
        s.ask("owner", "GET", "cycle")
        imports.start(s)   # what the restore set aside is owed too
    imports.note(s, fault="disk.rewrite", on=False)
    imports.start(s)
    s.ask("owner", "GET", "cycle")


def empty(s):
    """No database here: the backup's is taken as it is, its settings and its accounts with it."""
    from server import backup as made, config, db as dbm
    settle(s)
    archive = backup(s)
    said = {}

    def run(db):
        db.close()
        for end in ("", "-wal", "-shm"):
            if os.path.exists(config.DB_PATH + end):
                os.remove(config.DB_PATH + end)
        with held():
            manifest, aside = made.restore(archive)
        s.db = dbm.connect()
        said.update(access=manifest["access"], unsealed=manifest["unsealed"], aside=aside and os.path.basename(aside))
    s.step("restore.no-database", run)
    imports.note(s, restored=said)
    signed_in(s)
    look(s)


def acts_cases():
    return [("acts/kept", "UTC", AT, kept), ("acts/owed", "UTC", AT, owed), ("acts/empty", "UTC", AT, empty)]
