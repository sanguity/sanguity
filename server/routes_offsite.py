"""Off-site copies on Settings → Install → Backups (#156, slice 4): where copies go, the recovery phrase, how often and
how long they're kept, and the copies there. Admins only, with their own second factor once the server has more than
one account (main.admin); every write passes main.guard's CSRF check, waits during an update's freeze (route_policy
"updating"), is hidden in the demo (route_policy.DEMO) and isn't on the sharing port. What changes where copies go or
what is kept, brings a copy back, deletes one or turns copies off needs the fresh check of the most powerful admin
actions (main.fresh), after the cheap checks and before any change. Long work is a run of the off-site thread
(offsite_jobs), answered 202 with its id; the page follows it through GET /api/offsite.

  GET    /api/offsite                  the settings by the page's names, whether a sign-in and a phrase are kept (never
                                       either), how copies stand, the copies there, paused, late, the key file's place
  POST   /api/offsite/test             Test connection of values not yet saved (offsite_jobs.test_values)
  PUT    /api/offsite                  where copies go, the storage's sign-in, escrow, and how often and how long;
                                       a new place only after a passing test in the last 10 minutes
  PUT    /api/offsite/policy           how often and how long, and checks (fresh when it keeps fewer)
  POST   /api/offsite/phrase           a new recovery phrase: its 10 words and two positions, once
  POST   /api/offsite/phrase/confirm   {w1, w2, saved}: kept at once, or (a phrase kept, copies on) a rekey run
  POST   /api/offsite/send             send the newest backup now
  POST   /api/offsite/check            {name}: bring one copy back and test-restore it
  POST   /api/offsite/fetch            {name}: bring one copy back as a backup on this server
  DELETE /api/offsite/copies/{name}    delete one copy (only while Sanguity deletes old copies)
  POST   /api/offsite/off              {delete_copies}: off at once, the sign-in and phrase kept; or a run deleting
                                       every copy first, then off with both forgotten

Secrets are taken in bodies and never returned: the sign-in, and a phrase after its one answer. The fields that may
hold one are typed loosely and checked here, so a refusal never echoes what was typed. A setting's refusal is its
check's sentence (settings.SettingError), which never repeats the value.
A refusal about one field, or one the page does something about, has a code beside its sentence (said.CODES), and
one about a field also names it (`field`); so does Test connection's answer when the step that failed is about one.
"""
import hmac, threading, time
from typing import Any, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field

from . import activity, backup, db as dbm, net, offsite, offsite_jobs as jobs, offsite_s3, offsite_webdav, settings
from .main import _client_ip, admin, fresh, get_db
from .said import Coded   # (by name: said is a local name here)

router = APIRouter()

NOT_TESTED = ("Test the connection with these values first: a new place is saved only after a test passes, within 10 "
              "minutes.")
NEW_SECRET = jobs.Refused.NEW_SECRET
NO_SIGN_IN = offsite_s3.S3Error.NO_SIGN_IN
NEED_PHRASE = "Make the recovery phrase and confirm it first, or choose to keep the key file yourself."
KEY_FILE_TICK = "Tick that you have a copy of the key file somewhere other than this server."
PHRASE_OFF_FIRST = ("Turn the recovery phrase off first, so its key envelopes are deleted from the storage you have now, "
                    "then change where copies go.")
PHRASE_STILL = ("The recovery phrase you turned off is still kept until its key envelopes are deleted from the storage. Try again "
                "when that has finished, or turn it on again.")
NO_PENDING = "There's no recovery phrase waiting to be confirmed: make one first."
EXPIRED = "That phrase was made more than 15 minutes ago and wasn't confirmed: make a new one."
WRONG_WORD = "Word {n} isn't the word shown. Check what you wrote down."
SAVED_TICK = "Tick that you've saved the phrase somewhere other than this server."
STORAGE_DELETES = jobs.Refused.STORAGE_DELETES
NO_LOCK_WEBDAV = "WebDAV doesn't support object lock: set lock days to 0."
WORD_MOST = 32   # characters of a typed word looked at; longer is a wrong word
PENDING_FOR = 900   # seconds a phrase made waits to be confirmed
_PENDING, _lock = {}, threading.Lock()   # session id -> {"entropy", "positions", "at", "uid"}: in memory alone
_PLACE = ("kind", "endpoint", "region", "bucket", "prefix", "addressing", "user")
_POLICY = ("send", "keep_daily", "keep_weekly", "keep_monthly", "deletes", "lock_days", "check", "limit_kbps")


# the page's names whose setting's refusal is about that field on the page
_FIELDS = ("endpoint", "region", "bucket", "prefix", "user", "keep_daily", "keep_weekly", "keep_monthly", "lock_days",
           "limit_kbps")


def _no(status, detail, code=None, field=None, more=None):
    """The refusal: with a code (said.CODES), a field and more keys beside its sentence, where given."""
    if code is None:
        raise HTTPException(status, detail)
    raise Coded(status, detail, code, field, more=more)


def _field(status, detail, field):
    """A refusal about the page's field, or (None) a plain one."""
    if field is None:
        _no(status, detail)
    _no(status, detail, "offsite_field", field)


def _view(db):
    return jobs.view(db)


def _not_turning_off(db):
    """409 BUSY while a run turning off-site copies off (deleting every copy) is queued or running: it turns them off
    as it ends, so a change made meanwhile would be undone."""
    r = jobs._busy(db)
    if r and r["kind"] == "prune" and (jobs._params.get(r["id"]) or {}).get("all"):
        _no(409, jobs.Refused.BUSY, "offsite_busy")


def _saved(db):
    """The off-site settings as saved, by the page's names."""
    have = settings.install_values(db, "offsite.")
    return {n: have[jobs.setting_key(n)] for n in (*_PLACE, *_POLICY, "escrow")}


def _clean(name, value, kind=None):
    """A value cleaned by its setting's check; 400 with the check's sentence (never the value) otherwise, a WebDAV
    folder's address in words of its own (kind)."""
    try:
        return settings.get_def(jobs.setting_key(name)).clean(value)
    except settings.SettingError as e:
        said = str(e)
    field = name if name in _FIELDS and said != settings.OFFSITE_SFTP else None   # (SFTP's: about no field here)
    _field(400, settings.OFFSITE_ADDRESS_WEBDAV if kind == "webdav" and said == settings.OFFSITE_ADDRESS else said, field)


def _sign_in(access_key_id, secret):
    """The sign-in typed, or None when both are empty (the kept one, where R5 allows it). 400 when only one is typed,
    or either isn't one; the message never holds either."""
    blank = lambda v: v is None or (isinstance(v, str) and v == "")   # noqa: E731
    if blank(access_key_id) and blank(secret):
        return None
    if blank(access_key_id) or blank(secret):
        _field(400, NO_SIGN_IN, "access_key_id")
    if not all(isinstance(v, str) and offsite.SIGN_IN.fullmatch(v) for v in (access_key_id, secret)):
        _field(400, offsite.BAD_SIGN_IN, "access_key_id")
    return {"access_key_id": access_key_id, "secret": secret}


def _sign_in_webdav(password):
    """The WebDAV password typed, or None when empty (kept one where allowed)."""
    if password is None or (isinstance(password, str) and password == ""):
        return None
    if not offsite._password_ok(password):
        _field(400, offsite.BAD_PASSWORD, "password")
    return {"password": password}


def _resolved(db, values, typed):
    """The sign-in to use for values (offsite_jobs.sign_in_for), or the refusal as an HTTP answer."""
    said, status, field = None, 400, None
    try:
        return jobs.sign_in_for(db, values, typed)
    except jobs.Refused as e:
        said, field = str(e), e.field
    except offsite.Refused as e:   # (the kept one can't be read)
        said, status = str(e), 409
    except ValueError as e:
        said, field = ((offsite.BAD_PASSWORD, "password") if str(e) == offsite.BAD_PASSWORD
                       else (offsite.BAD_SIGN_IN, "access_key_id"))
    _field(status, said, field)


def _config(db):
    """The settings as saved (offsite_jobs.Config): 409 while copies are off, not ready or not readable."""
    said = None
    try:
        cfg = jobs.config(db)
    except jobs.Refused as e:
        said = str(e)
        cfg = None
    if cfg is None:
        _no(409, said or jobs.Refused.OFF)
    return cfg


def _submit(db, kind, s, request, **kw):
    try:
        rid = jobs.submit(db, kind, who=s, ip=_client_ip(request), **kw)
    except jobs.Busy as e:
        _no(409, str(e), "offsite_busy")
    return JSONResponse({"id": rid}, status_code=202)


def _name(name):
    """A backup's name (or its copy's), never a path: 400 NOT_A_NAME otherwise."""
    try:
        return jobs.backup_named(name)
    except jobs.Refused as e:
        said = str(e)
    _no(400, said)


def _present(db, cfg, name):
    """The row of the copy of name present at the target as set up now: 404 NO_COPY otherwise."""
    r = db.execute("SELECT * FROM offsite_copies WHERE target=? AND name=? AND state='present'",
                   (jobs.target_id(cfg), name)).fetchone()
    if r is None:
        _no(404, jobs.Refused.NO_COPY)
    return r


# ---------------------------------------------------------------- how they stand

@router.get("/api/offsite")
def offsite_view(s=Depends(admin), db=Depends(get_db)):
    return _view(db)


# ---------------------------------------------------------------- where copies go

class PlaceIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: Literal["s3", "sftp", "webdav"] = "s3"
    endpoint: str = Field("", max_length=300)
    region: str = Field("", max_length=63)
    bucket: str = Field("", max_length=255)
    prefix: str = Field("sanguity", max_length=200)
    addressing: Literal["path", "virtual"] = "path"
    user: str = Field("", max_length=200)
    access_key_id: Any = None   # (typed loosely: a refusal never echoes it)
    secret: Any = None
    password: Any = None


class TestIn(PlaceIn):
    deletes: Literal["sanguity", "storage"] = "sanguity"
    lock_days: int = 0


def _place(body):
    """The place's values cleaned (400 for one refused), and the sign-in typed; NOT_YET (400) for SFTP."""
    if body.kind not in ("s3", "webdav"):
        _no(400, jobs.Refused.NOT_YET)
    values = {n: _clean(n, getattr(body, n), body.kind) for n in _PLACE}
    if body.kind == "webdav":
        values["bucket"] = ""
        values["region"] = ""
        return values, _sign_in_webdav(body.password)
    return values, _sign_in(body.access_key_id, body.secret)


@router.post("/api/offsite/test")
def test_connection(body: TestIn, request: Request, s=Depends(admin), db=Depends(get_db)):
    """Test connection of the values typed (nothing saved); the kept secret only at its own place (R5)."""
    values, typed = _place(body)
    values.update(deletes=_clean("deletes", body.deletes), lock_days=_clean("lock_days", body.lock_days))
    sign_in = _resolved(db, values, typed)
    return jobs.test_values(db, values, sign_in, s, _client_ip(request))


class ConfigureIn(PlaceIn):
    escrow: bool = True
    key_file_kept: bool = False
    send: Optional[str] = Field(None, max_length=20)
    keep_daily: Optional[int] = None
    keep_weekly: Optional[int] = None
    keep_monthly: Optional[int] = None
    deletes: Optional[str] = Field(None, max_length=20)
    lock_days: Optional[int] = None
    check: Optional[str] = Field(None, max_length=20)
    limit_kbps: Optional[int] = None


@router.put("/api/offsite")
def configure(body: ConfigureIn, request: Request, s=Depends(admin), db=Depends(get_db)):
    """Where copies go, the sign-in, escrow, and (from the set-up dialog's last step) how often and how long. A place
    other than the saved one, or a sign-in typed, needs a passing test within offsite_jobs.TESTED_FOR (R4); escrow on
    needs a confirmed phrase kept, off the tick that the key file is kept elsewhere (and forgets the phrase, R8). Then
    the newest backup is sent at once when it's a new place."""
    _not_turning_off(db)
    values, typed = _place(body)
    policy = {n: _clean(n, getattr(body, n)) for n in _POLICY if getattr(body, n) is not None}
    saved = _saved(db)
    if values["kind"] == "webdav":
        if policy.get("lock_days", 0) > 0:
            _field(400, NO_LOCK_WEBDAV, "lock_days")
        policy["lock_days"] = 0
    sign_in = _resolved(db, values, typed)
    moved = any(values[n] != saved[n] for n in _PLACE)
    if (moved or typed is not None) and not jobs.tested(values, sign_in, deletes=policy.get("deletes", saved["deletes"])):
        _no(409, NOT_TESTED, "offsite_not_tested")
    if body.escrow and dbm.meta_get(db, offsite.RECOVERY_META) is None:
        _no(409, NEED_PHRASE, "offsite_need_phrase")
    if not body.escrow and not body.key_file_kept:
        _no(400, KEY_FILE_TICK, "offsite_tick_key_file")
    first = saved["kind"] == "off"
    kept = dbm.meta_get(db, offsite.RECOVERY_META) is not None
    # (the key envelopes at the storage go before the phrase that opens them is forgotten, wherever the phrase is turned
    # off from: setting up again, or changing; a move is held until they are, unless that was asked already or copies
    # are off, when the place they are at can't be reached from here, and the page says they stay there)
    elsewhere = any(values[n] != saved[n] for n in _PLACE if n != "kind") if first else moved   # (off: its kind is "off")
    leaving = not body.escrow and kept and elsewhere and (first or jobs.phrase_off_asked(db))
    drop = not body.escrow and kept and not leaving
    if drop:
        if elsewhere:
            _no(409, PHRASE_OFF_FIRST)
        if jobs._busy(db):
            _no(409, jobs.Refused.BUSY, "offsite_busy")
    fresh(request, s, "set up off-site copies" if first else "change off-site copies")
    new = {**values, **policy, "escrow": body.escrow}
    changed = sorted(n for n, v in new.items() if v != saved[n]) + (["sign_in"] if typed is not None else [])
    with dbm.transaction(db):
        for n, v in new.items():
            if v != saved[n] or first:
                settings.put(db, jobs.setting_key(n), v, by=s["id"])
        if typed is not None:
            offsite.set_storage_secret(db, typed)
        if drop:
            jobs.ask_phrase_off(db)   # (kept until its envelopes are deleted; tried again until they are)
        elif not body.escrow:
            jobs.forget_phrase_now(db)
        else:
            jobs.forget_phrase_asked(db)
        activity.log(db, "offsite.configure", s, detail={"kind": values["kind"], "host": net.host_of(values["endpoint"]),
                                                         "changed": changed, "first": first}, ip=_client_ip(request))
    settings.forget_saved()
    rid, forgets = None, False
    if drop:
        try:
            rid = jobs.submit(db, "prune", who=s, ip=_client_ip(request), params={"envelopes": True})
            forgets = True
        except jobs.Busy:   # (another run first: tried again by itself, as the page says)
            rid = None
    elif (first or moved) and backup.list_backups():
        try:
            rid = jobs.submit(db, "upload", who=s, ip=_client_ip(request))
        except jobs.Busy:   # (another run first: the schedule sends it once that's done)
            rid = None
    jobs.wake()
    return {**_view(db), "id": rid, "forgets": forgets}


class PolicyIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    send: Optional[str] = Field(None, max_length=20)
    keep_daily: Optional[int] = None
    keep_weekly: Optional[int] = None
    keep_monthly: Optional[int] = None
    deletes: Optional[str] = Field(None, max_length=20)
    lock_days: Optional[int] = None
    check: Optional[str] = Field(None, max_length=20)
    limit_kbps: Optional[int] = None


def _fewer(old, new):
    """Whether new keeps fewer than old: a count or the lock lowered, checks turned off, or deleting moved from the
    storage's rule to Sanguity."""
    return (any(new[n] < old[n] for n in ("keep_daily", "keep_weekly", "keep_monthly", "lock_days"))
            or (new["check"] == "off" and old["check"] != "off")
            or (new["deletes"] == "sanguity" and old["deletes"] == "storage"))


@router.put("/api/offsite/policy")
def change_policy(body: PolicyIn, request: Request, s=Depends(admin), db=Depends(get_db)):
    """How often copies are sent, how many are kept, who deletes old ones, the lock, checks and the speed limit."""
    _not_turning_off(db)
    given = {n: _clean(n, getattr(body, n)) for n in _POLICY if getattr(body, n) is not None}
    cfg = _config(db)
    if cfg.kind == "webdav" and given.get("lock_days", 0) > 0:
        _field(400, NO_LOCK_WEBDAV, "lock_days")
    old = _saved(db)
    new = {**{n: old[n] for n in _POLICY}, **given}
    changed = sorted(n for n in _POLICY if new[n] != old[n])
    if not changed:
        return _view(db)
    if _fewer(old, new):
        fresh(request, s, "keep fewer off-site copies")
    with dbm.transaction(db):
        for n in changed:
            settings.put(db, jobs.setting_key(n), new[n], by=s["id"])
        activity.log(db, "offsite.policy", s, detail={"changed": changed}, ip=_client_ip(request))
    settings.forget_saved()
    jobs.wake()
    return _view(db)


# ---------------------------------------------------------------- the recovery phrase

@router.post("/api/offsite/phrase")
def make_phrase(request: Request, s=Depends(admin), db=Depends(get_db)):
    """A new recovery phrase, held for this session for PENDING_FOR to be confirmed (replacing one made before): its
    words and the two positions asked back, in this answer alone. Nothing is kept or logged until it's confirmed."""
    fresh(request, s, "make a recovery phrase")
    entropy, words = offsite.new_phrase()
    positions = offsite.positions()
    at = time.time()
    with _lock:
        for k in [k for k, p in _PENDING.items() if at - p["at"] > PENDING_FOR]:
            _PENDING.pop(k, None)
        _PENDING[s["sid"]] = {"entropy": entropy, "positions": positions, "at": at, "uid": s["id"]}
    return {"words": words, "positions": list(positions), "expires": int(at + PENDING_FOR)}


class ConfirmIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    w1: Any = None   # (typed loosely: a refusal never echoes them)
    w2: Any = None
    saved: bool = False


def _same(typed, word):
    """Whether a typed word is word: at most WORD_MOST characters, any case, spaces at the ends ignored."""
    if not isinstance(typed, str) or len(typed) > WORD_MOST:
        return False
    return hmac.compare_digest(typed.casefold().strip().encode("utf-8"), word.encode("utf-8"))


@router.post("/api/offsite/phrase/confirm")
def confirm_phrase(body: ConfirmIn, request: Request, s=Depends(admin), db=Depends(get_db)):
    """The phrase made in this session, confirmed by the two words asked for and the tick. With no phrase kept (or
    one that can't be read), or while copies are off, it's kept at once and offsite.phrase noted (200); with one kept
    and copies on, a rekey run writes the key envelope under it first and keeps it after (202, offsite_jobs: Q7)."""
    _not_turning_off(db)
    now = time.time()
    with _lock:
        p = _PENDING.get(s["sid"])
    if p is None or p["uid"] != s["id"]:
        _no(409, NO_PENDING)
    if now - p["at"] > PENDING_FOR:
        with _lock:
            _PENDING.pop(s["sid"], None)
        _no(409, EXPIRED)
    words = offsite.words_of(p["entropy"])
    for typed, n in zip((body.w1, body.w2), p["positions"]):
        if not _same(typed, words[n - 1]):
            _no(400, WRONG_WORD.format(n=n), "offsite_wrong_word", more={"word": n})
    if not body.saved:
        _no(400, SAVED_TICK, "offsite_tick_saved")
    if jobs.phrase_off_asked(db):   # (the one turned off still opens what is there: gone first, then a new one)
        _no(409, PHRASE_STILL)
    fresh(request, s, "confirm a recovery phrase")
    kept = None
    try:
        kept = offsite.recovery_entropy(db)
    except offsite.Refused:   # (one that can't be read is replaced at once)
        kept = None
    on = None
    try:
        on = jobs.config(db)
    except jobs.Refused:
        on = None
    if kept is not None and on is not None and on.escrow:
        out = _submit(db, "rekey", s, request, params={"entropy": p["entropy"]})
        with _lock:
            _PENDING.pop(s["sid"], None)
        return out
    with dbm.transaction(db):
        first = dbm.meta_get(db, offsite.RECOVERY_META) is None
        offsite.set_recovery_entropy(db, p["entropy"])
        activity.log(db, "offsite.phrase", s, detail={"first": first}, ip=_client_ip(request))
    with _lock:
        _PENDING.pop(s["sid"], None)
    jobs.wake()
    return {**_view(db), "kept": True}


# ---------------------------------------------------------------- runs

@router.post("/api/offsite/send", status_code=202)
def send_now(request: Request, s=Depends(admin), db=Depends(get_db)):
    """Send the newest backup now."""
    _config(db)
    if not backup.list_backups():
        _no(409, jobs.Refused.NOTHING_YET)
    return _submit(db, "upload", s, request)


class NameIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(max_length=100)


@router.post("/api/offsite/check", status_code=202)
def check_copy(body: NameIn, request: Request, s=Depends(admin), db=Depends(get_db)):
    """Bring one copy back into a temporary folder, open it and test-restore it."""
    name = _name(body.name)
    _present(db, _config(db), name)
    return _submit(db, "check", s, request, name=name)


@router.post("/api/offsite/fetch", status_code=202)
def fetch_copy(body: NameIn, request: Request, s=Depends(admin), db=Depends(get_db)):
    """Bring one copy back as a backup in this server's backups folder."""
    name = _name(body.name)
    _present(db, _config(db), name)
    fresh(request, s, "bring an off-site copy back")
    return _submit(db, "fetch", s, request, name=name)


@router.delete("/api/offsite/copies/{name}", status_code=202)
def delete_copy(name: str, request: Request, s=Depends(admin), db=Depends(get_db)):
    """Delete one copy at the storage: only while Sanguity deletes old copies (R9), never one still locked."""
    name = _name(name)
    cfg = _config(db)
    if cfg.deletes != "sanguity":
        _no(409, STORAGE_DELETES)
    row = _present(db, cfg, name)
    end = jobs.locked(db, cfg, row, dbm.now())
    if end is not None:
        _no(409, jobs.locked_said(end))
    fresh(request, s, "delete an off-site copy")
    return _submit(db, "prune", s, request, name=name)


class OffIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    delete_copies: bool = False


@router.post("/api/offsite/off")
def turn_off(body: OffIn, request: Request, s=Depends(admin), db=Depends(get_db)):
    """Stop sending copies. Keeping them keeps the sign-in and the phrase too (Q9 a), so turning on again carries on;
    deleting them is a run that deletes every copy and this install's envelopes, then turns off and forgets both
    (offsite_jobs, R10); keeping them ends what's still queued at once, said as off (no offsite.fail)."""
    _not_turning_off(db)
    cfg = _config(db)
    if body.delete_copies and cfg.deletes != "sanguity":
        _no(409, STORAGE_DELETES)
    fresh(request, s, "turn off-site copies off")
    if body.delete_copies:
        return _submit(db, "prune", s, request, params={"all": True})
    with dbm.transaction(db):
        settings.put(db, "offsite.kind", "off", by=s["id"])
        db.execute("UPDATE offsite_runs SET state='failed', message=?, finished=? WHERE state='queued'",
                   (jobs.Refused.OFF, dbm.now()))
        activity.log(db, "offsite.off", s, detail={"deleted": 0}, ip=_client_ip(request))
    settings.forget_saved()
    return _view(db)
