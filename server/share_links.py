"""Share links (#47): a read-only view of part of a profile for someone without an account, such as a clinician or a
relative. An owner of the profile makes the link and chooses what it shows: which sections, which labs, and a date
range. It stops working when it expires (at most MAX_HOURS after it was made) or when any owner revokes it.

The link is share.html#<token>. The token is random (security.new_token, 256 bits); only its SHA-256 is stored
(share_links.token_hash), like a session cookie's or a calendar feed's (calendar.py), and it is shown once, when
the link is made. It sits in the address's fragment, which the browser never sends: the page posts it to
POST /api/share/view in the request body, so it stays out of every URL a server, proxy or log sees.

A link works only while:
  - it hasn't expired and hasn't been revoked;
  - the owner who made it is still an owner of the profile, with an account that isn't disabled. An owner who
    leaves the profile, loses the owner role, or has their account disabled or removed takes their links with them,
    for good (#590): each is revoked then (stop_unowned), in no one's name (revoked_name NULL, listed as
    "maker_not_owner"), so the maker getting the role back doesn't open it again.

What a holder sees is built here from the records at each view (records.served, with corrections applied), cut to
the link's scope; nothing else of the profile is reachable through it: no documents, no report text, no settings,
no other profile, nothing to change. Records without a date are left out, since the range can't be judged. About
this person (#194: birth date, sex used for reference ranges, heights) is shown only when its section is ticked, and
the owner's page leaves it unticked. So are the phone's and watch's measures and the newer kinds of record (#225,
server/measures.py: home blood pressure, glucose, temperature, blood oxygen, respiratory rate, VO2 max, immunizations,
ECGs and irregular rhythm notifications as the device stated them, never their samples, BMI and growth): each a
section of its own, offered only when the profile has some, shown only when ticked, in the units of the owner who made
the link. Cycle tracking (#183) is never offered here, whatever the profile's setting. Labs go by the names the profile
gives them (Settings → Names, labNicknames; #289), else Sanguity's name for them (lab-aliases.json's, #1332: the
records' labNames, worked out over the whole profile), each with its report's name and the panel it came in, and
"renamed" where the name is the owner's rename (so the page says the report's name only then, #1335; a Names entry
that reads as Sanguity's name, a default one's "Platelets", is none). The owner's form
lists them by the same names (lab_names: {name, label}, its boxes' values the series' names, #1335).

  sections   chosen from SECTIONS; each says plainly what it shows on the owner's form, and the link's page says
             SHORT's one line instead (#1375)
  labs       for "results": the lab series to show, by name; empty = every lab. Those ticked and no
             other: a test's results in a unit that can't be converted to its chart's are a series of their own, named
             for it (#1648), offered beside it. The owner's list says where a test shown has some in a unit the link
             doesn't show (other_units); the link never does (_picked)
  from, to   ISO days, both optional (no "to": records added later in the range show too). Upcoming appointments
             are also only those from the day of the view on. With a "to", what the records say after
             it isn't shown: a medication reads as it was that day (medications.as_on), a dose names it so (_named_then), a stay
             that ended after it has no end (_stay_then), and a target set after it is left out.
             A medication's change typed in since is shown: it may be a correction of what was so then, which can't be
             told from a later change; a journal entry's medication is the one its person picked, whenever it was
             written. Insurance cards have no date and show as they are now. What else can still come from after it, the
             form says (share-links.js slLater). Days and times are those of the owner who made the link
             (their time zone, #1671), as their pages say them; a time worked out in it says its offset ("UTC−8"),
             never the zone, whose name can tell the maker's city.
  seenAs     (#1678) the name the link's page is headed by, where its maker gave one other than the profile's;
             without it (as in every link made before it was asked), the profile's name as it reads at the view

A long section (#498: ten years are 2,000 claims and 1,000 readings of a home measure) comes in two steps: the view
sends its latest FIRST rows when it has more than MANY, and says how many there are ("cut": {section: rows}); the
page's Show all asks for that one section in full ({"token", "section"}), which is logged as a view of it.

Every view is logged in the profile's activity ("link", {"change": "view", "link", "label"}, and "all": the section's
name for a Show all, "via": "internet" when opened through the sharing port (#1339)) under the actor SHARE_LINK, with
the viewer's address, never the token; so are making and revoking ("create", "revoke"). The
label and scope are encrypted at rest (atrest.FIELDS): lab names and a clinician's name are health information.

A link marked for the internet as it's made (internet, #1339; only while a sharing port is on) may be opened through
the sharing port too; any other answers there as a wrong token does, and opens only on the app's own port.
"""
import json, re, unicodedata
from datetime import date, datetime

from . import activity, bidi, crypto, db as dbm, insurance, journal, journal_photos, labmap, measures, medications, person, records, security as sec, settings, summary, targets, units
from .importers import common

SECTIONS = [   # #576: each line names everything its page shows, and _build sends nothing more (test_share_links.py ties them)
    ("visits", "Visits and hospital stays", "the date (a hospital stay's first and last days), the title, and the details its "
               "record gives: the clinician and clinic, and for a stay where it was, how many nights, the reason for "
               "admission, the admission type, a transfer to or from another hospital and, for a stay told from inpatient "
               "results, the date of its last inpatient result"),   # #581
    ("results", "Lab results", "each test by the profile's name for it and its reports' name, under its panel: each result's "
                "date, value and unit (or its words, such as Negative), with the reference range printed on its own report and its flag (the report's, or worked out "
                "against that range where it prints none), how many there are, "
                "a trend line and a chart of each test's history, all in the unit shown"),   # (#302; no issue number in the words, #650; #1236: a result in words, no
                # longer than it was: one more line under the heading moved a printed year's page breaks, #501)
    ("medications", "Medications", "the name and its status in the records, its strength, the instructions, and the dates it was started "
                    "and stopped; each one taken in the dates chosen, so one started before them is listed too, as it was on the last of them, with any change typed in to it since"),
    ("procedures", "Procedures, imaging and reports", "the date, the kind (procedure, imaging or report) and the title only: "
                   "not who did it or where, not the reports' text, and no documents"),
    ("appointments", "Upcoming appointments", "the date and time, the title, with whom and where"),
    ("journal", "Journal", "the notes, symptoms, side effects and moods written here, each with its date and time, its title "
                "and what it says, its severity or mood and energy, the medication an entry is linked to, where on the body "
                "and the symptom group it was logged with (not who wrote them)"),   # #523, #571: as its page shows
    ("journal_photos", "Photos in the journal", "the photos attached to the journal entries shown, with what each "
                       "shows (only with Journal; offered when there are some)"),   # #161: never unless ticked
    ("costs", "Costs and claims", "each claim's date, the service or medicine it was for, the provider, what was billed, "
              "what insurance paid and your share"),   # #581: a pharmacy claim's service is the medicine
    ("insurance", "Insurance cards", "each insurance plan's name, its member ID and group number, the phone numbers on "
                  "its card, its type and whether it's primary or secondary, the policyholder, its dates, pharmacy numbers, "
                  "payer ID and website, and the photos of the card's front and back, whatever the dates"),   # #1137: never unless ticked
    ("about", "About this person", "the birth date, the sex labs base reference ranges on, and each height written down, "
              "with its date (those in the dates chosen)"),   # #194: never unless ticked (the owner's page leaves it unticked)
    *measures.SECTIONS,   # #225: the phone's and watch's measures, immunizations, ECGs, BMI; never unless ticked
]
SECTION_IDS = [s for s, _, _ in SECTIONS]
SHORT = {   # #1375: the link's page says one plain line under each heading, not the form's long one above (sent as "what")
    "visits": "Each visit and hospital stay, with its details.",
    "results": "Each test's latest result, in the unit shown. A test's name opens its history.",
    "medications": "Each medication, with its instructions and dates.",
    "procedures": "Each procedure, imaging study and report, by date and title.",
    "appointments": "Appointments from today on.",
    "journal": "Notes, symptoms, side effects and moods the person wrote.",
    "journal_photos": "Photos attached to the journal entries.",
    "costs": "Each claim: what was billed, what insurance paid and the person's share.",
    "insurance": "Each insurance plan, with its card's numbers and photos.",
    "about": "Birth date, the sex labs base reference ranges on, and heights.",
    **measures.SHORT,
}
VISIT_KINDS, PROCEDURE_KINDS = ("visit", "stay"), ("procedure", "imaging", "study")
MAX_HOURS = 90 * 24          # a link lasts at most 90 days
MAX_ACTIVE = 20              # working links per profile
MAX_LABS, LABEL_MAX = 100, 80
NAME_MAX = 80                # the name the link's page is headed by: at most a profile name's length (main._profile_name)
SEEN_AS = "seenAs"           # (#1678) its key in the scope, only where it isn't the profile's name
KEEP_ENDED_DAYS = 30         # expired or revoked links stay listed (for the owner's record) this long
SHARE_LINK = activity.SHARE_LINK
FIRST, MANY = 20, 40         # a long section's view: its latest FIRST rows when it has more than MANY (#498)
LONG = ("visits", "procedures", "costs", *measures.IDS)   # the sections that can be long (newest first), as share.js cuts them


class LinkError(ValueError):
    pass


class ShareThrottle(sec.Throttle):
    """The sign-in throttle's rules for views: wrong tokens per address (bad:), and every view per link (link:), so
    a leaked link can't be scraped quickly. Opening the page is one view."""
    FREE = {"bad": 10, "link": 60, "photo": 60}   # photo: the journal photos a page shows (#161)


throttle = ShareThrottle()


# ---------------------------------------------------------------- the owner's side

def _day(v, what):
    if v in (None, ""):
        return None
    if not isinstance(v, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", v):
        raise LinkError(f"The {what} date must look like 2026-11-15.")
    try:
        date.fromisoformat(v)
    except ValueError:
        raise LinkError(f"The {what} date isn't a real date.") from None
    return v


def _visible(v):
    """(#1678) v as the page is to show it: no control or format characters (Unicode Cc and Cf: NUL, BEL, the zero-width
    space U+200B, U+2060, U+FEFF, and the direction controls, #1747), each other space (Zs) a plain one, runs of them
    one; so a name of those alone is empty, and the profile's name is shown instead of a blank heading."""
    v = "".join(" " if unicodedata.category(c) == "Zs" else c for c in str(v or "")
                if unicodedata.category(c) not in ("Cc", "Cf") or c in "\t\n\r")
    return " ".join(v.split())


def clean(label, sections, labs, start, end, hours, seen_as=None, profile_name=""):
    """The link's settings, checked; returns (label, scope). Raises LinkError with what's wrong. seen_as (#1678): the
    name the link's page is headed by, for a profile named "My records"; kept in the scope (SEEN_AS) only when it's
    given and isn't the profile's name (profile_name), so otherwise the page says the profile's name as it reads then."""
    label = " ".join(str(label or "").split())
    if len(label) > LABEL_MAX:
        raise LinkError(f"The name can be at most {LABEL_MAX} characters.")
    seen = _visible(seen_as)
    if len(seen) > NAME_MAX:
        raise LinkError(f"The name they'll see can be at most {NAME_MAX} characters.")
    if not isinstance(sections, list) or not sections:
        raise LinkError("Choose at least one section to share.")
    if any(s not in SECTION_IDS for s in sections):
        raise LinkError("There's no such section.")
    sections = [s for s in SECTION_IDS if s in sections]   # in the page's order, once each
    labs = sorted({" ".join(str(n).split()) for n in (labs or []) if str(n).strip()})
    if len(labs) > MAX_LABS or any(len(n) > 200 for n in labs):
        raise LinkError(f"Pick at most {MAX_LABS} labs.")
    if labs and "results" not in sections:
        raise LinkError("Labs were picked, but Lab results isn't one of the sections.")
    if "journal_photos" in sections and "journal" not in sections:   # #161
        raise LinkError("Photos in the journal are shown with their entries: tick Journal too.")
    start, end = _day(start, "start"), _day(end, "end")
    if start and end and start > end:
        raise LinkError("The start date is after the end date.")
    if not isinstance(hours, int) or isinstance(hours, bool) or not 1 <= hours <= MAX_HOURS:
        raise LinkError(f"A link can last from an hour to {MAX_HOURS // 24} days.")
    scope = {"sections": sections, "labs": labs, "from": start, "to": end}
    if seen and seen != " ".join(str(profile_name or "").split()):
        scope[SEEN_AS] = seen
    return label, scope


def _prune(db, pid):
    db.execute("DELETE FROM share_links WHERE profile_id=? AND IFNULL(revoked, expires) < ?",
               (pid, dbm.now() - KEEP_ENDED_DAYS * 86400))


_MAKER_OWNS = """EXISTS (SELECT 1 FROM memberships m JOIN users u ON u.id = m.user_id
                          WHERE m.user_id = l.created_by AND m.profile_id = l.profile_id AND m.role = 'owner' AND u.disabled = 0)"""


def _working_sql():
    """The conditions under which a link opens (alias l): not revoked, not expired, its maker still an owner."""
    return "l.revoked IS NULL AND l.expires > ? AND " + _MAKER_OWNS


def stop_unowned(db, pid=None):
    """Revoke, for good, every working link whose maker is no longer an active owner of its profile (#590): it would
    open again with its old token once they were. Called after an owner is taken away and before one is given
    (accounts.end_lost_access), and as links are listed or opened. revoked_name stays NULL: no one revoked it.
    pid: only that profile's. Returns how many."""
    now = dbm.now()
    return db.execute(f"""UPDATE share_links SET revoked=? WHERE id IN (SELECT l.id FROM share_links l WHERE l.revoked IS NULL
                          AND l.expires > ? AND NOT {_MAKER_OWNS}{" AND l.profile_id=?" if pid is not None else ""})""",
                      (now, now, *([pid] if pid is not None else []))).rowcount


def _out(db, r, now):
    scope = json.loads(crypto.dec(r["scope"]))
    working = bool(db.execute(f"SELECT 1 FROM share_links l WHERE l.id=? AND {_working_sql()}", (r["id"], now)).fetchone())
    # revoked with no one's name: stopped with its maker (stop_unowned)
    state = ("maker_not_owner" if r["revoked"] and r["revoked_name"] is None else "revoked" if r["revoked"]
             else "expired" if r["expires"] <= now else "active" if working else "maker_not_owner")
    return {"id": r["id"], "label": crypto.dec(r["label"]) if r["label"] else "", **{k: v for k, v in scope.items() if k != LABS_AS},
            "created": r["created"],
            "created_by": r["created_name"], "expires": r["expires"], "revoked": r["revoked"], "revoked_by": r["revoked_name"],
            "views": r["views"], "last_viewed": r["last_viewed"], "state": state, "internet": bool(r["internet"])}


def listing(db, pid, uid=None):
    """The profile's links, newest first, working or ended within KEEP_ENDED_DAYS (never their tokens); a working one
    with "otherUnits" where there are some (other_units), by the names uid, the owner asking, sees labs by."""
    stop_unowned(db, pid)
    now, data, out = dbm.now(), None, []
    for r in db.execute("SELECT * FROM share_links WHERE profile_id=? ORDER BY id DESC", (pid,)).fetchall():
        x = _out(db, r, now)
        if x["state"] == "active" and x["labs"] and "results" in x["sections"]:
            data = data if data is not None else json.loads(records.served(db, pid) or "{}")
            if (more := other_units(db, r, data, settings.merged(db, pid, uid).get("labNicknames") or {})):
                x["otherUnits"] = more
        out.append(x)
    return out


def other_units(db, link, data, nick):
    """(#1648) For the owner's list, never the link: the tests a link shows that also have results, in its dates, in a
    unit's series it doesn't show: [{"lab": the test's name as shown, "unit"}], so the owner can make another."""
    scope, day = json.loads(crypto.dec(link["scope"])), summary.days(db, link["created_by"])
    labs, out = [s for s in data.get("labs") or [] if isinstance(s, dict) and not s.get("watch")], {}
    here = _picked(db, link["profile_id"], scope, labs)
    shown, tests = {id(s) for s in here}, {units.test_of(s) for s in here}   # (the series themselves: two codes' can be in one unit)
    for s in labs:
        test = units.test_of(s)
        if id(s) not in shown and test in tests \
                and any(isinstance(p, list) and p and _in(day(p[0]), scope) for p in [*(s.get("pts") or []), *(s.get("txt") or [])]):
            out.setdefault((test, common.unit_key(s.get("unit"))),
                           {"lab": _text(common.display_name(test, nick, data.get("labNames") or {}), 200), "unit": _text(units.said(s.get("unit")), 50)})
    return list(out.values())


# (#1695) a link made since lab-aliases.json's "learned" spellings are charted as their lab: its labs picked by the names
# they're charted under then (ALT: every result charted as ALT). One made before has none: its labs are matched against
# the names its results were charted under before ("ALT (SGPT)", "ALT"), so it keeps showing only what it showed
LABS_AS, CHARTED = "labsAs", "charted"
# (#1648) a link made since a test's results in a unit that can't be converted to its chart's are a series named for it
# ("Vitamin D, 25-OH (nmol/L)", units.name_apart), offered in the form beside the test's own: exactly the series ticked,
# by name. One made before had no such choice: its picks bring each unit's, as they did then
TICKED = "ticked"


def _picked(db, pid, scope, labs):
    """The lab series a link shows: every one, or those it picks (scope's "labs"), by the name each went by as the link
    was made (LABS_AS)."""
    pick, as_ = set(scope["labs"]), scope.get(LABS_AS)
    if not pick:
        return labs
    labs = [s for s in labs if isinstance(s, dict)]
    if as_ is None:
        # (#1695) a link made before: each series by the name it was charted under then (a series of "ALT (SGPT)"
        # charted as ALT since is "ALT (SGPT)"'s), so it shows only what it showed, by the name it's charted under now
        return [s for s in labs if (s.get(labmap.JOINED_FROM) or units.test_of(s)) in pick]
    if any(isinstance(n, str) and " ".join(n.split()).lower() in common.learned_alias() for n in pick):
        # (#1695) a link made since that picked a name charted as its lab since ("ALT (SGPT)", picked while it was the
        # only ALT): that lab, as a link made since picks it, so it isn't left blank
        joined = labmap.joined_names(db, pid)
        pick |= {joined[n] for n in pick if n in joined}
    return [s for s in labs if (units.test_of(s) if as_ == CHARTED else s.get("name")) in pick]


def working(db, pid, now=None):
    """How many of the profile's links open now."""
    now = dbm.now() if now is None else now
    return db.execute(f"SELECT COUNT(*) FROM share_links l WHERE l.profile_id=? AND {_working_sql()}", (pid, now)).fetchone()[0]


def create(db, pid, who, label, scope, hours, internet=False):
    """A new link (call inside a transaction); returns (its token, its id). who: the owner's session row. internet
    (#1339): it may be opened through the sharing port."""
    scope = {**scope, LABS_AS: TICKED}   # (#1695, #1648)
    _prune(db, pid)
    now = dbm.now()
    if working(db, pid, now) >= MAX_ACTIVE:
        raise LinkError(f"This profile already has {MAX_ACTIVE} working links. Revoke one first.")
    token = sec.new_token()
    lid = db.execute("""INSERT INTO share_links(profile_id, created_by, created_name, token_hash, label, scope, created, expires,
                                                internet)
                        VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                     (pid, who["id"], who["username"], sec.token_hash(token), crypto.enc(label) if label else None,
                      crypto.enc(json.dumps(scope, separators=(",", ":"), ensure_ascii=False)), now, now + hours * 3600,
                      int(bool(internet)))).lastrowid
    return token, lid


def get(db, pid, lid):
    r = db.execute("SELECT * FROM share_links WHERE id=? AND profile_id=?", (lid, pid)).fetchone()
    return None if r is None else _out(db, r, dbm.now())


def revoke(db, pid, lid, who):
    """Stop a link at once (call inside a transaction). Returns its label, or None if there's no such working one."""
    r = db.execute("SELECT label FROM share_links WHERE id=? AND profile_id=? AND revoked IS NULL", (lid, pid)).fetchone()
    if r is None:
        return None
    db.execute("UPDATE share_links SET revoked=?, revoked_name=? WHERE id=?", (dbm.now(), who["username"], lid))
    return crypto.dec(r["label"]) if r["label"] else ""


def offered(db, pid, uid):
    """The sections the owner's form offers (#225): every one, but a measure only when the profile has some of it."""
    body = records.served(db, pid)
    have = set(measures.offered(measures.context(db, pid, json.loads(body) if body else {}, settings.merged(db, pid, uid))))
    photos = journal_photos.any_attached(db, pid)   # #161: offered only when an entry has some
    plans = insurance.any_plan(db, pid)   # #1137: only when the profile has a plan
    return [{"id": i, "label": l, "what": w} for i, l, w in SECTIONS
            if (i not in measures.IDS or i in have) and (i != "journal_photos" or photos) and (i != "insurance" or plans)]


def lab_names(db, pid, uid):
    """The profile's lab series, to pick from (watch metrics aren't labs): [{name, label}], name the series' (what a link
    keeps), label the name the owner making the link sees it by (#1335: their own rename, else Sanguity's name, else the
    series', as _build labels it), with "renamed" where it's their rename (the form says the series' name beside it
    then), sorted by label."""
    body = records.served(db, pid)
    data = json.loads(body) if body else {}
    names = {s["name"] for s in data.get("labs") or [] if isinstance(s, dict) and isinstance(s.get("name"), str) and s["name"] and not s.get("watch")}
    nick, shown = settings.merged(db, pid, uid).get("labNicknames") or {}, data.get("labNames") or {}   # (#1335: renamed reads Sanguity's names from it)
    labs = [{"name": n, "label": _text(common.display_name(n, nick, shown), 200), **({"renamed": True} if common.renamed(n, nick, shown) else {})}
            for n in names]
    return sorted(labs, key=lambda x: (x["label"].lower(), x["name"].lower()))


# ---------------------------------------------------------------- the holder's side

def find(db, token):
    """The working link this token opens, or None. Anything malformed is simply not found."""
    if not isinstance(token, str) or not 20 <= len(token) <= 100 or not re.fullmatch(r"[A-Za-z0-9_-]+", token):
        return None
    r = db.execute(f"""SELECT l.*, p.name AS profile_name FROM share_links l JOIN profiles p ON p.id = l.profile_id
                       WHERE l.token_hash=? AND {_working_sql()}""", (sec.token_hash(token), dbm.now())).fetchone()
    if r is None and (k := db.execute("SELECT profile_id FROM share_links WHERE token_hash=?", (sec.token_hash(token),)).fetchone()):
        stop_unowned(db, k[0])   # its maker no longer an owner: stopped for good (#590)
    return r


def viewed(db, link, ip, section=None, via=None):
    """Count the view and log it on the profile's activity (call inside a transaction). section: a long section asked
    for in full (#498), logged as a view of it but not counted as another opening of the link. via: "internet" when it
    came through the sharing port (#1339)."""
    more = "" if section else "views=views+1, "
    db.execute(f"UPDATE share_links SET {more}last_viewed=? WHERE id=?", (dbm.now(), link["id"]))
    detail = {"change": "view", "link": link["id"]}
    if link["label"]:
        detail["label"] = crypto.dec(link["label"])
    if section:
        detail["all"] = next(l for i, l, _ in SECTIONS if i == section)
    if via:
        detail["via"] = via   # (#1339) "internet": opened through the sharing port
    activity.log(db, "link", None, link["profile_id"], detail, ip, actor=SHARE_LINK)


def photo(db, link, photo_id):
    """(bytes, media type) of a journal photo this link shows (#161): "Photos in the journal" ticked, and an entry in
    the link's dates lists it. None otherwise."""
    scope = json.loads(crypto.dec(link["scope"]))
    if "journal_photos" not in scope["sections"] or "journal" not in scope["sections"]:
        return None
    pid, day = link["profile_id"], summary.days(db, link["created_by"])   # (as _build's)
    if not any(p.get("id") == photo_id for j in journal.listing(db, pid) if _in(day(j.get("t")), scope)
               for p in j.get("photos") or []):
        return None
    return journal_photos.get(db, pid, photo_id)


def card(db, link, iid, side):
    """(bytes, media type) of a photo of an insurance card this link shows (#1137): Insurance cards ticked. None
    otherwise."""
    if "insurance" not in json.loads(crypto.dec(link["scope"]))["sections"]:
        return None
    return insurance.photo(db, link["profile_id"], iid, side)


def _in(d, scope):
    return bool(d) and (not scope["from"] or d >= scope["from"]) and (not scope["to"] or d <= scope["to"])


def _text(v, n=500):
    return " ".join(bidi.strip(str(v or "")).split())[:n]   # (#1747) shown as typed, whatever was stored


def _named_then(then, to, tz):
    """({key: name} of then, the medications as they were on day to, a link's last (medications.as_on); name(dose)). A dose
    carries its medication's name as it was when the dose was logged or last changed, given by the app and not picked:
    that name when it was by then (tz: the link's maker's zone), else the medication's on that day, or, of one not listed
    by then, its name without a strength or form."""
    at = {m["key"]: m["name"] for m in then}

    def name(dose):
        was, when = str(dose.get("name") or ""), dose.get("changed") or dose.get("at")
        if not when or datetime.fromtimestamp(when, tz).date().isoformat() <= to:
            return was
        return at.get(dose.get("med")) or medications.bare_name(was)
    return at, name


_LATER = re.compile(r"\d+ nights?|last inpatient result .*|inpatient results .*|transferred to .*", re.I)


def _stay_then(e, end, to):
    """A visit's (last day, details) as far as day to, a link's last: of one that ended after it, neither its end nor
    what its details say of it (its nights, its last inpatient result, a transfer to another hospital)."""
    if not to or not end or end <= to:
        return e.get("end"), e.get("sub")
    return None, " · ".join(x for x in str(e.get("sub") or "").split(" · ") if not _LATER.fullmatch(x.strip()))


def shows(link, section):
    """Whether section is one of the link's long ones, which its Show all may ask for in full (#498)."""
    return section in LONG and section in json.loads(crypto.dec(link["scope"]))["sections"]


def build(db, link, today=None, section=None):
    """What the holder of the link sees: the profile's name, the link's terms, and each chosen section, cut to the
    range; a long one, to its latest rows, with how many there are ("cut", #498). section: only that one of the link's
    long sections (shows()), in full, for its Show all. Only fields named here leave the server."""
    out = _plain(_build(db, link, today, section))
    if section:
        return {section: out[section]}
    cut = {}
    for s in LONG:
        got = out.get(s)
        rows = got.get("rows") if isinstance(got, dict) else got
        if isinstance(rows, list) and len(rows) > MANY:
            cut[s] = len(rows)
            out[s] = {**got, "rows": rows[:FIRST]} if isinstance(got, dict) else rows[:FIRST]
    out["cut"] = cut
    return out


def _plain(v):
    """(#1747) v with every text in it (keys too) without direction controls: each name, note, plan and measure the page
    is sent shows as typed, whatever was stored or imported."""
    if isinstance(v, str):
        return bidi.strip(v)
    if isinstance(v, dict):
        return {_plain(k): _plain(x) for k, x in v.items()}
    if isinstance(v, (list, tuple)):
        return [_plain(x) for x in v]
    return v


def _build(db, link, today, section):
    scope, pid = json.loads(crypto.dec(link["scope"])), link["profile_id"]
    if section:   # only that section's records are read and built
        scope = {**scope, "sections": [section]}
    day, tz = summary.days(db, link["created_by"]), summary.time_zone(db, link["created_by"])   # (#1671) its maker's days
    at = lambda t: _text(summary.local_time(t, tz), 25)   # noqa: E731
    when = lambda t: {"t": at(t), **({"offset": o} if (o := summary.utc_offset(t, tz)) else {})}   # noqa: E731 (where the page says a time of day)
    today = today or settings.local_now(db, link["created_by"]).date().isoformat()
    body = records.served(db, pid)
    data = json.loads(body) if body else {}
    events = [e for e in data.get("events") or [] if isinstance(e, dict) and not e.get("hidden")]
    out = {"profile": _text(scope.get(SEEN_AS) or link["profile_name"]),   # (#1678) the name its maker chose, else the profile's
           "expires": link["expires"], "from": scope["from"], "to": scope["to"],
           "sections": [{"id": s, "label": l, "what": SHORT[s]} for s, l, _ in SECTIONS if s in scope["sections"]]}   # #1375
    want = set(scope["sections"])
    # with a last day, the medications as they were then, every strength by itself, where a section names one
    then = medications.as_on(data, scope["to"], tz) if scope["to"] and want & {"medications", "medlog"} else []
    listed, named = _named_then(then, scope["to"], tz) if scope["to"] else ({}, None)

    def rows(kinds, more):   # more: a visit's end and details, which its page shows; a procedure's page shows neither (#576)
        got = []
        for e in events:
            if e.get("k") in kinds and _in(day(e.get("t")), scope):
                end, sub = _stay_then(e, day(e.get("end")), scope["to"])
                if "sub_t" in e and not _in(day(e["sub_t"]), scope):   # (from a visit merged in, edits._merge: said only when that one is in the link's dates)
                    sub = ""
                got.append({**(when(e.get("t")) if more and not e.get("end") else {"t": at(e.get("t"))[:10 if e.get("end") and not end else None]}), "kind": e.get("k"), "title": _text(e.get("title"), 300),
                            **({"end": at(end) or None, "sub": _text(sub, 300)} if more else {})})
        return sorted(got, key=lambda r: r["t"], reverse=True)

    if "visits" in want:
        out["visits"] = rows(VISIT_KINDS, True)
    if "procedures" in want:
        out["procedures"] = rows(PROCEDURE_KINDS, False)
    if "medications" in want:   # the medications the page shows (medications.py: your own among them, your changes
        meds = []               # made, those hidden left out, #1091), each from its first listing to its stop
        on = scope["to"] or today   # (current or not on that day)
        for m in then if scope["to"] else data.get("medications") or []:
            spans = [x for x in m.get("spans") or [] if isinstance(x, dict)]
            known = medications.lead(spans) if spans else None
            words_of = lambda s: "; ".join(map(_text, medications.doses(s, spans, on)))   # noqa: E731, B023 (each set of instructions listed together; called in this turn)
            # (one only no longer listed goes to the day it last was, which its status says)
            start, stop = (spans[0].get("from") if spans else None), m.get("stop") or (known.get("to") if known and medications.unlisted(known) else None)
            if not start or (scope["to"] and start > scope["to"]) or (scope["from"] and stop and stop < scope["from"]):
                continue
            # (#1358) the strength typed in (an own entry's, or a change's to a record's listing), as the drawer shows
            # it: that field alone of the entry. A record's own strength is in its name, the listing's title, already
            typed = _text(medications.typed_strength(m), 100)
            # (#1161) started again after a stop: the last day before each time it wasn't taken, and the day it was again
            off = [{"stopped": medications._shift(a, -1), "again": medications._shift(b, 1)} for a, b in medications.gaps(m) if a <= b]
            # another strength current beside it: a row of its own, each from its own first day
            more = [s for s in medications.beside(spans) if medications.runs(s, on)]
            mine = [(known, {"name": _text(m.get("name") or "Medication", 200), **({"strength": typed} if typed else {}),
                             "instructions": words_of(known),
                             "since": known["from"] if more else start, "until": stop, "status": _text(known.get("status"), 40),
                             **({"gaps": off} if off and not more else {})})]
            mine += [(s, {"name": _text(s.get("title") or "Medication", 200), "instructions": words_of(s),
                          "since": s["from"], "until": s.get("until"), "status": _text(s.get("status"), 40)}) for s in more]
            if unsure := medications.unsure(m, sum(medications.runs(s, on) for s, _ in mine), min(on, today)):
                mine = [(s, {**r, "listed": medications.listed_on(s), "note": unsure} if medications.runs(s, on) else r) for s, r in mine]
            mine.sort(key=lambda x: medications.listed_on(x[0]), reverse=True)
            meds.append([r for _, r in mine])
        out["medications"] = [r for g in sorted(meds, key=lambda g: (g[0]["name"].lower(), g[0]["since"])) for r in g]
    cfg = None

    def owners():   # the settings of the owner who made the link: their units (#225) and the profile's names for labs (#289)
        nonlocal cfg
        cfg = cfg or settings.merged(db, pid, link["created_by"])
        return cfg

    if "results" in want:   # (#289) each lab by the profile's name for it (Settings → Names, else Sanguity's: #1332), with its panel; v: the number, lo and hi its range's, for a sparkline (#299)
        nick, shown = owners().get("labNicknames") or {}, data.get("labNames") or {}
        rdata = {**data, "labs": _picked(db, pid, scope, data.get("labs") or [])}
        panel = {}
        for s in rdata.get("labs") or []:
            if isinstance(s, dict) and s.get("name") and s.get("panel") and not s.get("watch"):
                panel.setdefault(s["name"], _text(s["panel"], 120))
        labs = []
        for s in summary.each(summary._series(rdata, day=day)):   # a lab in two units: each (#781), a result twice once (ranges.copies)
            name = s["name"]
            pts = [{**when(p["t"]), "value": summary.value_text(p), "v": p["v"], "range": summary.range_text(p),
                    "lo": p["lo"], "hi": p["hi"], "flag": summary.out_of_range(p), **({"critical": True} if p.get("critical") else {}), **({"edge": p["edge"]} if p["edge"] else {}),
                    **({"reported": _text(p["reported"], 120)} if p.get("reported") else {}),   # (#1540: shown in another unit)
                    **({"ahead": True} if p["d"] > today else {})}   # dated ahead of its maker's today: never a latest
                   for p in s["pts"] if _in(p["d"], scope)]   # (edge: "<" where its range is "<5", leaving 5 out, #780)
            if pts:
                labs.append({"name": name, "label": _text(common.display_name(name, nick, shown), 200), "panel": panel.get(name, ""),
                             "unit": s["unit"], **({"renamed": True} if common.renamed(name, nick, shown) else {}),   # (#1332: the owner's rename, #1335: not Sanguity's name)
                             "results": pts[::-1]})
        # (#1236) each test's results given in words ("Negative", "No growth": a series' txt, [time, words]) in the
        # link's dates, newest first: with its results above, or a test of its own where it has none (a profile of
        # such results alone said "No lab results in this range")
        words, unsure = {}, []
        for s in rdata.get("labs") or []:
            if not isinstance(s, dict) or not s.get("name") or s.get("watch"):
                continue
            for n, x in enumerate(s.get("txt") or []):
                if isinstance(x, list) and len(x) >= 2 and _in(day(x[0]), scope) and _text(x[1]):
                    words.setdefault(s["name"], []).append({"t": at(x[0]), "value": _text(x[1]), **summary.flag_word(s, n),   # (its own report's flag)
                                                          **({"ahead": True} if day(x[0]) > today else {})})
        for name, said in words.items():
            said = sorted({(w["t"], w["value"]): w for w in sorted(said, key=lambda w: ("flag" in w, "other" in w, "unknown" not in w))}.values(), key=lambda w: w["t"], reverse=True)   # (a copy from two imports once)
            lab = next((x for x in labs if x["name"] == name), None)
            if lab is None:
                lab = {"name": name, "label": _text(common.display_name(name, nick, shown), 200), "panel": panel.get(name, ""), "unit": "",
                       **({"renamed": True} if common.renamed(name, nick, shown) else {}), "results": []}
                labs.append(lab)
            # (#1236) a test whose latest is in words that may be flagged on their report or not: named, for the page's headline
            last = next((w for w in said if w["t"][:10] <= today), None)
            if last and last.get("unknown") and not any(last["t"] < p["t"] and p["t"][:10] <= today for p in lab["results"]):
                unsure.append((not last.get("other"), lab["label"].lower(), lab["label"]))   # (those expecting other words first)
            lab["texts"] = [{k: v for k, v in w.items() if k not in ("unknown", "other")} for w in said]
        if unsure:
            out["notJudged"] = [x[2] for x in sorted(unsure)]
        out["results"] = sorted(labs, key=lambda x: x["label"].lower())
    if "appointments" in want:
        ups = [u for u in data.get("upcoming") or [] if isinstance(u, dict)]
        out["appointments"] = sorted(({**when(u.get("t")), "title": _text(u.get("title"), 300) or "Appointment",
                                       "who": _text(u.get("who"), 200), "where": _text(u.get("where"), 200)}
                                      for u in ups if _in(day(u.get("t")), scope) and day(u.get("t")) >= today),
                                     key=lambda u: u["t"])
    if "journal" in want:   # with where on the body, the group and the day's mood (#161), an entry's medication
        pics = "journal_photos" in want   # (#518) unless it's one hidden by hand (#1093); photos only when ticked
        hid = medications.hidden_test(data)
        out["journal"] = sorted(({**when(j.get("t")), "kind": j.get("kind"), "title": _text(j.get("title"), 300),
                                  "severity": j.get("severity"), "note": str(j.get("note") or "")[:4000],
                                  **({"med": _text(j["med"], journal.MED_MAX)} if j.get("med") and not hid(j["med"]) else {}),
                                  **({"mood": j.get("mood"), "energy": j.get("energy")} if j.get("kind") == "mood" else {}),
                                  **({"where": [journal.REGIONS[w] for w in j["where"] if w in journal.REGIONS]} if j.get("where") else {}),
                                  **({"group": _text(j["group"], 80)} if j.get("group") else {}),
                                  **({"photos": [{"id": p["id"], "alt": _text(p.get("alt"), 300)} for p in j["photos"]]}
                                     if pics and j.get("photos") else {})}
                                 for j in data.get("journal") or [] if isinstance(j, dict) and _in(day(j.get("t")), scope)),
                                key=lambda j: j["t"], reverse=True)
    if "costs" in want:
        num = lambda v: v if isinstance(v, (int, float)) and not isinstance(v, bool) and not common.too_much_money(v) else None
        out["costs"] = sorted(({"t": _text(c.get("d"), 25), "title": _text(c.get("title"), 300), "provider": _text(c.get("prov"), 200),
                                "billed": num(c.get("billed")), "paid": num(c.get("paid")), "owe": num(c.get("owe"))}
                               for c in data.get("costs") or [] if isinstance(c, dict) and _in(summary._day(c.get("d")), scope)),
                              key=lambda c: c["t"], reverse=True)
    mw = [s for s in scope["sections"] if s in measures.IDS]
    if mw:   # (#225) in the units of the owner who made the link
        had = owners()
        if scope["to"] and (goals := targets.of(had)):   # a target set after the link's last day isn't shown
            had = {**had, "person": {**had["person"], "targets": {k: t for k, t in goals.items() if (t.get("on") or "") <= scope["to"]}}}
        held = data
        if named:   # each medication, and each dose of one, by its name on that day: none here for one listed later
            held = {**data, "medications": [{**m, "name": listed.get(m.get("key"))} for m in data.get("medications") or [] if isinstance(m, dict)],
                    "doses": [{**d, "name": named(d)} for d in data.get("doses") or [] if isinstance(d, dict)]}
        c = measures.context(db, pid, held, had)
        out.update(measures.blocks(c, mw, lambda d: _in(d, scope), most=measures.LINK_MOST))
    if "insurance" in want:   # insurance cards (#1137), only when the owner ticked them: not dated, so every plan
        out["insurance"] = [insurance.shared(c) for c in insurance.listing(db, pid)]   # (#1168: its card's fields, no links)
    if "about" in want:   # About this person (#194), only when the owner ticked it
        p = person.of(settings.nest(settings.stored(db, "profile", pid)))
        out["about"] = {"birthDate": p["birthDate"], "sex": person.SEXES[p["sex"]] if p["sex"] else "",
                        "heights": [{"date": h["date"], "cm": h["cm"],
                                     "text": f"{person.text(h['cm'])} ({person.text(h['cm'], 'ftin')})"}
                                    for h in reversed(p["heights"]) if _in(h["date"], scope)]}
    return out
