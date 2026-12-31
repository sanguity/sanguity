"""Sanguity API. Every route that touches health data checks the caller's role on that profile.

Roles on a profile:  owner (view, import/edit, share, delete) · editor (view, import/edit) · viewer (view).
Admin is an account flag for managing accounts only; it gives no access to anyone's records.
"""
import contextlib, errno, functools, hashlib, ipaddress, json, logging, math, os, re, secrets, sqlite3, string, sys, threading, time, urllib.parse
from contextlib import asynccontextmanager
from typing import Literal, Optional

from fastapi import Depends, FastAPI, HTTPException, Request, Response
from fastapi.concurrency import run_in_threadpool
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from pydantic import BaseModel
from starlette.requests import ClientDisconnect

from .tracebacks import places, quiet_traceback   # noqa: F401 (main.quiet_traceback, as before)
from . import accounts, activity, alerts, atrest, bidi, backup, backup_jobs, calendar, clock, config, crypto, cycle_tracking, db as dbm, demo, demo_limits, demo_reset, diagnostic, doccat, documents, edits, export, fhir_export, general, hrzones, https_guard, jobs, medications, milestones, nesting, notify, ocr, offsite_jobs, oidc, once, passkeys, phone, phone_add, phone_words, profiles as prof, records, route_policy, said, security as sec, server_settings as restart_settings, settings, sync, twofactor, units, updater, uploads, watch_keys, watch_store

log = logging.getLogger("sanguity")
# security events (sign-ins, refused second steps and access): one JSON line each on the app's output, so
# `docker compose logs app` shows them. Never a password, code or token; a username only when it names an account
# (a name typed at sign-in that matches none might be a password typed into the wrong field).
audit = logging.getLogger("sanguity.security")
if not audit.handlers:
    _h = logging.StreamHandler(sys.stdout)
    _h.setFormatter(logging.Formatter("%(message)s"))
    audit.addHandler(_h)
    audit.setLevel(logging.INFO)
    audit.propagate = False


class QuietTracebacks(logging.Filter):
    """Logs a record's exception with quiet_traceback instead of the full one (ASVS 7.1.2): on the "sanguity" loggers
    (failed imports, pulls and backups) and on uvicorn's error log (an error in a request). Before that, an error is
    noted in the diagnostic report's recent errors (#1118, diagnostic.ERRORS, memory only): its class, route template
    or thread and server/ frames, never its message. On a phone it's tracebacks.places, which holds no path of it."""
    def filter(self, record):
        try:
            diagnostic.note_error(record)
        except Exception:   # weakened: by design (#1118): a filter that raises loses the log line it was handling; the error is only not noted
            pass
        if record.exc_info and record.exc_info[1] is not None:
            said = places if config.PHONE else quiet_traceback
            record.exc_text, record.exc_info = said(record.exc_info[1]), None
        return True


if not log.handlers:   # in place of Python's last-resort handler: the same stderr and plain format, quieter
    _h = logging.StreamHandler()
    _h.setFormatter(logging.Formatter("%(message)s"))
    log.addHandler(_h)
# (#1118) on every handler "sanguity" has, one set up before this too: each quiet, and each error noted in the ring
for _h in log.handlers:
    if not any(isinstance(f, QuietTracebacks) for f in _h.filters):
        _h.addFilter(QuietTracebacks())
logging.getLogger("uvicorn.error").addFilter(QuietTracebacks())
# (#1159) the app's own log at Info, Debug or Trace (LOG_LEVEL, Logging's, applied after a restart). Debug adds each request's method,
# route (its pattern, /api/profiles/{pid}/labs, never the path itself, which can name a lab) and status; Trace also the
# names of its query fields (never their values) and each outside contact's host (outside.py). Never a record's
# contents, a name, a value typed in or a secret, at any level: tests/test_server_settings.py checks it at Trace.
TRACE = 5
logging.addLevelName(TRACE, "TRACE")
LOG_LEVELS = {"info": logging.INFO, "debug": logging.DEBUG, "trace": TRACE}


def set_log_level(level=None):
    log.setLevel(LOG_LEVELS.get(level or restart_settings.value("LOG_LEVEL"), logging.INFO))


set_log_level()
RANK = {"viewer": 1, "editor": 2, "owner": 3}
WWW = config.www_path()   # the page's files: www/ beside server/, else the released image's or a checkout install's (#1159, #1195)


# ---------------------------------------------------------------- startup

def _setup_code(db):
    """While no account exists, the first one is created in the browser with a one-time code from the logs."""
    if db.execute("SELECT 1 FROM users LIMIT 1").fetchone():
        accounts.forget_setup_code(db)
        return
    alphabet = string.ascii_uppercase.translate(str.maketrans("", "", "IO")) + "23456789"
    code = "-".join("".join(secrets.choice(alphabet) for _ in range(4)) for _ in range(3))
    dbm.meta_set(db, "setup_code", sec.token_hash(code))
    fd = os.open(config.SETUP_CODE_FILE + ".tmp", os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:   # readable only by the app's own user, like its database
        f.write(code + "\n")
    os.replace(config.SETUP_CODE_FILE + ".tmp", config.SETUP_CODE_FILE)
    bar = "=" * 64
    print(f"\n{bar}\n  Finish setting up Sanguity in your browser.\n  Setup code: {code}\n"
          f"  (also in {config.SETUP_CODE_FILE}; a new code is made each time the app starts until the\n"
          f"  first account exists)\n{bar}\n", flush=True)


def say_settings():
    """What the start says about the server's settings: saved values left out (#1006), and a container's variable left
    out (#999)."""
    if config.saved_ignored():   # the way back in when a saved value locked everyone out
        print("SANGUITY_SAVED_SETTINGS=off: the server's settings saved in the app are left out, each its default. Change "
              "the one that needs it under Settings → Install, then take SANGUITY_SAVED_SETTINGS out and start the app "
              "again.", flush=True)
    for name, text in config.unreadable():   # left out, as if it weren't set: said, as nothing else would
        print(f"{name} in the environment ({text[:40]!r}) isn't a number it can be, so it's left out: the default is "
              "used instead.", flush=True)


def background_workers() -> list:
    """The worker modules the app runs (each with start() and stop()), in start order; stopped in reverse."""
    if config.DEMO:   # (#1176) in demo mode only jobs, OCR and the nightly reset: nothing there contacts anyone
        return [jobs, ocr, demo_reset]
    if config.PHONE:   # inside the phone app only imports and documents' words: nothing there contacts anyone
        return [jobs, phone_words]
    from .directory import update as directory_update
    return [jobs,
            sync,   # connected sources' scheduled pulls (#91)
            backup_jobs,   # Back up now, scheduled backups and checks (#200)
            updater,   # (#1598) the one-click update's watcher: the backup before it, its timeouts, finishing it
            offsite_jobs,   # off-site copies: sent, listed, pruned and checked (#156)
            notify,   # notifications to the install's own server, once one is set and someone turns them on (#1130)
            directory_update,   # the provider directory's lists, when an admin asks and weekly if turned on (#992)
            ocr]   # scanned documents' text, for finding them (#1129)


@phone.quiet_start
@asynccontextmanager
async def lifespan(app):
    if config.PHONE:
        phone_add.clear()   # before anything can stop the start: plain copies of files being added when the last one ended
        from . import phone_documents   # and the plain copy of a document that was made for the save sheet
        phone_documents.clear()
        from . import phone_damage, phone_export, phone_more
        phone_export.clear()   # and an export that was being made or handed over, plain too
        phone_more.begins()   # its notices are this opening's, also of what the check below finds
        phone.check_install()   # first, before the data folder is touched: not with demo mode, nor on anyone else's data
        phone.mend_indexes()   # what the database says may be gone by to delete anything only if phone.may_clear says so
        phone.clean_up(phone_damage.copies_left)   # a removed profile's, where they had to stay
        phone.copy_before_update()   # an older database, before its schema steps
        from . import phone_backup   # whether anything's newer than the last backup, asked before the start's own changes
        phone.clean_up(phone_backup.start_begins)
    may, step = phone.may_clear, phone.step   # (on a phone a step that damage stops is passed over, and then nothing is cleared)
    atrest.keep_private()   # readable only by the app's own user, what it makes and what's there (umask 077, #935)
    say_settings()
    if config.DEMO:
        # (#1176) first, before the data folder is touched: no proxy trusting everyone (the limits count addresses),
        # and nginx mustn't serve pages around the policy; (#1339) and no sharing port
        demo.check_proxies(restart_settings.value("FORWARDED_ALLOW_IPS"), os.environ.get("FORWARDED_ALLOW_IPS", ""))
        demo.check_serving(SERVES_PAGES)
        demo.check_sharing(restart_settings.value("SHARING_PORT"), os.environ.get("SHARING_PORT", ""))   # (#1339)
    with backup.app_running_lock():   # held while the app runs, so a restore can tell and refuse
        backup.refuse_unfinished()   # a restore stopped part-way: before a database is made where today's was moved aside
        dbm.init()
        db = dbm.connect()
        try:
            if config.DEMO:
                demo.check_install(db)   # (#1176) before anything else: demo mode only on an install that holds nothing but the demo
            from . import ready   # whether this install is ready for 0.5.0: not known while the repairs below run
            if not config.PHONE:   # (how ready this install is for 0.5.0: a server's alone)
                step(ready.begin, db)
            step(prof.check_folders, db)   # (#1215) stops here, first, if profiles/ has folders this database never gave out
            atrest.check_key(db)   # stops here, saying why, if the key is missing or wrong
            atrest.load_pepper(db)
            if config.PHONE:
                phone_damage.empty_log(db)   # what a removed profile left there while something still read it
            step(phone.follow_folder, db)   # in phone mode, before anything looks for the files the database names
            # (#1158) once, on the first start of this version: what the environment set, into the settings file (the
            # restart ones: python -m server did it as it started, else here); then a change there is only warned about
            restart_settings.take_late()
            from . import settings_import
            step(settings_import.take, db)
            if (gone := phone.clean_up(lambda: prof.sweep(db))):   # what a profile's deletion stopped part-way left (#932)
                print(f"Removed {gone} folder(s) of deleted profiles that a stop part-way left.", flush=True)
            sealed = step(atrest.seal_everything, db, True) or {"files": 0, "fields": 0}   # (activity data it can't read stops no start)
            if (left := atrest.repair_state(db)["left"]):
                print(f"{left} stored value(s) or file(s) can't be opened, damaged or without the key they were written with: "
                      "left as they are, and tried again at the next start.", flush=True)
            step(records.backfill_key_hashes, db)   # source keys' hashes for rows from before schema version 13
            if (rekeyed := step(records.rekey_stamped, db)):   # keyed by a meta.source stamped per write, before #1022 (version 44)
                print(f"Keyed {rekeyed} record(s) from a FHIR server that stamps each write by the server itself, as they "
                      "are now, so a change at the source updates them in place.", flush=True)
            if may():   # (it deletes the copies)
                step(lambda: records.merge_copies(db))   # the copies #1022's bug made, which the keying left sharing one key (#1068)
            if (rekeyed := step(medications.rekey_old, db)):   # (#1191) medication marks kept by a key from before
                print(f"Keyed the medication reminders, doses and changes of {rekeyed} profile(s) as their medications are "
                      "grouped now (Vitamin B12 apart from B6, a combination apart from its first drug).", flush=True)
            from . import labmap   # lab-name matches reviews made before schema version 41: their profile's own (#927)
            step(labmap.scope_old, db)
            if (given := step(sync.backfill_keys, db)):   # a lab event's rows' own records, from before #885 (schema version 40)
                print(f"Gave {given} lab event(s) a connected source saved before the rows' own records were kept "
                      "theirs, from what the source has sent.", flush=True)
            if sealed["files"] or sealed["fields"]:
                print(f"Encrypted {sealed['files']} files and {sealed['fields']} database fields that weren't yet.", flush=True)
            if may() and (moved := step(prof.migrate_files, db)):   # (it deletes each file once its records are in)
                print(f"Moved the records of {moved} profile(s) into the database.", flush=True)
            if (gone := phone.clean_up(lambda: prof.sweep_imported(db), may())):
                # exports server.manage import loaded: no import's any more (#945), or what one loaded before #918 kept (#948)
                print(f"Removed {gone} folder(s) and file(s) of exports loaded with server.manage import that are no longer "
                      "kept: what no import is loaded from any more, and their activity logs and cycle records.", flush=True)
            # (#812) once: a one-sided range's edge for results imported before #780; after migrate_files, which loads a
            # data.json from before schema version 10 into the tables, so its results get theirs too (#1736)
            step(lambda: records.backfill_edges(db))
            if may() and (moved := step(settings.migrate_files, db, prof.profile_dir)):
                print(f"Moved the settings.json of {moved} profile(s) into the database; settings are changed in the app now "
                      "(Settings, and each profile's page), and each file was deleted.", flush=True)
            if may() and (kept := step(watch_store.migrate, db)):   # (it deletes the files of imports the database lacks)
                print(f"Kept the imported watch data of {kept} profile(s) as an import that can't be undone.", flush=True)
            if config.PHONE and not may():
                step(watch_store.cut_short, db)   # (it deletes none of theirs)
            if step(settings.keep_sources_on, db):   # (#1096) once: an install with a registered app or a connection
                print("Connected sources are experimental and off by default now; this install has a connected-source app "
                      "or a connection, so they stay on (Settings → Install → Connected sources).", flush=True)
            if (kept := step(settings.keep_record_names, db)):   # (#1333) once: a default lab name a profile took off stays off
                print(settings.kept_record_names_said(kept), flush=True)
            if (moved := step(doccat.move_keydocs, db)):   # (#1401) once: the Key documents' marks are the catalogue's since DOC-2
                print(f"Moved the key document marks of the profiles into the documents' catalogue ({moved}).", flush=True)
            pid = step(prof.bootstrap, db)
            # cycle tracking turned off, its deletion done: its setting goes (#935)
            phone.clean_up(lambda: cycle_tracking.restored(db), may())   # (#964) cycle records a restore a stop cut short brought
            # back and doesn't keep, and (#1205) a deletion whose rewrite of the uploads a stop cut short or that failed
            phone.clean_up(lambda: cycle_tracking.forget_done(db), may())
            step(watch_keys.publish, db)   # the watch receiver's secrets, from the database (#46)
            if pid:
                print(f"Loaded the existing records into profile {pid} (\"My records\").", flush=True)
            if (made := step(edits.migrate_corrections, db)):
                print(f"Moved corrections.json's event corrections into {made} edit(s) on the first profile.", flush=True)
            elif dbm.meta_get(db, edits.MIGRATED) and edits.leftover_corrections():
                print("corrections.json still lists not_hospital_stays: those were moved into the app's edits once "
                      "and aren't read any more. Make event corrections in the app's event panel.", flush=True)
            if (moved := step(milestones.migrate, db)):
                print(f"Moved the milestones of {moved} profile(s) into their settings; milestones are changed on the "
                      "profile's page now (Profile → Milestones), and corrections.json is no longer needed.", flush=True)
            step(prof.sync_build, db)
            if (gone := phone.clean_up(lambda: uploads.cleanup(db), may())):
                print(f"Removed {gone} upload(s) left unfinished for over a day.", flush=True)
            if (gone := phone.clean_up(uploads.sweep_plain)):   # (#1537) before jobs and syncs start, below
                print(f"Removed {gone} folder(s) of decrypted copies a hard stop left in the temporary folder.",
                      flush=True)
            if (gone := phone.clean_up(lambda: export.strip_all(db), may())):
                # what an uploaded export kept that its profile doesn't import (#918)
                print(f"Took {gone} file(s) out of uploaded exports: an activity log, or cycle records while cycle tracking "
                      "is off.", flush=True)
            if (gone := phone.clean_up(lambda: cycle_tracking.strip_old(db), may())):
                # Apple Health exports an older version kept as they came (#555)
                print(f"Took {gone} record(s) out of uploaded Apple Health exports: sexual activity, and cycle records, basal "
                      "body temperature and other reproductive records where cycle tracking is off.", flush=True)
            if (stopped := phone.clean_up(lambda: jobs.recover(db, may()))):
                print(f"Marked {stopped} import(s) the last stop interrupted as failed; nothing of them was saved.", flush=True)
            try:
                if (waited := phone.clean_up(lambda: jobs.sweep_waiting(db), may())):
                    print(f"Discarded {waited} payments file import(s) left waiting {jobs.WAIT_DAYS} days, with their files.", flush=True)
            except Exception:   # weakened: a failed sweep is logged and start-up carries on; the next start tries again
                log.exception("discarding payments file imports left waiting")
            from . import journal_photos   # photos sent for a journal entry never saved, a day on (#591)
            phone.clean_up(lambda: journal_photos.sweep_all(db), may())
            from . import insurance   # a card's photo no plan names (#1137): a stop between writing it and saving its row
            phone.clean_up(lambda: insurance.sweep_all(db), may())
            step(lambda: backup_jobs.recover(db))   # backups and checks a stop interrupted (#200)
            step(lambda: updater.at_start(db))   # (#1598) an update's run finished, its started.json written, a stale freeze lifted
            step(offsite_jobs.recover, db)   # off-site runs a stop interrupted, and the older keys copies need (#156)
            step(ocr.recover, db)   # a document whose reading a stop interrupted twice: not read again (#1129)
            def end_lost_access(db):   # share links and feeds an older version left to come back with their person (#590)
                with dbm.transaction(db):
                    accounts.end_lost_access(db)
            if may():   # (what memberships it lacks would end access nobody lost)
                step(end_lost_access, db)
            demo.on_start(db)   # (#1176) in demo mode, the built-ins and the demo profile (no setup code is made: accounts exist)
            phone.on_start(db)   # in phone mode, the built-in person (so no setup code there either)
            if not config.PHONE:   # (whose person is there by now, whatever an index says)
                _setup_code(db)
                if not db.execute("SELECT 1 FROM users LIMIT 1").fetchone():   # (#1597) the version it starts on, before any
                    from . import updates   # account: a first admin made here or on the command line isn't told it was updated to it
                    updates.seen(db)
            step(restart_settings.log_start, db)   # (#1121) a start that fell back to the settings before, in the install log
            if not config.PHONE:
                ready.note(db)   # last, once every repair above has run
        finally:
            db.close()
        workers = background_workers()
        for w in workers:
            w.start()
        try:
            yield
        finally:
            for w in reversed(workers):
                w.stop()
            if config.PHONE:
                phone_documents.forget()   # the pages of documents kept in memory


app = FastAPI(title="Sanguity", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)


class UrlBase:
    """(#1159) Under a URL base, a request whose path still has it (a reverse proxy that passes it on, or the app serving
    its pages itself) is routed as without it; the base alone is its root."""
    def __init__(self, inner):
        self.inner = inner

    async def __call__(self, scope, receive, send):
        if scope["type"] in ("http", "websocket") and (base := config.url_base()):
            path = scope.get("path", "")
            if path == base or path.startswith(base + "/"):
                scope = {**scope, "path": path[len(base):] or "/", "raw_path": None}
        await self.inner(scope, receive, send)


def _same_site(origin, request, origins=None):
    """The browser's Origin names this site: the Host it reached us on, the host a reverse proxy in front says it
    served (X-Forwarded-Host, passed on by our nginx), or an address listed in PUBLIC_ORIGINS (origins: another list
    than the one in force, for General → Host's refusal of one this page's own address wouldn't pass, #1000)."""
    origin = origin.lower().rstrip("/")
    if origin in (config.setting("PUBLIC_ORIGINS") if origins is None else origins):
        return True
    plain = lambda h: h.removesuffix(":443").removesuffix(":80")   # browsers leave default ports out of Origin
    host = plain(origin.split("://", 1)[-1])
    seen = {plain(request.headers.get("host", "").lower())}
    seen.update(plain(h.strip().lower()) for h in request.headers.get("x-forwarded-host", "").split(",") if h.strip())
    return host in seen


# names only this network can mean, never one a page elsewhere can point at this server (#1064): .localhost (always
# loopback), .local (mDNS), the home-network ones (.home never delegated) and .internal; and, below, a name without a
# dot (a Docker service's)
LOCAL_NAMES = (".localhost", ".local", ".lan", ".home", ".home.arpa", ".internal")


def _host_name(value):
    """The name in a Host header's value, lowercased, without its port or a final dot; None for an IP address (v4, or
    v6 in brackets or bare) or nothing."""
    v = value.strip().lower()
    if not v or v.startswith("["):
        return None
    name = (v.rsplit(":", 1)[0] if v.count(":") == 1 else v).rstrip(".")   # (before the IP check: 192.168.1.5. is one, #1086)
    try:
        ipaddress.ip_address(name)
        return None
    except ValueError:
        return name or None


def _foreign_host(request, origins=None):
    """#1064, DNS rebinding: a page at a name of its own, pointed at this server's address, is same-site to itself, so
    the cross-site check lets it in. Once public addresses are set, a request sent to a name that is none of this
    server's is refused: the name in Host (the browser sets it) and in each X-Forwarded-Host (a page can add one).
    This server's: the public addresses' names, localhost, a name without a dot and the network-only names
    (LOCAL_NAMES). An IP address always passes, at any port, so opening it by address keeps working. With none set,
    any name passes, as before; but (#1748) none in force because their saved row doesn't read back (and none were read
    before it), only those names other than the public addresses' pass. Returns the refused name, or None. origins:
    another list than the one in force."""
    unread = False
    if origins is None:   # (#1748's review) the addresses and whether they're unread from one read of the saved settings
        have, unread = settings.origins_snapshot()
        origins = config.lookup("PUBLIC_ORIGINS", have)[1]
    if not origins and not unread:
        return None
    own = {(urllib.parse.urlsplit(o).hostname or "").rstrip(".") for o in origins}
    for value in [request.headers.get("host", "")] + request.headers.get("x-forwarded-host", "").split(","):
        name = _host_name(value)
        if name and "." in name and name not in own and not name.endswith(LOCAL_NAMES):
            return name
    return None


HOST_REFUSED = "This address isn't one of this server's."


def host_refused(request, origins=None, audit=True):
    """(#1064) The answer to a request sent to a name that is none of this server's (_foreign_host; origins: another
    list than the one in force), or None to let it through; with audit, the name and path in the security log.
    (#1339) The sharing listener's Only asks without audit: from the internet any Host comes, and there's no session
    there to gain."""
    if not (name := _foreign_host(request, origins)):
        return None
    if audit:
        _audit("host.refused", request, path=request.url.path[:200], host=name[:200])
    # (#1592) its public address not named: the refused name may be anyone's page
    return JSONResponse({"detail": HOST_REFUSED}, status_code=400)


def sharing_origins():
    """(#1339) What stands in for the public addresses on the sharing listener: its own address, [""] while none is set
    (still a list, so every name with a dot but a local one is refused; an empty one would let any name through)."""
    return [restart_settings.value("SHARING_ADDRESS")]


def _audit(event, request=None, user=None, warn=True, **fields):
    """Log a security event. user: an account row (or {"id", "username"}), or None."""
    line = {"at": dbm.now(), "event": event}
    if config.PHONE:   # the phone app's log holds nothing a request carried
        fields = {k: v for k, v in fields.items() if k not in ("path", "host", "origin")}
    if request is not None and not (config.DEMO or config.PHONE):   # (#1176) nothing kept about a demo's visitors
        line["ip"] = _client_ip(request)
    if user is not None:
        line["user"], line["uid"] = user["username"], user["id"]
    line.update(fields)
    audit.log(logging.WARNING if warn else logging.INFO, "security %s", json.dumps(line, separators=(",", ":")))
    if config.DEMO:
        return   # (#1176) no admin reads it, and it would be a visitor's trace written past the read-only wall
    if event == "login.fail":   # also kept, so admins see bursts (alerts.py)
        alerts.record(line.get("ip"), line.get("uid"), fields.get("step"))
    elif event == "reauth.fail" and fields.get("step") != "passkey":   # a signed-in session's wrong password or code (#931)
        alerts.record(line.get("ip"), line.get("uid"), alerts.CHECK + (fields.get("step") or "password"))


@app.exception_handler(passkeys.PasskeyError)
async def passkey_error(request: Request, exc: passkeys.PasskeyError):
    return said.response(exc.status, str(exc), exc.code)


app.add_exception_handler(said.Coded, said.answer)


def _still_signed_in(e):
    """A passkey refused for a signed-in session (the fresh check, adding one): 403, never 401, which the pages read
    as signed out and leave for the sign-in page, its explanation unseen and the session still good (#1224)."""
    if e.status == 401:
        e.status = 403
    return e


@app.exception_handler(sec.Busy)
async def busy(request: Request, exc: sec.Busy):
    return JSONResponse({"detail": "The server is busy checking other sign-ins. Try again in a moment."},
                        status_code=503, headers={"Retry-After": "2"})


@app.exception_handler(cycle_tracking.Unreadable)
async def cycle_unreadable(request: Request, exc: cycle_tracking.Unreadable):
    """A profile's cycle tracking setting that can't be read: not said to be off, nor turned on or off over it."""
    return JSONResponse({"detail": cycle_tracking.NOT_HERE}, status_code=409)


@app.exception_handler(OverflowError)
async def too_large(request: Request, exc: OverflowError):
    """(#1478) An id past SQLite's integer (path, query or body) is no row: 404. Any other OverflowError is a bug."""
    if "too large to convert to SQLite INTEGER" not in str(exc):
        raise exc
    return JSONResponse({"detail": "Not found."}, status_code=404)


@app.exception_handler(sqlite3.OperationalError)
async def read_only_database(request: Request, exc: sqlite3.OperationalError):
    """(#1176) The demo's second wall: its connections are query_only (get_db), so a write the route table let through
    fails here and answers as a READ_ONLY route would, logged so the table gets fixed. A full disk, one that can't be
    read or written, and a wait for another save that took too long are said in words, the first two logged by SQLite's
    name for them (which quotes nothing). In phone mode the wait and a full phone are, in the phone app's words: the first can
    be asked again, and says so. Anything else is a bug."""
    code = (getattr(exc, "sqlite_errorcode", None) or 0) & 0xff   # (the primary code of an extended one)
    if config.PHONE:   # (the others' words are about a server)
        if code == sqlite3.SQLITE_BUSY:
            return JSONResponse({"detail": "Sanguity is still saving something else. Try again in a moment.", "busy": True}, status_code=503, headers={"Retry-After": "2"})
        from . import phone_backup
        if await run_in_threadpool(phone_backup._is_full, exc):   # (it may write a file to tell)
            return _full_answer(exc)
        raise exc
    if code in (sqlite3.SQLITE_FULL, sqlite3.SQLITE_IOERR):
        log.error("the database couldn't be written or read: %s", exc.sqlite_errorname)
        return JSONResponse({"detail": "The server's disk is full, so nothing can be saved. Free some space on it, then try again."
                             if code == sqlite3.SQLITE_FULL else
                             "The server couldn't read or write its disk: it may be full, or failing. Nothing was saved. Free some "
                             "space on it or check it, then try again."}, status_code=507)
    if code in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED):
        return JSONResponse({"detail": "Something else is being saved. Try again in a moment."}, status_code=503,
                            headers={"Retry-After": "5"})
    if not (config.DEMO and "attempt to write a readonly database" in str(exc)):
        raise exc
    log.error("demo: a write reached the database: %s %s", request.method,
              getattr(request.scope.get("route"), "path", "(no route)"))
    return route_policy.demo_answer(route_policy.READ_ONLY)


def _full_answer(exc):
    """(phone mode) What a full phone answers, for the error exc, logged by the name its code has."""
    from . import phone_backup
    if isinstance(exc, OSError):
        log.error("a file couldn't be written: %s", errno.errorcode.get(exc.errno))
    else:
        log.error("the database couldn't be written: %s", getattr(exc, "sqlite_errorname", None) or type(exc).__name__)
    return JSONResponse({"detail": phone_backup.FULL_SAID}, status_code=507)


async def _answered(call_next, request):
    """(phone mode) What call_next answers a request that writes. Once that has saved something, no failure is answered as if it
    hadn't: a full phone, damage, a busy database or a bug, met as the answer is made, is a 500, after which the app has the
    person look first (once.look). A refusal, a route's own no (a 4xx), stays."""
    try:
        resp = await call_next(request)
    except Exception as e:   # weakened: a full phone or damage is logged and answered, any other is raised again, now or once its answer is sent
        if not dbm.saved.get():
            raise
        from . import phone_damage
        if full := await run_in_threadpool(phone_damage.full, e):
            _full_answer(full)   # (logged there)
        elif not await run_in_threadpool(phone_damage.answer, request.scope, request.method, e):   # (and there, and noted)
            return once.look(raises=_routed(request, e))
        return once.look(bool(full))
    if resp.status_code < 500 or not dbm.saved.get():
        return resp
    async for _ in resp.body_iterator:   # read to its end, so that its request ends
        pass
    return once.look(resp.status_code == 507)


def _routed(request, e):
    """(#1118) e, with the route's template on it for the log filter (uvicorn logs it later)."""
    if (template := getattr(request.scope.get("route"), "path", None)) and hasattr(e, "__dict__"):
        e.sanguity_route = f"{request.method} {template}"
    return e


async def full_phone(request: Request, exc: Exception):
    """(phone mode) A file there's no room for, or a database that seems damaged for want of it, answered as the database's is
    (read_only_database). Anything else is a bug, or damage, which guard answers."""
    from . import phone_backup
    if not await run_in_threadpool(phone_backup._is_full, exc):
        raise exc
    return _full_answer(exc)


if config.PHONE:
    app.add_exception_handler(OSError, full_phone)
    app.add_exception_handler(sqlite3.DatabaseError, full_phone)


@app.exception_handler(RequestValidationError)
async def not_as_asked(request: Request, exc: RequestValidationError):
    """FastAPI's own 422, saying which field and what it should be, without what was sent (its "input" and
    "ctx" are left out). Text that can't be saved, a value's or a field's name, is unsavable_text's 400."""
    errors = exc.errors()
    if any(e["type"] == "string_unicode" or any(isinstance(x, str) and not sec.valid_utf8(x) for x in e["loc"]) for e in errors):
        return JSONResponse({"detail": UNSAVABLE}, status_code=400)
    return JSONResponse({"detail": [{"type": e["type"], "loc": e["loc"], "msg": e["msg"]} for e in errors]}, status_code=422)


UNSAVABLE = "The text has a character that can't be saved."


@app.exception_handler(UnicodeEncodeError)
async def unsavable_text(request: Request, exc: UnicodeEncodeError):
    """(#1561) Text with a lone surrogate (from JSON "\\ud800") can't be stored as UTF-8: 400, not 500."""
    if "surrogates not allowed" not in str(exc):
        raise exc
    return JSONResponse({"detail": UNSAVABLE}, status_code=400)


async def _body_refused(request: Request) -> Optional[Response]:
    """The refusal of a request whose JSON body nests too deeply (nesting.py), or None. Asked before anything parses the
    body, by the route it goes to: every address with the API's usual small body (https_guard.RULES), and any other
    whose route reads JSON, which may send no more there and is read no further. An upload's, a photo's or a language
    file's is never read here, and a share link's view reads its own."""
    usual = https_guard.rule(request.scope["path"])[1] == https_guard.WHOLE   # (the path its route is found by)
    if not usual and not route_policy.reads_json(request.scope):
        return None
    try:
        if not usual:
            sent = bytearray()
            async for chunk in request.stream():
                sent += chunk
                if len(sent) > https_guard.WHOLE:
                    return JSONResponse({"detail": "That's more than this address takes."}, status_code=413)
            request._body = bytes(sent)   # (as body() keeps it)
        body = await request.body()   # (kept by the request, so its route reads the same bytes)
    except ClientDisconnect:   # its client went before it all came: no one to answer, and no error
        return JSONResponse({"detail": "The request's body didn't all arrive."}, status_code=400)
    if nesting.too_deep(body):
        return JSONResponse({"detail": "That request is nested too deeply to be read."}, status_code=400)
    return None


def _policy(request: Request, mode: str) -> Optional[Response]:
    """(#1176) The refusal for this request in this mode (route_policy), or None to let it through. An API request gets
    its route's verdict (no route matched: HIDDEN), kept in the scope as "sanguity.verdict" for what runs after; any
    other path is served only if the mode serves it. An unknown mode refuses everything. (#1339) In sharing mode this
    app serves no page (the sharing listener serves pages("sharing") itself), and every refusal is
    route_policy.not_found's bare 404."""
    path = request.url.path
    known = route_policy.MODES.get(mode)
    if path.startswith("/api/"):
        v = route_policy.verdict(mode, request.method, (route_policy.route_of(request.scope) or (None, None))[1])
        request.scope["sanguity.verdict"] = v
        return known.answer(v) if known else route_policy.not_found(mode)
    if mode != route_policy.SHARING_MODE and route_policy.served(mode, path):
        return None
    return route_policy.not_found(mode)


JSON_DEEPEST = 32   # levels in a body: a form's have three


async def _json_kept(request: Request):
    """(phone mode) Whether a change's JSON body, where it has one, is one the app can keep and answer with: NaN, a number past any
    float's or levels without end would be read, and then fail wherever the value is written. One that isn't JSON at all, or has
    a whole number out of range, is left to the route's own answer."""
    kind = request.headers.get("content-type", "").split(";")[0].strip().lower()
    if kind and not (kind == "application/json" or kind.endswith("+json")):
        return True

    def number(text):
        if not math.isfinite(n := float(text)):
            raise ValueError("not a number a float has")
        return n

    def constant(_):
        raise ValueError("not a number JSON has")
    try:
        body = [json.loads(await request.body() or b"null", parse_float=number, parse_constant=constant)]
        for _ in range(JSON_DEEPEST):
            body = [y for x in body if isinstance(x, (dict, list)) for y in (x.values() if isinstance(x, dict) else x)]
        return not any(isinstance(x, (dict, list)) for x in body)
    except json.JSONDecodeError:
        return True
    except (ValueError, RecursionError):
        return False


@app.middleware("http")
async def guard(request: Request, call_next):
    """CSRF: state-changing API calls must carry X-Sanguity (a custom header, so a cross-site page can't send it
    without a CORS preflight, which this app never grants) and, when the browser says where they came from, come
    from this site. Session cookies are SameSite=Strict too. Before that, every request: sent to one of this server's
    names (_foreign_host, #1064; on the sharing listener (#1339) its own address in place of the public ones, for the
    cross-site check too: sharing_origins); the security log gets the name and path, nothing else the request
    carried. On the sharing listener (#1339) only route_policy.SHARING answers, everything else is the share link's
    bare 404, logged nowhere. In demo mode (#1176) every /api/ request is counted per address and a render waits for
    one of two slots (demo_limits); past the count the answer is busy."""
    mode = route_policy.mode_of(request.scope)
    # (#1339) on the sharing listener its own address stands in for the public ones, here and in the cross-site check
    own = sharing_origins() if mode == route_policy.SHARING_MODE else None
    if (refused := host_refused(request, own)) is not None:
        return refused
    # (#1176) a mode other than the normal app's (the public demo): what its table doesn't allow is refused here, before
    # the cross-site check, and the refusal gets the API's headers below
    refused = _policy(request, mode) if mode is not None else None
    preview = False
    if mode == "demo" and request.url.path.startswith("/api/"):   # (#1176) the per-address limit, read from demo_limits at each request
        preview = request.scope.get("sanguity.verdict") is route_policy.PREVIEW
        if wait := demo_limits.LIMITS.admit(_client_ip(request), preview):
            refused = demo_limits.busy(wait)   # replaces a policy refusal: the address is over its count either way
    if refused is None and request.url.path.startswith("/api/") and request.method not in ("GET", "HEAD", "OPTIONS"):
        origin = request.headers.get("origin")
        if request.headers.get("x-sanguity") != "1" or (origin and not _same_site(origin, request, own)):
            if mode != route_policy.SHARING_MODE:   # (#1339) as Only's host refusal: from the internet any request
                # comes, and there's no session there to protect
                _audit("csrf.refused", request, path=request.url.path, origin=(origin or "")[:200])
            return JSONResponse({"detail": "Request refused (cross-site check)."}, status_code=403)
        if mode == route_policy.PHONE_MODE and refused is None and not await _json_kept(request):
            refused = JSONResponse({"detail": "That can't be read."}, status_code=400)
    if refused is None and request.url.path.startswith("/api/") and request.method not in ("GET", "HEAD", "OPTIONS"):
        refused = await _body_refused(request)
    # (#1598) a write to the API is counted while it runs, so an update's freeze waits for it to end (updater.busy); one
    # that starts once the freeze is on is refused as the freeze refuses it. In mode "updating" only UPDATING's ALLOW
    # get here, and on the sharing listener its mark wins: both let through.
    counted = False
    if refused is None and request.url.path.startswith("/api/") and request.method not in ("GET", "HEAD", "OPTIONS"):
        if updater.admit(exempt=mode in (route_policy.UPDATING_MODE, route_policy.SHARING_MODE)):
            counted = True
        else:
            refused = route_policy.updating_answer(route_policy.READ_ONLY)
    began = time.monotonic()
    noted = None
    if mode == route_policy.PHONE_MODE and request.method not in ("GET", "HEAD", "OPTIONS"):
        noted, call_next = dbm.saved.set([]), functools.partial(_answered, call_next)
    try:
        if refused is not None:
            resp = refused
        else:
            try:
                async with demo_limits.LIMITS.rendering() if preview else contextlib.nullcontext():
                    if request.url.path.startswith("/api/") and request.method == "POST":   # (#1206) a create sent twice made once
                        # (#1339) on the sharing listener no cookie is read: no session there, so no once-only key tied to one
                        # (nor in phone mode, whose one person has a fixed one)
                        token = None if mode == route_policy.SHARING_MODE else once.PHONE if mode == route_policy.PHONE_MODE \
                            else request.cookies.get(config.session_cookie(_secure(request))[0])
                        resp = await once.handle(request, call_next, token, _let_in_by, _still_let_in)
                    else:
                        resp = await call_next(request)
            except demo_limits.Busy:
                resp = demo_limits.full()
    except Exception as e:   # weakened: as it was: raised again below, unless it's a full phone's or damage's, which are answered
        _routed(request, e)
        resp = None
        if mode == route_policy.PHONE_MODE:   # a record of that profile that can't be read is said, with what can be done
            from . import phone_damage
            if full := await run_in_threadpool(phone_damage.full, e):   # met before the route, or behind the error that ended it
                resp = _full_answer(full)
            else:
                resp = await run_in_threadpool(phone_damage.answer, request.scope, request.method, e)
        if resp is None:
            raise
    finally:
        if noted:
            dbm.saved.reset(noted)
        if counted:   # (#1598) every write admitted is released, a route that raised too: a leaked count would hold every freeze
            updater.release()
    if log.isEnabledFor(logging.DEBUG):   # (#1159) the route's pattern and the status, never the path or a value; at
        # Trace the query's field names, escaped (#1578: a line break in one can't start a line of its own)
        route = getattr(request.scope.get("route"), "path", None) or "(no route)"
        fields = sorted(request.query_params.keys())[:20] if log.isEnabledFor(TRACE) else None
        log.debug("request %s %s %d %dms%s", request.method, route, resp.status_code, (time.monotonic() - began) * 1000,
                  f" fields={','.join(f[:40].encode('unicode_escape').decode('ascii') for f in fields)}" if fields else "")
    return api_headers(resp) if request.url.path.startswith("/api/") else resp


def api_headers(resp):
    """Every /api/ answer's headers (guard's, and the sharing listener's own refusals, #1339), set on resp: returns it."""
    # a calendar feed (routes_calendar.py) may be kept by the calendar app itself, never by a shared cache
    if not resp.headers.get("Cache-Control", "").startswith("private"):
        resp.headers["Cache-Control"] = "no-store"
    resp.headers.setdefault("X-Frame-Options", "DENY")
    resp.headers["X-Content-Type-Options"] = "nosniff"
    resp.headers["Referrer-Policy"] = "no-referrer"
    resp.headers["X-Robots-Tag"] = "noindex, nofollow"
    # an API answer opened directly is downloaded, never rendered (documents say inline themselves)
    resp.headers.setdefault("Content-Disposition", 'attachment; filename="api.json"')
    return resp


# (#1159's review) added after guard, so it's outside it: guard, and everything else, sees the path without the base
# (the CSRF check and the /api/ headers apply under a base as without one)
app.add_middleware(UrlBase)


class PhoneRequests:
    """In phone mode, and for the phone mark in any mode, only plain requests: guard sees no other kind (a WebSocket), so
    one is refused here, before any route or folder, whether or not it's marked. None is served today."""
    def __init__(self, inner):
        self.inner = inner

    async def __call__(self, scope, receive, send):
        if scope["type"] not in ("http", "lifespan") and (
                config.PHONE or scope.get(route_policy.LISTENER) == route_policy.PHONE_MODE):
            if scope["type"] == "websocket":
                await send({"type": "websocket.close", "code": 1008})
            return
        await self.inner(scope, receive, send)


app.add_middleware(PhoneRequests)   # outermost


# ---------------------------------------------------------------- dependencies

def get_db(request: Request):
    db = request.scope["sanguity.db"] = dbm.connect()   # (_let_in_by reads what its access checks allowed)
    if config.DEMO:   # (#1176) the second wall: nothing a demo request does is saved (read_only_database answers)
        db.execute("PRAGMA query_only=ON")
    try:
        yield db
    finally:
        db.close()


def _client_ip(request):
    return request.client.host if request.client else "?"


def _request_host(request):
    """The host this request was sent to: the one a reverse proxy in front says it served (X-Forwarded-Host, which our
    nginx passes on), else Host. For the addresses the app gives out where no public address is set (#1007)."""
    return (request.headers.get("x-forwarded-host") or request.headers.get("host") or "").split(",")[0].strip()


SIGN_IN_LENGTHS = ("SESSION_DAYS", "SESSION_HOURS_WITHOUT_2FA", "SESSION_IDLE_MINUTES")


def _length(name, instead=None):
    """A sign-in length in force, or (#1001) the one a change would put in its place (instead: {name: value})."""
    return (instead or {}).get(name, config.setting(name))


def sign_in_lengths():
    """How long a sign-in lasts, as the sign-in page and You → Sign-in and security say it."""
    return {"days": _length("SESSION_DAYS"), "hours_without_2fa": _length("SESSION_HOURS_WITHOUT_2FA"),
            "idle_minutes": _length("SESSION_IDLE_MINUTES")}


def _lifetime(db, u, instead=None):
    """How long, in seconds, a session of account u lasts from sign-in: SESSION_DAYS with a second factor, and
    SESSION_HOURS_WITHOUT_2FA (if shorter) without one."""
    days, hours = _length("SESSION_DAYS", instead) * 86400, _length("SESSION_HOURS_WITHOUT_2FA", instead) * 3600
    if hours and hours < days and not accounts.signed_in_with_two(db, u):   # (#1109: or the provider's, for its session)
        return hours
    return days


def _over(db, s, now, instead=None):
    """Whether session s has ended: judged from sign-in as well as from the stored end, so a session from before the
    second factor went (or from before a shorter limit) ends on the shorter limit too; or after idle minutes unused."""
    idle = _length("SESSION_IDLE_MINUTES", instead) * 60
    return bool(s["expires"] <= now or now - s["s_created"] >= _lifetime(db, s, instead) or (idle and now - s["last_seen"] > idle))


def sessions_ended(db, instead, sid=None):
    """(#1001) The sign-ins a shorter length or idle sign-out (instead: {name: value}) would end at their next request,
    of those the lengths in force keep: (how many, whether session sid is one)."""
    now = dbm.now()
    ended = [r["sid"] for r in db.execute("""SELECT s.id AS sid, s.created AS s_created, s.last_seen, s.expires, s.idp_mfa, u.* FROM sessions s
                                             JOIN users u ON u.id = s.user_id WHERE u.disabled=0""")
             if _over(db, r, now, instead) and not _over(db, r, now)]
    return len(ended), sid in ended


BACKGROUND = "x-sanguity-background"   # (#1063) a request the page makes on its own: not use, for idle sign-out


def _session(request, db):
    mode = route_policy.mode_of(request.scope)
    if mode in (route_policy.SHARING_MODE, route_policy.PHONE_REFUSED):   # (#1339) no sign-in on the sharing listener
        return None   # (guard refuses PHONE_REFUSED before this: the second wall, so no cookie is read there either)
    if mode == route_policy.PHONE_MODE:
        return phone.session(db)   # every request let through is the built-in person's; no cookie is read
    if config.DEMO:
        return demo.visitor_session(db)   # (#1176) every request is the built-in viewer; no cookie is read and nothing written
    token = request.cookies.get(config.session_cookie(_secure(request))[0])
    if not token or len(token) > 200:
        return None
    s = db.execute("""SELECT s.id AS sid, s.created AS s_created, s.last_seen, s.expires, s.verified_at, s.idp_mfa, s.stepped_at, s.device_hash, u.* FROM sessions s
                      JOIN users u ON u.id = s.user_id WHERE s.token_hash=? AND u.disabled=0""",
                   (sec.token_hash(token),)).fetchone()
    now = dbm.now()
    if not s:
        return None
    if _over(db, s, now):
        db.execute("DELETE FROM sessions WHERE id=?", (s["sid"],))
        return None
    idle = config.setting("SESSION_IDLE_MINUTES") * 60
    # note use at most once a minute, or more often when the idle limit is short enough for that to matter; never for
    # what the page asks on its own (#1063: a poll, a background refresh, marked BACKGROUND by util-app.js background()),
    # so idle sign-out ends a sign-in left open on a page that polls
    if request.headers.get(BACKGROUND) != "1" and now - s["last_seen"] >= (min(60, idle // 4) if idle else 60):
        db.execute("UPDATE sessions SET last_seen=? WHERE id=?", (now, s["sid"]))
    return s


def any_user(request: Request, db=Depends(get_db)):
    """Signed in (a password change may still be pending)."""
    s = _session(request, db)
    if not s:
        raise said.Coded(401, "Not signed in.", "not_signed_in")
    return s


def must_change(db, u):
    """Whether account u is held at a password change (a one-time password, or a short one a second factor allowed):
    never while Sign in with OIDC only is on (#1109), when no password signs in, so none needs replacing; the flag is
    kept, and holds them again if it's turned off."""
    return bool(u["must_change_pw"]) and not oidc.only(db)


def settled(s=Depends(any_user), db=Depends(get_db)):
    """Signed in, with no pending password change (two-factor setup may still be due)."""
    if must_change(db, s):
        raise HTTPException(403, "password_change_required")
    return s


def user(s=Depends(settled), db=Depends(get_db)):
    """Signed in, with nothing left to set up: no pending password change, and two-factor sign-in on if the server
    requires it (#1109: an OIDC sign-in whose provider said it used more than one factor counts, for its session)."""
    if accounts.two_factor_required(db) and not accounts.signed_in_with_two(db, s):
        raise HTTPException(403, "two_factor_required")
    return s


def admin(request: Request, s=Depends(user), db=Depends(get_db)):
    """An admin with a second factor of their own, an authenticator app or a passkey (ASVS 4.3.1), unless they are
    the only account on the server. The command line (server.manage) needs none: it stays the way back in."""
    if not s["is_admin"]:
        _audit("access.denied", request, s, need="admin", path=request.url.path)
        raise HTTPException(403, "Only an admin can do that.")
    if accounts.admin_needs_second_factor(db, s):
        _audit("access.denied", request, s, need="admin second factor", path=request.url.path)
        raise HTTPException(403, "admin_two_factor_required")
    note_admin(db, s)
    return s


def note_admin(db, s):
    """An admin's access, kept on the request's connection for _recheck_access (as _note_access keeps a role): the admin
    check's, and a setting's change that only an admin may make (routes_settings._check)."""
    if isinstance(db, dbm.Connection) and not db.in_transaction and "sid" in s.keys():
        db.asked_admin, db.recheck = (s["id"], s["sid"]), _recheck_access


def connected(s=Depends(user)):
    """(#1096) Every connections, sync and directory route's (routes_connect.py's and routes_directory.py's routers):
    refused while connected sources are off (settings.connected_sources), after the sign-in's own checks."""
    if not settings.connected_sources():
        raise HTTPException(404, "Connected sources are turned off on this server.")
    return s


def fresh(request, s, action):
    """Before the most powerful admin actions (ASVS 4.3.3): this session's person proved it was them within
    REAUTH_MINUTES, by signing in or with POST /api/me/reauth (password or code) or /api/me/reauth/passkey. The phone app's one
    person, who has no sign-in (phone.session), always has for a route phone mode opens (route_policy.PHONE, asked by _policy),
    and for no other: the app's own lock is in front of it."""
    if route_policy.mode_of(request.scope) == route_policy.PHONE_MODE and request.scope.get("sanguity.verdict") is route_policy.ALLOW:
        return
    if (s["verified_at"] or 0) <= dbm.now() - config.setting("REAUTH_MINUTES") * 60:
        _audit("reauth.needed", request, s, warn=False, action=action)
        raise HTTPException(403, "reauth_required")


def role_of(db, uid, pid):
    if config.PHONE:   # one person, who has every profile there is, whatever has become of the table that says so
        return "owner" if db.execute("SELECT 1 FROM profiles NOT INDEXED WHERE id=?", (pid,)).fetchone() else None
    r = db.execute("SELECT role FROM memberships WHERE user_id=? AND profile_id=?", (uid, pid)).fetchone()
    return r["role"] if r else None


def need(db, u, pid, at_least):
    """The caller's role on pid, or an error. A profile not shared with the caller is reported as not found,
    so its existence isn't revealed."""
    r = role_of(db, u["id"], pid)
    if config.PHONE and not r:   # one whose row was lost is damage, and said as that
        from . import phone_damage
        phone_damage.refuse_gone(db, pid)
    if not r or RANK[r] < RANK[at_least]:
        _audit("access.denied", None, u, profile=pid, need=at_least, role=r)
    if not r:
        raise HTTPException(404, "No such profile.")
    if RANK[r] < RANK[at_least]:
        raise HTTPException(403, f"This needs the {at_least} role on this profile.")
    _note_access(db, u, pid, at_least)
    return r


def _note_access(db, u, pid, at_least):
    """What a request was let in by, kept on its connection: dbm.transaction asks it again right after taking the write
    lock (_recheck_access), as access may have ended while the request waited for it. Asked inside a transaction, it
    was just read under the lock: nothing to keep. The strongest role asked of a profile is the one kept."""
    if not isinstance(db, dbm.Connection) or db.in_transaction or "sid" not in u.keys():
        return
    if db.asked is None:
        db.asked = {}
    k = (u["id"], u["sid"], pid)
    if k not in db.asked or RANK[db.asked[k]] < RANK[at_least]:
        db.asked[k] = at_least
    db.recheck = _recheck_access


def _recheck_access(db):
    """Under the write lock (dbm.transaction): each session the request was let in by is still there and its account
    enabled (else 401), the role on each profile still what was asked (else 404 or 403, need's words), an admin still
    an enabled admin. Nothing is written when one has ended."""
    if db.asked_admin:   # an admin's own words, whichever way the admin's access ended (as every admin check answers)
        uid, sid = db.asked_admin
        if not db.execute("SELECT 1 FROM users WHERE id=? AND is_admin=1 AND disabled=0 "
                          "AND EXISTS (SELECT 1 FROM sessions WHERE id=? AND user_id=users.id)", (uid, sid)).fetchone():
            _audit("access.denied", None, db.execute("SELECT id, username FROM users WHERE id=?", (uid,)).fetchone(), need="admin")
            raise HTTPException(403, "Only an admin can do that.")
    seen = set()
    for (uid, sid, pid), at_least in list((db.asked or {}).items()):
        if (uid, sid) not in seen:
            _session_still(db, uid, sid)
            seen.add((uid, sid))
        r = role_of(db, uid, pid)
        if not r or RANK[r] < RANK[at_least]:
            _audit("access.denied", None, db.execute("SELECT id, username FROM users WHERE id=?", (uid,)).fetchone(),
                   profile=pid, need=at_least, role=r)
        if not r:
            raise HTTPException(404, "No such profile.")
        if RANK[r] < RANK[at_least]:
            raise HTTPException(403, f"This needs the {at_least} role on this profile.")


def _let_in_by(request):
    """What an answered request was let in by, for a create sent again (once.py): (the roles need() was asked, the admin
    check's), or None when neither was asked."""
    db = request.scope.get("sanguity.db")
    return (dict(db.asked or {}), db.asked_admin) if db is not None and (db.asked or db.asked_admin) else None


def _still_let_in(request, access):
    """Whether a create's repeat may have the first's reply: signed in now, and with what the first was let in by."""
    db = dbm.connect()
    try:
        s = any_user(request, db)
        if access:
            user(settled(s, db), db)
            db.asked, db.asked_admin = access
            _recheck_access(db)
        return True
    except HTTPException:
        return False
    finally:
        db.close()


def _session_still(db, uid, sid):
    if not _session_account(db, uid, sid):
        raise said.Coded(401, "Not signed in.", "not_signed_in")


def _session_account(db, uid, sid):
    """Account uid (its pw_hash) while session sid is still there, its own, and the account enabled, else None: asked under
    the write lock. In phone mode, where no session has a row, uid must be the built-in person, still as it was made
    (phone.session, which raises PhoneBroken when they aren't)."""
    if config.PHONE:
        person = phone.session(db)
        return person if (person["id"], person["sid"]) == (uid, sid) else None
    return db.execute("SELECT u.pw_hash FROM sessions s JOIN users u ON u.id = s.user_id "
                      "WHERE s.id=? AND u.id=? AND u.disabled=0", (sid, uid)).fetchone()


def page_or_fetch(request: Request):
    """(#1484) The GETs that log an export (Export everything, the tax-year report), refused when the browser says
    they're loaded as anything but a page or a fetch (Sec-Fetch-Dest: an image, a frame, a style...): an imported HTML
    record's <img src="…/export">, opened by someone who can export, logged an export in their name. Nothing is logged;
    a request that doesn't say is answered as before. Browsers send the header only to a secure origin (HTTPS or
    localhost), so this holds on HTTPS installs; over plain HTTP such a picture still adds an export entry (no data
    leaves; docs/security-review.md A11), as does a link clicked in a record opened in its own tab, a page the person
    asked for. Documents and journal photos aren't behind it: they're loaded as pictures and frames on purpose."""
    dest = request.headers.get("sec-fetch-dest")
    if dest is not None and dest not in ("document", "empty"):
        raise HTTPException(403, "Open this from its page.")


def _secure(request):
    secure = config.setting("COOKIE_SECURE")
    if secure in ("always", "1", "true", "yes", "on"):
        return True
    if secure in ("never", "0", "false", "no", "off"):
        return False
    return request.url.scheme == "https"


def _start_session(request, response, db, uid, how=None, idp_mfa=False, checked_at=True, once=None, device_hash=None):
    """A new session for uid. how: the way they signed in, for the security log (None: a fresh session after a
    change, not a sign-in). idp_mfa (#1109): an OIDC sign-in the provider said used more than one factor.
    checked_at: when its person was last checked, which the fresh check reads (verified_at): True, just now by the
    caller (a password, a code or a passkey typed here); a time (a sign-in provider's auth_time, #1187), never later
    than now; or None, not known, so the fresh check asks again. once: _OneTimeTyped.digest, where the sign-in typed
    the account's one-time password at /api/login. device_hash: SHA-256 of sg_device for this browser (#1566)."""
    if demo.builtin(db, uid):
        raise HTTPException(401, "Wrong username or password.")   # (#1176) every way in ends here
    token, now = sec.new_token(), dbm.now()
    verified = now if checked_at is True else min(int(checked_at), now) if checked_at else None
    life = _lifetime(db, {**dict(db.execute("SELECT id, totp_secret FROM users WHERE id=?", (uid,)).fetchone()), "idp_mfa": int(idp_mfa)})
    db.execute("DELETE FROM sessions WHERE expires<=?", (now,))
    sid = db.execute("INSERT INTO sessions(token_hash, user_id, created, last_seen, expires, ip, agent, verified_at, idp_mfa, device_hash) VALUES(?,?,?,?,?,?,?,?,?,?)",
                     (sec.token_hash(token), uid, now, now, now + life,
                      _client_ip(request), (request.headers.get("user-agent") or "")[:300], verified, int(idp_mfa), device_hash)).lastrowid
    if once:
        _one_time_typed.mark(sid, once)
    secure = _secure(request)
    name, path = config.session_cookie(secure)   # (#1159) at the URL base, under one
    response.set_cookie(name, token, max_age=life, path=path, httponly=True, samesite="strict", secure=secure)
    plain, plain_path = config.session_cookie(False)
    if secure and (old := request.cookies.get(plain)):   # one from before the prefix, or from plain HTTP
        if len(old) <= 200:
            db.execute("DELETE FROM sessions WHERE token_hash=?", (sec.token_hash(old),))
        response.delete_cookie(plain, path=plain_path, httponly=True, samesite="strict")
    from . import routes_oidc   # (#1641) however this session ends, the next sign-in at the provider here asks who it is
    routes_oidc.signed_out(request, response, db, life)
    if how:
        u = db.execute("SELECT id, username FROM users WHERE id=?", (uid,)).fetchone()
        _audit("login.ok", request, u, warn=False, method=how)


# ---------------------------------------------------------------- setup and sign-in

class Setup(BaseModel):
    code: str
    username: str
    password: str
    profile_name: Optional[str] = None
    demo: bool = False   # (#1101) also add the demo profile, to look around


@app.get("/api/setup")
def setup_state(db=Depends(get_db)):
    """Whether first-run setup is due, how long a new password must be (setup counts toward it as it's typed, #290),
    and how long a sign-in lasts (for the note on the sign-in page). records: while setup is due, whether there are
    records here that the first account will own (claim_unowned; #498: setup says so only then, not on an empty install)."""
    needed = db.execute("SELECT 1 FROM users LIMIT 1").fetchone() is None
    return {"needed": needed, "password_min": config.setting("PASSWORD_MIN_LENGTH"),
            "records": needed and db.execute("SELECT 1 FROM profiles WHERE id NOT IN (SELECT profile_id FROM memberships) LIMIT 1").fetchone() is not None,
            "session": sign_in_lengths(), "where_code": general.where_code() if needed else None,
            # (#1748) for the sign-in page: why this server answers only at localhost, an IP address and this network's names
            "origins_unread": ORIGINS_UNREAD if settings.origins_unread() else None}


ORIGINS_UNREAD = ("The public addresses saved for this server couldn't be read, so it answers only at localhost, its IP "
                  "address and this network's own names. An admin can sign in there and save them again under "
                  "Settings → Install → General → Host.")


def setup_code_typed(code):
    """(#1428) The setup code as typed, read as the code: letters and digits only, in capitals, in its groups of four
    (typed without its dashes, or with spaces, it's the same code)."""
    k = "".join(ch for ch in str(code or "") if ch.isalnum()).upper()
    return "-".join(k[i:i + 4] for i in range(0, len(k), 4)) if len(k) == 12 else k


class SetupRefused(Exception):
    """an account setup can't create: its message, and the field it's about ("username" or "password", #501)"""


@app.exception_handler(SetupRefused)
async def setup_refused(request: Request, exc: SetupRefused):
    e = exc.args[0]
    return JSONResponse({"detail": str(e), "field": e.field}, status_code=e.status)


@app.post("/api/setup")
def setup(body: Setup, request: Request, response: Response, db=Depends(get_db)):
    keys = (sec.key("pair", "setup", _client_ip(request)),)
    if (w := sec.throttle.wait(*keys)):
        raise HTTPException(429, f"Too many tries. Wait {w} seconds.", headers={"Retry-After": str(w)})
    want = dbm.meta_get(db, "setup_code")
    if db.execute("SELECT 1 FROM users LIMIT 1").fetchone() or not want:
        raise HTTPException(409, "Sanguity is already set up. Sign in instead.")
    if not sec.same(sec.token_hash(setup_code_typed(body.code)), want):
        sec.throttle.fail(*keys)
        _audit("setup.fail", request)
        raise HTTPException(403, "That setup code is wrong. " + general.where_code().replace("It's in", "The current one is in", 1))   # (#1428)
    if body.profile_name and not sec.valid_utf8(body.profile_name):
        raise HTTPException(400, "Profile names can't contain invalid characters.")
    with dbm.transaction(db):
        if db.execute("SELECT 1 FROM users LIMIT 1").fetchone():
            raise HTTPException(409, "Sanguity is already set up. Sign in instead.")
        try:
            uid, _ = accounts.create(db, body.username, is_admin=True, password=body.password)
        except accounts.AccountError as e:   # naming the field it's about, which setup marks (#501)
            raise SetupRefused(e)
        owned = accounts.claim_unowned(db, uid)   # the records already on this server
        first = {"id": uid, "username": sec.username_typed(body.username)}
        activity.log(db, "setup", first, ip=_client_ip(request))
        label = bidi.strip(body.profile_name or "").strip()[:80]   # (#1818) shown as typed
        label_or_user = label or bidi.strip(body.username).strip()[:80] or prof.DEFAULT_NAME
        if owned and (label or prof.DEFAULT_NAME == db.execute("SELECT name FROM profiles WHERE id=?", (owned[0],)).fetchone()["name"]):
            # the records already here are named as asked; left empty, after the username, as setup says (#492), unless
            # they had a name of their own (only the setup build's are "My records")
            db.execute("UPDATE profiles SET name=? WHERE id=?", (label_or_user, owned[0]))
        elif not owned:
            # a fresh install (#1101: it starts empty): this first profile is the setup build's, as bootstrap's was, so
            # the records a sources.json brings later (setup rebuild) load into it. Not the receiver's own summary
            # (slot ""): the receiver writes an empty one as it starts, which would be records here, and the guide
            # wouldn't open; a phone gets a secret and a summary of the profile's own (Sources → Phone and watch)
            pid = prof.create_profile(db, label_or_user, owner_id=uid,
                                      linked_build=not dbm.meta_get(db, "build_unlinked"))
            activity.log(db, "create", first, pid, ip=_client_ip(request))
            watch_keys.retire_unused(db)   # (#1103) no phone used the install's single secret: none to keep taking
        from . import updates
        updates.seen(db)   # (#1597) the version set up on: nothing to say it was updated to
    sec.throttle.clear(*keys)
    watch_keys.publish(db)   # the receiver told, as at start-up: a single secret retired above is refused (#1103)
    if body.demo:   # (#1101) beside the person's own profile, never in it; the account is made either way
        try:
            _add_demo(db, first, request)
        except Exception as e:   # (the account is made: Settings → Install → General offers the demo again)
            log.warning("setup: the demo profile wasn't added (%s)", type(e).__name__ if demo.available() else "this install has no demo/generate.py")
    _start_session(request, response, db, uid, "setup")
    return {"ok": True}


def _password_right(keys, pw_hash, password):
    """A password checked after sec.throttle.take(*keys) counted its try (#1213): a right one is taken back, as is
    one never checked (the server busy)."""
    try:
        ok = sec.verify_password(pw_hash, password)
    except BaseException:   # weakened: re-raised; only gives the counted try back when the check never finished
        sec.throttle.give_back(*keys)
        raise
    if ok:
        sec.throttle.give_back(*keys)
    return ok


class Login(BaseModel):
    username: str
    password: str


def _oidc_only(db, request, step):
    """(#1109) Sign in with OIDC only: a password, or a passkey on its own, is refused before it's checked."""
    if oidc.only(db):
        _audit("login.fail", request, step=step, reason="sign in with OIDC only", warn=False)
        raise HTTPException(403, f"This server signs in with {oidc.load(db)['label']} only.")


@app.post("/api/login")
def login(body: Login, request: Request, response: Response, db=Depends(get_db)):
    _oidc_only(db, request, "password")
    typed = body.username.strip()[:64]   # (a name is at most 64 characters as typed: accounts.create)
    u = accounts.named(db, typed)
    if u is not None and demo.builtin(db, u["id"]):
        u = None   # (#1176) the demo's built-ins never sign in: answered as no such account
    device = _known_device(request, db, u)
    # tries are counted by the name typed, every spelling of it as one, with an account there or not; on a browser that has
    # signed in to the account before, by the account's own
    keys = sec.login_keys(u["username"] if device else sec.username_typed(typed), _client_ip(request), device)
    if (w := sec.throttle.take(*keys)):   # (counted before it's checked, #1213)
        _audit("login.throttled", request, u, step="password")
        raise HTTPException(429, f"Too many failed sign-ins. Try again in {w} seconds.", headers={"Retry-After": str(w)})
    pw = body.password[:config.PASSWORD_MAX]   # no stored password is longer; the same string is checked and rehashed
    if u and u["temp_pw_expires"]:   # (#1430) a one-time password read aloud, in capitals or spaced: checked in the form
        pw = accounts.temp_password_said(pw)   # it's stored in, one hash as for any other account (0.3.0's security pass)
    ok = _password_right(keys, u["pw_hash"] if u else None, pw)
    if not ok or u["disabled"]:
        if ok:
            sec.throttle.fail(*keys)   # (a disabled account's right password still counts)
        _audit("login.fail", request, u, step="password", reason="disabled" if ok else "password" if u else "no such account")
        raise HTTPException(401, "Wrong username or password.")
    if u["must_change_pw"] and accounts.temp_password_expired(u):
        _audit("login.fail", request, u, step="password", reason="one-time password expired")
        raise HTTPException(401, "This one-time password has expired. Ask an admin for a new one.")
    for again in (False, True):
        rehash = sec.hash_password(pw) if sec.needs_rehash(u["pw_hash"]) else None   # (slow: before the write lock)
        # (#1568's review) asked and started in one transaction with what second_step reads afresh: a second factor
        # turned on while the password was checked comes before it (a second step) or after it (its sign-out ends this
        # session). (#1727) So is the hash the password was checked against: changed meanwhile (a password change, an
        # admin's reset) or the account disabled, the sign-in is refused as a wrong password, as it would be after;
        # and the rehash only replaces that hash
        with dbm.transaction(db):
            if (same := db.execute("SELECT 1 FROM users WHERE id=? AND pw_hash=? AND disabled=0", (u["id"], u["pw_hash"])).fetchone()):
                sec.throttle.clear(keys[0])   # this person on this device got in; the address and account counts age out
                if rehash:
                    db.execute("UPDATE users SET pw_hash=? WHERE id=? AND pw_hash=?", (rehash, u["id"], u["pw_hash"]))
                once = _one_time_typed.digest(db, u["id"]) if u["temp_pw_expires"] else None   # (its one-time password typed)
                if (step := second_step(db, u, "password", once=once)):   # the password was right; now the code or a passkey
                    return step
                device = _remember_device(request, response, db, u["id"])
                _start_session(request, response, db, u["id"], "password", once=once, device_hash=device)
        if same:
            return {"must_change_pw": bool(u["must_change_pw"])}
        # (#1727's review) the hash changed: checked once more against the one there now, as another sign-in's rehash
        # (the same password, hashed anew) changes it too
        now = db.execute("SELECT * FROM users WHERE id=?", (u["id"],)).fetchone()
        if (again or not now or now["disabled"] or now["pw_hash"] == u["pw_hash"]
                or (now["must_change_pw"] and accounts.temp_password_expired(now)) or not sec.verify_password(now["pw_hash"], pw)):
            break
        u = now
    # (outside the transaction: a failed sign-in is kept on a connection of its own, alerts.record)
    sec.throttle.fail(*keys)
    _audit("login.fail", request, u, step="password", reason="password changed or account disabled while checked")
    raise HTTPException(401, "Wrong username or password.")


def second_step(db, u, first, checked_at=True, once=None, identity=None):
    """The second step's answer after a right first one (first: "password", or "oidc" for a sign-in provider's that
    didn't say it used more than one factor, #1109), where account u has a code or a passkey; else None. checked_at:
    when the first step last checked its person, as _start_session takes it (the provider's auth_time, #1187). once:
    the password typed was the account's one-time password (_OneTimeTyped.digest), for the session the ticket starts.
    The account is read again here (#1568's review): u was read before the slow password or provider check, and a
    second factor turned on meanwhile must be asked for. identity: after the provider, its (issuer, subject). The
    ticket keeps what the first step checked, for the second to confirm as it starts its session (_first_still)."""
    u = db.execute("SELECT * FROM users WHERE id=?", (u["id"],)).fetchone()
    keys_n = passkeys.count(db, u["id"])
    if not (u["totp_secret"] or keys_n):
        return None
    proof = identity if first == "oidc" else sec.token_hash(u["pw_hash"])   # (the hash as checked: read in its transaction)
    return {"two_factor": True, "ticket": _tickets.issue(u["id"], first, checked_at, once, proof),
            "methods": {"code": bool(u["totp_secret"]), "passkey": keys_n > 0,
                        **({"codes_stopped": True} if accounts.codes_stopped(u) else {}),   # (#928: a recovery code still works)
                        "sites": passkeys.sites(db, u["id"])}}   # where they were made, for a page at 127.0.0.1 (#535)


def _first_still(db, uid, first, proof):
    """(#1727's review) Read in the transaction that starts a second step's session: whether the account isn't
    disabled and its first step still holds: the password's hash it checked unchanged (proof: its digest, as the
    ticket keeps it), or the sign-in provider's identity (proof: issuer and subject) still linked to it."""
    if first == "oidc":
        return bool(proof) and oidc.still_linked(db, *proof, uid)
    r = db.execute("SELECT pw_hash FROM users WHERE id=? AND disabled=0", (uid,)).fetchone()
    return bool(r and r["pw_hash"] and proof) and secrets.compare_digest(sec.token_hash(r["pw_hash"]), proof)


class _Tickets:
    """Between a correct password and a correct code: a short-lived, single-account ticket. In memory (a restart
    means entering the password again); five wrong codes and it's gone, besides the sign-in throttle. Dropping an
    account's sessions (password change, passkey removed, sign out other devices, admin reset/disable) invalidates
    every in-flight ticket for that account (#1566)."""
    TTL, TRIES, MAX = 300, 5, 10000

    def __init__(self):
        self._t, self._gen, self._lock = {}, {}, threading.Lock()

    def issue(self, uid, first="password", checked_at=True, once=None, proof=None):
        token, now = sec.new_token(), dbm.now()
        with self._lock:
            if len(self._t) >= self.MAX:
                self._t = {k: v for k, v in self._t.items() if v[1] > now}
            self._t[sec.token_hash(token)] = [uid, now + self.TTL, 0, first, checked_at, once, self._gen.get(uid, 0), proof]
        return token

    def _valid(self, h, now):
        t = self._t.get(h)
        return t if t and t[1] > now and t[6] == self._gen.get(t[0], 0) else None

    def get(self, token):
        now = dbm.now()
        with self._lock:
            t = self._valid(sec.token_hash(token or ""), now)
            return t[0] if t else None

    def consume(self, token):
        """Take a valid ticket once, atomically, returning (uid, first, checked_at, once, proof) or None."""
        h, now = sec.token_hash(token or ""), dbm.now()
        with self._lock:
            t = self._valid(h, now)
            if not t:
                return None
            del self._t[h]
            return t[0], t[3], t[4], t[5], t[7]

    def invalidate(self, uid):
        """Drop every in-flight ticket for account uid and advance its generation (#1566)."""
        with self._lock:
            self._gen[uid] = self._gen.get(uid, 0) + 1
            for k in [k for k, v in self._t.items() if v[0] == uid]:
                del self._t[k]

    def failed(self, token):
        with self._lock:
            h = sec.token_hash(token or "")
            t = self._t.get(h)
            if t:
                t[2] += 1
                if t[2] >= self.TRIES:
                    del self._t[h]


_tickets = _Tickets()
accounts._on_sign_out = lambda uid: _tickets.invalidate(uid)


class _OneTimeTyped:
    """(0.3.0's security pass of #1430) The sessions whose sign-in typed the account's one-time password at
    /api/login (a second step after it or not): only these replace it without typing it again (change_password). Not
    a passkey or a sign-in provider's on its own, which an admin's reset keeps (it may follow a lost phone). Each with
    a digest of the stored password it matched, so another reset since undoes it. In memory, for the fresh check's
    minutes: after a restart the one-time password is asked for as Current password, as it is later."""
    MAX = 10000

    def __init__(self):
        self._s, self._lock = {}, threading.Lock()

    @staticmethod
    def digest(db, uid):
        r = db.execute("SELECT pw_hash FROM users WHERE id=?", (uid,)).fetchone()
        return sec.token_hash(r[0]) if r and r[0] else None

    def mark(self, sid, once):
        now = dbm.now()
        with self._lock:
            if len(self._s) >= self.MAX:
                self._s = {k: v for k, v in self._s.items() if v[1] > now}
            if len(self._s) < self.MAX:   # (full: not marked, so asked for it)
                self._s[sid] = (once, now + config.setting("REAUTH_MINUTES") * 60)

    def typed(self, s):
        """Whether session s (a _session row) typed its account's one-time password at sign-in, within the minutes."""
        with self._lock:
            m = self._s.get(s["sid"])
        return bool(m and m[1] > dbm.now() and s["pw_hash"] and m[0] == sec.token_hash(s["pw_hash"]))


_one_time_typed = _OneTimeTyped()


class LoginCode(BaseModel):
    ticket: str
    code: str


@app.post("/api/login/code")
def login_code(body: LoginCode, request: Request, response: Response, db=Depends(get_db)):
    """The second step: a code from the authenticator app, or a recovery code."""
    ticket = body.ticket[:200]
    uid = _tickets.get(ticket)
    u = db.execute("SELECT * FROM users WHERE id=? AND disabled=0", (uid,)).fetchone() if uid else None
    if not u or not u["totp_secret"]:
        raise said.Coded(401, "That took too long. Enter your password again.", "took_too_long_password")
    keys = sec.code_keys(uid, _client_ip(request))
    code = twofactor.looks_like_code(body.code)
    if code and accounts.codes_stopped(u):   # (#928: before the throttle, whose wait wouldn't help)
        _audit("login.fail", request, u, step="code", reason="codes stopped")
        raise HTTPException(401, accounts.CODES_STOPPED)
    if (w := sec.throttle.wait(*keys)):
        _audit("login.throttled", request, u, step="code")
        raise HTTPException(429, f"Too many wrong codes. Try again in {w} seconds.", headers={"Retry-After": str(w)})
    out = {"must_change_pw": must_change(db, u)}
    if code:
        n = accounts.code_try(db, uid)   # counted before it's checked (#928)
        if n is None:
            raise HTTPException(401, accounts.CODES_STOPPED)
        secret = crypto.dec(u["totp_secret"])
        step = twofactor.verify(secret, body.code, u["totp_last_step"])
        if step is not None and not accounts.code_right(db, uid, step):   # sent twice at once: the other took it (#1213)
            step = None
        if step is None:
            sec.throttle.fail(*keys)
            _tickets.failed(ticket)
            _audit("login.fail", request, u, step="code",
                   reason="code already used" if twofactor.verify(secret, body.code) is not None else "wrong code")
            if n >= twofactor.STOP_AFTER:
                _codes_stopped_now(request, db, u)
                raise HTTPException(401, "That code isn't right either. " + accounts.CODES_STOPPED)
            raise HTTPException(401, "That code isn't right. Check your authenticator app's time, or use a recovery code.")
        taken = _tickets.consume(ticket)
        if not taken:
            raise said.Coded(401, "That took too long. Enter your password again.", "took_too_long_password")
    else:
        rows = db.execute("SELECT code_hash FROM recovery_codes WHERE user_id=? AND used_at IS NULL", (uid,)).fetchall()
        match = next((r[0] for r in rows if twofactor.recovery_matches(r[0], body.code)), None)
        if match is None:
            sec.throttle.fail(*keys)
            _tickets.failed(ticket)
            _audit("login.fail", request, u, step="recovery code")
            raise HTTPException(401, "That recovery code isn't right, or it was used already.")
        taken = _tickets.consume(ticket)
        if not taken:
            raise said.Coded(401, "That took too long. Enter your password again.", "took_too_long_password")
    _, first, _, once, proof = taken
    hit = None
    # (#1727's review) started in one transaction with the first step still holding (_first_still): a password changed,
    # an identity unlinked or the account disabled since the ticket was taken, and it's refused as a ticket gone stale
    with dbm.transaction(db):
        if (still := _first_still(db, uid, first, proof)) and not code:
            hit = db.execute("UPDATE recovery_codes SET used_at=? WHERE user_id=? AND code_hash=? AND used_at IS NULL",
                             (dbm.now(), uid, match)).rowcount
            if hit:
                accounts.code_right(db, uid)   # the authenticator's codes work again (#928)
                # a recovery code may mean a lost phone: end every other sign-in; its new notification topic said (#1558)
                out.update(_topic_new(accounts.sign_out_everywhere(db, uid)))
                out["recovery_codes_left"] = left = db.execute(
                    "SELECT COUNT(*) FROM recovery_codes WHERE user_id=? AND used_at IS NULL", (uid,)).fetchone()[0]
                activity.log(db, "2fa.recovery", u, detail={"left": left}, ip=_client_ip(request))
        if still and (code or hit):
            sec.throttle.clear(keys[0])
            device = _remember_device(request, response, db, uid)
            _start_session(request, response, db, uid, first + " + " + ("code" if code else "recovery code"), once=once, device_hash=device)
    if not still:   # (outside the transaction: a failed sign-in is kept on a connection of its own, alerts.record)
        sec.throttle.fail(*keys)
        _audit("login.fail", request, u, step="code" if code else "recovery code", reason="first step changed while checked")
        raise said.Coded(401, "That took too long. Enter your password again.", "took_too_long_password")
    if not (code or hit):
        sec.throttle.fail(*keys)
        _audit("login.fail", request, u, step="recovery code")
        raise HTTPException(401, "That recovery code isn't right, or it was used already.")
    return out


def _codes_stopped_now(request, db, u):
    """The wrong code that made twofactor.STOP_AFTER (#928): in the security log and the install's activity log, where
    admins see it, as their notice does (alerts.codes_stopped) and the person's sign-in and Account page."""
    _audit("2fa.stopped", request, u, wrong=twofactor.STOP_AFTER)
    activity.log(db, "2fa.stopped", u, detail={"wrong": twofactor.STOP_AFTER}, ip=_client_ip(request))


def _code_checked(request, db, s, code, action):
    """A code from the authenticator app of signed-in account s, for the fresh check or new recovery codes (#928):
    counted, and refused once its codes have stopped. Returns its step, or None for a wrong one."""
    if accounts.codes_stopped(s):
        raise HTTPException(409 if action == "new recovery codes" else 403,
               f"Codes from your authenticator app are stopped for this account: {twofactor.STOP_AFTER} wrong codes "
               "were entered since its last right one. " + ("Use your password or a passkey instead." if action == "fresh check"
               else "Sign in once with a recovery code to use them again, or ask an admin to reset your two-factor sign-in."))
    n = accounts.code_try(db, s["id"])
    step = twofactor.verify(crypto.dec(s["totp_secret"]), code, s["totp_last_step"]) if n is not None else None
    if step is None or not accounts.code_right(db, s["id"], step):   # (#1213: or taken meanwhile by the same code)
        if n is not None and n >= twofactor.STOP_AFTER:
            _codes_stopped_now(request, db, s)
        return None
    return step


class PasskeyStart(BaseModel):
    ticket: Optional[str] = None   # after a correct password; without one, a passkey signs in on its own


class PasskeyFinish(BaseModel):
    state: str
    credential: dict
    ticket: Optional[str] = None


@app.post("/api/login/passkey/options")
def login_passkey_options(body: PasskeyStart, request: Request, db=Depends(get_db)):
    if not body.ticket:   # (#1109) a passkey on its own is a sign-in; after a first step, it's the second
        _oidc_only(db, request, "passkey")
    uid = None
    if body.ticket:
        uid = _tickets.get(body.ticket[:200])
        if not uid:
            raise said.Coded(401, "That took too long. Enter your password again.", "took_too_long_password")
    ip = _client_ip(request)
    opt_keys = sec.passkey_keys(ip, _known_device(request, db, None, any_account=True), uid=uid, step="passkey-options")
    if (w := sec.throttle.take(*opt_keys)):
        _audit("login.throttled", request, step="passkey")
        raise HTTPException(429, f"Too many passkey requests. Try again in {w} seconds.", headers={"Retry-After": str(w)})
    try:
        state, options = passkeys.authentication_options(db, request.headers.get("origin"), uid,
                                                         ticket=body.ticket[:200] if uid else None, ip=ip)
    except passkeys.PasskeyError:
        sec.throttle.give_back(*opt_keys)
        raise
    return {"state": state, "options": options}


@app.post("/api/login/passkey")
def login_passkey(body: PasskeyFinish, request: Request, response: Response, db=Depends(get_db)):
    """Sign in with a passkey: the step after the password or the sign-in provider (with the ticket), or on its own."""
    if not body.ticket:
        _oidc_only(db, request, "passkey")
    ip, device = _client_ip(request), _known_device(request, db, None, any_account=True)
    keys = sec.passkey_keys(ip, device)
    if (w := sec.throttle.wait(*keys)):
        _audit("login.throttled", request, step="passkey")
        raise HTTPException(429, f"Too many failed sign-ins. Try again in {w} seconds.", headers={"Retry-After": str(w)})
    want = None
    ticket = body.ticket[:200] if body.ticket else None
    if ticket:
        want = _tickets.get(ticket)
        if not want:
            raise said.Coded(401, "That took too long. Enter your password again.", "took_too_long_password")
    opt_keys = sec.passkey_keys(ip, device, uid=want, step="passkey-options")
    try:
        uid, name, person = passkeys.authenticate(db, body.state[:200], body.credential, ticket=ticket)
    except passkeys.PasskeyError as e:
        if not e.counted:   # (#1187's review) a state that matches nothing: not counted, nor kept as a failed sign-in
            _audit("login.refused", request, warn=False, step="passkey", reason=str(e)[:200])
            raise
        sec.throttle.give_back(*opt_keys)   # the server-issued challenge was used up
        sec.throttle.fail(*keys)
        if ticket:
            _tickets.failed(ticket)
        _audit("login.fail", request, step="passkey", reason=str(e)[:200])
        raise
    sec.throttle.give_back(*opt_keys)
    if want is not None and uid != want:   # the state was issued for this ticket's account, so this can't happen
        raise said.Coded(401, passkeys.STALE, "passkey_unknown")
    u = db.execute("SELECT * FROM users WHERE id=? AND disabled=0", (uid,)).fetchone()
    if not u:
        sec.throttle.fail(*keys)
        _audit("login.fail", request, step="passkey", reason="account disabled", uid=uid)
        raise HTTPException(401, "That account can't sign in.")
    if ticket:
        taken = _tickets.consume(ticket)
        if not taken or taken[0] != uid:
            raise said.Coded(401, "That took too long. Enter your password again.", "took_too_long_password")
        _, first, checked_at, once, proof = taken
        # (#1187's review) fresh from now only where the passkey verified its person (a PIN or a fingerprint) or the first
        # step was typed here: after a provider's sign-in, a tap alone keeps the provider's time, as its sign-in would
        if person:
            checked_at = True
    else:
        first, checked_at, once, proof = None, True, None, None   # (a passkey on its own types no one-time password)
    # (#1727) started in one transaction with the passkey still there and its account not disabled: removed (or the
    # account disabled) while it was checked, the sign-in is refused as a passkey not registered here is, as it would
    # be after; else the removal's sign-out ends this session. As the second step, its first step still holding too
    # (_first_still, #1727's review), else refused as a ticket gone stale
    with dbm.transaction(db):
        there = db.execute("SELECT 1 FROM passkeys JOIN users ON users.id=passkeys.user_id WHERE credential_id=? "
                           "AND user_id=? AND disabled=0", (body.credential["id"][:1400], uid)).fetchone()
        if (same := there and (not ticket or _first_still(db, uid, first, proof))):
            device = _remember_device(request, response, db, uid)
            _start_session(request, response, db, uid, first + " + passkey" if first else "passkey", checked_at=checked_at, once=once, device_hash=device)
    if not same:
        sec.throttle.fail(*keys)
        _audit("login.fail", request, step="passkey", uid=uid, reason="passkey removed or account disabled while checked"
               if not there else "first step changed while checked")
        raise said.Coded(401, passkeys.STALE if not there else "That took too long. Enter your password again.",
                         "passkey_unknown" if not there else "took_too_long_password")
    return {"must_change_pw": must_change(db, u), "username": u["username"]}


def _known_device(request, db, u, any_account=False):
    """The device-cookie hash, when this browser has signed in to account u before (any_account: to any account,
    for a return from the sign-in provider or a passkey, which say whose only after it's counted); else None."""
    token = request.cookies.get(config.DEVICE_COOKIE)
    if not (u or any_account) or not token or len(token) > 200:
        return None
    h = sec.token_hash(token)
    r = db.execute("SELECT 1 FROM devices WHERE token_hash=? AND last_seen>?" + ("" if any_account else " AND user_id=?"),
                   (h, dbm.now() - config.DEVICE_DAYS * 86400) + (() if any_account else (u["id"],))).fetchone()
    return h if r else None


def _remember_device(request, response, db, uid):
    """Mark this browser as one account uid signs in from. A browser already known for any account keeps its
    token and gains a row for this one too, so on a shared tablet every person who signs in stays known."""
    now = dbm.now()
    token = request.cookies.get(config.DEVICE_COOKIE)
    if not token or len(token) > 200 or not db.execute(
            "SELECT 1 FROM devices WHERE token_hash=? AND last_seen>?", (sec.token_hash(token), now - config.DEVICE_DAYS * 86400)).fetchone():
        token = sec.new_token()   # only reuse tokens this server issued
    h = sec.token_hash(token)
    db.execute("DELETE FROM devices WHERE last_seen<=?", (now - config.DEVICE_DAYS * 86400,))
    db.execute("""INSERT INTO devices(token_hash, user_id, created, last_seen) VALUES(?, ?, ?, ?)
                  ON CONFLICT(token_hash, user_id) DO UPDATE SET last_seen=excluded.last_seen""", (h, uid, now, now))
    # only ever sent to the sign-in endpoint; it lets nobody in, it only keeps this browser's tries apart.
    # Set again on every sign-in, so a browser in use keeps it as long as the server does.
    response.set_cookie(config.DEVICE_COOKIE, token, max_age=config.DEVICE_DAYS * 86400, path=config.url_base() + "/api/login",
                        httponly=True, samesite="strict", secure=_secure(request))
    return h


@app.post("/api/logout")
def logout(request: Request, response: Response, db=Depends(get_db)):
    if config.DEMO:   # (#1176) the demo's visitor stays signed in: signing out ends no session and writes nothing
        return {"ok": True}
    for name in config.session_cookies():
        if (token := request.cookies.get(name)) and len(token) <= 200:
            db.execute("DELETE FROM sessions WHERE token_hash=?", (sec.token_hash(token),))
    name, path = config.session_cookie(False)
    response.delete_cookie(name, path=path, httponly=True, samesite="strict", secure=_secure(request))
    if _secure(request):
        name, path = config.session_cookie(True)
        response.delete_cookie(name, path=path, httponly=True, samesite="strict", secure=True)
    from . import routes_oidc   # (#1526) the sign-in provider asks who it is next time
    routes_oidc.signed_out(request, response, db)
    return {"ok": True}


# ---------------------------------------------------------------- the signed-in account

def _profiles_for(db, uid):
    """Each profile shared with uid, by name; the demo profile (#1101: "demo": true) last, so a person's own is the
    one shown first. On a phone each has its "made" too: the same for as long as it's that profile, whatever it's called and in
    a backup too, and another for another one that has its number, so the app never takes one person for another. It's made of
    the profile's uid, which no page is given. There they're read from their own table alone, every one that can be: what's
    known of them beside it gives way to its default where it's damaged (phone.past)."""
    if config.PHONE:
        return _phones_profiles(db)[0]
    did = demo.profile_id(db)
    rows = [dict(r) for r in db.execute(
        """SELECT p.id, p.name, m.role, (SELECT COUNT(*) FROM memberships x WHERE x.profile_id = p.id) AS members,
                  EXISTS(SELECT 1 FROM series s WHERE s.profile_id = p.id) AS labs
           FROM memberships m JOIN profiles p ON p.id = m.profile_id WHERE m.user_id=? ORDER BY p.name COLLATE NOCASE, p.id""", (uid,))]
    # "empty": its records tabs with nothing in them, which give their place in a phone's bar to those with records on
    # every page (#1103, nav.js phoneSlots): Body and activity with no watch or scale data, Labs with no lab results
    return sorted(({**{k: v for k, v in r.items() if k != "labs"}, "demo": r["id"] == did,
                    "empty": [t for t, none in (("health", not watch_store.has(db, r["id"])), ("labs", not r["labs"])) if none]}
                   for r in rows), key=lambda r: r["demo"])


def _phones_profiles(db, met=None):
    """_profiles_for's on a phone: (them, whether some of the table couldn't be read). met: told of what else is damaged."""
    from . import phone_damage
    (there, hurt), out = phone_damage.people(db), []
    for pid, name, uid in there:
        def labs(pid=pid):
            return db.execute("SELECT EXISTS(SELECT 1 FROM series WHERE profile_id=?)", (pid,)).fetchone()[0]
        has = (("health", phone.past(watch_store.has, db, pid, default=True, met=met)), ("labs", phone.past(labs, default=True, met=met)))
        out.append({"id": pid, "name": name, "role": "owner", "made": hashlib.sha256(b"sanguity profile\x00" + (uid or "").encode()).hexdigest()[:16],
                    "members": 1, "demo": False, "empty": [t for t, some in has if not some]})
    return sorted(out, key=lambda p: (p["name"].encode().lower(), p["id"])), hurt


@app.get("/api/me")
def me(s=Depends(any_user), db=Depends(get_db)):
    hurt = []   # on a phone what's damaged of all that's said beside the profiles gives its default, and is told of ("damaged")

    def got(do, *args, default=None):
        return phone.past(do, *args, default=default, met=hurt.append)
    required = accounts.two_factor_required(db)
    second = got(accounts.has_second_factor, db, s, default=False)
    needs_2fa = required and not accounts.signed_in_with_two(db, s)   # (#1109: this sign-in's provider's counts)
    from . import household
    if must_change(db, s) or needs_2fa:
        mine = []
    elif config.PHONE:
        mine, lacks = _phones_profiles(db, hurt.append)
        hurt += [True] * lacks
    else:
        mine = _profiles_for(db, s["id"])
    out = {"user": {"id": s["id"], "username": s["username"], "is_admin": bool(s["is_admin"]),
                    "must_change_pw": must_change(db, s), "two_factor": second,
                    "needs_two_factor": needs_2fa, "admin_needs_two_factor": accounts.admin_needs_second_factor(db, s)},
           "two_factor_required": required, "reauth_minutes": config.setting("REAUTH_MINUTES"),
           "session": sign_in_lengths(), "may_create_profiles": got(may_create_profiles, db, s, default=True),   # (#1001: You → Sign-in and security, New profile)
           "profiles": mine,
           "household_start": got(household.opens_first, db, s["id"], mine, default=False),   # (household 4, #1669) app.js opens Household at the root
           "password_min": got(_password_min, db, s, default=config.VARS["PASSWORD_MIN_LENGTH"].default),
           "session_ends": clock.shown((ends := got(_session_ends, db, s, default=(s["expires"], False)))[0]),   # (#1751: on the page's clock)
           "session_left": ends[0] - dbm.now(),   # (#1202) the seconds to it, by the server's clock: a device's may be off
           "session_idle_end": ends[1],   # (#1593) whether it's idle sign-out's, which use moves: the page's warning says so
           "connected_sources": got(settings.connected_sources, default=False),   # (#1096) whether any page offers them: on or off, no more
           "sign_in_provider": got(oidc.brief, db),   # (#1109) the provider's button name and whether it's the only way in, or None
           "version": (ver := general.version())["version"],   # the records page's foot (None: a checkout or a build without one)
           "label": ver["label"],   # (#1405) how it's named to anyone signed in: "0.3.0", or "0.3.0-dev (abc1234)"
           "stage": general.STAGE or None,   # (#1196) beside it: "beta"
           "instance_name": got(settings.install_value, "instance.name") or None,   # (#1159) the title's and the top bar's
           "update": _update_for(db, s),   # (#1159) admins: a newer release, when checking for them is on
           "updated": _updated_for(db, s),   # (#1597) admins: "Updated to X.Y.Z" once, after an update (nav.js)
           "updating": {"to": f["to"]} if (f := updater.frozen()) else None,   # (#1598) everyone: changes held while updating
           "update_ended": _update_ended_for(db, s),   # (#1598) admins: a went-back or stuck run until dismissed
           "calendar_feeds": got(calendar.count_for, db, s["id"], default=0),   # what changing the password or removing a passkey ends (#597)
           # the install's HTTPS address (PUBLIC_ORIGINS), for "install from this address" on a plain-HTTP page (#56)
           "https_address": next((o for o in sorted(config.setting("PUBLIC_ORIGINS")) if o.startswith("https://")), None),
           # backups late or failing (#200), or off-site copies late, failing or missing (#156): the Admin menu item
           # says so, for admins who may use it
           "backups_late": accounts.is_admin(db, s) and not (must_change(db, s) or needs_2fa)
                           and (backup_jobs.late(db) or offsite_jobs.late(db)),
           "offsite_kept": got(_offsite_kept, db, s) if mine else None}   # (#156) deleting a profile says how long copies keep it
    if config.PHONE:
        out["damaged"] = phone.told(db, s["id"], bool(hurt))   # for the app to say once each time it's opened
    if config.DEMO:
        out["demo"] = True   # (#1176) the pages' banner and the You page read it (slice 6)
    return out


def _offsite_kept(db, s):
    """(#156, off-site 4, Q8 a) For anyone deleting a profile: how long off-site copies keep its records, the longest
    of the months, weeks and days kept and the lock (today's, or a longer one still holding: offsite.lock_most), as
    {"months"}, {"weeks"} or {"days"}; {"storage": True} when the storage's own rule deletes them; None while off-site
    copies are off. Never where the storage is."""
    have = settings.install_values(db, "offsite.")
    from . import offsite, offsite_jobs
    left = {"left": True} if offsite_jobs.copies_left(db, _offsite_here(db)) else {}   # (copies sent earlier, to a place no longer in use)
    if have["offsite.kind"] == "off":
        return left or None
    if have["offsite.deletes"] == "storage":
        return {"storage": True, **left}
    lock = max(have["offsite.lockDays"], offsite.lock_days_at(offsite.lock_most(db), dbm.now()))
    spans = [(have["offsite.keepMonthly"], "months", 31), (have["offsite.keepWeekly"], "weeks", 7),
             (have["offsite.keepDaily"], "days", 1), (lock, "days", 1)]
    n, unit, _ = max(spans, key=lambda x: x[0] * x[2])
    return {**({unit: n} if n else {"days": 1}), **left}   # (none kept by day, week or month: the newest copy alone)


def _offsite_here(db):
    """The target id of the place copies go to now, None while off-site copies are off or can't be read."""
    from . import offsite_jobs
    try:
        cfg = offsite_jobs.config(db)
    except offsite_jobs.Refused:
        return None
    return None if cfg is None else offsite_jobs.target_id(cfg)


def _update_for(db, s):
    """(#1159) For an admin, while checking for new versions is on: {"version", "url"} of a newer release, else None;
    a check is started in the background when the last is a day old (updates.py)."""
    if not accounts.is_admin(db, s):
        return None
    from . import updates
    updates.maybe_check(db)
    st = updates.state(db)
    return {"version": st["latest"], "url": st["url"]} if st["newer"] else None


def _updated_for(db, s):
    """(#1597) For an admin who may dismiss it (main.admin's checks: nothing left to set up first): {"version", "url"}
    of the version this server now runs, until an admin has dismissed it; else None. Asks nobody, so the check may be off."""
    if not accounts.is_admin(db, s) or must_change(db, s) or (accounts.two_factor_required(db) and not accounts.signed_in_with_two(db, s)):
        return None
    from . import updates
    return updates.updated(db)


def _update_ended_for(db, s):
    """(#1598) For an admin who may dismiss it (main.admin's checks): the latest run when it went back or got stuck and
    no admin has dismissed it yet; else None."""
    if not accounts.is_admin(db, s) or must_change(db, s) or (accounts.two_factor_required(db) and not accounts.signed_in_with_two(db, s)):
        return None
    return updater.ended(db)


def _session_ends(db, s):
    """When this sign-in ends (epoch seconds) if it isn't used again: the offline copy of records a device may keep
    (#56, www/js/offline.js) is deleted at this time even if the device never reaches the server again, and with idle
    sign-out on, an open page leaves at it (#1202, pwa.js SgIdle). Idle from its last use as _session noted it (a
    background request, #1063, isn't one), so a page asking on its own hears when the server will end it. With whether
    it's that idle end, which use moves, rather than the sign-in's own (#1593: the page's warning offers to stay signed
    in for that one only): (ends, idle_end)."""
    if config.DEMO:
        return s["expires"], False   # (#1176) the visitor's two hours; idle sign-out never ends it
    ends = min(s["expires"], s["s_created"] + _lifetime(db, s))
    if (idle := config.setting("SESSION_IDLE_MINUTES")):
        seen = db.execute("SELECT last_seen FROM sessions WHERE id=?", (s["sid"],)).fetchone()
        if (unused := (seen[0] if seen else dbm.now()) + idle * 60) < ends:
            return unused, True
    return ends, False


def _password_min(db, s):
    return config.setting("PASSWORD_MIN_LENGTH_2FA" if accounts.has_second_factor(db, s) else "PASSWORD_MIN_LENGTH")


class PasswordChange(BaseModel):
    current: str = ""   # (#1430) left out at a one-time password's replacing by the sign-in that typed it, while fresh
    new: str


@app.post("/api/me/password")
def change_password(body: PasswordChange, request: Request, s=Depends(any_user), db=Depends(get_db)):
    if accounts.temp_password_expired(s):   # (0.3.0's security pass of #1430) as it no longer signs in
        raise HTTPException(403, "This one-time password has expired. Ask an admin for a new one.")
    keys = sec.password_keys(s["username"], _client_ip(request))   # per account too (#931)
    if (w := sec.throttle.take(*keys)):   # (counted before it's checked, #1213)
        raise HTTPException(429, f"Too many wrong passwords. Try again in {w} seconds.")
    # (#1430) replacing a one-time password just typed at sign-in (_OneTimeTyped: not a passkey's or a sign-in
    # provider's on its own): not asked for again while that sign-in is fresh (the fresh check's minutes); later, or
    # for any other change, the current password is
    first = (must_change(db, s) and s["temp_pw_expires"] and not body.current and _one_time_typed.typed(s)
             and (s["verified_at"] or 0) > dbm.now() - config.setting("REAUTH_MINUTES") * 60)
    if first:
        sec.throttle.give_back(*keys)   # (no password checked: not a guess)
    elif s["must_change_pw"] and not body.current:
        sec.throttle.give_back(*keys)
        raise HTTPException(403, "Type the one-time password you signed in with, as Current password." if s["temp_pw_expires"]
                            else "Type your current password, as Current password.")   # (held for a short password)
    typed = None if first else (accounts.temp_password_said(body.current[:config.PASSWORD_MAX]) if s["temp_pw_expires"]
                                else body.current[:config.PASSWORD_MAX])   # (a one-time one as at sign-in)
    if not first and not _password_right(keys, s["pw_hash"], typed):
        _audit("reauth.fail", request, s, action="change password")
        raise HTTPException(403, "Your current password is wrong.")
    if (p := sec.password_problem(body.new, s["username"], _password_min(db, s))):
        raise HTTPException(400, p)
    if sec.verify_password(s["pw_hash"], body.new):
        raise HTTPException(400, "Choose a password different from the current one.")
    pw = sec.hash_password(body.new)

    def change(checked):   # (#1727's review) only over the hash its current password was checked against
        db.execute("UPDATE users SET pw_hash=?, must_change_pw=0, temp_pw_expires=NULL, pw_short=?, totp_pending=NULL WHERE id=? AND pw_hash IS ?",   # (#1435)
                   (pw, int(len(body.new) < config.setting("PASSWORD_MIN_LENGTH")), s["id"], checked))
        # its calendar feeds end too (#597, the owner's decision), as signing out everywhere ends them (#590): a password
        # is changed when someone else may have had it, and so may a feed's address; the page said how many beforehand;
        # and their notification topic is made new (#1130), for the same reason
        out = accounts.sign_out_others(db, s)
        activity.log(db, "password", s, ip=_client_ip(request))
        return out
    n, feeds, topic = _session_holds(db, s, typed, change)
    return {"ok": True, "signed_out_elsewhere": n, "calendar_feeds": feeds, **_topic_new(topic)}


def _topic_new(renewed):
    """(#1194, #1558) A reply's word that the person's notification topic is new, for the page to say: subscribe again
    (a password change, a passkey removed, Sign out all other devices, two-factor sign-in turned off, a recovery code's
    sign-in; an admin's reset or unlinking only marks it, notify.renew, as its person isn't there to read it); only
    while a notification server is set, as the page's Notifications section is only then shown (renewed either way)."""
    from . import notify
    return {"notify_topic": True} if renewed and notify.configured() else {}


class FreshCheck(BaseModel):
    secret: str   # the password, or a current code from the authenticator app


def _verified(db, s, stepped=False):
    """The fresh check passed now. stepped (#1109): with a code, a passkey or the sign-in provider, not the password
    (stepped_at: what stands in for the password while Sign in with OIDC only is on, _password)."""
    now = dbm.now()
    db.execute("UPDATE sessions SET verified_at=?, stepped_at=CASE WHEN ? THEN ? ELSE stepped_at END WHERE id=?",
               (now, int(stepped), now, s["sid"]))
    return {"ok": True, "until": now + config.setting("REAUTH_MINUTES") * 60}


@app.post("/api/me/reauth")
def reauth(body: FreshCheck, request: Request, s=Depends(user), db=Depends(get_db)):
    """The fresh check before a powerful admin action (see fresh): the password, or a code from the app."""
    if s["totp_secret"] and twofactor.looks_like_code(body.secret):   # no password is 6 digits (8 at least)
        keys = sec.code_keys(s["id"], _client_ip(request))
        if (w := sec.throttle.wait(*keys)) and not accounts.codes_stopped(s):
            raise HTTPException(429, f"Too many wrong codes. Try again in {w} seconds.", headers={"Retry-After": str(w)})
        if _code_checked(request, db, s, body.secret, "fresh check") is None:
            sec.throttle.fail(*keys)
            _audit("reauth.fail", request, s, action="fresh check", step="code")
            raise HTTPException(403, "That code isn't right, or it was used already. Wait for the next one.")
    elif oidc.only(db):   # (#1109) no password signs in, so none confirms it's you: a code, a passkey or the provider
        raise HTTPException(403, f"Passwords are off while Sign in with {oidc.load(db)['label']} only is on: confirm it's you "
                                 "with a code from your authenticator app, a passkey or the provider instead.")
    else:
        keys = sec.password_keys(s["username"], _client_ip(request))   # per account too (#931)
        if (w := sec.throttle.take(*keys)):   # (counted before it's checked, #1213)
            raise HTTPException(429, f"Too many wrong passwords. Try again in {w} seconds.", headers={"Retry-After": str(w)})
        if not _password_right(keys, s["pw_hash"], body.secret[:config.PASSWORD_MAX]):
            _audit("reauth.fail", request, s, action="fresh check", step="password")
            raise HTTPException(403, "Your password is wrong." + (" Or enter a code from your authenticator app."
                                                                 if s["totp_secret"] else ""))
        return _verified(db, s)
    return _verified(db, s, stepped=True)   # (a code)


@app.post("/api/me/reauth/passkey/options")
def reauth_passkey_options(request: Request, s=Depends(user), db=Depends(get_db)):
    state, options = passkeys.authentication_options(db, request.headers.get("origin"), s["id"], fresh=True)   # verifying the person (#930)
    return {"state": state, "options": options}


@app.post("/api/me/reauth/passkey")
def reauth_passkey(body: PasskeyFinish, request: Request, s=Depends(user), db=Depends(get_db)):
    """The fresh check with one of the account's own passkeys, which must verify the person (#930: a PIN or a
    fingerprint, as the password it stands in for would; a tap alone on a key left plugged in isn't enough)."""
    keys = sec.passkey_keys(_client_ip(request), uid=s["id"])
    if (w := sec.throttle.wait(*keys)):
        raise HTTPException(429, f"Too many failed tries. Try again in {w} seconds.", headers={"Retry-After": str(w)})
    try:
        uid, _, _ = passkeys.authenticate(db, body.state[:200], body.credential, fresh=True)   # (its person verified)
    except passkeys.PasskeyError as e:
        if e.counted:
            sec.throttle.fail(*keys)
        _audit("reauth.fail", request, s, action="fresh check", step="passkey", reason=str(e)[:200])
        raise _still_signed_in(e)
    if uid != s["id"]:   # the state was issued for this account's passkeys, so this can't happen
        raise said.Coded(403, passkeys.STALE, "passkey_unknown")
    return _verified(db, s, stepped=True)


# ---------------------------------------------------------------- two-factor sign-in, for the signed-in account

class TwoFactorCode(BaseModel):
    code: str


class TwoFactorOff(BaseModel):
    password: str


class TwoFactorStart(BaseModel):
    password: str


class TwoFactorConfirm(BaseModel):
    code: str
    password: str   # again (the page keeps what was typed at the start): a secret left pending is no way in


def _session_holds(db, s, password, act):
    """(#1727's review) act(checked) in one transaction with s's session confirmed, for a change made with a password
    checked against s, which was read before that slow check: the session not ended meanwhile (a password change
    elsewhere, an admin's reset or disable), else 401, as for a session already ended; and the account's password hash
    still checked, the one password was checked against. Where only the hash changed (another device's sign-in rehashed
    it, or this change was sent twice), password is checked once more against the hash there now, outside the
    transaction, and act runs over that one; else 403, as the session is still signed in (#1224: never 401 for one).
    password None: none was typed, so a changed hash is refused. checked: the hash act's change goes over. -> act's"""
    checked = s["pw_hash"]
    for again in (False, True):
        with dbm.transaction(db):
            r = _session_account(db, s["id"], s["sid"])
            if not r:
                raise said.Coded(401, "Not signed in.", "not_signed_in")
            if r["pw_hash"] == checked:
                return act(checked)
        if again or password is None or not r["pw_hash"] or not sec.verify_password(r["pw_hash"], password):
            raise HTTPException(403, "Your password was changed meanwhile, in another window or on another device. "
                                     "Type the one it is now, then try again.")
        checked = r["pw_hash"]


def _password(request, db, s, password, action):
    """The person's password, checked before a change to how they sign in (#590): throttled as sign-in is, and a wrong
    one is in the security log as reauth.fail. While Sign in with OIDC only is on (#1109), when no password signs in,
    a fresh check with a code, a passkey or the provider in the last REAUTH_MINUTES instead (stepped_at; never a
    sign-in's): else 403 reauth_required, which the page asks for."""
    if oidc.only(db):
        if (s["stepped_at"] or 0) <= dbm.now() - config.setting("REAUTH_MINUTES") * 60:
            _audit("reauth.needed", request, s, warn=False, action=action)
            raise HTTPException(403, "reauth_required")
        return
    keys = sec.password_keys(s["username"], _client_ip(request))   # per account too (#931)
    if (w := sec.throttle.take(*keys)):   # (counted before it's checked, #1213)
        raise HTTPException(429, f"Too many wrong passwords. Try again in {w} seconds.")
    if not _password_right(keys, s["pw_hash"], password[:config.PASSWORD_MAX]):
        _audit("reauth.fail", request, s, action=action)
        raise HTTPException(403, "Your password is wrong.")


@app.get("/api/me/2fa")
def two_factor_state(s=Depends(settled), db=Depends(get_db)):
    left = db.execute("SELECT COUNT(*) FROM recovery_codes WHERE user_id=? AND used_at IS NULL", (s["id"],)).fetchone()[0]
    return {"on": bool(s["totp_secret"]), "recovery_codes_left": left if s["totp_secret"] else 0,
            "required": accounts.two_factor_required(db), "passkeys": passkeys.count(db, s["id"]),
            "codes_stopped": accounts.codes_stopped(s)}   # (#928)


PENDING_KEEP = 30 * 60   # (#1435) how long a key waiting to be confirmed is given again


def pending_key(u):
    """(#1435) The key waiting to be confirmed and when it was made: ("SECRET@time"; one from before, without a time,
    counts as old), or (None, 0)."""
    if not u["totp_pending"]:
        return None, 0
    secret, _, made = crypto.dec(u["totp_pending"]).partition("@")
    return secret, int(made) if made.isdigit() else 0


@app.post("/api/me/2fa/start")
def two_factor_start(body: TwoFactorStart, request: Request, s=Depends(settled), db=Depends(get_db)):
    """A new secret to scan; it takes effect only once a code from it is confirmed. The page draws its QR code from the
    otpauth address (www/js/qr.js, #495). Needs the password, as confirming does (#590): a session left signed in
    could otherwise turn on an app of its own, and with it the recovery codes, and lock its person out."""
    if s["totp_secret"]:
        raise HTTPException(409, "Two-factor sign-in is already on.")
    _password(request, db, s, body.password, "turn on two-factor sign-in")
    # (#1435) one waiting to be confirmed, made in the last PENDING_KEEP seconds, is given again (the page reloaded, or
    # Cancel then Turn on): the key scanned still works. An older one isn't, since someone else may have seen it; it's
    # cleared once confirmed, when two-factor sign-in is turned off, and when the password changes (accounts.py)
    def start(checked):   # (#1727's review) read and kept with the session confirmed: a password change clears it
        secret, made = pending_key(db.execute("SELECT totp_pending FROM users WHERE id=?", (s["id"],)).fetchone())
        if not secret or made < dbm.now() - PENDING_KEEP:
            secret, made = twofactor.new_secret(), dbm.now()
        db.execute("UPDATE users SET totp_pending=? WHERE id=?", (crypto.enc(f"{secret}@{made}"), s["id"]))
        return secret
    secret = _session_holds(db, s, body.password[:config.PASSWORD_MAX], start)
    link = twofactor.uri(secret, s["username"])
    return {"secret": secret, "uri": link}


@app.post("/api/me/2fa/confirm")
def two_factor_confirm(body: TwoFactorConfirm, request: Request, s=Depends(settled), db=Depends(get_db)):
    if s["totp_secret"]:
        raise HTTPException(409, "Two-factor sign-in is already on.")
    _password(request, db, s, body.password, "turn on two-factor sign-in")
    keys = sec.code_keys(s["id"], _client_ip(request), per_account=False)
    if (w := sec.throttle.wait(*keys)):
        raise HTTPException(429, f"Too many wrong codes. Try again in {w} seconds.")
    step = twofactor.verify(pending_key(s)[0], body.code)
    if step is None:
        sec.throttle.fail(*keys)
        raise HTTPException(400, "That code doesn't match. Scan the QR code again, and check the time on your phone.")

    def confirm(checked):   # (#1750) with the session confirmed: an account disabled meanwhile doesn't turn it on
        # only over the pending secret this request checked: Confirm pressed twice used to copy the emptied pending
        # secret over the new one, leaving two-factor sign-in off after the page said on (batch 2 review)
        if not db.execute("UPDATE users SET totp_secret=?, totp_pending=NULL, totp_last_step=?, totp_fails=0 "
                          "WHERE id=? AND totp_secret IS NULL AND totp_pending=?",
                          (crypto.enc(pending_key(s)[0]), step, s["id"], s["totp_pending"])).rowcount:
            if db.execute("SELECT totp_secret FROM users WHERE id=?", (s["id"],)).fetchone()[0]:
                raise HTTPException(409, "Two-factor sign-in is already on.")
            raise HTTPException(409, "A new QR code was made since this one, in another window. Scan the newest one and confirm its code.")
        codes = accounts.new_recovery_codes(db, s["id"])
        # (#1568) the account's first second factor: a session made with the password alone, which someone who knows
        # it may hold, doesn't outlast it (with a passkey, every session since passed a second step)
        n = 0 if passkeys.count(db, s["id"]) else accounts.end_other_sign_ins(db, s)
        activity.log(db, "2fa.on", s, ip=_client_ip(request))
        return codes, n
    codes, n = _session_holds(db, s, body.password[:config.PASSWORD_MAX], confirm)
    return {"recovery_codes": codes, "signed_out_elsewhere": n}


@app.post("/api/me/2fa/recovery-codes")
def two_factor_new_codes(body: TwoFactorCode, request: Request, s=Depends(settled), db=Depends(get_db)):
    """Replace the recovery codes; needs a current code from the app."""
    if not s["totp_secret"]:
        raise HTTPException(409, "Two-factor sign-in is off.")
    keys = sec.code_keys(s["id"], _client_ip(request), per_account=False)
    if (w := sec.throttle.wait(*keys)) and not accounts.codes_stopped(s):
        raise HTTPException(429, f"Too many wrong codes. Try again in {w} seconds.")
    if _code_checked(request, db, s, body.code, "new recovery codes") is None:   # counted (#928)
        sec.throttle.fail(*keys)
        raise HTTPException(400, "That code isn't right.")

    def new_codes(checked):   # (#1750's review) with the session confirmed: one ended meanwhile makes none
        codes = accounts.new_recovery_codes(db, s["id"])
        activity.log(db, "2fa.codes", s, ip=_client_ip(request))
        return codes
    return {"recovery_codes": _session_holds(db, s, None, new_codes)}   # (no password typed: the code checked it's them)


def _keeps_a_fresh_check(db, s, codes, keys):
    """With Sign in with OIDC only on and a provider whose ID tokens never say when it signed its person in, an admin's
    code or passkey is the only fresh check left (#1187's review): the last can't go, as OIDC only couldn't go on
    without it (routes_oidc). codes, keys: what the account would have after the change."""
    if s["is_admin"] and not (codes or keys) and oidc.only(db) and not oidc.says_when(db):
        label = oidc.load(db)["label"]
        raise HTTPException(409, f"{label} doesn't say when it signed you in (its ID token has no auth_time), so with "
                                 "Sign in with OIDC only on this is the last thing here that can confirm it's you. Turn Sign "
                                 f"in with {label} only off first, or set the provider to send auth_time and sign in with it again.")


@app.post("/api/me/2fa/off")
def two_factor_off(body: TwoFactorOff, request: Request, s=Depends(settled), db=Depends(get_db)):
    """Turn it off; needs the password. Signs out everywhere else."""
    if not s["totp_secret"]:
        raise HTTPException(409, "Two-factor sign-in is already off.")
    if accounts.two_factor_required(db) and not passkeys.count(db, s["id"]):
        raise HTTPException(409, "This server requires two-factor sign-in, so it can't be turned off. "
                                 "Add a passkey first if you want to stop using the authenticator app.")
    _keeps_a_fresh_check(db, s, 0, passkeys.count(db, s["id"]))
    _password(request, db, s, body.password, "turn off two-factor sign-in")

    def turn_off(checked):   # (#1727's review)
        # how many other devices it signs out, for the page to say (#1198), as a password change's reply does
        n = db.execute("SELECT COUNT(*) FROM sessions WHERE user_id=? AND id<>?", (s["id"], s["sid"])).fetchone()[0]
        topic = accounts.turn_off_2fa(db, s["id"])
        activity.log(db, "2fa.off", s, ip=_client_ip(request))
        return n, topic
    n, topic = _session_holds(db, s, body.password[:config.PASSWORD_MAX], turn_off)
    # turn_off_2fa ended every session, this one too: start a fresh one so the page keeps working
    after = db.execute("SELECT must_change_pw FROM users WHERE id=?", (s["id"],)).fetchone()
    response = JSONResponse({"ok": True, "must_change_pw": must_change(db, after), "signed_out_elsewhere": n, **_topic_new(topic)})
    _start_session(request, response, db, s["id"])
    return response


# ---------------------------------------------------------------- passkeys, for the signed-in account

class PasskeyAdd(BaseModel):
    password: str


class PasskeyRegister(BaseModel):
    state: str
    credential: dict
    name: Optional[str] = None


class PasskeyRename(BaseModel):
    name: str


@app.get("/api/me/passkeys")
def my_passkeys(origin: str = "", s=Depends(settled), db=Depends(get_db)):
    """origin: the page's own (location.origin), to say which passkeys work there; only shown, never trusted."""
    try:
        here = passkeys.site(origin[:300], passkeys.sites(db, s["id"]))[0]
        problem = None
    except passkeys.PasskeyError as e:
        here, problem = None, str(e)
    return {"passkeys": passkeys.listing(db, s["id"], here), "site": here, "problem": problem,
            "user_handle": passkeys.user_handle(db, s["id"]),
            "required": accounts.two_factor_required(db), "authenticator_app": bool(s["totp_secret"])}


@app.post("/api/me/passkeys/options")
def passkey_add_options(body: PasskeyAdd, request: Request, s=Depends(settled), db=Depends(get_db)):
    """Adding a passkey adds a way in, so it needs the password."""
    _password(request, db, s, body.password, "add a passkey")
    state, options = passkeys.registration_options(db, s, request.headers.get("origin"))
    return {"state": state, "options": options}


@app.post("/api/me/passkeys")
def passkey_add(body: PasskeyRegister, request: Request, s=Depends(settled), db=Depends(get_db)):
    def add(checked):   # (#1750) with the session confirmed: one ended since it was read adds no way in
        pk = passkeys.register(db, s, body.state[:200], body.credential, body.name)
        # (#1568) the account's first second factor, counted with the insert: a session made with the password
        # alone, which someone who knows it may hold, doesn't outlast it, as turning on the authenticator app
        first = (passkeys.count(db, s["id"]) == 1
                 and not db.execute("SELECT totp_secret FROM users WHERE id=?", (s["id"],)).fetchone()[0])
        n = accounts.end_other_sign_ins(db, s) if first else 0
        name = db.execute("SELECT name FROM passkeys WHERE id=?", (pk,)).fetchone()[0]
        activity.log(db, "passkey.add", s, detail={"name": name}, ip=_client_ip(request))
        return pk, name, n
    try:
        pk, name, n = _session_holds(db, s, None, add)   # (no password typed here: options checked it)
    except passkeys.PasskeyError as e:
        raise _still_signed_in(e)
    return {"id": pk, "name": name, "signed_out_elsewhere": n}


@app.patch("/api/me/passkeys/{pk}")
def passkey_rename(pk: int, body: PasskeyRename, s=Depends(settled), db=Depends(get_db)):
    if not sec.valid_utf8(body.name):
        raise HTTPException(400, "That passkey name contains characters that can't be saved.")
    name = " ".join(body.name.split())[:passkeys.NAME_MAX]
    if not name:
        raise HTTPException(400, "Give the passkey a name.")
    if not db.execute("UPDATE passkeys SET name=? WHERE id=? AND user_id=?", (name, pk, s["id"])).rowcount:
        raise HTTPException(404, "No such passkey.")
    return {"name": name}


class PasskeyRemove(BaseModel):
    password: str


@app.delete("/api/me/passkeys/{pk}")
def passkey_remove(pk: int, body: PasskeyRemove, request: Request, s=Depends(settled), db=Depends(get_db)):
    """Remove one. The password always still signs in; but where the server requires two-factor sign-in, the last
    second factor can't go (that would leave the account unable to use anything until an admin stepped in). Needs the
    password and signs out everywhere else (#590), as turning off the authenticator app does: a session left signed in
    can't take away its person's way in, nor keep a device it signed in on. The account's calendar feeds end too (#597,
    the owner's decision): a passkey is removed when its device is lost, and that device's calendar app holds their
    addresses (turning off one's own authenticator app keeps them: accounts.turn_off_2fa)."""
    if db.execute("SELECT 1 FROM passkeys WHERE id=? AND user_id=?", (pk, s["id"])).fetchone():
        _keeps_a_fresh_check(db, s, s["totp_secret"], passkeys.count(db, s["id"]) - 1)
    _password(request, db, s, body.password, "remove a passkey")

    def remove(checked):   # (#1750) with the session confirmed: one ended meanwhile neither removes it nor signs out
        r = db.execute("SELECT name FROM passkeys WHERE id=? AND user_id=?", (pk, s["id"])).fetchone()
        if not r:
            raise HTTPException(404, "No such passkey.")
        if accounts.two_factor_required(db) and not s["totp_secret"] and passkeys.count(db, s["id"]) == 1:
            raise HTTPException(409, "This server requires two-factor sign-in, and this is your only second step. "
                                     "Add another passkey or turn on the authenticator app first.")
        db.execute("DELETE FROM passkeys WHERE id=?", (pk,))
        accounts.short_password_check(db, s["id"])
        out = accounts.sign_out_others(db, s)   # (#597, #1194) its feeds and notification topic too
        activity.log(db, "passkey.remove", s, detail={"name": r["name"]}, ip=_client_ip(request))
        return out
    n, feeds, topic = _session_holds(db, s, body.password[:config.PASSWORD_MAX], remove)
    after = db.execute("SELECT must_change_pw FROM users WHERE id=?", (s["id"],)).fetchone()
    return {"ok": True, "left": passkeys.count(db, s["id"]), "must_change_pw": must_change(db, after), "signed_out_elsewhere": n,
            "calendar_feeds": feeds, **_topic_new(topic)}


@app.get("/api/sessions")
def sessions(s=Depends(any_user), db=Depends(get_db)):
    now, life, idle = dbm.now(), _lifetime(db, s), config.setting("SESSION_IDLE_MINUTES") * 60
    return [{**dict(r), "expires": min(r["expires"], r["created"] + life), "current": r["id"] == s["sid"]}
            for r in db.execute("SELECT id, created, last_seen, expires, ip, agent FROM sessions WHERE user_id=? AND "
                                "expires>? AND created>? AND (?=0 OR last_seen>=?) ORDER BY last_seen DESC",   # (#1063: not
                                (s["id"], now, now - life, idle, now - idle))]   # one idle sign-out has ended, as _over)


@app.delete("/api/sessions/{sid}")
def revoke_session(sid: int, s=Depends(any_user), db=Depends(get_db)):
    if not db.execute("DELETE FROM sessions WHERE id=? AND user_id=?", (sid, s["id"])).rowcount:
        raise HTTPException(404, "No such session.")
    return {"ok": True}


@app.post("/api/sessions/revoke-others")
def revoke_others(s=Depends(any_user), db=Depends(get_db)):
    """Sign out everywhere else. The account's calendar feeds go too (#590), and its notification topic is made new
    (#1194): it may follow a lost phone, whose calendar and ntfy apps hold their addresses."""
    n, feeds, topic = _session_holds(db, s, None, lambda checked: accounts.sign_out_others(db, s))   # (an ended session signs no one out)
    return {"ok": True, "revoked": n, "calendar_feeds": feeds, **_topic_new(topic)}


# ---------------------------------------------------------------- profiles and sharing

class ProfileIn(BaseModel):
    name: str


def _profile_name(name):
    name = bidi.strip(name or "").strip()   # (#1818) a right-to-left override would show the name other than as typed
    if config.PHONE and not 1 <= len(name) <= 80:
        raise HTTPException(400, "That name is too long. 80 characters at most." if name else "Type a name.")
    if not 1 <= len(name) <= 80:
        raise HTTPException(400, "Profile names are 1 to 80 characters.")
    if not sec.valid_utf8(name):
        raise HTTPException(400, "Profile names can't contain invalid characters.")
    return name


def may_create_profiles(db, s):
    """(#1001) Whether account s may create a profile: everyone signed in may, unless Accounts and sign-in → Sign-in rules says admins only."""
    if config.DEMO:
        return False   # (#1176) the visitor never may
    if config.PHONE:
        return True   # (one person, no admin: nobody else could)
    return accounts.is_admin(db, s) or settings.install_value("security.profiles") == "everyone"


@app.post("/api/profiles")
def new_profile(body: ProfileIn, request: Request, s=Depends(user), db=Depends(get_db)):
    if not may_create_profiles(db, s):
        raise HTTPException(403, "On this server only an admin can create a profile: ask one to make it and share it with you.")
    name = _profile_name(body.name)

    def make(checked):   # with the session confirmed and who may make a profile asked again: an ended session makes none
        now = db.execute("SELECT is_admin FROM users WHERE id=?", (s["id"],)).fetchone()
        if not may_create_profiles(db, {**dict(s), "is_admin": now["is_admin"] if now else 0}):
            raise HTTPException(403, "On this server only an admin can create a profile: ask one to make it and share it with you.")
        if config.PHONE:
            from . import phone_more
            phone_more.own_name(db, name)
        pid = prof.create_profile(db, name, owner_id=s["id"])
        activity.log(db, "create", s, pid, ip=_client_ip(request))
        return pid
    return {"id": _session_holds(db, s, None, make)}


class ProfileDelete(BaseModel):
    confirm_name: str


@app.delete("/api/profiles/{pid}")
def delete_profile(pid: int, body: ProfileDelete, request: Request, s=Depends(user), db=Depends(get_db)):
    """Delete a profile and everything in it (owners only), confirmed by typing its name, then by the fresh check."""
    need(db, s, pid, "owner")
    name = db.execute("SELECT name FROM profiles WHERE id=?", (pid,)).fetchone()["name"]
    if body.confirm_name.strip() != name:
        raise HTTPException(400, "Type the profile's name exactly to confirm.")
    fresh(request, s, "delete a profile")   # everything in it goes, for everyone it's shared with
    if config.PHONE:
        return _delete_on_a_phone(db, s, pid, name, request)
    gone = prof.delete_profile(db, pid)
    watch_keys.publish(db)   # its watch secret stops working
    activity.log(db, "profile.delete", s, detail={"name": gone["name"], "members": gone["members"],
                                                  **({"lab_matches": gone["lab_matches"]} if gone["lab_matches"] else {})},
                 ip=_client_ip(request))
    return {"ok": True, "unlinked_build": gone["linked_build"], "lab_matches": gone["lab_matches"]}


def _delete_on_a_phone(db, s, pid, name, request):
    """delete_profile's work in phone mode. Whatever stops the deletion itself, nothing is removed. What follows takes the rest of
    it away, and no damage met there says that it didn't work: "said" is a sentence where a copy of the database still has
    their records (phone_damage.clear_copies), else null."""
    from . import phone_damage, phone_documents, phone_export
    from .plainwords import cut, line
    gone = prof.delete_profile(db, pid, phone_damage.removed)
    phone_export.done(pid)   # its export waiting for the save sheet, or being made
    phone_documents.forget(pid)   # a document's pages kept in memory, and its plain copy
    phone_words.forget(pid=pid)   # nor is the page being read now read on
    phone.past(watch_keys.publish, db)
    # (its name goes with it: there's nobody else to tell which one it was)
    phone.past(lambda: activity.log(db, "profile.delete", s, detail={"members": gone["members"], **({"lab_matches": gone["lab_matches"]} if gone["lab_matches"] else {})},
                                    ip=_client_ip(request)))
    try:
        cleared = phone.past(phone_damage.clear_copies, db, default=False)
    except (OSError, sqlite3.Error) as e:   # they stay noted, for the next start
        log.error("the copies of the database couldn't be deleted: %s", type(e).__name__)
        cleared = False
    phone_damage.empty_log(db)   # nor does the database's log keep it
    return {"ok": True, "unlinked_build": gone["linked_build"], "lab_matches": gone["lab_matches"],
            "said": None if cleared else phone_damage.COPY_SAID.format(cut(line(name), phone_damage.NAME_MOST))}


def _add_demo(db, s, request):
    had = demo.profile_id(db)
    pid = demo.add(db, s["id"])
    if pid != had:
        activity.log(db, "create", s, pid, ip=_client_ip(request))
        watch_keys.publish(db)   # its receiver slot, as for any new profile
    return pid


@app.get("/api/settings/install/demo")
def demo_state(s=Depends(admin), db=Depends(get_db)):
    """(#1101) Settings → Install → General → Demo profile: the demo profile there is, or none, and whether this
    install can make one. (#1474) It's a profile like any other: its id, name and the caller's role only for those it's
    shared with; an admin it isn't shared with is told there is one ({"shared": false}), nothing of it."""
    pid = demo.profile_id(db)
    row = db.execute("SELECT name FROM profiles WHERE id=?", (pid,)).fetchone() if pid else None
    role = role_of(db, s["id"], pid) if row else None
    return {"available": demo.available(), "name": demo.NAME,
            "profile": None if not row else {"shared": True, "id": pid, "name": row["name"], "role": role} if role else {"shared": False}}


@app.post("/api/settings/install/demo")
def demo_add(request: Request, s=Depends(admin), db=Depends(get_db)):
    """(#1101) Add a demo profile, owned by the admin who asks: a profile of its own, "Demo (fictional)". One at a
    time: asked again, the one there is is returned, to those it's shared with (#1474)."""
    try:
        pid = _add_demo(db, s, request)
    except demo.DemoError as e:
        raise HTTPException(409, str(e))
    if not role_of(db, s["id"], pid):
        raise HTTPException(409, "There's a demo profile on this server already, not shared with you.")
    return {"id": pid, "name": db.execute("SELECT name FROM profiles WHERE id=?", (pid,)).fetchone()["name"]}


@app.delete("/api/settings/install/demo")
def demo_remove(request: Request, s=Depends(admin), db=Depends(get_db)):
    """(#1101) Remove demo: the demo profile and everything in it, in one step, and no other profile. A whole profile
    goes, for everyone it's shared with, so by its owner, as deleting any profile (#1474: an admin it isn't shared with
    is answered as for any profile, not found), and after the fresh check (#1208)."""
    pid = demo.profile_id(db)
    if pid is None:
        raise HTTPException(404, "There's no demo profile on this server.")
    need(db, s, pid, "owner")
    fresh(request, s, "remove the demo profile")
    gone = demo.remove(db, pid)
    if gone is None:
        raise HTTPException(404, "There's no demo profile on this server.")
    watch_keys.publish(db)   # its watch secret stops working
    activity.log(db, "profile.delete", s, detail={"name": gone["name"], "members": gone["members"]}, ip=_client_ip(request))
    return {"ok": True}


@app.patch("/api/profiles/{pid}")
def rename_profile(pid: int, body: ProfileIn, request: Request, s=Depends(user), db=Depends(get_db)):
    need(db, s, pid, "owner")
    name = _profile_name(body.name)
    with dbm.transaction(db):
        old = db.execute("SELECT name FROM profiles WHERE id=?", (pid,)).fetchone()["name"]
        if name != old:
            if config.PHONE:
                from . import phone_more
                phone_more.own_name(db, name, pid)
            db.execute("UPDATE profiles SET name=? WHERE id=?", (name, pid))
            activity.log(db, "rename", s, pid, {"from": old, "to": name}, _client_ip(request))
    return {"ok": True}


@app.get("/api/profiles/{pid}/members")
def members(pid: int, s=Depends(user), db=Depends(get_db)):
    """Who has access, and as what: anyone with access may see it (the Sharing page's People, #168); only owners change it.
    Owners also see whose account an admin has disabled ("disabled": true or false): such an owner doesn't count as one
    (dbm.active_owners), so the page knows when changing your own role would be refused (#314); and who made the
    phone upload secret ("phone_secret": true, #929: it goes with their access, which Remove says), as its maker does
    on their own row."""
    role = need(db, s, pid, "viewer")
    rows = [dict(r) for r in db.execute(
        """SELECT u.id AS user_id, u.username, m.role, u.disabled FROM memberships m JOIN users u ON u.id = m.user_id
           WHERE m.profile_id=? ORDER BY u.username COLLATE NOCASE""", (pid,))]
    made = watch_keys.maker(db, pid)
    for r in rows:
        disabled = bool(r.pop("disabled"))
        if role == "owner":
            r["disabled"] = disabled
        if r["user_id"] == made and (role == "owner" or made == s["id"]):
            r["phone_secret"] = True
    return rows


class MemberIn(BaseModel):
    username: str
    role: Literal["owner", "editor", "viewer"]


NEEDS_OWNER = "A profile needs at least one active owner. Make someone else an owner first."


def _keep_an_owner(db, pid, before):
    """After a change inside a transaction: refuse it if the profile had an active owner and now has none. (One
    already left without any, e.g. after its only owner was disabled, can still be changed, to repair it.)"""
    if before and not dbm.active_owners(db, pid):
        raise HTTPException(409, NEEDS_OWNER)


@app.put("/api/profiles/{pid}/members")
def share(pid: int, body: MemberIn, request: Request, s=Depends(user), db=Depends(get_db)):
    """Share the profile with an account, or change that account's role."""
    from . import whats_new
    need(db, s, pid, "owner")
    u = accounts.named(db, body.username)
    if not u or u["disabled"]:
        raise HTTPException(404, "No active account with that username. An admin can create it under Settings → Install → Accounts and sign-in.")
    with dbm.transaction(db):
        accounts.end_lost_access(db)   # what they had before losing access stays ended (#590)
        before, old = dbm.active_owners(db, pid), role_of(db, u["id"], pid)
        db.execute("""INSERT INTO memberships(user_id, profile_id, role) VALUES(?, ?, ?)
                      ON CONFLICT(user_id, profile_id) DO UPDATE SET role=excluded.role""", (u["id"], pid, body.role))
        whats_new.start(db, u["id"], pid)   # (#1670) nothing already there is new to them; a role changed keeps theirs
        _keep_an_owner(db, pid, before)
        accounts.end_lost_access(db)   # an owner made an editor or viewer: their share links stop for good
        if old != body.role:
            activity.log(db, "share", s, pid, {"username": u["username"], "role": body.role, **({"from": old} if old else {})},
                         _client_ip(request))
    return {"ok": True}


@app.delete("/api/profiles/{pid}/members/{uid}")
def unshare(pid: int, uid: int, request: Request, s=Depends(user), db=Depends(get_db)):
    """An owner removes someone's access; anyone may remove their own (leave the profile)."""
    if uid != s["id"]:
        need(db, s, pid, "owner")
    with dbm.transaction(db):
        if not role_of(db, uid, pid):
            raise HTTPException(404, "That account doesn't have access to this profile.")
        before = dbm.active_owners(db, pid)
        db.execute("DELETE FROM memberships WHERE user_id=? AND profile_id=?", (uid, pid))
        _keep_an_owner(db, pid, before)
        accounts.end_lost_access(db)   # their share links and calendar feed end for good (#590)
        name = db.execute("SELECT username FROM users WHERE id=?", (uid,)).fetchone()["username"]
        activity.log(db, "unshare", s, pid, {"username": name}, _client_ip(request))
    return {"ok": True}


@app.get("/api/profiles/{pid}/activity")
def profile_activity(pid: int, actor: Optional[int] = None, action: Optional[str] = None, before: Optional[int] = None,
                     limit: int = 100, group: Optional[str] = None, s=Depends(user), db=Depends(get_db)):
    """The profile's activity log, newest first (owners only). actor: an account id; before: an entry id; group: a kind
    of activity's group (activity.FILTER_GROUPS, #1687)."""
    need(db, s, pid, "owner")
    if group and group not in activity.FILTER_GROUPS:
        raise HTTPException(400, "That isn't a kind of activity.")
    return activity.for_profile(db, pid, actor, action, before, limit, group=group, reader=s["id"])


# ---------------------------------------------------------------- a profile's records

@app.get("/api/profiles/{pid}/data")
def profile_data(pid: int, request: Request, s=Depends(user), db=Depends(get_db)):
    """The records page's data: every record, with only some of their details (records.page, #217)."""
    need(db, s, pid, "viewer")
    prof.sync_build(db, pid)
    got = records.page(db, pid)
    if got is None:
        if (why := prof.build_error(pid)):
            raise HTTPException(500, f"The built records couldn't be loaded ({why}). Details are in the app's log.")
        # a journal and nothing imported: the journal (#472); or a watch's summary alone, as records (#477)
        if (got := records.journal_page(db, pid, watch_store.exists(db, pid))) is None:
            return Response(status_code=204)   # the profile exists but has no records yet
    activity.once(db, s, pid, "view", _client_ip(request))
    return Response(got[0], media_type="application/json", headers={"X-Records-Rev": got[1]})


@app.get("/api/profiles/{pid}/visit-workouts")
def profile_visit_workouts(pid: int, request: Request, s=Depends(user), db=Depends(get_db)):
    """The visits the workout rules in force for this person on the profile (Settings, visitWorkouts) count as workouts
    (#1468): {"matches": [[event id, rule index], ...], "slow": [the index of each rule left out as too slow], "rules":
    the rules' fingerprint (settings.rules_print), so the page uses it only for the rules it has}, matched here
    (settings.visit_workouts_kept) so the page never runs a pattern. X-Records-Rev: the records' revision, as with
    .../data. Every visit, past or not: the page counts the past ones (and its offline copy keeps this answer)."""
    need(db, s, pid, "viewer")
    prof.sync_build(db, pid)
    rev, visits = records.visits(db, pid) or ("", list)
    matches, slow, rules = settings.visit_workouts_kept(pid, rev, settings.effective(db, pid, s["id"])["visitWorkouts"][0], visits)
    activity.once(db, s, pid, "view", _client_ip(request))
    return JSONResponse({"matches": matches, "slow": slow, "rules": rules}, headers={"X-Records-Rev": rev})


@app.get("/api/profiles/{pid}/details")
def profile_details(pid: int, request: Request, ids: str = "", s=Depends(user), db=Depends(get_db)):
    """Records' details, as the page opens them (#217): ids= event ids, comma-separated (at most
    records.DETAILS_MAX). {"details": {event id: its details}} for those that have details. The same access as the
    records (viewers and up); a share link is no session, so it never reaches these. X-Records-Rev: the records'
    revision, as with .../data (the offline copy keeps details only with the records they belong to)."""
    need(db, s, pid, "viewer")
    try:
        wanted = [int(i) for i in ids.split(",") if i.strip()]
    except ValueError:
        raise HTTPException(400, "ids is a list of record ids, separated by commas.") from None
    if not wanted or len(wanted) > records.DETAILS_MAX:
        raise HTTPException(400, f"Ask for 1 to {records.DETAILS_MAX} records' details at a time.")
    prof.sync_build(db, pid)
    got = records.details(db, pid, wanted)
    if got is None:
        return Response(b'{"details":{}}', media_type="application/json")
    activity.once(db, s, pid, "view", _client_ip(request))
    return Response(got[0], media_type="application/json", headers={"X-Records-Rev": got[1]})


@app.get("/api/profiles/{pid}/export", dependencies=[Depends(page_or_fetch)])
def profile_export(pid: int, request: Request, cycle: bool = False, format: str = "sanguity", include: str = "",
                   s=Depends(user), db=Depends(get_db)):
    """Everything in the profile as one zip, streamed (owners and editors; the activity log only in an owner's, #589). ?cycle=1: with the cycle records, when
    tracking is on (#183): ticked in each time, never by default. ?format=fhir (#205): a FHIR R4 bundle instead
    (fhir_export.py), of the parts named in include= (fhir_export.PARTS' keys, comma-separated; all when empty)."""
    role = need(db, s, pid, "editor")
    if format not in ("sanguity", "fhir"):
        raise HTTPException(400, "The format is sanguity or fhir.")
    prof.sync_build(db, pid)
    if format == "fhir":   # #205
        try:
            parts = fhir_export.parts_of(include)
        except ValueError as e:
            raise HTTPException(400, str(e)) from None
        p = fhir_export.plan(db, pid, parts, cycle=cycle)
        activity.log(db, "export", s, pid, {"format": "fhir", "parts": [k for k in fhir_export.PART_KEYS if k in parts],
                                            **({"cycle": True} if p["cycle"] else {})}, ip=_client_ip(request))
        now = settings.local_now(db, s["id"])
        zone = settings.effective(db, None, s["id"])["dates.timeZone"][0] or None   # times without an offset are the person's
        return StreamingResponse(fhir_export.stream(p, s["username"], now, zone), media_type="application/zip",
                                 headers={"Content-Disposition": f'attachment; filename="{fhir_export.filename(p["name"], now)}"'})
    p = export.plan(db, pid, cycle=cycle, activity=role == "owner", reader=s["id"])   # the activity log is owners' only (#589)
    activity.log(db, "export", s, pid, {"cycle": True} if p["cycle"] else None, ip=_client_ip(request))
    now = settings.local_now(db, s["id"])   # dated in the exporting person's own time zone (#42)
    return StreamingResponse(export.stream(p, s["username"], now, uid=s["id"]), media_type="application/zip",
                             headers={"Content-Disposition": f'attachment; filename="{export.filename(p["name"], now)}"'})


@app.get("/api/profiles/{pid}/watch")
def profile_watch(pid: int, s=Depends(user), db=Depends(get_db)):
    need(db, s, pid, "viewer")
    summary = watch_store.load(db, pid)   # the receiver's file, with any Apple Health import merged in
    if summary is None:
        return Response(status_code=204)
    units.annotate_watch(summary)   # weights that can be shown in kg or lb (#41)
    have = settings.stored(db, "profile", pid)   # heart rate zones on workouts, from About this person (#197)
    hrzones.annotate(summary, have.get("person.birthDate") or "", have.get("person.maxHr") or 0)
    from . import targets   # #234: time in the person's own CGM range, by day; the counts by mg/dL stay here
    targets.annotate(summary, have.get("person.targets") or {})
    summary["received"] = watch_keys.received(db, pid)   # (#1686) the phone's last upload, as Sources says it
    return Response(json.dumps(summary, separators=(",", ":")).encode(), media_type="application/json")


@app.get("/api/profiles/{pid}/watch/ecg/{name}")
def profile_ecg_wave(pid: int, name: str, s=Depends(user), db=Depends(get_db)):
    """An ECG recording's samples (#182), apart from the watch summary so the records page stays small: read when its
    drawer opens. name: the 16 hex of its key (server/ecg.py)."""
    need(db, s, pid, "viewer")
    w = watch_store.wave(db, pid, name)
    if w is None:
        raise HTTPException(404, "That recording's samples aren't here.")
    return Response(json.dumps(w, separators=(",", ":"), ensure_ascii=False).encode(), media_type="application/json")


DOC_CSP = ("default-src 'none'; img-src 'self' data:; style-src 'self' 'unsafe-inline'; font-src 'self' data:; "
           "media-src 'self'; script-src 'none'; object-src 'none'; base-uri 'none'; form-action 'none'; frame-ancestors 'self'")
# (#221) an HTML record is sandboxed as the drawer's frame is, in a tab of its own too (Open in new tab), so a
# <meta http-equiv="refresh"> in it can't send that tab elsewhere; not a PDF or a picture, which a sandbox would stop
HTML_SANDBOX = "; sandbox allow-same-origin"
DOC_TYPES = {"pdf": "application/pdf", "html": "text/html; charset=utf-8", "htm": "text/html; charset=utf-8",
             "txt": "text/plain; charset=utf-8", "xml": "text/plain; charset=utf-8", "jpg": "image/jpeg",
             "jpeg": "image/jpeg", "png": "image/png", "gif": "image/gif", "tif": "image/tiff", "tiff": "image/tiff"}


PART_TYPES = prof.PART_TYPES


def _serve(path, ext, types, name=None):
    """A document's file as its response; with name (documents.file_name, made from the records, never the request),
    downloaded as that name (documents 1, #1227) rather than shown, its type the same."""
    media = types.get(ext) or "application/octet-stream"   # unknown types download instead of rendering
    disposition = "inline" if ext in types else "attachment"
    if crypto.file_is_encrypted(path):   # imported into the profile's folder: decrypted here, whole
        resp = Response(crypto.read_file(path), media_type=media,
                        headers={"Content-Disposition": f'{disposition}; filename="{urllib.parse.quote(os.path.basename(path))}"'})
    else:   # an original export: streamed as it is
        resp = FileResponse(path, media_type=media, content_disposition_type=disposition, filename=os.path.basename(path))
    if name:
        resp.headers["Content-Disposition"] = documents.disposition(name)
    # shown in the app's own frame; no scripts, plugins or base URL inside records, and nothing fetched from
    # anywhere else (a remote image in a portal message would tell its sender when the record was read)
    resp.headers["X-Frame-Options"] = "SAMEORIGIN"
    resp.headers["Content-Security-Policy"] = DOC_CSP + (HTML_SANDBOX if ext in prof.HTML_DOCS else "")
    return resp


def _document(db, s, pid, doc):
    need(db, s, pid, "viewer")
    r = db.execute("SELECT path, ext FROM documents WHERE id=? AND profile_id=?", (doc[:64], pid)).fetchone()
    r = {"path": crypto.dec(r["path"]), "ext": r["ext"]} if r else None
    if not r or not os.path.isfile(r["path"]):
        raise HTTPException(404, "Document not found.")
    return r


def _opened(db, s, pid, doc, r, request):
    """Log a document opened, once a session, by its record's title (#342): an imported file's stored name is a random
    hex word. One no record names (a stale link) keeps its file's name."""
    def detail():
        title = records.document_title(db, pid, doc[:64])
        return {"title": title} if title else {"name": os.path.basename(r["path"])}
    activity.once(db, s, pid, "document", _client_ip(request), detail, key=doc[:64])


@app.get("/api/profiles/{pid}/documents/{doc}")
def document(pid: int, doc: str, request: Request, download: int = 0, s=Depends(user), db=Depends(get_db)):
    """A document, shown; with ?download=1 downloaded, named by its record's day and title as the page shows them
    ("2026-10-26 Letter from Dr. Lin.pdf", documents.file_name; documents 1, #1227). Logged as opened either way."""
    r = _document(db, s, pid, doc)
    _opened(db, s, pid, doc, r, request)
    name = None
    if download:
        got = records.document_list(db, pid)
        x = (got[1] if got else {}).get(doc[:64]) or {}
        name = documents.file_name(x.get("title"), x.get("t"), r["ext"])
    return _serve(r["path"], r["ext"], DOC_TYPES, name)


@app.head("/api/profiles/{pid}/documents/{doc}")
def document_size(pid: int, doc: str, s=Depends(user), db=Depends(get_db)):
    """A document's type and size, without its bytes and not logged as opened (#1113): what the drawer's "Open the
    PDF" says, where the browser can't show a PDF in a page."""
    r = _document(db, s, pid, doc)
    n = len(crypto.read_file(r["path"])) if crypto.file_is_encrypted(r["path"]) else os.path.getsize(r["path"])
    return Response(headers={"Content-Length": str(n)}, media_type=DOC_TYPES.get(r["ext"]) or "application/octet-stream")


@app.get("/api/profiles/{pid}/documents/{doc}/{part:path}")
def document_part(pid: int, doc: str, part: str, request: Request, s=Depends(user), db=Depends(get_db)):
    """An HTML record by its own file name, or a picture or stylesheet in its folder that it links to."""
    r = _document(db, s, pid, doc)
    if part == os.path.basename(r["path"]):
        _opened(db, s, pid, doc, r, request)
        return _serve(r["path"], r["ext"], DOC_TYPES)
    folder = os.path.dirname(r["path"])
    target = os.path.join(folder, *part.split("/"))
    ext = os.path.splitext(target)[1].lstrip(".").lower()
    if r["ext"] not in prof.HTML_DOCS or ext not in PART_TYPES or not prof._inside(target, folder) or not os.path.isfile(target):
        raise HTTPException(404, "Document not found.")
    return _serve(os.path.realpath(target), ext, PART_TYPES)


# ---------------------------------------------------------------- accounts (admin)

@app.get("/api/users")
def users(s=Depends(admin), db=Depends(get_db)):
    cfg = oidc.load(db)   # (#1109) each account's identities at the sign-in provider, to link and unlink
    return [{**dict(r), "oidc": oidc.listing(db, r["id"], cfg)} for r in db.execute(
        """SELECT id, username, is_admin, disabled, must_change_pw, created,
                  totp_secret IS NOT NULL OR EXISTS(SELECT 1 FROM passkeys k WHERE k.user_id = users.id) AS two_factor,
                  totp_secret IS NOT NULL AS authenticator_app, (SELECT COUNT(*) FROM passkeys k WHERE k.user_id = users.id) AS passkeys,
                  (SELECT COUNT(*) FROM sessions x WHERE x.user_id = users.id AND x.expires > ?) AS sessions,
                  totp_secret IS NOT NULL AND totp_fails >= ? AS codes_stopped
           FROM users ORDER BY username COLLATE NOCASE""", (dbm.now(), twofactor.STOP_AFTER))]


class UserIn(BaseModel):
    username: str
    is_admin: bool = False


@app.post("/api/users")
def new_user(body: UserIn, request: Request, s=Depends(admin), db=Depends(get_db)):
    """Create an account with a one-time password; its owner chooses their own at first sign-in."""
    if body.is_admin:
        fresh(request, s, "make an admin")
    pw = accounts.temp_password()
    hashed = sec.hash_password(pw)   # the slow hash before the write lock
    try:
        with dbm.transaction(db):
            uid, pw = accounts.create(db, body.username, is_admin=body.is_admin, temp=pw, pw_hash=hashed)
            activity.log(db, "account.create", s, detail={"username": sec.username_typed(body.username), **({"admin": True} if body.is_admin else {})},
                         ip=_client_ip(request))
    except accounts.AccountError as e:
        raise HTTPException(e.status, str(e))
    return {"id": uid, "username": sec.username_typed(body.username), "temporary_password": pw, "temporary_days": config.setting("TEMP_PASSWORD_DAYS"),
            "admin_needs_two_factor": accounts.admin_needs_second_factor(db, s)}   # no longer the only account


@app.get("/api/activity")
def account_activity(before: Optional[int] = None, limit: int = 100, s=Depends(admin), db=Depends(get_db)):
    """Account events, newest first (admins only; no profile's records or views)."""
    return activity.for_accounts(db, before, limit)


class UserPatch(BaseModel):
    disabled: Optional[bool] = None
    is_admin: Optional[bool] = None
    reset_password: bool = False
    force: bool = False   # disable even though the account is the only active owner of some profiles
    disable_2fa: bool = False   # for someone who lost both their phone and their recovery codes


class UserRemove(BaseModel):
    confirm_name: str               # the account's username, typed by the admin (Admin's danger zone, #287)
    hand_to: Optional[str] = None   # username to become owner of the profiles this account alone owned
    force: bool = False             # remove anyway, leaving those profiles without an active owner


def _remove_check(db, uid, body):
    """Validate an account removal's target, confirm_name, last-admin rule, hand_to and sole-owned profiles."""
    target = db.execute("SELECT username, is_admin FROM users WHERE id=?", (uid,)).fetchone()
    if not target:
        raise HTTPException(404, "No such account.")
    if body.confirm_name.strip() != target["username"]:   # as deleting a profile asks its name (#287)
        raise HTTPException(400, "Type the account's username exactly to confirm.")
    if target["is_admin"] and db.execute("SELECT COUNT(*) FROM users WHERE is_admin=1 AND disabled=0 AND id<>?", (uid,)).fetchone()[0] == 0:
        raise HTTPException(409, "That's the last active admin.")
    hand_to = None
    if body.hand_to:
        h = accounts.named(db, body.hand_to)
        if not h or h["disabled"] or h["id"] == uid:
            raise HTTPException(404, "No other active account with that username to hand the profiles to.")
        hand_to = h["id"]
    sole = [name for _, name in accounts.sole_owned(db, uid)]
    if sole and hand_to is None and not body.force:   # the client asks who should own them, then resends
        raise HTTPException(409, {"sole_owner_of": sole, "message":
            f"{target['username']} is the only owner of {', '.join(sole)}. Who should own "
            f"{'it' if len(sole) == 1 else 'them'} instead? Without an owner nobody can share or rename "
            f"{'it' if len(sole) == 1 else 'them'}."})
    return hand_to, sole


@app.delete("/api/users/{uid}")
def remove_user(uid: int, body: UserRemove, request: Request, s=Depends(admin), db=Depends(get_db)):
    """Delete an account for good (admins; not your own, not the last admin), confirmed by typing its username."""
    if uid == s["id"]:
        raise HTTPException(400, "You can't remove your own account here.")
    hand_to, sole = _remove_check(db, uid, body)
    fresh(request, s, "hand profiles over" if sole and hand_to is not None else "remove an account")   # (#590, #1564)
    with dbm.transaction(db):
        hand_to, _ = _remove_check(db, uid, body)
        gone = accounts.remove(db, uid, hand_to)
        activity.log(db, "account.remove", s, detail=gone, ip=_client_ip(request))
    return {"ok": True, **gone}


# ---------------------------------------------------------------- profiles nobody can manage (admin repair)

@app.get("/api/ownerless")
def ownerless(s=Depends(admin), db=Depends(get_db)):
    """Profiles with no active owner (every owner disabled or removed): names and members only, never records."""
    out = []
    for p in db.execute("SELECT id, name FROM profiles ORDER BY name COLLATE NOCASE").fetchall():
        if dbm.active_owners(db, p["id"]):
            continue
        members = [dict(r) for r in db.execute(
            """SELECT u.id AS user_id, u.username, m.role, u.disabled FROM memberships m JOIN users u ON u.id = m.user_id
               WHERE m.profile_id=? ORDER BY u.username COLLATE NOCASE""", (p["id"],))]
        out.append({"id": p["id"], "name": p["name"], "members": members})
    return out


class OwnerIn(BaseModel):
    username: str


@app.post("/api/ownerless/{pid}/owner")
def repair_owner(pid: int, body: OwnerIn, request: Request, s=Depends(admin), db=Depends(get_db)):
    """Give a profile that has no active owner a new one. Only for such profiles: any other is its owners' to share.
    Whoever it's given to can see its records, the admin themself or an account they may have just made, so it needs
    the fresh check (#590)."""
    from . import whats_new
    p = db.execute("SELECT name FROM profiles WHERE id=?", (pid,)).fetchone()
    if not p:
        raise HTTPException(404, "No such profile.")
    u = accounts.named(db, body.username)
    if not u or u["disabled"]:
        raise HTTPException(404, "No active account with that username.")
    if dbm.active_owners(db, pid):   # (said before the check: nothing to confirm)
        raise HTTPException(409, "That profile has an active owner, who can share it.")
    fresh(request, s, "give a profile an owner")
    with dbm.transaction(db):
        if dbm.active_owners(db, pid):
            raise HTTPException(409, "That profile has an active owner, who can share it.")
        accounts.end_lost_access(db)   # the old owners' share links stay ended (#590)
        old = role_of(db, u["id"], pid)
        db.execute("""INSERT INTO memberships(user_id, profile_id, role) VALUES(?, ?, 'owner')
                      ON CONFLICT(user_id, profile_id) DO UPDATE SET role='owner'""", (u["id"], pid))
        whats_new.start(db, u["id"], pid)   # (#1670) nothing already there is new to them
        ip = _client_ip(request)   # in both logs: the profile's owners see who was given it, and by whom
        activity.log(db, "share", s, pid, {"username": u["username"], "role": "owner", **({"from": old} if old else {}), "repair": True}, ip)
        activity.log(db, "profile.repair", s, detail={"name": p["name"], "username": u["username"]}, ip=ip)
    return {"ok": True}


def _edit_check(request, db, s, uid, body):
    """Validate an account edit's target, OIDC-only password reset, last-admin rule, fresh check and sole-owner check."""
    target = db.execute("SELECT username, is_admin, disabled FROM users WHERE id=?", (uid,)).fetchone()
    if not target:
        raise HTTPException(404, "No such account.")
    if body.reset_password and oidc.only(db):   # (#1109) no password signs in: a one-time one would be no way in
        raise HTTPException(409, f"Passwords are off while Sign in with {oidc.load(db)['label']} only is on: {target['username']} "
                                 "signs in there. Link their identity under their account's menu, or turn OIDC only off first.")
    if (bool(target["is_admin"]) and not target["disabled"] and (body.is_admin is False or body.disabled is True)
            and db.execute("SELECT COUNT(*) FROM users WHERE is_admin=1 AND disabled=0 AND id<>?", (uid,)).fetchone()[0] == 0):
        raise HTTPException(409, "That's the last active admin.")
    if (body.reset_password or body.disable_2fa
            or (body.is_admin is not None and body.is_admin != bool(target["is_admin"]))
            or (body.disabled is False and target["disabled"])):   # a way into the account, or taking/restoring power (#590, #1564)
        fresh(request, s, "reset a password" if body.reset_password else "turn off two-factor sign-in"
              if body.disable_2fa else ("make an admin" if body.is_admin else "remove admin")
              if body.is_admin is not None and body.is_admin != bool(target["is_admin"]) else "enable an account")
    sole = [name for _, name in accounts.sole_owned(db, uid)] if body.disabled and not target["disabled"] else []
    if sole and not body.force:   # nobody else could then share or rename these; the client asks, then resends with force
        raise HTTPException(409, {"sole_owner_of": sole, "message":
            f"This account is the only owner of {', '.join(sole)}. While it is disabled, nobody can share or rename "
            f"{'that profile' if len(sole) == 1 else 'those profiles'} until an admin gives "
            f"{'it' if len(sole) == 1 else 'them'} a new owner under Accounts. Disable it anyway?"})
    if sole:   # leaves them for an admin to give a new owner: the first step of a way into their records (#590)
        fresh(request, s, "disable a profile's only owner")
    elif body.disabled and not target["disabled"] and target["is_admin"]:   # takes power away, as Remove admin does
        fresh(request, s, "disable an admin")
    return target


@app.patch("/api/users/{uid}")
def edit_user(uid: int, body: UserPatch, request: Request, s=Depends(admin), db=Depends(get_db)):
    if uid == s["id"] and (body.disabled is not None or body.is_admin is not None or body.reset_password or body.disable_2fa):
        raise HTTPException(400, "You can't change your own admin role, disable yourself or reset your own password here.")
    _edit_check(request, db, s, uid, body)
    pw, pw_hash = (t := accounts.temp_password(), sec.hash_password(t)) if body.reset_password else (None, None)
    out = {"ok": True}
    with dbm.transaction(db):
        target = _edit_check(request, db, s, uid, body)
        note = lambda action: activity.log(db, action, s, detail={"username": target["username"]}, ip=_client_ip(request))
        if body.is_admin is not None and body.is_admin != bool(target["is_admin"]):
            db.execute("UPDATE users SET is_admin=? WHERE id=?", (int(body.is_admin), uid))
            note("account.admin" if body.is_admin else "account.unadmin")
        if body.disabled is not None and body.disabled != bool(target["disabled"]):
            accounts.end_lost_access(db)   # before enabling: what ended when it was disabled stays ended (#590)
            db.execute("UPDATE users SET disabled=? WHERE id=?", (int(body.disabled), uid))
            if body.disabled:
                accounts.sign_out_everywhere(db, uid)   # its calendar feeds too
                accounts.end_lost_access(db)   # its share links stop for good
            note("account.disable" if body.disabled else "account.enable")
        if body.reset_password:
            out["temporary_password"] = accounts.set_temp_password(db, uid, pw=pw, pw_hash=pw_hash)   # signs out everywhere: it may follow a lost device
            out["temporary_days"] = config.setting("TEMP_PASSWORD_DAYS")
            note("account.reset")
        if body.disable_2fa:
            accounts.turn_off_2fa(db, uid, passkeys_too=True)
            note("2fa.reset")
    return out


@app.get("/api/security/notice")
def security_notice(s=Depends(admin), db=Depends(get_db)):
    """A burst of failed sign-ins since the last dismissal, or null (ASVS 8.1.4); accounts whose authenticator codes
    stopped (#928); and connected sources that stopped syncing, per source (#102)."""
    return {"notice": alerts.notice(db), "codes_stopped": alerts.codes_stopped(db), "sync": alerts.sync_notice(db)}


@app.post("/api/security/notice/dismiss")
def security_notice_dismiss(request: Request, s=Depends(admin), db=Depends(get_db)):
    with dbm.transaction(db):
        alerts.dismiss(db)
        activity.log(db, "security.notice_dismissed", s, ip=_client_ip(request))
    return {"ok": True}


class ServerSettings(BaseModel):
    require_2fa: bool


@app.get("/api/settings")
def server_settings(s=Depends(admin), db=Depends(get_db)):
    return {"require_2fa": accounts.two_factor_required(db)}


@app.patch("/api/settings")
def change_server_settings(body: ServerSettings, request: Request, s=Depends(admin), db=Depends(get_db)):
    if body.require_2fa != accounts.two_factor_required(db):
        if body.require_2fa and not accounts.has_second_factor(db, s):
            raise HTTPException(409, "Turn on two-factor sign-in for your own account first.")
        fresh(request, s, "change a server setting")   # (#1006) as every install setting's change
        with dbm.transaction(db):
            dbm.meta_set(db, "require_2fa", "1" if body.require_2fa else None)
            activity.log(db, "settings.require_2fa", s, detail={"on": body.require_2fa}, ip=_client_ip(request))
    return {"require_2fa": body.require_2fa}


# ---------------------------------------------------------------- health check, and static pages for development

# the pages' Content-Security-Policy, as nginx.conf sends it (a test keeps the two the same): scripts only from
# js/, never inline, so injected markup can't run anything
PAGE_CSP = ("default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; frame-src 'self'; "
            "object-src 'none'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'")

@app.get("/api/healthz")
def healthz():
    return Response(status_code=204)


app.include_router(__import__("server.routes_uploads", fromlist=["router"]).router)   # uploads (#19): uses the dependencies above
app.include_router(__import__("server.routes_jobs", fromlist=["router"]).router)      # importing them (#20)
app.include_router(__import__("server.routes_imports", fromlist=["router"]).router)   # import history and undo (#24)
app.include_router(__import__("server.routes_edits", fromlist=["router"]).router)     # corrections in the app (#33)
app.include_router(__import__("server.routes_same", fromlist=["router"]).router)      # same result from two sources (#96)
app.include_router(__import__("server.routes_look", fromlist=["router"]).router)      # Waiting for you (needs-a-look 1, #1648)
app.include_router(__import__("server.routes_manual", fromlist=["router"]).router)    # results typed in (#27)
app.include_router(__import__("server.routes_labmaps", fromlist=["router"]).router)   # lab names matched on import (#23)
app.include_router(__import__("server.routes_oidc", fromlist=["router"]).router)      # sign in with OIDC (#1109): before settings, whose /api/settings/install/{key} would take its own
app.include_router(__import__("server.routes_ocr", fromlist=["router"]).router)       # text recognition (#1129): before settings, too
app.include_router(__import__("server.routes_settings", fromlist=["router"]).router)  # settings (#35)
app.include_router(__import__("server.routes_host", fromlist=["router"]).router)      # General → Host (#1000)
app.include_router(__import__("server.routes_watch", fromlist=["router"]).router)     # a watch receiver secret per profile (#46)
app.include_router(__import__("server.routes_shl", fromlist=["router"]).router)       # SMART Health Links and Cards (#94)
app.include_router(__import__("server.routes_directory", fromlist=["router"]).router)  # find your provider (#93)
app.include_router(__import__("server.routes_connect", fromlist=["router"]).router)   # connected sources: sign-in and sync (#32, #91)
app.include_router(__import__("server.routes_outside", fromlist=["router"]).router)   # outside connections (#59, #97)
app.include_router(__import__("server.routes_calendar", fromlist=["router"]).router)  # calendar feeds (#51)
app.include_router(__import__("server.routes_journal", fromlist=["router"]).router)   # the journal: notes, symptoms, side effects (#49)
app.include_router(__import__("server.routes_summary", fromlist=["router"]).router)   # the visit summary PDF (#48)
app.include_router(__import__("server.routes_emergency", fromlist=["router"]).router)   # the emergency card (#1126)
app.include_router(__import__("server.routes_keydocs", fromlist=["router"]).router)   # key documents (#1135)
app.include_router(__import__("server.routes_documents", fromlist=["router"]).router)   # the Documents tab (#1399)
app.include_router(__import__("server.routes_doccat", fromlist=["router"]).router)   # the documents' catalogue (#1401)
app.include_router(__import__("server.routes_docrules", fromlist=["router"]).router)   # document rules (#1402)
app.include_router(__import__("server.routes_share_links", fromlist=["router"]).router)  # share links (#47)
app.include_router(__import__("server.routes_costs", fromlist=["router"]).router)     # out-of-pocket costs: HSA/FSA, matched to claims (#55)
app.include_router(__import__("server.routes_backups", fromlist=["router"]).router)   # backups on the Admin page (#200)
app.include_router(__import__("server.routes_offsite", fromlist=["router"]).router)   # off-site copies under Backups (#156)
app.include_router(__import__("server.routes_person", fromlist=["router"]).router)    # about this person: birth date, sex, height (#194)
app.include_router(__import__("server.routes_cycle", fromlist=["router"]).router)     # menstrual cycle tracking, opt-in (#183)
app.include_router(__import__("server.routes_family", fromlist=["router"]).router)    # family history (#1134)
if config.PHONE:   # before the server's of the same paths
    app.include_router(__import__("server.routes_phone_own", fromlist=["router"]).router)   # a medication of their own, typed on the phone
app.include_router(__import__("server.routes_meds", fromlist=["router"]).router)      # medication reminders (#162) and log (#235)
app.include_router(__import__("server.routes_notify", fromlist=["router"]).router)    # notifications to the install's own server (#1130)
app.include_router(__import__("server.routes_insurance", fromlist=["router"]).router)  # insurance cards (#1137)
app.include_router(__import__("server.routes_followups", fromlist=["router"]).router)   # follow-ups from a visit (#1138)
app.include_router(__import__("server.routes_requests", fromlist=["router"]).router)    # records requests (#1133)
app.include_router(__import__("server.routes_appeals", fromlist=["router"]).router)     # appeals of claims (#1673)
app.include_router(__import__("server.routes_latest", fromlist=["router"]).router)      # what's new on Labs → Latest (#1259)
app.include_router(__import__("server.routes_news", fromlist=["router"]).router)        # what's new since the last import (#1670)
app.include_router(__import__("server.routes_diagnostic", fromlist=["router"]).router)  # the diagnostic report (#1118)
app.include_router(__import__("server.routes_household", fromlist=["router"]).router)   # Household: today across the profiles one is on (#1669)
app.include_router(__import__("server.routes_prep", fromlist=["router"]).router)     # visit prep (#1668)
if config.PHONE:   # the phone app's own: a server has none of them
    app.include_router(__import__("server.routes_phone", fromlist=["router"]).router)   # its backup file and that file's password
    app.include_router(__import__("server.routes_phone_review", fromlist=["router"]).router)   # an import's review, in words
    app.include_router(__import__("server.routes_phone_meds", fromlist=["router"]).router)   # its Medications, today's doses
    app.include_router(__import__("server.routes_phone_reminders", fromlist=["router"]).router)   # when its notifications come
    app.include_router(__import__("server.routes_phone_labs", fromlist=["router"]).router)   # its Labs, one lab's page
    app.include_router(__import__("server.routes_phone_overview", fromlist=["router"]).router)   # its Overview
    app.include_router(__import__("server.routes_phone_add", fromlist=["router"]).router)   # files picked, as an import
    app.include_router(__import__("server.routes_phone_more", fromlist=["router"]).router)   # its More: changes, the profile, the export
    app.include_router(__import__("server.routes_phone_documents", fromlist=["router"]).router)   # its Documents, one, its pages
    app.include_router(__import__("server.routes_phone_type", fromlist=["router"]).router)   # results and visits typed in


# in Docker, nginx serves www/ and only proxies /api/ here; a server run without nginx (development), or serving
# built-in HTTPS itself (#1159, python -m server), serves the pages too, with nginx.conf's headers
PAGE_HEADERS = {"Cache-Control": "no-store", "Content-Security-Policy": PAGE_CSP, "X-Content-Type-Options": "nosniff",
                "Referrer-Policy": "no-referrer", "X-Frame-Options": "DENY", "X-Robots-Tag": "noindex, nofollow"}
FONT_CACHE = "public, max-age=31536000, immutable"   # nginx.conf's for /fonts/: a font's version is in its name
JOINED = re.compile(r"/js/joined-[a-z-]+-\d\.[0-9a-f]{12}\.js")   # (#1321) and for a page's joined scripts (tools/join.py): each named by its contents
STATIC_TYPES = {".html": "text/html", ".css": "text/css", ".js": "text/javascript", ".json": "application/json",
                ".svg": "image/svg+xml", ".png": "image/png", ".woff2": "font/woff2", ".txt": "text/plain",
                ".webmanifest": "application/manifest+json"}   # every kind of file in www/ (tests/test_pwa.py)


class Headed:
    """(#1159's review) A static folder served with PAGE_HEADERS, as nginx.conf sends every file (fonts and a page's joined scripts
    kept a year)."""
    def __init__(self, inner, cache=None):
        self.inner, self.headers = inner, {**PAGE_HEADERS, **({"Cache-Control": cache} if cache else {})}

    async def __call__(self, scope, receive, send):
        async def headed(msg):
            if msg["type"] == "http.response.start":
                mine = {**self.headers, "Cache-Control": FONT_CACHE} if msg["status"] in (200, 304) and JOINED.fullmatch(scope["path"]) else self.headers
                keep = [(k, v) for k, v in msg.get("headers", []) if k.decode().lower() not in {h.lower() for h in mine}]
                msg = {**msg, "headers": keep + [(k.lower().encode(), v.encode()) for k, v in mine.items()]}
            await send(msg)
        await self.inner(scope, receive, headed)


def serves_pages() -> bool:
    """Whether the app serves www/ itself: SANGUITY_SERVE_STATIC exactly "1" or built-in HTTPS on, and www/ there."""
    return bool((os.environ.get("SANGUITY_SERVE_STATIC") == "1" or restart_settings.https_files()) and os.path.isdir(WWW))


SERVES_PAGES = serves_pages()   # (#1176) one test for "the pages are the app's": the mount below and demo mode's start check
if SERVES_PAGES:
    import mimetypes
    from fastapi.staticfiles import StaticFiles

    # (#1178) the types nginx sends, given here: Python's own list depends on its version and the system's
    # mime.types (the image's Python 3.12 on Alpine has no woff2, so fonts went as application/octet-stream)
    for ext, kind in STATIC_TYPES.items():
        mimetypes.add_type(kind, ext)
    for sub in ("css", "js", "fonts", "icons"):
        app.mount(f"/{sub}", Headed(StaticFiles(directory=os.path.join(WWW, sub)), FONT_CACHE if sub == "fonts" else None), name=sub)

    # install as a phone app (#56): as nginx.conf sends them
    @app.get("/manifest.webmanifest", include_in_schema=False)
    def manifest():
        return FileResponse(os.path.join(WWW, "manifest.webmanifest"), media_type="application/manifest+json", headers=PAGE_HEADERS)

    @app.get("/sw.js", include_in_schema=False)
    def service_worker():
        return FileResponse(os.path.join(WWW, "sw.js"), media_type="text/javascript", headers=PAGE_HEADERS)

    # (#1188) where a connected source's sign-in comes back (#32), as nginx.conf serves it: built-in HTTPS's own address
    # is the one the vendor is given there, so it's served wherever the app serves www/ (it was development's only)
    @app.get("/connect/return", include_in_schema=False)
    def connect_return():
        return FileResponse(os.path.join(WWW, "connect-return.html"), media_type="text/html", headers=PAGE_HEADERS)

    @app.get("/{page}")
    @app.get("/", include_in_schema=False)
    def page(page: str = "index.html"):
        if page not in PAGES:
            raise HTTPException(404)
        return FileResponse(os.path.join(WWW, page), media_type="text/html", headers=PAGE_HEADERS)


# (#1188) the pages nginx.conf serves by name, the app's too where it serves www/ (tests/test_server_settings.py keeps
# the two alike)
PAGES = ("index.html", "login.html", "setup.html", "account.html", "import.html", "settings.html", "providers.html", "connect.html",
         "summary.html", "share.html", "admin.html", "sources.html", "sharing.html", "guide.html", "household.html",
         "help.html")
