"""Reminders as a calendar feed (#51): a private iCalendar (RFC 5545) address per person and profile, which their own
calendar app fetches every few hours. Sanguity sends nothing and contacts no one; the calendar app asks.

A calendar app can't sign in, so the address carries the only credential: a random token (security.new_token, 256
bits), of which only the SHA-256 is stored (calendar_feeds.token_hash), like a session cookie's. The token is shown
once, when the feed is made or rotated. Each feed belongs to one person on one profile, and works only while that
person can still view the profile (role and account checked at every fetch): removing someone's access, or
disabling their account, deletes their feed, so giving the access back doesn't bring the old address back (#590). So
do Sign out everywhere else, an admin's password reset and a sign-in with a recovery code: each may follow a lost
phone, whose calendar app has the address (drop_for); and changing one's own password or removing a passkey (#597, the
owner's decision), which the account page says beforehand, with how many (count_for).

What a feed holds:
  appointments   the records' `upcoming` list (imported or typed in), from today on
  expected labs  a guess, for a panel drawn at a steady rhythm (DRAWS_MIN draws or more, the recent gaps within
                 RHYTHM_SPREAD of each other): the next draw one usual gap after the last, as a tentative all-day
                 event, "expected, not scheduled". Never a time of day: the records don't know one.
  follow-ups (#1138, followups.py)  the person's own, not done, on the day they noted, all day: "Sanguity follow-up"
                 and nothing more unless they chose to show that one's words and the feed's detail is full
  records requests (#1133, rec_requests.py)  waiting or extended, on the response date of the rule picked, all day:
                 "Sanguity records request" unless the person chose to show that one's words, in a full feed
  appeals of claims and disputes of bills (#1673, appeals.py)  each one drafting or sent, or decided with a next
                 level not here yet, on its next date (File by, Decision due by, the next level's), all day:
                 "Sanguity appeal" unless the person chose to show its words (what the date is, who the claim or the
                 bill was from), in a full feed
                 Show is each person's own choice for their own feed (#1194, words_for): theirs alone shows the
                 words, and only while it's full (#1570); every other member's, and a minimal one, says only the
                 generic words
  medication reminders (#162, med_reminders.py)  each time of day of each schedule line with Remind me on (#1094),
                 with its amounts in the full wording, as a recurring event (RRULE) in the line's own time zone (TZID, with a VTIMEZONE), ending on its until day or the day
                 the records say the medication stopped; listed while the feed's "meds" is on (the default)
  supplies running low (#1667, supply.py)  each current medication whose supply has Remind me on (set on its Supply
                 by owners and editors) and whose count ends today or later, all day, its days before the end (or
                 today once they've begun): "Sanguity refill", and only in a full feed "Supply: <its name>, counted to
                 <the end day>"; never a dose, an amount or an instruction; listed while the feed's "meds" is on

A calendar may sync to a phone vendor's cloud, so how much it says is the person's choice, per feed:
  minimal (the default)   "Appointment" / "Labs expected" / "Medication" / "Sanguity refill", the time, and a link
                          back to the app
  full                    the record's title, where, with whom, which panels, and the source it came from; a
                          medication's name, the amount at each time, its instructions as the records list them, and
                          the day its supply count ends
Neither ever carries results, diagnoses or procedures. Fetched through the sharing port (#1339), the link back is
the public address's, or there's none, and the descriptions name no address.

Each event's UID is a keyed hash of the profile and the record (its source key, or its date, title and place:
visitprep.ident, which visit prep keys its preps by), so a calendar app replaces an event on the next fetch rather
than adding a copy, and the UID tells nothing.
Times: the records hold local times with no zone. The feed is made with the zone of the browser that set it up
(calendar_feeds.tz) and sends UTC; if this server doesn't know that zone, local "floating" times (RFC 5545 3.3.5),
which calendar apps show as written, with X-WR-TIMEZONE naming the zone. A time an import gave with Z or an offset is
that instant, written in UTC even when the feed's zone isn't known here. The feed's "today" (from which appointments
are listed, expected labs kept and medication reminders begun) and the day a time with Z or an offset falls on are the
person's own time zone setting's, as the pages' Up next has it, else the feed's zone (#1280, day_zone).
"""
import contextlib, contextvars, hashlib, hmac, re
from datetime import date, datetime, timedelta, timezone

from . import bidi, clock, db as dbm, security as sec

DETAILS = ("minimal", "full")
DRAWS_MIN = 4               # draws of a panel before a rhythm is guessed (three gaps)
GAP_MIN, GAP_MAX = 21, 400  # days: a rhythm from three weeks to about a year
RHYTHM_SPREAD = 0.25        # each recent gap within 25% of their median
OVERDUE_KEEP = 0.5          # an expected draw stays listed until half a gap past due, then the rhythm is taken as over
AHEAD_DAYS = 400            # appointments further ahead than this are left out
APPOINTMENT_MINUTES = 60    # an appointment with a time and no end
# (#1214, #1217) the days a date typed for a follow-up, a records request, a schedule line or a plan year may be, as
# hand entry and the tax year have them: a year like 0001 or 9999 was kept, and what's worked out from it (a response
# date, a plan year's end, a feed's next day) went past the calendar's last day, so the profile's records answered 500
FIRST_DAY, LAST_DAY = date(1900, 1, 1), date(2200, 12, 31)
WITHIN = "from 1900 to 2200"
FETCH_NOTE_SECONDS = 60     # last_fetched is written at most this often


class FeedThrottle(sec.Throttle):
    """The sign-in throttle's rules, for feed fetches: wrong tokens per address (bad:), and every fetch per feed
    (feed:), so a leaked address can't be hammered. A calendar app asks every 15 minutes to a few hours."""
    FREE = {"bad": 10, "feed": 30}


throttle = FeedThrottle()


# ---------------------------------------------------------------- feeds and their tokens

def _row(r):
    return None if r is None else {"id": r["id"], "details": r["details"], "labs": bool(r["labs"]), "meds": bool(r["meds"]), "tz": r["tz"],
                                   "created": r["created"], "rotated": r["rotated"], "last_fetched": r["last_fetched"],
                                   "internet": bool(r["internet"])}   # (#1339) may be fetched through the sharing port


def mine(db, pid, uid):
    return _row(db.execute("SELECT * FROM calendar_feeds WHERE profile_id=? AND user_id=?", (pid, uid)).fetchone())


def everyone(db, pid):
    """Every feed of the profile, with whose it is (for its owners)."""
    return [{**_row(r), "user_id": r["user_id"], "username": r["username"]} for r in db.execute(
        """SELECT f.*, u.username FROM calendar_feeds f JOIN users u ON u.id = f.user_id
           WHERE f.profile_id=? ORDER BY f.created""", (pid,))]


def _tz(tz):
    tz = (tz or "").strip()
    return tz if re.fullmatch(r"[A-Za-z0-9_+\-/]{1,64}", tz) else None


def create(db, pid, uid, details="minimal", labs=True, tz=None, meds=True, internet=False):
    """A new feed; returns its token, the only time it exists outside the calendar app. One per person and profile.
    internet (#1339): it may be fetched through the sharing port."""
    token = sec.new_token()
    db.execute("""INSERT INTO calendar_feeds(profile_id, user_id, token_hash, details, labs, tz, created, meds, internet)
                  VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?)""", (pid, uid, sec.token_hash(token), details, int(bool(labs)), _tz(tz),
                                                      dbm.now(), int(bool(meds)), int(bool(internet))))
    return token


def rotate(db, pid, uid, internet=None):
    """A new token for the person's feed; the old address stops working at once. None if they have no feed. internet
    (#1339): marked for the sharing port or not; None keeps the feed's own."""
    token = sec.new_token()
    mark, more = (", internet=?", [int(bool(internet))]) if internet is not None else ("", [])
    n = db.execute(f"UPDATE calendar_feeds SET token_hash=?, rotated=?, last_fetched=NULL{mark} WHERE profile_id=? AND user_id=?",
                   (sec.token_hash(token), dbm.now(), *more, pid, uid)).rowcount
    return token if n else None


def change(db, pid, uid, details=None, labs=None, tz=None, meds=None, internet=None):
    sets, args = [], []
    if internet is not None:   # (#1339) marked for the sharing port or not
        sets, args = sets + ["internet=?"], args + [int(bool(internet))]
    if meds is not None:   # medication reminders (#162)
        sets, args = sets + ["meds=?"], args + [int(bool(meds))]
    if details is not None:
        sets, args = sets + ["details=?"], args + [details]
    if labs is not None:
        sets, args = sets + ["labs=?"], args + [int(bool(labs))]
    if tz is not None:
        sets, args = sets + ["tz=?"], args + [_tz(tz)]
    if not sets:
        return bool(mine(db, pid, uid))
    return db.execute(f"UPDATE calendar_feeds SET {', '.join(sets)} WHERE profile_id=? AND user_id=?",
                      (*args, pid, uid)).rowcount > 0


def revoke(db, pid, feed_id=None, uid=None):
    """Remove a feed (by id, or the person's own); returns whose it was ({"user_id", "username"}) or None."""
    q = "SELECT f.id, f.user_id, u.username FROM calendar_feeds f JOIN users u ON u.id = f.user_id WHERE f.profile_id=? AND "
    r = db.execute(q + ("f.id=?" if feed_id is not None else "f.user_id=?"), (pid, feed_id if feed_id is not None else uid)).fetchone()
    if not r:
        return None
    db.execute("DELETE FROM calendar_feeds WHERE id=?", (r["id"],))
    return {"user_id": r["user_id"], "username": r["username"]}


def find(db, pid, token):
    """The feed this token opens on this profile, while its person may still view the profile; else None. A feed
    whose person can't any more is deleted here (#590), as drop_without_access does, so it can't answer again."""
    if not isinstance(token, str) or not 20 <= len(token) <= 100:
        return None
    r = db.execute("""SELECT f.*, p.name AS profile_name FROM calendar_feeds f
                      JOIN memberships m ON m.user_id = f.user_id AND m.profile_id = f.profile_id
                      JOIN users u ON u.id = f.user_id AND u.disabled = 0
                      JOIN profiles p ON p.id = f.profile_id
                      WHERE f.token_hash=? AND f.profile_id=?""", (sec.token_hash(token), pid)).fetchone()
    if r is None:
        db.execute(f"DELETE FROM calendar_feeds WHERE token_hash=? AND profile_id=? AND {_NO_ACCESS}", (sec.token_hash(token), pid))
    return r


# a feed whose person can no longer view its profile: off it, or their account disabled (alias-free, on calendar_feeds)
_NO_ACCESS = """(NOT EXISTS (SELECT 1 FROM memberships m WHERE m.user_id = calendar_feeds.user_id AND m.profile_id = calendar_feeds.profile_id)
                 OR EXISTS (SELECT 1 FROM users u WHERE u.id = calendar_feeds.user_id AND u.disabled = 1))"""


def drop_without_access(db):
    """Delete every feed whose person can no longer view its profile (#590): it would answer again with its old address
    once they could, though nobody saw it meanwhile to revoke it. Called after access is taken away and before it is
    given (accounts.end_lost_access). Returns how many."""
    return db.execute(f"DELETE FROM calendar_feeds WHERE {_NO_ACCESS}").rowcount


def drop_for(db, uid):
    """Delete every feed of an account (#590): on Sign out everywhere else, an admin's password reset, a sign-in with a
    recovery code and the other ends of every session (accounts.sign_out_everywhere), since each may follow a lost
    phone, and its calendar app holds the feed's address; and on changing one's own password or removing a passkey
    (#597, the owner's decision; main.py). Returns how many."""
    return db.execute("DELETE FROM calendar_feeds WHERE user_id=?", (uid,)).rowcount


def count_for(db, uid):
    """How many feeds an account has, in every profile: what Change password and removing a passkey say they'll end
    (GET /api/me, #597)."""
    return db.execute("SELECT COUNT(*) FROM calendar_feeds WHERE user_id=?", (uid,)).fetchone()[0]


def fetched(db, feed):
    now = dbm.now()
    if now - (feed["last_fetched"] or 0) >= FETCH_NOTE_SECONDS:
        db.execute("UPDATE calendar_feeds SET last_fetched=? WHERE id=?", (now, feed["id"]))


# ---------------------------------------------------------------- dates a number of days, weeks or months on

def words_for(body, created_by=None, created_name=None, changed_by=None):
    """(#1194) Whose feeds a follow-up's or records request's words show in: each person who ticked Show for their own
    feed (its show_for, [{id, name}]), never another member's. One ticked before who ticked was kept (show alone) is
    its author's (created_by, created_name) while nobody else has saved it since (changed_by NULL or the author: someone
    else may have been the one who ticked it, so then it's no one's until someone ticks it again); one put back from an
    export has no author, so no one's either. -> [{id, name}]"""
    if isinstance(body.get("show_for"), list):
        return [p for p in body["show_for"] if isinstance(p, dict) and p.get("id") is not None]
    if not body.get("show"):
        return []
    if body.get("show_by") is not None:   # (as this was kept for a while before it became a list)
        return [{"id": body["show_by"], "name": body.get("show_name")}]
    if created_by is not None and changed_by in (None, created_by):
        return [{"id": created_by, "name": created_name}]
    return []


def keep_words_choice(db, pid, who, body, was=None):
    """(#1194) body's show_for from a save by who, was the one before (its show_for as words_for gives it). body["show"]
    is who's own choice for who's own feed alone: True or False adds or ends theirs, absent (None) keeps it as it was,
    so a save that sends back what the records list (Mark done) changes no one's. Other people's choices stay while
    they can still view the profile (a member whose account isn't disabled), never handed to who; an owner's
    show_others False ends them all (an owner can end anyone's, a chooser since made a viewer can't save). -> body"""
    mine = body.pop("show", None)
    end_others = body.pop("show_others", None) is False
    for k in ("show_by", "show_name"):
        body.pop(k, None)
    before = words_for(was or {})
    others = [p for p in before if p["id"] != who["id"]]
    if others:
        can = {r[0] for r in db.execute(
            """SELECT m.user_id FROM memberships m JOIN users u ON u.id = m.user_id
               WHERE m.profile_id=? AND u.disabled=0""", (pid,))}
        others = [p for p in others if p["id"] in can]
    if others and end_others and db.execute("SELECT 1 FROM memberships WHERE user_id=? AND profile_id=? AND role='owner'",
                                            (who["id"], pid)).fetchone():
        others = []
    if mine is None:
        mine = any(p["id"] == who["id"] for p in before)
    body["show_for"] = others + ([{"id": who["id"], "name": who["username"]}] if mine else [])
    return body


def add_months(d, n):
    """d (a date) n calendar months on: the same day of the month, or that month's last day where it has fewer (Jan 31
    and one month: Feb 28, or 29 in a leap year). Of the date as given, so in whichever time zone it was the day in."""
    y, m = divmod(d.month - 1 + n, 12)
    y, m = d.year + y, m + 1
    last = 31 if m == 12 else (date(y, m + 1, 1) - timedelta(days=1)).day   # (December 9999: no next month's first)
    return date(y, m, min(d.day, last))


_ANY_DAY = contextvars.ContextVar("calendar_any_day", default=False)


@contextlib.contextmanager
def any_day():
    """Inside it, within() takes any real date: for an export being loaded, whose rows may have been typed before
    dates were held to FIRST_DAY..LAST_DAY (every reader of one is guarded: capped, end_of, the feeds), so the
    person's own backup isn't refused whole for one of them."""
    token = _ANY_DAY.set(True)
    try:
        yield
    finally:
        _ANY_DAY.reset(token)


def within(d):
    """Whether d (a date) is one a date may be typed as (FIRST_DAY to LAST_DAY); any date inside any_day()."""
    return _ANY_DAY.get() or FIRST_DAY <= d <= LAST_DAY


def capped(fn, *args):
    """fn(*args), a date worked out from another, or the calendar's last day (date.max) where it would be past it: a
    row kept before dates were held to FIRST_DAY..LAST_DAY still reads."""
    try:
        return fn(*args)
    except (OverflowError, ValueError):   # timedelta past date.max; date() of the year 10000
        return date.max


UNITS = ("days", "weeks", "months")


def add(d, n, unit):
    """d n days, weeks or (calendar) months on (#1138, #1133)."""
    if unit == "months":
        return add_months(d, n)
    return d + timedelta(days=n * (7 if unit == "weeks" else 1))


# ---------------------------------------------------------------- what's in a feed

def _aware(t):
    """Whether a record's "t" is a time with Z or a 4-digit offset ("+0000" or "+00:00"), the same test as the pages'
    zParse (dates.js), so the feed and the pages agree on which times are instants (#1280)."""
    return len(t) > 10 and t[10] in "T " and re.search(r"(Z|[+-]\d{2}:?\d{2})$", t, re.I) is not None


def _day(t, zone=None):
    """A record's day from its "t". A time with Z or an offset is an instant, so its day is the one it falls on in zone
    (#1280: it was the date as written, UTC's for a Z, so an evening appointment west of Greenwich was a day late and an
    early one east of it a day early, and left out as past); a date alone, or a time without an offset (a wall time),
    is the day it says, as the Overview's Up next takes it (overview.js upDay)."""
    t = str(t)
    try:
        d = date.fromisoformat(t[:10])
    except ValueError:
        return None
    if zone is not None and _aware(t):
        try:
            return datetime.fromisoformat(t.replace(" ", "T").replace("z", "Z").replace("Z", "+00:00")).astimezone(zone).date()
        except (ValueError, OverflowError):
            pass
    return d


def _when(t, zone=None):
    """(date, datetime or None) from a record's "t": "2026-12-01", "2026-12-01T10:30[:00]" or one with Z or an offset,
    whose day is the one in zone (_day)."""
    d = _day(t, zone)
    if d is None:
        return None, None
    t = str(t)
    if len(t) > 10 and t[10] in "T ":
        try:
            dt = datetime.fromisoformat(t.replace(" ", "T").replace("z", "Z").replace("Z", "+00:00"))
            # an instant only when _day took it as one; else (a 2-digit "+00", say) the wall time it says, on its day
            return d, dt if _aware(t) else dt.replace(tzinfo=None)
        except ValueError:
            try:
                return d, datetime.fromisoformat(t[:19].replace(" ", "T"))
            except ValueError:
                pass
    return d, None


def day_zone(db, feed, zone=None):
    """The zone a feed's days are taken in (#1280): its person's own time zone setting ("dates.timeZone"), the one the
    pages use (dates.js), so the feed and the Overview's Up next give an appointment the same day; else the feed's own
    zone (zone, from the browser that set it up); None (each time's date as written) when neither is known here."""
    if "user_id" in feed.keys() and feed["user_id"] is not None:
        from . import settings
        mine = _zone(settings.effective(db, None, feed["user_id"])["dates.timeZone"][0])
        if mine is not None:
            return mine
    return zone


def upcoming_rows(db, pid):
    """[(the label of the import it came from, an upcoming item as imported)] for each import's upcoming items, imports
    by id: what appointments() reads from the database (each import's meta decrypted), apart from what it picks, so a
    caller can keep them (household.digest) and pick for another day or zone."""
    from . import records
    out = []
    for r in db.execute("SELECT id, origin, format, meta FROM imports WHERE profile_id=? ORDER BY id", (pid,)):
        meta = records._dec(r["meta"]) or {}
        label = records.source_label(r["origin"], r["format"])
        out += [(label, u) for u in meta.get("upcoming") or [] if isinstance(u, dict)]
    return out


def pick(rows, today, zone=None):
    """The appointments of upcoming_rows' rows from today to AHEAD_DAYS on, each once, by day and time."""
    from . import visitprep
    out, seen = [], set()
    for label, u in rows:
        d, dt = _when(u.get("t"), zone)
        if d is None or d < today or d > today + timedelta(days=AHEAD_DAYS):
            continue
        ident = visitprep.ident(u)
        if ident in seen:
            continue
        seen.add(ident)
        out.append({"day": d, "at": dt, "title": str(u.get("title") or "").strip(), "where": str(u.get("where") or "").strip(),
                    "who": str(u.get("who") or "").strip(), "source": label, "ident": ident})
    wall = lambda dt: dt.astimezone(zone or timezone.utc).replace(tzinfo=None) if dt.tzinfo else dt   # (aware and naive don't compare)
    out.sort(key=lambda a: (a["day"], wall(a["at"]) if a["at"] else datetime.min))
    return out


def appointments(db, pid, today, zone=None):
    """The profile's upcoming appointments from today on, each with the label of the import it came from. zone: the
    one an appointment's day is taken in, for a time with Z or an offset (_day, #1280)."""
    return pick(upcoming_rows(db, pid), today, zone)


def expected_labs(series, today):
    """Panels drawn at a steady rhythm, and when the next draw would fall: [{day, panels, gap, last}], one per
    expected day. series: the profile's lab series ({name, panel, pts: [[t, ...], ...]})."""
    draws = {}
    for s in series:
        if not isinstance(s, dict) or s.get("watch"):
            continue
        panel = str(s.get("panel") or s.get("name") or "").strip()
        if not panel:
            continue
        for p in s.get("pts") or []:
            d = _day(p[0] if isinstance(p, (list, tuple)) and p else p.get("t") if isinstance(p, dict) else None)
            if d:
                draws.setdefault(panel, set()).add(d)
    by_day = {}
    for panel, days in draws.items():
        days = sorted(days)
        if len(days) < DRAWS_MIN:
            continue
        gaps = [(b - a).days for a, b in zip(days, days[1:])][-(DRAWS_MIN - 1):]
        mid = sorted(gaps)[len(gaps) // 2]
        if not GAP_MIN <= mid <= GAP_MAX or any(abs(g - mid) > mid * RHYTHM_SPREAD for g in gaps):
            continue
        nxt = capped(lambda: days[-1] + timedelta(days=mid))
        if nxt > LAST_DAY:   # (draws restored from late 9999) past the calendar's last day: not in it
            continue
        if nxt < today - timedelta(days=int(mid * OVERDUE_KEEP)):
            continue   # well past due: the rhythm has stopped
        e = by_day.setdefault(nxt, {"day": nxt, "panels": [], "gap": mid, "last": days[-1]})
        e["panels"].append(panel)
    out = sorted(by_day.values(), key=lambda e: e["day"])
    for e in out:
        e["panels"].sort()
    return out


def _series(db, pid):
    from . import labmap, records
    pts = {}
    for r in db.execute("SELECT series_id, body FROM results WHERE profile_id=?", (pid,)):
        p = records._dec(r["body"])
        if isinstance(p, (list, tuple)) and p:
            pts.setdefault(r["series_id"], []).append([p[0]])   # only the date is needed
        elif isinstance(p, dict):
            pts.setdefault(r["series_id"], []).append([p.get("t")])
    out, shown = [], labmap.charted(db, pid)   # (#1097) as charted
    for r in db.execute("SELECT id, body FROM series WHERE profile_id=?", (pid,)):
        b = records._series_body(records._dec(r["body"]))
        if b is None:
            continue
        out.append({"name": shown.get(r["id"], b.get("name")), "panel": b.get("panel"), "watch": b.get("watch"), "pts": pts.get(r["id"], [])})
    return out


# ---------------------------------------------------------------- iCalendar (RFC 5545)

# C0/C1 control characters other than tab (\x09) and line breaks (\x0a, \x0d), which escape() turns into \n.
_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f]")


def escape(text):
    """TEXT value escaping (3.3.11): backslash, semicolon, comma and newlines; C0/C1 control characters (other than
    tab and line breaks, which become \\n) and direction controls (bidi.strip) dropped."""
    text = bidi.strip(_CONTROL.sub("", str(text)))
    return (text.replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,")
            .replace("\r\n", "\\n").replace("\n", "\\n").replace("\r", "\\n"))


def fold(line):
    """Content lines longer than 75 octets are folded (3.1): CRLF and a space, never inside a UTF-8 character."""
    raw = line.encode("utf-8")
    if len(raw) <= 75:
        return line + "\r\n"
    parts, start, limit = [], 0, 75
    while start < len(raw):
        end = min(start + limit, len(raw))
        while end < len(raw) and (raw[end] & 0xC0) == 0x80:   # back off a continuation byte
            end -= 1
        parts.append(raw[start:end].decode("utf-8"))
        start, limit = end, 74   # continuation lines start with the space
    return "\r\n ".join(parts) + "\r\n"


def _uid(secret, pid, ident):
    return hmac.new(secret, f"{pid}|{ident}".encode("utf-8"), hashlib.sha256).hexdigest()[:32] + "@sanguity"


def _uid_secret(db):   # the ids of the phone's reminders are made with it too (phone_reminders.py)
    from . import records
    return hashlib.sha256(b"sanguity calendar uids\x00" + records._key_secret(db)).digest()


def _zone(name):
    if not name:
        return None
    if name.upper() in ("UTC", "ETC/UTC", "GMT"):
        return timezone.utc
    try:
        from zoneinfo import ZoneInfo
        return ZoneInfo(name)
    except Exception:   # unknown here (no tz database on this server, or a name it doesn't have)
        return None


def _stamp(dt):
    return dt.strftime("%Y%m%dT%H%M%SZ")


def build(db, feed, base_url, now=None):
    """The feed as iCalendar text (str, CRLF line ends). base_url: where the app is opened, for the link back in each
    event; None (#1339: the sharing port with no public address): no link back, and no address in any description."""
    now = now or clock.now(timezone.utc)
    zone = _zone(feed["tz"])
    days_in = day_zone(db, feed, zone)   # the person's own zone, as the pages (#1280)
    today = (now.astimezone(days_in) if days_in else now).date()
    full = feed["details"] == "full"
    pid, secret = feed["profile_id"], _uid_secret(db)
    link = base_url.rstrip("/") + f"/?profile={pid}" if base_url else None
    there = f": {link}" if link else "."          # "Details are in Sanguity: <link>", or "Details are in Sanguity."
    opened = f"\nOpen Sanguity: {link}" if link else ""
    lines = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//Sanguity//Calendar feed//EN", "CALSCALE:GREGORIAN",
             "METHOD:PUBLISH", "X-WR-CALNAME:" + escape("Sanguity" + (f" · {feed['profile_name']}" if full else "")),
             "REFRESH-INTERVAL;VALUE=DURATION:PT6H", "X-PUBLISHED-TTL:PT6H"]
    if feed["tz"] and zone is None:
        lines.append("X-WR-TIMEZONE:" + escape(feed["tz"]))
    header = len(lines)   # where the VTIMEZONEs of medication reminders go (#162)
    stamp = _stamp(now.astimezone(timezone.utc))

    def event(ident, summary, desc, start, end, all_day, location=None, tentative=False, when=None):
        ev = ["BEGIN:VEVENT", "UID:" + _uid(secret, pid, ident), "DTSTAMP:" + stamp]
        if when:   # a reminder's own DTSTART, DTEND and RRULE (#162)
            ev += when
        elif all_day:
            ev += ["DTSTART;VALUE=DATE:" + start.strftime("%Y%m%d"), "DTEND;VALUE=DATE:" + end.strftime("%Y%m%d")]
        elif start.tzinfo is not None:   # an import that gave a zone: that instant, in UTC whatever the feed's zone (#1280)
            ev += ["DTSTART:" + _stamp(start.astimezone(timezone.utc)), "DTEND:" + _stamp(end.astimezone(timezone.utc))]
        elif zone is not None:
            ev += ["DTSTART:" + _stamp(start.replace(tzinfo=zone).astimezone(timezone.utc)),
                   "DTEND:" + _stamp(end.replace(tzinfo=zone).astimezone(timezone.utc))]
        else:   # floating local time
            ev += ["DTSTART:" + start.strftime("%Y%m%dT%H%M%S"), "DTEND:" + end.strftime("%Y%m%dT%H%M%S")]
        ev += ["SUMMARY:" + escape(summary), "DESCRIPTION:" + escape(desc)] + (["URL:" + link] if link else []) + [
               "CLASS:PRIVATE", "TRANSP:" + ("TRANSPARENT" if tentative or all_day or when else "OPAQUE"),
               "STATUS:" + ("TENTATIVE" if tentative else "CONFIRMED")]
        if location:
            ev.append("LOCATION:" + escape(location))
        if when:   # a reminder: the calendar app reminds at the time itself (#162; many let a subscriber keep or drop alarms)
            ev += ["BEGIN:VALARM", "ACTION:DISPLAY", "DESCRIPTION:" + escape(summary), "TRIGGER:PT0M", "END:VALARM"]
        lines.extend(ev + ["END:VEVENT"])

    for a in appointments(db, pid, today, days_in):
        if full:
            summary = a["title"] or "Appointment"
            bits = [f"With {a['who']}" if a["who"] else None, f"From {a['source']}" if a["source"] else None]
            desc = "\n".join([b for b in bits if b] + ([f"Open Sanguity: {link}"] if link else [])) or "Details are in Sanguity."
        else:
            summary, desc = "Appointment", f"Details are in Sanguity{there}"
        if a["at"] is None:   # a day with no time: all day
            event(a["ident"], summary, desc, a["day"], a["day"] + timedelta(days=1), True, a["where"] if full else None)
        else:
            start = a["at"]   # aware when the import gave a zone: that instant (event)
            event(a["ident"], summary, desc, start, start + timedelta(minutes=APPOINTMENT_MINUTES), False,
                  a["where"] if full else None)

    if feed["labs"]:
        for e in expected_labs(_series(db, pid), today):
            weeks = round(e["gap"] / 7)
            rhythm = f"about every {weeks} weeks" if weeks < 9 else f"about every {round(e['gap'] / 30.4)} months"
            if full:
                summary = f"Labs expected ({', '.join(e['panels'])})"
                desc = (f"Expected, not scheduled. These labs have been drawn {rhythm}; the last was on "
                        f"{e['last'].isoformat()}. Nothing is booked: check with your care team." + opened)
            else:
                summary = "Labs expected"
                desc = f"Expected, not scheduled: a guess from the usual rhythm of past draws. Details are in Sanguity{there}"
            event("labs|" + "|".join(e["panels"]), summary, desc, e["day"], e["day"] + timedelta(days=1), True, tentative=True)

    if feed["meds"] if "meds" in feed.keys() else True:   # medication reminders (#162): recurring, in each reminder's own zone
        from . import med_reminders
        evs, zones = med_reminders.feed_events(db, pid, full, today)
        lines[header:header] = [x for name, (y0, y1) in sorted(zones.items()) for x in med_reminders.vtimezone(name, y0, y1) or []]
        for e in evs:
            if full:
                desc = "\n".join(["A reminder set in Sanguity."] + ([f"Amount: {e['amount']}"] if e["amount"] else []) +
                                 ([f"As the records list it: {e['dose']}"] if e["dose"] else []) +
                                 ([f"Open Sanguity: {link}"] if link else []))
            else:
                desc = f"A reminder set in Sanguity. Details are in Sanguity{there}"
            event(e["ident"], e["summary"], desc, None, None, False, when=e["lines"])
        # (#1667, refill 6) a supply running low, for each medication with Remind me on: all day, on its days-before day
        # (or today once they've begun), "Sanguity refill" unless this feed is Full (supply.feed_events)
        from . import supply
        for e in supply.feed_events(db, pid, full, today):
            event(e["ident"], e["summary"], supply.FEED["desc"] + opened, e["day"], e["day"] + timedelta(days=1), True)

    # (#1138) follow-ups not done, on their day: "Sanguity follow-up" unless the person chose to show that one's words;
    # (#1133) records requests waiting, on the day the rule picked gives for a response, worded the same way; (#1673)
    # appeals of claims, on the next date the rule picked gives; the words only in the feed of the person who chose them
    # (#1194, words_for), and only while it's full (#1570: a minimal one may sync to a phone vendor's cloud, and says
    # only the generic words)
    from . import appeals, followups, rec_requests
    whose = feed["user_id"] if full and "user_id" in feed.keys() else None   # (None: no one's words, feed_events)
    # (#1217) one on the calendar's last day, kept before such dates were refused, has no next day to end on: left out
    for e in followups.feed_events(db, pid, whose):
        if e["day"] >= date.max:
            continue
        desc = ("You noted this follow-up in Sanguity." if e["words"] else "A follow-up you noted. Details are in Sanguity.") + opened
        event(e["ident"], e["summary"], desc, e["day"], e["day"] + timedelta(days=1), True)
    for e in rec_requests.feed_events(db, pid, whose):
        if e["day"] >= date.max:
            continue
        desc = "The response date of the rule you picked for a records request. Details are in Sanguity." + opened
        event(e["ident"], e["summary"], desc, e["day"], e["day"] + timedelta(days=1), True)
    for e in appeals.feed_events(db, pid, whose):   # (#1673) each open appeal on its next date, worded as requests are
        if e["day"] >= date.max:
            continue
        event(e["ident"], e["summary"], appeals.FEED_DESC + opened, e["day"], e["day"] + timedelta(days=1), True)

    lines.append("END:VCALENDAR")
    return "".join(fold(l) for l in lines)
