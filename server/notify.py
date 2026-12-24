"""Notifications, opt-in, only to the install's own notification server (#1130).

Off by default: nothing is sent until an admin sets a notification server (the install setting notify.url, a
self-hosted ntfy server's address; General → Notifications) and someone turns notifications on for a profile they can
see (notify_optins, schema 54; Settings → Notifications), for each kind:

  results   someone else's import brought new records into it (imported(), whats-new 4: an upload, records typed in, a
            document added, a Health Link, a connected source's pull, the command line's import), at most one per
            person and profile every RESULTS_QUIET
  doses     a dose is due: each time of a schedule line with Remind me on, not paused, not As needed, of a medication
            still in the records and not ended (med_reminders.py), with no dose logged for it when it's made or sent
            (typed or the phone's), in the line's own zone (the person who set it, as the calendar feed reads it), else the zone of the first person who turned them on, else the server's
  refills   a supply running low: each current medication with Remind me on under its Supply, once per day its count
            ends (supply.remind_due: from its days before the end), from 09:00 in the profile's zone (the first person
            who turned them on, else the server's) (#1667)

Each person has a topic of their own on that server (notify_topics, encrypted: "sanguity-" and 24 random url-safe
characters, unguessable), which only they subscribe to (Settings → Notifications shows its address, and Make a new
topic replaces it). Every topic is made new when the server's origin (scheme, host and port) changes (TOPICS_META
keeps the one they were made for; the change is confirmed first, saying so: confirm_url), so an admin pointing it at
a host of their own learns no topic that's used afterwards; and a person's is made new when their account's password
or second factors are reset, by an admin or themself, or they're signed out everywhere or out of every other device
(renew, from accounts.sign_out_everywhere and accounts.sign_out_others: a password change, a passkey removed, Sign out
all other devices, #1194), as their calendar feeds end then; the reply says so where its person is there to read it,
and the page asks them to subscribe again. Every topic made new so, not by its person's own Make a new topic, is
marked (notify_topics.renewed, #1558) for their Notifications card to say "subscribe to it again" (their ntfy app is
still subscribed to the old one) until its address is copied (seen) or a test reaches it. A profile's notification
goes to the topic of each person who turned that kind on for it and can still see it (a membership, the account not
disabled), once each: never to a topic someone without access reads.

What is sent carries no health details, said in one place: message() makes the only words a notification may have,
from its kind and the profile's name ("Sanguity: new records for Ben", "Sanguity: a dose is due for Ben"), and
request() the only request: POST of those words to the person's topic, with Title "Sanguity", Click the install's
public address (tapping opens Sanguity, where its person signs in to see what it is) and the access token, when one
goes to this server, as Authorization: Bearer. Nothing else: no result, no medication, no amount, no time. Except one
detail a person chooses for themself, per profile: Say which medication (refills_named, beside refills) puts the
medication's name in their running-low notification, looked up as it's sent, never stored.

Each notification is made once per person, a row of notify_sent keyed by what it's for and whose
("results:<import id>:<user>", "doses:<profile id>:<the dose's moment, Unix seconds>:<user>": #1572, two lines at
08:00 in two time zones are two doses; on the day the clocks go forward, a 02:30 that doesn't exist is the moment of
03:30, so lines at 02:30 and 03:30 then share one notification; "refills:<profile id>:<16 hex of a keyed hash of the
medication's key>:<its end day>:<user>", kept REFILL_KEEP, dropped REFILL_LATE late, and queued again while its
medication is still running low: one that failed on the next day, one dropped at the next look, #1667), so a restart
never makes it again, and one that was sent never goes twice; a dose whose
time had passed WINDOW before it was noticed (the server was stopped) isn't made at all. One thread
("sanguity-notify", beside backup_jobs.py's and sync.py's) looks every TICK seconds for doses due, then sends what's
queued, each tried TRIES times in all, BACKOFF apart; one that never goes through is logged in Install activity
(notify.fail: its kind, the tries and why, never its words or its topic). One no longer wanted (the opt-in withdrawn,
the access gone, the server taken away, the dose logged meanwhile) or a dose's an hour late is dropped.

The access token is a secret, never given to a page (only whether there is one), and sent only to the server it is
for, by scheme and host (an origin: https://ntfy.example.com, never its http:// on the same host):
  - one saved here (General → Notifications) is encrypted in meta (TOKEN_META) with the origin it was saved for;
  - the server's environment's NOTIFY_TOKEN (or NOTIFY_TOKEN_FILE, a Docker secret: #1158's opt-in), which wins, goes to the origin it was first sent to, kept in meta
    (ENV_META, with a hash of the token): a server at another origin gets none until the environment's token is
    changed, when the next origin it's sent to is the one it's kept for.
A token is letters, digits and signs (0x21-0x7e) only: one from the environment that isn't is ignored, said in the
log without its value. Every contact goes through net.py's gateway under a permit for PURPOSE (outside.py lists it
under Outside connections), to the server's host alone. https only, unless the host is on the local network
(settings.notify_url); a name sent to over http is resolved first, refused unless every address it has is a local
one, and connected to at the address checked (never looked up again).
"""
import hashlib, hmac, json, logging, os, secrets, threading, time, urllib.parse
from datetime import date, datetime, timedelta, time as Time

from . import activity, config, crypto, db as dbm, net, outside, settings, updater

log = logging.getLogger("sanguity.notify")

KINDS = ("results", "doses", "refills")
OPTIONS = {"refills_named": "refills"}   # (refill 7) a detail of a kind, for its person alone: on only beside it, off with it
TOKEN_META, ENV_META, TOKEN_ENV = "notify.token", "notify.token_env", "NOTIFY_TOKEN"
TOPICS_META = "notify.topics_origin"   # the server's origin the topics were made for
PURPOSE = "Notification server"
TITLE = "Sanguity"
TEXTS = {"results": "Sanguity: new records for {name}", "doses": "Sanguity: a dose is due for {name}",   # (#1670, decision 9) "records": an upload may bring visits or claims, not only results
         "refills": "Sanguity: a supply is running low for {name}",
         "refills_named": "Sanguity: {med} is running low for {name}",   # only for a person who ticked Say which medication
         "test": "Sanguity: a test notification. Notifications reach this topic."}
TOPIC_PREFIX = "sanguity-"
NAME_MOST = 60       # characters of the profile's name in a message
MED_MOST = 60        # characters of a medication's name in a refills_named message
TICK = 30            # seconds between looks for doses due and notifications to send
TRIES = 4            # sends of one notification in all (a running-low one: a day, _again)
BACKOFF = (60, 300, 1800)   # seconds after the first, second and third failure
WINDOW = 15 * 60     # a dose whose time passed longer ago than this when first noticed isn't sent
SENDING = 300        # seconds a notification being sent is left to the look that took it (longer than a send takes), then due again
DOSE_LATE = 3600     # a dose's notification not sent by this long after it was made is dropped
RESULTS_QUIET = 600  # (#1670, whats-new 4) seconds: a person's new-records notification for a profile isn't made again this soon
KEEP = 7 * 86400     # rows of notify_sent kept after they're done
REFILL_FROM = 9      # (refill 7) the local hour from which a supply running low is notified: no night pings
REFILL_EVERY = 3600  # seconds: a profile's supplies counted at most this often, unless its records, its day or who wants them changed
REFILL_LATE = 86400  # a running-low notification not sent by this long after it was made is dropped
REFILL_KEEP = 62 * 86400   # done running-low rows kept this long (60 days before at most, med_supply.LEAD_MOST), so none is made twice
_refills_seen = {}   # profile id -> (((records_rev, created), local day, people), when): the last count's mark
TOKEN_MOST = 500
TEST_EVERY = 10      # seconds between one person's test notifications


class SendError(Exception):
    """Why a notification didn't go through, in plain words (never what it said, its topic or a token)."""


# ---------------------------------------------------------------- the server and its token

def url():
    return settings.install_value("notify.url") or ""


def configured():
    return bool(url())


def hosts():
    u = url()
    return {net.host_of(u)} if u else set()


def origin(u=None):
    """scheme://host[:port] of the server: what a token is sent to."""
    u = url() if u is None else u
    return f"{urllib.parse.urlsplit(u).scheme.lower()}://{net.host_of(u)}" if u else ""


def clean_token(value):
    """A token as sent (stripped), or None when it can't be one: letters, digits and signs, no spaces, at most
    TOKEN_MOST."""
    value = (value or "").strip()
    if len(value) > TOKEN_MOST or any(not 0x21 <= ord(c) <= 0x7e for c in value):
        return None
    return value


_warned = set()


def _env_token():
    """The environment's token, cleaned; "" when it's unset, or isn't one (said in the log, once, without it)."""
    raw = config.managed(TOKEN_ENV)   # (#1158: NOTIFY_TOKEN, or NOTIFY_TOKEN_FILE, read at each use)
    if not raw:
        return ""
    t = clean_token(raw)
    if not t:
        if TOKEN_ENV not in _warned:
            _warned.add(TOKEN_ENV)
            log.warning("%s isn't a token Sanguity can send (letters, digits and signs, no spaces, at most %d): ignored",
                        TOKEN_ENV, TOKEN_MOST)
        return ""
    return t


def _meta(db, k):
    stored = dbm.meta_get(db, k)
    try:
        return json.loads(crypto.dec(stored)) if stored else None
    except (ValueError, crypto.KeyError_):   # (#1177) sealed with a key since removed: as none saved, set again
        log.warning("The notification server's saved %s can't be read with this install's keys; set it again.",
                    "access token" if k == TOKEN_META else "token record")
        return None


def _env_origin(db, t, claim=False):
    """The origin the environment's token t is kept for; with claim, today's server's, when it's kept for none yet (or
    for an earlier token)."""
    h = hashlib.sha256(t.encode()).hexdigest()
    kept = _meta(db, ENV_META)
    if kept and kept.get("hash") == h:
        return kept.get("origin")
    if claim and origin():
        dbm.meta_set(db, ENV_META, crypto.enc(json.dumps({"origin": origin(), "hash": h})))
        return origin()
    return None


def token_source(db):
    """Where the access token comes from: "environment", "install" or None (ntfy's topics are open). The environment's
    is "environment" while it goes to today's server (or hasn't gone anywhere yet); one saved here for another origin
    is none."""
    if (t := _env_token()):
        return "environment" if _env_origin(db, t) in (None, origin()) else "environment-elsewhere"
    s = _meta(db, TOKEN_META)
    return "install" if s and s.get("origin") == origin() else None


def token(db, claim=False):
    """The token to send to today's server, or "". claim: about to send it (the environment's is kept for this origin
    from the first time)."""
    if (t := _env_token()):
        return t if _env_origin(db, t, claim) == origin() or (not claim and _env_origin(db, t) is None) else ""
    s = _meta(db, TOKEN_META)
    return s["token"] if s and s.get("origin") == origin() and s.get("token") else ""


def set_token(db, value):
    """A new access token for today's server ("" removes it). Raises SendError for one that can't be sent in a header,
    or with no server set."""
    t = clean_token(value)
    if t is None:
        raise SendError(f"An access token is letters, digits and signs, with no spaces, at most {TOKEN_MOST}.")
    if t and not configured():
        raise SendError("Set the notification server first: the token is kept for it alone.")
    dbm.meta_set(db, TOKEN_META, crypto.enc(json.dumps({"origin": origin(), "token": t})) if t else None)


def permit(db, who=None, ip=None, actor=None):
    return net.Permit(PURPOSE, hosts, lambda host, purpose: outside.record(db, None, host, purpose, who, ip, actor))


# ---------------------------------------------------------------- each person's topic

def _follow(db):
    """Every topic made new (dropped, to be made again as each is next wanted) when the server's origin isn't the one
    they were made for."""
    now = origin()
    if not now or dbm.meta_get(db, TOPICS_META) == now:
        return
    if db.in_transaction:   # (a caller's, already holding the write lock)
        _follow_now(db, now)
    else:
        with dbm.transaction(db):   # one caller re-makes them: the next finds the origin saved
            _follow_now(db, now)


def _follow_now(db, now):
    was = dbm.meta_get(db, TOPICS_META)   # (again, under the write lock)
    if was == now:
        return
    if was is not None:   # each made again now, marked (#1558): it was dropped, unsaid, to be made as next wanted
        for (uid,) in db.execute("SELECT user_id FROM notify_topics").fetchall():
            _put(db, uid, dbm.now())
    dbm.meta_set(db, TOPICS_META, now)


def topics_made_new(db, value):
    """How many topics a change of the server to value would make new (0: the same origin, or none to make new)."""
    now, was = origin(value or ""), dbm.meta_get(db, TOPICS_META)
    if not now or was is None or now == was:
        return 0
    return db.execute("SELECT COUNT(*) FROM notify_topics").fetchone()[0]


def confirm_url(db, before, after, request=None, s=None):
    """(routes_settings._confirmed) A change of the server to another origin, with topics made: asked first, saying
    each is made new."""
    n = topics_made_new(db, after)
    if not n:
        return None
    return {"count": n, "title": "Change the notification server?", "action": "Change it",
            "message": f"Another server makes every person's topic new: {'the person' if n == 1 else f'the {n} people'} "
                       "with one see its new address under Settings → You → Notifications, and subscribe to it again; nothing "
                       "more goes to the old ones."}


settings.get_def("notify.url").confirm = confirm_url


def renew(db, uid):
    """This person's topic made new, if they have one (their password or second factors reset, signed out
    everywhere, or out of every other device): whoever had the old address learns nothing more from it; marked for
    their Notifications card (#1558). -> whether there was one (now new)"""
    if db.execute("SELECT 1 FROM notify_topics WHERE user_id=?", (uid,)).fetchone():
        _follow(db)
        _put(db, uid, dbm.now())
        return True
    return False


def renewed(db, uid):
    """Whether this person's topic was made new along with another change (not by Make a new topic), and not copied or tested since (#1558)."""
    r = db.execute("SELECT renewed FROM notify_topics WHERE user_id=?", (uid,)).fetchone()
    return bool(r and r[0] is not None)


def seen(db, uid):
    """This person's topic's mark taken off (#1558): its address copied, or a test sent to it."""
    db.execute("UPDATE notify_topics SET renewed=NULL WHERE user_id=? AND renewed IS NOT NULL", (uid,))


def topic(db, uid, make=True):
    """This person's topic (made the first time, with make), or None."""
    _follow(db)
    r = db.execute("SELECT topic FROM notify_topics WHERE user_id=?", (uid,)).fetchone()
    if r:
        return crypto.dec(r["topic"])
    return new_topic(db, uid) if make else None


def new_topic(db, uid):
    """A new topic for this person, in place of the one they had: notifications stop reaching the old one."""
    _follow(db)
    return _put(db, uid)


def _put(db, uid, renewed=None):
    """A new topic saved for this person (renewed: when, if made new along with another change, #1558) -> the topic"""
    t = TOPIC_PREFIX + secrets.token_urlsafe(18)
    db.execute("""INSERT INTO notify_topics(user_id, topic, created, renewed) VALUES(?, ?, ?, ?)
                  ON CONFLICT(user_id) DO UPDATE SET topic=excluded.topic, created=excluded.created, renewed=excluded.renewed""",
               (uid, crypto.enc(t), dbm.now(), renewed))
    return t


def topic_url(t):
    return url().rstrip("/") + "/" + t if url() else None


# ---------------------------------------------------------------- the only words, and the only request

def name_said(name):
    """A profile's name as a notification says it."""
    return " ".join(str(name or "").split())[:NAME_MOST] or "a profile"


def message(kind, name=None, med=None):
    """What a notification says: one of TEXTS, with the profile's name and nothing else; for refills_named alone (a
    person who ticked Say which medication) the medication's name too, cleaned and cut (none left: refills' words)."""
    if kind not in TEXTS:
        raise ValueError(f"no notification of kind {kind!r}")
    if med is not None and kind != "refills_named":
        raise ValueError("only Say which medication's words name a medication")
    name = name_said(name)
    if kind == "refills_named":
        from . import supply
        med = supply.clean_name(med)[:MED_MOST].strip()
        return TEXTS[kind].format(med=med, name=name) if med else TEXTS["refills"].format(name=name)
    return TEXTS[kind].format(name=name)


def request(db, kind, name=None, claim=False, med=None):
    """(body, headers) of the POST to a topic: message() and the headers ntfy reads, no more."""
    headers = {"Title": TITLE, "Content-Type": "text/plain; charset=utf-8"}
    if (click := config.public_address()):
        headers["Click"] = click
    if (t := token(db, claim)):
        headers["Authorization"] = "Bearer " + t
    return message(kind, name, med).encode("utf-8"), headers


def _local_only(p, u):
    """An http:// server: the address to connect to, every address its name has checked to be on the local network
    (None for an address written as one: settings.notify_url checked it). Raises SendError."""
    import ipaddress
    host = urllib.parse.urlsplit(u).hostname or ""
    try:
        ipaddress.ip_address(host.split("%")[0])
        return None
    except ValueError:
        pass
    try:
        ips = net.resolve(p, u)
    except net.Errors as e:
        raise SendError(f"The notification server couldn't be reached: {net.why(e)}.") from None
    if not ips or not all(settings.local_address(ipaddress.ip_address(i.split("%")[0])) for i in ips):
        raise SendError(f"{host} isn't on the local network, so it would be sent unencrypted over the internet: use https://.")
    return ips[0]


def send(db, kind, uid, name=None, p=None, med=None):
    """Send one notification to this person's topic now. Raises SendError."""
    u = url()
    if not u:
        raise SendError("No notification server is set.")
    t = topic(db, uid)
    p = p or permit(db)
    body, headers = request(db, kind, name, claim=True, med=med)
    full = topic_url(t)
    path = urllib.parse.urlsplit(full).path
    try:
        ip = _local_only(p, u) if urllib.parse.urlsplit(u).scheme == "http" else None
        conn = net.connection(p, full, timeout=config.setting("NOTIFY_TIMEOUT"), ip=ip)   # (#1158)
        try:
            conn.request("POST", path, body, headers)
            r = conn.getresponse()
            r.read(4096)
        finally:
            conn.close()
    except net.Refused as e:
        raise SendError(str(e)) from None
    except net.Errors as e:
        raise SendError(f"The notification server couldn't be reached: {net.why(e)}.") from None
    except (ValueError, UnicodeError):   # a header http.client won't send: said without it (it may be a token)
        raise SendError("The request couldn't be made: a header held something that can't be sent.") from None
    if r.status in (401, 403):
        raise SendError(f"The notification server refused the access token (it answered {r.status}).")
    if not 200 <= r.status < 300:
        raise SendError(f"The notification server answered {r.status}.")


_tested = {}


def test(db, who, ip=None):
    """A test notification to this person's own topic, sent now (logged as notify.test). Raises SendError."""
    now = time.monotonic()
    if now - _tested.get(who["id"], -TEST_EVERY) < TEST_EVERY:
        raise SendError("A test was just sent: wait a few seconds.")
    _tested[who["id"]] = now
    topic(db, who["id"])
    try:
        send(db, "test", who["id"], p=permit(db, who, ip))
    except SendError as e:
        activity.log(db, "notify.test", who, None, {"ok": False, "why": str(e)}, ip)
        raise
    seen(db, who["id"])   # it reached the topic: subscribed to, or about to be (#1558)
    activity.log(db, "notify.test", who, None, {"ok": True}, ip)
    return {"ok": True, "host": next(iter(hosts()), None)}


# ---------------------------------------------------------------- who wants which

_WANTED = """SELECT {what} FROM notify_optins o JOIN memberships m ON m.user_id = o.user_id AND m.profile_id = o.profile_id
             JOIN users u ON u.id = o.user_id WHERE o.profile_id=? AND o.kind=? AND u.disabled=0"""


def wanting(db, pid, kind):
    """The people who turned this kind on for the profile and can still see it."""
    return [r[0] for r in db.execute(_WANTED.format(what="o.user_id") + " ORDER BY o.user_id", (pid, kind))]


def wants(db, uid, pid, kind):
    return db.execute(_WANTED.format(what="1") + " AND o.user_id=?", (pid, kind, uid)).fetchone() is not None


def drop_without_access(db):
    """(#1571) The opt-ins of people no longer members of their profile, or whose account is disabled, end for good, as
    their calendar feeds do: they can't see or turn them off, and the profile shared with them again (or the account
    enabled) mustn't send to their topic before they choose it again. Called with the other things lost access ends
    (accounts.end_lost_access). Returns how many."""
    return db.execute("""DELETE FROM notify_optins WHERE NOT EXISTS (SELECT 1 FROM memberships m
                         WHERE m.user_id = notify_optins.user_id AND m.profile_id = notify_optins.profile_id)
                         OR EXISTS (SELECT 1 FROM users u WHERE u.id = notify_optins.user_id AND u.disabled = 1)""").rowcount


def choices(db, uid):
    """The profiles this person can see, each with the kinds and options they turned on:
    [{"id", "name", "results", "doses", "refills", "refills_named"}]."""
    on = {}
    for r in db.execute("SELECT profile_id, kind FROM notify_optins WHERE user_id=?", (uid,)):
        on.setdefault(r["profile_id"], set()).add(r["kind"])
    return [{"id": r["id"], "name": r["name"], **{k: k in on.get(r["id"], ()) for k in (*KINDS, *OPTIONS)}}
            for r in db.execute("""SELECT p.id, p.name FROM memberships m JOIN profiles p ON p.id = m.profile_id
                                   WHERE m.user_id=? ORDER BY p.name COLLATE NOCASE, p.id""", (uid,))]


def choose(db, uid, pid, kind, on):
    """Turn a kind, or an option of one (OPTIONS), on or off for a profile (the person's topic made, the first time); an
    option only while its kind is on (ValueError), and off with it. True when that changed something."""
    if kind not in KINDS and kind not in OPTIONS:
        raise ValueError(kind)
    if on:
        if kind in OPTIONS and not wants(db, uid, pid, OPTIONS[kind]):
            raise ValueError(f"{kind} needs {OPTIONS[kind]}")
        topic(db, uid)
        return db.execute("INSERT OR IGNORE INTO notify_optins(user_id, profile_id, kind, created) VALUES(?, ?, ?, ?)",
                          (uid, pid, kind, dbm.now())).rowcount > 0
    with_it = [kind, *(o for o, k in OPTIONS.items() if k == kind)]
    return db.execute(f"DELETE FROM notify_optins WHERE user_id=? AND profile_id=? AND kind IN ({','.join('?' * len(with_it))})",
                      (uid, pid, *with_it)).rowcount > 0


# ---------------------------------------------------------------- making them

def _make(db, key, uid, pid, kind):
    return db.execute("INSERT OR IGNORE INTO notify_sent(key, user_id, profile_id, kind, next_at, created) VALUES(?, ?, ?, ?, ?, ?)",
                      (key, uid, pid, kind, dbm.now(), dbm.now())).rowcount > 0


def _again(db, key, now, today):
    """(#1667) Queue a running-low notification that never went through again, its medication still running low: one that
    failed (the notification server down) once a day, from the day after (made before today, the moment the profile's
    day began); one dropped before it went (Running low turned off and on again, the server's address cleared and set) at
    once. One queued or sent is left as it is: sent is for good. Returns whether it was."""
    return db.execute("""UPDATE notify_sent SET state='queued', tries=0, next_at=?, created=?
                         WHERE key=? AND (state='dropped' OR (state='failed' AND created<?))""",
                      (int(now), int(now), key, today)).rowcount > 0


def new_results(db, pid, import_id, besides=()):
    """Import import_id brought new records into pid: a notification for each person who wants them, less those in
    besides (who brought it, imported()) and anyone with one of pid's made in the last RESULTS_QUIET, still to send or
    sent (an upload in three files, or a pull and a typed result, is one: #1670). Inside the import's transaction (one
    rolled back makes none), and the thread woken once it's saved."""
    if not configured():
        return
    since = dbm.now() - RESULTS_QUIET
    made = [_make(db, f"results:{int(import_id)}:{uid}", uid, pid, "results") for uid in wanting(db, pid, "results")
            if uid not in besides and not _recent(db, uid, pid, since)]
    if any(made):
        dbm.after_commit(db, wake)


def _recent(db, uid, pid, since):
    """Whether this person has a new-records notification of pid made after since, queued or sent (a failed or dropped one
    holds nothing back)."""
    return db.execute("""SELECT 1 FROM notify_sent WHERE user_id=? AND profile_id=? AND kind='results'
                         AND state IN ('queued', 'sent') AND created>?""", (uid, pid, since)).fetchone() is not None


def imported(db, pid, import_id):
    """(#1670, whats-new 4) An import was just saved into pid: call it in that import's transaction, once its job (if it
    has one) has its import_id. Its new-records notification goes to everyone who wants it but whoever brought it, by
    What's new's own rule (whats_new.brought): none for the setup build's rebuild or an import of nothing."""
    from . import whats_new
    by = whats_new.brought(db, pid, import_id)
    if by is not None:
        new_results(db, pid, import_id, besides=by)


def _zone(db, r, pid, kind="doses"):
    from . import med_reminders
    z = med_reminders._zone(r.get("tz"))
    if z is not None:
        return z
    first = db.execute(_WANTED.format(what="o.user_id") + " ORDER BY o.created LIMIT 1", (pid, kind)).fetchone()
    if first:
        return med_reminders._zone(settings.effective(db, None, first[0])["dates.timeZone"][0])
    return None


def _at(day, hm, zone):
    """The moment a dose's wall-clock time is, on day, in zone (None: the server's). The phone's reminders use it too
    (phone_reminders.py), as they do reminds, times_on and message."""
    h, m = (int(x) for x in hm.split(":"))
    local = datetime.combine(day, Time(h, m))
    return (local.replace(tzinfo=zone) if zone is not None else local).timestamp()


def reminds(r):
    """Whether a schedule line (med_reminders.listing's) has doses to remind of: Remind me on, not paused, not As needed."""
    return bool(r["on"] and not r["paused"] and not r["asneeded"] and r["times"] and r["from"])


def times_on(r, day, m=None):
    """The times "HH:MM" a line gives on day, one as often as the line has it; m, its medication from the records: none once they say it stopped, nor on a day
    between the times it was taken (#1161), nor before it starts (#1412), nor once the listing it was set by stopped
    (med_reminders.stopped_on)."""
    from . import med_log, medications
    of = (m.get("stop"), medications.gaps(m), m.get("start"), m.get("ended"), m.get("ended_by")) if m else ()
    return [at for at, _ in med_log.scheduled([r], day, *of)]


def _dose_times(db, pid, since, until):
    """[(line, day, "HH:MM", its moment)] of the profile's lines that remind, whose time is from since to until."""
    from . import med_reminders
    out = []
    for r in med_reminders.listing(db, pid):
        if not reminds(r):
            continue
        zone = _zone(db, r, pid)
        today = (datetime.fromtimestamp(until, zone) if zone is not None else datetime.fromtimestamp(until)).date()
        for day in (today - timedelta(days=1), today):
            for hm in sorted(set(times_on(r, day))):
                at = _at(day, hm, zone)
                if since <= at <= until:
                    out.append((r, day, hm, at))
    return out


DOSE_AHEAD = 5 * 60   # a dose is logged once it has happened: one timed longer than this after it was logged says another day's
DOSE_TWICE = 15 * 60  # the phone's dose this near a typed one, or the moment that was logged, may be the same one


def _nearest(x, times, late):
    """The one of times (moments) that a dose taken at x, logged for none by name, is surely for, or None: within
    med_log.WINDOW of it and nearer than any other, a time still to come only when it's within SOON, whatever else is
    near, never for one said to be late. (Today, med_log.match, lists one taken earlier as the time to come's when none
    has come: likely, not sure.)"""
    from . import med_log
    near = sorted((abs(t - x), t) for t in set(times) if abs(t - x) <= med_log.WINDOW * 60 and not (late and t > x))
    if not near or len(near) > 1 and near[0][0] == near[1][0]:
        return None
    gap, t = near[0]
    return None if t > x and gap > med_log.SOON * 60 else t


def _stands_for(d, x, z, times):
    """The moment of times (_logged_for's) that a dose typed in, taken at x on the clock z, is surely for, or None. The phone app
    asks it too, of a dose logged in another time zone for no time of the schedule (phone_zones.py)."""
    from . import med_log
    said = [t for t in (d.get("at"), d.get("changed")) if t is not None]   # when it was logged, and last put right
    if d.get("asneeded") or said and x > max(said) + DOSE_AHEAD:
        return None
    if not d.get("slot"):
        return _nearest(x, [t[0] for t in times], d["status"] == "late")
    # logged for a time of the schedule: that time, on that line's day; from another clock, where the evening's before may be
    # on the next day there, one at most WINDOW ahead (none said to be late)
    named = [t for t in times if t[1] == d["slot"] and t[2] == datetime.fromtimestamp(x, t[3]).date()
             and not (t[3] is not z and t[0] > x + (0 if d["status"] == "late" else med_log.WINDOW * 60))]
    named = [t for t in named if t[4] == d.get("tz")] or named
    return named[0][0] if len({t[0] for t in named}) == 1 else None


def _logged_for(typed, sent, times, at, zone):
    """Whether the dose at the moment at is surely logged already: as many typed for it, or sent by the phone, as are
    scheduled then. In doubt it isn't: the reminder goes out. times: the medication's scheduled doses of the days
    around [(moment, "HH:MM", day, zone, the zone's name)]; typed: its doses logged; sent: the phone's; zone: the
    clock of a dose that says none. All are compared as moments, whatever clock each was written by. One logged As
    needed is for none of them, and the phone's may be the same one."""
    from . import med_reminders
    moments, known, mine = [t[0] for t in times], [], 0
    for d in typed:
        z = med_reminders._zone(d.get("tz")) or zone
        try:
            x = _at(date.fromisoformat(d["t"][:10]), d["t"][11:16], z)
        except (ValueError, OverflowError, OSError):
            continue
        found = _stands_for(d, x, z, times)
        known.append((found, [x, *(t for t in (d.get("at"), d.get("changed")) if t is not None)]))
        mine += found == at
    theirs = 0
    for d in sent:
        x = _at(date.fromisoformat(d["t"][:10]), d["t"][11:16], zone)
        if _nearest(x, moments, False) == at and not any(
                found != at and any(abs(x - t) <= DOSE_TWICE for t in when) for found, when in known):
            theirs += 1
    return max(mine, theirs) >= moments.count(at)


def _open_doses(db, pid, due):
    """Those of due (_dose_times') still to say: of a medication still in the records, not ended by the day they say it
    stopped, nor after Stopped taking was pressed on it (#1161: nor on a day between the times it was taken; #1412: nor before it starts), and not
    surely logged already (_logged_for), typed or by the phone: another carer would give it again."""
    from . import med_log, med_reminders
    if not due:
        return []
    meds, lines, typed, out = med_reminders.current(db, pid), med_reminders.listing(db, pid), med_log.listing(db, pid), []
    of = med_log.phone_med(meds.values())
    for r, day, hm, at in due:
        m, zone = meds.get(r["med"]), _zone(db, r, pid)
        if not m or m.get("held") or hm not in times_on(r, day, m):
            continue
        pressed = med_reminders.stopped_at(m)
        if pressed is not None and at > pressed:   # Stopped taking pressed earlier that day
            continue
        times, near = [], {(day + timedelta(days=n)).isoformat() for n in range(-2, 3)}
        for x in lines:
            if x["med"] == r["med"]:
                z = _zone(db, x, pid)
                times += [(_at(d, t, z), t, d, z, x["tz"]) for d in (day + timedelta(days=n) for n in range(-2, 3))
                          for t in times_on(x, d, m)]
        if not _logged_for([d for d in typed if d["med"] == r["med"]],
                           [d for d in med_log.sent(db, pid, zone) if d["t"][:10] in near and of(d["name"], d["t"][:10]) == r["med"]
                            and med_log.told(m, d["name"])], times, at, zone):
            out.append((r, day, hm, at))
    return out


def due_doses(db, now=None):
    """Make the notifications of the doses due now, and not logged: for each person who wants them, a time that passed
    less than WINDOW ago and after they turned them on. Returns how many were made."""
    if not configured():
        return 0
    now, made = now or time.time(), 0
    for (pid,) in db.execute("SELECT DISTINCT profile_id FROM notify_optins WHERE kind='doses'").fetchall():
        people = {r[0]: r[1] for r in db.execute(_WANTED.format(what="o.user_id, o.created"), (pid, "doses"))}
        if not people:
            continue
        key = lambda at, uid: f"doses:{pid}:{int(at)}:{uid}"   # noqa: E731
        # those someone is still to be told of, so the records are read only when there's one
        try:
            due = _open_doses(db, pid, [
                x for x in _dose_times(db, pid, max(min(people.values()), now - WINDOW), now)
                if any(x[3] >= created and not db.execute("SELECT 1 FROM notify_sent WHERE key=?", (key(x[3], uid),)).fetchone()
                       for uid, created in people.items())])
        except Exception as e:   # weakened: its type alone; the other profiles, and the sends, go on (as due_refills)
            log.error("the doses due for a profile: %s", type(e).__name__)
            continue
        for r, day, hm, at in due:
            for uid, created in people.items():
                if at >= created and not _made_before(db, pid, day, hm, uid, at) and _make(db, key(at, uid), uid, pid, "doses"):
                    made += 1
    return made


def _still_due(db, r):
    """Whether a dose's notification is still to be sent: one of the doses at its moment not logged since it was made (a
    retry goes minutes after), nor its line changed. One made before 0.3.4, keyed by its clock time, is sent as it was."""
    key = r["key"].split(":")
    if len(key) != 4 or not key[2].isdigit():
        return True
    try:
        return bool(_open_doses(db, r["profile_id"], _dose_times(db, r["profile_id"], int(key[2]), int(key[2]))))
    except Exception as e:   # weakened: its type alone; it goes, and the rows after it go too
        log.error("a dose's notification: %s", type(e).__name__)
        return True


def _made_before(db, pid, day, hm, uid, at):
    """(#1572) Whether this dose was made before 0.3.4, under its key of then (its day and clock time), after its
    moment: within WINDOW of an upgrade, so not made again under the new key. One made for another zone's line at the
    same clock time was made before this one's moment."""
    old = f"doses:{pid}:{day.isoformat()}:{hm}:{uid}"
    return db.execute("SELECT 1 FROM notify_sent WHERE key=? AND created>=?", (old, int(at))).fetchone() is not None


def _refill_tag(db, key):
    """(refill 7) What a running-low key holds for a medication: 16 hex of a keyed hash of its key (the calendar's UID
    secret), never its name."""
    from . import calendar
    return hmac.new(calendar._uid_secret(db), str(key).encode("utf-8"), hashlib.sha256).hexdigest()[:16]


def due_refills(db, now=None):
    """(#1667, refill 7) Make the running-low notifications due: for each profile someone turned Running low on for,
    from REFILL_FROM in its zone (the first such person's, else the server's), each current medication with Remind me
    on whose reminder's day is today (supply.remind_due: from its days before the end to the end), once per end day for
    each person who wants them and can see it; one that didn't go through is queued again (_again). Counted at most
    every REFILL_EVERY a profile unless its records, its day or its people changed. Returns how many were made or
    queued again."""
    from . import supply
    if not configured():
        return 0
    now, made = now or time.time(), 0
    for (pid,) in db.execute("SELECT DISTINCT profile_id FROM notify_optins WHERE kind='refills'").fetchall():
        people = wanting(db, pid, "refills")
        if not people:
            continue
        zone = _zone(db, {}, pid, "refills")
        local = datetime.fromtimestamp(now, zone) if zone is not None else datetime.fromtimestamp(now)
        if local.hour < REFILL_FROM:
            continue
        rev = db.execute("SELECT records_rev, created FROM profiles WHERE id=?", (pid,)).fetchone()
        mark = (tuple(rev) if rev else None, local.date().isoformat(), tuple(people))
        seen = _refills_seen.get(pid)
        if seen and seen[0] == mark and now - seen[1] < REFILL_EVERY:
            continue
        _refills_seen[pid] = (mark, now)
        try:
            due = supply.remind_due(db, pid, local.date())
        except Exception as e:   # weakened: its type alone; the other profiles, and the sends, go on
            log.error("running low for a profile: %s", type(e).__name__)
            continue
        for e in due:
            tag = _refill_tag(db, e["key"])
            for uid in people:
                key = f"refills:{pid}:{tag}:{e['end']}:{uid}"
                made += _make(db, key, uid, pid, "refills") or _again(db, key, now, _at(local.date(), "00:00", zone))
    return made


def _refill_med(db, r):
    """(refill 7, Say which medication) The name, as the page shows it, of the current medication a running-low row is
    for (found by its key's tag), or None (renamed, stopped: the generic words)."""
    from . import med_reminders
    tag = r["key"].split(":")[2]
    return next((m.get("name") for k, m in med_reminders.current(db, r["profile_id"]).items()
                 if m.get("current") and _refill_tag(db, k) == tag), None)


# ---------------------------------------------------------------- sending them

def _still_wanted(db, r, now):
    if r["profile_id"] is None or not wants(db, r["user_id"], r["profile_id"], r["kind"]):
        return False
    return not ((r["kind"] == "doses" and (now - r["created"] > DOSE_LATE or not _still_due(db, r)))
                or (r["kind"] == "refills" and now - r["created"] > REFILL_LATE))


def run_queued(db, now=None):
    """Send what's due; returns how many went through. Each is taken first (its next try moved SENDING on), so two looks
    at once send it once, and one sent stays sent whatever another look makes of it after (#1667)."""
    now = now or dbm.now()
    if not configured():
        if db.execute("UPDATE notify_sent SET state='dropped' WHERE state='queued'").rowcount:
            _refills_seen.clear()   # (#1667) counted again as soon as there's a server, not an hour after the last count
        return 0
    p, sent = permit(db, actor=activity.NOTIFICATIONS), 0
    for r in db.execute("SELECT * FROM notify_sent WHERE state='queued' AND next_at<=? ORDER BY id LIMIT 50", (now,)).fetchall():
        if db.execute("UPDATE notify_sent SET next_at=? WHERE id=? AND state='queued' AND next_at=?",
                      (max(now, dbm.now()) + SENDING, r["id"], r["next_at"])).rowcount != 1:
            continue   # another look has it
        if not _still_wanted(db, r, now):
            db.execute("UPDATE notify_sent SET state='dropped' WHERE id=? AND state='queued'", (r["id"],))
            if r["kind"] == "refills":
                _refills_seen.pop(r["profile_id"], None)   # (#1667) wanted again: counted at the next look
            continue
        name = (db.execute("SELECT name FROM profiles WHERE id=?", (r["profile_id"],)).fetchone() or {"name": ""})["name"]
        kind, med = r["kind"], None
        if kind == "refills" and wants(db, r["user_id"], r["profile_id"], "refills_named"):
            try:
                kind, med = "refills_named", _refill_med(db, r)
            except Exception as e:   # weakened: its type alone; it goes with the generic words, and the rows after it go too (#1670)
                log.error("a running-low notification's medication: %s", type(e).__name__)
        try:
            send(db, kind, r["user_id"], name, p, med=med)
        except SendError as e:
            tries = r["tries"] + 1
            if tries >= TRIES:
                db.execute("UPDATE notify_sent SET state='failed', tries=? WHERE id=? AND state='queued'", (tries, r["id"]))
                activity.log(db, "notify.fail", None, None, {"kind": r["kind"], "tries": tries, "why": str(e)},
                             actor=activity.NOTIFICATIONS)
            else:
                db.execute("UPDATE notify_sent SET tries=?, next_at=? WHERE id=? AND state='queued'",
                           (tries, now + BACKOFF[tries - 1], r["id"]))
            log.warning("a notification (%s) didn't go through, try %d of %d (why: Install activity)", r["kind"], tries, TRIES)
            continue
        db.execute("UPDATE notify_sent SET state='sent', tries=tries+1, sent=? WHERE id=?", (now, r["id"]))
        sent += 1
    db.execute("DELETE FROM notify_sent WHERE state<>'queued' AND created<? AND (kind<>'refills' OR created<?)",
               (now - KEEP, now - REFILL_KEEP))
    return sent


_thread, _stop, _wake = None, threading.Event(), threading.Event()


def wake():
    _wake.set()


def start():
    global _thread
    _stop.clear()
    _thread = threading.Thread(target=_loop, name="sanguity-notify", daemon=True)
    _thread.start()


def stop(timeout=5):
    global _thread
    _stop.set()
    _wake.set()
    if _thread is not None:
        _thread.join(timeout)
    _thread = None


@updater.pauses("notifications")   # (F7, #1598) none while an update's freeze is on: a dose due meanwhile may be missed
def tick():
    db = dbm.connect()
    try:
        due_doses(db)
        due_refills(db)
        run_queued(db)
    finally:
        db.close()


def _loop():
    while not _stop.is_set():
        try:
            tick()
        except Exception as e:   # (its type alone: what it says could quote a header, a topic or a token)
            log.error("notifications: %s", type(e).__name__)
        _wake.wait(TICK)
        _wake.clear()
