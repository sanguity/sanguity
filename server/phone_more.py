"""The phone app's More (routes_phone_more.py): what the person changed and how it's undone, what's kept that this version of
the app has no screen for, the profile's own fields with what removing it takes, and the app's notices. The file with
everything in it is phone_export.py's. The screens hold no rule: every sentence and count is worked out here.

Changes: the corrections (edits.py) and same-result decisions (crossmatch.py), those made at once as one. Each is undone by
the route that undoes it elsewhere too. The list is made from the tables, so a change whose record is hidden, or gone with
its import, is here and can be undone.

Also: ON_SCREEN, IN_ALSO and NO_RECORDS have every table of the database, EVENTS every kind of record with no screen, and
SETTINGS_SHOWN, SETTINGS_ALSO and SETTINGS_LOOKS every setting of a profile. tests/test_phone_more.py holds them to what
there is, so a new one has to be put in its place.

A record that can't be read closes none of this: the lists are then made of what can be (_seen), and "unread" says so.
"""
import base64, contextlib, datetime, json, logging, re, sqlite3, threading, unicodedata

from fastapi import HTTPException

from . import (bidi, clock, crypto, cycle_tracking, db as dbm, doc_add, ecg, edits, encounters, insurance, med_reminders, medications, ocr, person, phone, phone_backup,
               phone_damage, phone_meds, phone_reminders, phone_timeline as pt, plainwords, problems, records, series, settings, steady, summary, uploads, watch_store)
from .importers import common
from .phone_timeline import BadCursor, LABEL, _dict, _list, _side
from .plainwords import cut, line, no_day

log = logging.getLogger("sanguity")

ROWS, ROWS_BYTES = 50, 180_000   # changes in one answer, and what they may come to
NONE_SAID = "You haven't changed anything here."
CAME_SAID, GONE_SAID, HIDDEN_SAID = "Came with an export", "Its record isn't here now", "The record is hidden"

LINE_UNREAD = "some that can't be read"
BESIDE_UNREAD = "Some allergies, conditions, medications or appointments can't be read, so they weren't searched."
UNREAD_SAID = "Some of this couldn't be read, so it may not all be here."
SHUT_SAID = "Damaged. Set it again."
ALSO_SAID = "Saved, but this version can't show them. They're in every backup and export."
WORDS = {   # what's counted there: (one, many), in this order
    "claim": ("claim", "claims"), "appointments": ("appointment", "appointments"), "payments": ("payment", "payments"), "bills": ("bill", "bills"), "plans": ("plan year", "plan years"),
    "appeals": ("appeal of a claim or dispute of a bill", "appeals of claims and disputes of bills"),
    "costs": ("mark on a claim or payment", "marks on claims and payments"), "insurance": ("insurance plan", "insurance plans"),
    "journal": ("journal entry", "journal entries"), "photos": ("photo", "photos"), "spots": ("place named for photos", "places named for photos"),
    "workouts": ("workout", "workouts"), "activity": ("day of activity data", "days of activity data"),
    "readings": ("reading taken at home", "readings taken at home"), "ecgs": ("ECG", "ECGs"),
    "rhythm": ("irregular rhythm notification", "irregular rhythm notifications"), "cycle": ("cycle record", "cycle records"),
    "allergies": ("allergy", "allergies"), "no_allergies": ("record of no known allergies", "records of no known allergies"),
    "conditions": ("condition", "conditions"),
    "taken_back": ("allergy or condition taken back or without a name", "allergies and conditions taken back or without a name"), "family": ("family history entry", "family history entries"),
    "weights": ("weight measured at a visit", "weights measured at visits"), "heights": ("height", "heights"),
    "contacts": ("emergency contact", "emergency contacts"), "card": ("emergency card", "emergency cards"),
    "targets": ("target for home readings", "targets for home readings"), "details": ("other detail about the person", "other details about the person"),
    "followups": ("follow-up", "follow-ups"), "requests": ("records request", "records requests"),
    "preps": ("visit prepared for", "visits prepared for"), "prep": ("question or note for a visit", "questions and notes for visits"),
    "rules": ("document rule", "document rules"),
    "undated": ("record without a date", "records without a date"), "other": ("other record", "other records")}
EVENTS = {"claim": "claim", "exercise": "workouts", "ecg": "ecgs", "rhythm": "rhythm", "journal": "journal", "mood": "journal", "cycle": "cycle"}
# every part of the records beside those (importers.OPTIONAL_KEYS): counted as, or None where it's shown or counted elsewhere
PARTS = {"upcoming": "appointments", "outOfPocket": "payments", "problems": None, "clinicWeights": "weights", "familyHistory": "family",
         "milestones": None, "watch": None, "imports": None}   # (problem_counts; Labs' marked days; _also's watch data; which import each came from)
# every table: those with a screen in the app (records in the Timeline, Labs, Medications, Documents, the profile,
# More itself), …
ON_SCREEN = frozenset(("profiles", "imports", "import_undos", "events", "series", "results", "documents", "document_text", "doc_links", "doc_catalog", "doc_tags",
                       "uploads", "upload_files", "jobs", "med_reminders", "med_doses", "med_entries", "med_supply", "edits", "same_results", "settings"))
# … those counted here, each as one of WORDS …
IN_ALSO = {"journal": "journal", "journal_photos": "photos", "journal_spots": "spots", "cost_bills": "bills", "cost_plans": "plans",
           "cost_marks": "costs", "claim_appeals": "appeals", "insurance_plans": "insurance", "family_entries": "family", "followups": "followups",
           "records_requests": "requests", "visit_preps": "preps", "visit_prep_items": "prep",
           "doc_rules": "rules"}
# … and those with none of the person's records: accounts, how files were read, what was looked at, and what a server alone has
NO_RECORDS = frozenset((
    "users", "memberships", "sessions", "devices", "passkeys", "recovery_codes", "signin_failures", "oidc_identities", "activity", "meta",
    "labmaps", "labmap_changes", "csv_maps", "unit_choices", "look_marks", "latest_seen", "news_seen",
    "share_links", "calendar_feeds", "notify_topics", "notify_optins", "notify_sent", "backup_runs", "offsite_copies", "offsite_runs", "update_runs",
    "outside_contacts", "smart_clients", "connections", "connect_pending", "sync_changes", "sync_removed", "sync_skipped"))
SETTINGS_SHOWN = ("person.birthDate", "person.sex", "ranges.overrides", "milestones", "labNicknames")   # (the last two in Labs)
SETTINGS_ALSO = {"person.contacts": "contacts", "person.heights": "heights", "person.targets": "targets", "emergency.card": "card",
                 "person.bloodType": "details", "person.maxHr": "details", "person.dueDate": "details"}
SETTINGS_LOOKS = ("overview.keyLabs", "trends.defaultLabs", "sources", "overview.homeTiles", "summary.ticked", "visitWorkouts", "tabs",
                  "trends.views", "costs.taxStart", "costs.paymentChoices", "journal.groups", "meds.refillLead", "keyDocs")   # how pages show things

NO_FIELD = "There's no such field here."
FOR_ALL = "For every profile on this phone"
UNIT_FIELDS = (("lab", "Lab tests"), ("weight", "Weight"), ("temperature", "Temperature"), ("height", "Height"))   # as Settings has them
LABS_MOST = 500   # labs offered for a range of the person's own
CONFIRM_SAID = "Type {} to remove these records."   # (the name in quotation marks)
EXPORT_SAID = "Anyone with this file can read these records."

DAMAGED_SAID = phone_damage.DAMAGED_SAID
ZONE_SAID = "Your phone is on another time zone now. Doses stay at the same clock times."
DOSES_SAID = phone_meds.DOSES_SAID
ZONE_META = "phone.zone"   # meta, plain: {"year", "offsets"}: the phone's clock against UTC over a year, as of the last opening


def _n(k, words):
    return f"{k:,} {words[0] if k == 1 else words[1]}"


def _and(xs):
    return "".join(xs) if len(xs) < 2 else f"{', '.join(xs[:-1])} and {xs[-1]}"


def _dates(db, uid):
    """How the person's dates are written; the phone's own way where that setting can't be read."""
    try:
        return phone_meds._Dates(summary.time_zone(db, uid), settings.effective(db, None, uid)["dates.format"][0] or "")
    except phone_damage.ERRORS:
        return phone_meds._Dates(None, "")


def _seen(db, pid, tables, make):
    """(make(db), null), or, where some of the profile can't be read, (make of what can be, None with nothing of use, UNREAD_SAID).
    tables: those whose readers pass over what doesn't open, looked at first; the others' raise. Raises what isn't damage."""
    try:
        if not phone_damage.unread(db, pid, tables):
            return make(db), None
    except phone_damage.ERRORS as e:
        if not phone_damage.is_damage(db, pid, e):
            raise
        log.error("a part of More is made of what can be read: %s", type(e).__name__)
    try:
        with phone_damage.readable(db, pid) as (there, _):
            return make(there), UNREAD_SAID
    except phone_damage.ERRORS as e:
        if phone_damage.passing(e):
            raise
        log.error("a part of More couldn't be made: %s", type(e).__name__)
        return None, UNREAD_SAID


# ---------------------------------------------------------------- what the person changed

def _cursor(place):
    return base64.urlsafe_b64encode(".".join(map(str, place)).encode()).decode().rstrip("=")


def _after(text):
    m = None
    with contextlib.suppress(ValueError):
        m = re.fullmatch(r"(-?\d{1,18})\.([012])\.(-?\d{1,18})", base64.b64decode(text + "=" * (-len(text) % 4), altchars=b"-_", validate=True).decode())
    if not m:
        raise BadCursor("Start the list again from the top.")
    return tuple(map(int, m.groups()))


def _as_shown(was):
    """A record's kind, time and title as imported, with the title and kind the Timeline gives it (encounters.tidy)."""
    e = {"id": 0, "k": was.get("k"), "t": was.get("t"), "title": was.get("title")}
    encounters.tidy([e], {})
    return {"k": e["k"] if isinstance(e["k"], str) else None, "t": e["t"], "title": e["title"]}


class _Edits:
    """The profile's corrections, and what's said of each."""
    def __init__(self, db, pid, uid, dates):
        got = pt._ready(db, pid, uid)
        listed = got.edits if got else _list(edits.apply(db, pid, {"events": [], "details": {}, "costs": []}).get("edits"))
        self.times = got.times if got else pt._Times(summary.time_zone(db, uid))
        self.same = {x["id"]: x for x in got.same} if got else {}
        self.kept = {r["id"]: r for r in db.execute("SELECT id, target, created_by, at FROM edits WHERE profile_id=?", (pid,))}
        self.dates, self.edits, self.sets, self.names, self.hidden = dates, [x for x in listed if x["id"] in self.kept], {}, {}, set()
        for x in self.edits:
            batch, target = _dict(x.get("value")).get("batch"), self.kept[x["id"]]["target"]
            self.sets.setdefault(batch if batch and isinstance(batch, str) else x["id"], []).append(x)
            if x["action"] == "rename":
                self.names[target] = _dict(x.get("value")).get("title")
            elif x["action"] == "hide" and x.get("found"):
                self.hidden.add(target)

    def places(self):
        """[(its place in the list, those made at once, the entry itself first and a rule for later records last)]"""
        out = []
        for xs in self.sets.values():
            xs = sorted(xs, key=lambda x: (x["action"] == edits.RULE, x["id"]))
            out.append(((-self.kept[xs[0]["id"]]["at"], 1, -xs[0]["id"]), xs))
        return out

    def _day(self, t):
        """A time of a record as the person's dates are written, None for text that's no time."""
        t = self.times.said(t)
        return t and (self.dates.both(self.dates.instant(t)) if "T" in t else self.dates.on(t))

    def row(self, xs):
        x, act, n = xs[0], xs[0]["action"], sum(y["action"] != edits.RULE for y in xs)
        target, v = self.kept[x["id"]]["target"], dict(_dict(x.get("value")))
        was = _dict(x.get("was"))
        if not isinstance(v.get("k"), str):
            v["k"] = None
        if act not in ("result_day", edits.RULE):
            was = _as_shown(was)
        shown = {**was, "title": self.names.get(target) or was.get("title")} if act not in ("rename", "result_day", edits.RULE) else was
        more = {"other": _as_shown(_dict(x.get("other") or v.get("other")))} if act == "merge" else {}
        made = pt._edit(self, {**x, "was": shown, "value": v, **more})
        said, day = made["said"], self.dates.on(d) if (d := (self.times.said(was.get("t")) or "")[:10]) else None
        since, to = (self._day(made.get(k)) for k in ("from", "to"))
        if act == "hide":
            said = f"Hid {said.removeprefix('Hidden: ')}{f', {day}' if day else ''}"
        elif to:
            said += f"{f' from {since}' if since else ''} to {to}"
        label = "Lab result" if act == "result_day" or was.get("k") == "labitem" else LABEL.get(was.get("k"), "") if isinstance(was.get("k"), str) else ""
        label = label or {"claim": "Claim"}.get(str(was.get("k")), "")
        under = [", ".join(filter(None, (label, None if act in ("hide", edits.RULE) else day)))]
        if n > 1:
            under.append(f"And {n - 1:,} more like it")
        if act != edits.RULE and len(xs) > n:
            under.append("Records added later too")
        if act == "hide" and was.get("k") in edits.LAB_KINDS:
            under.append("Its results stay in Labs")
        here = any(y.get("found") for y in xs)
        if self.kept[x["id"]]["created_by"] is None:
            under.append(CAME_SAID)
        if not here:
            under.append("They aren't joined now" if act == "merge" else "No record here fits it now" if act == edits.RULE
                         else HIDDEN_SAID if target in self.hidden else GONE_SAID)
        return {"id": f"edit-{x['id']}", "said": said, "under": " · ".join(filter(None, under)), "day": _made(self.dates, self.kept[x["id"]]["at"]),
                "undo": {"kind": "edit", "id": x["id"]}, "again": self._again(act, was, since, here or target in self.hidden, n)}

    def _again(self, act, was, since, here, n):
        if not here:
            return "Undo takes this off the list." + (" The record is shown again if it's added again." if act == "hide" else "")
        title, kind = cut(line(was.get("title")), pt.TITLE_MOST), was.get("k") if isinstance(was.get("k"), str) else None
        said = {"hide": "Undo shows the record again.",
                "rename": f"Undo gives back the name “{title}”." if title else "Undo gives back the name it had.",
                "date": f"Undo puts back {since}." if since else "Undo puts back the date it had.",
                "result_day": f"Undo puts the result back on {since}." if since else "Undo puts back the date it had.",
                "not_stay": "Undo makes it a hospital stay again.", "merge": "Undo shows them as two records again.",
                "kind": f"Undo moves it back to {LABEL[kind]}." if kind in LABEL else "Undo moves it back.",
                edits.RULE: "Undo moves those records back, and leaves later ones as they come."}.get(act, "Undo takes this back.")
        return said + (f" All {n:,} are undone together." if n > 1 else "")


def _made(dates, at):
    """The day a change was made, None for a time that's no day (an export's own word)."""
    try:
        return dates.day(at)
    except (OverflowError, ValueError, TypeError):
        return None


def _decided(db, pid):
    return [((-r["at"], 0, -r["id"]), r) for r in db.execute("SELECT id, same, value, created_by, at FROM same_results WHERE profile_id=?", (pid,))]


def _same_row(book, r):
    sides = [_dict(x) for x in _list(_dict(edits._dec(r["value"])).get("sides"))[:2]]
    said = _and([w for x in sides if (w := _side(x))])
    day = next((d for x in sides if (d := book.times.said(x.get("t")))), None)
    here = bool(_dict(book.same.get(r["id"])).get("found"))
    under = [book.dates.on(day[:10]) if day else None, CAME_SAID if r["created_by"] is None else None, None if here else "Its results aren't here now"]
    return {"id": f"same-{r['id']}", "said": f"Marked as {'' if r['same'] else 'not '}the same result{f': {said}' if said else ''}",
            "under": " · ".join(filter(None, under)), "day": _made(book.dates, r["at"]), "undo": {"kind": "same", "id": r["id"]},
            "again": "Undo takes this off the list." if not here else "Undo shows them as two results again." if r["same"]
                     else "Undo lets you say again whether they're the same."}


def changes(db, pid, uid, after=""):
    """{"rows": [{"id", "said", "under", "day", "undo": {"kind", "id"}, "again"}], "next", "said", "unread"}: ROWS of what was changed by
    hand, newest first. day: when it was changed. undo: kind "edit" is DELETE …/edits/{id}, "same" DELETE …/same/{id}, "taking" DELETE …/phone/medications/taking/{id}; again:
    what that does. said: why the list is empty, else null. unread: that some couldn't be read, else null. Raises BadCursor."""
    after = _after(after) if after else None
    got, unread = _seen(db, pid, ("edits", "same_results", "med_entries"), lambda there: _changes(there, pid, uid, after))
    got = got or {"rows": [], "next": None, "said": None}
    return {**got, "said": None if unread else got["said"], "unread": unread}


def _changes(db, pid, uid, after):
    from . import phone_taking   # (it needs the app's routes, which need this)
    book = _Edits(db, pid, uid, _dates(db, uid))
    taken = [((-at, 2, -i), x) for at, i, x in phone_taking.changed(db, pid)]   # (a file's medications marked as stopped or started again)
    names = {m["key"]: m for m in medications.of_records(db, pid) if m.get("key")} if taken else {}
    today = settings.local_now(db, uid).date().isoformat()
    places = [*((p, lambda xs=xs: book.row(xs)) for p, xs in book.places()), *((p, lambda r=r: _same_row(book, r)) for p, r in _decided(db, pid)),
              *((p, lambda p=p, x=x: {**phone_taking.row(names, book.dates, today, x, CAME_SAID), "day": _made(book.dates, -p[0])}) for p, x in taken)]
    some = bool(places)
    places = sorted((p for p in places if after is None or p[0] > after), key=lambda p: p[0])
    rows, size, last = [], 0, None
    for place, make in places[:ROWS]:
        row = make()
        size += len(records._dumps(row))
        if rows and size > ROWS_BYTES:
            break
        rows.append(row)
        last = place
    return {"rows": rows, "next": _cursor(last) if last and last != places[-1][0] else None, "said": None if some else NONE_SAID}


# ---------------------------------------------------------------- what has no screen

def _in_page(data):
    """The counts of what the records themselves hold (records.made)."""
    n, times = {}, pt._Times(None)
    for e in _list(data.get("events")):
        if isinstance(e, dict) and not e.get("hidden"):
            k = e.get("k") if isinstance(e.get("k"), str) else ""
            as_ = EVENTS.get(k) or ("other" if k not in pt.KIND_OF else "undated" if times.instant(e.get("t")) is None else None)
            if as_:
                n[as_] = n.get(as_, 0) + 1
    for part, key in PARTS.items():
        if key:
            n[key] = len(_list(_dict(data.get(part)).get("payments") if part == "outOfPocket" else data.get(part)))
    n["family"] += len(_list(data.get("hiddenFamily")))
    for key, k in problem_counts(data).items():
        n[key] = n.get(key, 0) + k
    return n


def _allergy_rows(data):
    """(the records' rows with a condition that only says none is known ("No known allergies") as the allergy record it is, the rest as
    they are; those of them, not taken back, that say none is known and nothing more, by problems.py's rule, with their words: one that says
    more, "No known drug allergies except penicillin", is an allergy's). One whose name is such a record's code ("716186003", of a file that
    has no words for it) has the code's words."""
    rows, none = [], []
    for p in _list(data.get("problems")):
        its = {"name": p.get("name"), "status": p.get("status")} if isinstance(p, dict) else {}
        if its and p.get("type") != "Allergy" and (problems.none_code(its) or problems._says_none(its)):
            p = {**p, "type": "Allergy", "substance": ""}
        elif isinstance(p, dict) and p.get("type") == "Allergy" and (name := problems._allergy_name(p)) in problems.NKA_CODES:
            p = {**p, "code": name, "substance": problems.NKA_CODES[name], "name": f"Allergy: {problems.NKA_CODES[name]}"}
        rows.append(p)
        if isinstance(p, dict) and p.get("type") == "Allergy" and not problems._WRONG.match(problems._text(p.get("status"))):
            words = problems._says_none(p) or (problems._allergy_name(p) if problems.none_code(p) and not problems._reacted(p) else "")
            if words:
                none.append((p, words))
    return rows, none


def problem_counts(data):
    """The records' allergies and conditions counted, {one of WORDS: how many}: each once whatever says it, the ended ones too, an allergy
    being what the list of them has (_problems); how many say that there's no allergy and nothing more; and how many rows are none of these,
    as they were taken back or have no name."""
    known, n = {"allergies": set(), "conditions": set()}, {"no_allergies": 0, "taken_back": 0}
    rows, none = _allergy_rows(data)
    alone = {id(p) for p, _ in none}
    for p in rows:
        if id(p) in alone:
            n["no_allergies"] += 1
            continue
        p = _dict(p)
        kind = "allergies" if p.get("type") == "Allergy" else "conditions"
        name = line(problems._allergy_name(p) if kind == "allergies" else problems._text(p.get("name"))).casefold()
        if problems._WRONG.match(problems._text(p.get("status"))) or not name:
            n["taken_back"] += 1
        else:
            known[kind].add(name)
    return {**{k: len(x) for k, x in known.items()}, **n}


def _rows(db, table, pid):
    return db.execute(f"SELECT COUNT(*) FROM {table} WHERE profile_id=?", (pid,)).fetchone()[0]


def _also(db, pid):
    """{one of WORDS: how many}, each record in one of them, and of the watch data what can be read."""
    n = dict(records.made(db, pid, "also", None, lambda page, ids: _in_page(steady.loads(page))) or {})

    def add(key, k):
        n[key] = n.get(key, 0) + k
    for table, key in IN_ALSO.items():
        if key != "family" or "family" not in n:   # (its rows are in the records' own list already)
            add(key, _rows(db, table, pid))
    watch, have = watch_store.load(db, pid) or {}, settings.stored(db, "profile", pid)
    days = {p[0] for m in _list(watch.get("metrics")) if isinstance(m, dict) and not str(m.get("key") or "").startswith(watch_store.READ_DAILY)
            for p in _list(m.get("pts")) if isinstance(p, list) and p}
    found = ecg.counts(watch)
    add("workouts", len(_list(watch.get("exercise"))))
    add("activity", len(days))
    add("readings", sum(len(_list(watch.get(k))) for k in watch_store.READINGS))
    add("ecgs", found.get("ecgs", 0))
    add("rhythm", found.get("rhythm", 0))
    add("cycle", cycle_tracking.status(db, pid, "editor")["count"] or 0)
    add("heights", len({h[0] for h in _list(watch.get("heights")) if isinstance(h, list) and h}))
    for key, as_ in SETTINGS_ALSO.items():
        v = have.get(key)
        add(as_, len(v) if isinstance(v, (list, dict)) and as_ != "card" else int(bool(_dict(v).get("saved") if as_ == "card" else v)))
    return {k: n[k] for k in WORDS if n.get(k)}


_PARTLY = re.compile(r"(\d{4})(?:-(\d\d))?")   # a date with no day, or no month


def _since(dates, word, d):
    """{"day", "day_said"} of a problem's date as recorded: "Noted Apr 2, 2019", "Noted Apr 2019" or "Noted 2019"; null where it names none."""
    if no_day(d):
        return {"day": None, "day_said": None}
    with contextlib.suppress(ValueError):
        return {"day": datetime.date.fromisoformat(d).isoformat(), "day_said": f"{word} {dates.on(d)}"}
    part = _PARTLY.fullmatch(d)
    if part and 1 <= int(part[2] or 1) <= 12:
        return {"day": None, "day_said": f"{word} {datetime.date(2000, int(part[2]), 1):%b} {part[1]}" if part[2] else f"{word} {d}"}
    return {"day": None, "day_said": None}


_ALLERGIC = re.compile(r"allerg|anaphyla|hypersensitiv", re.I)   # a condition named as an allergy


def _by_words(rows, words):
    """What rows say, words(row) each, once whatever its case, with the sources of those who say it: [(the words, [sources])]."""
    out = {}
    for p in rows:
        srcs = out.setdefault(words(p).casefold(), (words(p), []))[1]
        if (src := problems._text(p.get("src"))) and src not in srcs:
            srcs.append(src)
    return list(out.values())


_NOTHING = re.compile(r"\W*(?:negative|nil(?: known)?|nkma|unknown allerg(?:y|ies)|(?:allerg(?:y|ies) )?not (?:recorded|known|on file)|allerg(?:y|ies) unknown)\W*", re.I)


def nothing(words):
    """Whether an allergy's or a reaction's words name nothing: those of problems._no_name, and more ("Negative", "Allergies not recorded")."""
    return problems._no_name(words) or len(words) <= 200 and bool(_NOTHING.fullmatch(words))


def _reactions(a):
    """An allergy's reactions; one recorded as "None" is none."""
    return [r for r in a["reactions"] if not nothing(r)]


def _only_none(words):
    """Whether every part of these words says that no allergy is known (problems.py's pattern)."""
    return len(words) <= 200 and bool(problems._all_none(" ".join(words.split()), problems._NONE_SAID))


def _allergy_said(a):
    """An allergy's name (problems.allergies'); one whose words name nothing, or say that none is known, with its note and its reactions, as the
    emergency card has them: "NKDA (Hives)", "No known allergies (noted: Avoid penicillin)"."""
    bare = nothing(a["name"]) or _only_none(a["name"]) or a.get("note")
    return problems.noted(a["name"], line(a.get("note") or ""), 160) + (f" ({', '.join(_reactions(a))})" if bare and _reactions(a) else "")


_SAYS_NO = re.compile(r"\W*(?:no|none|not|den(?:y|ies|ied)|patient)\b", re.I)   # a name that begins so is the record's sentence, not a substance
_TAGS = re.compile(r"\((?:disorder|finding|situation)\)", re.I)
# what's no more of a condition's name than how it was coded: "Latex allergy, unspecified", "…, initial encounter"
_CODED = re.compile(r"(?:,\s*(?:(?:initial|subsequent) encounter|sequela|(?:cause )?unspecified|unspecified (?:seasonality|trigger))\s*)+$", re.I)
_HOW = r"(?:seasonal|perennial|chronic|mild|moderate|severe|intermittent|persistent)"
_ILL = r"(?:rhinitis|conjunctivitis|rhinoconjunctivitis|asthma|(?:contact )?dermatitis)"
_AIR = r"(?:pollens?|dust(?: mites?)?|(?:animal )?dander|mou?lds?|grass(?:es)?|trees?|weeds?|animal (?:\(cat\) \(dog\) )?hair|other allergens?)"
_OTHER = r"(?!(?:and|or|but|with|in|of|to|be|not|no|never|cannot|can|could|yet|still|unable|cause|causes|\w+ly)\b)[\w-]+"   # a word of what it's to, and none that turns it round
_ONE = rf"(?:(?:{_OTHER} ){{1,2}}allerg(?:y|ies)|(?:allergy|allergic reaction|anaphylaxis|hypersensitivity) to {_OTHER}(?: {_OTHER})?)"
# the names with an allergy word that are no allergy to something, each the whole of a name: whatever says more than one of these is named (_names_one)
_NOT_ONE = tuple(re.compile(x, re.I) for x in (
    # a disease, with what's in the air as its cause and no other
    rf"(?:{_HOW} )*(?:(?:non[- ]?)?allergic (?:{_HOW} )*{_ILL}|{_ILL}, (?:non[- ]?)?allergic|(?:hypersensitivity pneumonitis|(?:dentin(?:e|al)?|carotid sinus|visceral) hypersensitivity))"
    rf"(?:,? {_HOW})*(?: due to {_AIR}(?:(?:,|,? and|,? or) {_AIR})*)?",
    # a visit or a test
    r"(?:encounter for )?(?:negative )?allergy (?:test(?:s|ing)?|shots?|immunotherapy)(?:[:,]? negative| \(negative\))?",
    # somebody else's
    r"family history of (?!.*\b(?:and|but|with|plus|also|personal|patient|has)\b)[\w'’-]+(?: [\w'’-]+)*",
    # none after all
    rf"{_ONE}(?: (?:was|is|has been))? ruled out|ruled out {_ONE}",
    # none known, or that they were asked about
    r"allerg(?:y|ies)[:,]? (?:nk[df]?a|nil(?: known)?|none(?: known)?|no known|reviewed)"))
_LISTED = re.compile(r"allerg(?:y|ies): ?", re.I)
_ABOUT = re.compile(r"\b(?:allerg\w*|anaphyla\w*|hypersensitiv\w*|to|of|due|caused|by|after|from|with|and|reactions?|disorders?|conditions?|shock|status|personal|history|substances?|seasonal|multiple|severe|mild|moderate|known|other|unspecified|unknown|"
                    r"active|current|possible|suspected|acute|chronic)\b|[^\w\s]", re.I)   # of a condition's name, all but what it's to


def _plain_or_quoted(name):
    """A name within the app's own sentence: in quotes where its words would read as the app's ("No active allergies")."""
    name = cut(line(name), 60)
    return f"“{name}”" if _SAYS_NO.match(name) or common._NKA.match(name) else name


def _told_by(name):
    """A name without what its code list adds."""
    name = " ".join(_TAGS.sub(" ", name).split())
    return name[:-200] + _CODED.sub("", name[-200:])


def _to(name):
    """The words of what an allergy is to, for telling one substance named twice: "Allergy to Penicillins (disorder)" is "Penicillin"'s."""
    return frozenset(w.removesuffix("s") for w in _ABOUT.sub(" ", _told_by(name)).casefold().split())


def _anaphylaxis(words):
    return "anaphyla" in words.casefold() and not problems._NOT.search(words)


def _names_one(name):
    """Whether a condition is named as an allergy to something: every one with an allergy word, but where that's all it says, or its whole name is one
    of the forms of _NOT_ONE or says that none is known. One too many is a nuisance, one too few is harm."""
    if not _ALLERGIC.search(name) or not _to(name):
        return False
    name = _told_by(name).rstrip(" .,;:")
    if len(name) > 200:   # (no form's)
        return True
    none = _LISTED.sub("", name, count=1) if _LISTED.match(name) else name
    return not (any(x.fullmatch(name) for x in _NOT_ONE) or nothing(none) or _only_none(none))


def _in_a_line(allergies, conditions, unread):
    """[each allergy as the Overview's line names it]: those listed (problems.allergies'), but one that names nothing and gives no reaction; and
    the conditions that name what an allergy is to (_names_one), "Allergy to penicillin", in quotes as they're recorded, where no other is to the same. First the
    severe ones, by the record's words for it or an anaphylaxis; of these and of the rest, those listed before the conditions. unread: whether an allergy can't be read."""
    named = sorted(((not _anaphylaxis(name), name, _to(name)) for c in conditions if c["active"] and _names_one(name := line(c["name"]))), key=lambda x: x[0])
    out, had, worst = [], set(), {to for mild, _, to in named if not mild}
    for a in allergies:
        name, reactions = line(a["name"]), _reactions(a)
        nameless = nothing(name)
        if name and (reactions or not nameless):
            said = f"one without a name ({', '.join(reactions)})" if nameless else _allergy_said(a)
            severe = problems.grave(a["severity"]) or problems.high(a["criticality"]) or any(map(_anaphylaxis, reactions)) or _to(name) in worst
            out.append((not severe, False, nameless, name.casefold(), _plain_or_quoted(said)))
            had.add(_to(name))
    for mild, name, to in named:
        if to not in had:
            out.append((mild, True, False, name.casefold(), f"“{cut(name, 60)}”"))
            had.add(to)
    return [said for *_, said in sorted(out)] + ([LINE_UNREAD] if unread and (out or unread != "maybe") else [])


def _dated(p):
    """A row with its date as its file wrote it, "2010" where it has a year alone (importers' "dated"), not the day it's kept as."""
    written, date = p.get("dated"), p.get("date")
    return {**p, "date": written} if isinstance(written, str) and isinstance(date, str) and _PARTLY.fullmatch(written) and date.startswith(written) else p


def written_alone(p):
    """(a problem's date as its file has it, "Since 2010") where that has no day ("Noted 2010" of an allergy); None for any other."""
    q = _dated(p)
    return None if q is p else (q["date"], _since(None, "Noted" if p.get("type") == "Allergy" else "Since", q["date"])["day_said"])


def _level(a):
    """How bad an allergy is by its records, as the doctor summary has it ("Severe · Criticality: High"); that some say it ended is said apart."""
    return summary.allergy_level({k: v for k, v in a.items() if k != "ended"})


def _also_ended(name, said):
    """"Penicillin is also recorded as resolved by Hospital B.": of one that's listed, what other records say. said: [(status, [sources])]."""
    return f"{name} is also recorded " + " and ".join(f"as {status.lower()}" + (f" by {', '.join(srcs)}" if srcs else "") for status, srcs in said) + "."


def _problems(data, metas):
    """What a profile's records say of its allergies and conditions, by the rules of the emergency card and the doctor summary (problems.py), but that no allergy
    record that wasn't taken back goes unsaid: {"allergies", "conditions": [[name, date]] (an allergy's
    reactions and how bad it is after them), "none": the records that wholly say none is known, each in its words
    with those who recorded these; "ended", "past": those not current; "allergies_ended", "conditions_ended":
    of those listed, what other records say ended; "only_none": whether none known is all they say of allergies, "unread": whether a row can't be read;
    "line": _in_a_line's; "names": {"allergies", "conditions"}, every name there is, ended or not}. metas: the imports' own."""
    left, isnt = [], lambda p: bool(problems._WRONG.match(problems._text(p.get("status"))))   # taken back
    for m in metas:
        records.meta_of(m, left)
    every, none = _allergy_rows(data)
    alone, over = {id(p) for p, _ in none}, lambda p: bool(problems._ENDED.match(problems._text(p.get("status"))))
    rows = [p for p in every if isinstance(p, dict) and id(p) not in alone]
    as_written = {"problems": [_dated(p) for p in rows]}
    allergies, conditions = problems.allergies(as_written)[0], problems.conditions(as_written)
    listed = {a["name"].lower() for a in allergies}
    past = problems.allergies({"problems": [{**p, "status": ""} for p in rows if p.get("type") == "Allergy" and not isnt(p) and problems._allergy_name(p).lower() not in listed]})[0]
    ended = {a["name"].lower(): f"“{_allergy_said(a)}”" if common._NKA.match(a["name"]) else _allergy_said(a) for a in past}   # ("No known drug allergies except penicillin")
    for p, words in none:
        if over(p):
            ended.setdefault(words.lower(), f"“{words}”")
    said = {id(p): words for p, words in none}
    current = [p for p, _ in none if not over(p)]
    blind = any(p.get("type") == "Allergy" and not isnt(p) and not over(p) and not line(problems._allergy_name(p)) and not problems._reacted(p) for p in rows)
    dropped = any(x[:2] == ("meta", "problems") for x in left)   # (a row that's nothing readable may be an allergy or a condition)
    nameless = [{"name": "None", "reactions": problems.reactions(p), "severity": problems._text(p.get("severity")), "criticality": problems._text(p.get("criticality"))}
                for p in rows if p.get("type") == "Allergy" and not isnt(p) and not over(p) and not line(problems._allergy_name(p)) and problems._reacted(p)]
    was = {}   # {a current condition: the rows that say it isn't}
    for p in rows:
        if p.get("type") != "Allergy" and not isnt(p) and problems._status(p) not in problems._CURRENT:
            was.setdefault(problems._text(p.get("name")).casefold(), []).append(p)
    return {"allergies": [[_allergy_said(a), a["date"], "" if _allergy_said(a) != a["name"] else ", ".join(_reactions(a)), _level(a)] for a in allergies], "conditions": [[c["name"], c["since"]] for c in conditions if c["active"]],
            "none": "; ".join(w + (f" (as recorded by {', '.join(srcs)})" if srcs else " (as recorded)") for w, srcs in _by_words(current, lambda p: said[id(p)])),
            "ended": sorted(ended.values(), key=lambda w: w.strip("“").lower()),
            "past": [f"{c['name']} ({c['status']})" for c in conditions if not c["active"]],
            "allergies_ended": [_also_ended(_allergy_said(a), a["ended"]) for a in allergies if a.get("ended")],
            "conditions_ended": [_also_ended(c["name"], _by_words(was[c["name"].casefold()], lambda p: problems._text(p.get("status"))))
                                 for c in conditions if c["active"] and c["name"].casefold() in was],
            "only_none": bool(current) and not (allergies or ended or any(_ALLERGIC.search(problems._text(p.get("name"))) for p in rows if not isnt(p))),
            "line": _in_a_line([*allergies, *nameless], conditions, blind or dropped and "maybe"),
            "names": {k: list(dict.fromkeys(n for p in every if isinstance(p, dict) and not isnt(p) and (p.get("type") == "Allergy") == (k == "allergies")
                                            and (n := line(problems._allergy_name(p) if k == "allergies" else problems._text(p.get("name")))))) for k in ("allergies", "conditions")},
            "unread": dropped or any(not isnt(p) and not line(problems._allergy_name(p) if p.get("type") == "Allergy" else problems._text(p.get("name"))) for p in rows)}


def _read_problems(there, pid):
    metas = lambda: [m for m, in there.execute("SELECT meta FROM imports WHERE profile_id=? ORDER BY id", (pid,))]   # noqa: E731
    return records.made(there, pid, "problems", None, lambda page, ids: _problems(steady.loads(page), metas())) or _problems({}, ())


def _problems_told(db, pid):
    return _seen(db, pid, ("imports",), lambda there: _read_problems(there, pid))


def elsewhere(db, pid, q):
    """([a sentence of where it is, for each kind of what's kept beside the records with q (ocr._flat's) in its name], one that some can't be
    read, or None), for a search of the Timeline: allergies and conditions, medications typed in or renamed, and appointments."""
    def make(there):
        got = _read_problems(there, pid)
        meds = [phone_meds.called({**m, "own": m if m["own"] else None}) for m in medications.listing(there, pid) if m.get("name") and not m.get("hidden")]
        ahead = records.made(there, pid, "appointment names", None, lambda page, ids: [line(u.get("title")) or "Appointment" for u in _list(steady.loads(page).get("upcoming")) if isinstance(u, dict)])
        return {**got["names"], "medications": meds, "appointments": ahead or []}, got["unread"]
    got, unread = _seen(db, pid, ("imports", "med_entries"), make)
    (names, bad), out = got or ({}, True), []
    for k, where in (("allergies", "the allergies, under More, Also saved"), ("conditions", "the conditions, under More, Also saved"), ("medications", "your medications, under Medications"),
                     ("appointments", "the appointments, which this version can't list")):
        found = [_plain_or_quoted(n) for n in dict.fromkeys(names.get(k, ())) if q in ocr._flat(n)]
        if found:
            out.append(f"{_and(found[:3] + ([f'{len(found) - 3:,} more'] if len(found) > 3 else []))} {'is' if len(found) == 1 else 'are'} among {where}.")
    return out, BESIDE_UNREAD if bad or unread else None


def _named(db, pid, uid):
    """{"allergies", "allergies_said", "allergies_none", "conditions", "conditions_said"} (also), and whether something of them can't be read. Both lists are null
    where nothing is known of them: an empty one says that the records name none."""
    got, unread = _problems_told(db, pid)
    if got is None:
        return {"allergies": None, "allergies_said": None, "allergies_none": False, "conditions": None, "conditions_said": None}, True
    dates, unread = _dates(db, uid), bool(unread or got["unread"])

    def said(*parts):
        return line(" ".join(x for x in parts if x)) or None
    return {"allergies": [{"name": line(name), "reactions_said": line(reactions) or None, "severity_said": line(level) or None, **_since(dates, "Noted", d)}
                          for name, d, reactions, level in got["allergies"] if line(name)],
            "allergies_said": said(f"{got['none']}." if got["none"] and not unread else "",   # (one that can't be read may be an allergy)
                                   *got["allergies_ended"],
                                   f"Recorded as resolved or inactive: {', '.join(got['ended'])}." if got["ended"] else ""),
            "allergies_none": got["only_none"] and not unread,
            "conditions": [{"name": line(name), **_since(dates, "Since", d)} for name, d in got["conditions"] if line(name)],
            "conditions_said": said(*got["conditions_ended"], f"Recorded as not current: {', '.join(got['past'])}." if got["past"] else "")}, unread


def allergies_said(db, pid, uid):
    """The Overview's line, {"said": "Allergies: Latex, Penicillin, Zinc and 2 more"}, or None where none is recorded: it never says that there's none."""
    names = (_problems_told(db, pid)[0] or {"line": []})["line"]
    if not names:
        return None
    last = names[-1:] if names[-1] == LINE_UNREAD else []
    names = names[:len(names) - len(last)]
    more = [f"{len(names) - 3:,} more"] if len(names) > 3 else []
    return {"said": "Allergies: " + (_and([*names[:3], *more, *last]) if more or last else ", ".join(names))}


def also(db, pid, uid):
    """{"said", "kinds": [{"kind", "n", "said": "212 claims"}], "allergies", "allergies_said", "allergies_none", "conditions",
    "conditions_said", "unread"}: what's kept and has no screen in this version of the app, the Timeline's "later" among it; said: where it is all the same, null with none.
    allergies and conditions: those the emergency card and the doctor summary have, all of them in their order, [{"name", "day", "day_said":
    "Noted Apr 2, 2019"}], an allergy with "reactions_said" ("Hives, Swelling") and "severity_said" ("Severe · Criticality: High") too, null where no
    record gives them; day null where the record names no whole day, both null without a date; null instead of a list where nothing can
    be told of them. The two: what else records say, null with nothing: that none is known, in the words of each
    that says so, that one listed ended by others, and those that ended. allergies_none: that
    allergies_said says nothing but that none are known. kinds counts allergies and conditions only where their list is null."""
    watched = phone_damage.watch_opens(db, pid)
    n, unread = _seen(db, pid, IN_ALSO, lambda there: _also(there, pid))
    named, some = _named(db, pid, uid)
    n = {k: x for k, x in (n or {}).items() if named.get("allergies" if k == "no_allergies" else k) is None}   # (those with a list aren't counted beside it)
    unread = unread or (UNREAD_SAID if some or not watched or shut(db, pid) & set(SETTINGS_ALSO) else None)
    return {"said": ALSO_SAID if n else None, "kinds": [{"kind": k, "n": x, "said": _n(x, WORDS[k])} for k, x in n.items()], **named, "unread": unread}


# ---------------------------------------------------------------- the profile

def _range_said(r):
    lo, hi = (x if x is None else series._js(x) for x in (r["low"], r["high"]))
    said = f"{lo} to {hi} {r['unit']}" if lo and hi else f"{lo} {r['unit']} or more" if lo else f"{hi} {r['unit']} or less"
    a, b = r["ageFrom"], r["ageTo"]
    ages = None if a is None and b is None else f"age {a} and over" if b is None else f"up to age {b}" if a is None else f"ages {a} to {b}"
    return f"{r['lab']}: " + ", ".join(filter(None, (said, None if r["sex"] == "any" else r["sex"], ages)))


def _choices(of):
    return [{"value": k, "said": v} for k, v in of.items()]


def _labs(db, pid):
    """[{"name", "unit"}] of the labs a range of the person's own can be for: as the records name them, in numbers."""
    def make(page, ids):
        found = {(s["name"], s["unit"]) for s in _list(steady.loads(page).get("labs")) if isinstance(s, dict) and s.get("pts") and not s.get("watch")
                 and s.get("panel") != "Vitals" and all(isinstance(s.get(k), str) and 0 < len(s[k]) <= most for k, most in (("name", 120), ("unit", 30)))}
        return [{"name": n, "unit": u} for n, u in sorted(found, key=lambda x: (x[0].casefold(), x))][:LABS_MOST]
    return records.made(db, pid, "range labs", None, make) or []


def profile(db, pid, uid):
    """{"fields": [{"key", "label", "said", "value", "options", "kind", "under"}], "removing": {"said", "backup", "confirm"},
    "export": {"said"}, "unread"}. Whatever can't be read, the name, "removing" and "export" are there; a field that can't be says
    SHUT_SAID over its default, and can be set again; unread says it too, else null. kind: "text", "day" (value YYYY-MM-DD or ""), "choice" (value one of options, [{value, said}]) or
    "ranges": value the rows as they're set, whole; "rows" each in words; "columns" [{key, label, options}] of a row; "labs"
    [{name, unit}] to choose one from."""
    row = db.execute("SELECT name FROM profiles WHERE id=?", (pid,)).fetchone()
    if row is None:   # (lost, or removed meanwhile)
        phone_damage.refuse_gone(db, pid)
        raise HTTPException(404, "No such profile.")
    name = row["name"]
    whole = {"key": "name", "label": "Name", "said": name, "value": name, "options": None, "kind": "text", "under": None}
    fields, unread = _seen(db, pid, (), lambda there: _fields(there, pid, uid))
    gone = shut(db, pid, uid)
    fields = [{**f, "said": SHUT_SAID} if _SET_BY.get(f["key"], "units") in gone else f for f in fields or []]
    unread = unread or (UNREAD_SAID if gone & {"units", *_SET_BY.values()} else None)
    return {"fields": [whole, *fields], "removing": {"said": _removing(db, pid, name), "backup": _backup(db, pid, uid), "confirm": CONFIRM_SAID.format(_quoted(name))},
            "export": {"said": EXPORT_SAID}, "unread": unread}


_SET_BY = {"birthDate": "person.birthDate", "sex": "person.sex", "ranges": "ranges.overrides"}   # (the others: the person's units)


def shut(db, pid, uid=None):
    """The settings of the profile, and of person uid, that can't be read: at their defaults, and none of them is said to be unset."""
    out = set()
    try:
        for r in db.execute("SELECT key, value, sealed FROM settings WHERE profile_id=? OR (profile_id IS NULL AND user_id=?)", (pid, uid)):
            s = settings.SETTINGS.get(r["key"])
            try:
                if s and not s.by_profile:
                    settings._value(s, r)
            except settings._unread():
                out.add(r["key"])
    except sqlite3.DatabaseError as e:
        if phone_damage.passing(e):
            raise
        out |= {"units", *_SET_BY.values()}
    return out


def _fields(db, pid, uid):
    """The profile's fields but its name (profile)."""
    cfg = settings.merged(db, pid, uid)
    of, units, rows = person.of(cfg), cfg["units"], _dict(cfg.get("ranges")).get("overrides") or []

    def field(key, label, said, value, kind, options=None, **more):
        return {"key": key, "label": label, "said": said, "value": value, "options": options, "kind": kind, "under": None, **more}
    fields = [field("birthDate", "Birth date", _dates(db, uid).on(of["birthDate"]) if of["birthDate"] else person.SEXES[""], of["birthDate"], "day"),
              field("sex", settings.SETTINGS["person.sex"].label, person.SEXES[of["sex"]], of["sex"], "choice", _choices(person.SEXES))]
    for part, label in UNIT_FIELDS:
        options = settings.UNIT_CHOICES[part]
        fields.append(field(f"units.{part}", label, options[units[part]], units[part], "choice", _choices(options), under=FOR_ALL))
    fields.append(field(
        "ranges", settings.SETTINGS["ranges.overrides"].label, _n(len(rows), ("range", "ranges")) if rows else "None", rows, "ranges",
        under="Used only for results whose report gives none", rows=[_range_said(r) for r in rows], labs=_labs(db, pid),
        columns=[{"key": k, "label": label, "options": _choices({"any": "Anyone", "female": "Female", "male": "Male"}) if k == "sex" else None}
                 for k, label in (("lab", "Lab"), ("unit", "Unit"), ("sex", "Sex"), ("ageFrom", "Age from"), ("ageTo", "Age to"), ("low", "Low"), ("high", "High"))]))
    return fields


SAME_NAME_SAID = "There's already {} {} on this phone. Give this one another name, like “{}”."


def own_name(db, name, pid=None):
    """Refused where nothing of name shows, or another person on the phone has name, whatever its spaces and capital letters, its characters that don't show and
    letters of another width: 409 for a new one, 400 for profile pid.
    One that shares its name already may keep it, written another way too."""
    def same(x):
        x = " ".join(unicodedata.normalize("NFKC", bidi.strip(x or "")).split())
        x = "".join(c for c in plainwords._UNSEEN.sub("", x) if c not in doc_add._BLANK and unicodedata.category(c) != "Cf")
        return " ".join(x.casefold().split())
    if not same(name):
        raise HTTPException(400, "Type a name.")
    there = {i: n for i, n in db.execute("SELECT id, name FROM profiles")}
    if same(name) == same(there.pop(pid, None)):
        return
    taken = {same(n): n for n in there.values()}
    if had := taken.get(same(name)):
        ends = (*(f" {c}." for c in "BCDEFGHIJKLMNOPQRSTUVWXYZ"), *(f" {n}" for n in range(2, len(taken) + 3)))
        other = next(x for x in (line(had)[:80 - len(end)].rstrip() + end for end in ends) if same(x) not in taken)
        raise HTTPException(400 if pid else 409, SAME_NAME_SAID.format("an" if had[:1].upper() in "AEIO" else "a", line(had), line(other)))


def set_field(db, pid, s, request, key, value):
    """Change one field, by the app's own route for it, with its checks and its words. HTTPException for what it doesn't take."""
    from . import main, routes_person, routes_settings   # (main imports this module's routes)
    unit = key.removeprefix("units.") if isinstance(key, str) and key.startswith("units.") else None
    if not isinstance(key, str) or key not in ("name", "birthDate", "sex", "ranges") and unit not in settings.UNIT_CHOICES:
        raise HTTPException(400, NO_FIELD)
    if key != "ranges" and not isinstance(value, str):
        raise HTTPException(400, "Give this as text.")
    if key == "name":
        main.rename_profile(pid, main.ProfileIn(name=value), request, s, db)
        return
    setting = _SET_BY.get(key, "units")
    was = _kept(db, setting, pid, s["id"])
    try:
        if key in ("birthDate", "sex"):
            routes_person.change(pid, routes_person.Details(**{key: value}), request, s, db)
        else:
            cfg = settings.merged(db, pid, s["id"])
            now = cfg["units"] if unit else _dict(cfg.get("ranges")).get("overrides") or []
            routes_settings.change(pid, setting, routes_settings.Value(value={**now, unit: value} if unit else value, was=now), request, s, db)
    except phone_damage.ERRORS as e:   # those routes read the profile once they've saved: what's saved is answered as saved
        if phone_damage.passing(e) or _kept(db, setting, pid, s["id"]) == was and _in_force(db, setting, pid, s["id"], unit) != value:
            raise
        log.error("a field was saved, and the profile couldn't all be read: %s", type(e).__name__)


def _kept(db, setting, pid, uid):
    """A setting's row as it's kept: another one once it's saved again, as it's sealed anew."""
    return [tuple(r) for r in db.execute("SELECT value, sealed, changed FROM settings WHERE key=? AND (profile_id=? OR (profile_id IS NULL AND user_id=?))",
                                         (setting, pid, uid))]


def _in_force(db, setting, pid, uid, unit):
    v = settings.effective(db, pid, uid)[setting][0]
    return _dict(v).get(unit) if unit else v


def _files(db, pid):
    """(how many files the records have: documents, photos, insurance cards; how many picked files they came from)."""
    docs = {crypto.dec(p) for p, in db.execute("SELECT path FROM documents WHERE profile_id=?", (pid,))}
    return len(docs) + _rows(db, "journal_photos", pid) + len(insurance.stored(db, pid)), len(uploads.stored_files(db, pid))


def _all_of_it(db, pid):
    """Everything in the profile, counted in words: hidden and corrected records too."""
    kinds = [_dict(records._dec(b)).get("k") for b, in db.execute("SELECT body FROM events WHERE profile_id=?", (pid,))]
    words = sum(len(_list(_dict(records._dec(b)).get("txt"))) for b, in db.execute("SELECT body FROM series WHERE profile_id=?", (pid,)))
    files, picked = _files(db, pid)
    n = _also(db, pid)
    of = [(sum(k != "labitem" for k in kinds), ("record", "records")), (_rows(db, "results", pid) + words, ("lab result", "lab results")),
          (files, ("file", "files")), (picked, ("file they came from", "files they came from")),
          (_rows(db, "med_reminders", pid), ("medication reminder", "medication reminders")), (_rows(db, "med_doses", pid), ("logged dose", "logged doses")),
          (_rows(db, "med_entries", pid), ("medication you added or changed", "medications you added or changed")),
          (_rows(db, "med_supply", pid), ("medication's supply settings", "medications' supply settings")),
          *((x, WORDS[k]) for k, x in n.items() if k not in ("claim", "undated", "other", "photos")),   # (these are among the records and files)
          (_rows(db, "edits", pid) + _rows(db, "same_results", pid), ("correction", "corrections"))]
    return [_n(*x) for x in of if x[0]]


def _quoted(name):
    return f"“{cut(line(name), pt.NAME_MOST)}”"


def _removing(db, pid, name):
    whose, all_ = _quoted(name), None
    try:
        all_ = _all_of_it(db, pid)
        if not all_ and str(pid) not in phone_backup._filled(db):
            return f"This removes {whose} from this phone. Nothing was added to it."
    except phone_damage.ERRORS as e:   # damaged: removing it takes no less
        log.error("what a profile holds couldn't be counted: %s", type(e).__name__)
    return f"It can't be undone. This removes everything in {whose} from this phone{f': {_and(all_)}' if all_ else ''}."


def _backup(db, pid, uid):
    """When the last backup was, and whether it has all of this profile."""
    try:
        saved = phone_backup._saved(db)
    except phone_damage.ERRORS as e:
        if phone_damage.passing(e):
            raise
        return "It can't be told when a backup was last saved."
    if saved is None:
        return "No backup has been saved."
    said = f"The last backup was saved on {_dates(db, uid).date(int(saved['at']))}"
    try:
        was, now = _dict(saved.get("held")).get(str(pid)), phone_backup._held(db).get(str(pid))
    except sqlite3.DatabaseError as e:
        if not phone_backup._corrupt(e):
            raise
        return f"{said}. It can't be told whether it has everything in this profile."
    if was == now:
        return f"{said}, and has everything in this profile."
    if saved.get("held") is not None and was is None:
        return f"{said}. This profile isn't in it."
    return f"{said}. This profile has changed since, so it doesn't have everything."


# ---------------------------------------------------------------- the app's notices

_lock = threading.Lock()
_told = None   # the day this opening told of another time zone


def begins():
    """As the engine starts, before phone.mend_indexes."""
    global _told
    _told = None
    phone_damage.begins()


def _clock(year):
    zone = series._Zone(None)
    return [zone.offset((datetime.date(year, m, d).toordinal() - series._EPOCH) * series.DAY_MS) for m in range(1, 13) for d in (1, 15)]


def _doses_go_on(db, uid):
    """Whether a schedule on this phone has a dose today or later."""
    for pid, *_ in phone_damage.people(db)[0]:
        lines = [r for r in med_reminders.listing(db, pid) if r["times"] and r["from"] and not r["paused"] and not r["asneeded"]]
        if lines:
            b = phone_meds._Book(db, pid, uid)
            meds, listed = {m["key"]: m for m in b.meds}, {m.get("key"): m for m in _list(b.data.get("medications"))}
            if any(phone_reminders._Line(pid, b, r, meds[r["med"]], listed[r["med"]]).goes_on(b.today) for r in lines if r["med"] in meds and r["med"] in listed):
                return True
    return False


def _logged_elsewhere(db, uid):
    """Whether anyone's dose was logged elsewhere of late (phone_meds.logged_elsewhere)."""
    return any(phone_meds.logged_elsewhere(phone_meds._Book(db, pid, uid)) for pid, *_ in phone_damage.people(db)[0])


def _noted(db):
    """ZONE_META's value, None with none or one that isn't as it's written here (a restored file's may hold anything)."""
    with contextlib.suppress(ValueError, TypeError, RecursionError):
        was = json.loads(dbm.meta_get(db, ZONE_META) or "null")
        if isinstance(was, dict) and type(was.get("year")) is int and 1950 <= was["year"] <= 2200:
            return was
    return None


def _another_zone(db, uid):
    """Whether to say that the phone's clock runs by another zone than at the last opening: once, all through that opening's
    day. With no doses to come there's nothing to say, and the zone is noted all the same."""
    global _told
    with _lock:
        today, was = clock.today(), _noted(db)
        if was and was.get("offsets") == _clock(was["year"]):
            return _told == today
        told = was is not None and _doses_go_on(db, uid)
        with dbm.transaction(db):
            dbm.meta_set(db, ZONE_META, json.dumps({"year": today.year, "offsets": _clock(today.year)}))
        _told = today if told else None
        return told


def notices(db, uid):
    """[{"id", "said"}], what the Overview says above everything else: "damaged", which leads to the export; "settings", those at
    their defaults as they can't be read, which leads to the profile; then "zone", with "doses_said", a second sentence, where a
    dose of late was logged elsewhere. The first two are in /api/me's "damaged" in the same words (phone.told), for the screens without these: only one of the two is shown. Damaged is a fault found in the database,
    never a check that couldn't be made; without one, a record that couldn't be read since the app opened and still can't be, or
    that the start found lost, a profile's or not; a person who may be missing is said there too. Never inside a transaction, as it may note the zone."""
    said, lost = None, ""
    try:
        said = phone.TOLD_SAID if phone.faulty() else DAMAGED_SAID if phone_damage.met(db) else phone_damage.others_said()
        lost = settings.lost_said(db, uid)
    except phone_damage.ERRORS as e:
        said = said or (None if phone_damage.passing(e) else DAMAGED_SAID)
    said = " ".join(x for x in (said, phone_damage.person_said()) if x)
    out = [{"id": k, "said": x} for k, x in (("damaged", said), ("settings", lost)) if x]
    try:
        if _another_zone(db, uid):
            out.append({"id": "zone", "said": ZONE_SAID})
            if _logged_elsewhere(db, uid):
                out[-1]["doses_said"] = DOSES_SAID
    except (sqlite3.Error, crypto.KeyError_, ValueError) as e:   # a damaged or full phone: the notice waits, the others are said
        log.error("the time zone couldn't be looked at: %s", type(e).__name__)
    return out
