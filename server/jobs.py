"""Imports that run in the background, so a large export doesn't hold up the page that uploaded it.

An import of an upload (uploads.py) is a row in jobs (schema versions 12 and 13), which the page polls:

  queued -> running (detecting, parsing) -> preview -> confirm: queued -> running (saving) -> done | failed
                                                    -> discard: discarded (the upload too, unless another job uses it)
  running, holding nothing to import (#542): discarded likewise, at once, with a message saying why
  saving, all of it in the profile by now (#547): discarded likewise, saying so (a connected source's first pull: done)

An upload is kept while a job uses it: queued, being read, waiting in review, or saved as an import (until that's
undone, history.py). A job that ends otherwise, failed, interrupted, cancelled or saving nothing, removes it with
its own end unless another job uses it (#547); uploads.cleanup removes any left over at the next start.

The preview (#22) holds the parsed records, sealed in profiles/<id>/previews/<job id> (crypto.write_file), and says
what they would add: counts by kind, the date range, and the duplicates of what the profile has (preview.py), which
are skipped unless chosen to keep anyway, lab names lab-aliases.json doesn't know, with a series to put each in
(labmap.py: remembered choices are applied first, before duplicates are found), and (needs-a-look 5, #1648) tests in
another unit than their chart's, or in two units within the import (unitreview.py), asked beside them. Confirming looks for duplicates again (the profile may have changed since)
and runs importers.check() on what's left before saving it. The file goes once the job is done, failed or discarded.

One worker thread takes jobs in turn from an in-process queue, which is enough: SQLite has a single writer anyway.
A job opens the upload's files decrypted (uploads.open_plain), picks the importer (importers.match, unless one was
asked for), parses, checks the output against the contract (importers.check) and previews it; once confirmed, it
saves it in one transaction:
the records (records.store, origin "upload", adding to the profile's records) with their document links, and the
job's own "done". Anything that goes wrong rolls all of that back, so a failed import leaves nothing behind. The job
then says why in plain language; the traceback goes only to the log.

A document link in the importer's output names a file in the upload ({"type": "file", "url": "<path in it>"}); it is
indexed to the stored, sealed copy in profiles/<id>/uploads/<upload id>/ (uploads.stored_files), never to the
decrypted temporary one. The stored copy has a random name, so the document's type comes from the path in the upload.

A scanned lab report (#1672): read_results() copies a stored document into an upload of its own (sealed, as any
upload) and submits a job for the importer scan-labs, which READS_SCAN. Its job shows one more stage, "reading" (its
"detecting" until the child starts: the column's CHECK has no more values, and no schema step is spent on it). The
worker runs ocr.layout (text recognition, here and never in the child) and hands the importer only strings and small
numbers, the page pictures dropped; one such read of a document at a time (reading_job). The child's answer is checked
again here (_read: importers._scan_ok and _scan_covers, every result it would save one of the rows listed). Its preview
and summary hold the scan, each row and line not read with a state (_scan_states): a value read from a picture, or
marked, starts "to check", and confirm() refuses (409, SCAN_UNDECIDED) until none is; a read listing only lines not
read waits in its review, not cancelled as holding nothing. The person's decisions (decide: confirmed, changed, left
out, a line typed in, the report's header too) are applied to the held scan, and the records are built from the scan
alone, in the server (scan_labs.rebuild): when it's read, at each decision and again when it's saved, never the
child's records or the preview's. Saved, it is an import like any other, with Undo, and never owns the document.

The files a read sets aside (#1863): the PDFs and pictures at an upload's top level that no importer read (a letter
sent with a lab spreadsheet, a photo; aside_candidates, by their bytes, and linked, the files the records link) are
copied, sealed as any upload, into an upload of their own (_copy_aside) before the transaction that ends the read, and
recorded in it as jobs.aside (_set_aside); on a review they're taken out of the import's upload with it, so the
preview's "paths" and the save never name them. Never for a scanned read, a connection's first pull, a reread, or an
upload another job uses (_sets_aside), nor when they'd be every file of the upload. A copy that fails never stops the
job: it ends as it would have, and a copy not recorded is discarded (_drop_made). doc_add adds them as documents.

Jobs left queued or running when the app stopped never committed, so at start-up (recover) they are marked failed,
their uploads removed, except one that was saving a confirmed preview: it goes back to "preview".
"""
import collections, contextlib, hashlib, json, logging, os, posixpath, queue, re, sqlite3, stat, statistics, threading, time, unicodedata
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from .importers import _payments, _people, csv_labs
from .tracebacks import chain, said_by_the_app
from . import activity, bidi, config, corrected_here, crossmatch, crypto, csvmap, db as dbm, doc_add, export, handed, importers as registry, journal_photos, labmap, person, phone, preview, profiles as prof, records, sandbox, settings, steady, unitchoices, unitreview, updater, uploads, visitprep, watch_store

log = logging.getLogger("sanguity.jobs")

ISSUES = "https://github.com/sanguity/sanguity/issues/new?template=portal-export.yml"   # the "My portal's export doesn't import" form
INTERRUPTED = "The import was interrupted; nothing was saved. Start it again."
UPLOAD_ID = re.compile(r"^[0-9]{1,18}$")   # uploads are numbered (uploads.create)
RECENT = 20   # jobs listed per profile


class Failed(Exception):
    """A reason to show as it is."""


def upload_exists(db, pid, upload_id):
    if not UPLOAD_ID.match(str(upload_id)):
        return False
    try:
        uploads.manifest(db, pid, int(upload_id))
        return True
    except uploads.UploadError:
        return False


def no_match_message():
    labels = ", ".join(m.LABEL for m in registry.importers())
    return ("Sanguity didn't recognise these files." + (f" It looked for: {labels}." if labels else "") +
            " If they're from a patient portal or app it can't read yet, open an issue at " + ISSUES +
            " saying where they came from, with an anonymised sample (made-up names, dates and values).")


# ---------------------------------------------------------------- the queue and its worker

_q, _thread, _ips = None, None, {}   # _ips: job id -> address of whoever started it, for the activity log
# _opts: job id -> how its review asked for it to be read again (reread: which sign is money out in each payments
# spreadsheet, #1199), until its worker reads it. Not kept over a restart: a job queued then fails (recover) anyway
_opts = {}
# (phone mode) seconds until a job whose row couldn't be read or written, as on a full phone, is taken up again: twice as
# many each time, AGAIN_MOST at most
AGAIN, AGAIN_MOST = 5, 300
KEPT_SAID = "Your review of this import is kept. Close the app and open it again to go on with it. Nothing was saved yet."
_held = {}   # (phone mode) job id -> why it failed, while that can't be saved: what its answer says (describe), and what ends it


def recover(db, may=True):
    """At start-up: jobs a stop left queued or running never saved anything. One that was saving a confirmed
    preview goes back to its preview (still there), to be confirmed again; the others are marked failed, and their
    uploads removed unless another job uses them (#547). Preview files no waiting job owns are removed, its page
    pictures (page_path, #1672) with them; a waiting job's are kept. Returns how many failed. may: phone.may_clear's
    answer; without it the jobs end all the same, and no file is removed until a start with it. On a phone each is ended by
    itself, so one that can't be, its row missing from an index, holds no other: it's said to have ended (_held). One that couldn't go back to its preview
    isn't ended: it, its upload and its preview file stay for the next start, and KEPT_SAID is its answer."""
    _held.clear()
    kept_back = set()
    jobs_ = "jobs NOT INDEXED" if config.PHONE else "jobs"   # (a wrong index could lack one)
    for r in db.execute(f"SELECT id, profile_id FROM {jobs_} WHERE state IN ('queued', 'running') AND stage='saving'").fetchall():
        if os.path.isfile(preview_path(r["profile_id"], r["id"])):
            if not _each(db, "UPDATE jobs SET state='preview', stage=NULL WHERE id=?", (), r["id"], KEPT_SAID):
                kept_back.add((r["profile_id"], r["id"]))
    stopped = [r for r in db.execute(f"SELECT id, profile_id, upload_id FROM {jobs_} WHERE state IN ('queued', 'running')").fetchall()
               if (r["profile_id"], r["id"]) not in kept_back]
    ended = "UPDATE jobs SET state='failed', stage=NULL, message=?, finished=? WHERE state IN ('queued', 'running')"
    if config.PHONE:
        n = sum(_each(db, ended.replace("jobs", jobs_, 1) + " AND id=?", (crypto.enc(INTERRUPTED), dbm.now()), r["id"]) for r in stopped)
    else:
        n = db.execute(ended, (crypto.enc(INTERRUPTED), dbm.now())).rowcount
    # a job over without an import keeps only its counts (#591): those failed now, and any from before that kept more
    for r in db.execute("SELECT id, state, summary FROM jobs WHERE state IN ('failed', 'discarded') AND summary IS NOT NULL").fetchall():
        kept = counts_only(r["summary"], named=r["state"] == "failed")
        if kept != r["summary"]:
            db.execute("UPDATE jobs SET summary=? WHERE id=?", (kept, r["id"]))
    if not may:
        for r in stopped:
            _put_by(db, r["profile_id"], r["upload_id"], r["id"])
        return n
    for r in stopped:
        _drop_upload(db, r["profile_id"], r["upload_id"], r["id"])
    waiting = kept_back | {(r[0], r[1]) for r in db.execute("SELECT profile_id, id FROM jobs WHERE state='preview'")}
    base, unwaited = os.path.join(config.DATA_DIR, "profiles"), []
    for p in os.listdir(base) if os.path.isdir(base) else ():
        folder = os.path.join(base, p, "previews")
        if not p.isdigit() or not os.path.isdir(folder):
            continue
        for f in os.listdir(folder):
            m = _PREVIEW_FILE.fullmatch(f)
            if not (m and (int(p), int(m.group(1))) in waiting):
                unwaited.append(os.path.join(folder, f))
    if unwaited and prof.tables_sound(db, "jobs"):   # (else one may be a waiting job's, its row not given)
        for path in unwaited:
            _remove(path)
    return n


def start():
    """Start the worker (in the app's lifespan). A worker from an earlier start finishes its job and stops."""
    global _q, _thread
    _q = queue.Queue()
    steady.start()
    _thread = threading.Thread(target=_work, args=(_q,), name="sanguity-jobs", daemon=True)
    _thread.start()


def stop(timeout=5):
    """Ask the worker to stop after the job in hand. A job still running when the process ends is recovered as failed."""
    global _q, _thread
    if _q is not None:
        _q.put(None)
    if _thread is not None:
        _thread.join(timeout)
    _q = _thread = None
    steady.stop()


def _asked(db):
    """A write of its own transaction, so dbm.transaction asks the person's access again; the caller's when there is one."""
    return contextlib.nullcontext() if db.in_transaction else dbm.transaction(db)


def submit(db, pid, upload_id, uid, importer=None, ip=None, title=None):
    """Queue an import of an upload; returns the job's id. Inside a transaction() it's queued once that commits (a
    connection's first pull, #592: the job and the connection's first_job in one), so the worker never looks for it
    before it's there. title: what the phone app calls it, in its summary from here to its end, whatever that is."""
    with _asked(db):   # the person's access asked again as the job is saved
        jid = db.execute("INSERT INTO jobs(profile_id, upload_id, created_by, state, importer, created, summary) VALUES(?, ?, ?, 'queued', ?, ?, ?)",
                         (pid, upload_id, uid, importer, dbm.now(), crypto.enc(json.dumps({"title": title})) if title else None)).lastrowid
        _ips[jid] = ip
        if _q is not None and not dbm.after_commit(db, lambda: _q.put(jid)):
            _q.put(jid)   # in a transaction begun another way: as before (the worker waits for its write lock)
    return jid


def _each(db, sql, args, jid, said=INTERRUPTED):
    """recover's change of one job: how many it changed. On a phone one SQLite can't change is passed over, with said as its
    answer; the next start tries again."""
    try:
        return db.execute(sql, (*args, jid)).rowcount
    except sqlite3.DatabaseError as e:
        if not config.PHONE:
            raise
        log.error("import job %s couldn't be ended: %s", jid, type(e).__name__)
        _held[jid] = said
        return 0


def _longer(wait):
    return min(2 * wait, AGAIN_MOST) or AGAIN


def _work(q):
    # (phone mode) jobs to take up again, {id: (when, the wait before)}: nobody there restarts the app, which would end them (recover)
    again = {}
    while True:
        try:
            jid = q.get(timeout=max(0, min(again.values())[0] - time.monotonic()) if again else None)
        except queue.Empty:
            jid = min(again, key=again.get)
        if jid is None:
            return
        try:
            with updater.hold("an import"):   # (F7, #1598) waits out an update's freeze; counted while it runs
                run(jid)
            again.pop(jid, None)
        except Exception as e:   # weakened: as before; run() records its own failures, this is only for a failure to record one
            if jid not in again:   # (once for each job: with what it failed of first)
                log.exception("import job %s", jid)
            if config.PHONE:
                wait = _longer(again.get(jid, (0, 0))[1])
                again[jid] = time.monotonic() + wait, wait
                if _full(e):   # (it may not even have begun)
                    _held.setdefault(jid, _explain(e, None))
        steady.all()


# ---------------------------------------------------------------- one job

def run(jid):
    db = dbm.connect()
    try:
        j = db.execute("SELECT * FROM jobs WHERE id=?", (jid,)).fetchone()
        if config.PHONE and j and (j["state"] == "running" or j["state"] == "queued" and jid in _held):   # taken up again (_work)
            db.execute("UPDATE jobs SET state='running' WHERE id=? AND state='queued'", (jid,))
            _failed(db, j, Failed(INTERRUPTED), j["stage"], again=True)
            _held.pop(jid, None)
            return
        if not j or j["state"] != "queued":
            _held.pop(jid, None)   # its profile deleted, say
            return
        saving = j["stage"] == "saving"   # confirmed after its preview
        # only while it's still queued: cancelled since (a Disconnect during a connection's first pull, #592), it stays so
        if not db.execute("UPDATE jobs SET state='running', stage=?, started=IFNULL(started, ?) WHERE id=? AND state='queued'",
                          ("saving" if saving else "detecting", dbm.now(), jid)).rowcount:
            return
        options = _opts.pop(jid, None)
        try:
            (_save_agreed if config.PHONE else _save)(db, j) if saving else _import(db, j, options)
        except Exception as e:
            words = None
            try:
                if db.in_transaction:   # a commit that was refused leaves its transaction open: nothing of it is saved
                    db.execute("ROLLBACK")
                words = _explain(e, "saving" if saving else None, db, j["profile_id"]) if config.PHONE else None
                now = db.execute("SELECT state, stage FROM jobs WHERE id=?", (jid,)).fetchone() or {"state": None, "stage": None}
                if now["state"] == "done" and not config.PHONE:   # saved, and only what runs after its commit failed: no failure, whose upload goes (a phone's: _failed)
                    log.exception("import job %s was saved; tidying up after it failed", jid)
                    _after_anyway(lambda: _remove_preview(j["profile_id"], jid))
                    return
                if saving and not config.PHONE:   # its files can't roll back with the rest (a phone's: _tidied)
                    _after_anyway(lambda: watch_store.tidy_unsaved(db, j["profile_id"]))
                _failed(db, j, e, now["stage"])
            except Exception:   # weakened: raised again, for _work
                if words:
                    _held[jid] = words
                raise
    finally:
        _ips.pop(jid, None)
        db.close()


def _failed(db, j, e, stage, again=False):
    """run()'s failure: the job marked failed, its upload taken out with that (#1826: not after it; nothing can start it
    again, #547), its preview and the upload's files once that commits. A job cancelled while it ran (#592: its source
    disconnected) stays cancelled, saying why; no failure to log. The failure always lands: if that transaction can't
    be saved, the job is marked failed on its own, its upload discarded after, as before #1826. (#1863) The files
    _import set aside (e.aside) are recorded with the failure, or discarded when it isn't (cancelled, or not saved); a
    fault in setting them aside undoes only that (a savepoint), the copy discarded, and the failure lands as it would. On a phone
    its words are those kept of the first failure (_held); again: they couldn't be saved then, and it's in the log.
    One that's done by then is saved, whatever failed after it: that's logged, and its upload stays."""
    jid, pid, upload_id = j["id"], j["profile_id"], j["upload_id"]
    if config.PHONE and db.execute("SELECT 1 FROM jobs WHERE id=? AND state='done'", (jid,)).fetchone():
        return log.error("import job %s: a step after it was saved failed: %s", jid, type(e).__name__)
    aside = getattr(e, "aside", None)   # (#1863) the upload _import set aside: recorded with the failure, or discarded
    why, said = crypto.enc(_held.get(jid) or _explain(e, stage, db, pid)), []

    def mark():   # the summary read as it's written: a deletion of cycle records may have taken their count out meanwhile
        return db.execute("UPDATE jobs SET state='failed', message=?, finished=?, summary=? WHERE id=? AND state='running'",
                          (why, dbm.now(), counts_only(_summary_of(db, jid)), jid)).rowcount

    def logged():   # the first thing after the commit, so nothing after it can skip it
        if not said:
            said.append(1)
            if again:
                return
            log.error("import job %s (profile %s, upload %s) failed while %s", jid, pid, upload_id, stage, exc_info=e)

    try:
        with dbm.transaction(db):
            if mark():
                dbm.after_commit(db, logged)
                _failed_aside(db, pid, jid, upload_id, aside)
            else:
                _drop_made(db, pid, aside)
            dbm.after_commit(db, lambda: _after_anyway(lambda: _remove_preview(pid, jid)))
            _take_upload(db, pid, upload_id, jid)
    except Exception:   # weakened: the mark failed with its take-out: marked failed again on its own write below, so the job always ends
        if not config.PHONE:   # (there a mark that fails too is tried again and again, and _work logs all of it, once)
            log.exception("import job %s: its failure couldn't be saved with its upload taken out; saved on its own", jid)
        if db.in_transaction:   # begun some other way and left open: never saved, so not joined
            db.execute("ROLLBACK")
        _drop_made(db, pid, aside)
        if not said and mark():
            logged()
        _after_anyway(lambda: _remove_preview(pid, jid))
        _after_anyway(lambda: _drop_upload(db, pid, upload_id, jid))


def _failed_aside(db, pid, jid, upload_id, aside):
    """(#1863) _failed's _set_aside in a savepoint: one that raises (uploads.ready_in, a database error) is undone alone,
    logging ids only, and its copy discarded once the failure commits; the job's failure and take-out go on."""
    if aside is None:
        return
    db.execute("SAVEPOINT failed_aside")
    try:
        _set_aside(db, pid, jid, upload_id, aside, [])
    except Exception as e:   # weakened: only the aside undone; the failure is still saved with its upload taken out
        if not db.in_transaction:   # (a full disk: SQLite has rolled all of it back, and its error stays)
            raise
        db.execute("ROLLBACK TO failed_aside")
        log.error("import job %s: the files set aside in upload %s couldn't be recorded (%s)", jid, aside, type(e).__name__)
        _drop_made(db, pid, aside)
    finally:
        if db.in_transaction:
            db.execute("RELEASE failed_aside")


def _after_anyway(fn):
    """fn, its failure logged and gone on from (what's left is for a sweep: uploads.cleanup at the next start)."""
    try:
        fn()
    except Exception:   # weakened: run after a commit; what's left is for uploads.cleanup at the next start
        log.exception("import jobs: cleaning up after a job")


def _explain(e, stage, db=None, pid=None):
    """Why a job failed, in words. (phone mode) With db and its profile pid, what's damaged there is told from the files."""
    if config.PHONE and _full(e):
        from .phone_add import FULL_SAID
        return FULL_SAID
    # ValueError: an importer's own plain-language reason (the contract); in phone mode only one the app's code raised itself
    told = isinstance(e, Failed) or isinstance(e, ValueError) and (not config.PHONE or said_by_the_app(e))
    if config.PHONE and db and not told and not isinstance(e, sandbox.Crashed):   # (that is its reader, of the file)
        from .phone_damage import not_added
        if said := not_added(db, pid, e):
            return said
    if told:
        msg = (sandbox.told(str(e)) if config.PHONE else str(e)).strip() or "These files couldn't be read."   # (may be its reader's)
    elif stage == "saving":
        msg = "The records were read but couldn't be saved."
    else:
        msg = "The importer stopped with an error while reading these files."
    if "nothing was saved" not in msg.lower():
        msg += " Nothing was saved."
    if not told and not config.PHONE:   # (a phone's person has no log to look in)
        msg += " The details are in the app's log."
    return msg


def _full(e):
    """(phone mode) Whether e, or what it was raised while handling, says that the phone is full."""
    from .phone_backup import _is_full
    return any(map(_is_full, chain(e)))


def _plans(db, pid, importer, data, keep=()):
    """A preview's lab-name and unit plans together (labmap.plan, then unitreview.plan)."""
    return unitreview.plan(db, pid, importer, data, labmap.plan(db, pid, importer, data, keep=keep))


# what a read, its preview and its summary hold of the files that weren't read (#1671); the last four on a phone alone: _left_of, not_read
OF_UNREAD = ("unread", "unread_how", "unread_files", "unchecked", "keepable", "unread_notes", "left_out")


def _sealed(name, data, watch, names, labs, units, extra):
    """A read's preview file's text (ValueError for a number no JSON reads: NaN, Infinity)."""
    return steady.dumps({"importer": name, "data": data, "watch": watch, "paths": names, "labs": labs, "units": units,
                         "choice": extra.get("choice"), **({"scan": extra["scan"]} if extra.get("scan") else {}),
                         **({"own": extra["own"]} if extra.get("own") else {}),   # (phone mode: _own_shown)
                         **({"about": extra["about"]} if extra.get("about") else {}),   # (phone mode: phone_move.cleaned)
                         **({"reported": extra["reported"]} if extra.get("reported") else {}),
                         **{k: extra[k] for k in OF_UNREAD if extra.get(k)},
                         **({"people": extra["people"]} if extra.get("people") else {}),
                         **({"read_warnings": extra["read_warnings"]} if extra.get("read_warnings") else {}),
                         **({"csv_columns": extra["csv_columns"]} if extra.get("csv_columns") else {}),
                         **({"csv_map_used": extra["csv_map_used"]} if extra.get("csv_map_used") else {})},
                      separators=(",", ":"), ensure_ascii=False, allow_nan=False)


def _titled(j):
    """{"title"} of a job that was given one (submit), else {}: for a summary written in place of its last. Only a phone's job has one."""
    was = json.loads(crypto.dec(j["summary"])) if config.PHONE and j["summary"] else {}
    return {"title": was["title"]} if was.get("title") else {}


def _stage(db, jid, stage, importer=None):
    db.execute("UPDATE jobs SET stage=?, importer=IFNULL(?, importer) WHERE id=?", (stage, importer, jid))


def _import(db, j, options=None):
    """Detect, parse and check, then stop: the parsed records go into the job's sealed preview file, and the job
    waits in state "preview" for confirm() or discard(). options: reread's."""
    jid, pid, upload_id = j["id"], j["profile_id"], j["upload_id"]
    cands, copied, made, ended = [], [], None, False   # (#1863) the files set aside, the upload they went into
    done = []   # (#1863) the read's end committed (a review, or nothing to import): what fails after it keeps that, as doc_add's
    title = {}   # (phone mode) its new one
    if config.PHONE:
        from . import phone_add, phone_keep, phone_review
    keeps = None   # (phone mode) what of it can be kept as a document (_keepable)
    try:
        with contextlib.ExitStack() as stack:
            try:
                files = stack.enter_context(uploads.open_plain(db, pid, upload_id))
            except uploads.UploadError as e:   # not finished, or discarded since
                raise Failed(str(e)) from None
            scan = kept = None
            mod = registry.get(j["importer"]) if j["importer"] else None
            cands = aside_candidates(files) if _sets_aside(db, j, options) else []
            keeps = _keepable(files, uploads.picked_files(db, pid, upload_id)) if config.PHONE else None
            if getattr(mod, "READS_SCAN", False):   # recognised here, in the worker; the child gets strings only (#1672)
                scan, kept = _scan(mod, files)
            offered = cands if set(cands) != set(files) else []   # (never the whole upload: below)
            try:
                mod, data, warnings, mark, extra = _read(db, jid, j["importer"], files, pid, options, scan,
                                                         uploads.zip_names(db, pid, upload_id), offered)
            except Exception as e:   # weakened: always raised again; what an offer to keep them has to know is found while they're there
                if keeps and keeps["offer"] and _unread_file(e):
                    keeps["cant"] = phone_keep.refused(files)
                raise
            if extra.get("columns"):   # (#1383) unrecognised lab spreadsheet: wait in preview for column matching
                report = {"columns": extra["columns"], "new": False, "counts": {}, "stamp": _stamp(db, pid), **_titled(j),
                          **({"match_again": True} if config.PHONE and (options or {}).get("match_again") else {})}   # (its review asks of each)
                if extra.get("dates_chosen"):   # (#2032) kept for the read with the columns chosen
                    report.update(dates_chosen=extra["dates_chosen"], date_columns=extra.get("date_columns") or {})
                with preview_lock(jid):
                    with dbm.transaction(db):
                        dbm.after_commit(db, lambda: done.append(True))
                        n = db.execute("UPDATE jobs SET state='preview', stage=NULL, warnings=?, summary=? WHERE id=? AND state='running'",
                                       (crypto.enc("[]"), crypto.enc(json.dumps(report)), jid)).rowcount
                ended = True
                return
            own_for = _prep_owner(db, pid, upload_id) if _only_me_rel(mod.NAME, files, lambda x: _plain_head(files[x])) else None
            own_file = own_for is not None   # (visit-prep 8, M1) someone's own items to come, a member's
            read_in = linked(data)   # once, not per candidate
            unread = [n for n in cands if n not in read_in]
            if set(unread) == set(files):   # (pre-flight F7) never the whole upload: its review would hold nothing
                unread = []
            made, copied = _copy_aside(db, j, unread)
            # (#1671) what was chosen and not read, named at the review (open) and wherever the job's end is told
            gone = read_in | set(copied)
            missed = [x for x in extra.pop("unread", []) if not set(x[1]) <= gone]
            late = [p for p in extra.pop("unchecked", []) if p not in gone]
            if config.PHONE:
                left_, noted, unread_ = _left_of(files, uploads.ready_entries(db, pid, upload_id), keeps, missed, read_in, extra)
            said = None
            if missed or late:
                extra.update(unread=[x[0] for x in missed], unread_how=[x[2] for x in missed], unchecked=bool(late),
                             unread_files=sorted({p for x in missed for p in x[1]}))
                # (one whose importer's own note says it all isn't said again)
                if said := registry.unread_said([(n, how) for n, its, how, told in missed if not told and not set(its) <= set(extra.get("keepable", []))], bool(late)):
                    warnings.append(said)
                    extra["check"] = [*extra.get("check", []), said]
            if config.PHONE:   # what isn't read is said first, and the import isn't called by it (phone_review._unread)
                extra["unread_files"] = sorted(unread_)
                reasons = list(dict.fromkeys(w for w in extra.pop("reasons", None) or [] if w in warnings))   # (its importer's own, for each a file)
                more = ()
                if len(reasons) > NAMED:
                    more, reasons = set(reasons[NAMED:]), reasons[:NAMED]
                    warnings[:] = [w for w in warnings if w not in more]
                more = [f"Not read in this import: {len(more):,} more file{'' if len(more) == 1 else 's'}."] if more else []
                warnings += noted + more
                extra["unread_notes"] = [*([said] if said else []), *noted, *reasons, *more]
                if left_ and _titled(j):
                    title = {"title": phone_add.title(left_)}
            names = sorted(set(files) - set(copied))   # the preview's "paths": never a file taken out
        pictures = {}
        if kept and extra.get("scan"):   # (#1672) each value's place on the page, and the pages' pictures, kept in the worker
            extra["scan"] = _placed(extra["scan"], kept)
            pictures = kept["pictures"]
        kept = None

        for d in data["details"].values():   # stored under a random name, so the type comes from the path in the upload
            if isinstance(d, dict) and d.get("type") == "file" and isinstance(d.get("url"), str) and not d.get("ext"):
                d["ext"] = posixpath.splitext(d["url"].split("#", 1)[0])[1].lstrip(".").lower()
        watch = data.pop("watch", None)   # daily wearable data: saved with watch_store, not as records
        mine = _own_shown(db, pid, upload_id, mod.NAME) if own_file and config.PHONE else None
        if mine:
            extra["own"] = mine
        if mod.NAME == "apple-health" and isinstance(watch, dict):
            preview.dated(data, watch.get("last_payload"))   # its Health Records say when the export was made
        if config.PHONE:
            from . import phone_move
            extra["about"] = phone_move.cleaned(data)
            data.pop("settings", None)
        labs, units = _plans(db, pid, mod.NAME, data)   # lab names to match and unit questions; remembered ones go first
        path = preview_path(pid, jid)
        # cycle tracking asked again (#539), under the lock turning it off takes (cycle_tracking.drop_imported): turned off
        # or its records deleted while this was read, they're left out. An upload left holding nothing (only those, or only
        # what Sanguity doesn't read) is cancelled at once, its upload removed (#542): nothing would show it to cancel it
        with preview_lock(jid):
            from . import cycle_tracking
            dropped = mark and cycle_tracking.mark(db, pid) != mark and isinstance(watch, dict) and watch.pop("cycle", None) is not None
            listed = extra.get("scan") or {}   # (#1672) lines not read listed alone are something to decide, not nothing
            if _holds_nothing({"data": data, "watch": watch, "own": mine, "about": extra.get("about")}) and not extra.get("choices") and not _first_pull(db, jid) \
                    and not (listed.get("rows") or listed.get("unread")):   # (#1164) a form to choose from isn't nothing
                if keeps and keeps["offer"]:
                    offer, keeps = keeps, None   # (refused there, it isn't offered again below)
                    ended = _offer_keep(db, j, offer)
                    return
                who = cycle_tracking.changed_by(db, pid) if dropped else _account(db, j["created_by"])
                made, more = _copy_aside(db, j, [n for n in cands if n not in copied], into=made)   # (#1863) all of them
                copied = copied + more   # so a failure from here never copies one again
                # (visit-prep 8, re-review 2) an export holding nothing but its uploader's own Only me items ends as any
                # upload of nothing does, for everyone; theirs are put back as it does, told to them alone
                own = (mine[0], True, mine[1]) if mine else _prep_own(db, pid, upload_id, mod.NAME) if own_file else None
                with dbm.transaction(db):   # the job cancelled and its files set aside, at once
                    dbm.after_commit(db, lambda: done.append(True))   # first of what runs once it's committed
                    if _cancelled(db, pid, jid, who, None, "running", _with_unread(NOTHING, extra)):
                        if config.PHONE:
                            _keep_lost(db, pid, jid, warnings, extra.get("about"), watch)
                        if own and own[1] and (told := _restore_own(db, pid, upload_id, own[0], own[2])):
                            _keep_own(db, jid, told)
                        _set_aside(db, pid, jid, upload_id, made, copied)
                    else:
                        _drop_made(db, pid, made)
                ended = True
                return
            try:   # (#1218) never a number no browser's JSON.parse reads (NaN, Infinity): the records couldn't be opened
                sealed = _sealed(mod.NAME, data, watch, names, labs, units, extra)
            except ValueError:
                raise Failed(NOT_FINITE) from None
            try:
                sealed = sealed.encode("utf-8")
            except UnicodeEncodeError:   # (#1892) a lone surrogate read from a file (a message cut mid-emoji): U+FFFD in
                data, watch, labs, units, extra, warnings = crypto.mended((data, watch, labs, units, extra, warnings))   # all that's shown
                sealed = _sealed(mod.NAME, data, watch, names, labs, units, extra).encode("utf-8")
            report = {**_report(db, pid, mod.NAME, data, watch, labs, units, extra.get("people"), extra.get("own"), names, extra.get("about")), **_titled(j), **title}
            if own_file and not config.PHONE:   # (visit-prep 8, M1) an export of someone's own Only me items: new to them alone (describe; re-review
                report["ownFor"] = own_for["id"]   # concern 1: to everyone else it's as it would be without the file)
            for k in ("signs", "dates", "choices", "choice", "scan", "csv_map_used", "csv_columns", "check", "withdrawn", *OF_UNREAD):   # how a payments spreadsheet's signs were read, which the review
                if extra.get(k):   # offers to flip (#1199); what a payments file offers to choose from, and what was chosen
                    report[k] = extra[k]   # (#1164); a scanned read's rows and lines, each with its state (#1672); matched CSV columns (#1383)
            if config.PHONE and options and (options.get("by") or options.get("by_hand")):   # chosen for this file, not kept whole
                report["by_hand"] = True   # with nobody asked (phone_review.py)
            os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
            try:
                for k, (_, picture) in sorted(pictures.items()):   # (#1672) sealed beside the preview, gone with it
                    crypto.write_file(page_path(pid, jid, k), picture)
                crypto.write_file(path, sealed)
                with dbm.transaction(db):   # (#1863) the review and its files set aside, taken out of its upload, at once
                    dbm.after_commit(db, lambda: done.append(True))   # first of what runs once it's committed
                    n = db.execute("UPDATE jobs SET state='preview', stage=NULL, warnings=?, summary=? WHERE id=? AND state='running'",
                                   (crypto.enc(json.dumps(warnings)), crypto.enc(json.dumps(report)), jid)).rowcount
                    if n:
                        _set_aside(db, pid, jid, upload_id, made, copied, take=True)
                    else:
                        _drop_made(db, pid, made)
                ended = True
            except BaseException:
                if not done:   # (#1863) never once the review is committed: a removal that failed after it leaves it waiting
                    _remove_preview(pid, jid)
                raise
        if not n:
            _remove_preview(pid, jid)
        elif options and options.get("by") and extra.get("choice"):   # (#1164) counts only: never a category, word or payee
            c = extra["choice"]
            activity.log(db, "import", options["by"], pid, {"action": "choose", "importer": mod.NAME, "job": jid,
                                                             "read": c["read"], "kept": c["kept"]}, ip=_ips.get(jid))
    except Exception as e:   # weakened: re-raised unless the read's end already committed (see below)
        if done:   # (#1863) a failure after the read's end committed (removing a file taken out): never the job's failure,
            # which would undo the review and drop its aside; what's left on disk is for uploads.cleanup at the next start
            log.error("import job %s: a step after its read was saved failed (%s)", jid, type(e).__name__)
            return
        if keeps and _unread_file(e):
            if keeps["offer"]:
                ended = _offer_keep(db, j, keeps, e)
                return
            if keeps["some"] and isinstance(e, NoMatch):   # none of them could be told: what can be kept is said
                raise Failed(phone_review.NOT_KNOWN.replace(phone_keep.NOTHING_SAID, f" {phone_keep.BESIDE_SAID}{phone_keep.NOTHING_SAID}")) from None
        if not ended:   # (#1863) a failure before the read ended: every candidate offered, the ones it read too (_failed)
            made, _ = _copy_aside(db, j, [n for n in cands if n not in copied], into=made)
            e.aside, made = made, None
        raise
    finally:
        if not (ended or done):   # (#1863) a copy the read never recorded: discarded
            _drop_made(db, pid, made)


def _keepable(files, picked):
    """(phone mode) What of an upload's files ({name: handed.Handed}) can be kept as documents: {"offer": phone_keep.offer's, where
    all of them can, "some": the names of those that can, of the ones picked by themselves (picked)}."""
    from . import phone_keep
    return {"offer": phone_keep.offer(files), "some": phone_keep.beside(files, picked)}


NOT_TOLD = ("Not read in this import: {}. Sanguity couldn't tell what it is.", "Not read in this import: {}. Sanguity couldn't tell what they are.")
NOT_LOOKED = ("Not read in this import: {}. Sanguity didn't look into it: add it again by itself.", "Not read in this import: {}. Sanguity didn't look into them: add them again by themselves.")
IN_A_ZIP = ("Not read in this import: {}, from a zip. Add it by itself to keep it as a document.", "Not read in this import: {}, from a zip. Add each by itself to keep it as a document.")
KEEP_ZIP = ("Not read in this import: {}. Add it again by itself to keep what's in it as documents.", "Not read in this import: {}. Add each again by itself to keep what's in it as documents.")
OF_A_ZIP = ("Not read in this import: {}, from a zip. Add it by itself to have it read.", "Not read in this import: {}, from a zip. Add each by itself to have it read.")
NAMED = 5   # files in one note of those that weren't read, and notes of one each; the rest are counted


def _left_of(files, entries, keeps, missed, linked_, extra):
    """(phone mode) What a read left of the files picked (entries: uploads.ready_entries): ([the names of those that were read], [the notes of the
    others, but for unread_said's and the importer's own], {every path that wasn't read}). keeps: _keepable's, given "cant"; missed:
    importers.read's "unread"; linked_: linked()'s. Of extra, "left", "told" and "unsure" (importers._left_by) are taken; it gets "keepable", those of the ones
    picked that can be kept, each by itself, and "left_out": the sealed names of those an export leaves out (not_read)."""
    from . import phone_keep
    from .phone_review import _first, quoted
    left, told, unsure = extra.pop("left", None) or {}, extra.pop("told", None) or [], extra.pop("unsure", None) or []
    left = {p: how for p, how in left.items() if p not in linked_}   # (whatever its reader says)
    junk = lambda n: registry._beside(n) or n.lower().endswith(".ds_store") or "__MACOSX/" in n   # noqa: E731  (what a computer leaves beside files)
    picked = {}
    for e in entries:
        picked.setdefault(e.get("z") or e["p"], set()).add(e["p"])
    unread = {*(p for x in missed for p in x[1]), *left, *told}
    images = {p for p in unread if phone_keep._kind(files[p])}
    sure = unread.difference(unsure, linked_, (p for p, how in left.items() if how == "late"))   # (one not looked into may hold results)
    extra["left_out"] = [e["f"] for e in entries if e["p"] in sure and (e["p"] in images or left.get(e["p"]) == "none" and registry.paper(e["p"]))]
    can = {p for p in images if left.get(p) == "none" and not junk(p)}
    keeps["cant"] = phone_keep.refused({p: f for p, f in files.items() if p in can or keeps["offer"]}, pdfs=True)
    cant, can = {p: w for p, w in keeps["cant"].items() if p in can}, can - set(keeps["cant"])
    enough = {p for p in told if left.get(p) == "none" and p not in can}   # (its importer's note says why, and there's nothing to do with it)
    cant = {p: w for p, w in cant.items() if p not in enough}
    whole, inner = [], []   # the zips that would be kept whole; what's named by itself of the others
    said = {"late": [], "none": [], registry.ALONE: []}   # by what becomes of them: names of files, and of zips of which nothing is known
    for n, of in picked.items():
        ps = [p for p in sorted(of) if p in left and p not in enough and not junk(p)]
        hows = {left[p] for p in ps}
        if n in of:   # (picked by itself)
            if ps and n not in can and n not in cant:
                said[left[n]].append(n)
        elif ps and len(ps) == len(of) and can.issuperset(ps):
            whole.append(n)
        elif ps and len(ps) == sum(not junk(p) for p in of) and len(hows) == 1 and hows <= {"late", "none"} and not any(p in can or p in cant for p in ps):
            said[left[ps[0]]].append(n)   # (all of it is one: nothing in it is known, or looked into)
        else:
            inner += [p for p in ps if p in can]
            for p in ps:
                if p not in can and p not in cant:
                    said[left[p]].append(p)
    extra["keepable"] = [n for n in picked if n in can]
    names = collections.Counter(posixpath.basename(p) for p in files)

    def called(p):   # with its zip where another has the name
        z = next((n for n, of in picked.items() if p in of and p != n), None)
        name = posixpath.basename(p)
        return quoted(f"{posixpath.splitext(posixpath.basename(z))[0]}/{name}" if z and names[name] > 1 else name, 60)

    def note(words, of):
        return [words[len(of) > 1].format(_first([called(p) for p in of], NAMED))] if of else []
    notes = [*note(NOT_LOOKED, said["late"]), *note(OF_A_ZIP, said[registry.ALONE]), *note(IN_A_ZIP, inner), *note(KEEP_ZIP, whole), *note(NOT_TOLD, said["none"]),
             *(f"Not read in this import: {x}" for x in list(cant.values())[:NAMED])]
    if len(cant) > NAMED:
        notes.append(f"Not read in this import: {len(cant) - NAMED:,} more that can't be kept as documents.")
    return [n for n, of in picked.items() if not of <= unread and not junk(n)], notes, unread


class NoMatch(Failed):
    """No importer knows the files."""


def _unread_file(e):
    """(phone mode) Whether a read that ended so says something of the file, as against the phone: one that's full, a reader that
    didn't start or was stopped, or a fault of the app's own."""
    if _full(e) or isinstance(e, (sandbox.NoReader, sandbox.Stopped)):
        return False
    return isinstance(e, (Failed, sandbox.Crashed)) or isinstance(e, ValueError) and said_by_the_app(e)


def _offer_keep(db, j, keeps, e=None):
    """(phone mode) A read that found no records in files that can be kept as documents: the job waits in "preview" with that alone
    (phone_review.py, phone_keep.py), its upload as it came. e: why it was read as nothing, kept in words where that says
    more than that nobody knows such files. True. Failed, in words, where one of them can't be kept: they'd be kept all or none. keeps: _keepable's, with "cant"
    (phone_keep.refused's)."""
    from . import phone_keep
    offer = keeps["offer"]
    if offer["n"] > phone_keep.doc_add.MAX_FILES:
        raise Failed(phone_keep.MANY_SAID + phone_keep.NOTHING_SAID) from None
    if cant := list((keeps.get("cant") or {}).values()):
        more = f" So {'is' if len(cant) == NAMED + 1 else 'are'} {len(cant) - NAMED:,} more." if len(cant) > NAMED else ""
        others = " Add the others again without " + ("it" if len(cant) == 1 else "them") + " to keep them as documents." if len(cant) < offer["n"] else ""
        raise Failed(" ".join(cant[:NAMED]) + more + others + phone_keep.NOTHING_SAID) from None
    jid, why = j["id"], None
    if isinstance(e, sandbox.Crashed):
        log.error("import job %s: its files, which can be kept as documents, couldn't be read", jid, exc_info=e)
    elif e is not None and not isinstance(e, NoMatch):
        why = _explain(e, None)
    held = {**_titled(j), "keep": offer, **({"why": why} if why else {})}
    with dbm.transaction(db):
        db.execute("UPDATE jobs SET state='preview', stage=NULL, warnings=?, summary=? WHERE id=? AND state='running'",
                   (crypto.enc("[]"), crypto.enc(json.dumps(held)), jid))
    return True


NOT_FINITE = ("These files hold a number too large to keep or not a number at all (such as Infinity or NaN), so they "
              "weren't read.")   # (#1218)
NOTHING = "Nothing in this upload could be imported, so it was removed."   # a job cancelled holding nothing (#542)
NOTHING_NEW = "Nothing new to add, so the upload was removed."   # a save of what's all here by now (#547)
ALL_HERE = "Nothing new to add: it's all in the profile already."   # ...whose upload another job uses


def _with_unread(message, held):
    """(#1671) A job's ending message, what it didn't read named after it (held: a read's extra, or its preview)."""
    if config.PHONE:
        from . import phone_review
        return " ".join([message, *(w for _, w in phone_review._set_aside(held)), *(held.get("unread_notes") or [])])
    if not (held.get("unread") or held.get("unchecked")):
        return message
    things = list(zip(held.get("unread") or [], held.get("unread_how") or []))
    return f"{message} {registry.unread_said(things, held.get('unchecked'))}"


def _keep_lost(db, pid, jid, warnings, about, watch):
    """(phone mode) What was lost of files that hold nothing to add, kept for the review of the job that ended with that: the
    importer's notes of it, and an export's settings that are left out."""
    from . import phone_move, phone_review
    notes = phone_review.lost(warnings) + phone_move.left_out(phone_move.Move(db, pid, about, watch).told())
    db.execute("UPDATE jobs SET warnings=? WHERE id=?", (crypto.enc(json.dumps(notes)), jid))


def _first_pull(db, jid):
    """Whether the job is a connected source's first pull, whose save starts its syncing (sync.first_saved): never
    cancelled for holding nothing."""
    return db.execute("SELECT 1 FROM connections WHERE first_job=?", (jid,)).fetchone() is not None


def _account(db, uid):
    return db.execute("SELECT id, username FROM users WHERE id=?", (uid,)).fetchone() if uid else None


def _holds_nothing(held):
    """Whether a preview's file (or its parts) holds no records at all, new or already here (#539: an upload of cycle
    records only, once they're left out), as the page's sgNothing says of its summary."""
    if config.PHONE:   # an export's settings, and the doses a watch logged
        from . import phone_move
        if phone_move.holds(held.get("about")) or (held.get("watch") or {}).get("med_doses"):
            return False
    return not preview.adds_anything(held["data"]) and not any(_watch_counts(held.get("watch") or {}).values()) \
        and not export.brings(held["data"]) \
        and not (held.get("own") and visitprep.own_groups(held["own"][0])[0])   # an export's journal, corrections... (#589); on a phone, one's own notes


def aside_candidates(files):
    """The files of an upload a read may set aside, as documents to offer (#1863, the design's owner answer 2: the
    generic rule), from {path in the upload: plain path or handed.Handed}: those at its top level (no "/") whose bytes
    are a PDF, a JPEG or a PNG (doc_add.kind_of on the first 1024, never the name), of 0 < size <= doc_add.max_bytes(),
    sorted by path, the first doc_add.MAX_FILES of them."""
    out = []
    for name in sorted(files):
        if "/" in name:
            continue
        path = files[name]
        try:
            if isinstance(path, handed.Handed):
                size = path.size
            else:
                st = os.lstat(path)
                if not stat.S_ISREG(st.st_mode):   # a regular file only, as importers.files_in skips a symlink
                    continue
                size = st.st_size
            if not 0 < size <= doc_add.max_bytes():
                continue
            with handed.opened(path) as f:
                head = f.read(1024)
        except OSError:
            continue
        if doc_add.kind_of(head) in ("pdf", "jpg", "png"):
            out.append(name)
            if len(out) >= doc_add.MAX_FILES:
                break
    return out


def linked(data):
    """The upload's files the records read link (#1863, the design's owner answer 2): every detail's {"type": "file",
    "url": str}, without its "#..." part. A read's candidates (aside_candidates) these name aren't set aside."""
    out = set()
    for d in ((data or {}).get("details") or {}).values():
        if isinstance(d, dict) and d.get("type") == "file" and isinstance(d.get("url"), str):
            out.add(d["url"].split("#", 1)[0])
    return out


def _report(db, pid, name, data, watch, labs, units=None, people=None, own=None, names=(), about=None):
    """What the preview shows: whose records the upload says they are, beside the profile's own (people: _people.py), what's new, the duplicates of what the profile has now, and possible matches from other
    sources (#96), with the profile's records stamp (_stamp) it was found against. own (_own_shown's), names (the
    files read) and about (phone_move.cleaned's): the phone app's review's."""
    rev = records.rev(db, pid) if config.PHONE and not (watch or about or export.brings(data)) else None
    stamp = _stamp(db, pid, rev)
    named = labmap.apply(data, labs["auto"])
    dups = preview.find(db, pid, name, named)
    report = preview.report(named, dups, summarise)
    possible = crossmatch.for_preview(db, pid, named, dups)
    report["possible"] = crossmatch.public(possible)   # from other sources (#96)
    # a lab name is asked about only while its series brings something new (#497: not one whose results are all here)
    listed = [e for e in labs["listed"] if not _all_here(named, dups, int(e["ref"][2:]))]
    report["labs"], report["lab_targets"] = listed, labs["targets"] if listed else []
    report["units"] = [{**unitreview.public(e), **({"of": e["of"]} if len(e["of"]) > 1 else {})} for e in (units or {}).get("asked") or []
                       if not all(_all_here(named, dups, i) for i in e["of"])]
    # (#1103) a first import into a profile with no lab series yet: nothing of its own to match to, so the page shows
    # the names closed, kept as they are unless someone opens them
    report["labs_first"] = bool(listed) and not db.execute("SELECT 1 FROM series WHERE profile_id=? LIMIT 1", (pid,)).fetchone()
    if watch:   # what the profile has already counts as already here (#497), not as new
        fresh, here, _ = _watch_split(db, pid, watch)
        report["counts"].update(fresh)
        report["range"] = _with_days(report["range"], watch, phone.zone(db))   # the dates the upload covers, its watch data's too (#500)
        if here:
            report["duplicates"]["watch"] = here
        report["new"] = report["new"] or any(fresh.values())
    if config.PHONE:   # what the phone app's review shows besides, an export's parts as they'd be put back
        from . import phone_move, phone_review
        move = phone_move.Move(db, pid, about, watch)
        report["phone"] = phone_review.prepared(db, pid, name, named, dups, _watch_split(db, pid, watch)[2] if watch else None,
                                                len(possible), own, names, move.fill if move else None)
        report["phone"]["about"] = phone_move.told(db, pid, about, watch, move)
        report["new"] = report["new"] or phone_review.brings(report["phone"])
    elif name == "sanguity" and (ending := corrected_here.schedules(db, pid, data, dups)):   # (#2139) the schedules here that end by the export
        report["schedules"] = ending
    if (back := export.brings(data)):   # an export's corrections, journal, medication log and reminders (#589)
        report["restores"] = back
        if not config.PHONE:   # (phone_review.py says these its own way, and phone_undo.py takes them back)
            if (reach := corrected_here.found(db, pid, data, dups)):   # those that change records the profile has
                report["corrects"] = reach
            if (n := export.med_changes(db, pid, data)):   # how many of them go with the import's Undo
                report["med_changes"] = n
        report["new"] = report["new"] if config.PHONE else True
    if people:
        called = db.execute("SELECT name FROM profiles WHERE id=?", (pid,)).fetchone()[0]
        called = "" if called == prof.DEFAULT_NAME else called
        born = person.of(settings.merged(db, pid, None))["birthDate"]
        report["people"] = _people.said(people, called, born)
        if config.PHONE:   # the same for its review, each name in quotes
            report["phone"]["whose"] = {"text": _people.said(*phone_review.in_quotes(people, called), born)["text"],
                                        "sure": not report["people"]["differs"] and _people.is_of(people[0], called, born)}
    report["stamp"] = stamp
    if rev is not None:   # it brings neither doses nor what an export has of its own
        report["stamp_rev"] = rev
    return report


def _all_here(data, dups, i):
    """Whether every result of data's lab series i is a duplicate (preview.find's dups)."""
    s = (data.get("labs") or [])[i] if i < len(data.get("labs") or []) else None
    if not isinstance(s, dict):
        return False
    pts, txt = s.get("pts") or [], s.get("txt") or []
    here = len(dups["points"].get(i, ())) + len((dups.get("updates") or {}).get(i, ()))   # (updated in place, #869)
    return i in dups["series"] or bool(pts or txt) and here >= len(pts) and len(dups["txt"].get(i, ())) >= len(txt)


def _watch_split(db, pid, watch):
    """An import's watch data counted as what's new to the profile and what it has already (watch_store.unseen):
    (the new counts, as _watch_counts gives them, {count key: how many already here}, the new data itself)."""
    new = watch_store.unseen(watch_store.load(db, pid), watch)
    whole, fresh = _watch_counts(watch), _watch_counts(new)
    return fresh, {k: n - fresh.get(k, 0) for k, n in whole.items() if n > fresh.get(k, 0)}, new


def _with_days(rng, watch, own=None):
    """A range ({"from", "to"} or None, summarise's) widened to the days of watch data (#500): its daily points',
    workouts' and home readings' (an Apple Health export's later days may be all it brings that's new), a time with
    an offset on its day in the data's own time zone ("tz": a zone's name or "UTC-0700"), as its daily points are;
    or in own, a phone's (phone.zone)."""
    w = watch or {}
    tz, off = timezone.utc, re.fullmatch(r"UTC([+-])(\d\d)(\d\d)", str(w.get("tz") or ""))
    try:
        tz = (timezone((-1 if off[1] == "-" else 1) * timedelta(hours=int(off[2]), minutes=int(off[3]))) if off
              else ZoneInfo(str(w.get("tz") or "UTC")))
    except (ZoneInfoNotFoundError, ValueError, OSError):
        pass

    def day(s):
        try:
            t = datetime.fromisoformat(str(s).replace("Z", "+00:00"))
        except ValueError:
            return str(s)[:10]
        try:
            return (t.astimezone(own or tz) if t.tzinfo else t).date().isoformat()
        except OverflowError:
            return str(s)[:10]
    days = {str(p[0])[:10] for m in w.get("metrics") or [] if isinstance(m, dict) for p in m.get("pts") or [] if isinstance(p, list) and p}
    days |= {day(x.get("start")) for x in w.get("exercise") or [] if isinstance(x, dict)}
    days |= {day(r[0]) for k in watch_store.READINGS for r in w.get(k) or [] if isinstance(r, list) and r}
    days = {d for d in days if re.match(r"^\d{4}-\d{2}-\d{2}$", d)} | ({rng["from"], rng["to"]} if rng else set())
    return {"from": min(days), "to": max(days)} if days else None


PLANNED = "rule.6"   # which rule a review's names and units were planned by: raised when that changes what one offers


def _stamp(db, pid, rev=None):
    """How the profile's records stand, cheaply: each table's count and latest row. Anything saved or undone since a
    preview was read changes it, and the preview is read again (freshen). With the remembered lab-name matches: how
    many were never checked (#575) and how many times they've changed (labmap.rev, #583), so any choice remembered,
    kept, changed or forgotten plans its lab names again too, as does the upgrade to schema version 38 (a stamp
    without it), whose matches to check (#569) a preview planned before it applied, and the profile's unit choices
    (needs-a-look 5, #1648: count, latest id, latest change), so one made meanwhile plans the review again, as does a
    correction or a change to a medication, which the review names an export's beside (corrected_here.py), and a change
    to a schedule (#2139: count, latest id, latest change; not on a phone, whose own parts say more). PLANNED
    last: a review planned by an older rule is planned again. rev: the records_rev to say in place of the one it has (_stands)."""
    parts = [f"{n}.{m or 0}" for n, m in (db.execute(f"SELECT COUNT(*), MAX(id) FROM {t} WHERE profile_id=?", (pid,)).fetchone()
                                          for t in ("imports", "events", "series", "edits", "same_results", "cost_marks", "med_entries", "med_supply"))]
    unchecked = db.execute("SELECT COUNT(*) FROM labmaps WHERE checked IS NULL").fetchone()[0]
    if config.PHONE:   # what its review says of an export's own parts (phone_review.prepared) stands on these too
        from . import phone_move, summary
        parts.append(phone_move.stamp(db, pid))
        parts += [f"{records.rev(db, pid) if rev is None else rev}", str(summary.time_zone(db, phone.person_id(db)))]   # (the doses it adds are held against the clock here)
        parts += [f"{n}.{m or 0}" for n, m in (db.execute(f"SELECT COUNT(*), MAX(id) FROM {t} WHERE profile_id=?", (pid,)).fetchone()
                                               for t in ("visit_prep_items", "doc_tags", "csv_maps"))]
    un, umax, ulat = db.execute("SELECT COUNT(*), MAX(id), MAX(IFNULL(changed, created)) FROM unit_choices WHERE profile_id=?", (pid,)).fetchone()
    sn, smax, slat = db.execute("SELECT COUNT(*), MAX(id), MAX(IFNULL(changed, created)) FROM med_reminders WHERE profile_id=?", (pid,)).fetchone()
    return ";".join(parts + ([] if config.PHONE else [f"schedules.{sn}.{smax or 0}.{slat or 0}"]) + [f"labmaps.{unchecked}.{labmap.rev(db)}", f"units.{un}.{umax or 0}.{ulat or 0}", PLANNED])


def _stands(db, pid, stamp, rev):
    """Whether the profile's records still are as a review was read against (its summary's stamp). rev, its stamp_rev: (phone mode) the
    records_rev they were at, for a file that no dose logged since changes anything of."""
    return stamp == _stamp(db, pid, rev if rev is not None and records.only_dosed(db, pid, rev) else None)


_FRESHENING = [threading.Lock() for _ in range(16)]   # freshen, one at a time per job (#521), by its id


def freshen(db, pid, jid):
    """A preview read again against the profile as it is now (#490), when its records have changed since it was read:
    the same file saved meanwhile shows as already here, not as new. Only what the page shows changes: what's saved is
    found again on confirm anyway (_save), but for the lab names to match, planned again and kept for confirm (#497).
    A preview that can't be read again keeps what it said. One at a time per job (#521): the open review's own fetch
    and the Overview's list can ask together, and the second then finds the first's summary already fresh."""
    with preview_lock(jid):
        _freshen(db, pid, jid)


def freshen_held(db, pid, jid):
    """freshen, with preview_lock held already (cycle_tracking.drop_imported, #534)."""
    _freshen(db, pid, jid)


def preview_lock(jid):
    """Held while a waiting preview is read and written again: by freshen, and by turning cycle tracking off
    (cycle_tracking.drop_imported, #526), so neither writes back what the other took out."""
    return _FRESHENING[int(jid) % len(_FRESHENING)]


def rewrite_preview(db, jid, path, held):
    """A waiting preview's file written again (with preview_lock held); not for a job saved or cancelled before or
    while it's written, whose file mustn't come back (#521). Returns whether it's still waiting, written."""
    if _left(db, jid):
        return False
    crypto.write_file(path, crypto.utf8(steady.dumps(held, separators=(",", ":"), ensure_ascii=False)))
    if _left(db, jid):
        _remove_preview(None, jid, path)
        return False
    return True


def _left(db, jid):
    """The job no longer needs its preview file: saved, failed or cancelled (or gone); a confirmed one still does."""
    r = db.execute("SELECT state FROM jobs WHERE id=?", (jid,)).fetchone()
    return not r or r["state"] not in ("preview", "queued", "running")


def _freshen(db, pid, jid, state="preview"):
    r = db.execute("SELECT summary FROM jobs WHERE id=? AND profile_id=? AND state=?", (jid, pid, state)).fetchone()
    if not r or not r["summary"]:
        return
    old = json.loads(crypto.dec(r["summary"]))
    if old.get("columns") or old.get("keep"):   # (#1383) waiting for column matching, or to be kept as a document: no preview file to refresh
        return
    if _stands(db, pid, old.get("stamp"), old.get("stamp_rev")):
        return
    path = preview_path(pid, jid)
    try:
        held = steady.loads(crypto.read_file(path))
        # the lab names to match and unit questions planned again too (#497, #1648), what was asked still asked
        labs, units = _plans(db, pid, held["importer"], held["data"], keep={e["ref"] for e in (held.get("labs") or {}).get("listed") or []})
        report = {**{k: old[k] for k in ("title", "signs", "dates", "choices", "choice", "scan", "csv_map_used", "csv_columns", "check", "withdrawn", *OF_UNREAD,
                                          "answers", "by_hand") if old.get(k)},   # (#1672, #1383; the last two the phone app's, phone_review.py)
                  **_report(db, pid, held["importer"], held["data"], held.get("watch"), labs, units, held.get("people"), held.get("own"),
                            held.get("paths") or (), held.get("about"))}
        if old.get("ownFor"):   # (visit-prep 8) an export's own Only me file, its uploader's
            report["ownFor"] = old["ownFor"]
        if (labs, units) != (held.get("labs"), held.get("units")) and not rewrite_preview(db, jid, path, {**held, "labs": labs, "units": units}):   # what confirm (_save) reads the choices against
            return
    except Exception:   # gone (saved or cancelled meanwhile), or an importer since removed
        log.warning("the preview of job %s couldn't be read again", jid, exc_info=True)
        return
    db.execute("UPDATE jobs SET summary=? WHERE id=? AND state=?", (crypto.enc(json.dumps(report)), jid, state))


_READ_DAILY = watch_store.READ_DAILY   # the daily summaries of readings, not days of activity data (#534)


def _watch_counts(watch):
    days = {str(p[0])[:10] for m in watch.get("metrics") or [] if isinstance(m, dict) and not str(m.get("key") or "").startswith(_READ_DAILY)
            for p in m.get("pts") or [] if isinstance(p, list) and p}
    return {"watch_days": len(days), "workouts": len(watch.get("exercise") or []), **watch_store.ecg.counts(watch),   # ECGs (#182)
            **watch_store.measure_counts(watch),   # home readings, glucose, heights (#223); cycle records: the preview's only,
            **({"cycle": len(watch["cycle"])} if watch.get("cycle") else {})}   # read only while tracking is on (#223)


def _keyed_scan(db, pid, data):
    """(#1398) Each scanned result's "scan" gets the key of its document's first record beside the document's id."""
    from . import doccat
    keys = {}
    for d in (data.get("details") or {}).values():
        sc = d.get("scan") if isinstance(d, dict) else None
        if isinstance(sc, dict) and isinstance(sc.get("doc"), str):
            if sc["doc"] not in keys:
                keys[sc["doc"]] = doccat.scan_key(db, pid, sc["doc"])
            if keys[sc["doc"]]:
                sc["key"] = keys[sc["doc"]]


class _Moved(Exception):
    """(phone mode) The records changed between the look at a review and the write that saves it."""


class _Tried(Exception):
    """(phone mode) A save tried in a copy of the database got as far as it goes there, and is undone (_tried)."""


def _save_agreed(db, j):
    """(phone mode) _save, only while the review still says what the person agreed to (confirm's agreed): an import saved or
    undone, or a correction made, while this one waited its turn can change what it does. Then it's back at its review,
    with nothing saved."""
    from . import phone_review
    jid, pid = j["id"], j["profile_id"]
    agreed = (json.loads(crypto.dec(j["summary"])) if j["summary"] else {}).get("agreed")
    if agreed is None:
        return _tidied(db, pid, lambda: _save(db, j))
    for _ in range(5):   # (once more only when something was saved in that moment)
        j = db.execute("SELECT * FROM jobs WHERE id=?", (jid,)).fetchone()
        looked = json.loads(crypto.dec(j["summary"]))
        stamp, rev = looked.get("stamp"), looked.get("stamp_rev")
        if _stands(db, pid, stamp, rev):
            try:
                return _tidied(db, pid, lambda: _save(db, j, stamp, rev, _tried(db, j, stamp, rev)))
            except _Moved:
                pass
        with preview_lock(jid):
            _freshen(db, pid, jid, "running")
        if phone_review.waiting(db, pid, jid, j["confirmed_by"])["mark"] != agreed:
            break
    db.execute("UPDATE jobs SET state='preview', stage=NULL WHERE id=? AND state='running'", (jid,))


def _tidied(db, pid, save):
    """(phone mode) save(), and where it fails what its watch data left goes: that's written to files, which no rollback takes back.
    What can't go now does before the next save, or at the next start."""
    late = (OSError, ValueError, sqlite3.Error, crypto.KeyError_)
    with contextlib.suppress(*late), dbm.step(db):   # (step: this is no save)
        watch_store.drop_unsaved(db, pid)
    was, done = watch_store.summaries(pid), False
    try:
        out = save()
        done = True
        return out
    finally:
        if not done:
            with contextlib.suppress(*late), dbm.step(db):
                watch_store.drop_unsaved(db, pid, was)


def _tried(db, j, stamp, rev):
    """(phone mode) Whether the save could be made first in a copy of the database, with all of the app's pages built of it there: a
    big file takes that a while, and nobody's write waits for it. Raises what the save would for a file that can't be shown."""
    from . import phone_try
    try:
        with phone_try.aside(db) as copy:
            if copy is not db:
                _save(copy, j, stamp, rev, None)
    except _Tried:
        return True
    except (sqlite3.OperationalError, MemoryError):   # no room for it: the save finds out, or goes the other way
        pass
    return False


def _save(db, j, stamp=None, rev=None, tried=False):
    """Save a confirmed preview: what it found, less what the profile has by now (unless chosen to keep anyway),
    checked again, in one transaction with the job's "done". stamp: how the records stood (_stamp) as its review was
    looked at, else _Moved (_save_agreed); what the profile has already is then found before the write lock, as it's held to be
    the same under it (rev: _stands). tried: whether the app's pages were built of it in a copy (_tried); None: this is
    that copy, and it ends in _Tried. A scanned read's (READS_SCAN) records are built again
    from its held scan's decisions (_rebuilt), and it fails (SCAN_UNDECIDED) while any is still to make."""
    jid, pid, upload_id = j["id"], j["profile_id"], j["upload_id"]
    path = preview_path(pid, jid)
    try:
        held = steady.loads(crypto.read_file(path))
    except FileNotFoundError:
        raise Failed("The preview of this import is gone; start it again.") from None
    name = held["importer"]
    mod = registry.get(name)
    label = mod.LABEL if mod else name
    held["labs"] = labmap.recheck(db, pid, held.get("labs"))   # one now to check, forgotten, changed or another's isn't applied (#575, #583, #927)
    if getattr(mod, "READS_SCAN", False):   # (#1672, preflight C3) only what was decided, rebuilt here: never the preview's records
        if _undecided(held.get("scan")):
            raise Failed(SCAN_UNDECIDED)
        held["data"], _ = _rebuilt(mod, held["scan"], held.get("reported"))
        _keyed_scan(db, pid, held["data"])
    data, watch, names = held["data"], held.get("watch"), set(held.get("paths") or ())
    keep = json.loads(j["keep"]) if j["keep"] else []
    sent = json.loads(crypto.dec(j["labs"])) if j["labs"] else {}
    held["units"] = unitreview.recheck(held.get("units"), data, held["labs"])   # (a plan made before its rule, #1671)
    held["units"] = unitreview.without(held["units"], unitreview.elsewhere((held.get("labs") or {}).get("listed"), sent))
    picks = unitreview.choices(held.get("units"), json.loads(crypto.dec(j["units"])) if j["units"] else {})
    # (#497) a row kept apart under its own name stays so, whatever its box in the names table said of its namesake
    stays = {e["ref"] for e in (held.get("labs") or {}).get("listed") or [] if e.get("asked")} & (set(picks["keep"]) - set(picks["rename"]))
    sent = {ref: t for ref, t in sent.items() if ref not in stays}
    raw, data = data, labmap.apply(data, {**labmap.choices(held.get("labs"), sent), **picks["rename"]})   # series names as matched
    from . import brought, cycle_tracking, phone_undo
    own, own_rels, own_unread = _prep_own(db, pid, upload_id, name)   # (visit-prep 8) read before the write lock (fix round 1, I3)
    person = until = move = None
    if config.PHONE:
        from . import phone_move, phone_review, phone_try, settings
        person = (phone_review._owner(db, pid) or {"id": phone.person_id(db)})["id"]
        until = ((json.loads(crypto.dec(j["summary"])) if j["summary"] else {}).get("phone") or {}).get("until") or f"{settings.local_now(db, person):%Y-%m-%dT%H:%M}"   # what its review said
    if config.PHONE and own_rels and crypto.mended([own, own_unread]) != held.get("own"):   # only what the review said
        own, own_unread = None, True

    def found():
        """What the profile has of it already, what's new, what's wrong with that, and what's skipped."""
        dups = preview.keep(data, preview.find(db, pid, name, data), keep)
        new = preview.trim(data, dups)
        problems = registry.check({"data": new, "warnings": []}, names, getattr(mod, "IMPORTS", False))   # a trimmed lab day must still hold together
        return dups, new, problems, None if problems else preview.report(data, dups, summarise)["duplicates"]
    before = found() if stamp is not None else None
    with _photos(db, pid, upload_id, names, data) as taken, export.photo_files(pid) as written, dbm.transaction(db):
        dbm.after_commit(db, written.clear)   # first of what runs once it's committed: the photos written are the import's then
        if stamp is not None and not _stands(db, pid, stamp, rev):
            raise _Moved
        since = phone_try.last_event(db) if config.PHONE else None
        marks = phone_undo.before(db, pid) if config.PHONE else None
        if config.PHONE:   # what of an export's settings comes, as the profile is now and as was answered
            move = phone_move.Move(db, pid, held.get("about"), watch, phone_move.picked(json.loads(crypto.dec(j["summary"])) if j["summary"] else {}))
            watch = move.watch
        # what the profile has already, found under the write lock (#592): the same records saved by another save at the
        # same time (a sync, another review of the same file, records typed in) are found here, and not saved twice
        dups, new, problems, skipped = before or found()
        if problems:
            raise Failed(f"Without the duplicates, the {label} records couldn't be loaded: " + "; ".join(problems[:5]) + ".")
        chosen = set(json.loads(j["same"]) if j["same"] else [])   # possible matches confirmed as the same (#96)
        same = [x for x in crossmatch.for_preview(db, pid, data, dups) if x["ref"] in chosen] if chosen else []

        sealed = {rel: p for uid, rel, p in uploads.stored_files(db, pid) if uid == upload_id and rel in names}

        def stored(url):
            """The sealed copy of the file a document link names, or None."""
            p = sealed.get(url.split("#", 1)[0]) if isinstance(url, str) else None
            return os.path.realpath(p) if p and os.path.isfile(p) else None

        summary = {**summarise(new), **_titled(j)}
        summary["counts"]["documents"] = 0
        if config.PHONE:
            summary["phone"] = phone_review.beyond(new)
        for k in OF_UNREAD:   # (#1671) for Import history and the saved card
            if held.get(k):
                summary[k] = held[k]
        summary["skipped"] = {k: skipped[k] for k in ("events", "kinds", "results", "other")}
        summary["held_by"] = preview.held_by(db, pid, data, dups)   # whose they are, for those imports' Undo to say
        if same:
            summary["linked"] = len(same)
        who_id = j["confirmed_by"] or j["created_by"]
        who = db.execute("SELECT id, username FROM users WHERE id=?", (who_id,)).fetchone() if who_id else None

        def photo(rel):   # a journal photo an export names (#589): its sealed copy in the upload
            if taken:
                return taken(rel)
            p = stored(rel)
            return crypto.read_file(p) if p else None

        # cycle records only while tracking is on, asked under the write lock (#542: turned off while this waited to be
        # saved), and not those a deletion covers, done or still owed: drop_imported writes the review's file again without
        # them, but it was read above, before the lock (covers). Left holding nothing, it's cancelled like an empty
        # preview, its upload removed, not saved as an import of nothing
        cancelled = None
        if isinstance(watch, dict) and watch.get("cycle") and (not cycle_tracking.is_on(db, pid) or cycle_tracking.covers(db, pid, jid)):
            watch = {k: v for k, v in watch.items() if k != "cycle"}
            if _holds_nothing({"data": data, "watch": watch, "own": held.get("own"), "about": held.get("about")}) and not _first_pull(db, jid):
                cancelled = _cancelled(db, pid, jid, cycle_tracking.changed_by(db, pid), None, "running",
                                       _with_unread(NOTHING, held))
                if cancelled and config.PHONE:
                    _keep_lost(db, pid, jid, json.loads(crypto.dec(j["warnings"])) if j["warnings"] else [], held.get("about"), watch)
        if not cancelled:
            # watch data: what the profile has already is counted as skipped (#497); all of it there, it isn't saved again
            fresh, here, new_watch = _watch_split(db, pid, watch) if watch else ({}, {}, None)
            if here:
                summary["skipped"]["watch"] = here
            summary["range"] = _with_days(summary["range"], new_watch, phone.zone(db))   # what it brought, the wearable's new days too (#500)
            watch = watch if any(fresh.values()) or move and move.doses else None
            # an export's corrections, journal, medication log and reminders (#589), what the profile hasn't already;
            # (visit-prep 8) its uploader's own Only me visit prep items, for them alone: their account asked here, under the
            # write lock (_prep_owner: still a member)
            owner = _prep_owner(db, pid, upload_id) if own_rels else None
            preps = phone_review.last_prep(db) if config.PHONE else None
            was = None if config.PHONE else brought.before(db, pid)   # (phone mode: phone_undo.py's own account, of all it writes)
            back = export.restore(db, pid, data, photo, written, own=own if owner else None, owner=owner, until=until) \
                if export.brings(data) or (owner and own) else None
            if config.PHONE and back:
                back["prepBare"] = phone_review.bare_preps(db, pid, preps)
            restored = {k: v for k, v in (back or {}).items()
                        if v and k not in ("here", "photos_missing", "docLinks_dropped", "prepOwn_left", "prepOwn_room", "dosesFar", "dosesBeside",
                                           *(() if config.PHONE else ("prepOwn",)))}   # (on a phone there's one person)
            if restored:
                summary["restored"] = restored
            if owner and (told := _own_told(owner, back or {}, own_unread)):   # (visit-prep 8) someone's own items: told
                summary["prepOwn"] = told                                       # to them alone (describe)
            if (back or {}).get("docLinks_dropped"):   # (#1899) links whose records the export doesn't bring, said on the result
                summary["links_dropped"] = back["docLinks_dropped"]
            corrected = bool(brought.added(db, pid, was)) if back is not None and not config.PHONE else False
            # all of it here by now (#547: the same file in two reviews, one added): no import, and nothing to undo or
            # remove the upload by, so it's cancelled with it, saying so; a first pull is saved, its upload removed below
            # results here their source sends again, updated in place (#869), and records of any kind (#920)
            amended = preview.updates(dups) + preview.changes(dups)
            # (visit-prep 8, re-review concern 1) the uploader's own items, written above, never count: what everyone
            # else sees ends as it would without them, and the uploader alone is told of theirs (describe)
            # (phone mode) whatever it wrote besides records needs an import too: its Undo takes it back, or says it stays
            wrote = config.PHONE and (any(k not in ("prepLeft", "dosesAhead") for k in restored) or bool((summary.get("prepOwn") or {}).get("n")) or bool(move))
            if not (preview.adds_anything(new) or watch or restored or amended or corrected or wrote) and not _first_pull(db, jid):
                cancelled = _cancelled(db, pid, jid, who, _ips.get(jid), "running",
                                       _with_unread(NOTHING_NEW, held), links_dropped=summary.get("links_dropped", 0))
                if cancelled and cancelled[1]:   # another job uses the upload: kept
                    db.execute("UPDATE jobs SET message=? WHERE id=?", (crypto.enc(_with_unread(ALL_HERE, held)), jid))
                if cancelled and summary.get("prepOwn"):
                    _keep_own(db, jid, summary["prepOwn"])
                if cancelled and getattr(mod, "CHOOSES", None) and held.get("choice"):   # (#1164) chosen all the same
                    _remember_choice(db, pid, mod, held["choice"]["applied"], who["id"] if who else None)
        if cancelled and tried is None:
            raise _Tried
        if not cancelled:
            # (phone mode: one its reader couldn't read stays in the upload, where it isn't exported either)
            if own_rels and not (config.PHONE and own_unread) and not _used_elsewhere(db, upload_id, jid):   # (visit-prep 8) read: out of the upload as it's saved,
                with contextlib.suppress(uploads.UploadError):          # never read again nor in anyone's Export everything
                    uploads.take_out(db, pid, upload_id, own_rels)
            iid = None
            if getattr(mod, "CHOOSES", None):   # (#1164) what was chosen is remembered for the next file of its kind; the file's
                if held.get("choice"):   # names and the counts stay for the history, nothing of a row
                    _remember_choice(db, pid, mod, held["choice"]["applied"], who["id"] if who else None)
                # (finance 6) a long number in a payments file's name kept as its last four, as in its rows (#1956):
                # Import history shows it to viewers
                summary["files"] = sorted(_payments.masked_filename(n) for n in names)
                for k in ("unread", "unread_files"):
                    if summary.get(k):
                        summary[k] = [_payments.masked_filename(n) for n in summary[k]]
                if held.get("choice"):
                    summary["chosen"] = {"read": held["choice"]["read"], "kept": held["choice"]["kept"]}
            # all duplicates: nothing to add, not even an empty import; but watch data and results updated in place
            # (#869), and an export's corrections, need an import to be undone by
            if preview.adds_anything(new) or watch or amended or corrected or wrote:
                keepdocs, n = prof.index_documents(db, pid, new["details"], stored)
                summary["counts"]["documents"] = n
                iid = records.store(db, pid, new, "upload", fmt=name)
                prof.link_documents(db, iid, keepdocs)
                if back is not None:   # (#1097) an export's labs charted under another test, among the records just saved
                    labmap.from_export(db, pid, data)
                    # its corrections and changes to medications, so its Undo takes them back; how many, for its result,
                    # Import history and the Undo's question to say so
                    fixes, med_changes = (0, 0) if config.PHONE else brought.keep(db, pid, iid, was, data)
                    if fixes:
                        summary["takes_back"] = restored["corrections"] = fixes   # (the labs re-filed among them)
                        summary["restored"] = restored
                    if med_changes:
                        summary["takes_back_meds"] = med_changes
                # (#920) a medication stopped, a problem resolved, a claim processed: first, so a record's results
                # updated after it add to what it was (one "before" an event, as update() keeps them)
                if preview.changes(dups):
                    summary["counts"]["changed"] = preview.change(db, pid, iid, data, dups, stored)
                if preview.updates(dups):
                    summary["counts"]["updated"] = preview.update(db, pid, iid, data, dups)
            def keep_watch():   # all of it, as it came: undone with its import
                kept = watch_store.save_import(db, pid, watch, import_id=iid)
                summary["counts"].update(watch_days=fresh["watch_days"], workouts=fresh["workouts"],   # what's new of it (#497)
                                         **{k: fresh[k] for k in ("ecgs", "rhythm", "bp_readings", "temp_readings", "glucose_readings",
                                                                  "cgm_days", "heights") if fresh.get(k)})   # ECGs (#182), #223
                # apart from the counts, which Import history and the activity log show (#223, #534); only if they were
                # kept (#539: not once tracking is turned off)
                if fresh.get("cycle") and kept.get("cycle"):
                    summary["cycle"] = fresh["cycle"]
            if move is not None and iid is not None:   # (also those that say what every profile has)
                move.fill(db, pid)
                summary["about"] = move.said()
            if watch and not config.PHONE:   # last, so a failure before it leaves no file behind
                keep_watch()
            for x in same if iid else ():
                crossmatch.decide(db, pid, who["id"] if who else None,
                                  *crossmatch.keys_for(x["other_key"], x["other"].get("imp"), x["key"], iid), True,
                                  [x["other"], {k: x[k] for k in ("name", "t", "value", "unit")}])
            remembered = labmap.remember(db, pid, name, held.get("labs"), sent, raw, who, import_id=iid)   # undone with it (#500)
            labmap.used(db, labmap.applied(held.get("labs"), sent))   # ...unless another import used them since
            labmap.keep_review(db, pid, name, raw, picks["keep"], who, import_id=iid)   # (needs-a-look 5) the unit question's
            for test, code, unit, choice, to in picks["unit"]:                          # matches and choices, undone with it
                unitchoices.write(db, pid, who, test, code, unit, choice, to, import_id=iid)
            if picks["unit"]:
                records._bump(db, pid)   # (#1909) the records are named or joined by them
            unitchoices.used(db, (held.get("units") or {}).get("ids"))   # ...unless another import used them since
            if picks["n"]:
                summary["unit_choices"] = picks["n"]
            maps = []
            if held.get("csv_map_used"):   # (#1383) a remembered map read this upload: Undo of its creator keeps it
                maps += [m["id"] for m in held["csv_map_used"].values() if isinstance(m, dict) and m.get("id")]
                csvmap.used(db, maps)
            if held.get("csv_columns"):   # (#1383) user-matched columns remembered for this profile, undone with this import
                for info in held["csv_columns"].values():
                    if not (isinstance(info, dict) and info.get("headers") and info.get("columns")):
                        continue
                    mid = info.get("matched_map_id")
                    if isinstance(mid, int) and not isinstance(mid, bool):
                        row = db.execute("SELECT mapping FROM csv_maps WHERE id=? AND profile_id=?", (mid, pid)).fetchone()
                        if row:
                            kept = json.loads(crypto.dec(row[0]))
                            chosen_cols = csvmap.check_columns(info["headers"], info["columns"])
                            if kept["headers"] == info["headers"] and {int(i): f for i, f in kept["columns"].items()} == chosen_cols:
                                csvmap.used(db, [mid])
                                maps.append(mid)
                                continue
                    csvmap.remember(db, pid, who, info["headers"], info["columns"], import_id=iid)
            if config.PHONE:   # the records as they'd be from now on, built once before any of it is kept
                if tried is None:   # (nothing here is asked for these again: a big file's would be held beside all its pages)
                    before = held = raw = data = new = dups = None
                try:
                    if not tried:
                        phone_try.saved(db, pid, person, since)
                except phone_try.Unshown:
                    raise Failed(phone_try.CANT) from None
                if tried is None:
                    raise _Tried
                if watch:
                    keep_watch()
            if marks is not None and iid is not None:   # once the last of them is written
                phone_undo.keep(db, pid, iid, marks, {"labmaps": labmap.applied(held.get("labs"), sent), "csv_maps": maps,
                                                     "unit_choices": (held.get("units") or {}).get("ids") or ()})
            matched = sum(1 for t in labmap.choices(held.get("labs"), sent).values() if t)
            summary["lab_names"] = {"matched": matched, "remembered": remembered}
            activity.log(db, "import", who, pid, {"importer": name, "counts": summary["counts"], "job": jid,
                                                  "skipped": summary["skipped"], "kept": len(keep),
                                                  **({"same": len(same)} if same else {}),
                                                  **({"restored": restored} if restored else {}),
                                                  **({"labs": summary["lab_names"]} if matched or remembered else {}),
                                                  **({"units": picks["n"]} if picks["n"] else {})},
                         ip=_ips.get(jid), actor=None if who else "removed account")
            db.execute("UPDATE jobs SET state='done', stage=NULL, import_id=?, summary=?, finished=? WHERE id=?",
                       (iid, crypto.enc(json.dumps(summary)), dbm.now(), jid))
            if iid is not None and getattr(mod, "CHOOSES", None):   # (#1164) its file goes with the "done", not after it
                _drop_read(db, pid, upload_id, jid, names)
            elif iid is None:   # a first pull that kept nothing (#547): its upload too (#1826)
                _take_upload(db, pid, upload_id, jid)
            elif getattr(mod, "READS_SCAN", False) and read_copy(db, pid, upload_id) and not _used_elsewhere(db, upload_id, jid):
                uploads.take_out(db, pid, upload_id)   # (#1398) the copy read_results made of a stored document goes with the "done"
            from . import sync   # the first pull of a connected source (#91): its import and cursor go to the connection
            sync.first_saved(db, jid, iid)
            if iid is not None:   # (#1670, whats-new 4) new records: a heads-up for everyone who wants it but whoever brought it
                from . import notify
                notify.imported(db, pid, iid)
    if not cancelled:   # (a cancelled one's preview went once that committed, with its upload: _cancelled)
        _remove_preview(pid, jid)


def _remember_choice(db, pid, mod, applied, uid):
    """(#1164) The choice just saved, as what the next file of its kind is read with. In the save's transaction. An
    importer with REMEMBERS keeps only those keys, each over the one remembered before (a QIF file with categories and
    one without each find theirs), an emptied list forgetting it; none left, the kind's entry goes. (finance 7) A
    payments spreadsheet read with Every row is care on remembers nothing and forgets nothing: only a choice by its
    categories or words is kept, to fill in its Change next time."""
    if applied.get(_payments.ALL):
        return
    from . import settings
    had, fmt = _remembered(db, pid), mod.CHOOSES
    keys = getattr(mod, "REMEMBERS", None)
    if keys is not None:
        applied = {k: v for k, v in {**(had.get(fmt) or {}), **applied}.items() if k in keys and v}
    rest = {k: v for k, v in had.items() if k != fmt}
    settings.put(db, "costs.paymentChoices", {**rest, fmt: applied} if applied or keys is None else rest, pid=pid, by=uid)


ONLY_ME_ALL = ("Your own Only me questions and notes in this export couldn't be read, so they weren't put back. "
               "Everything else in it was imported as shown.")
# (phone mode) the same, as its reader may do better another time; ONLY_ME_REST only where something was imported
ONLY_ME_AGAIN = ("Your own Only me questions and notes in this export couldn't be read, so they weren't put back. "
                 "Adding this export again tries once more.")
ONLY_ME_REST = " Everything else in it was imported as shown."
ONLY_ME_SOME = "Some of your own Only me questions and notes in this export couldn't be read, so they weren't put back."
ONLY_ME_ROOM = ("{n:,} of your own Only me questions and notes in this export weren't put back: a profile keeps at most "
                "{most:,} questions and notes for visits.")


def _prep_own(db, pid, upload_id, importer):
    """(visit-prep 8) An uploaded export's own Only me visit prep items, for _save, read before its write lock: (what
    the file holds, parsed; its path in the upload, [] when there's none; whether it couldn't be read). Only the
    prep/only-me.json beside the data.json Sanguity's importer read, in an export found by its README.txt
    (export.exports_in). Read as every uploaded JSON is (fix round 1, I3, #1186): a decrypted copy in a private
    temporary folder, refused before it's parsed when it would take more memory than JSON_MEMORY (common.load_json),
    the copy removed after. Never read into a review (preview). Whose they are is _prep_owner's. In phone mode the phone
    app's reader reads it, and none, or one that was stopped, ends the save (sandbox.NoReader, Stopped)."""
    if importer != "sanguity" or upload_id is None:
        return None, [], False
    from .importers import common
    files = {rel: path for up, rel, path in uploads.stored_files(db, pid) if up == upload_id}
    rel = _only_me_rel(importer, files, lambda x: _head(files[x]))
    if rel is None:
        return None, [], False
    try:
        if config.PHONE:   # by the phone app's reader, like all of a person's file
            with sandbox.named(("upload", upload_id)), uploads.plain_spans([(rel, files[rel])]) as (span,):   # (for a stop)
                return sandbox.run("server.importers:whole_json", span, export.ONLY_ME), [rel], False
        with uploads.plain_folder("sanguity-upload-") as tmp:   # (mode 700, removed whatever happens; a hard stop's by
                                                                # the next start, uploads.sweep_plain: re-review N2)
            plain = os.path.join(tmp, "only-me.json")
            with open(plain, "wb") as f:
                for piece in crypto.iter_file(files[rel]):
                    f.write(piece)
            return common.load_json(plain, export.ONLY_ME), [rel], False
    except (sandbox.NoReader, sandbox.Stopped):   # (ValueErrors too, but nothing to do with the file)
        raise
    except (OSError, ValueError, RecursionError, crypto.KeyError_, sandbox.Crashed):   # (TooLarge, JSONDecodeError,
        return None, [rel], True   # UnicodeDecodeError among them; RecursionError: nested past what json.load reads, re-review N3)


def _own_shown(db, pid, upload_id, importer):
    """(phone mode) _prep_own's for the review, where the one person here sees them before they're put back: [what the file
    holds, whether it couldn't be read], kept with the preview."""
    own, _, unread = _prep_own(db, pid, upload_id, importer)
    try:
        json.dumps(own, allow_nan=False)
    except ValueError:   # (a number no JSON has: the file couldn't be read, not the import)
        own, unread = None, True
    return [own, unread]


def _photos(db, pid, upload_id, names, data):
    """(phone mode) journal_photos.taken of the photos an uploaded export brings, for _save, before its write lock; None in
    its place otherwise."""
    if not config.PHONE:
        return contextlib.nullcontext()
    named = export.photos_named(data)
    here = {rel: p for uid, rel, p in uploads.stored_files(db, pid) if uid == upload_id and rel in names} if named else {}
    return journal_photos.taken({rel: here[rel] for rel in named if rel in here and os.path.isfile(here[rel])})


def _only_me_rel(importer, files, head):
    """(visit-prep 8) The path in an upload (files: its paths) of the prep/only-me.json beside the data.json Sanguity's
    importer reads, in an export found by its README.txt (export.exports_in; head(rel): a file's first bytes), or None."""
    if importer != "sanguity":
        return None
    from .importers import sanguity
    read = sanguity._data_file(files)
    base = posixpath.dirname(read) if read else None
    rel = posixpath.join(base, *export.ONLY_ME.split("/")) if base is not None else None
    return rel if rel in files and base in export.exports_in(files, head) else None


def _plain_head(path):
    try:
        with handed.opened(path) as f:
            return f.read(15)
    except OSError:
        return b""


def _own_told(owner, back, unread):
    """(visit-prep 8) What the account an export's own items went to is told of them (summary["prepOwn"], describe):
    {"n": put back, "for": their id, "left": "all" | "some" (couldn't be read, fix round 1 I2), "room": had no room
    (re-review N1)}, or None when there's nothing to tell. back: export.restore's or visitprep.restore's counts."""
    mine, left, room = (back.get(k, 0) for k in ("prepOwn", "prepOwn_left", "prepOwn_room"))
    if not (mine or left or room or unread):
        return None
    return {"n": mine, "for": owner["id"], **({"left": "all" if unread or not mine else "some"} if unread or left else {}),
            **({"room": room} if room else {})}


def _restore_own(db, pid, upload_id, own, unread):
    """(visit-prep 8, re-review 2) An export holding nothing else: its uploader's own items put back (in the caller's
    transaction), for them alone while they're a member. -> _own_told's"""
    owner = _prep_owner(db, pid, upload_id)
    if not owner:
        return None
    mine, left = visitprep.own_groups(own) if own is not None else ([], 0)
    back = visitprep.restore(db, pid, [], mine, owner, {}) if mine else {}
    return _own_told(owner, {**back, "prepOwn_left": left}, unread)


def _keep_own(db, jid, own):
    """(visit-prep 8, re-review concern 1) A job ended as nothing new for everyone keeps what its uploader is told of their
    own items (summary["prepOwn"], read by describe for them alone) beside the counts _cancelled kept."""
    r = db.execute("SELECT summary FROM jobs WHERE id=?", (jid,)).fetchone()
    kept = json.loads(crypto.dec(r["summary"])) if r and r["summary"] else {}
    db.execute("UPDATE jobs SET summary=? WHERE id=?", (crypto.enc(json.dumps({**kept, "prepOwn": own})), jid))


def _head(path):
    if isinstance(path, handed.Handed):   # never sealed, as a stored file is
        return _plain_head(path)
    try:
        return next(crypto.iter_file(path), b"")[:15]
    except (OSError, ValueError, crypto.KeyError_):
        return b""


def _prep_owner(db, pid, upload_id):
    """(visit-prep 8) The account an uploaded export's own items go to: the upload's (uploads.created_by: the file is
    theirs), only while it's a member of the profile, else None: nobody's (the command line's uploads have none). In phone
    mode the one person's, as the review said (phone_review._owner)."""
    if config.PHONE:
        return phone.person(db)
    r = db.execute("""SELECT u.id, u.username FROM uploads up JOIN users u ON u.id = up.created_by
                      JOIN memberships m ON m.user_id = u.id AND m.profile_id = up.profile_id
                      WHERE up.id=? AND up.profile_id=?""", (upload_id, pid)).fetchone()
    return {"id": r[0], "username": r[1]} if r else None


def _drop_read(db, pid, upload_id, jid, names):
    """(#1164) A payments file's rows are saved (only the chosen): the file read is deleted, and its upload with it once
    no file is left, unless another job uses it. In the save's transaction, so the job is never "done" with the file
    still in its upload (Export everything holds it back only until then); the sealed file goes once that commits. The
    history keeps the names (summary["files"])."""
    if _used_elsewhere(db, upload_id, jid):
        return
    with contextlib.suppress(uploads.UploadError):
        uploads.take_out(db, pid, upload_id, names)


# ---------------------------------------------------------------- preview: confirm or discard

def preview_path(pid, jid):
    """The job's parsed records, sealed (crypto.write_file), while it waits in "preview"."""
    return os.path.join(prof.profile_dir(pid), "previews", str(int(jid)))


def page_path(pid, jid, n):
    """(#1672) Page n's picture of a scanned read, sealed (crypto.write_file) beside its preview while it waits."""
    return preview_path(pid, jid) + f".p{int(n)}"


_PREVIEW_FILE = re.compile(r"(\d+)(?:\.p\d+)?", re.ASCII)   # a preview (its job's id) or one of its page pictures (page_path)


def _remove(path):
    with contextlib.suppress(FileNotFoundError):
        os.remove(path)


def _remove_preview(pid, jid, path=None):
    """A job's preview file and its page pictures (page_path), each path that ends a preview (saved, cancelled,
    failed, read again) removing both; path: the preview's own, where the caller has only that (rewrite_preview)."""
    path = path or preview_path(pid, jid)
    _remove(path)
    folder, name = os.path.split(path)
    try:
        names = os.listdir(folder)
    except FileNotFoundError:
        return
    for f in names:
        if f.startswith(name + ".p") and f[len(name) + 2:].isdigit():
            _remove(os.path.join(folder, f))


SCAN_UNDECIDED = "Each value read from the page needs to be confirmed, changed or left out before it can be saved."


HEADER = registry.HEADER_REF   # (scanned lab results 3) the ref of a scanned read's report header


def _scan_states(scan, ocr=None):
    """A scanned read's scan (importers._scan_ok's shape) with each item's state as its review starts (addendum §4.4):
    a row read by text recognition, or carrying a check, "to check", any other "as read"; every line not read "to
    check". The report's header (preflight C5) is one item too, ref HEADER, with the days its rows were read on
    ("dates", YYYY-MM-DD): "to check" when any page was recognised (ocr: the worker's own say, else any recognised row
    or line not read), else "as read", its "source" saying which. The state is the server's own, whatever the child
    sent."""
    out = {"rows": [{**r, "state": "to check" if r["source"] == "ocr" or r["checks"] else "as read"} for r in scan["rows"]],
           "unread": [{**u, "state": "to check"} for u in scan["unread"]]}
    if isinstance(scan.get("report"), dict):
        if ocr is None:
            ocr = any(r["source"] == "ocr" for r in scan["rows"]) or bool(scan["unread"])
        out["report"] = {**scan["report"], "ref": HEADER, "dates": sorted({str(r["t"])[:10] for r in scan["rows"]}),
                         "source": "ocr" if ocr else "layer", "state": "to check" if ocr else "as read"}
    return out


def _undecided(scan):
    """Whether a scanned read (its summary's scan, or its preview's) waits for a decision. Decided only by the words
    jobs.decide writes (preflight C1: an allow-list, so a word misspelt is never let through): every row "confirmed",
    "left out" or "changed" (with what was typed), or "as read" from a page's own text ("layer") with no check; every
    line not read "added" (with what was typed) or "left out"; the report's header "confirmed" or "changed", or "as
    read" from a page's own text. Anything else, or no scan in its shape to tell, waits (refused rather than let
    through)."""
    if not isinstance(scan, dict) or not isinstance(scan.get("rows"), list) or not isinstance(scan.get("unread"), list) \
            or not isinstance(scan.get("report"), dict):
        return True

    def typed(x):
        return isinstance(x.get("typed"), dict)

    def row(r):
        return isinstance(r, dict) and (r.get("state") in ("confirmed", "left out") or r.get("state") == "changed" and typed(r)
                                        or r.get("state") == "as read" and r.get("source") == "layer" and r.get("checks") == [])

    def line(u):
        return isinstance(u, dict) and (u.get("state") == "left out" or u.get("state") == "added" and typed(u))
    head = scan["report"]
    return not ((head.get("state") == "confirmed" or head.get("state") == "changed" and typed(head)
                 or head.get("state") == "as read" and head.get("source") == "layer")
                and all(row(r) for r in scan["rows"]) and all(line(u) for u in scan["unread"]))


class Refused(Exception):
    """Refused, in words a person reads, with the answer's status. code and field: the error's name (said.CODES) and the
    box of the check's form it's about, where it has them."""

    def __init__(self, message, status=409, code=None, field=None):
        super().__init__(message)
        self.status, self.code, self.field = status, code, field


def confirm(db, pid, jid, uid, keep=None, ip=None, labs=None, same=None, units=None, agreed=None):
    """Save a previewed import, in the background like the parse: duplicates are skipped, except those whose refs
    (preview.keep) are in keep; lab series the preview listed go under the names in labs ({ref: series name or
    None}, labmap.py); the unit question's picks go in units ({ref: {"choice", "target"?}}, unitreview.py);
    the possible matches from other sources whose refs are in same are linked as the same result
    once it's saved (crossmatch.py). Refused unless the job is waiting in "preview", and (400) when a series named
    in labs isn't one its review offered (#927: never any text sent) or a pick in units isn't offered or one that has to be
    made is missing (needs-a-look 5, #1648); a scanned read (READS_SCAN, #1672) while any
    of its rows or lines not read is still "to check" (409, SCAN_UNDECIDED), or its summary holds no scan to tell. agreed (phone_review.add's):
    (the summary, sealed, the person's review was made of; its mark), kept for _save_agreed. Returns whether it's to be
    saved: not where the summary is another by now."""
    keep = [str(r)[:40] for r in keep or []][:20000]
    labs = {str(k)[:20]: labmap.clean_target(v) for k, v in list((labs or {}).items())[:5000]}
    units = {str(k)[:20]: v for k, v in list((units or {}).items())[:5000] if isinstance(v, dict)}
    same = [str(r)[:40] for r in same or [] if str(r).startswith("m:")][:crossmatch.LISTED]
    with preview_lock(jid):   # (#1672) never between a decision's preview and its summary (decide)
        held = db.execute("SELECT importer, summary FROM jobs WHERE id=? AND profile_id=? AND state='preview'", (jid, pid)).fetchone()
        if agreed and held and held["summary"] != agreed[0]:
            return False
        shown = json.loads(crypto.dec(held["summary"])) if held and held["summary"] else None
        if shown:   # (not waiting in preview: refused below)
            if shown.get("columns"):   # (#1383) a spreadsheet waiting for its columns to be matched
                raise Refused("Match this spreadsheet's columns before adding it.", 400)
            if shown.get("choices") and not shown.get("choice"):   # (#1164) a file to choose from, nothing chosen yet: nothing to save
                raise Refused("Nothing has been chosen from this file yet.", 400)
        if held and getattr(registry.get(held["importer"]) if held["importer"] else None, "READS_SCAN", False) \
                and _undecided((shown or {}).get("scan")):   # (#1672) a value read from a picture is saved only once decided
            raise Refused(SCAN_UNDECIDED, 409)
        if labs and held and held["summary"]:
            try:
                labs = labmap.check_sent(shown.get("labs"), shown.get("lab_targets"), labs)
            except labmap.NotOffered as e:
                raise Refused(str(e), 400) from None
        if units and held and held["summary"]:
            try:
                units = unitreview.check_sent(shown.get("units"), units)
            except unitreview.NotOffered as e:
                raise Refused(str(e), 400) from None
        asked = (shown or {}).get("units")
        if unitreview.outdated(asked):   # (planned before an upgrade, on a page open since)
            raise Refused("What this import asks has changed since the page was opened. Reload the page and look again.", 409)
        moved = unitreview.elsewhere((shown or {}).get("labs"), labs)
        if (e := unitreview.unpicked(unitreview.without({"asked": asked or []}, moved)["asked"], units)):
            raise Refused(f"Choose what the results of {e['test']} in {e['unit']} are first.", 400)
        with _asked(db):   # the person's access asked again as it's saved
            n = db.execute("""UPDATE jobs SET state='queued', stage='saving', confirmed_by=?, keep=?, labs=?, same=?, units=? WHERE id=?
                              AND profile_id=? AND state='preview'""",
                           (uid, json.dumps(keep) if keep else None, crypto.enc(json.dumps(labs)) if labs else None,
                            json.dumps(same) if same else None, crypto.enc(json.dumps(units)) if units else None, jid, pid)).rowcount
            if n and agreed:
                db.execute("UPDATE jobs SET summary=? WHERE id=?", (crypto.enc(json.dumps({**shown, "agreed": agreed[1]})), jid))
    if not n:
        _refuse_not_preview(db, pid, jid)
    _ips[jid] = ip
    if _q is not None:
        _q.put(jid)
    return True


def _sources_read(scan, pages, lines=None):
    """(#1672, fix round 1) Whether each row's source is the one the worker read its page with (pages: each page's
    "ocr" | "layer" | None), and each row and line not read is on a page the worker read: a child can't call a
    recognised page's rows its own text, which start "as read". lines (each page's lines, as the worker read them):
    a row read from a page's own text ("layer") must hold its value at its span in its line, and its name in that
    line, or it's a row the page never had."""
    def on(x):
        return 1 <= x["page"] <= len(pages) and pages[x["page"] - 1] is not None
    def kept(r):
        if r["source"] != "layer" or lines is None:
            return True
        ls = lines[r["page"] - 1] if r["page"] - 1 < len(lines) else []
        if not 1 <= r["line"] <= len(ls):
            return False
        text, (a, b) = ls[r["line"] - 1], r["span"]
        return 0 <= a <= b <= len(text) and text[a:b].startswith(r["value"]) and r["name"] in text
    return all(on(r) and r["source"] == pages[r["page"] - 1] and kept(r) for r in scan["rows"]) and all(on(u) for u in scan["unread"])


def _without(warnings, built):
    """The read's warnings without the build's (each once): what stays the same whatever is decided."""
    try:
        rest, gone = [], collections.Counter(built)
        for w in warnings:
            if gone[w]:
                gone[w] -= 1
            else:
                rest.append(w)
    except TypeError:   # one that can't be counted (an object the child sent in the list): each is searched for
        rest = list(warnings)
        for w in built:
            if w in rest:
                rest.remove(w)
    return rest


def _rebuilt(mod, scan, reported=None):
    """(#1672) A scanned read's records built from its scan (mod.rebuild: pure), each lab name in reported read as
    reported (#1337, as the child read it): (data, warnings)."""
    from .importers import common
    with common.as_reported(reported or ()):
        return mod.rebuild(scan)


# ---------------------------------------------------------------- a scanned read's decisions (scanned lab results 3)

NOT_A_SCAN = "Only the values of a scanned read are confirmed, changed or left out."
DECISION_SHAPE = "That isn't a decision this review takes."
NOT_HELD = "A decision named a value or line this review doesn't hold."
DECIDED_ALREADY = "That value or line has been decided already: undo it first."
MARKED_ALONE = "A value marked for a look is confirmed on its own."
HEADER_ALONE = "The report's date, doctor and specimen are confirmed on their own."
DATE_NEEDED = "Enter the date these results were collected."
NOT_RECORDS = "Those values couldn't be put together as lab results."
READ_BEFORE = "This review was read before its values could be decided here: cancel it and read the document again."
FLAGS = ("", "H", "L", "HH", "LL", "A")
_DECIDED = {"confirmed", "changed", "left out", "added"}
_RESULT = ("value", "flag", "unit", "range")


def _shown(text):
    return text if len(text) <= 80 else text[:79] + "…"


def _plain(text, most):
    """Text a person typed: at most `most` characters, and no control character (a line break, a NUL)."""
    return len(text) <= most and not any(ord(c) < 32 or 127 <= ord(c) < 160 for c in text)


def _typed(entry, keys, optional, lay, read_flag=None):
    """A change's or a line's typed fields, as Type them in checks a result (Ruling 3): exactly keys (and any of
    optional), each a string, stripped. Refused (400) naming the first field that isn't one a lab prints."""
    from .importers import common, pdf_layouts
    if not isinstance(entry, dict) or not set(keys) <= set(entry) <= set(keys) | set(optional) \
            or not all(isinstance(v, str) for v in entry.values()):
        raise Refused(DECISION_SHAPE, 400)
    out = {k: v.strip() for k, v in entry.items()}
    if "name" in out and not (1 <= len(out["name"]) and _plain(out["name"], 80)):
        raise Refused("A test name is 1 to 80 characters.", 400, code="scan_field", field="test")
    v = out["value"]
    if len(v) > 200 or not pdf_layouts.is_value(v) \
            or pdf_layouts.is_number(v) and common.value_number(v, getattr(lay, "DECIMAL_COMMA", None)) is None:
        raise Refused(f'The value "{_shown(v)}" isn\'t a result as a lab prints one.', 400, code="scan_field", field="value")
    if out["range"] and (len(out["range"]) > 200 or not pdf_layouts.is_range(out["range"])):
        raise Refused(f'The range "{_shown(out["range"])}" isn\'t a range as a lab prints one.', 400, code="scan_field", field="range")
    if out["unit"] and (len(out["unit"]) > 40 or not pdf_layouts.is_unit(out["unit"])):
        raise Refused(f'The unit "{_shown(out["unit"])}" isn\'t a unit as a lab prints one.', 400, code="scan_field", field="unit")
    if out["flag"] not in FLAGS and (read_flag is None or out["flag"] != read_flag):   # preflight P6: or the flag as read
        raise Refused("The flag must be blank, H, L, HH, LL or A.", 400, code="scan_field", field="flag")
    if "date" in out:
        _day(out["date"])
    return out


def _day(text):
    """A typed collection date, MM/DD/YYYY, no later than tomorrow (the app's clock): YYYY-MM-DD, else Refused (400)."""
    from . import clock
    from .importers import scan_labs
    day = scan_labs.us_date(text)
    if day is None:
        raise Refused(f'The date "{_shown(text)}" isn\'t a date as MM/DD/YYYY.', 400, code="scan_field", field="date")
    if day > (clock.today() + timedelta(days=1)).isoformat():
        raise Refused(f'The date "{_shown(text)}" is after today.', 400, code="scan_field", field="date")
    return day


def _header(entry, head, lay):
    """The report's header as typed: {"provider", "specimen"} and optionally "dates" ({day read: MM/DD/YYYY}).
    Refused (400) naming what isn't one."""
    from .importers import scan_read
    if not isinstance(entry, dict) or not {"provider", "specimen"} <= set(entry) <= {"provider", "specimen", "dates"} \
            or not isinstance(entry["provider"], str) or not isinstance(entry["specimen"], str) \
            or not isinstance(entry.get("dates", {}), dict) \
            or any(k not in (head.get("dates") or []) or not isinstance(v, str) for k, v in entry.get("dates", {}).items()):
        raise Refused(DECISION_SHAPE, 400)
    provider, specimen = entry["provider"].strip(), entry["specimen"].strip()
    if not _plain(provider, 80):
        raise Refused("The ordering provider is at most 80 characters.", 400, code="scan_field", field="provider")
    if len(specimen) > 40 or not scan_read.specimen_ok(lay, specimen):
        raise Refused(f'The specimen number "{_shown(specimen)}" isn\'t one as {lay.LABEL} prints it.', 400, code="scan_field", field="specimen")
    dates = {k: v.strip() for k, v in entry.get("dates", {}).items()}
    for v in dates.values():
        _day(v)
    return {"provider": provider, "specimen": specimen, "dates": dates}


def _decided(scan, body, by):
    """The held scan with body's decisions applied (Ruling 3, preflight S4, C5), or Refused (400, nothing applied).

    body: {"confirm": [ref], "change": {ref: {value, flag, unit, range}}, "leave": [ref], "add": {ref: {name, value,
    flag, unit, range, (date)}}, "undo": [ref]}, each part optional, at most 2 x MAX_SCAN_ITEMS refs in all (preflight
    P5), each ref once and one the scan holds. confirm and change take a row's ref or the header's (HEADER: a change
    is its provider, specimen and dates); leave a row's or a line not read's; add a line not read's; undo any. Each
    moves an item only from "to check" (DECIDED_ALREADY), but undo, which takes an item decided back to "to check",
    what was typed dropped. A confirm of more than one ref holds no row with a check (MARKED_ALONE), nor the header
    (HEADER_ALONE). A line added
    without a date is collected when the rows were, which must be one time, and never one not read with a date
    ("undated"): DATE_NEEDED. by: the username kept beside what was typed (preflight P7)."""
    from .importers import scan_labs
    parts = ("confirm", "change", "leave", "add", "undo")
    if not isinstance(body, dict) or not set(body) <= set(parts) \
            or not all(isinstance(body.get(k, []), list) for k in ("confirm", "leave", "undo")) \
            or not all(isinstance(body.get(k, {}), dict) for k in ("change", "add")) \
            or sum(len(body.get(k) or ()) for k in parts) > 2 * registry.MAX_SCAN_ITEMS:
        raise Refused(DECISION_SHAPE, 400)
    named = [(k, ref) for k in parts for ref in body.get(k) or ()]
    if not named or not all(isinstance(ref, str) for _, ref in named) or len({ref for _, ref in named}) != len(named):
        raise Refused(DECISION_SHAPE, 400)
    rows = {r["ref"]: dict(r) for r in scan["rows"]}
    lines = {u["ref"]: dict(u) for u in scan["unread"]}
    head = dict(scan["report"])
    lay = scan_labs.layout(head.get("layout"))
    takes = {"confirm": ("row", "head"), "change": ("row", "head"), "leave": ("row", "line"), "add": ("line",),
             "undo": ("row", "line", "head")}
    once = len({r["t"] for r in scan["rows"]}) == 1
    for part, ref in named:
        kind, item = ("row", rows[ref]) if ref in rows else ("line", lines[ref]) if ref in lines \
            else ("head", head) if ref == HEADER else (None, None)
        if item is None:
            raise Refused(NOT_HELD, 400)
        if kind not in takes[part]:
            raise Refused(DECISION_SHAPE, 400)
        if part == "undo":
            if item.get("state") not in _DECIDED | {"to check"}:
                raise Refused(DECISION_SHAPE, 400)   # read from a page's own text: nothing was decided to undo
            for k in ("typed", "by"):
                item.pop(k, None)
            item["state"] = "to check"
            continue
        if item.get("state") != "to check":
            raise Refused(DECIDED_ALREADY, 400, code="scan_decided_already")
        if part == "confirm":
            if len(body["confirm"]) > 1 and kind == "row" and item["checks"]:
                raise Refused(MARKED_ALONE, 400)
            if len(body["confirm"]) > 1 and kind == "head":
                raise Refused(HEADER_ALONE, 400)
            item["state"] = "confirmed"
        elif part == "leave":
            item["state"] = "left out"
        elif part == "change":
            typed = _header(body["change"][ref], head, lay) if kind == "head" \
                else _typed(body["change"][ref], _RESULT, (), lay, item["flag"])
            item.update(state="changed", typed=typed, by=by)
        else:
            typed = _typed(body["add"][ref], ("name",) + _RESULT, ("date",), lay)
            if "date" not in typed and (item["why"]["code"] == "undated" or not once):
                raise Refused(DATE_NEEDED, 400, code="scan_field", field="date")
            item.update(state="added", typed=typed, by=by)
    return {**scan, "rows": [rows[r["ref"]] for r in scan["rows"]], "unread": [lines[u["ref"]] for u in scan["unread"]],
            "report": head}


def decide(db, pid, jid, uid, body):
    """(#1672, scanned lab results 3) A scanned read's decisions (_decided) applied to its held scan, under
    preview_lock: the records rebuilt from the scan alone (_rebuilt), checked (importers.check), their lab names
    planned again (what was asked still asked) and the review's report made again (_report); then the preview written,
    and the summary, together: when the summary can't be written the preview is written back as it was. uid: who
    decides, kept by username beside what is typed. Refused 404 for no such job, 409 unless it waits in its review
    and is a scanned read's, 400 for a decision it doesn't take. Returns the job (get)."""
    with preview_lock(jid):
        r = db.execute("SELECT importer, summary FROM jobs WHERE id=? AND profile_id=? AND state='preview'", (jid, pid)).fetchone()
        if not r:
            _refuse_not_preview(db, pid, jid)
        mod = registry.get(r["importer"]) if r["importer"] else None
        if not getattr(mod, "READS_SCAN", False):
            raise Refused(NOT_A_SCAN, 409)
        path = preview_path(pid, jid)
        try:
            held = steady.loads(crypto.read_file(path))
        except FileNotFoundError:
            raise Refused("The preview of this import is gone; start it again.", 409) from None
        if not isinstance(held.get("scan"), dict) or not isinstance(held["scan"].get("report"), dict):
            raise Refused(READ_BEFORE, 409)   # a review read before its values could be decided
        who = _account(db, uid)
        scan = _decided(held["scan"], body, who["username"] if who else None)
        try:
            data, built = _rebuilt(mod, scan, held.get("reported"))
        except ValueError as e:   # (scan_labs.DATE_NEEDED: _decided asks first)
            raise Refused(str(e), 400) from None
        if registry.check({"data": data, "warnings": []}):
            raise Refused(NOT_RECORDS, 400)
        labs, units = _plans(db, pid, mod.NAME, data, keep={e["ref"] for e in (held.get("labs") or {}).get("listed") or []})
        old = json.loads(crypto.dec(r["summary"])) if r["summary"] else {}
        report = {**{k: old[k] for k in ("title", "signs", "choices", "choice") if old.get(k)},
                  **_report(db, pid, mod.NAME, data, held.get("watch"), labs, units, held.get("people")), "scan": scan}
        summary = crypto.enc(json.dumps(report))
        # the warnings made again (fix round 1): the read's own as they were, the build's and a date ahead as they are now
        warnings = crypto.enc(json.dumps(list(held.get("read_warnings") or []) + built + registry.ahead_of_today(data)))
        if not rewrite_preview(db, jid, path, {**held, "data": data, "labs": labs, "units": units, "scan": scan}):
            _refuse_not_preview(db, pid, jid)
        try:
            with _asked(db):
                n = db.execute("UPDATE jobs SET summary=?, warnings=? WHERE id=? AND state='preview'", (summary, warnings, jid)).rowcount
        except BaseException:
            rewrite_preview(db, jid, path, held)   # as it was: the two never disagree
            raise
        if not n:
            rewrite_preview(db, jid, path, held)
            _refuse_not_preview(db, pid, jid)
    return get(db, pid, jid)


def reread(db, pid, jid, money_out, ip=None, choose=None, who=None, columns=None, match_again=False, dates=None):
    """Read a previewed payments spreadsheet again (#1199), each file's money out the sign its review said
    ({file: "negative" or "positive"}, files its review listed): back in the queue, its review again once it's read.
    Refused unless the job is waiting in "preview" and read as one (400 for a file or a sign its review didn't
    offer). With choose, a payments file chosen from (#1164) read again with what's chosen, {"categories": [...],
    "accounts": [...], "deposits": bool, "words": [...]}, checked against what its review offered (400, never the
    text sent); who is the account, for the activity entry once it's read. (finance 7) A choice keeps the signs its
    review was read with where they were chosen, and signs read the other way keep the choice the review was read with.
    With columns (#1383), {file: {index: field}} for a spreadsheet waiting at column matching (the first of those with
    one header row, for them all), checked against its headers via csvmap.check_columns (400 on any missing required field, duplicate, or invalid index/field).
    With match_again (#1383), re-enter column matching with the previously used/chosen columns preselected.
    With dates (#2032), {file: {separator: "month first" or "day first"}} for those its review asked about. Dates chosen
    are kept through every other reread, but for a file whose dates are then read from another column, and signs and a
    choice are kept through this one."""
    r = db.execute("SELECT importer, summary FROM jobs WHERE id=? AND profile_id=? AND state='preview'", (jid, pid)).fetchone()
    if not r:
        _refuse_not_preview(db, pid, jid)
    mod = registry.get(r["importer"]) if r["importer"] else None
    summary = json.loads(crypto.dec(r["summary"])) if r["summary"] else {}
    asked = summary.get("dates") or {}
    chosen = dict(summary.get("dates_chosen") or {})   # {file: {separator: answer}}
    for rel, seps in asked.items():
        if answered := {sep: q["as"] for sep, q in seps.items() if q["chosen"]}:
            chosen[rel] = answered
    then = {**(summary.get("date_columns") or {}), **_date_columns(summary)}   # the columns they were chosen for
    kept = {"dates": chosen, "date_columns": then} if chosen else {}
    if dates:
        if not getattr(mod, "ASKS_DATES", False) or money_out or choose is not None or columns is not None or match_again \
                or any(rel not in asked or not seps or any(sep not in asked[rel] or way not in _DATE_WORDS
                                                           for sep, way in seps.items()) for rel, seps in dates.items()):
            raise Refused("Only a spreadsheet's dates its review asked about can be read the other way.", 400)
    if match_again:
        prev = summary.get("csv_map_used") or summary.get("csv_columns")
        if not prev or money_out or choose is not None or columns is not None:
            raise Refused("Only a spreadsheet read with matched columns can be matched again.", 400)
        with preview_lock(jid):
            with _asked(db):
                n = db.execute("UPDATE jobs SET state='queued', stage=NULL WHERE id=? AND profile_id=? AND state='preview'",
                               (jid, pid)).rowcount
            if not n:
                _refuse_not_preview(db, pid, jid)
            _remove_preview(pid, jid)
        _opts[jid] = {"match_again": True, "prev_columns": prev, **kept}
        _ips[jid] = ip
        if _q is not None:
            _q.put(jid)
        return
    if columns is not None:
        sniffed = summary.get("columns")
        if not isinstance(sniffed, dict) or not sniffed or money_out or choose is not None:
            raise Refused("Only a spreadsheet waiting for column matching can be read with matched columns.", 400)
        if not isinstance(columns, dict) or set(columns.keys()) != set(sniffed.keys()):
            raise Refused("Choose columns for every spreadsheet in this upload.", 400)
        checked = {}
        for rel, cols in columns.items():
            if not isinstance(cols, dict):
                raise Refused(f"{rel}: its columns must be an object.", 400)
            headers = sniffed[rel]["lookup_headers"]
            try:
                good = csvmap.check_columns(headers, cols)
            except ValueError as e:
                why = str(e).rstrip(".")
                raise Refused(f"{rel}: {why}.", 400) from None
            entry = {"headers": headers, "files": sniffed[rel]["files"], "columns": {str(i): f for i, f in good.items()}}
            mid = sniffed[rel].get("matched_map_id")
            if isinstance(mid, int) and not isinstance(mid, bool):
                entry["matched_map_id"] = mid
            checked[rel] = entry
        with preview_lock(jid):
            with _asked(db):
                n = db.execute("UPDATE jobs SET state='queued', stage=NULL WHERE id=? AND profile_id=? AND state='preview'",
                               (jid, pid)).rowcount
            if not n:
                _refuse_not_preview(db, pid, jid)
            _remove_preview(pid, jid)
        now = _date_columns({"csv_columns": checked})   # an answer holds only for the column it was chosen for
        # (a remembered map names its header row's first file alone, so the others go by that one's)
        before = {rel: then.get(rel, then.get(first)) for first, x in checked.items() for rel in x["files"]}
        chosen = {rel: v for rel, v in chosen.items() if before.get(rel) in (None, now.get(rel))}
        _opts[jid] = {"columns": checked, **({"dates": chosen, "date_columns": then} if chosen else {})}
        _ips[jid] = ip
        if _q is not None:
            _q.put(jid)
        return
    if choose is not None:
        if not getattr(mod, "CHOOSES", None) or not summary.get("choices") or money_out:
            raise Refused(_payments.REFUSED, 400)
        try:
            checked = _payments.check(choose, summary["choices"])
        except ValueError:
            raise Refused(_payments.REFUSED, 400) from None
        opts = {"choose": {mod.CHOOSES: checked}, "by": {"id": who["id"], "username": who["username"]} if who else None, **kept}
        # (finance 7) the signs its review was read with, where they were chosen, are kept with the new choice
        signs = {k: v["out"] for k, v in (summary.get("signs") or {}).items()
                 if isinstance(v, dict) and v.get("chosen") and v.get("out") in ("negative", "positive")}
        if signs and getattr(mod, "MONEY_OUT", False):
            opts["money_out"] = signs
        with preview_lock(jid):
            with _asked(db):
                n = db.execute("UPDATE jobs SET state='queued', stage=NULL WHERE id=? AND profile_id=? AND state='preview'",
                               (jid, pid)).rowcount
            if not n:
                _refuse_not_preview(db, pid, jid)
            _remove_preview(pid, jid)
        _opts[jid] = opts
        _ips[jid] = ip
        if _q is not None:
            _q.put(jid)
        return
    shown = summary.get("signs") or {}
    if dates:   # (#2032) the signs chosen are kept with it; the others are read from the file again
        opts = {"dates": {**chosen, **{rel: {**chosen.get(rel, {}), **seps} for rel, seps in dates.items()}},
                "date_columns": then}
        if summary.get("csv_columns"):   # (#1383) read again with the columns it was read with
            opts["columns"] = summary["csv_columns"]
        elif summary.get("csv_map_used"):   # ...or with those remembered, looked up again
            opts["remembered_map"] = summary["csv_map_used"]   # (compared with the profile's now, _read)
        signs = {k: v["out"] for k, v in shown.items() if v.get("chosen")}
        if signs:
            opts["money_out"] = signs
    elif not getattr(mod, "MONEY_OUT", False) or not isinstance(money_out, dict) or not money_out or \
            any(k not in shown or v not in ("negative", "positive") for k, v in money_out.items()):
        raise Refused("Only a payments spreadsheet's files its review listed can be read the other way.", 400)
    else:
        opts = {"money_out": {**{k: v["out"] for k, v in shown.items()}, **money_out}, **kept}
    with preview_lock(jid):
        with _asked(db):
            n = db.execute("UPDATE jobs SET state='queued', stage=NULL WHERE id=? AND profile_id=? AND state='preview'",
                           (jid, pid)).rowcount
        if not n:
            _refuse_not_preview(db, pid, jid)
        _remove_preview(pid, jid)
    _opts[jid] = opts
    if getattr(mod, "CHOOSES", None) and isinstance(summary.get("choice"), dict):   # (finance 7) ...with the choice it was read with
        with contextlib.suppress(ValueError):
            _opts[jid]["choose"] = {mod.CHOOSES: _payments.clean_choice(summary["choice"].get("applied") or {})}
            _opts[jid]["by_hand"] = bool(summary.get("by_hand"))
    _ips[jid] = ip
    if _q is not None:
        _q.put(jid)


def discard(db, pid, jid, who, ip=None):
    """Throw a previewed import away: its preview file, and its upload too unless another job uses it; the files its
    read set aside (#1863) too, unless they were added as documents already."""
    if not _cancel(db, pid, jid, who, ip):
        _refuse_not_preview(db, pid, jid)


READING_ALREADY = "Its results are being read already: the import waits for you under Sources \u2192 Waiting for you."


def read_copy(db, pid, upload_id, doc=None):
    """The id of the stored document an upload is the copy of, else None: a ready upload of one file named <doc>.<ext>
    (read_results' name for it) of a document of the profile, of that ext and as many bytes as the document's file.
    doc: only that document's (an id), or only one of a set of ids. A scan sent on Sources, whatever its name, is never
    one; nor is a file no scan-labs job of the profile names, one another kind of job read, or one a stored document lies
    in (a bill's or a typed-in document's file with the same name and bytes). The cheap conditions (jobs) come first: a
    manifest is opened, and a path looked at, only for an upload a scan-labs job names."""
    if not db.execute("SELECT 1 FROM jobs WHERE upload_id=? AND profile_id=? AND importer='scan-labs' LIMIT 1",
                      (upload_id, pid)).fetchone() \
            or db.execute("SELECT 1 FROM jobs WHERE upload_id=? AND profile_id=? AND IFNULL(importer, '')<>'scan-labs' LIMIT 1",
                          (upload_id, pid)).fetchone():
        return None
    entries = uploads.ready_entries(db, pid, upload_id)
    m = re.fullmatch(r"([A-Za-z0-9_-]{1,64})\.([A-Za-z0-9]{1,5})", entries[0]["p"]) if len(entries) == 1 else None
    if not m or (doc is not None and m.group(1) != doc and m.group(1) not in (doc if isinstance(doc, (set, frozenset)) else ())):
        return None
    row = db.execute("SELECT path, ext FROM documents WHERE id=? AND profile_id=?", (m.group(1), pid)).fetchone()
    path = prof.document_path(db, pid, row["path"]) if row else None
    if not path or (row["ext"] or "").lower() != m.group(2).lower() or not os.path.isfile(path) \
            or crypto.plain_size(path) != entries[0]["n"] or uploads.in_use(db, pid, upload_id):
        return None
    return m.group(1)


def read_copies(db, pid, docs):
    """The ids of the uploads that are read copies (read_copy) of document docs (an id, or a set of ids) of the profile:
    those of reads now over, and those an earlier version left. One pass whatever the number of documents: only the
    uploads a scan-labs job of the profile names are looked at, each opened once. One whose manifest can't be read is
    skipped (logged, ids only)."""
    out = []
    for r in db.execute("""SELECT DISTINCT u.id FROM uploads u JOIN jobs j ON j.upload_id=u.id AND j.profile_id=u.profile_id
                           WHERE u.profile_id=? AND u.state='ready' AND j.importer='scan-labs' ORDER BY u.id""", (pid,)).fetchall():
        try:
            if read_copy(db, pid, r["id"], docs):
                out.append(r["id"])
        except Exception as e:   # weakened: (#1398) a manifest that won't read (damaged, another key) never fails a Delete
            log.error("upload %s: couldn't be checked for a copy of a document (%s)", r["id"], type(e).__name__)
    return out


def reading_jobs(db, pid, docs):
    """{document id: the id of the first job of the profile reading its lab results (queued, running or in its review)}
    for those of docs (a set of ids) with one; each open job's manifest read once, however many documents."""
    out = {}
    for j in db.execute("SELECT id, upload_id FROM jobs WHERE profile_id=? AND importer='scan-labs' "
                        "AND state IN ('queued', 'running', 'preview') ORDER BY id", (pid,)).fetchall():
        try:
            names = uploads.manifest(db, pid, j["upload_id"])
        except uploads.UploadError:
            continue
        for n in names:
            d = n.rsplit(".", 1)[0]
            if d in docs:
                out.setdefault(d, j["id"])
    return out


def reading_job(db, pid, doc):
    """The id of a job of the profile reading this document's lab results (queued, running or in its review), else
    None."""
    return reading_jobs(db, pid, {doc}).get(doc)


def _scan(mod, files):
    """The document read again by text recognition: (scan, kept). scan, for the sandbox child, as strings and small
    numbers only: per page {"source", "lines", "marks" (_marks), "none"}. kept, what stays in the worker (#1672):
    {"boxes": {(page, line): box}, "words": {(page, line): [{"at", "box"}]}, "texts": {(page, line): text},
    "cw": {page: median character width}, "pictures": {page: (mime, bytes)}, "pages": [{"n", "size"}]}, page and line
    1-based as scan_read counts them. Failed, in words, when it can't be read."""
    from . import ocr
    if len(files) != 1:
        raise Failed(mod.not_read("unreadable"))
    (rel, path), = files.items()
    got = ocr.layout(path, rel.rsplit(".", 1)[-1].lower(), ocr.in_use())
    if got["state"] != "read":
        raise Failed(mod.not_read(got.get("why")))
    pages = [{"source": p["source"], "lines": [l["text"] for l in p["lines"]], "marks": _marks(p), "none": p["none"]}
             for p in got["pages"]]
    kept = {"boxes": {}, "words": {}, "texts": {}, "cw": {}, "pictures": {}, "pages": []}
    for n, p in enumerate(got["pages"], 1):
        kept["pages"].append({"n": n, "size": p["size"]})
        if p["picture"]:
            kept["pictures"][n] = p["picture"]
        widths = []
        for i, l in enumerate(p["lines"], 1):
            kept["texts"][(n, i)] = l["text"]
            if l.get("box"):
                kept["boxes"][(n, i)] = l["box"]
            if isinstance(l.get("words"), list):
                kept["words"][(n, i)] = [{"at": w["at"], "box": w["box"]} for w in l["words"]]
                widths += [w["box"][2] / (w["at"][1] - w["at"][0]) for w in l["words"] if w["at"][1] > w["at"][0]]
        if widths:
            kept["cw"][n] = statistics.median(widths)
    return {"pages": pages, "count": got["count"], "capped": got["capped"], "minutes": ocr.MAX_SECONDS // 60}, kept


def _placed(scan, kept):
    """(#1672) A scanned read's scan with each row's place on its page, "box" (its line's) and "vbox" (_value_box),
    each line not read its line's "box" (None where its page has none: a text PDF's), and "pages": [{"n", "picture":
    bool, "size"}]. The rows' page, line and span are the child's, checked as ints (importers._scan_ok): only looked
    up, so one that names no line has no box."""
    box = lambda x: kept["boxes"].get((x["page"], x["line"]))   # noqa: E731
    return {**scan, "rows": [{**r, "box": box(r), "vbox": _value_box(r, kept)} for r in scan["rows"]],
            "unread": [{**u, "box": box(u)} for u in scan["unread"]],
            "pages": [{"n": p["n"], "picture": p["n"] in kept["pictures"], "size": p["size"]} for p in kept["pages"]]}


def _value_box(row, kept):
    """(#1672; addendum §5) The box of a row's value on its page: the union of the boxes of the words that overlap its
    span, and of the flag's when it is read right after the value on the same line, padded by one median character
    width on each side, never past the page's right edge; None when no word is known there, or none is on the page."""
    key = (row["page"], row["line"])
    words, text = kept["words"].get(key), kept["texts"].get(key, "")
    start, end = row["span"]
    flag = row["flag"]
    at = end + len(text[end:]) - len(text[end:].lstrip())
    if flag and text.startswith(flag, at) and (at + len(flag) == len(text) or text[at + len(flag)].isspace()):
        end = at + len(flag)   # the flag right after the value (glued, or after a gap): part of what's compared
    boxes = [w["box"] for w in words or [] if w["at"][0] < end and w["at"][1] > start]
    if not boxes:
        return None
    pad = round(kept["cw"].get(row["page"], 0))
    x0 = max(0, min(b[0] for b in boxes) - pad)
    x1 = max(b[0] + b[2] for b in boxes) + pad
    pages = kept.get("pages") or []
    size = pages[row["page"] - 1].get("size") if 0 < row["page"] <= len(pages) else None
    if size and size[0]:
        x0, x1 = min(x0, size[0]), min(x1, size[0])   # never past the page's right edge
    if x1 <= x0:
        return None   # nothing of it on the page
    y0, y1 = min(b[1] for b in boxes), max(b[1] + b[3] for b in boxes)
    return [x0, y0, x1 - x0, y1 - y0]


def _marks(page):
    """A recognised page's words, for scan_read's marks: per line [[start, end, confidence], ...] (None for a line
    without its words); None for a page not read by text recognition. Only numbers: the boxes stay in the worker."""
    if page.get("source") != "ocr":
        return None
    return [[[w["at"][0], w["at"][1], w["conf"]] for w in l["words"]] if isinstance(l.get("words"), list) else None
            for l in page["lines"]]


def read_results(db, pid, doc, uid, ip=None):
    """Start reading a stored document for lab results: its copy made into an upload, a job for scan-labs submitted;
    the job's id. Refused (Refused) when there's no such document, it isn't a PDF or picture, text recognition is off
    for a picture, it's too big, or one read of it is under way already."""
    from . import ocr
    row = db.execute("SELECT path, ext FROM documents WHERE id=? AND profile_id=?", (str(doc)[:64], pid)).fetchone() \
        if re.fullmatch(r"[A-Za-z0-9_-]{1,64}", str(doc)) else None
    path = prof.document_path(db, pid, row["path"]) if row else None
    if not row or not path or not os.path.isfile(path):
        raise Refused("Document not found.", 404)
    ext = (row["ext"] or "").lower()
    if ext not in ocr.TYPES:
        raise Refused("Lab results are read from a PDF or a picture (PNG, JPEG, TIFF, GIF, WebP or BMP).", 400)
    if ext != "pdf" and not ocr.available():
        raise Refused("This server has no text recognition, so it can't read a scanned picture.", 409)
    if (crypto.plain_size(path) or 0) > ocr.MAX_BYTES:   # the file's own size, as ocr.layout counts it
        raise Refused(f"It is larger than {ocr.MAX_BYTES // config.MB} MB, which is more than is read.", 400)
    if reading_job(db, pid, doc):
        raise Refused(READING_ALREADY, 409)
    up = uploads.create(db, pid, uid)
    try:
        uploads.add_file(db, pid, up, f"{doc}.{ext}", crypto.iter_file(path))   # a piece at a time, never the whole file in memory
        uploads.finish(db, pid, up, unzip=False)
        with dbm.transaction(db):   # checked again where the job is made: two presses at once make one job
            if not db.execute("SELECT 1 FROM documents WHERE id=? AND profile_id=?", (str(doc)[:64], pid)).fetchone():
                raise Refused("Document not found.", 404)   # deleted since it was read
            if reading_job(db, pid, doc):
                raise Refused(READING_ALREADY, 409)
            return submit(db, pid, up, uid, "scan-labs", ip)
    except uploads.UploadError as e:
        uploads.discard(db, pid, up)
        raise Refused(str(e), e.status) from None
    except FileNotFoundError:   # (#1398) the document was deleted while its file was copied
        uploads.discard(db, pid, up)
        raise Refused("Document not found.", 404) from None
    except BaseException:
        uploads.discard(db, pid, up)
        raise


def _cancel(db, pid, jid, who, ip=None, state="preview", message=None, actor=None, waited=None):
    """discard's work, for a job in that state; who may be None (an account since removed). Also for one left with
    nothing (#539: once cycle tracking is turned off, by cycle_tracking.drop_imported; #542: holding nothing once
    read, by _import, as "running", saying why in message). Returns whether it was."""
    with dbm.transaction(db):
        r = _cancelled(db, pid, jid, who, ip, state, message, actor, waited)
    return bool(r)


def _cancelled(db, pid, jid, who, ip, state, message=None, actor=None, waited=None, links_dropped=0):
    """_cancel's rows, in the caller's transaction (dbm.transaction): (the job's upload, whether another job uses it), or
    None. Its upload, unless another job uses it, is taken out with them (#1826: never "discarded" while it's still
    there, out of what Export everything holds back); its preview and the upload's files go once that commits. (#1863)
    A review's aside upload is taken out with it too, unless it was added already (an Add discards it: take_out then
    leaves it be). links_dropped (#1899): the export's document links left out, kept with the counts and said."""
    r = db.execute("SELECT * FROM jobs WHERE id=? AND profile_id=?", (jid, pid)).fetchone()
    if not r or r["state"] != state:
        return None
    db.execute("UPDATE jobs SET state='discarded', stage=NULL, finished=?, confirmed_by=?, message=?, summary=? WHERE id=?",
               (dbm.now(), who["id"] if who else None, crypto.enc(message) if message else None,
                counts_only(r["summary"], links_dropped, named=False), jid))
    activity.log(db, "discard", who, pid, {"importer": r["importer"], "job": jid, "upload": r["upload_id"],
                                           **({"waited": waited} if waited else {})}, ip,
                 actor=actor or (None if who else "removed account"))
    others = _used_elsewhere(db, r["upload_id"], jid)
    _take_upload(db, pid, r["upload_id"], jid)   # (which asks the same)
    if state == "preview" and r["aside"]:   # (#1863) the files it set aside, offered only while it waited
        _take_upload(db, pid, r["aside"], jid)
    dbm.after_commit(db, lambda: _after_anyway(lambda: _remove_preview(pid, jid)))   # never the upload's after it
    return r["upload_id"], others


WAIT_DAYS = 7
WAITED = "Discarded after 7 days waiting to be saved; its file was deleted, and nothing from it was saved."


def sweep_waiting(db, now=None):
    """(#1164) A payments file's import left waiting in review for WAIT_DAYS: discarded with its job, its file deleted
    (the rest of the uploads wait as they did). A job whose confirm was saving when the app stopped (recover put it back
    in preview, confirmed_by set) isn't discarded. Returns how many."""
    cutoff = (now or dbm.now()) - WAIT_DAYS * 86400
    n = 0
    for r in db.execute("SELECT id, profile_id, importer FROM jobs WHERE state='preview' AND created < ? AND confirmed_by IS NULL", (cutoff,)).fetchall():
        mod = registry.get(r["importer"]) if r["importer"] else None
        try:   # (#1826) one that can't be discarded never stops the others
            if getattr(mod, "CHOOSES", None) and _cancel(db, r["profile_id"], r["id"], None, message=WAITED,
                                                         actor=activity.TIME_LIMIT, waited=WAIT_DAYS):
                n += 1
        except Exception:   # weakened: one job that can't be discarded is logged and the sweep goes on to the next
            log.exception("import job %s: not discarded after %s days waiting; tried again at the next sweep", r["id"], WAIT_DAYS)
    return n


def held_back(db, pid):
    """(#1164) The uploads Export everything leaves out: a job still reading one, and a payments file waiting for its
    choice (its rows aren't chosen yet, so the whole file would go out). On a phone also one whose files wait to be kept as
    documents: they're as they came, with where a photo was taken."""
    out = set()
    for r in db.execute("SELECT upload_id, importer, state, summary FROM jobs WHERE profile_id=? AND state IN ('queued','running','preview')", (pid,)):
        mod = registry.get(r["importer"]) if r["importer"] else None
        if r["state"] != "preview" or getattr(mod, "CHOOSES", None) or config.PHONE and _waits_to_be_kept(r["summary"]):
            out.add(r["upload_id"])
    return out


def _waits_to_be_kept(summary):
    """(phone mode) Whether a waiting job's sealed summary is _offer_keep's; so too one that can't be read: nothing tells what its files are."""
    return _waits_for(summary, "keep")


def _waits_for(summary, what):
    try:
        return bool(json.loads(crypto.dec(summary)).get(what)) if summary else False
    except (crypto.KeyError_, ValueError):
        return True


def not_read(db, pid):
    """(phone mode) {(upload, sealed file's name)} of the pictures, PDFs and papers that every import of their upload, waiting or saved, looked into and was sure it didn't
    read or link (_left_of): they were neither added nor kept, so Export everything leaves them out. Nothing else is: not data, and not
    a file of an import that says nothing of it, as those made before this was noted."""
    of = {}
    for r in db.execute("SELECT upload_id, summary FROM jobs WHERE profile_id=? AND state IN ('preview','done')", (pid,)) if config.PHONE else ():
        its = set()
        with contextlib.suppress(crypto.KeyError_, ValueError):   # (what can't be read says nothing against a file)
            its = set((json.loads(crypto.dec(r["summary"])) if r["summary"] else {}).get("left_out") or [])
        of[r["upload_id"]] = of[r["upload_id"]] & its if r["upload_id"] in of else its
    return {(i, f) for i, its in of.items() for f in its}


def placed(db, pid):
    """(phone mode) ({the ready uploads whose files may be in an export of the profile}, {those that can't be placed}, {those no job has}). In it goes what is
    of an import of the profile's own that stands, or that waits at its review, or of a document of its; not what was dismissed, undone or never
    read, nor the photos and PDFs that were kept as documents, as they came. Such files are gone from a sound phone, but one whose
    database lost something deletes none (phone.may_clear). There a row can be gone too, another's by now or as it was before, so what says
    whose a file is has to agree: the upload, its job, and the import or something it brought. Where that doesn't, nobody is given it. On a sound
    phone it's the person's own whatever else is so of it. One that no job has is only being added there."""
    sound = phone.may_clear()
    def of(sql, *a):
        return {r[0] for r in db.execute(sql, a)}
    undone = of("SELECT import_id FROM import_undos WHERE profile_id=?", pid)
    stands = of("SELECT id FROM imports WHERE profile_id=?", pid)
    # (an import whose own row was lost: an undo takes all of these along)
    others = of("SELECT id FROM imports WHERE profile_id!=?", pid)
    stands |= set().union(*(of(f"SELECT DISTINCT import_id FROM {t} WHERE profile_id=?", pid) for t in ("events", "series", "results", "documents"))) - others
    stands -= undone | {None}
    jobs_ = {}
    for r in db.execute("SELECT * FROM jobs"):
        jobs_.setdefault(r["upload_id"], []).append(r)
    docs = []
    for r in db.execute("SELECT path, import_id FROM documents WHERE profile_id=?", (pid,)):
        with contextlib.suppress(crypto.KeyError_, ValueError):
            if r["import_id"] is None or r["import_id"] in stands:
                docs.append(os.path.realpath(crypto.dec(r["path"])))
    goes, unsure, none = set(), set(), set()
    for u in db.execute("SELECT id, put_back FROM uploads WHERE profile_id=? AND state='ready'", (pid,)).fetchall():
        root = os.path.realpath(uploads.folder(pid, u["id"])) + os.sep
        found = {_places(r, pid, stands, sound) for r in jobs_.get(u["id"], ())}
        if True in found or u["put_back"] or any(p.startswith(root) for p in docs):
            goes.add(u["id"])
        elif not found:
            none.add(u["id"])
        elif None in found:
            unsure.add(u["id"])
    return goes, unsure, none


def _places(r, pid, stands, sound):
    """(placed) Whether job r's upload may be in an export of the profile; None where that can't be told."""
    if r["profile_id"] != pid:
        return None
    if r["state"] == "preview":
        # (the first: held_back's. One that waits for its columns to be matched has no preview file yet)
        return True if sound or _waits_to_be_kept(r["summary"]) or _waits_for(r["summary"], "columns") or os.path.isfile(preview_path(pid, r["id"])) else None
    # (a done one's: a payments file goes as its rows are chosen, and a scan's copy is a document's own)
    if r["state"] != "done" or r["import_id"] is None or r["importer"] in registry.chooses() or r["importer"] and getattr(registry.get(r["importer"]), "READS_SCAN", False):
        return False
    try:
        if "kept" in (json.loads(crypto.dec(r["summary"])) if r["summary"] else {}):   # phone_keep's
            return False
    except (crypto.KeyError_, ValueError, TypeError):
        return None
    return True if sound or r["import_id"] in stands else None


FIRST_PULL_CANCELLED = "Its source was disconnected before this first pull was saved, so nothing from it was kept."


def cancel_first_pull(db, pid, jid, who, ip=None):
    """Disconnect's (connections.disconnect, in its transaction, #592): a connection's first pull cancelled wherever it
    is, queued, being read, waiting in review or being saved; the worker leaves a job cancelled meanwhile as it is (run,
    _import), and a save finds the connection disconnected (sync.first_saved). Returns (job id, _cancelled's), or None
    (saved, failed or cancelled already); its preview and upload's files go once that transaction commits."""
    r = db.execute("SELECT state FROM jobs WHERE id=? AND profile_id=?", (jid, pid)).fetchone()
    if not r or r["state"] not in ("queued", "running", "preview"):
        return None
    got = _cancelled(db, pid, jid, who, ip, r["state"], FIRST_PULL_CANCELLED)
    return (jid, got) if got else None


def counts_only(sealed, links_dropped=0, named=True):
    """A job's sealed summary once it's over without an import (cancelled, or failed): how many records it held, and
    nothing else (#591). What the review showed (sample records, lab names, possible matches, the dates it covered)
    was for whoever chose whether to save it, and goes with the choice. None when there's nothing to keep, or it
    can't be read. links_dropped (#1899): an export's document links left out, the one other thing kept, so the card
    that says nothing was new still says them. named: with the title submit was given, a file's name (not of one that was
    turned down: nobody needs to tell it from others any more)."""
    if not sealed:
        return None
    try:
        was = json.loads(crypto.dec(sealed))
    except Exception:   # unreadable: kept as nothing, never as it was
        return None
    named = {"title": was["title"]} if named and isinstance(was, dict) and isinstance(was.get("title"), str) else {}   # (submit's)
    counts = was.get("counts") if isinstance(was, dict) else None
    if not isinstance(counts, dict):
        return (sealed if was == named else crypto.enc(json.dumps(named))) if named else None
    links_dropped = links_dropped or (was.get("links_dropped") if isinstance(was.get("links_dropped"), int) else 0)   # (kept at start-up too)
    keep = {"counts": counts, **named, **({"links_dropped": links_dropped} if links_dropped else {})}
    return sealed if was == keep else crypto.enc(json.dumps(keep))   # already only that: as it is


def _summary_of(db, jid):
    r = db.execute("SELECT summary FROM jobs WHERE id=?", (jid,)).fetchone()
    return r["summary"] if r else None


def _used_elsewhere(db, upload_id, jid):
    """Whether a job other than jid uses the upload: one queued, being read or waiting in review, or one saved as an
    import (#547: not one that failed, was cancelled or kept nothing). A payments file chosen from (#1164) isn't used by
    its saved import: the rows are saved and the file is deleted, so a saved one doesn't keep it, but one an earlier
    version saved and kept the file of does (uploads.kept_from_before). On a phone where nothing may be deleted by what
    the database says (phone.may_clear) every upload is taken to be used, as another job could be missing from it: a later
    start that may removes what's nobody's."""
    return not phone.may_clear() or _known_elsewhere(db, upload_id, jid)


def _known_elsewhere(db, upload_id, jid):
    """_used_elsewhere, by what the database says alone."""
    marks = ",".join("?" * len(registry.chooses()))
    return db.execute(f"""SELECT 1 FROM jobs WHERE upload_id=? AND id != ? AND (state IN ('queued', 'running', 'preview')
                         OR state='done' AND import_id IS NOT NULL AND IFNULL(importer, '') NOT IN ({marks or "''"})) LIMIT 1""",
                      (upload_id, jid, *registry.chooses())).fetchone() is not None or uploads.kept_from_before(db, upload_id)


def _put_by(db, pid, upload_id, jid):
    """(phone mode) Where nothing may be deleted, the upload of a job that ended without an import counts as discarded all the same, unless
    another job uses it: its files, and the list of them, stay on the phone, for a start that may remove them (uploads.cleanup)."""
    if not phone.may_clear() and not _known_elsewhere(db, upload_id, jid):
        db.execute("UPDATE uploads SET state='discarded' WHERE id=? AND profile_id=? AND state='ready'", (upload_id, pid))


def _drop_upload(db, pid, upload_id, jid):
    """A job a stop interrupted (recover, at start-up, #547): its upload is removed unless another job uses it. One still
    receiving is left to uploads.cleanup."""
    r = db.execute("SELECT state FROM uploads WHERE id=? AND profile_id=?", (upload_id, pid)).fetchone()
    if r and r["state"] == "ready" and not _used_elsewhere(db, upload_id, jid) and prof.tables_sound(db, "jobs"):
        with contextlib.suppress(uploads.UploadError):
            uploads.discard(db, pid, upload_id)


def _take_upload(db, pid, upload_id, jid):
    """(#1826) A job ended without an import (cancelled, failed, or a first pull that kept nothing, #547): its upload
    taken out in the transaction that ends it (uploads.take_out), unless another job uses it; its files removed once
    that commits. One still receiving is left to uploads.cleanup. One that can't be taken out (its manifest unreadable,
    a database error) never stops the job ending: what it changed is undone (a savepoint), and it's discarded once the
    job's end has committed, as before #1826."""
    if _used_elsewhere(db, upload_id, jid):
        return _put_by(db, pid, upload_id, jid)
    db.execute("SAVEPOINT take_upload")
    try:
        uploads.take_out(db, pid, upload_id)
    except uploads.UploadError:   # no such upload
        db.execute("ROLLBACK TO take_upload")
    except Exception:   # weakened: undone to the savepoint and discarded after the commit, so the job still ends
        if not db.in_transaction:   # (a full disk: SQLite has rolled all of it back, the job's end too, and its error stays)
            raise
        db.execute("ROLLBACK TO take_upload")
        log.exception("import job %s: its upload %s couldn't be taken out with it; discarded after", jid, upload_id)
        dbm.after_commit(db, lambda: _after_anyway(lambda: _drop_upload(db, pid, upload_id, jid)))
    finally:
        if db.in_transaction:
            db.execute("RELEASE take_upload")


def _sets_aside(db, j, options):
    """(#1863) Whether the job's read may set files aside: never for a scanned read (READS_SCAN), a connection's first
    pull, a reread (options), or an upload another job uses (#547: nothing is taken out of what another review reads).
    Nor in phone mode, whose app offers none: what failed leaves nothing, and what wasn't read goes with the import."""
    if config.PHONE:
        return False
    mod = registry.get(j["importer"]) if j["importer"] else None
    return not (getattr(mod, "READS_SCAN", False) or options or _first_pull(db, j["id"])
                or _used_elsewhere(db, j["upload_id"], j["id"]))


def _copy_aside(db, j, names, into=None):
    """(#1863) The named files of the job's ready upload copied, in order and sealed as any upload's (crypto.iter_file
    into uploads.add_file), into the receiving upload into, or a new one. Stops at the first that fails, logging ids
    only, and never raises. Returns (that upload, the names copied); a new upload left holding nothing is discarded,
    (None, [])."""
    if not names:
        return into, []
    pid, up, made, copied = j["profile_id"], into, None, []
    try:
        entries = {e["p"]: e for e in uploads.ready_entries(db, pid, j["upload_id"])}
        where = uploads.folder(pid, j["upload_id"])
        if up is None:
            up = made = uploads.create(db, pid, j["created_by"])
        for name in names:
            uploads.add_file(db, pid, up, name, crypto.iter_file(os.path.join(where, entries[name]["f"])))
            copied.append(name)
    except Exception as e:   # weakened: the job ends as it would have; what was copied is kept, the rest not set aside
        log.error("import job %s: a file couldn't be set aside (upload %s, %s)", j["id"], up, type(e).__name__)   # never its message: it may name a file
    if made is not None and not copied:
        _drop_made(db, pid, made)
        return None, []
    return up, copied


def _drop_made(db, pid, made):
    """(#1863) An aside upload no job recorded, discarded once what db is changing commits (at once outside a
    transaction): the only place one is."""
    if made is not None:
        dbm.after_commit(db, lambda: _after_anyway(lambda: uploads.discard(db, pid, made)))


def _set_aside(db, pid, jid, upload_id, made, names, take=False):
    """(#1863) In the caller's transaction: the upload made (_copy_aside) made ready and recorded as the job's aside;
    take: names taken out of the job's upload with it (uploads.take_out), unless another job uses that upload (then
    nothing is set aside). A take-out that fails is undone (a savepoint), the aside kept: the files are then in both
    uploads. Returns whether it was recorded."""
    assert db.in_transaction, "jobs._set_aside must run inside a transaction"
    if made is None:
        return False
    if take and _used_elsewhere(db, upload_id, jid):
        _drop_made(db, pid, made)
        return False
    uploads.ready_in(db, pid, made)
    db.execute("UPDATE jobs SET aside=? WHERE id=?", (made, jid))
    if take:
        db.execute("SAVEPOINT aside_take")
        try:
            uploads.take_out(db, pid, upload_id, names)
        except Exception as e:   # weakened: undone to the savepoint; the aside stays recorded, its files in both uploads
            if not db.in_transaction:   # (a full disk: SQLite has rolled all of it back, and its error stays)
                raise
            db.execute("ROLLBACK TO aside_take")
            log.error("import job %s: the files set aside in upload %s couldn't be taken out of upload %s (%s)",
                      jid, made, upload_id, type(e).__name__)
        finally:
            if db.in_transaction:
                db.execute("RELEASE aside_take")
    return True


def _refuse_not_preview(db, pid, jid):
    r = db.execute("SELECT state FROM jobs WHERE id=? AND profile_id=?", (jid, pid)).fetchone()
    if not r:
        raise Refused("No such import.", 404)
    if _held.get(jid) == KEPT_SAID and r["state"] in ("queued", "running"):
        raise Refused(KEPT_SAID)
    raise Refused({"queued": "This import is being saved already.", "running": "This import is still being read.",
                   "done": "This import has been saved already.", "discarded": "This import was cancelled.",
                   "failed": "This import failed; start it again."}.get(
                       "failed" if jid in _held and r["state"] in ("queued", "running") else r["state"], "This import can't be changed now."))


def _remembered(db, pid):
    """(#1164) What the profile last chose for each kind of payments file, {format key: choice}; {} for none. A kind
    whose importer names what it remembers (REMEMBERS) holds only those, however the setting was written: a QIF file's
    dates are never read, nor a file of it ticked as all care, by a remembered answer (finance 5)."""
    from . import settings
    had = (settings.stored(db, "profile", pid).get("costs.paymentChoices") or {}) if pid else {}
    keys = {m.CHOOSES: m.REMEMBERS for m in registry.importers() if getattr(m, "CHOOSES", None) and getattr(m, "REMEMBERS", None) is not None}
    return {k: {x: y for x, y in v.items() if x in keys[k]} if k in keys and isinstance(v, dict) else v for k, v in had.items()}


def _payee_words(db, pid):
    """(#1164) The words the profile's own claims' providers go by, the 30 commonest, ties by word: what a payments
    file's payee words are suggested from, besides the care words."""
    from . import oop
    body = records.served(db, pid) if pid else None
    try:
        costs = (json.loads(body).get("costs") or []) if body else []
    except ValueError:
        return []
    n = collections.Counter(w for c in costs if isinstance(c, dict) for w in oop.words(c.get("prov"), oop._WORDS_IGNORED))
    return [w for w, _ in sorted(n.items(), key=lambda x: (-x[1], x[0]))[:30]]


def _may_choose(name):
    """(#1164) Whether the importer named, or any when none is (it's picked in the child), reads a file that's chosen
    from: only then is the profile's claims' words worked out."""
    return bool(getattr(registry.get(name), "CHOOSES", None)) if name else any(getattr(m, "CHOOSES", None) for m in registry.importers())


# (phone mode) what an OFX file that starts with a tag has first, after an XML declaration and comments
_OFX_FIRST = re.compile(r"(?:\s|<\?xml[^>]*>|<!--(?:(?!-->).)*-->)*<(?:\?OFX|OFX>)", re.S)


def _bank_file(rel, head):
    """(phone mode) Whether a file's first bytes are a bank file's, whatever its name: OFX or QIF as their importers tell
    one (_ofx.kind, payments_qif._header), and not another kind of file that only mentions it."""
    from .importers import _ofx, payments_qif
    text = head.decode("utf-16" if head.startswith((b"\xff\xfe", b"\xfe\xff")) else "utf-8-sig", "replace").lstrip()
    if payments_qif._header(text.splitlines()[0] if text else ""):
        return True
    return _ofx.kind(rel, head) is not None and not text.startswith(("{", "[")) \
        and (not text.startswith("<") or _OFX_FIRST.match(text) is not None)


def _brings_payments(files):
    """(phone mode) Whether an upload may hold a payments file, for what's known of payments to go to the phone app's
    reader with it: one of its files has a payments file's ending (_payments.ENDINGS), or is a bank's by its first 1,024
    bytes. Never a PDF, a picture or a zip by those bytes, nor a file of an export of Sanguity's."""
    ours = [posixpath.join(base, "") for base in export.exports_in(files, lambda rel: _plain_head(files[rel]))]
    for rel, path in files.items():
        if any(rel.startswith(base) for base in ours):
            continue
        try:
            with handed.opened(path) as f:
                head = f.read(1024)
        except OSError:
            continue
        if doc_add.kind_of(head) or head.startswith((b"PK\x03\x04", b"PK\x05\x06", b"PK\x07\x08")):
            continue
        if rel.lower().endswith(_payments.ENDINGS) or _bank_file(rel, head):
            return True
    return False


def _account_key(db, pid):
    """(#1164) The key a payments file's accounts are looked up by (payments_ofx.lookup): the profile's own, derived
    from the pepper as records._key_secret's is, so an account has one lookup in every upload of the profile and
    another in any other profile; never stored. None without a profile."""
    from . import atrest, security as sec
    if not pid:
        return None
    if sec._pepper is None:
        atrest.load_pepper(db)
    return hashlib.sha256(b"sanguity payment accounts\x00" + sec._pepper + b"\x00" + str(pid).encode()).hexdigest()


def _sniff_text_ok(s, limit):
    """(#1383, #1186) Text from the untrusted child: bounded str, no lone surrogates, controls, line separators or direction controls."""
    from .importers import csv_labs
    return (isinstance(s, str) and len(s) <= limit
            and not any(0xD800 <= ord(c) <= 0xDFFF or c in csv_labs._DIRECTION
                        or unicodedata.category(c) in ("Cc", "Zl", "Zp") for c in s))


def _check_sniffed(raw, files):
    """(#1383) Validate the child's sniffed column-matching data against the upload's files and csv_labs bounds."""
    from .importers import csv_labs
    if not isinstance(raw, dict) or not raw:
        return None
    out, seen = {}, set()
    for rel, info in raw.items():
        if (rel not in files or not isinstance(rel, str) or not csv_labs._kept(rel)
                or not rel.lower().endswith(csv_labs.EXTENSIONS) or not isinstance(info, dict)):
            return None
        headers, sample, guess = info.get("headers"), info.get("sample"), info.get("guess")
        if (not isinstance(headers, list) or not (csv_labs.SNIFF_MIN_COLS <= len(headers) <= csv_labs.SNIFF_MAX_COLS)
                or any(not _sniff_text_ok(h, csv_labs.SNIFF_HEADER_CHARS) for h in headers)):
            return None
        lookup_headers, rows = info.get("lookup_headers"), info.get("files")
        if (not isinstance(lookup_headers, list) or len(lookup_headers) != len(headers)
                or any(not _sniff_text_ok(h, csv_labs.MAX_HEADER) for h in lookup_headers)):
            return None
        if (not isinstance(rows, dict) or rel not in rows or seen & set(rows)   # each file once, with its header row's line
                or any(r not in files or not csv_labs._kept(r) or not r.lower().endswith(csv_labs.EXTENSIONS) for r in rows)
                or any(not isinstance(n, int) or isinstance(n, bool) or not 0 <= n < csv_labs.HEAD_BYTES for n in rows.values())):
            return None   # (a line is a byte at least)
        seen |= set(rows)
        if (not isinstance(sample, list) or len(sample) > csv_labs.SNIFF_SAMPLE_ROWS
                or any(not isinstance(row, list) or len(row) > len(headers)
                       or any(not _sniff_text_ok(c, csv_labs.SNIFF_CELL_CHARS) for c in row)
                       for row in sample)):
            return None
        clean_guess = {}
        if isinstance(guess, dict):
            for k, v in guess.items():
                if (isinstance(k, str) and k.isascii() and k.isdigit() and 0 <= int(k) < len(headers)
                        and isinstance(v, dict) and v.get("field") in csv_labs.FIELDS
                        and isinstance(v.get("guessed"), bool)):
                    clean_guess[k] = {"field": v["field"], "guessed": v["guessed"]}
        out[rel] = {"headers": headers, "lookup_headers": lookup_headers, "files": rows, "sample": sample, "guess": clean_guess}
    return out


MOST_NOTES = 10_000   # (phone mode) warnings, or files not read, in one answer: far over what an importer says of an upload
MADE_UP = "What came back from reading these files isn't something Sanguity can use, so nothing was read."


def _check_answer(out, name, found, files, cycle, scan, choose):
    """(phone mode) What the phone app's reader says it read (importers.read's answer), before anything of it is used or
    shown: Failed unless each part has its shape, it's from one importer, the one it said it picked and any that was asked
    for, and its records pass importers.check here, are of kinds that importer brings (importers.beyond) and have
    details of the shape the app reads. Its words are kept as sandbox.told has them.
    Cycle records nobody asked for are taken out. What the columns, a scan and a remembered map say is checked by _read, as a server's is."""
    from . import phone_try

    def words(v, most=None):
        return isinstance(v, list) and all(isinstance(x, str) for x in v) and (most is None or len(v) <= most)

    def sure(ok):
        if not ok:
            raise Failed(MADE_UP)

    sure(isinstance(out, dict) and isinstance(out.get("importer"), str))
    mod = registry.get(out["importer"])
    sure(mod is not None and found == [mod.NAME] and name in (None, "", mod.NAME))
    sure(scan == bool(getattr(mod, "READS_SCAN", False)) and words(out.get("problems"), 10))
    out["problems"] = [sandbox.told(p) for p in out["problems"]]
    if mod.NAME == "sanguity":
        sure(mod._data_file(files))
    if out.get("columns") is not None or out["problems"]:
        return
    known, warnings = {m.NAME for m in registry.importers()}, out.get("warnings")
    sure(isinstance(out.get("data"), dict) and words(warnings) and words(out.get("tied")) and set(out["tied"]) <= known)
    sure(len(out["tied"]) <= len(known) and len(warnings) <= MOST_NOTES)
    sure(isinstance(out.get("cycle"), bool) and not (out["cycle"] and not (cycle and getattr(mod, "READS_CYCLE", False))))
    sure(all(isinstance(out.get(k) or [], list) and len(out.get(k) or []) <= MOST_NOTES for k in ("unread", "unchecked", "check")))
    sure(words(out.get("check") or []) and words(out.get("unchecked") or []) and words(out.get("reasons") or [], len(warnings)))
    sure(all(words(out.get(k) or [], len(files)) and set(out.get(k) or []) <= set(files) for k in ("told", "unsure")))
    sure(isinstance(out.get("left") or {}, dict) and all(p in files and how in (registry.ALONE, "late", "none") for p, how in (out.get("left") or {}).items()))
    out["reasons"] = [sandbox.told(w) for w in out.get("reasons") or []]
    who, gone = out.get("people") or [], out.get("withdrawn") or []
    sure(isinstance(who, list) and len(who) <= _people.MOST + 1 and all(
        isinstance(p, dict) and isinstance(p.get("name", ""), str) and isinstance(p.get("born", ""), str) for p in who))
    sure(isinstance(gone, list) and all(isinstance(g, dict) and isinstance(g.get("key"), str) for g in gone))
    out["people"] = [{"name": sandbox.told(p.get("name", "")), "born": p.get("born", "")} for p in who]
    out["warnings"], out["check"] = ([sandbox.told(w) for w in x or []] for x in (warnings, out.get("check")))
    out["unread"] = [[sandbox.told(y) if isinstance(y, str) else y for y in x] if isinstance(x, list) else x for x in out.get("unread") or []]
    kept = out["data"].pop("settings", None)   # (an export's, which phone_move.cleaned checks one by one: no records)
    try:
        problems = registry.check({"data": out["data"], "warnings": warnings}, files, getattr(mod, "IMPORTS", False))
        sure(problems or not registry.beyond(mod.NAME, out["data"]))
        sure(problems or all(d is None or isinstance(d, dict) and isinstance(d.get("type", ""), str) for d in out["data"]["details"].values()))
    except (TypeError, AttributeError):   # shapes check() never meets, as an importer's own code makes none
        raise Failed(MADE_UP) from None
    if problems:
        out["problems"] = problems[:5]
        return
    try:
        phone_try.tidy(out["data"])
    except phone_try.Unshown:
        raise Failed(phone_try.CANT) from None
    if mod.NAME == "sanguity":
        from . import phone_move
        sure(out["data"].get("watch") is None or phone_move.watch_ok(out["data"]["watch"]))
        out["data"].update({} if kept is None else {"settings": kept})
    else:   # (only an export has settings, and these)
        if isinstance(out["data"].get("watch"), dict):
            out["data"]["watch"].pop("med_doses", None)
    if not out["cycle"] and isinstance(out["data"].get("watch"), dict):
        out["data"]["watch"].pop("cycle", None)
    chooses, signs = getattr(mod, "CHOOSES", None), out.get("signs")
    sure(signs is None or isinstance(signs, dict) and set(signs) <= set(files) and all(
        isinstance(s, dict) and s.get("out") in ("negative", "positive") for s in signs.values()))
    try:
        sure(out.get("choices") is None or chooses and _payments.offered(out["choices"]))
        if (choice := out.get("choice")) is not None:
            sure(chooses and isinstance(choice, dict) and type(choice.get("read")) is int and type(choice.get("kept")) is int)
            applied, asked = _payments.clean_choice(choice.get("applied")), (choose or {}).get(chooses) or {}
            # it's remembered at the save, so only what was asked ("labels": the accounts' own names, read from the file)
            sure(all(isinstance(v, bool) or k == "labels" or v == asked.get(k, []) for k, v in applied.items()))
    except (ValueError, TypeError):
        raise Failed(MADE_UP) from None


@contextlib.contextmanager
def _names_quoted(names):
    """(phone mode) An importer's own reason for refusing the files, their names in it told from its words, as anyone may have
    written them. One that's a word like any other is told only where it opens a sentence."""
    try:
        yield
    except ValueError as e:
        text = str(e)
        if type(e) is not ValueError or not said_by_the_app(e):
            raise
        from .importers import csv_labs
        there = sorted({x for n in names if isinstance(n, str) for x in (n, os.path.basename(n), _payments.masked_filename(n), csv_labs._file(n)) if x and x in text}, key=len, reverse=True)
        if not there:
            raise
        rx = "|".join((r"" if re.search(r"[^\w-]", x) else r"(?:^|(?<=[.:] ))") + re.escape(x) for x in there)
        raise ValueError(re.sub(rf"(?<![\w“\"'])(?:{rx})(?!\w)|“[^“”]*”", lambda m: m[0] if m[0][0] == "“" and m[0] not in there else bidi.quoted(m[0], 200), text)) from None


_DATE_WORDS = (csv_labs.MONTH_FIRST, csv_labs.DAY_FIRST)


def _check_dates(raw, files):
    """(#2032) The child's questions on how the files' dates read, or None where any isn't in read_dates' shape: the
    child is untrusted."""
    def ok(q):
        return (isinstance(q, dict) and set(q) == {"sample", "items", "n", "as", "chosen"}
                and isinstance(q["sample"], str) and len(q["sample"]) <= 10   # "12/12/2026"
                and isinstance(q["items"], list) and len(q["items"]) == 2
                and all(isinstance(x, str) and len(x) <= 60 for x in q["items"])
                and type(q["n"]) is int and 0 < q["n"] <= 10_000_000
                and q["as"] in _DATE_WORDS and type(q["chosen"]) is bool)
    if not isinstance(raw, dict) or not all(rel in files and isinstance(seps, dict) and seps and all(
            sep in ("/", "-", ".") and ok(q) for sep, q in seps.items()) for rel, seps in raw.items()):
        return None
    return raw or None


def _date_columns(summary):
    """(#2032) {file: the index of the column its dates were read from}, for a file read with matched columns. A stored
    entry without "files" or "columns" says nothing. csv_map_used names only the first file of each header row."""
    maps = [(rel, m.get("columns")) for rel, m in (summary.get("csv_map_used") or {}).items()]
    maps += [(rel, x.get("columns")) for x in (summary.get("csv_columns") or {}).values() for rel in x.get("files") or ()]
    return {rel: str(i) for rel, columns in maps for i, field in (columns or {}).items() if field == "date"}


def _maps_changed(db, pid, used):
    """(#2032) Whether the remembered columns a review was read with (its csv_map_used) are no longer the profile's."""
    for m in used.values():
        now = csvmap.find(db, pid, m["headers"])
        if not now or {str(i): f for i, f in now["columns"].items()} != m["columns"]:
            return True
    return False


def _prefer(db, jid):
    """(#2032) How the job's uploader writes dates, as a spreadsheet's are read: "month first", "day first", or None
    (year first, not set, or no account)."""
    r = db.execute("SELECT created_by FROM jobs WHERE id=?", (jid,)).fetchone()
    if not r or r["created_by"] is None:
        return None
    fmt = settings.effective(db, None, r["created_by"])["dates.format"][0]
    return {"mdy": csv_labs.MONTH_FIRST, "dmy": csv_labs.DAY_FIRST}.get(fmt)


def _read(db, jid, name, files, pid=None, options=None, scan=None, zips=None, offered=()):
    """Pick the importer (or take the one asked for), parse and check: (module, data, warnings, mark, extra), extra
    holding "signs", "choices" and "choice" where set (#1199, #1164), "dates" asked about and, at column matching,
    "dates_chosen" (#2032), and a READS_SCAN importer's "scan" with each
    row's and line's state (_scan_states, #1672), its shape and its rows covering every result checked again here
    (importers._scan_ok, _scan_covers): the child is untrusted, so its records are then built again here from the
    scan alone (_rebuilt), the document's id its file's name, and "reported" the names read as reported. An importer
    that can read menstrual cycle records (READS_CYCLE: Apple Health's, #223) is asked to only for a profile with cycle
    tracking on; otherwise it never reads them. mark: how tracking stood when it was asked (cycle_tracking.mark), or
    None when it wasn't (#539: asked again before the preview is written). The files are read in a child process
    (sandbox, #1186): one that needs more time or memory than it may take is refused, and the server goes on."""
    if not files:
        raise Failed("The upload is empty.")
    used = (options or {}).get("remembered_map")   # (#2032) a review read with remembered columns, read again
    if used:
        name = None   # picked again, as a first read: only so are remembered columns matched
        if _maps_changed(db, pid, used):   # changed since that review: matched by hand, never read with them unseen
            options = {**options, "match_again": True, "prev_columns": used}
    if name and not registry.get(name):
        raise Failed(f"There's no importer called {name!r}.")
    from . import cycle_tracking
    mark = cycle_tracking.mark(db, pid) if pid and not cycle_tracking.unreadable(db, pid) else None
    mark = mark if mark and mark[0] else None
    money = (options or {}).get("money_out") or None   # reread's (#1199): the child passes it to a MONEY_OUT importer
    dates = (options or {}).get("dates") or None   # (#2032) chosen in the review, kept through every reread
    reported = labmap.as_reported(db, pid) if pid else None   # (#1337) names kept as a choice remembered for them
    may = _may_choose(name)
    if config.PHONE:   # its reader gets these only with a file that may be one of payments
        may = may and _brings_payments(files)
    choose = (options or {}).get("choose") or (_remembered(db, pid) if may or not config.PHONE else {})   # (#1164) the review's
    # reread, or what was chosen last
    opt_cols = (options or {}).get("columns")
    match_again = bool((options or {}).get("match_again"))
    saved_maps = csvmap.all_for_profile(db, pid) if (pid and not name and not match_again and not opt_cols) else []
    csv_columns = {rel: csvmap.as_mapping(x["columns"]) for x in opt_cols.values() for rel in x["files"]} if opt_cols else None
    csv_rows = {rel: {"line": n, "headers": x["headers"]} for x in opt_cols.values() for rel, n in x["files"].items()} \
        if opt_cols else None   # (#1383) every file with the header row its columns were matched in
    found = []

    def picked(importer):   # the importer as it's picked, before the files are read
        if config.PHONE and (found or registry.get(importer) is None):
            raise Failed(MADE_UP)
        found.append(importer)
        _stage(db, jid, "parsing", importer)
    maps = saved_maps
    if config.PHONE:   # (what goes to the phone app's reader is JSON, whose keys are text)
        maps = [{**m, "columns": {str(i): f for i, f in m["columns"].items()}} for m in saved_maps]
    with _names_quoted([*files, *(zips or ())]) if config.PHONE else contextlib.nullcontext():
        out = registry.in_child("server.importers:read", name, files, bool(mark), money, reported, choose,
                                _payee_words(db, pid) if may else [], scan, _account_key(db, pid) if may else None,
                                maps or None, csv_columns, match_again, csv_rows, zips, list(offered), dates, None if config.PHONE else _prefer(db, jid),
                                found=picked)
    if out is None:
        raise (NoMatch if config.PHONE else Failed)(no_match_message())   # (only a phone offers to keep such files)
    if config.PHONE:
        _check_answer(out, name, found, files, bool(mark), scan is not None, choose)
    mod = registry.get(out["importer"])
    is_csv = mod is not None and mod.NAME == "csv"
    if out.get("columns") is not None:   # (#1383) unrecognised spreadsheet(s) going to column matching
        if not is_csv:
            raise Failed("This spreadsheet couldn't be opened for column matching.")
        sniffed = _check_sniffed(out["columns"], files)
        if not sniffed:
            raise Failed("This spreadsheet couldn't be opened for column matching.")
        if isinstance(out.get("matched_maps"), dict) and saved_maps:
            from .importers import csv_labs
            by_id = {m["id"]: m for m in saved_maps}
            for rel, claimed_id in out["matched_maps"].items():
                if rel in sniffed and isinstance(claimed_id, int) and not isinstance(claimed_id, bool) and claimed_id in by_id:
                    m = by_id[claimed_id]
                    hdrs = sniffed[rel]["lookup_headers"]
                    if csv_labs.same_headers(m["headers"], hdrs):
                        sniffed[rel]["matched_map_id"] = m["id"]
                        sniffed[rel]["guess"] = {str(i): {"field": f, "guessed": False} for i, f in m["columns"].items()
                                                 if 0 <= i < len(hdrs) and f in csv_labs.FIELDS}
        if match_again and isinstance((options or {}).get("prev_columns"), dict):
            from .importers import csv_labs
            for rel, prev in options["prev_columns"].items():
                if rel in sniffed and isinstance(prev, dict) and isinstance(prev.get("headers"), list) and isinstance(prev.get("columns"), dict):
                    hdrs = sniffed[rel]["lookup_headers"]
                    if prev["headers"] == hdrs:
                        mid = prev.get("id", prev.get("matched_map_id"))   # the layout it was read with stays its own import's
                        if isinstance(mid, int) and db.execute("SELECT 1 FROM csv_maps WHERE id=? AND profile_id=?", (mid, pid)).fetchone():
                            sniffed[rel]["matched_map_id"] = mid
                        sniffed[rel]["guess"] = {str(i): {"field": f, "guessed": False} for i, f in prev["columns"].items()
                                                 if str(i).isascii() and str(i).isdigit() and 0 <= int(i) < len(hdrs) and f in csv_labs.FIELDS}
        return mod, None, [], None, {"columns": sniffed, **({"dates_chosen": dates, "date_columns": options.get("date_columns") or {}}
                                                          if dates else {})}
    problems = out["problems"]
    if not problems and getattr(mod, "READS_SCAN", False):   # (#1672) the child's answer checked again here: it's untrusted
        problems = ([registry.SCAN_SHAPE] if not registry._scan_ok(out.get("scan"))
                    else [registry.SCAN_UNLISTED] if not registry._scan_covers(out["data"], out["scan"]) else [])
    if problems:
        raise Failed(f"The {mod.LABEL} importer returned records Sanguity can't load: "
                     + "; ".join(str(p)[:-1] if str(p).endswith(".") else str(p) for p in problems) + ".")   # one dot: "..." keeps its own
    held = reported_as = read_warnings = None
    if getattr(mod, "READS_SCAN", False):   # (#1672, preflight C4) the records built here from the scan: never the child's
        pages = [p.get("source") for p in (scan or {}).get("pages") or []]
        if not _sources_read(out["scan"], pages, [p.get("lines") or [] for p in (scan or {}).get("pages") or []]):
            raise Failed(f"The {mod.LABEL} importer returned records Sanguity can't load: {registry.SCAN_SHAPE}")
        held = _scan_states(out["scan"], "ocr" in pages)
        (rel,) = files
        m = getattr(mod, "FILE", None) and mod.FILE.match(rel)
        held["doc"] = m.group(1) if m else None
        reported_as = (reported or {}).get(mod.NAME) or []
        out["data"], built = _rebuilt(mod, held, reported_as)
        read_warnings = _without(out["warnings"], built)   # the read's own (pages, lines not read), kept for each decision
        out["warnings"] = read_warnings + built
    warnings = out["warnings"] + registry.ahead_of_today(out["data"])   # (#1356) questioned at the review
    if out["tied"]:
        tied = [x for n in out["tied"] if (x := _label(registry.get(n))) != _label(mod)]   # (two kinds can have one title in phone mode)
        if tied:
            warnings.insert(0, f"These files also look like {', '.join(dict.fromkeys(tied))}; read them as {_label(mod)}.")
    # (#1383) re-verify any csv_map_used ids returned by the untrusted child against saved_maps
    map_used = None
    if is_csv and isinstance(out.get("csv_map_used"), dict) and saved_maps:
        by_id = {m["id"]: m for m in saved_maps}
        verified = {}
        for rel, claimed in out["csv_map_used"].items():
            mid = claimed.get("id") if isinstance(claimed, dict) else None
            if rel in files and isinstance(mid, int) and not isinstance(mid, bool) and mid in by_id:
                m = by_id[mid]
                verified[rel] = {"id": m["id"], "headers": m["headers"],
                                 "columns": {str(i): f for i, f in m["columns"].items()}, "created": m["created"]}
        if len(verified) == len(out["csv_map_used"]):
            map_used = verified
    signs = out.get("signs") if getattr(mod, "MONEY_OUT", False) and isinstance(out.get("signs"), dict) else None
    said = {w for w in warnings if isinstance(w, str)}
    extra = {"signs": signs or None, "dates": _check_dates(out.get("dates"), files), "choices": out.get("choices"), "choice": out.get("choice"), "scan": held,
             "reported": reported_as, "read_warnings": read_warnings,
             "csv_columns": opt_cols or None, "csv_map_used": map_used,
             "unread": [tuple(x) for x in out.get("unread") or [] if isinstance(x, list) and len(x) == 4
                        and isinstance(x[0], str) and isinstance(x[1], list) and all(p in files for p in x[1])
                        and isinstance(x[2], str)],
             "unchecked": [p for p in out.get("unchecked") or [] if p in files],
             **({k: out.get(k) for k in ("left", "told", "unsure", "reasons")} if config.PHONE else {}),
             "withdrawn": preview.withdrawn(db, pid, out.get("withdrawn")) if pid else None,   # (names records here: for the review, never kept)
             "people": _people.distinct(out.get("people")),   # (whose records it says they are: for the review, never kept)
             "check": [w for w in out.get("check") or [] if isinstance(w, str) and w in said]}   # (#1383) warnings the review shows open
    return mod, out["data"], warnings, mark if out["cycle"] else None, {k: v for k, v in extra.items() if v}


def summarise(data):
    """What an import brought: events by kind (visible ones; lab results are counted as results), lab series and
    results, the profile-wide lists' entries (allergies, problems, upcoming visits, payments, family history), and the
    first and last day it covers."""
    kinds = collections.Counter(str(e.get("k")) for e in data["events"] if isinstance(e, dict) and not e.get("hidden"))
    labs = [s for s in data["labs"] if isinstance(s, dict)]
    days = [str(e.get("t"))[:10] for e in data["events"] if isinstance(e, dict) and e.get("t")]
    days += [str(p[0])[:10] for s in labs for p in s.get("pts") or [] if isinstance(p, list) and p and p[0]]
    oop = data.get("outOfPocket") if isinstance(data.get("outOfPocket"), dict) else {}
    pays = [p for p in oop.get("payments") or [] if isinstance(p, dict)]
    days += [str(p.get("d"))[:10] for p in pays if p.get("d")]   # (#1163) a payments spreadsheet's days too
    days = [d for d in days if re.match(r"^\d{4}-\d{2}-\d{2}$", d)]
    counts = {"events": sum(kinds.values()), "kinds": dict(sorted(kinds.items())), "series": len(labs),
              # a text result ("Negative") is a result too (#1103: "5 lab results in 6 tests" where one held only text)
              "results": sum(len(s.get("pts") or []) + len(s.get("txt") or []) for s in labs)}
    # #179: the profile-wide lists' allergies, other problems and upcoming visits, for the preview to list
    probs = [p for p in data.get("problems") or [] if isinstance(p, dict)]
    lists = {"allergies": sum(1 for p in probs if p.get("type") == "Allergy"),
             "problems": sum(1 for p in probs if p.get("type") != "Allergy"),
             "upcoming": sum(1 for u in data.get("upcoming") or [] if isinstance(u, dict)),
             "payments": len(pays),   # (#1163) a payments spreadsheet's, for Costs
             # (#1201) a relative's family history: a file of only that was "Nothing to add", and with other records
             # it was saved unsaid
             "family": sum(1 for x in data.get("familyHistory") or [] if isinstance(x, dict))}
    counts.update({k: n for k, n in lists.items() if n})
    return {"counts": counts, "range": {"from": min(days), "to": max(days)} if days else None}


# ---------------------------------------------------------------- reading jobs

def _matched(maps):
    """(#1383) The columns a lab spreadsheet was read with, as the page takes them, {file: {"columns", "created"}}: a header
    row's names stay in the job's own summary."""
    return {rel: {k: m[k] for k in ("columns", "created") if k in m} for rel, m in maps.items()} if isinstance(maps, dict) else None


def as_held(r):
    """(phone mode) The job's row; as failed, with why, for one that has and it can't be saved yet (_held)."""
    if r["id"] in _held and r["state"] in ("queued", "running"):
        return {**r, "state": "failed", "stage": None, "message": crypto.enc(_held.get(r["id"]) or INTERRUPTED)}
    return r


def _label(mod):
    """What an importer's files are called: its LABEL, or in phone mode the title its review has."""
    if config.PHONE:
        from . import phone_review
        return phone_review.TITLES.get(mod.NAME, mod.LABEL)
    return mod.LABEL


def describe(r, stamp=None, uid=None, aside=None):
    """A job for the page; with the profile's records stamp, a preview says whether it was read before they changed
    ("stale"). The cycle records a saved one brought ("cycle") only to uid, who saved it (#534): never to others
    on the profile (#223). aside: aside_of's, the files its read set aside to offer as documents (#1863), or None."""
    r = as_held(r)
    mod = registry.get(r["importer"]) if r["importer"] else None
    summary = json.loads(crypto.dec(r["summary"])) if r["summary"] else {}
    if r["state"] in ("failed", "discarded"):   # only its counts (#591), whatever an older row kept
        summary = {"counts": summary.get("counts"), "links_dropped": summary.get("links_dropped"),   # (#1899: the links an export left out)
                   "prepOwn": summary.get("prepOwn"), "title": summary.get("title")}   # (visit-prep 8) prepOwn: told to its uploader alone, below
    withdrew = [summary["withdrawn"]] if summary.get("withdrawn") and r["state"] == "preview" else []   # (shown open)
    out = {"id": r["id"], "profile_id": r["profile_id"], "upload_id": r["upload_id"], "state": r["state"],
            # (the column's CHECK has no "reading": until the importer's own "parsing", a scan's job is reading)
            "stage": "reading" if r["stage"] == "detecting" and getattr(mod, "READS_SCAN", False) else r["stage"],
            "importer": r["importer"], "label": _label(mod) if mod else r["importer"],
            "counts": summary.get("counts"), "samples": summary.get("samples"), "range": summary.get("range"), "total": summary.get("total"),
            "duplicates": summary.get("duplicates"), "new": summary.get("new"), "skipped": summary.get("skipped"),
            "labs": summary.get("labs"), "lab_targets": summary.get("lab_targets"), "lab_names": summary.get("lab_names"),
            "units": summary.get("units"), "unit_choices": summary.get("unit_choices"),
            "labs_first": bool(summary.get("labs_first")),   # (#1103)
            "signs": summary.get("signs"),   # (#1199) a payments spreadsheet's signs, as read
            "dates": summary.get("dates"),   # (#2032) a spreadsheet's dates that could be read either way, as read
            "choices": summary.get("choices"), "choice": summary.get("choice"),   # (#1164) a payments file's to choose from, chosen
            "columns": ({rel: {**{k: v for k, v in info.items() if k in ("headers", "sample", "guess")}, "files": len(info["files"])}
                         for rel, info in summary["columns"].items()}
                        if isinstance(summary.get("columns"), dict) else None),   # (#1383) unrecognised lab spreadsheet waiting for column matching
            "csv_map_used": _matched(summary.get("csv_map_used")),   # (#1383) remembered column map used to read this upload
            "csv_columns": _matched(summary.get("csv_columns")),   # (#1383) columns chosen by hand for this preview
            "possible": summary.get("possible") or [], "linked": summary.get("linked"),
            "scan": summary.get("scan"),   # (#1672) a scanned read's rows and lines not read, each with its state
            "warnings": (json.loads(crypto.dec(r["warnings"])) if r["warnings"] else []) + withdrew,
            "people": summary.get("people") if r["state"] == "preview" else None,   # whose records it says they are
            "check": (summary.get("check") or []) + withdrew,   # (#1383) those of them the review shows open
            "message": crypto.dec(r["message"]) if r["message"] else None, "import_id": r["import_id"],
            "created": r["created"], "started": r["started"], "finished": r["finished"], "aside": aside}
    if summary.get("title"):   # (submit's)
        out["title"] = summary["title"]
    if stamp is not None and r["state"] == "preview":
        out["stale"] = False if summary.get("columns") else summary.get("stamp") != stamp
    if summary.get("cycle") and uid is not None and uid == (r["confirmed_by"] or r["created_by"]):
        out["cycle"] = summary["cycle"]
    for k in ("unread", "unchecked"):   # (#1671) what was chosen and not read
        if summary.get(k):
            out[k] = summary[k]
    for k in ("restores", "restored", "links_dropped", "takes_back", "takes_back_meds"):   # (takes_back, takes_back_meds: the corrections and changes to medications its Undo takes back, brought.py) an export's corrections, journal, medication log and reminders: to come (restores), put back (restored, #589); its document links left out (links_dropped, #1899)
        if summary.get(k):
            out[k] = summary[k]
    for k in ("corrects", "schedules", "med_changes") if r["state"] == "preview" else ():   # which of them change records the profile has
        if summary.get(k):
            out[k] = summary[k]
    if any((out.get(k) or {}).get("prepLeft") for k in ("restores", "restored")):   # (re-review 2) the limit said with it
        out["prepMost"] = visitprep.ALL_ITEMS_MOST
    if uid is not None and uid == summary.get("ownFor") and r["state"] == "preview":   # (visit-prep 8, re-review concern 1)
        out["new"], out["ownFile"] = True, True   # the uploader's own items to come: new to them alone, never to the others
    own = summary.get("prepOwn")   # (visit-prep 8) someone's own Only me visit prep items put back: told to them alone,
    if isinstance(own, dict) and uid is not None and uid == own.get("for"):   # and what of them couldn't be (fix round 1, I2)
        if own.get("n"):
            out["restored"] = {**(out.get("restored") or {}), "prepOwn": own["n"]}
        everything = ONLY_ME_AGAIN + (ONLY_ME_REST if r["state"] == "done" else "") if config.PHONE else ONLY_ME_ALL
        said = [everything if own["left"] == "all" else ONLY_ME_SOME] if own.get("left") else []
        if isinstance(own.get("room"), int) and own["room"] > 0:
            said.append(ONLY_ME_ROOM.format(n=own["room"], most=visitprep.ALL_ITEMS_MOST))
        if said:
            out["prepOwnNote"] = " ".join(said)
    return out


ASIDE_STATES = ("preview", "done", "failed", "discarded")


def aside_of(db, pid, r):
    """(#1863) What the job r's read set aside, for describe: {"upload": its id, "files": [path, ...] sorted}; None when
    it has none, its state is not one that offers them (ASIDE_STATES: a preview, a failure, a discard or, #1887, a save), or the upload holds no ready file (added,
    dropped or swept), or its manifest can't be read (logged, ids only)."""
    if not r["aside"] or r["state"] not in ASIDE_STATES:
        return None
    try:
        entries = uploads.ready_entries(db, pid, r["aside"])
    except uploads.UploadError:
        return None
    except Exception as e:   # weakened: (#1863) a manifest that won't read (damaged, another key) never fails listing the jobs
        log.error("import job %s: its aside upload %s couldn't be read (%s)", r["id"], r["aside"], type(e).__name__)
        return None
    return {"upload": r["aside"], "files": sorted(e["p"] for e in entries)} if entries else None


def get(db, pid, jid, uid=None):
    """A job; a preview read again first if the profile's records have changed since (freshen). uid: who asks."""
    freshen(db, pid, jid)
    r = db.execute("SELECT * FROM jobs WHERE id=? AND profile_id=?", (jid, pid)).fetchone()
    out = describe(r, uid=uid, aside=aside_of(db, pid, r)) if r else None
    if out and out.get("cycle"):   # the cycle records a saved one brought, while they're still kept (#542: not once
        from . import cycle_tracking   # tracking is turned off or they're deleted, which an Undo's question would name)
        if not (r["import_id"] and not cycle_tracking.unreadable(db, pid) and cycle_tracking.is_on(db, pid) and os.path.isfile(cycle_tracking.imported_path(pid, r["import_id"]))):
            del out["cycle"]
    return out


STATES = ("queued", "running", "preview", "done", "failed", "discarded")
WAITING = 100   # previews listed at most: each is an import someone left to save or cancel (#283)


FRESH = 5   # previews read again when listed (freshen): the latest, the ones "Waiting for you" shows first (#490)


def recent(db, pid, limit=RECENT, state=None, until=None):
    """The profile's jobs, newest first: the RECENT latest, or with state, every one in that state (up to WAITING): the
    Sources overview's "Waiting for you" asks for the previews, however long ago they were left open; the FRESH latest
    are read again if the profile has changed since (freshen), the rest marked "stale" until they're opened.
    until: a time.monotonic() after which no more previews are read again (Household's, look.total)."""
    if state == "preview":
        ids = [r[0] for r in db.execute("SELECT id FROM jobs WHERE profile_id=? AND state='preview' ORDER BY id DESC LIMIT ?",
                                        (pid, FRESH))]
        for jid in ids:
            if until is not None and time.monotonic() >= until:
                break   # out of time: the rest stay "stale", read again when the list is opened (or by the next to ask)
            freshen(db, pid, jid)
        stamp = _stamp(db, pid)
        return [describe(r, stamp, aside=aside_of(db, pid, r)) for r in db.execute("SELECT * FROM jobs WHERE profile_id=? AND state='preview' ORDER BY id DESC LIMIT ?",
                                                       (pid, WAITING))]
    if state:
        return [describe(r, aside=aside_of(db, pid, r)) for r in db.execute("SELECT * FROM jobs WHERE profile_id=? AND state=? ORDER BY id DESC LIMIT ?",
                                                (pid, state, WAITING))]
    return [describe(r, aside=aside_of(db, pid, r)) for r in db.execute("SELECT * FROM jobs WHERE profile_id=? ORDER BY id DESC LIMIT ?", (pid, limit))]


def for_upload(db, pid, upload_id):
    """The upload's jobs, newest first: (id, state)."""
    return [tuple(r) for r in db.execute("SELECT id, state FROM jobs WHERE profile_id=? AND upload_id=? ORDER BY id DESC",
                                         (pid, upload_id))]
