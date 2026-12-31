"""What holds the clock and randomness still while the reference recorder records, from outside the server: nothing in
server/ knows of it. hold() is for the recorder's own process, child() for the process the server reads a file in
(sandbox.PRELOAD). KNOWN is every use of either in server/: tests/test_recorder_record.py fails on one that isn't
listed here with why it can't change a recording."""
import base64, contextlib, importlib.util, os, random, secrets, uuid

import canon

CHILD = "recorder_still_child"
# drawn from the system, so never the same twice, and no layer has a use for one: they raise instead
UNHELD = ((secrets, "choice"), (secrets, "randbelow"), (secrets, "randbits"), (secrets, "SystemRandom"),
          (random, "SystemRandom"), (uuid, "uuid4"))


class Given:
    """values: every random value given out, in order (bytes as hex). seed(value): what is given out from here on.
    at(instant): where the clock and db.now() stand from here on."""

    def __init__(self, rng, at):
        self.values, self.seed, self.at = [], rng.seed, at

    @contextlib.contextmanager
    def both(self):
        """Yields at(t), which moves db.now() and server.clock.time together for as long as this lasts (at(instant)
        leaves the clock where child()'s module pinned it). After it, each is read as it was before: an upload made
        inside the block moves the case's own clock on (record.STEP), so the time afterwards can be later."""
        from server import clock, db
        held, now, moment = clock.time, db.now, [clock.time()]
        clock.time, db.now = lambda: moment[0], lambda: int(moment[0])
        try:
            yield lambda t: moment.__setitem__(0, t)
        finally:
            clock.time, db.now = held, now


def _refuse(name):
    def refused(*args, **kwargs):
        raise RuntimeError(f"the recorder can't hold {name} still")
    return refused


def hold(instant, seed):
    """From here on this process's secrets.token_* give out values made from seed, what else draws from the system
    raises (UNHELD), and the app's clock (clock.time, and clock.now and today with it) and db.now() stand at instant.
    A row's version (stale.rev) hashes its sealed body, nonce and all, so it is a random value too: each one is among
    the values given out. So is what is hashed from a medicine's random key of one's own ("own:…"): the tag in a
    running-low notification's key (notify._refill_tag) and the UID of its supply's event in a calendar feed
    (calendar._uid). So is a FHIR export's id, a uuid5, made from a key that is or holds a random value
    (fhir_export.Bundle.rid). So is the hash kept of a token given out
    (security.token_hash). The server has to be on the path."""
    from server import clock, db
    # before UNHELD: it imports the web framework, which draws a uuid4 as it loads (not in an older server)
    stale, calendar, notify, fhir, sec = (importlib.import_module(name) if importlib.util.find_spec(name) else None
                                          for name in ("server.stale", "server.calendar", "server.notify",
                                                       "server.fhir_export", "server.security"))
    rng, now = random.Random(seed), [instant]
    draw, given = rng.randbytes, Given(rng, lambda t: now.__setitem__(0, t))

    def give(nbytes, written):
        value = draw(32 if nbytes is None else nbytes)
        given.values.append(written(value))
        return value

    def token_bytes(nbytes=None):
        return give(nbytes, bytes.hex)

    def token_hex(nbytes=None):
        return give(nbytes, bytes.hex).hex()

    def url(value):
        return base64.urlsafe_b64encode(value).rstrip(b"=").decode("ascii")

    def token_urlsafe(nbytes=None):
        return url(give(nbytes, url))

    secrets.token_bytes, secrets.token_hex, secrets.token_urlsafe = token_bytes, token_hex, token_urlsafe
    for module, name in UNHELD:
        setattr(module, name, _refuse(f"{module.__name__}.{name}"))
    clock.time = lambda: now[0]
    db.now = lambda: int(now[0])
    if sec:   # what is kept of a share link's or calendar feed's token
        _noted(given, sec, "token_hash", lambda token: token in given.values)
    if stale:
        _noted(given, stale, "rev", lambda row, more=(): True)
    if calendar:
        _noted(given, calendar, "_uid", lambda secret, pid, ident: ident.startswith("supply|own:"),
               lambda uid: uid.partition("@")[0])
    if notify and hasattr(notify, "_refill_tag"):
        _noted(given, notify, "_refill_tag", lambda db, key: str(key).startswith("own:"))
    if fhir and hasattr(getattr(fhir, "Bundle", None), "rid"):
        _noted(given, fhir.Bundle, "rid", _holding(given))
    return given


def _holding(given):
    """drawn for Bundle.rid: whether what names the record holds one of the values given out."""
    seen = [0, canon.Randoms(())]   # (rebuilt only when there are more: an export makes many thousands of ids)

    def drawn(bundle, rtype, *key):
        if seen[0] != len(given.values):
            seen[:] = len(given.values), canon.Randoms(given.values)
        return len(seen[1].split("|".join(map(str, key)))) > 1
    return drawn


def _noted(given, module, name, drawn, part=lambda value: value):
    """module's function replaced by one that puts what it returns (part of it) among the values given out, each once,
    where drawn says its arguments were made from a random value."""
    made = getattr(module, name)
    seen = [0, set()]   # given.values, which is only added to, as a set: how many of it are in the set

    def noted(*args, **kwargs):
        value = made(*args, **kwargs)
        if drawn(*args, **kwargs):
            seen[1].update(given.values[seen[0]:])
            seen[0] = len(given.values)
            if part(value) not in seen[1]:
                given.values.append(part(value))
        return value
    setattr(module, name, noted)


_MODULE = '''"""Written by tools/recorder/still.py: what holds a process the server runs in still, and hears it."""
import itertools, json, logging, sys, tempfile
from datetime import datetime

INSTANT = {instant!r}
LOGGED = {logged!r}


class _Any(type):
    def __instancecheck__(cls, value):   # a datetime made elsewhere is still one
        return isinstance(value, datetime)


class Fixed(datetime, metaclass=_Any):
    @classmethod
    def now(cls, tz=None):
        return datetime.fromtimestamp(INSTANT, tz)


class _Log(logging.Handler):
    """What is logged, one JSON line each, in a file outside the data folder: what the server catches and only logs."""

    def emit(self, record):
        kind = record.exc_info[0] if record.exc_info else None
        line = {{"logger": record.name, "level": record.levelname, "message": str(record.msg),
                "exception": kind.__name__ if kind else None}}
        with open(LOGGED, "a", encoding="ascii") as f:
            f.write(json.dumps(line) + "\\n")
        if record.levelno >= logging.ERROR and record.exc_info and record.exc_info[1] is not None:
            from server.tracebacks import quiet_traceback   # where it happened, without its words
            print(quiet_traceback(record.exc_info[1]), file=sys.stderr, flush=True)


def _no_network(event, args):
    if event in ("socket.connect", "socket.getaddrinfo", "socket.gethostbyname", "socket.sendto"):
        raise RuntimeError("the recorder reaches no network")


def listen():
    root = logging.getLogger()
    if not any(type(handler) is _Log for handler in root.handlers):
        root.addHandler(_Log(logging.WARNING))


def hold_names():
    """tempfile's names from here on: counted, not drawn."""
    tempfile._name_sequence = ("%08d" % n for n in itertools.count())


def install():
    listen()
    sys.addaudithook(_no_network)
    hold_names()
    from server import clock
    from server.importers import apple_health, pdf_labs
    clock.time = lambda: INSTANT
    apple_health.datetime = Fixed   # its "updated" reads the real clock
    # past the case's own time limit (record.TIME_LIMIT): a busy machine stops the case aloud, never changes what's read
    pdf_labs.TIMEOUT = pdf_labs.DETECT_TIMEOUT = 86_400
'''


def child(folder, instant):
    """(folder, module) for sandbox.PRELOAD: the module written into folder, the instant in it. What is logged where
    it is installed goes to the file <folder>.logged."""
    with open(os.path.join(folder, CHILD + ".py"), "w", encoding="utf-8") as f:
        f.write(_MODULE.format(instant=float(instant), logged=os.path.abspath(folder) + ".logged"))
    return folder, CHILD


# ---------------------------------------------------------------- every use of the clock and of randomness in server/

_DRAWN = "held: hold() replaces secrets.token_*"
_CLOCK = "held: hold() replaces clock.time and db.now"
_UNSEEDED = "not held, and no layer reaches it: a sign-in, a setup code or a recovery phrase"
_ACCOUNTS = "no layer reaches it: signing in, sessions, rate limits and second steps"
_UPKEEP = "no layer reaches it: backups, off-site copies, updates and what's tidied up after a while"
_SETTINGS = "no layer reaches it: the server's own settings and certificate"
_CONNECT = "no layer reaches it: connected sources, sharing links and the watch receiver"


def _known(reason, **files):
    """{"server/<file> <function> <what>": (how many, reason)}; a file's key has __ for /."""
    return {f"server/{name.replace('__', '/')}.py {place}": (n, reason)
            for name, places in files.items() for place, n in places.items()}


KNOWN = {
    **_known(_CLOCK, clock={"time time.time": 1}, db={"now time.time": 1}),
    **_known("only clock.offset's own sum, which only a test's clock.start() reads", clock={"offset time.time": 1}),
    **_known("held: child() replaces it in the process the file is read in, and the recorder in its own",
             importers__apple_health={"_Aggregates.summary datetime.now": 1}),
    **_known(_DRAWN,
             atrest={"load_pepper secrets.token_bytes": 1},
             crypto={"StreamWriter.__init__ secrets.token_bytes": 1, "_seal secrets.token_bytes": 1,
                     "add_key secrets.token_bytes": 1, "make_key_file secrets.token_bytes": 1,
                     "write_file secrets.token_hex": 1},
             cycle_tracking={"delete_all secrets.token_hex": 1, "turn secrets.token_hex": 1},
             demo={"add secrets.token_hex": 1, "reset secrets.token_hex": 1, "start secrets.token_urlsafe": 1},
             docrules={"apply secrets.token_hex": 1},
             edits={"add_batch secrets.token_hex": 1, "add_result_day_batch secrets.token_hex": 1},
             export={"import_archive secrets.token_hex": 1, "restore secrets.token_hex": 2},
             family={"add_own secrets.token_hex": 1},
             insurance={"_write secrets.token_hex": 1},
             journal_photos={"add secrets.token_hex": 1},
             lookmarks={"write secrets.token_hex": 1},
             medications={"add_own secrets.token_hex": 1},
             notify={"_put secrets.token_urlsafe": 1},
             profiles={"index_documents secrets.token_urlsafe": 1},
             uploads={"_new_file secrets.token_hex": 1, "_rmtree secrets.token_hex": 1},
             phone={"on_start secrets.token_urlsafe": 1},
             phone_add={"taken secrets.token_hex": 1},
             phone_backup={"_discard secrets.token_hex": 1, "_keys_part secrets.token_bytes": 1,
                           "_write secrets.token_bytes": 1},
             watch_store={"_aside secrets.token_hex": 1, "_forget_on_phone secrets.token_hex": 3,
                          "_made_room secrets.token_hex": 1, "_put_back secrets.token_hex": 1,
                          "_saved secrets.token_hex": 1, "forget_import secrets.token_hex": 3,
                          "tidy_unsaved secrets.token_hex": 1}),
    **_known("drawn once as the module is imported, to be compared with and never kept",
             security={"<module> secrets.token_urlsafe": 1}),
    **_known("compares two values and draws nothing", main={"_first_still secrets.compare_digest": 1}),
    **_known(_UNSEEDED, accounts={"temp_password secrets.choice": 1}, main={"_setup_code secrets.choice": 1},
             offsite={"positions secrets.SystemRandom": 1}, twofactor={"new_recovery_codes secrets.choice": 1}),
    **_known(_ACCOUNTS,
             oidc={"_Pending.add time.time": 1, "finish time.time": 1, "start secrets.token_urlsafe": 3,
                   "start time.time": 2, "verify time.time": 1},
             passkeys={"_handle secrets.token_bytes": 1},
             security={"Throttle.fail time.time": 1, "Throttle.take time.time": 1, "Throttle.wait time.time": 1,
                       "new_token secrets.token_urlsafe": 1},
             demo_limits={"Limits.__init__ secrets.token_bytes": 1},
             twofactor={"new_secret secrets.token_bytes": 1, "recovery_hash secrets.token_bytes": 1,
                        "verify time.time": 1}),
    **_known("no layer reaches it: how long the reply to a create sent again is kept, in memory",
             once={"_keep time.time": 1, "handle time.time": 1}),
    **_known("under hold() this raises (UNHELD), and no layer makes a phone's export of damaged records; phone.py, whose "
             "cases do, draws it from its seed",
             phone_damage={"Rescue.__init__ secrets.randbelow": 1}),
    **_known("not held by hold(), as no layer asks the phone app's pages; phone.py, which asks them, holds it",
             phone_timeline={"_ready.make date.today": 1}),
    **_known("not held by hold(), as only phone mode reaches them; phone.py holds them",
             phone_undo={"_State.able datetime.now": 1, "_Plan._bared datetime.now": 1}),
    **_known(_UPKEEP,
             phone={"copy_before_update time.time": 1},
             backup={"_extract_checked secrets.token_hex": 1, "_restore datetime.now": 1, "ahead time.time": 1,
                     "clean_leftovers time.time": 1, "new_name datetime.now": 1, "sweep_replaced time.time": 1},
             backup_jobs={"sweep_replaced time.time": 1},
             directory__build={"build date.today": 1},
             directory__update={"_turn time.time": 1},
             offsite={"install_uid secrets.token_hex": 1, "new_phrase secrets.token_bytes": 1},
             offsite_jobs={"test_values time.time": 1, "tested time.time": 1},
             offsite_s3={"Target.__init__ time.time": 1, "Target.test secrets.token_hex": 1,
                         "_lock_headers gmtime": 1, "sign gmtime": 1},
             offsite_webdav={"Target.__init__ secrets.token_hex": 1, "Target.__init__ time.time": 2,
                             "Target._temp_name secrets.token_hex": 1, "Target.test secrets.token_hex": 1},
             routes_offsite={"confirm_phrase time.time": 1, "make_phrase time.time": 1},
             updater={"_write secrets.token_hex": 1, "apply uuid.uuid4": 1}),
    **_known(_SETTINGS,
             routes_settings={"_put_file_back secrets.token_hex": 1},
             server_settings={"certificate time.time": 1, "change time.time": 1, "start time.time": 1,
                              "take_late time.time": 1}),
    **_known("not held by hold(): a start writes it, and no layer records it; phone.py, whose rows do, holds it",
             settings_import={"take time.time": 1}),
    **_known(_CONNECT,
             connections={"Tokens.renew time.time": 1, "Tokens.token time.time": 1, "start secrets.token_urlsafe": 1},
             sharing={"Window.__init__ secrets.token_bytes": 1},
             shl={"describe time.time": 1, "encrypt os.urandom": 1, "fetch time.time": 1},
             smart={"assertion secrets.token_urlsafe": 1, "assertion time.time": 1, "pkce secrets.token_urlsafe": 1},
             watch_keys={"_received time.time": 1, "forget secrets.token_hex": 1, "receiver_wrote time.time": 1,
                         "rotate secrets.token_urlsafe": 1}),
    **_known("real-clock days that no layer reads: the Look page's", look={"_key date.today": 1,
                                                                            "check_day date.today": 1}),
    **_known("held: the names are counted (hold_names() in child()'s module), and no layer writes one out",
             backup={"_check_key tempfile.TemporaryDirectory": 1, "check tempfile.mkdtemp": 1,
                     "create tempfile.TemporaryDirectory": 1},
             directory__update={"run tempfile.mkdtemp": 1},
             ocr={"_temp tempfile.mkstemp": 1, "_tessdata tempfile.mkdtemp": 1},
             offsite={"place tempfile.TemporaryDirectory": 1},
             offsite_jobs={"_work tempfile.mkdtemp": 1},
             offsite_recover={"bring tempfile.mkdtemp": 1},
             sandbox={"nameless tempfile.mkstemp": 1},
             server_settings={"_write tempfile.mkstemp": 1},
             uploads={"plain_folder tempfile.mkdtemp": 1}),
    **_known("writes out a time it is given; no layer reaches it",
             offsite_s3={"_lock_headers time.strftime": 1, "sign time.strftime": 1}),
    **_known("shuffles a diagnostic report's lines; no layer makes one", diagnostic={"_profiles random.SystemRandom": 1}),
    **_known("no layer reaches it: the sender's; a layer calls _dose_times with its own days",
             notify={"due_doses time.time": 1, "due_refills time.time": 1}),
    **_known("a schema step's: it fills old rows, and the recorder's database is new",
             db={"<module> 'now'": 1}),
    **_known("SQLite's own: the profile's uid, which the recorder overwrites", db={"<module> randomblob(": 1}),
}
