"""The review of an import in words, for the phone app (phone mode only; its routes are routes_phone_review.py's): what a
file's read would add, what's here already, what the person has to say first, and what the file changes. jobs.py does the
work: this puts its job in words, keeps the answers and hands them over.

  review(db, pid, jid, uid)            -> the answer below
  answer(db, pid, jid, uid, answers)   the same, with these answers kept in the job's sealed summary ("answers")
  add(db, pid, jid, who, ip)           saves with them (jobs.confirm), or has the file read again where what was asked is how to
                                       read it (jobs.reread: a spreadsheet's columns, a payments file's choice)

  {"state": "reading" | "review" | "nothing" | "saving" | "saved" | "failed", "title", "from", "to" (days), "headline",
   "already", "groups": [{"name", "n", "rows": [{"what", "value", "day", "ahead"}], "more"}], "later", "notes": [{"open",
   "said"}], "asks": [{"id", "said", "why", "must", "many", "options": [{"value", "said"}], "picked"}], "button", "can_add",
   "said", "import"}

Asks: "picked" is null until the person chooses, but where the engine is sure (a lab name written another way) or they
chose before; "many" takes a list of values. Nothing is saved while one with "must" has nothing picked. An answer is kept
with what its question said (_mark) and counts only while it still says that: records saved meanwhile can change it.

Everything in a job came out of a reader that isn't trusted (sandbox.py). So each text is one plain line of at most LINE
or NOTE characters, rows, notes and asks are capped with the rest counted, a value or key of the job is never passed on
(options go by their place), and a correction in an export is named by the record it finds here or in the file, never by
what the export says that record is.

A result dated after today is said to be ("ahead"), after those that aren't, and "to" leaves it out. Days are the
person's (their time zone, else the phone's).
"""
import collections, hashlib, heapq, json, re
from datetime import datetime, timedelta

from . import calendar, clock, crossmatch, crypto, csvmap, db as dbm, edits, export, jobs, labmap, lookmarks, medications, oop, preview, records, settings, unitchoices, unitreview, units
from .importers import _payments, common, csv_labs

ROWS = 3            # of each group
LINE, NOTE = 120, 400   # a name's or an option's characters at most, a note's
NOTES, ASKS, CORRECTIONS = 40, 40, 20   # shown at most, the rest counted
ANSWERS = 1000      # taken at once
OPEN = "Answer the questions first."
TWICE = "Two of these are the same column. Pick a different one for each."
ONE_CHANGE = "Read the file again with the change you made first."
NOT_ASKED = "That isn't an answer to what's asked here. Look at the review again."
NOT_KNOWN = ("Sanguity couldn't tell what these files are, so it didn't read them. It reads exports from patient portals and from "
             "Apple Health, health summaries, claims, and lab results in a PDF or a spreadsheet. Nothing was saved.")
ALL_HERE = "All of this is here already."
EMPTY = "There was nothing in these files that Sanguity can add."

# (name, the counts in it) of each group the app has a screen for in version 1: an event's kind, or a count of jobs.summarise's
SHOWN = (("Lab results", ("results", "lab")), ("Vital signs", ("vitals", "bp_readings", "temp_readings")), ("Medications", ("med",)),
         ("Pharmacy fills", ("rx",)), ("Visits", ("visit", "stay")), ("Conditions", ("problems",)), ("Allergies", ("allergies",)),
         ("Vaccines", ("immunization",)), ("Procedures", ("procedure",)), ("Imaging and other reports", ("imaging", "study")),
         ("Letters and notes", ("letter", "document")), ("Messages", ("message", "appt_msg", "auto_msg")),
         ("Calls and chart activity", ("contact",)), ("Appointments", ("upcoming",)), ("Family history", ("family",)))
# what's saved and has none yet, by the same names: (one, many)
LATER = {"claim": ("claim", "claims"), "payments": ("payment", "payments"), "exercise": ("workout", "workouts"), "workouts": ("workout", "workouts"),
         "watch_days": ("day of activity", "days of activity"), "ecg": ("ECG", "ECGs"), "ecgs": ("ECG", "ECGs"),
         "rhythm": ("irregular rhythm notification", "irregular rhythm notifications"),
         "glucose_readings": ("glucose reading", "glucose readings"), "cgm_days": ("day of glucose sensor readings", "days of glucose sensor readings"),
         "heights": ("height", "heights"), "cycle": ("cycle record", "cycle records"), "journal": ("journal entry", "journal entries"),
         "mood": ("mood entry", "mood entries")}
_WATCH = ("watch_days", "workouts", "ecgs", "rhythm", "bp_readings", "temp_readings", "glucose_readings", "cgm_days", "heights", "cycle")
_LISTS = ("results", "allergies", "problems", "upcoming", "payments", "family")   # besides events: what counts as a record
_GROUP = {k: name for name, ks in SHOWN for k in ks}
# a kind of record in words, where a correction moves one there or an update names it
KIND = {"visit": "Visits", "contact": "Calls and chart activity", "procedure": "Procedures", "imaging": "Imaging", "study": "Reports",
        "message": "Messages", "appt_msg": "Messages", "auto_msg": "Messages", "letter": "Letters", "document": "Documents"}
# what else an export brings (export.brings): (one, many, whether there's a screen for it)
BRINGS = {"doses": ("logged dose", "logged doses", True), "reminders": ("medication reminder", "medication reminders", True),
          "medEntries": ("medication of your own or change to one", "medications of your own or changes to them", True),
          "supply": ("medication supply setting", "medication supply settings", True),
          "familyEntries": ("family history entry of your own", "family history entries of your own", True),
          "docCatalog": ("document's details", "documents' details", True), "docTags": ("document tag", "document tags", False),
          "docLinks": ("document link", "document links", False), "docRules": ("document rule", "document rules", False),
          "journal": ("journal entry", "journal entries", False), "photos": ("journal photo", "journal photos", False),
          "costPlans": ("plan year", "plan years", False), "costBills": ("bill", "bills", False), "insurance": ("insurance plan", "insurance plans", False),
          "followups": ("follow-up", "follow-ups", False), "requests": ("records request", "records requests", False),
          "appeals": ("appeal", "appeals", False), "prep": ("visit prep item", "visit prep items", False)}
TITLES = {"epic-mychart": "MyChart export", "sanguity": "Sanguity export", "ccda": "Health summary", "fhir": "Health records",
          "apple-health": "Apple Health export", "carespace": "CareSpace export", "csv": "Lab results spreadsheet", "pdf-labs": "Lab report",
          "scan-labs": "Scanned lab report", "bcbs": "Blue Cross Blue Shield claims", "uhc": "UnitedHealthcare claims",
          "claims-csv": "Insurance claims spreadsheet", "payments-csv": "Payments spreadsheet", "payments-firefly": "Firefly III payments",
          "payments-ofx": "Bank or card statement", "payments-qif": "Bank or card statement"}
_MONTHS = "Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split()


# ---------------------------------------------------------------- words

def line(text, most=LINE):
    """A text of a job's as one plain line, cut to most characters."""
    text = _payments.clean(crypto.mended(text[:most * 20]) if isinstance(text, str) else "", most + 1)
    return text if len(text) <= most else text[:most - 1].rstrip() + "…"


def _n(n, one, many):
    return f"{n:,} {one if n == 1 else many}"


def _and(items):
    return items[0] if len(items) == 1 else ", ".join(items[:-1]) + " and " + items[-1] if items else ""


def _date(day):
    """A day (ISO) within a sentence: 14 Feb 2026."""
    try:
        d = datetime.fromisoformat(day)
    except (TypeError, ValueError):
        return "undated"
    return f"{d.day} {_MONTHS[d.month - 1]} {d.year}"


# the importers' and jobs' own sentences, in words for someone with a phone and no server: whole ones first, then parts
_WHOLE = [(re.compile(p, re.S), w) for p, w in (
    (r"^Sanguity didn't recognise these files\..*", NOT_KNOWN),
    (r"^" + re.escape(jobs.INTERRUPTED), "This was stopped before it finished, and nothing was saved. Add the files again."),
    (r"^" + re.escape(jobs.NOTHING), EMPTY), (r"^" + re.escape(jobs.NOTHING_NEW), ALL_HERE), (r"^" + re.escape(jobs.ALL_HERE), ALL_HERE),
    (r"^The .*?importer returned records Sanguity can't load: ?.*?(?= Nothing was saved\.|$)", "These files couldn't be read as health records."),
    (r"^Without the duplicates, the .* records couldn't be loaded: .*?(?= Nothing was saved\.|$)", "What's new in these files couldn't be put together on its own."),
    (r"^There's no importer called .*?(?= Nothing was saved\.|$)", "Sanguity can't read this kind of file."),
    (r"^There isn't room to read this upload: .*", "There isn't enough free space on this phone to read these files. Nothing was saved."),
    (r"^There isn't room in the data folder to unpack this upload\..*", "There isn't enough free space on this phone to unpack these files. Nothing was saved."),
    (r"^The preview of this import is gone; start it again\.", "This review is gone. Add the files again."),
    (r"^None of the importers recognised these files\.", "Sanguity couldn't tell what these files are."),
    (r"^Its results are being read already: .*", "Its results are being read already."),
    (r"^What this import asks has changed since the page was opened\..*", "What's asked has changed. Look at the review again."))]
_PARTS = [(re.compile(p), w) for p, w in (
    (r" The details are in the app's log\.", ""),
    (r"so the Costs tab counts only the adjusted one", "so only the adjusted one counts"),
    (r"The importer stopped with an error while reading", "Something went wrong while reading"),
    (r"it can be used to attack the server", "it can be used to do harm"),
    (r"more of the server's memory", "more memory"),
    (r"Reading PDFs needs the pypdf package, which isn't installed on this server\.", "This version of the app can't read PDFs."),
    (r"([Tt])his server has no (?:text recognition|Tesseract)", r"\1his version of the app has no text recognition"),
    (r"than this server (?:allows|keeps)", "than Sanguity takes"),
    (r"(?:on|by) this server", "on this phone"),
    (r"The command in the export's README\.txt brings them back; keep the zip until then\.", "Keep the export: it has them."),
    (r"aren't added by an upload", "aren't added here"),
    (r" outside the upload \(to the server's record folders\); upload an export from the app to bring the documents along",
     " to files that aren't among these; add an export made in the app to bring the documents along"),
    (r"\bThe upload is empty\.", "There was nothing in these files."),
    (r"\b([Tt])he upload has\b", r"\1hese files have"), (r"\b([Tt])he upload's\b", r"\1hese files'"), (r"\bThis upload has\b", "These files have"),
    (r"so the upload was not read", "so none of it was read"),
    (r"\b[Aa]n upload can hold at most\b", "You can add at most"), (r"than an upload can hold\b", "than can be added at once"),
    (r"\bis in this upload already\b", "is among these files already"), (r"\bin (?:the|this) upload\b", "among these files"),
    (r"outside the upload's folder", "outside the folder it came in"),
    (r"\b([Nn])o such upload\b", r"\1o such files"), (r"\bNothing was uploaded\b", "Nothing was added"), (r"can be uploaded\b", "can be added"),
    (r"\bThis upload (isn't|is|was)\b", lambda m: "These files " + {"isn't": "aren't", "is": "are", "was": "were"}[m[1]]),
    (r"finish the upload again", "add the files again"),
    (r"\b(?:the|this|an) upload\b", "these files"), (r"(?<![\w./\\-])Upload(?![\w/\\-]|\.\w)", "Add"), (r"(?<![\w./\\-])upload(?![\w/\\-]|\.\w)", "add"),
    (r"until an admin checks it", "until it's checked"),
    (r"\breload the page to see", "look again to see"), (r"\bReload the page\.", "Look at the review again."))]


def plain(text):
    """A message of the engine's for someone who has a phone and no server: the words that name one said otherwise."""
    for rx, words in _WHOLE:
        text = rx.sub(lambda m, w=words: w, text)
    for rx, words in _PARTS:
        text = rx.sub(words, text)
    return text.strip()


# ---------------------------------------------------------------- counts, as the web page's review has them (import-jobs.js)

def _counted(c):
    """{kind or count: n} of a job's counts, a lab draw left out where there are results, a workout counted once."""
    c = c if isinstance(c, dict) else {}
    kinds = c.get("kinds") or {}
    out = {k: n for k, n in kinds.items() if n > 0 and k != "labitem" and not (k == "lab" and c.get("results"))}
    out.update({k: c[k] for k in _LISTS + _WATCH if c.get(k) and not (k == "workouts" and kinds.get("exercise"))})
    return out


def split(job):
    """What a job (jobs.describe) brings, counted: {"records", "later" (of those, the ones with no screen), "new", "here"
    (already), "same" (possibly the same as another source's), "copies", "updates", "changed" (counted in here), "skipped"
    (here less those three: neither added nor changed)}."""
    d, counts = job.get("duplicates") or {}, _counted(job.get("counts"))
    records_ = sum(counts.values())
    draws = (job.get("total") or job.get("counts") or {}).get("results")
    skipped = max(0, d.get("events", 0) - ((d.get("kinds") or {}).get("lab", 0) if draws else 0) + d.get("results", 0) + d.get("other", 0))
    skipped += sum((d.get("watch") or {}).get(k, 0) for k in _WATCH)
    copies, updates, changed = d.get("copies", 0), d.get("updates", 0), (d.get("changed") or {}).get("n", 0)
    same = len(job.get("possible") or [])
    return {"records": records_, "later": sum(n for k, n in counts.items() if k not in _GROUP), "new": max(0, records_ - same - copies), "same": same,
            "here": skipped + copies + updates + changed, "skipped": skipped, "copies": copies, "updates": updates, "changed": changed}


# ---------------------------------------------------------------- what's worked out when a file is read (jobs._report)

def zone_of(db, pid):
    """The time zone the days of profile pid are said in: its owner's, or None for the phone's own."""
    r = db.execute("SELECT user_id FROM memberships WHERE profile_id=? AND role='owner' ORDER BY user_id LIMIT 1", (pid,)).fetchone()
    return calendar._zone(settings.effective(db, None, r["user_id"])["dates.timeZone"][0]) if r else None


def _day(t, zone):
    """The person's day (ISO) of a record's time, or None."""
    t = str(t or "")
    if zone is None and calendar._aware(t):
        try:
            return datetime.fromisoformat(t.replace(" ", "T").replace("z", "Z").replace("Z", "+00:00")).astimezone().date().isoformat()
        except (ValueError, OverflowError):
            pass
    d = calendar._day(t, zone)
    return d.isoformat() if d else None


def prepared(db, pid, data, dups, watch=None):
    """What the review shows of a read that its summary hasn't: {"rows": {group: [[what, value, time]]}, the latest ROWS of those
    before today, about today and after, so which is the latest is said right whenever it's asked; "vitals": how many of
    the results are vital signs; "from", "to": the first and the last day in the file, none after today; "fix": an
    export's corrections, _corrections}. data: the records read, their names as matched; dups: preview.find's; watch: the
    wearable's data that's new."""
    today = clock.today()
    now, soon = today.isoformat(), (today + timedelta(days=1)).isoformat()
    lots, times, vitals = collections.defaultdict(lambda: ([], [], [])), set(), 0

    def put(group, what, value, t):
        t = str(t or "")
        lot = lots[group][0 if t[:10] < now else 1 if t[:10] <= soon else 2]
        x = (t, -len(lot), what, value)   # (no two alike, so what and value are never compared)
        lot.append(x)
        if len(lot) > 1000:
            lot[:] = first(group, lot, t[:10] >= now)

    def first(group, lot, ahead):   # the latest; of appointments to come, the next
        return heapq.nsmallest(ROWS, lot) if group == "Appointments" and ahead else heapq.nlargest(ROWS, lot)

    for e in data.get("events") or []:
        if not isinstance(e, dict) or e.get("hidden"):
            continue
        times.add(str(e.get("t")))
        if str(e.get("id")) not in dups["events"] and (g := _GROUP.get(e.get("k"))):
            put("lab" if e["k"] == "lab" else g, e.get("title"), None, e.get("t"))   # (a draw's results say it: _groups)
    for i, s in enumerate(data.get("labs") or []):
        if not isinstance(s, dict):
            continue
        drop = dups["points"].get(i, set()) | set((dups.get("updates") or {}).get(i, ()))
        vital = s.get("panel") == "Vitals"
        for n, p in enumerate(s.get("pts") or []):
            if isinstance(p, list) and p:
                times.add(str(p[0]))
                if n not in drop:
                    put("Vital signs" if vital else "Lab results", s.get("name"), (p, s.get("unit")), p[0])
                    vitals += vital
        for n, p in enumerate(s.get("txt") or []):
            if isinstance(p, list) and len(p) > 1 and n not in dups["txt"].get(i, ()):
                times.add(str(p[0]))
                put("Vital signs" if vital else "Lab results", s.get("name"), str(p[1]), p[0])
                vitals += vital
    for k, sys_, dia, unit in (("bp_readings", 1, 2, "mmHg"), ("temp_readings", 1, None, "°C")):
        for r in (watch or {}).get(k) or []:
            if isinstance(r, list) and len(r) > (dia or sys_):
                put("Vital signs", "Blood pressure" if dia else "Body temperature", f"{r[sys_]}/{r[dia]} {unit}" if dia else f"{r[sys_]} {unit}", r[0])
    for path, items in preview._meta_lists(data).items():
        for n, x in enumerate(items):
            if not isinstance(x, dict) or n in dups["meta"].get(path, ()):
                continue
            if path == "problems":
                put("Allergies" if x.get("type") == "Allergy" else "Conditions", x.get("name"), None, str(x.get("date") or "")[:10])
            elif path == "upcoming":
                put("Appointments", x.get("title"), None, x.get("t"))
            elif path == "familyHistory":
                put("Family history", preview._relative(x), None, str(x.get("date") or "")[:10])
    times |= {str(x.get("d")) for x in preview._meta_lists(data).get("outOfPocket.payments") or [] if isinstance(x, dict)}
    times |= {str(x.get("start")) for x in (watch or {}).get("ecg") or [] if isinstance(x, dict)}
    times |= set((jobs._with_days(None, watch) or {}).values()) if watch else set()
    whole = sorted(t for t in times if re.match(r"\d{4}-\d{2}-\d{2}(?!\d)", t) and t[:10] <= soon)
    raw, zone = sorted({t[:10] for t in whole}), zone_of(db, pid)
    ends = {*raw[:2], *raw[-3:]}   # (a time's day is its own or one beside it)
    days = [d for t in whole if t[:10] in ends and (d := _day(t, zone)) and d <= now]

    def said(v):
        return line(v if isinstance(v, str) else " ".join(x for x in (preview._sample_value(v[0]), units.said(str(v[1] or "").strip())) if x)) if v else None
    return {"rows": {g: [[line(what), said(v), t[:40]] for n, lot in enumerate(ls) for t, _, what, v in first(g, lot, n > 0)] for g, ls in lots.items()},
            "vitals": vitals, "from": min(days, default=None), "to": max(days, default=None),
            "fix": _corrections(db, pid, data) if (data.get("corrections") or data.get("medEntries")) else None}


# ---------------------------------------------------------------- an export's corrections, each with the record it changes

class _Records:
    """The records a correction can change, those here and the file's, by the keys it finds them by (edits.keys_of)."""

    def __init__(self, db, pid, data):
        self.zone = zone_of(db, pid)
        self.here = records.assemble(db, pid, raw=True) or {}   # by their keys as imported...
        shown = records.assemble(db, pid) or {}                 # ...and as they're seen
        self.seen = {e["id"]: e for e in shown.get("events") or []}
        self.new = data
        self.sides, self.points, self.meds = [self._index(self.here), self._index(data)], None, None
        self.series = {(s.get("key"), str(s.get("name")), str(s.get("unit") or "")) for s in self.here.get("labs") or [] if isinstance(s, dict)}
        self.tests = {(name.casefold(), common.unit_key(unit)) for _, name, unit in self.series}
        sources = {str(i): edits.source_of(x) for i, x in (shown.get("imports") or {}).items() if isinstance(x, dict)}
        self.alike = collections.Counter((e.get("k"), str(e.get("title") or "").strip().casefold(), sources.get(str(e.get("imp")))) for e in self.seen.values())

    @staticmethod
    def _index(data):
        by = collections.defaultdict(list)
        for e in data.get("events") or []:
            if isinstance(e, dict):
                for k in edits.keys_of(e):
                    by[k].append(e)
        details = data.get("details") or {}
        return by, lambda i: details.get(str(i))

    def find(self, key, held=None):
        """[those here, the file's]: the events key finds, of those sharing it the ones that hold what it held (edits.apply)."""
        return [[e for e in by.get(key, ()) if held is None or held & edits.holds(e.get("k"), detail(e.get("id")), detail)] for by, detail in self.sides]

    def record(self, key, held=None, was=None):
        """(a record in words with whether it's here, whether it is). was: what the export says it was, for one that's nowhere."""
        here, new = self.find(key, held)
        if not (here or new):
            return self._gone(was), False
        e = here[0] if here else new[0]
        e = self.seen.get(e.get("id"), e) if here else e
        more = f", and {len(here) - 1:,} more like it" if len(here) > 1 else ""
        return f"{self._words(e.get('title'), e.get('t'))}{more} ({'already here' if here else 'new'})", bool(here)

    def _words(self, title, t):
        return f"{line(title, 80) or 'A record with no name'}, {_date(_day(t, self.zone))}"

    def _gone(self, was):
        was = was if isinstance(was, dict) else {}
        return f"{self._words(was.get('title'), was.get('t')) if was.get('title') else 'A record'} (not in these records)"

    def result(self, key):
        """record(), for a lab result by its point key (crossmatch.result_key)."""
        if self.points is None:
            self.points = [{}, {}]
            for at, data in zip(self.points, (self.here, self.new)):
                for s in data.get("labs") or []:
                    for field in ("pts", "txt") if isinstance(s, dict) else ():
                        for n, p in enumerate(s.get(field) or []):
                            if isinstance(p, list) and len(p) > 1:
                                at.setdefault(crossmatch.result_key(s, n, field), (s, p, field))
        key = key.split("\x1fimp\x1f")[0]
        here, new = (at.get(key) for at in self.points)
        if not (here or new):
            return "A lab result (not in these records)", False
        s, p, field = here or new
        value = preview._sample_value(p) if field == "pts" else str(p[1])
        words = " ".join(x for x in (line(s.get("name"), 80), line(value, 60), units.said(line(s.get("unit"), 40)) if field == "pts" else "") if x)
        return f"{words}, {_date(_day(p[0], self.zone))} ({'already here' if here else 'new'})", bool(here)

    def medication(self, key):
        """record(), for the medication changes are kept under key for (medications.med_key)."""
        if self.meds is None:
            self.meds = {}
            for here, data in ((True, self.here), (False, self.new)):
                for e in data.get("events") or []:
                    if isinstance(e, dict) and e.get("k") in ("med", "rx"):
                        self.meds.setdefault(medications.med_key(e.get("title")), (e.get("title"), here))
        if key in self.meds:
            title, here = self.meds[key]
            return f"{line(title, 80)} ({'already here' if here else 'new'})", here
        return f"{line(key, 80)} (not in these records)", False


def _corrections(db, pid, data):
    """What an export changes, less what's changed here the same way already (export.restore leaves those):
    {"said": [the first CORRECTIONS in words, those on records already here first], "more", "more_here"}."""
    got, rec, out = export.check_parts(data), _Records(db, pid, data), []

    def has(sql, *args):
        return db.execute(sql, (pid, *args)).fetchone() is not None

    def put(words, *found):
        """words: with {} for each of found, (a record in words, whether it's here)."""
        out.append((any(here for _, here in found), words.format(*(x.replace("{", "(").replace("}", ")") for x, _ in found)) if found else words))

    done = collections.defaultdict(list)
    for r in db.execute("SELECT target, action, other, value FROM edits WHERE profile_id=?", (pid,)):
        done[(r["target"], r["action"], r["other"])].append(edits._held(edits._dec(r["value"])))
    safe = lambda v, most=80: line(v, most).replace("{", "(").replace("}", ")")   # noqa: E731
    for _, (action, key, other, v, _) in got["edits"]:
        held = edits._held(v)
        at = (edits.target_hash(key), action, edits.target_hash(other) if other else None)
        if any(not held or not h or held & h for h in done.get(at, ())):
            continue
        done[at].append(held)
        if action == edits.RULE:
            n = rec.alike[(v["from"], str(v.get("title") or "").strip().casefold(), v["source"])]   # (as edits.apply finds them)
            out.append((n > 0, f"Moves to {KIND[v['k']]}, now and in later files: every “{line(v.get('title'), 80)}” from one source "
                               f"({_n(n, 'record', 'records')} already here)"))
        elif action == "result_day":
            put(f"Moves to {_date(v.get('day'))}: {{}}", rec.result(key))
        elif action == "merge":
            put("Joins into one: {} and {}", rec.record(key, held, v.get("was")), rec.record(other, edits._held(v, "other_holds"), v.get("other")))
        else:
            verb = {"hide": "Hides", "rename": f"Renames to “{safe(v.get('title'))}”", "date": f"Changes the date to {_date(_day(v.get('t'), rec.zone))}",
                    "not_stay": "Says it wasn't a hospital stay", "kind": f"Moves to {KIND.get(v.get('k'), 'another kind')}"}[action]
            put(verb + ": {}", rec.record(key, held, v.get("was")))
    for _, (a, b, same, _) in got["same"]:
        if not has("SELECT 1 FROM same_results WHERE profile_id=? AND pair=?", crossmatch.pair_hash(a, b)):
            put("Shows as one result: {} and {}" if same else "Keeps as two results: {} and {}", rec.result(a), rec.result(b))
    for _, (kind, of, key, other, v) in got["look"]:
        if not has("SELECT 1 FROM look_marks WHERE profile_id=? AND target=?", lookmarks.target(of, key, other)):
            if kind == "not_same_visit":
                put("Keeps as two visits: {} and {}", rec.record(key), rec.record(other or ""))
            else:
                put("Says the date is right: {}", rec.result(key) if of == "result" else rec.record(key, was=v))
    for _, (key, _) in got["marks"]:
        if not has("SELECT 1 FROM cost_marks WHERE profile_id=? AND target=?", oop.target_hash(key)):
            put("Marks what was paid for: {}", _paid(rec, key))
    for name, unit, to, key in [(x[1], x[2], x[4], None) for x in got["labmaps"]
                                if not has("SELECT 1 FROM labmaps WHERE profile_id=? AND lookup=?", labmap.lookup(*x[:4], pid))] \
            + [(name, unit, to, (key,)) for key, name, unit, to in got["refiled"]]:
        here = key is not None and (key[0], name, unit) in rec.series
        out.append((here, (f"Files “{line(name, 80)}” under {line(to, 80)}" if to else f"Keeps “{line(name, 80)}” as a test of its own")
                    + f" ({'already here' if here else 'for later imports' if key is None else 'new'})"))
    for _, (test, code, unit, choice, to) in got["units"]:
        if not has("SELECT 1 FROM unit_choices WHERE profile_id=? AND lookup=?", unitchoices.lookup(test, code, unit)):
            here = (test.casefold(), common.unit_key(unit)) in rec.tests
            out.append((here, (f"Keeps {line(test, 80)} in {units.said(line(unit, 40))} as its own chart" if choice == "apart" else
                               f"Takes {units.said(line(unit, 40))} as {units.said(line(to, 40))} for {line(test, 80)}") + (" (already here)" if here else " (new)")))
    for _, (headers, columns) in got["columns"]:
        if not has("SELECT 1 FROM csv_maps WHERE profile_id=? AND lookup=?", csvmap.lookup(headers)):
            out.append((False, "Remembers what the columns are of spreadsheets with " + line(", ".join(headers[i] for i in columns), 160) + " (for later imports)"))
    changed = {b.get("key") for _, b in medications._rows(db, pid)}
    for _, b in got["medEntries"]:
        if not b["own"] and b["key"] not in changed:
            put("Hides the medication: {}" if b.get("hidden") else "Changes the medication: {}", rec.medication(b["key"]))
    out.sort(key=lambda x: not x[0])
    rest = out[CORRECTIONS:]
    return {"said": [line(x, NOTE) for _, x in out[:CORRECTIONS]], "more": len(rest), "more_here": sum(here for here, _ in rest)}


def _paid(rec, key):
    """A payment or a claim a Costs mark is on, in words, and whether it's here."""
    for here, data in ((True, rec.here), (False, rec.new)):
        for x in preview._meta_lists(data).get("outOfPocket.payments") or []:
            if isinstance(x, dict) and x.get("key") == key:
                return f"{rec._words(preview._paid(x), x.get('d'))} ({'already here' if here else 'new'})", here
    return rec.record(key)


# ---------------------------------------------------------------- what's asked

def _ask(i, said, options, must, sure=None, why=None, many=False, **own):
    """One question: options [(value, words)]; sure: what's picked before anyone answers. own: what an answer to it does."""
    a = {"id": i, "said": line(said, NOTE), "why": line(why, NOTE) if why else None, "must": must, "many": many,
         "options": [{"value": v, "said": line(w)} for v, w in options], "picked": sure}
    return {"ask": a, "sure": sure, "mark": _mark(a), **own}


def _mark(a):
    """What a question says, hashed: an answer is to this, and to nothing it may say later."""
    return hashlib.sha256(json.dumps([a[k] for k in ("id", "said", "why", "many", "options")]).encode()).hexdigest()[:16]


def _asks(summary, mod):
    """A waiting job's questions, _ask's, and whether they're how to read the file (then nothing else is known of it yet)."""
    if isinstance(summary.get("columns"), dict):
        return _column_asks(summary["columns"]), True
    if summary.get("choices") and (not summary.get("choice") or getattr(mod, "ALL_FIRST", False) and not summary.get("by_hand")):
        return _payment_asks(summary, mod), True
    return _unit_asks(summary.get("units")) + _name_asks(summary.get("labs")) + (_payment_asks(summary, mod) if summary.get("choices") else []) \
        + _sign_asks(summary.get("signs")), False


def _unit_asks(asked):
    out = []
    for e in asked or []:
        test, unit, to = line(e["test"], 80), units.said(line(e["unit"], 40)), units.said(line(e["to_unit"], 40))
        n, where = _n(e.get("n") or 0, "result", "results"), "This file has it" if e["kind"] == "split" and e.get("same") != "profile" else "Your chart of it is"
        said = f"{test}: {n} in {unit}. {where} in {to} too." if where.startswith("This") else f"{test}: {n} in {unit}. {where} in {to}."
        options, send = [], {}
        for c in unitreview.offers(e):
            if c == "other":
                for i, t in enumerate(e["targets"]):
                    options.append((f"other:{i}", f"They're another test: {line(t['name'], 70)}" + (f" ({units.said(line(t['unit'], 30))})" if t.get("unit") else "")))
                    send[f"other:{i}"] = {"choice": "other", "target": t["name"]}
                continue
            options.append((c, {"together": f"Show them together with {test}", "apart": f"Keep them as their own chart, “{line(e.get('apart') or test, 80)}”",
                                "alias": f"It's the same unit as {to}, written another way"}[c]))
            send[c] = {"choice": c}
        why = [] if e["exact"] else ["Sanguity can't convert one to the other exactly, and a wrong guess would change the numbers."]
        if e["exact"] and not e["sure"]:
            a, b = ((line(x, 60) for x in e["panels"]) if e.get("panels") else ("", ""))
            why += [f"These are from “{a}”, the others from “{b}”." if a and b else ""] + (["Their source gives the two different codes."] if e.get("codes") else []) \
                + (["Their names differ in capital letters."] if e.get("cased") else []) + ["They may be two tests."]
        sure = "together" if e["exact"] and e["sure"] else None
        out.append(_ask("unit:" + e["ref"][2:], said, options, sure is None, sure, " ".join(x for x in why if x), kind="unit", ref=e["ref"], send=send))
    return out


def _name_asks(listed):
    """The lab names with a test they could be: the one the engine is sure of, or the one chosen before, is picked."""
    out = []
    for e in listed or []:
        names, before = [], e.get("before")
        for x in ([before.get("target")] if before else []) + [(e.get("check") or {}).get("target")] + [s["name"] for s in e.get("suggestions") or []]:
            if x and x not in names:
                names.append(x)
        # (one saved meanwhile goes to the test of its name, or stays as it was said to)
        if not names or e.get("asked") or e.get("kept_apart") or e.get("own_chart") or e.get("same") == e.get("name"):
            continue
        sure = next((s["name"] for s in e.get("suggestions") or [] if s.get("sure")), None)
        picked = (before["target"] if before["target"] else "own") if before else sure
        picked = "own" if picked == "own" and before else str(names.index(picked)) if picked else None
        out.append(_ask("name:" + e["ref"][2:], f"“{line(e['name'], 80)}”: which of your tests is it?",
                        [(str(i), n) for i, n in enumerate(names)] + [("own", "Keep it as a test of its own")], False, picked,
                        "As you chose before." if before else None if sure else "The names are alike. With no answer it's kept as a test of its own.",
                        kind="name", ref=e["ref"], send={**{str(i): n for i, n in enumerate(names)}, "own": None}, before=before is not None))
    return out


# what a payments file is chosen by (_payments.KINDS), asked: its lists, its switches
_WHICH = {"categories": "Which categories are for care?", "groups": "Which category groups are for care?", "tags": "Which tags are for care?",
          "budgets": "Which budgets are for care?", "whole": "Which accounts are only for care?"}
_WHETHER = {"all": "Is every payment in this file for care?", "deposits": "Count money that came in under these as refunds?",
            "codes": "Keep the payments to merchants whose code says health care?"}


def _payment_asks(summary, mod):
    """What a payments file is chosen from (_payments.choices), each to be answered but where the person has chosen: for this
    file ("by_hand"), or for the one before it."""
    c, had, by_hand = summary["choices"], (summary.get("choice") or {}).get("applied") or {}, bool(summary.get("by_hand"))
    out = []

    def put(i, key, said, options, send, picked, **more):
        known = by_hand or key != "all" and key in had
        out.append(_ask(i, said, options, not known, picked if known else None, kind="pay", key=key, send=send, **more))

    for i, f in enumerate(c.get("flags") or []):
        put(f"flag:{i}", f["key"], _WHETHER.get(f["key"]) or line(f["label"], 100) + "?", [("yes", "Yes"), ("no", "No")], {"yes": True, "no": False},
            "yes" if had.get(f["key"]) else "no")
    for i, x in enumerate(c.get("lists") or []):
        names, mine = [it["name"] for it in x["items"]], had.get(x["key"]) or []
        send = {str(n): name for n, name in enumerate(names)}
        if x["key"] == "dates":   # (a QIF file's: month or day first, which nothing in it tells)
            put(f"pay:{i}", "dates", line(x["label"], 100) + ":", [(str(n), it.get("label") or it["name"]) for n, it in enumerate(x["items"])], send,
                next((n for n, name in send.items() if name in mine), None), why="The file doesn't say, and a wrong guess would change the days.")
            continue
        put(f"pay:{i}", x["key"], _WHICH.get(x["key"]) or line(x["label"], 100) + ": which are for care?",
            [(str(n), f"{line(it.get('label') or it['name'], 80)} ({it['n']:,})") for n, it in enumerate(x["items"])], send,
            [n for n, name in send.items() if name in mine], many=True,
            why="Only payments you choose are kept." + (f" {x['more']:,} more aren't listed." if x.get("more") else ""))
    if c.get("words"):
        mine, found = had.get("words") or [], {w["word"]: w["n"] for w in c["words"].get("suggested") or []}
        send = {str(n): w for n, w in enumerate([*found, *(w for w in mine if w not in found)])}
        if send:
            put("words:0", "words", "Keep payees with which of these words?", [(n, line(w, 60) + (f" ({found[w]:,})" if w in found else "")) for n, w in send.items()],
                send, [n for n, w in send.items() if w in mine], many=True)
    return out


def _sign_asks(signs):
    out = []
    for i, (rel, s) in enumerate(sorted((signs or {}).items())):
        if isinstance(s, dict) and s.get("out") in ("negative", "positive"):
            out.append(_ask(f"sign:{i}", f"{line(_payments.masked_filename(rel), 80)}: which amounts are money you paid?",
                            [("negative", "Those with a minus sign"), ("positive", "Those without one")], False, s["out"],
                            "As you chose." if s.get("chosen") else "Read as most of the file has it.", kind="sign", rel=rel, send={"negative": "negative", "positive": "positive"}))
    return out


_COLUMN = {"date": "the day of each result", "test": "the name of each test", "value": "the result itself", "unit": "the unit",
           **{k: v for k, v in csv_labs.PARTS.items() if k not in ("date", "test", "value", "unit")}}


def _column_asks(columns):
    """Which column is which, of what the engine isn't sure: what it can't read without and the unit have to be said."""
    out = []
    for n, (rel, x) in enumerate(sorted(columns.items())):
        sure = {g["field"] for g in x["guess"].values() if not g.get("guessed")}
        maybe = {g["field"] for g in x["guess"].values() if g.get("guessed")}
        taken = {int(i) for i, g in x["guess"].items() if not g.get("guessed")}
        some = [[line(row[i], 24) for row in x["sample"][:2] if i < len(row) and row[i]] for i in range(len(x["headers"]))]
        free = [(str(i), (line(h, 60) or f"Column {i + 1}") + (f" ({', '.join(some[i])})" if some[i] else "")) for i, h in enumerate(x["headers"]) if i not in taken]
        file = f"{line(rel, 60)}: " if len(columns) > 1 else ""
        for f in _COLUMN:
            need = f in csv_labs.REQUIRED or f == "unit"
            if f in sure or not (need or f in maybe):
                continue
            q = f"which column has {_COLUMN[f]}?"
            out.append(_ask(f"column:{n}:{f}", file + q if file else q[0].upper() + q[1:], free + ([] if f in csv_labs.REQUIRED else [("none", "None of them")]), need, None,
                            "A number says little without its unit." if f == "unit" else None, kind="column", rel=rel, field=f,
                            send={**{v: int(v) for v, _ in free}, "none": None}))
    return out


def _kept(asks, answers):
    """The questions with the answers kept for them, those to a question that says something else now left out."""
    for q in asks:
        had = (answers or {}).get(q["ask"]["id"])
        if isinstance(had, list) and len(had) == 2 and had[0] == q["mark"] and _fits(q, had[1]):
            q["ask"]["picked"] = had[1]
    if any(q.get("key") == "all" and q["ask"]["picked"] == "yes" for q in asks):   # every payment is: the rest needn't be said
        for q in asks:
            q["ask"]["must"] = q["ask"]["must"] and q.get("key") == "all"
    return asks


def _fits(q, v):
    offered = {o["value"] for o in q["ask"]["options"]}
    if q["ask"]["many"]:
        return isinstance(v, list) and len(v) <= len(offered) and all(isinstance(x, str) and x in offered for x in v) and len(set(v)) == len(v)
    return isinstance(v, str) and v in offered


def _open(asks):
    return [q for q in asks if q["ask"]["must"] and q["ask"]["picked"] is None]


def _changed(asks, kind):
    return any(q["kind"] == kind and q["ask"]["picked"] != q["sure"] for q in asks)


def _twice(asks):
    """Whether one column was picked for two things."""
    seen = [(q["rel"], q["send"][q["ask"]["picked"]]) for q in asks if q["kind"] == "column" and q["ask"]["picked"] not in (None, "none")]
    return len(set(seen)) < len(seen)


# ---------------------------------------------------------------- the review

def _read(db, pid, jid, uid):
    r = db.execute("SELECT * FROM jobs WHERE id=? AND profile_id=?", (jid, pid)).fetchone()
    if r is None:
        raise jobs.Refused("No such import.", 404)
    summary = json.loads(crypto.dec(r["summary"])) if r["summary"] else {}
    return r, summary, jobs.describe(r, uid=uid, aside=jobs.aside_of(db, pid, r))


def review(db, pid, jid, uid):
    """The answer above, of the job as the records are now (jobs.freshen). Raises jobs.Refused (404) for no such job."""
    jobs.freshen(db, pid, jid)
    return _worded(db, pid, *_read(db, pid, jid, uid))[0]


def _worded(db, pid, r, summary, job):
    """(the answer, its questions, whether adding has the file read again)."""
    mod = jobs.registry.get(r["importer"]) if r["importer"] else None
    out = {"state": "reading", "title": TITLES.get(r["importer"], "Your files"), "from": None, "to": None, "headline": None, "already": None,
           "groups": [], "later": None, "notes": [], "asks": [], "button": None, "can_add": False, "said": None, "import": None}
    message = plain(line(job["message"], 2000)) if job["message"] else None
    if r["state"] == "failed":
        return {**out, "state": "failed", "said": line(message or "These files couldn't be read. Nothing was saved.", 1000)}, [], False
    if r["state"] == "discarded":
        return {**out, "state": "nothing", "said": line(message or "This wasn't added. Nothing was saved.", 1000)}, [], False
    if r["state"] in ("queued", "running") and r["stage"] != "saving":
        return out, [], False
    s, state = split(job), {"preview": "review", "done": "saved"}.get(r["state"], "saving")
    counts, phone_ = _counted(job["counts"]), summary.get("phone") or {}
    shown = s["records"] - s["later"]
    out.update(state=state, later=_later(counts, job.get("restores") or job.get("restored") or {}))
    if state == "saved":
        n = shown or s["later"]
        out["headline"] = _n(n, "record", "records") + " added" if n else "Your records are updated"
        return {**out, "import": r["import_id"], "notes": _capped(_said_by_import(job))}, [], False
    asks, first = _asks(summary, mod) if state == "review" else ([], False)
    asks = _kept(asks, summary.get("answers"))
    todo, again = _open(asks), first or _changed(asks, "pay") or _changed(asks, "sign")
    out["asks"] = _shown_asks(asks)
    if first:
        n = len([q for q in asks if q["ask"]["must"]])
        twice = _twice(asks)
        out.update(headline="One question first" if n == 1 else f"{n:,} questions first", can_add=not todo and not twice, said=TWICE if twice else None,
                   button="Read the spreadsheet" if summary.get("columns") else "Read the payments", notes=_capped(_columns_taken(summary) + _said_by_import(job)))
        return out, asks, True
    fix = phone_.get("fix") or {}
    out.update({"from": phone_.get("from"), "to": phone_.get("to")}, groups=_groups(db, pid, counts, phone_),
               already=f"{s['skipped']:,} {'is' if s['skipped'] == 1 else 'are'} here already and won't be added again" if s["skipped"] else None)
    fresh = max(0, shown - s["same"] - s["copies"]) or s["later"]
    updated = s["updates"] + s["changed"]
    out["headline"] = (_n(fresh, "new record", "new records") if fresh else f"{_n(s['same'], 'result', 'results')} that may be here already" if s["same"]
                       else f"{_n(updated, 'record', 'records')} to update" if updated else f"{_n(s['copies'], 'result', 'results')} here already, with more said of {'it' if s['copies'] == 1 else 'them'}" if s["copies"]
                       else "Changes to your records" if fix.get("said") else "More from your export" if job["new"] else "Nothing new")
    adds = shown or s["later"]
    button = (f"Add {_n(adds, 'record', 'records')}" if adds else f"Update {_n(updated, 'record', 'records')}" if updated
              else "Make these changes" if fix.get("said") else "Add these")
    notes = [(True, x) for x in fix.get("said") or []]
    if fix.get("more"):
        here = fix["more_here"]
        notes.append((True, f"And {_n(fix['more'], 'more change', 'more changes')}, {f'{here:,}' if here else 'none'} to records already here"))
    out["notes"] = _capped(notes + _said_by_counts(job, s) + _said_by_import(job))
    if state == "review" and not job["new"] and not again:
        if summary.get("choices"):
            return {**out, "headline": "Nothing new", "said": "None of the payments you chose are new."}, asks, False
        return {**out, "state": "nothing", "headline": "Nothing new", "said": ALL_HERE if s["here"] else EMPTY, "groups": [], "asks": []}, [], False
    checked = not (getattr(mod, "READS_SCAN", False) and jobs._undecided(summary.get("scan")))
    out.update(button="Read the payments" if again else button, can_add=not todo and checked, said=None if checked else plain(jobs.SCAN_UNDECIDED))
    return (out if state == "review" else {**out, "button": None, "can_add": False}), asks, again


def _groups(db, pid, counts, phone_):
    counts = dict(counts)
    if vitals := min(phone_.get("vitals") or 0, counts.get("results", 0)):   # (a visit's vital signs are counted with the results)
        counts["results"], counts["vitals"] = counts["results"] - vitals, vitals
    zone, today, out = zone_of(db, pid), settings_today(db, pid), []
    for name, ks in SHOWN:
        n = sum(counts.get(k, 0) for k in ks)
        if not n:
            continue
        held = (phone_.get("rows") or {}).get("lab" if name == "Lab results" and not counts.get("results") else name) or []
        rows = [{"what": what, "value": value or None, "day": _day(t, zone), "ahead": False} for what, value, t in held]
        if name == "Appointments":   # the next first: being ahead is what they are
            rows.sort(key=lambda x: (x["day"] is None or x["day"] < today, x["day"] or ""))
            rows = rows[:ROWS]
        else:
            ahead = [{**x, "ahead": True} for x in rows if x["day"] and x["day"] > today]
            rows = sorted((x for x in rows if not (x["day"] and x["day"] > today)), key=lambda x: x["day"] or "", reverse=True)
            rows = rows[:ROWS - bool(ahead)] + ahead[:1] if rows else ahead[:ROWS]   # (one of them, last: never the latest)
        out.append({"name": name, "n": n, "rows": rows, "more": max(0, n - len(rows))})
    return out


def settings_today(db, pid):
    """The person's today (ISO), where zone_of has them."""
    return clock.now(zone_of(db, pid)).date().isoformat()


def _later(counts, brought):
    """What's saved and has no screen yet, in words, or None."""
    n = collections.Counter()
    for k, v in counts.items():
        if k not in _GROUP:
            n[LATER.get(k, ("other record", "other records"))] += v
    said = [_n(v, *words) for words, v in n.most_common()] + [_n(brought[k], *w[:2]) for k, w in BRINGS.items() if not w[2] and brought.get(k)]
    return "Saved, but not shown in this version: " + _and(said) if said else None


def _said_by_counts(job, s):
    """[(open, words)] of what's neither simply new nor simply here."""
    out, d = [], job.get("duplicates") or {}
    if s["same"]:
        one = s["same"] == 1
        out.append((True, f"{_n(s['same'], 'lab result', 'lab results')} may be the same as {'one' if one else 'ones'} here from another source. "
                          f"{'It is' if one else 'They are'} added too, so {'it' if one else 'they'} may show twice."))
    if s["copies"]:
        out.append((False, f"{_n(s['copies'], 'lab result', 'lab results')} already here {'is' if s['copies'] == 1 else 'are'} added again, with what this report says of "
                           f"{'it' if s['copies'] == 1 else 'them'}."))
    if s["updates"]:
        out.append((True, f"{_n(s['updates'], 'lab result', 'lab results')} already here {'is' if s['updates'] == 1 else 'are'} updated with the value, range and flag this file gives now."))
    if s["changed"]:
        names = list(dict.fromkeys(line(x.get("title"), 60) for x in d["changed"].get("items") or [] if x.get("title")))
        out.append((True, f"{_n(s['changed'], 'record', 'records')} already here {'is' if s['changed'] == 1 else 'are'} updated with what this file says now"
                          + (f": {', '.join(names[:3])}" + (" and others" if len(names) > 3 else "") if names else "") + "."))
    b = job.get("restores") or {}
    if said := [_n(b[k], *w[:2]) for k, w in BRINGS.items() if w[2] and b.get(k)]:
        out.append((True, f"This export also has {_and(said)}. Those you have here already stay as they are."))
    if b.get("prepLeft"):
        out.append((True, f"{_n(b['prepLeft'], 'visit prep item', 'visit prep items')} of this export can't be kept: there are too many."))
    return out


_LEFT_OUT = re.compile(r"\b(?:left out|skipped|(?:weren't|wasn't) read|dated after today)\b", re.I)   # import-jobs.js SAYS_LEFT_OUT, and a date to look at


def _said_by_import(job):
    """[(open, words)]: the importer's notes, open those to look at before adding and those that say something was left out."""
    check = set(job.get("check") or [])
    out = [(w in check or bool(_LEFT_OUT.search(w)), w) for w in job.get("warnings") or [] if isinstance(w, str)]
    out.sort(key=lambda x: not x[0])
    out[:NOTES] = [(o, plain(line(w, 2000))) for o, w in out[:NOTES]]   # (the rest are only counted: _capped)
    files = (job.get("aside") or {}).get("files") or []
    if files:
        out.insert(0, (True, f"{_n(len(files), 'file has', 'files have')} no records Sanguity can read, and {'is' if len(files) == 1 else 'are'}n't added with these: "
                             + ", ".join(line(f, 60) for f in files[:3]) + (" and others" if len(files) > 3 else "") + "."))
    return out


def _columns_taken(summary):
    """Which columns the engine is sure of, said beside what it asks."""
    out = []
    for rel, x in sorted((summary.get("columns") or {}).items()):
        sure = [f"{csv_labs.PARTS[g['field']]} from “{line(x['headers'][int(i)], 40)}”" for i, g in sorted(x["guess"].items(), key=lambda y: int(y[0])) if not g.get("guessed")]
        if sure:
            out.append((True, (f"{line(rel, 60)}: " if len(summary["columns"]) > 1 else "") + f"Sanguity takes {_and(sure)}."))
    return out


def _capped(notes):
    notes = sorted(notes, key=lambda x: not x[0])
    out = [{"open": o, "said": line(w, NOTE)} for o, w in notes[:NOTES]]
    if len(notes) > NOTES:
        out.append({"open": notes[NOTES][0], "said": f"And {_n(len(notes) - NOTES, 'more note', 'more notes')}"})
    return out


def _shown_asks(asks):
    """The first ASKS, those still to answer before the others where there are more."""
    if len(asks) > ASKS:
        first = {id(q) for q in sorted(asks, key=lambda q: not (q["ask"]["must"] and q["ask"]["picked"] is None))[:ASKS]}
        asks = [q for q in asks if id(q) in first]
    return [q["ask"] for q in asks]


# ---------------------------------------------------------------- answering, and adding

def answer(db, pid, jid, uid, answers):
    """Keep answers ({question id: value, a list of them, or None to take it back}) with a waiting job, and the review then.
    Raises jobs.Refused: 400 (never with what was sent) for one that isn't offered, 409 for a job not waiting."""
    jobs.freshen(db, pid, jid)
    with jobs.preview_lock(jid), dbm.transaction(db):
        r, summary, job = _read(db, pid, jid, uid)
        if r["state"] != "preview":
            jobs._refuse_not_preview(db, pid, jid)
        if not isinstance(answers, dict) or not 0 < len(answers) <= ANSWERS:
            raise jobs.Refused(NOT_ASKED, 400)
        asks = {q["ask"]["id"]: q for q in _worded(db, pid, r, summary, job)[1]}
        kept = {i: [q["mark"], q["ask"]["picked"]] for i, q in asks.items() if q["ask"]["picked"] != q["sure"]}
        for i, v in answers.items():
            q = asks.get(i)
            if q is None or not (v is None or _fits(q, v)):
                raise jobs.Refused(NOT_ASKED, 400)
            kept.pop(i, None)
            v = sorted(v, key=int) if isinstance(v, list) else v
            if v is not None and v != q["sure"]:
                kept[i] = [q["mark"], v]
        summary["answers"] = kept
        for q in asks.values():
            q["ask"]["picked"] = q["sure"]
        now = _kept(list(asks.values()), kept)
        if _changed(now, "pay") and _changed(now, "sign"):   # (each has the file read again, with one of the two)
            raise jobs.Refused(ONE_CHANGE, 400)
        db.execute("UPDATE jobs SET summary=? WHERE id=? AND state='preview'", (crypto.enc(json.dumps(summary)), jid))
    return _worded(db, pid, *_read(db, pid, jid, uid))[0]


def add(db, pid, jid, who, ip=None):
    """Save a waiting job with its answers, or have its file read again with them, and the review then. who: the account.
    Raises jobs.Refused (409) while a question is open, or with nothing to add."""
    jobs.freshen(db, pid, jid)
    r, summary, job = _read(db, pid, jid, who["id"])
    if r["state"] != "preview":
        jobs._refuse_not_preview(db, pid, jid)
    out, asks, again = _worded(db, pid, r, summary, job)
    if _open(asks):
        raise jobs.Refused(OPEN, 409)
    if not out["can_add"]:
        raise jobs.Refused(out["said"] or ALL_HERE, 409)
    if again:
        _read_again(db, pid, jid, summary, asks, who, ip)
    else:
        jobs.confirm(db, pid, jid, who["id"], ip=ip,
                     labs={q["ref"]: q["send"][q["ask"]["picked"]] for q in asks if q["kind"] == "name" and q["ask"]["picked"] is not None
                           and not (q["before"] and q["ask"]["picked"] == q["sure"])},
                     units={q["ref"]: q["send"][q["ask"]["picked"]] for q in asks if q["kind"] == "unit" and q["ask"]["picked"] is not None})
    return _worded(db, pid, *_read(db, pid, jid, who["id"]))[0]


def _read_again(db, pid, jid, summary, asks, who, ip):
    if isinstance(summary.get("columns"), dict):
        columns = {rel: {i: g["field"] for i, g in x["guess"].items() if not g.get("guessed")} for rel, x in summary["columns"].items()}
        for q in asks:
            if q["ask"]["picked"] not in (None, "none"):
                columns[q["rel"]][q["ask"]["picked"]] = q["field"]
        return jobs.reread(db, pid, jid, None, ip, columns=columns, who=who)
    if any(q["kind"] == "sign" and q["ask"]["picked"] != q["sure"] for q in asks):
        return jobs.reread(db, pid, jid, {q["rel"]: q["ask"]["picked"] for q in asks if q["kind"] == "sign"}, ip, who=who)
    choose = {}
    for q in asks:
        if q["kind"] == "pay":
            v, send = q["ask"]["picked"], q["send"]
            choose[q["key"]] = [send[x] for x in v or []] if q["ask"]["many"] else [send[v]] if q["key"] == "dates" else send[v or "no"]
    return jobs.reread(db, pid, jid, None, ip, choose=choose, who=who)
