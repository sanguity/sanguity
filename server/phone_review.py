"""The review of an import in words, for the phone app (phone mode only; its routes are routes_phone_review.py's): what a
file's read would add, what's here already, what the person has to say first, and what the file changes. jobs.py does the
work: this puts its job in words, keeps the answers and hands them over.

  review(db, pid, jid, uid)            -> the answer below
  answer(db, pid, jid, uid, answers)   the same, with these answers kept in the job's sealed summary ("answers")
  add(db, pid, jid, who, mark, ip)     saves with them (jobs.confirm), or has the file read again where what was asked is how to
                                       read it (jobs.reread: a spreadsheet's columns, a payments file's choice); mark: the one of
                                       the review the person saw, refused with the review as it is now where that's another

  {"state": "reading" | "review" | "nothing" | "saving" | "saved" | "failed", "title", "from", "to" (days), "headline",
   "already", "groups": [{"name", "n", "rows": [{"what", "value", "day", "ahead"}], "more"}], "later", "left", "notes": [{"open",
   "said", "read", "unread"}], "asks": [{"id", "said", "why", "must", "many", "options": [{"value", "said", "own"}], "picked"}], "button", "can_add",
   "said", "stays", "stays_notes", "import", "keep", "mark"}

"mark": what the answer says and asks, hashed, with what's picked. Add is for that answer alone: one that says something else
by then isn't saved, nor when it does as its turn to be saved comes (jobs._save_agreed).
"groups": what the app has a screen for; "later": the rest, counted in one sentence, before it's added too.
"headline": once it's saved, how many records were, also those an earlier choice then hides or joins with another.
"left": before it's saved, that some of it can't be, which the open notes tell ("3 things can't be added. See below."), else null.
"stays": once it's saved, what undoing it leaves, as the person has changed it since, and what becomes of what's set on
a medication (phone_undo.left), else null; "stays_notes": each sentence of that in the form of "notes", where there's any.
"keep": of a waiting import none of whose files holds records, but all of which can be kept as documents (phone_keep.py): {"n": how many
files, "pictures": how many of them are JPEGs, which can be the pages of one, "title": one's, from its name}; else null.
"said" says so, and there's nothing to add.
Asks: "picked" is null until the person chooses, but where the engine is sure (a lab name written another way) or they
chose before; "many" takes a list of values. An option with "own" is the app's words; the others are the file's or the records',
their names in quotes, whatever they say. "why" says of a pick nobody made for this file where it's from, until it's theirs. Nothing is saved while one with "must" has nothing picked. An answer is kept
with what its question said (_mark) and counts only while it still says that: records saved meanwhile can change it.

Everything in a job came out of a reader that isn't trusted (sandbox.py). So each text is one plain line of at most LINE
or NOTE characters, rows, notes and asks are capped with the rest counted, a value or key of the job is never passed on
(an option goes by what it means, hashed: _values), and a correction in an export is named by the record it finds here or in the file, never by
what the export says that record is.

A note with "read" is what was noticed while the files were read, in the reader's words; the others are the app's own. One that says a file
wasn't read has "unread": true, and those come first; the others don't have it.

What an export changes is told by the rows export.restore writes, in a transaction that's undone (_put_back): never by a
second reading of its rules, which could say something else than what's then saved. The file's records are stored in it as
well, and all the app's pages built of them once: a file they can't be built of is refused there (phone_try.py).

That a file wasn't read is the first of the notes (_unread), also once the others are saved, and "title" never names it. Then whose records the files say they hold, where they do, open unless it's the profile's own person (_whose)
or the question of two birth dates was answered with the same person.

What changes a record already here is said one by one; what an export changes of nothing that's here is one note that isn't open, counted by kind (FRESH), but for
what's for later files too. What changes a medication already here is said next, each of it, never only counted, whatever name the export has it under (_Meds): its own changes, its doses and
schedule lines, and what the file's records make of it. Doses later than now are left out, and said to be.

A result dated after today is said to be ("ahead"), after those that aren't, and "to" leaves it out. Days are the
person's (their time zone, else the phone's).
"""
import collections, hashlib, heapq, json, posixpath, re
from datetime import datetime, timedelta

from . import (appeals, bidi, calendar, clock, costplan, crossmatch, crypto, db as dbm, doccat, documents, edits, encounters, export, family, insurance,
               jobs, keydocs, labmap, medications, phone, phone_keep, phone_lines, phone_meds, phone_more, phone_move, phone_try, phone_undo, phone_zones, plainwords, preview, problems, records, settings, steady, summary, unitreview, units, uploads)
from .importers import _payments, _people, common, csv_labs

ROWS = 3            # of each group
LINE, NOTE = 120, 400   # a name's or an option's characters at most, a note's
NOTES, ASKS, CORRECTIONS = 40, 40, 20   # shown at most, the rest counted
MEDS = 500          # lines of what changes medications here, and names of others it brings something for: all are shown, so an export with more can't be added
TOO_MANY_MEDS = "This export changes more about medications than can be shown, so it can't be added."
ANSWERS = 1000      # taken at once
OPEN = "Answer the questions first."
SEEN = "This isn't the review you saw. Look at it again."
TWICE = "Two of these are the same column. Pick a different one for each."
ONE_CHANGE = "Read the file again with the change you made first."
NOT_ASKED = "That isn't an answer to what's asked here. Look at the review again."
NOT_KNOWN = ("Sanguity couldn't tell what these files are, so it didn't read them. It reads exports from patient portals and from "
             "Apple Health, health summaries, claims, and lab results in a PDF or a spreadsheet. Nothing was saved.")
ALL_HERE = "All of this is here already."
ALL_BUT_LEFT = "Everything that can be added is here already."   # (true either way: said beside any note but of a repeat, and where they're no longer known)
NONE_TO_CHOOSE = ("Nothing to choose from", "Sanguity found no payments in this file to choose from, so there's nothing to add.")
OWN_ALL = "Your own visit prep notes in this export couldn't be read, so they won't be put back."
OWN_SOME = "Some of your own visit prep notes in this export couldn't be read, so they won't be put back."
EMPTY = "There was nothing in these files that Sanguity can add."

# (name, the counts in it) of each group the app has a screen for in version 1: an event's kind, or a count of jobs.summarise's
SHOWN = (("Lab results", ("results", "lab")), ("Vital signs", ("vitals",)), ("Medications", ("med",)),
         ("Pharmacy fills", ("rx",)), ("Visits", ("visit", "stay")), ("Conditions", ("problems",)), ("Allergies", ("allergies",)),
         ("Vaccines", ("immunization",)), ("Procedures", ("procedure",)), ("Imaging and other reports", ("imaging", "study")),
         ("Letters and notes", ("letter", "document")), ("Messages", ("message", "appt_msg", "auto_msg")),
         ("Calls and chart activity", ("contact",)))
# what's saved and has none yet (phone_more.WORDS), by the same names: (one, many)
LATER = {"claim": ("claim", "claims"), "payments": ("payment", "payments"), "exercise": ("workout", "workouts"), "workouts": ("workout", "workouts"),
         "watch_days": ("day of activity", "days of activity"), "ecg": ("ECG", "ECGs"), "ecgs": ("ECG", "ECGs"),
         "rhythm": ("irregular rhythm notification", "irregular rhythm notifications"),
         "glucose_readings": ("glucose reading", "glucose readings"), "cgm_days": ("day of glucose sensor readings", "days of glucose sensor readings"),
         "heights": ("height", "heights"), "cycle": ("cycle record", "cycle records"), "journal": ("journal entry", "journal entries"),
         "mood": ("mood entry", "mood entries"), "weights": ("weight", "weights"), "bp_readings": ("blood pressure reading", "blood pressure readings"),
         "temp_readings": ("body temperature reading", "body temperature readings"), "upcoming": ("appointment", "appointments"),
         "family": ("family history entry", "family history entries")}
_WATCH = ("watch_days", "workouts", "ecgs", "rhythm", "bp_readings", "temp_readings", "glucose_readings", "cgm_days", "heights", "cycle")
_LISTS = ("results", "allergies", "problems", "upcoming", "payments", "family")   # besides events: what counts as a record
_GROUP = {k: name for name, ks in SHOWN for k in ks}
# a kind of record in words, where a correction moves one there or an update names it
KIND = {"visit": "Visits", "contact": "Calls and chart activity", "procedure": "Procedures", "imaging": "Imaging", "study": "Reports",
        "message": "Messages", "appt_msg": "Messages", "auto_msg": "Messages", "letter": "Letters", "document": "Documents"}
# what else an export brings (export.restore's counts, _put_back's): (one, many, whether there's a screen for it)
BRINGS = {"doses": ("logged dose", "logged doses", True), "reminders": ("medication reminder", "medication reminders", True),
          "medEntries": ("medication of your own or change to one", "medications of your own or changes to them", True),
          "ownMeds": ("medication of your own", "medications of your own", True),
          "supply": ("medication supply setting", "medication supply settings", True),
          "familyEntries": ("family history entry of your own or change to one", "family history entries of your own or changes to them", False),
          "ownFamily": ("family history entry of your own", "family history entries of your own", False),
          "docCatalog": ("document's details", "documents' details", True), "docTags": ("document tag", "document tags", False),
          "docLinks": ("document link", "document links", True), "docRules": ("document rule", "document rules", False),
          "journal": ("journal entry", "journal entries", False), "photos": ("photo", "photos", False),
          "costPlans": ("plan year", "plan years", False), "costBills": ("bill", "bills", False), "insurance": ("insurance plan", "insurance plans", False),
          "followups": ("follow-up", "follow-ups", False), "requests": ("records request", "records requests", False),
          "appeals": ("appeal", "appeals", False), "prep": ("visit prep item", "visit prep items", False),
          "prepOwn": ("visit prep note of your own", "visit prep notes of your own", False),
          "prepBare": ("appointment's visit prep with no items", "appointments' visit preps with no items", False)}   # (bare_preps)
TITLES = {"epic-mychart": "MyChart export", "sanguity": "Sanguity export", "ccda": "Health summary", "fhir": "Health records file",
          "apple-health": "Apple Health export", "carespace": "CareSpace export", "csv": "Lab results spreadsheet", "pdf-labs": "Lab report",
          "scan-labs": "Scanned lab report", "bcbs": "Blue Cross Blue Shield claims", "uhc": "UnitedHealthcare claims",
          "claims-csv": "Insurance claims spreadsheet", "payments-csv": "Payments spreadsheet", "payments-firefly": "Firefly III payments",
          "payments-ofx": "Bank or card statement", "payments-qif": "Bank or card statement"}


# ---------------------------------------------------------------- words

def line(text, most=LINE):
    """A text of a job's as one plain line, cut to most characters."""
    text = _payments.clean(crypto.mended(text[:most * 20]) if isinstance(text, str) else "", most + 1)
    return text if len(text) <= most else text[:most - 1].rstrip() + "…"


def quoted(text, most=80):
    """A name of the file's or the records', told from the app's own words: in quotes, with none inside it to end them."""
    return f"“{line(bidi.QUOTES.sub('', text) if isinstance(text, str) else '', most)}”"


def bare(text, most=40):
    """A unit, a value or a date of the file's within a sentence: as it is where it's a single word, which says nothing of its
    own, else in quotes."""
    text = line(text, most)
    return text if text and not re.search(r"\s", text) and not bidi.QUOTES.search(text) else quoted(text, most)


def _n(n, one, many):
    return f"{n:,} {one if n == 1 else many}"


def _and(items):
    return items[0] if len(items) == 1 else ", ".join(items[:-1]) + " and " + items[-1] if items else ""


def _date(day):
    """A day (ISO) within a sentence: Feb 14, 2026."""
    try:
        return plainwords.day_said(day)
    except (AttributeError, TypeError, ValueError):
        return "undated"


# the importers' and jobs' own sentences, in words for someone with a phone and no server: whole ones first, then parts
_WHOLE = [(re.compile(p, re.S), w) for p, w in (
    (r"^Sanguity didn't recognise these files\..*", NOT_KNOWN),
    (r"^" + re.escape(jobs.INTERRUPTED), "This was stopped before it finished, and nothing was saved. Add the files again."),
    (r"^" + re.escape(jobs.NOTHING), EMPTY), (r"^" + re.escape(jobs.NOTHING_NEW), ALL_BUT_LEFT), (r"^" + re.escape(jobs.ALL_HERE), ALL_BUT_LEFT),
    (r"^The .*?importer returned records Sanguity can't load: ?.*$", phone_try.CANT),
    (r"^Without the duplicates, the .* records couldn't be loaded: .*?(?= Nothing was saved\.|$)", "What's new in these files couldn't be put together on its own."),
    (r"^There's no importer called .*?(?= Nothing was saved\.|$)", "Sanguity can't read this kind of file."),
    (r"^There isn't room to read this upload: .*", "There isn't enough free space on this phone to read these files. Nothing was saved."),
    (r"^There isn't room in the data folder to unpack this upload\..*", "There isn't enough free space on this phone to unpack these files. Nothing was saved."),
    (r"^The preview of this import is gone; start it again\.", "This review is gone. Add the files again."),
    (r"^None of the importers recognised these files\.", "Sanguity couldn't tell what these files are."),
    (r"^Its results are being read already: .*", "Its results are being read already."),
    (r"^What this import asks has changed since the page was opened\..*", "What's asked has changed. Look at the review again."))]
_PARTS = [(re.compile(p), w) for p, w in (
    (r"(?<=dated after today \()\d{4}-\d\d-\d\d(?:, (?:\d{4}-\d\d-\d\d|…))*(?=\))", lambda m: "; ".join(x if x == "…" else _date(x) for x in m[0].split(", "))),
    (r"shown as dated ahead of today\b", "shown as dated after today"),
    (r" The details are in the app's log\.", ""),
    (r"so the Costs tab counts only the adjusted one", "so only the adjusted one counts"),
    (r"a mark the Costs tab makes", "a mark Sanguity makes"),
    (r"can't be shown in every browser\. Send it as a JPEG: on an iPhone, .*? or set Camera", "can't be kept. Use a JPEG: on an iPhone, set Camera"),
    (r"its layout may have changed: please open an issue with an anonymised sample\.", "its layout may have changed, and Sanguity can't read the new one yet."),
    (r" Expected FHIR JSON: .*? \.json resources\.", ""), (r"with the JSON before it, over", "with the files before it, over"),
    (r"isn't readable JSON(?: \(\w+\))?", "can't be read"), (r"it isn't valid JSON", "it's damaged or cut short"),
    (r"isn't valid JSON and was skipped", "couldn't be read and was skipped"), (r"that weren't valid JSON", "that couldn't be read"),
    (r"isn't the JSON object an Epic export writes", "isn't what an Epic export writes"), (r"\bJSON files?\b", lambda m: m[0][5:]),
    (r"The importer stopped with an error while reading", "Something went wrong while reading"),
    (r"it can be used to attack the server", "it can be used to do harm"),
    (r"more of the server's memory", "more memory"),
    (r"Reading PDFs needs the pypdf package, which isn't installed on this server\.", "This version of the app can't read PDFs."),
    (r"([Tt])his server has no (?:text recognition|Tesseract)", r"\1his version of the app has no text recognition"),
    (r"than this server (?:allows|keeps)", "than Sanguity takes"),
    (r"(?:on|by) this server", "on this phone"),
    (r"(?:isn't|is not) well-formed XML \((?:[^()]|\([^()]*\))*\)", "couldn't be read"), (r"(couldn't be read as a spreadsheet near line \d+): [^.]*\.", r"\1."),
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
    (r"\bThis upload says its\b", "These files say their"), (r"\bThis upload holds\b", "These files hold"), (r"\bThis upload gives\b", "These files give"),
    (r"finish the upload again", "add the files again"),
    (r"\b(?:the|this|an) upload\b", "these files"), (r"(?<![\w./\\-])Upload(?![\w/\\-]|\.\w)", "Add"), (r"(?<![\w./\\-])upload(?![\w/\\-]|\.\w)", "add"),
    (r"until an admin checks it", "until it's checked"),
    (r"\breload the page to see", "look again to see"), (r"\bReload the page\.", "Look at the review again."))]


_IN_QUOTES = r"“[^”]*”|\"[^\"]*\"|(?<!\w)'[^']*'(?!\w)"
_NAMES_ONE = re.compile(r"server|upload|costs|json|admin|reload|readme|browser", re.I)


def plain(text, names=()):
    """A message of the engine's for someone who has a phone and no server: the words that name one said otherwise. What a
    file says itself, in quotes, and its name (names: the files') stay as they are."""
    held = []

    def hold(m):
        held.append(m[0])
        return f"\x00{len(held) - 1}\x00"

    text = text.replace("\x00", "")
    names = sorted({n for n in names if n and n in text and _NAMES_ONE.search(n)}, key=len, reverse=True)   # (an export can hold thousands)
    text = re.sub("|".join([*(rf"(?<!\w){re.escape(n)}(?!\w)" for n in names), _IN_QUOTES]), hold, text)
    for rx, words in _WHOLE:
        text = rx.sub(lambda m, w=words: w, text)
    for rx, words in _PARTS:
        text = rx.sub(words, text)
    return re.sub("\x00(\\d+)\x00", lambda m: held[int(m[1])], text).strip()


# ---------------------------------------------------------------- counts, as the web page's review has them (import-jobs.js)

def _counted(c):
    """{kind or count: n} of a job's counts, a lab draw left out where there are results, a workout counted once."""
    c = c if isinstance(c, dict) else {}
    kinds = c.get("kinds") or {}
    out = {k: n for k, n in kinds.items() if n > 0 and k != "labitem" and not (k == "lab" and c.get("results"))}
    out.update({k: c[k] for k in _LISTS + _WATCH if c.get(k) and not (k == "workouts" and kinds.get("exercise"))})
    return out


def beyond(data, dups=None):
    """{"weights", "other": n} of the profile-wide lists' entries jobs.summarise doesn't count, less dups' (preview.find's)."""
    n = collections.Counter()
    for path, items in preview._meta_lists(data).items():
        if path not in ("problems", "upcoming", "outOfPocket.payments", "familyHistory"):
            n["weights" if path == "clinicWeights" else "other"] += len(items) - len(((dups or {}).get("meta") or {}).get(path, ()))
    return {k: v for k, v in n.items() if v > 0}


def _phone_counts(job, phone_):
    """_counted, with what the web page's counts don't have (beyond) and each under the kind the records show it as."""
    out = collections.Counter(_counted(job.get("counts")))
    for k in ("weights", "other"):
        out[k] += phone_.get(k) or 0
    vitals = min(phone_.get("vitals") or 0, out["results"])   # (a visit's vital signs are counted with the results)
    out["results"] -= vitals
    out["vitals"] += vitals
    for k, to, n in phone_.get("shown_as") or []:
        n = min(n, out[k])
        out[k] -= n
        out[to] += n
    return {k: n for k, n in out.items() if n > 0}


def split(job, phone_=None):
    """What a job (jobs.describe) brings, counted: {"records", "later" (of those, the ones with no screen), "new", "here"
    (already), "same" (possibly the same as another source's), "copies", "updates", "changed" (counted in here), "skipped"
    (here less those three: neither added nor changed)}. phone_ (prepared's): with what the web page doesn't count."""
    d, counts = job.get("duplicates") or {}, _counted(job.get("counts")) if phone_ is None else _phone_counts(job, phone_)
    records_ = sum(counts.values())
    draws = (job.get("total") or job.get("counts") or {}).get("results")
    skipped = max(0, d.get("events", 0) - ((d.get("kinds") or {}).get("lab", 0) if draws else 0) + d.get("results", 0) + d.get("other", 0))
    skipped += sum((d.get("watch") or {}).get(k, 0) for k in _WATCH)
    copies, updates, changed = d.get("copies", 0), d.get("updates", 0), (d.get("changed") or {}).get("n", 0)
    same = (phone_ or {}).get("possible", len(job.get("possible") or []))   # (the page's list stops at crossmatch.LISTED)
    return {"records": records_, "later": sum(n for k, n in counts.items() if k not in _GROUP), "new": max(0, records_ - same - copies), "same": same,
            "here": skipped + copies + updates + changed, "skipped": skipped, "copies": copies, "updates": updates, "changed": changed}


# ---------------------------------------------------------------- what's worked out when a file is read (jobs._report)

def zone_of(db, pid):
    """The time zone the days of profile pid are said in: its owner's, or None for the phone's own."""
    return calendar._zone(_owners(db, pid, "dates.timeZone"))


def _owner(db, pid):
    """The account profile pid is of ({"id", "username"}), or None: the one person's (phone.person)."""
    return phone.person(db)


def _owners(db, pid, key):
    """The setting key as profile pid's owner has it, or its default."""
    r = _owner(db, pid)
    return settings.effective(db, None, r["id"] if r else None)[key][0]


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


def prepared(db, pid, name, data, dups, watch=None, possible=0, own=None, names=(), fill=None):
    """What the review shows of a read that its summary hasn't: {"rows": {group: [[what, value, time, its place in labs]]}, the
    latest ROWS of those before today, about today and after, so which is the latest is said right whenever it's asked;
    "vitals": how many of the results are vital signs; "weights", "other": beyond's; "shown_as": [[kind, the one the
    records show it as, n]]; "possible": how many results may be another source's; "from", "to": the first and the last
    day in the file, none after today; "chosen": _as_chosen's; "back", "meds", "until": what an export puts back, _put_back's}. name: the
    importer's; data: the records read, their names as matched; dups: preview.find's; watch: the wearable's data that's new; own, names: jobs._report's; fill:
    phone_move.Move's, of the settings that come with it. Raises jobs.Failed for a file that holds something the app can't show."""
    today = clock.today()
    now, soon = today.isoformat(), (today + timedelta(days=1)).isoformat()
    lots, times, vitals = collections.defaultdict(lambda: ([], [], [])), set(), 0

    def put(group, what, value, t, i=None):
        t = str(t or "")
        lot = lots[group][0 if t[:10] < now else 1 if t[:10] <= soon else 2]
        x = (t, -len(lot), what, value, i)   # (no two alike, so what and value are never compared)
        lot.append(x)
        if len(lot) > 1000:
            lot[:] = heapq.nlargest(ROWS, lot)

    was = [e for e in data.get("events") or [] if isinstance(e, dict) and not e.get("hidden")]
    events, shown_as = [{k: e.get(k) for k in ("id", "k", "t", "title")} for e in was], collections.Counter()
    encounters.tidy(events, {})   # (a contact the file calls a visit, a title of a bill's: as the records show them)
    for e, had in zip(events, was):
        times.add(str(e.get("t")))
        if str(e.get("id")) in dups["events"]:
            continue
        if e["k"] != had.get("k"):
            shown_as[(str(had.get("k")), e["k"])] += 1
        if g := _GROUP.get(e.get("k")):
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
                    put("Vital signs" if vital else "Lab results", s.get("name"), (p, s.get("unit")), p[0], i)
                    vitals += vital
        for n, p in enumerate(s.get("txt") or []):
            if isinstance(p, list) and len(p) > 1 and n not in dups["txt"].get(i, ()):
                times.add(str(p[0]))
                put("Vital signs" if vital else "Lab results", s.get("name"), str(p[1]), p[0], i)
                vitals += vital
    for path, items in preview._meta_lists(data).items():
        for n, x in enumerate(items):
            if path == "clinicWeights" and isinstance(x, list) and len(x) > 1:   # [time, pounds, where]
                times.add(str(x[0]))
            if not isinstance(x, dict) or n in dups["meta"].get(path, ()):
                continue
            if path == "problems":
                t, value = phone_more.written_alone(x) or (str(x.get("date") or "")[:10], None)   # ("Since 2010": no day)
                put("Allergies" if x.get("type") == "Allergy" else "Conditions", _problem_name(x), value, t)
    times |= {str(x.get("d")) for x in preview._meta_lists(data).get("outOfPocket.payments") or [] if isinstance(x, dict)}
    times |= {str(x.get("start")) for x in (watch or {}).get("ecg") or [] if isinstance(x, dict)}
    times |= set((jobs._with_days(None, watch) or {}).values()) if watch else set()
    whole = sorted(t for t in times if re.match(r"\d{4}-\d{2}-\d{2}(?!\d)", t) and t[:10] <= soon)
    raw, zone = sorted({t[:10] for t in whole}), zone_of(db, pid)
    ends = {*raw[:2], *raw[-3:]}   # (a time's day is its own or one beside it)
    days = [d for t in whole if t[:10] in ends and (d := _day(t, zone)) and d <= now]

    def said(v):
        return line(v if isinstance(v, str) else " ".join(x for x in (preview._sample_value(v[0]), units.said(str(v[1] or "").strip())) if x)) if v else None
    return {"rows": {g: [[line(what), said(v), t[:40], i] for lot in ls for t, _, what, v, i in heapq.nlargest(ROWS, lot)] for g, ls in lots.items()},
            "vitals": vitals, **beyond(data, dups), "shown_as": [[*k, n] for k, n in shown_as.items()], "possible": possible,
            "from": min(days, default=None), "to": max(days, default=None), "chosen": _as_chosen(db, pid, name, data, dups),
            **_put_back(db, pid, name, data, dups, own, names, fill)}


def _problem_name(x):
    """An allergy's or a condition's name; an allergy record's that's only a code of none known, in that code's words, and its reactions but one
    recorded as "None"."""
    name, told = x.get("name"), [r for r in problems.reactions(x) if isinstance(r, str)] if x.get("type") == "Allergy" else []
    real = [r for r in told if not phone_more.nothing(r)]
    if len(real) < len(told) and isinstance(name, str) and name.endswith(all_ := f" ({', '.join(told)})"):
        name = name.removesuffix(all_) + (f" ({', '.join(real)})" if real else "")
    code = problems._allergy_name(x) if x.get("type") == "Allergy" else None
    return name.replace(code, problems.NKA_CODES[code], 1) if code in problems.NKA_CODES and isinstance(name, str) else name


# ---------------------------------------------------------------- what an export puts back, each change with the record it changes

class _Records:
    """The records a change can be of, those here and the file's, by the keys it finds them by (edits.keys_of). shown: those
    here as they're seen."""

    def __init__(self, db, pid, data, shown):
        self.zone = zone_of(db, pid)
        self.here = records.assemble(db, pid, raw=True) or {}   # by their keys as imported
        self.day = settings_today(db, pid)
        self.mine = _medications(shown, self.day)
        self.seen = {e["id"]: e for e in shown.get("events") or []}
        self.as_, self.then = {}, {}
        self.new = data
        self.sides, self.points, self.meds = [self._index(self.here), self._index(data)], None, None
        labs = [s for s in [*(self.here.get("labs") or []), *(shown.get("labs") or [])] if isinstance(s, dict)]
        self.tests = {(k, common.unit_key(str(s.get("unit") or ""))) for s in labs for k in self.called(s.get("name"), labmap.own_code(s))}
        self.named = {k for k, _ in self.tests}

    @staticmethod
    def called(name, code=None):
        """What a lab test is found by: its name as labmap.norm has it, and its code where it has one."""
        return {labmap.norm(name), *([f"loinc:{str(code).split('|')[0].strip()}"] if code else [])}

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
        if here:
            return self.event(here[0].get("id"), len(here) - 1), True
        return f"{self._words(new[0].get('title'), new[0].get('t'))}{self._like(len(new) - 1)} (new)", False

    def event(self, i, like=0):
        """The record here with the id i, in words. like: how many more are like it."""
        e = self.seen.get(i) or next((e for e in self.here.get("events") or [] if e.get("id") == i), {})
        return f"{self._words(e.get('title'), e.get('t'))}{self._like(like)} (already here)"

    @staticmethod
    def _like(n):
        return f", and {n:,} more like it" if n > 0 else ""

    def _words(self, title, t):
        return f"{quoted(title) if line(title) else 'A record with no name'}, {_date(_day(t, self.zone))}"

    def _gone(self, was):
        was = was if isinstance(was, dict) else {}
        return f"{self._words(was.get('title'), was.get('t')) if was.get('title') else 'A record'} (not in these records)"

    def result(self, key, shift=None):
        """(a lab result by its point key (crossmatch.result_key) in words, whether it's here), with, for shift (days,
        minutes), its day moved by them (None: it's nowhere)."""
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
            return ("A lab result (not in these records)", False, None)[:3 if shift else 2]
        s, p, field = here or new
        value = preview._sample_value(p) if field == "pts" else str(p[1])
        words = " ".join(x for x in (bare(value, 60), bare(units.said(line(s.get("unit"), 40))) if field == "pts" and line(s.get("unit")) else "") if x)
        said = f"{quoted(s.get('name'))} {words}, {_date(_day(p[0], self.zone))} ({'already here' if here else 'new'})", bool(here)
        return (*said, self.moved(p[0], shift)) if shift else said

    def moved(self, t, shift):
        """The day in words of a time moved as a correction moves it (edits.shifted)."""
        try:
            return _date(_day(edits.shifted(t, *shift), self.zone))
        except (TypeError, ValueError, OverflowError):
            return "undated"

    def meet(self, shown, after):
        """What the medications are called once the file is in (after: the records as they'd be served): a medication here can
        have another name by then, which is what the file's own parts may have it under."""
        def ids(data):   # {a medication's key: the records it's made of}
            return {m["key"]: [*(i for s in m["spans"] for i in s["ids"]), *(f["id"] for f in m["fills"])] for m in medications.history(data)}
        was, self.then = {i: key for key, of in ids(shown).items() for i in of}, _medications(after, self.day)
        for key, of in ids(after).items():
            if key not in self.mine and (here := next((was[i] for i in of if was.get(i) in self.mine), None)):
                self.as_[key] = here

    def whose(self, key):
        """(the medication here that something is kept for under key, in words, as it's called now and by then; its key), or None."""
        if key in self.mine:
            return quoted(self.mine[key]["called"]), key
        if key in self.as_:
            return f"{quoted(self.mine[self.as_[key]]['called'])}, as {quoted((self.then.get(key) or {}).get('called') or key)}", self.as_[key]
        return None

    def key_of(self, name):
        """The key of the medication a name is of, as a journal entry has it: one of the person's own by its name too."""
        key = medications.med_key(name)
        return key if self.whose(key) else next((k for all_ in (self.mine, self.then) for k, m in all_.items() if medications.med_key(m["name"]) == key), key)

    def unmet(self, key):
        """The name of a medication that isn't here, that something is kept for under key."""
        return quoted(self.then[key]["called"]) if key in self.then else self.medication(key)[0].rsplit(" (", 1)[0]

    def medication(self, key):
        """record(), for the medication something is kept for under key (medications.med_key, or one of the person's own)."""
        if here := self.whose(key):
            return f"{here[0]} (already here)", True
        if self.meds is None:
            self.meds = {}
            for here, data in ((True, self.here), (False, self.new)):
                for e in data.get("events") or []:
                    if isinstance(e, dict) and e.get("k") in ("med", "rx"):
                        self.meds.setdefault(medications.med_key(e.get("title")), (e.get("title"), here))
        if key in self.meds:
            title, here = self.meds[key]
            return f"{quoted(title)} ({'already here' if here else 'new'})", here
        return (f"{quoted(key)} (not in these records)" if not key.startswith(medications.OWN) else "A medication of your own"), False

    def relative(self, key):
        for here, data in ((True, self.here), (False, self.new)):
            for x in data.get("familyHistory") or []:
                if isinstance(x, dict) and family.entry_key(x) == key:
                    name = str(x.get("relation") or "Relative") + (f" ({x['name']})" if x.get("name") else "")
                    return f"{quoted(name)} ({'already here' if here else 'new'})", here
        return "A relative (not in these records)", False

    def paid(self, key):
        """A payment or a claim a Costs mark is on."""
        for here, data in ((True, self.here), (False, self.new)):
            for x in preview._meta_lists(data).get("outOfPocket.payments") or []:
                if isinstance(x, dict) and x.get("key") == key:
                    return f"{self._words(preview._paid(x), x.get('d'))} ({'already here' if here else 'new'})", here
        return self.record(key)


# export.restore's tables whose rows change a record: what each is said by is _changes'
_CHANGES = ("edits", "same_results", "look_marks", "cost_marks", "labmaps", "unit_choices", "csv_maps", "med_entries", "med_supply",
            "family_entries", "doc_catalog", "doc_links")
_KEPT_BY = ("med_doses", "med_reminders", "journal")   # ...and those of what's logged and scheduled for a medication, and its side effects
_ADDED = ("journal", "photos", "doses", "reminders", "ownMeds", "costPlans", "costBills", "ownFamily", "insurance", "followups", "requests",
          "appeals", "prep", "prepOwn", "prepBare", "docTags", "docRules")   # its counts that are only added to what's here


# restore's own refusals, each in words for the person: more than a profile keeps
_REFUSALS = (insurance.InsuranceError, costplan.PlanError, appeals.AppealError, doccat.CatalogError)


def _put_back(db, pid, name, data, dups, own, names, fill=None):
    """{"back": what an export puts back (None: nothing), found by export.restore itself, undone after (export.tried): {"fix":
    {"said": [the first CORRECTIONS changes in words, those to records already here first], "more", "more_here", "fresh": {kind: how many, of what isn't here (FRESH)}}, "adds":
    {_ADDED's: n}, "of": {_KEPT_BY's: the names of the medications not here that some of those are for}, "left": what it can't, "here": how many are here as they are}; "meds": what changes about the medications
    here, in words, each of it; "until": the time doses are put back until; "logged": how many typed doses it adds, those of its day that can stand for a time of the schedule, and those it has for a time hours ahead (med_log.beside); "cant": why none of the file can be saved, or
    None}. own: jobs._own_shown's; names: the files read. Raises jobs.Failed for what can't be shown (phone_try.py), and never
    a ValueError: jobs._explain would show its text."""
    groups, unread = own or (None, False)
    back = {"fix": {"said": [], "more": 0, "more_here": 0, "fresh": {}}, "adds": {}, "left": {"own": "all"} if unread else {}, "here": 0} \
        if own or export.brings(data) else None
    owner = _owner(db, pid)
    uid = owner["id"] if owner else phone.person_id(db)
    out = {"back": back, "meds": [], "until": f"{settings.local_now(db, uid):%Y-%m-%dT%H:%M}", "logged": [0, 0, 0], "cant": None}
    whole = groups or export.brings(data)
    if not whole and not fill and not (preview.adds_anything(preview.trim(data, dups)) or preview.changes(dups) or preview.updates(dups)):
        return out
    try:
        with phone_try.aside(db) as db:
            shown = steady.loads(records.served(db, pid) or b"{}")   # (kept with the records)
            if whole:
                return _found(db, pid, uid, name, data, dups, groups, names, out, shown, fill)
            was = phone_undo.hanging(db, pid, note=False)
            with export.undone(db):
                after = phone_try.tried(db, pid, uid, name, data, dups, fill)
                told = phone_lines.told(db, pid, was, "import", will=True)[0]
            return _with_meds(out, _Meds(), shown, after, told, settings_today(db, pid))
    except _REFUSALS as e:
        return {**out, "cant": line(str(e), 1000)}
    except phone_try.Unshown:
        raise jobs.Failed(phone_try.CANT) from None
    except ValueError as e:   # (its text could be the file's)
        raise RuntimeError(f"what an export puts back can't be found: {type(e).__name__}") from None


def _with_meds(out, meds, shown, after, told, day):
    """told: what it makes of the schedules, the doses and the entries set on the medications here (phone_lines.told), those it pauses first."""
    meds.compare(_medications(shown, day), _medications(after or shown, day))
    said = [words for _, words in told] + meds.told()
    return {**out, "cant": TOO_MANY_MEDS} if len(said) + sum(map(len, ((out["back"] or {}).get("of") or {}).values())) > MEDS else {**out, "meds": said}


def _found(db, pid, uid, name, data, dups, groups, names, out, shown, fill=None):
    """_put_back's. Only what's gone after it's tried is fetched then, and it's all put in words once it's undone: where the
    database is the app's own (phone_try.aside), nothing else can write meanwhile."""
    rec, had = _Records(db, pid, data, shown), []
    last, preps = {t: db.execute(f"SELECT IFNULL(MAX(id), 0) FROM {t}").fetchone()[0] for t in _CHANGES + _KEPT_BY}, last_prep(db)
    refiled = labmap.refiled_as(db, pid)

    def photo(name):   # whether it came along; nothing of it is read
        had.extend([name] if name in names else [])

    was = phone_undo.hanging(db, pid, note=False)
    with export.tried(db, pid, data, photo, own=groups, owner=_owner(db, pid), until=out["until"]) as n:
        rows = {t: db.execute(f"SELECT * FROM {t} WHERE profile_id=? AND id>? ORDER BY id", (pid, last[t])).fetchall() for t in last}
        every = edits._rows(db, pid) if rows["edits"] else []
        shown_as = labmap.refiled_as(db, pid)
        bare = bare_preps(db, pid, preps)
        after = phone_try.tried(db, pid, uid, name, data, dups, fill)
        told = phone_lines.told(db, pid, was, "import", will=True)[0]
    lines = _Lines()
    rec.meet(shown, after or {})
    zone = summary.time_zone(db, uid)
    kept, of = lines.meds.kept(rec, rows, out["until"], zone)
    _changes(lines, rec, data, rows, *([_hits(_corrected(db, pid, every, x)[1]) for x in (rec.here, _brought(data, dups))] if every else ({}, {})))
    _refiled(lines, db, pid, data, dups, {i: to for i, to in shown_as.items() if refiled.get(i) != to}, rec.named)
    mine = {t: sum(bool(_open_row(r["body"]).get("own")) for r in rows[t]) for t in ("med_entries", "family_entries")}
    n = {**n, "ownMeds": mine["med_entries"], "ownFamily": mine["family_entries"], "photos": len(had), "prepBare": bare}
    out["logged"] = [n["doses"], sum(d["t"][:10] == out["until"][:10] for d in phone_zones.read([_open_row(r["body"]) for r in rows["med_doses"]], zone)) - n["dosesBeside"], n["dosesFar"]]
    n.update(doses=n["doses"] - kept["med_doses"], reminders=n["reminders"] - kept["med_reminders"])   # (those said each)
    left = {"ahead": n["dosesAhead"], "prep": n["prepLeft"], "ownRoom": n["prepOwn_room"], "links": n["docLinks_dropped"], "photos": n["photos_missing"] - len(had)}
    back = {"of": of, "fix": lines.told(), "adds": {k: n[k] for k in _ADDED if n[k]}, "here": n["here"],
            "left": {**{k: v for k, v in left.items() if v}, **({"own": "some" if n["prepOwn"] else "all"} if n["prepOwn_left"] else out["back"]["left"])}}
    return _with_meds({**out, "back": back}, lines.meds, shown, after, told, rec.day)


def last_prep(db):
    """For bare_preps, before an export is put back."""
    return db.execute("SELECT IFNULL(MAX(id), 0) FROM visit_preps").fetchone()[0]


def bare_preps(db, pid, last):
    """How many appointments' visit preps since last hold no items: export.restore makes them and counts only items."""
    return db.execute("""SELECT COUNT(*) FROM visit_preps WHERE profile_id=? AND id>?
                         AND id NOT IN (SELECT prep_id FROM visit_prep_items WHERE prep_id IS NOT NULL)""", (pid, last)).fetchone()[0]


# what an export changes of what isn't here yet, counted in one note: (one, many)
FRESH = {"supply": ("medication's supply settings", "medications' supply settings"), "meds": ("medication's details", "medications' details"),
         "documents": ("document's details", "documents' details"), "links": ("document link", "document links"), "hidden": ("hidden record", "hidden records"),
         "fixes": ("correction", "corrections"), "marks": ("mark on a claim or payment", "marks on claims and payments"),
         "looked": ("answer to a question about a result or visit", "answers to questions about results and visits"), "units": ("unit choice", "unit choices"),
         "names": ("lab name", "lab names")}


class _Lines:
    """The changes in words: only those that can be among the first CORRECTIONS are kept, the rest counted; apart (meds)
    all of those to a medication already here; and those of nothing that's here only counted, by kind (fresh, FRESH's)."""

    def __init__(self):
        self.meds, self.fresh = _Meds(), collections.Counter()
        self.said, self.n = {True: [], False: []}, {True: 0, False: 0}   # by whether they're of a record already here

    def add(self, here, words):
        self.each(here, (words,), str)

    def each(self, here, items, words):
        """One line for each of items (a sequence), which words says."""
        self.n[here] += len(items)
        self.said[here] += [words(x) for x in items[:max(0, CORRECTIONS - len(self.said[here]))]]

    def told(self):
        said, here = [line(x, NOTE) for x in (self.said[True] + self.said[False])[:CORRECTIONS]], self.n[True]
        return {"said": said, "more": here + self.n[False] - len(said), "more_here": max(0, here - CORRECTIONS), "fresh": dict(self.fresh)}


# ---------------------------------------------------------------- what changes about the medications here

def _medications(data, day):
    """{key: {"name", "called": its name as its page has it, "now": whether it's taken on day, "dose": how the listing it's known by says to take it, "also": and each
    listed together with it (medications.each_directions), "hidden"}} of the medications in the records as they're seen, those hidden by hand too."""
    out = {}
    for m in data.get("medications") or []:
        spans = m.get("spans") or []
        dose, *also = medications.each_directions(spans, day) if spans else [""]
        out[m["key"]] = {"name": m.get("name"), "called": phone_meds.called(m), "now": medications.current(m, day), "dose": dose, "also": also, "hidden": False}
    return {**{m["key"]: {"name": m.get("name"), "called": phone_meds.called(m), "now": False, "dose": "", "also": [], "hidden": True} for m in data.get("hiddenMeds") or []}, **out}


class _Meds:
    """What a file changes about the medications already here, in words, every one: those of an export (add), what it logs and
    schedules for them (kept), and what's another once its records are in (compare)."""

    def __init__(self):
        self.said, self.adds = {}, []   # {what's alike: [the first's words, how many]}; what's logged and scheduled
        self.told_of = collections.defaultdict(dict)   # {key: {_medications' field: what it's said to change to}}

    def add(self, words, alike=None):
        """alike: what tells it from another change; more of one and the same are counted beside the first (a year's fills)."""
        self.said.setdefault(alike or words, [words, 0])[1] += 1

    def kept(self, rec, rows, now, zone):
        """The doses, schedule lines and side effects (_KEPT_BY's rows, an export's as they'd be kept) of medications here, by
        the name they have now or by then (_Records.whose), in the phone's zone: (how many of each were said, {of the others: whose they are})."""
        n, doses, of = collections.Counter(), collections.defaultdict(list), {t: {} for t in _KEPT_BY}

        def whose(t, key):
            if not (here := rec.whose(key)):
                of[t].setdefault(rec.unmet(key))
            return here and here[0]
        for r in rows["med_doses"]:
            d, = phone_zones.read([_open_row(r["body"])], zone)
            if name := whose("med_doses", d["med"]):
                doses[name].append(d)
        for r in rows["journal"]:
            x = _open_row(r["body"])
            if x.get("med") and (name := whose("journal", rec.key_of(x["med"]))):
                n["journal"] += 1
                how = f", {x['severity']} of 10" if x.get("severity") is not None else ""
                self.adds.append(f"Adds to your {name}: the side effect {quoted(x.get('title'))}{how}, {_date(x['t'][:10])}")
        for r in rows["med_reminders"]:
            x = _open_row(r["body"])
            if name := whose("med_reminders", x["med"]):
                n["med_reminders"] += 1
                state = "paused" if r["paused"] else "reminders off" if not r["remind"] else None if x["asneeded"] else "reminders on"
                self.adds.append(f"Adds to your {name}: {_scheduled(x)}{phone_meds._days_counted(x, _date)}" + (f" ({state})" if state else ""))
        for name, ds in doses.items():
            n["med_doses"] += len(ds)
            ds.sort(key=lambda d: d["t"])
            how = list(dict.fromkeys(map(_took, ds)))
            for i in range(0, len(how), 5):   # each amount is said, five to a line
                some = set(how[i:i + 5])
                self.adds.append(f"Adds to your {name}: {_doses([d for d in ds if _took(d) in some], now[:10])}")
        return n, {t: list(names) for t, names in of.items() if names}

    def compare(self, was, now):
        """What the file's own records make of the medications: was, now: _medications'."""
        for key, m in was.items():
            x, name = now.get(key), quoted(m["called"])
            told = self.told_of.get(key, {})
            if x is None or x["hidden"] and not m["hidden"]:
                if not told.get("hidden"):   # (that it's hidden says so)
                    self.add(f"{name} won't be listed in your medications any more")
                continue
            if m["hidden"] != x["hidden"]:
                self.add(f"{name}, which you hid, will be listed in your medications again")
            also = x.get("also") or []
            be = "will be" if x["now"] else "won't be"
            for field, words in (("now", f"{name} {be} among the medications you take now"),
                                 ("name", f"{name} will be called {quoted(x['called'])}"),
                                 ("dose", f"{name} will say to take it so: {'; also listed: '.join(map(quoted, [x['dose'], *also]))}" if x["dose"] else f"{name} won't say how it's taken any more")):
                # said by the person's own change (_MED) where that's what it comes to, but for whether it's taken now, which the
                # file's records decide with it
                other = field == "dose" and also != (m.get("also") or [])
                if (m[field] != x[field] or other) and (field == "now" or told.get(field) != x[field] or other and also) and not m["hidden"]:
                    self.add(words)

    def told(self):
        return [line(x, NOTE) for x in [words + (f", and {n - 1:,} more like it" if n > 1 else "") for words, n in self.said.values()] + self.adds]


_UNITS = {w for ws in phone_meds.UNITS.items() for w in (ws[0], *ws[1])}   # the app's own words for an amount; any other is the file's


def _amount(a):
    """An amount as the app keeps it, a unit of the file's own words in quotes."""
    unit = (a or {}).get("unit") or ""
    return {**(a or {}), "unit": unit if unit.lower() in _UNITS else quoted(unit, 40)}


def _scheduled(x):
    said = phone_meds._line_said({**x, "amounts": [_amount(a) for a in x["amounts"]], "dose": x.get("dose") and _amount(x["dose"])}).replace("\u00a0", " ")
    return said[:1].lower() + said[1:]


def _took(d):
    return phone_meds._amount(_amount(d)) or "no amount"


def _doses(ds, today):
    """The doses logged of one medication, oldest first, each at its time on the phone's clock (phone_zones.read)."""
    at = lambda d: (phone_meds._hm_said(d["t"][11:16]) + d.get("there", "")).replace("\u00a0", " ")   # noqa: E731
    how, skipped = list(dict.fromkeys(map(_took, ds))), sum(d.get("status") == "skipped" for d in ds)
    first, last, now = _date(ds[0]["t"][:10]), _date(ds[-1]["t"][:10]), [d for d in ds if d["t"][:10] == today]
    out = _n(len(ds), "logged dose", "logged doses") + ("" if how == ["no amount"] else f" ({_and(how)})") + (f", {skipped:,} of them skipped" if skipped else "")
    out += f", {first} at {at(ds[0])}" if len(ds) == 1 else f", {first}" if first == last else f", {first} to {last}"
    if now and len(ds) > 1:
        out += f", {len(now):,} of them today"
    return out + (f" at {_first([at(d) for d in now], 5)}" if now and len(ds) > 1 else "")


# ---------------------------------------------------------------- corrections, by the engine's own hand

def _brought(data, dups, source=None):
    """The events a file adds, as they'll be among the records: of an import of its own, from source (edits.source_of's parts)."""
    return {"events": [{**e, "imp": "new"} for e in data.get("events") or [] if isinstance(e, dict) and str(e.get("id")) not in dups["events"]],
            "details": data.get("details"), "imports": {"new": source or {"origin": "upload", "format": "sanguity"}}}


def _corrected(db, pid, rows, data):
    """({id: its kind before} of data's events, data with the corrections rows (edits._rows') applied to them: edits.apply). Copies."""
    events = [dict(e) for e in data.get("events") or []]
    details = {i: dict(d) if isinstance(d, dict) else d for i, d in (data.get("details") or {}).items()}
    encounters.tidy(events, details)
    return {e["id"]: e.get("k") for e in events}, edits.apply(db, pid, {"events": events, "details": details, "imports": data.get("imports")}, rows)


def _hits(data):
    """{a correction's id: the ids of the events it changes}, of _corrected's."""
    return {x["id"]: x["ids"] for x in data.get("edits") or []}


def _as_chosen(db, pid, name, data, dups):
    """[[kind, where it goes (None: hidden, JOINED: into one with another), n]]: the file's new events that corrections and
    rules the profile has already hide, join or move once they're saved. name: the importer's."""
    rows = edits._rows(db, pid)
    if not (rows and data.get("events")):
        return []
    new = _brought(data, dups, {"origin": "upload", "format": name})
    if any(r["action"] == "merge" for r in rows):   # with a record here, it may be
        new = _beside(records.assemble(db, pid, raw=True) or {}, new)
    mine = {e["id"] for e in new["events"] if e["imp"] == "new"}
    was, out = _corrected(db, pid, rows, new)
    left = [e for e in out["events"] if e["id"] in mine]
    into = {x["other_id"]: x["ids"][0] for x in out["edits"] if x["action"] == "merge" and x["found"]}
    n = collections.Counter((was[i], JOINED if i in into else None) for i in mine - {e["id"] for e in left})
    takers = set()   # the new ones that take in one here: said once too, as the records are fewer all the same
    for i in into.keys() - mine:
        while i in into:
            i = into[i]
        takers.add(i)
    for e in left:
        n[was[e["id"]], JOINED] += e["id"] in takers
        if _GROUP.get(e.get("k")) != _GROUP.get(was[e["id"]]):
            n[was[e["id"]], e["k"]] += 1
    return [[*k, v] for k, v in n.items() if v]


JOINED = "joined"   # (no kind is called that)


def _beside(here, new):
    """The records here with a file's (_brought's) among them in the order they'll have, under ids of their own."""
    top = max((e["id"] for e in here.get("events") or []), default=0)
    ids = {e["id"]: top + n for n, e in enumerate(new["events"], 1)}
    details = dict(here.get("details") or {})
    for was, i in ids.items():
        if (d := (new["details"] or {}).get(str(was))) is not None:
            details[str(i)] = {**d, "ids": [ids[x] for x in d["ids"] if isinstance(x, int) and x in ids]} if isinstance(d, dict) and isinstance(d.get("ids"), list) else d
    return {"events": sorted([*(here.get("events") or []), *({**e, "id": ids[e["id"]]} for e in new["events"])], key=lambda e: str(e.get("t") or "")),
            "details": details, "imports": {**(here.get("imports") or {}), **new["imports"]}}


def _said_as_chosen(chosen, counts):
    """[(open, words)] of _as_chosen's, of the kinds the review counts."""
    n = collections.Counter()
    for k, to, v in chosen:
        n[to if to in (None, JOINED) else KIND.get(to, "another kind")] += v if k in counts else 0
    return [(True, f"{v:,} of these " + ("will be hidden" if to is None else f"will be joined with {'another record' if v == 1 else 'other records'}" if to == JOINED
                                         else f"{'goes' if v == 1 else 'go'} to {to}") + ", as you chose before.")
            for to, v in n.items() if v]


def brings(phone_):
    """Whether an export's own parts (prepared's) change or add anything, or say why they can't."""
    back, about = phone_["back"] or {}, phone_.get("about") or {}
    return bool(phone_move.adds(about) or phone_["meds"] or phone_["cant"] or back and (back["adds"] or back["fix"]["said"] or back["fix"].get("fresh")))


def _open_row(sealed):
    v = json.loads(crypto.dec(sealed)) if sealed else None
    return v if isinstance(v, dict) else {}


def _changes(lines, rec, data, rows, hits, new):
    """Into lines (_Lines): each row an export wrote that changes a record. hits, new: _hits' of the records here and of the
    file's, with every correction there would be."""
    def put(kind, words, *found, med=None):   # kind: FRESH's; med: what tells it from others, for one of a medication here
        said = f"{words}: {' and '.join(x for x, _ in found)}"
        if not any(here for _, here in found):
            lines.fresh[kind] += 1
        elif med:
            lines.meds.add(said, med)
        else:
            lines.add(True, said)

    def of(words, *twos):   # put's med, for a correction of the records these (_Records.find's) find here
        return next(((words, str(e.get("title"))) for two in twos for e in two[0] if e.get("k") in medications.MED_KINDS), None)

    made = [(r, crypto.dec(r["target_key"]), _open_row(r["value"])) for r in rows["edits"]]
    batches = [collections.Counter(), collections.Counter()]   # of the records a rule's export moves one by one: here, the file's
    for r, _, v in made:
        if r["action"] == "kind" and v.get("batch"):
            for n, by in zip(batches, (hits, new)):
                n[v["batch"]] += len(by.get(r["id"], ()))
    for r, key, v in made:
        action, held = r["action"], edits._held(v)
        if action == edits.RULE:
            here, more = (len(by.get(r["id"], ())) + n[v.get("batch")] for n, by in zip(batches, (hits, new)))
            lines.add(here > 0, f"Moves to {KIND[v['k']]}, now and in later files: every {quoted(v.get('title'))} from one source "
                                f"({_n(here, 'record', 'records')} already here, {more:,} new)")
            lines.each(True, hits.get(r["id"], ()), lambda i, to=KIND[v["k"]]: f"Moves to {to}: {rec.event(i)}")
        elif action == "result_day":
            words, here, to = rec.result(key, edits.result_shift(v))
            put("fixes", f"Moves to {to or rec.moved((v.get('was') or {}).get('t'), edits.result_shift(v))}", (words, here))
        elif action == "merge":
            other = crypto.dec(r["other_key"])
            two = rec.find(key, held), rec.find(other, edits._held(v, "other_holds"))
            kinds = [next((e.get("k") for e in here + new), None) for here, new in two]
            words = "Joins into one" if None in kinds or edits.mergeable(*kinds) else "Asks to join two that can't be one, so they stay as they are"
            put("fixes", words, rec.record(key, held, v.get("was")), rec.record(other, edits._held(v, "other_holds"), v.get("other")), med=of(words, *two))
        else:
            verb = {"hide": "Hides", "rename": f"Renames to {quoted(v.get('title'))}", "date": f"Changes the date to {_date(_day(v.get('t'), rec.zone))}",
                    "not_stay": "Says it wasn't a hospital stay" + (f" and renames it to {quoted(v['title'])}" if v.get("title") else ""),
                    "kind": f"Moves to {KIND.get(v.get('k'), 'another kind')}"}[action]
            put("hidden" if action == "hide" else "fixes", verb, rec.record(key, held, v.get("was")), med=of(verb, rec.find(key, held)))
    for r in rows["same_results"]:
        put("looked", "Shows as one result" if r["same"] else "Keeps as two results", rec.result(crypto.dec(r["a_key"])), rec.result(crypto.dec(r["b_key"])))
    for r in rows["look_marks"]:
        v = _open_row(r["value"])
        if r["kind"] == "not_same_visit":
            put("looked", "Keeps as two visits", rec.record(v["key"]), rec.record(v.get("other") or ""))
        else:
            put("looked", "Says the date is right", rec.result(v["key"]) if v["of"] == "result" else rec.record(v["key"], was=v))
    for r in rows["cost_marks"]:
        v = _open_row(r["value"])
        acts = [w for k, w in (("hsa", "whether it was paid from an HSA or FSA"), ("claim", "which claim it paid"), ("same", "which payment it's the same as")) if k in v]
        put("marks", f"Marks {_and(acts)}", rec.paid(crypto.dec(r["target_key"])))
    for r in rows["labmaps"]:
        x = labmap._row(r)
        lines.add(False, (f"Files {quoted(x['name'])} under {quoted(x['target'])}" if x["target"] else f"Keeps {quoted(x['name'])} as a test of its own")
                  + " (for later imports)")
    for r in rows["unit_choices"]:
        v = _open_row(r["value"])
        its = rec.called(v["test"], v.get("loinc"))
        here = any((k, common.unit_key(v["unit"])) in rec.tests for k in its)
        unit, to = (bare(units.said(line(v.get(k), 40))) for k in ("unit", "to_unit"))
        if here or its & rec.named:   # (one that's here in another unit: what a later file has in this one goes by it)
            lines.add(here, (f"Keeps {quoted(v['test'])} in {unit} as its own chart" if v["choice"] == "apart" else f"Takes {unit} as {to} for {quoted(v['test'])}") + (" (already here)" if here else " (for later imports)"))
        else:
            lines.fresh["units"] += 1
    for r in rows["csv_maps"]:
        v = _open_row(r["mapping"])
        lines.add(False, f"Remembers what the columns are of spreadsheets with {_first([quoted(v['headers'][int(i)], 30) for i in v['columns']])} (for later imports)")
    for r in rows["med_entries"]:
        if not (v := _open_row(r["body"])).get("own"):
            what = [f"{w} {quoted(v[k], 40) if v[k] else 'left empty'}" for k, w in _MED.items() if k in v] + (["when it was started again"] if v.get("again") else [])
            put("meds", "Hides the medication" if v.get("hidden") else f"Changes a medication ({_first(what, len(_MED))})", rec.medication(v["key"]), med=(v["key"], "changes"))
            lines.meds.told_of[v["key"]] = {k: v[k] for k in ("hidden", "name", "dose") if v.get(k)}
    for r in rows["med_supply"]:
        v = _open_row(r["body"])
        put("supply", f"Changes the supply settings of a medication ({_supply(v)})", rec.medication(v["med"]), med=(v["med"], "supply"))
    for r in rows["family_entries"]:
        if not (v := _open_row(r["body"])).get("own"):
            put("hidden", "Hides from the family history", rec.relative(v["key"]))
    tags = {}
    for _, x in export.check_parts(data)["docCatalog"] if rows["doc_catalog"] else ():
        if x["body"] or x["tags"] or x.get("ruled"):   # (doccat.restore: the first that says something)
            tags.setdefault(x["key"], x["tags"])
    for r in rows["doc_catalog"]:
        key, v = crypto.dec(r["key"]), _open_row(r["body"])
        what = [*([f"Kind {quoted(documents.KINDS[v['kind']])}"] if v.get("kind") else []), *([quoted(keydocs.KINDS[v["keyKind"]])] if v.get("keyKind") else []),
                *(f"{w} {quoted(v[k], 40)}" for k, w in (("from", "From"), ("note", "a note"), ("kept", "kept at")) if v.get(k)),
                *([f"tagged {_first([quoted(t, 30) for t in tags[key]])}"] if tags.get(key) else []), *(["filed"] if v.get("filed") else [])]
        put("documents", f"Changes a document's details ({_first(what)})" if what else "Changes what's suggested for a document", rec.record(key))
    for r in rows["doc_links"]:
        v = _open_row(r["body"])
        to = rec.record(v["rec"]["key"]) if v["rec"]["type"] == "event" else ("something you added yourself", False)
        put("links", "Links a document" if r["state"] == "linked" else "Keeps a document apart from a record", rec.record(v["doc"]), to)


_MED = {"name": "its name", "strength": "its strength", "dose": "how it's taken", "route": "its route", "start": "its start", "stop": "its stop",
        "status": "its status", "prescriber": "its prescriber", "note": "its note", "reason": "why it was stopped"}


def _supply(v):
    """A medication's supply settings (med_supply's body)."""
    amount = lambda a: phone_meds._amount(_amount(a))   # noqa: E731
    counts = v.get("counts") or []
    return _and([*([f"usually {_n(v['usual_days'], 'day', 'days')}"] if v.get("usual_days") else []), *([f"usually {amount(v['usual_qty'])}"] if v.get("usual_qty") else []),
                 *([f"{amount(counts[-1])} left on {_date(counts[-1]['day'])}"] if counts else []), *([f"{_n(len(counts) - 1, 'earlier count', 'earlier counts')}"] if len(counts) > 1 else []),
                 *([f"said {_n(v['lead'], 'day', 'days')} before it ends"] if v.get("lead") else []), "a reminder on" if v.get("remind") else "no reminder",
                 *(["not counted"] if v.get("off") else [])])


def _first(items, most=3):
    """The first of them in words, and how many more."""
    return _and(items if len(items) <= most else [*items[:most], f"{len(items) - most:,} more"])


def _refiled(lines, db, pid, data, dups, here, named):
    """_changes, for the lab tests an export shows under another name: here, {series id: name} of those here, and the
    file's own, which are found once they're saved (jobs._save). named: the names of the tests here (_Records.named)."""
    for i, _, _, b in labmap._series(db, pid) if here else ():
        if i in here:
            lines.add(True, f"Shows {quoted(b['name'])} under {quoted(here[i])} (already here)")
    want = {(key, name, unit): to for key, name, unit, to in labmap.check_export(data)[1]}
    for i, s in enumerate(data.get("labs") or []) if want else ():
        if isinstance(s, dict) and i not in dups.get("series", ()) \
                and (to := want.get((s.get("key") if isinstance(s.get("key"), str) else None, s.get("name"), str(s.get("unit") or "")))):
            if _Records.called(to, common.loinc_of(to)) & named:
                lines.add(True, f"Shows {quoted(s.get('name'))} (new) under {quoted(to)} (already here)")
            else:
                lines.fresh["names"] += 1


# ---------------------------------------------------------------- what's asked

def _ask(i, said, options, must, sure=None, why=None, many=False, theirs=(), because=None, **own):
    """One question: options [(value, words)]; sure: what's picked before anyone answers; because: where that's from, said in
    place of why until the person has picked; theirs: the values of the options that are the file's or the records' names, not
    the app's words. own: what an answer to it does."""
    a = {"id": i, "said": line(said, NOTE), "why": line(because or why, NOTE) if because or why else None, "must": must, "many": many,
         "options": [{"value": v, "said": line(w), "own": v not in theirs} for v, w in options], "picked": sure}
    return {"ask": a, "sure": sure, "why": line(why, NOTE) if why else None, "mark": _mark(a), **own}


def _values(of, meanings):
    """The value of each option of a question about of (a list): what it means (as JSON has it), hashed with the app's key, as it
    can be a name of the person's. Never its place: a plan made anew, with another test saved meanwhile, can have another
    there, and an answer to the review as it was then lands on what it said or on nothing."""
    key, seen, out = crypto.keyed_name("a review's options"), collections.Counter(), []
    for m in meanings:
        text = json.dumps([key, of, m])
        out.append(hashlib.sha256(json.dumps([text, seen[text]]).encode()).hexdigest()[:16])
        seen[text] += 1   # (the same twice does the same)
    return out


def _mark(a):
    """What a question says, hashed: an answer is to this, and to nothing it may say later."""
    return hashlib.sha256(json.dumps([a[k] for k in ("id", "said", "why", "many", "options")]).encode()).hexdigest()[:16]


def _asks(summary, mod, has_tests=True):
    """A waiting job's questions, _ask's, and whether they're how to read the file (then nothing else is known of it yet)."""
    if isinstance(summary.get("columns"), dict):
        return _column_asks(summary["columns"], bool(summary.get("match_again"))), True
    if summary.get("choices") and (not summary.get("choice") or getattr(mod, "ALL_FIRST", False) and not summary.get("by_hand")):
        return _payment_asks(summary, mod), True
    born = phone_move.born_ask((summary.get("phone") or {}).get("about") or {})
    return ([born] if born else []) + _unit_asks(summary.get("units")) + _name_asks(summary.get("labs"), has_tests) + (_payment_asks(summary, mod) if summary.get("choices") else []) \
        + _sign_asks(summary.get("signs")) + _again_ask(summary), False


def _unit_asks(asked):
    out = []
    for e in asked or []:
        test, unit, to = quoted(e["test"]), bare(units.said(line(e["unit"], 40))), bare(units.said(line(e["to_unit"], 40)))
        n, where = _n(e.get("n") or 0, "result", "results"), "This file has it" if e["kind"] == "split" and e.get("same") != "profile" else "Your chart of it is"
        said = f"{test}: {n} in {unit}. {where} in {to} too." if where.startswith("This") else f"{test}: {n} in {unit}. {where} in {to}."
        words, does = [], []
        for c in unitreview.offers(e):
            if c == "other":
                for t in e["targets"]:
                    words.append(f"They're another test: {quoted(t['name'], 70)}" + (f" ({bare(units.said(line(t['unit'], 30)))})" if t.get("unit") else ""))
                    does.append(({"choice": "other", "target": t["name"]}, t.get("unit")))
                continue
            words.append({"together": f"Show them together with {test}", "apart": f"Keep them as their own chart, {quoted(e.get('apart') or test)}",
                                "alias": f"It's the same unit as {to}, written another way"}[c])
            does.append(({"choice": c}, [e["test"], e["to_unit"], e.get("apart")]))   # (whose chart it is can change too)
        values = _values([e["test"], e.get("name"), e["unit"]], does)
        options, send = list(zip(values, words)), {v: d for v, (d, _) in zip(values, does)}
        why = [] if e["exact"] else ["Sanguity can't convert one to the other exactly, and a wrong guess would change the numbers."]
        if e["exact"] and not e["sure"]:
            a, b = e.get("panels") or ("", "")
            why += [f"These are from {quoted(a, 60)}, the others from {quoted(b, 60)}." if a and b else ""] + (["Their source gives the two different codes."] if e.get("codes") else []) \
                + (["Their names differ in capital letters."] if e.get("cased") else []) + ["They may be two tests."]
        sure = next((v for v, d in send.items() if d["choice"] == "together"), None) if e["exact"] and e["sure"] else None
        out.append(_ask("unit:" + e["ref"][2:], said, options, sure is None, sure, " ".join(x for x in why if x), kind="unit", ref=e["ref"], send=send))
    return out


def _name_asks(listed, has_tests=True):
    """The lab names with a test they could be: the one the engine is sure of, or the one chosen before, is picked. has_tests: whether the
    profile has any yet: without, those are the file's own, and none is the person's."""
    out = []
    for e in listed or []:
        names, before = [], e.get("before")
        for x in ([before.get("target")] if before else []) + [(e.get("check") or {}).get("target")] + [s["name"] for s in e.get("suggestions") or []]:
            if x and x not in names:
                names.append(x)
        # (one saved meanwhile goes to the test of its name, or stays as it was said to)
        if not names or e.get("asked") or e.get("kept_apart") or e.get("own_chart") or e.get("same") == e.get("name"):
            continue
        sure, how = next(((s["name"], str(s.get("reason"))) for s in e.get("suggestions") or [] if s.get("sure")), (None, ""))
        picked = (before["target"] if before["target"] else "own") if before else sure
        send = dict(zip(_values([e["name"], e.get("unit")], names), names))
        picked = "own" if picked == "own" and before else next(v for v, n in send.items() if n == picked) if picked else None
        out.append(_ask("name:" + e["ref"][2:], f"{quoted(e['name'])}: which of your tests is it?" if has_tests else f"Which test is {quoted(e['name'])}?",
                        [(v, quoted(n, LINE - 2)) for v, n in send.items()] + [("own", "Keep it as a test of its own")], False, picked,
                        None if before or sure else "The names are alike. With no answer it's kept as a test of its own.",
                        because="As you chose before." if before else f"Sanguity's pick, as the {'codes' if how.startswith('same LOINC code') else 'names'} match." if sure else None,
                        theirs=set(send), kind="name", ref=e["ref"], name=e["name"], send={**send, "own": None}, before=before is not None))
    return out


# what a payments file is chosen by (_payments.KINDS), asked: its lists, its switches
_WHICH = {"categories": "Which categories are for care?", "groups": "Which category groups are for care?", "tags": "Which tags are for care?",
          "budgets": "Which budgets are for care?", "whole": "Which accounts are only for care?"}
_WHETHER = {"all": "Is every payment in this file for care?", "deposits": "Count money that came in under these as refunds?",
            "codes": "Keep the payments to merchants whose code says health care?"}


_DATES = re.compile(r"Dates such as [\d/.' -]+ mean")   # (payments_qif's own words for one date of the file, read both ways)
_READS = re.compile(r"^(\d{1,2}) ([A-Z][a-z]+) (\d{4}), (month|day) first$")   # (and for each way: "1 April 2026, month first")
_READ = re.compile(r"[A-Z][a-z]{2} \d{1,2}, \d{4}, (?:month|day) first")   # (as it's said here, like every date: "Apr 1, 2026, month first")


def _payment_asks(summary, mod):
    """What a payments file is chosen from (_payments.choices), each to be answered but where the person has chosen: for this
    file ("by_hand"), or for the one before it."""
    c, had, by_hand = summary["choices"], (summary.get("choice") or {}).get("applied") or {}, bool(summary.get("by_hand"))
    out = []

    def put(i, key, said, options, send, picked, **more):
        known = by_hand or key != "all" and key in had
        out.append(_ask(i, said, options, not known, picked if known else None, kind="pay", key=key, send=send, **more))

    for i, f in enumerate(c.get("flags") or []):
        put(f"flag:{i}", f["key"], _WHETHER.get(f["key"]) or quoted(f["label"], 100) + "?", [("yes", "Yes"), ("no", "No")], {"yes": True, "no": False},
            "yes" if had.get(f["key"]) else "no")
    for i, x in enumerate(c.get("lists") or []):
        names, mine = [it["name"] for it in x["items"]], had.get(x["key"]) or []
        send = dict(zip(_values([x["key"]], names), names))
        if x["key"] == "dates":   # (a QIF file's: month or day first, which nothing in it tells)
            words = [_READS.sub(lambda m: f"{m[2][:3]} {m[1]}, {m[3]}, {m[4]} first", it.get("label") or it["name"]) for it in x["items"]]
            put(f"pay:{i}", "dates", (line(x["label"], 100) if _DATES.fullmatch(x["label"]) else quoted(x["label"], 100)) + ":",
                [(v, w if _READ.fullmatch(w) else quoted(w)) for v, w in zip(send, words)], send,
                next((n for n, name in send.items() if name in mine), None), theirs={v for v, w in zip(send, words) if not _READ.fullmatch(w)}, why="The file doesn't say, and a wrong guess would change the days.")
            continue
        put(f"pay:{i}", x["key"], _WHICH.get(x["key"]) or quoted(x["label"], 100) + ": which are for care?",
            [(v, f"{quoted(it.get('label') or it['name'])} ({it['n']:,})") for v, it in zip(send, x["items"])], send,
            [n for n, name in send.items() if name in mine], many=True, theirs=set(send),
            why="Only payments you choose are kept." + (f" {x['more']:,} more aren't listed." if x.get("more") else ""))
    if c.get("words"):
        mine, found = had.get("words") or [], {w["word"]: w["n"] for w in c["words"].get("suggested") or []}
        words = [*found, *(w for w in mine if w not in found)]
        send = dict(zip(_values(["words"], words), words))
        if send:
            put("words:0", "words", "Keep payees with which of these words?", [(n, quoted(w, 60) + (f" ({found[w]:,})" if w in found else "")) for n, w in send.items()],
                send, [n for n, w in send.items() if w in mine], many=True, theirs=set(send))
    return out


def _sign_asks(signs):
    out = []
    for i, (rel, s) in enumerate(sorted((signs or {}).items())):
        if isinstance(s, dict) and s.get("out") in ("negative", "positive"):
            out.append(_ask(f"sign:{i}", f"{quoted(_payments.masked_filename(rel))}: which amounts are money you paid?",
                            [("negative", "Those with a minus sign"), ("positive", "Those without one")], False, s["out"],
                            "As you chose." if s.get("chosen") else "Read as most of the file has it.", kind="sign", rel=rel, send={"negative": "negative", "positive": "positive"}))
    return out


_COLUMN = {"date": "the day of each result", "test": "the name of each test", "value": "the result itself", "unit": "the unit",
           **{k: v for k, v in csv_labs.PARTS.items() if k not in ("date", "test", "value", "unit")}}


def _again_ask(summary):
    """Whether to pick a spreadsheet's columns again, where they were picked by a person: for an earlier one, or for this."""
    had = summary.get("csv_map_used") or summary.get("csv_columns")
    if not had:
        return []
    return [_ask("columns", "Pick the columns of this spreadsheet again?", [("no", "No, they're right"), ("yes", "Yes, pick them again")], False, "no",
                 "They were taken as you picked them for an earlier one." if summary.get("csv_map_used") else "They were taken as you picked them.", kind="columns",
                 send={"no": False, "yes": True})]


def _columns_kept(summary):
    """Which columns were taken as picked for an earlier spreadsheet, so a wrong one is seen."""
    return [(True, (f"{quoted(rel, 60)}: " if len(summary["csv_map_used"]) > 1 else "") + f"As you picked before, Sanguity takes {_and(_takes(m['headers'], m['columns']))}.")
            for rel, m in sorted((summary.get("csv_map_used") or {}).items()) if isinstance(m, dict) and m.get("columns")]


def _takes(headers, columns):
    return [f"{csv_labs.PARTS[f]} from {quoted(headers[int(i)], 40)}" for i, f in sorted(columns.items(), key=lambda x: int(x[0]))]


def _column_asks(columns, again):
    """Which column is which, of what the engine isn't sure: what it can't read without and the unit have to be said. again: of
    those picked before too, each with the column it was."""
    out = []
    for n, (rel, x) in enumerate(sorted(columns.items())):
        was = {g["field"]: i for i, g in x["guess"].items()} if again else {}
        sure = {g["field"] for g in x["guess"].values() if not g.get("guessed")} - set(was)
        maybe = set(was) or {g["field"] for g in x["guess"].values() if g.get("guessed")}
        taken = {int(i) for i, g in x["guess"].items() if not (again or g.get("guessed"))}
        some = [[bare(row[i], 24) for row in x["sample"][:2] if i < len(row) and row[i]] for i in range(len(x["headers"]))]
        free = [(str(i), (quoted(h, 60) if line(h) else f"Column {i + 1}") + (f" ({', '.join(some[i])})" if some[i] else "")) for i, h in enumerate(x["headers"]) if i not in taken]
        file = f"{quoted(rel, 60)}: " if len(columns) > 1 else ""
        for f in _COLUMN:
            need = f in csv_labs.REQUIRED or f == "unit"
            if f in sure or not (need or f in maybe):
                continue
            offered = free + ([] if f in csv_labs.REQUIRED else [("none", "None of them")])   # (by the column's number in the file)
            had = was.get(f, "none") if was else None
            had = had if had in dict(offered) else None
            q = f"which column has {_COLUMN[f]}?"
            out.append(_ask(f"column:{n}:{f}", file + q if file else q[0].upper() + q[1:], offered, need and had is None, had,
                            "A number says little without its unit." if f == "unit" else None, because="As you picked before." if had else None, theirs={v for v, _ in free}, kind="column", rel=rel, field=f,
                            send={**{v: int(v) for v, _ in free}, "none": None}))
    return out


def _kept(asks, answers):
    """The questions with the answers kept for them, those to a question that says something else now left out."""
    for q in asks:
        had = (answers or {}).get(q["ask"]["id"])
        if isinstance(had, list) and len(had) == 2 and had[0] == q["mark"] and _fits(q, had[1]):
            q["ask"]["picked"], q["ask"]["why"], q["answered"] = had[1], q["why"], True
    if any(q["kind"] == "columns" and q["ask"]["picked"] == "yes" for q in asks):   # read again first: what else is asked may go
        for q in asks:
            q["ask"]["must"] = False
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


def _applied(asks):
    """The questions whose pick counts: one shown (_shown_asks) or answered, never one the engine picked unseen."""
    return [q for q in asks if q["ask"]["picked"] is not None and (q.get("shown") or q.get("answered"))]


def _names_as_saved(asks, units_):
    """{place in the file's labs: the name its results are saved under}, by what's picked now."""
    out, by = {}, {e["ref"]: e for e in units_ or []}
    took = {q["ref"] for q in _applied(asks) if q["kind"] == "name"}
    for q in asks:
        if q["kind"] == "name" and (q["ref"] in took or q["before"]):
            out[int(q["ref"][2:])] = q["ref"] in took and q["send"][q["ask"]["picked"]] or q["name"]
    for q in _applied(asks):
        if q["kind"] == "unit":
            e, v = by[q["ref"]], q["send"][q["ask"]["picked"]]
            name = v.get("target") or (e["test"] if v["choice"] != "apart" else e.get("apart") or e.get("name"))
            out.update({i: name for i in e.get("of") or [int(q["ref"][2:])]})
    return out


def _twice(asks):
    """Whether one column was picked for two things."""
    seen = [(q["rel"], q["send"][q["ask"]["picked"]]) for q in asks if q["kind"] == "column" and q["ask"]["picked"] not in (None, "none")]
    return len(set(seen)) < len(seen)


# ---------------------------------------------------------------- the review

def _read(db, pid, jid, uid):
    r = db.execute("SELECT * FROM jobs WHERE id=? AND profile_id=?", (jid, pid)).fetchone()
    if r is None:
        raise jobs.Refused("No such import.", 404)
    r = jobs.as_held(r)
    summary = json.loads(crypto.dec(r["summary"])) if r["summary"] else {}
    return r, summary, jobs.describe(r, uid=uid, aside=jobs.aside_of(db, pid, r))


def review(db, pid, jid, uid):
    """The answer above, of the job as the records are now (jobs.freshen). Raises jobs.Refused (404) for no such job."""
    jobs.freshen(db, pid, jid)
    return _marked(jid, _worded(db, pid, *_read(db, pid, jid, uid))[0])


def waiting(db, pid, jid, uid):
    """review(), of a job agreed to and not saved yet, as if it still waited (jobs._save_agreed)."""
    r, summary, _ = _read(db, pid, jid, uid)
    r = {**dict(r), "state": "preview", "stage": None}
    return _marked(jid, _worded(db, pid, r, summary, jobs.describe(r, uid=uid, aside=jobs.aside_of(db, pid, r)))[0])


def _marked(jid, out):
    """The answer with its "mark"."""
    return {**out, "mark": hashlib.sha256(json.dumps([jid, out], sort_keys=True).encode()).hexdigest()[:32]}


class Look(jobs.Refused):
    """An add that was refused, with the review as it is now."""
    def __init__(self, said, review_):
        super().__init__(said, 409)
        self.review = review_


def _worded(db, pid, r, summary, job):
    """(the answer, its questions, whether adding has the file read again)."""
    mod = jobs.registry.get(r["importer"]) if r["importer"] else None
    out = {"state": "reading", "title": TITLES.get(r["importer"], "Your files"), "from": None, "to": None, "headline": None, "already": None,
           "groups": [], "later": None, "left": None, "notes": [], "asks": [], "button": None, "can_add": False, "said": None, "stays": None, "import": None, "keep": None}
    names, phone_ = _file_names(db, pid, r["upload_id"]), summary.get("phone") or {}
    message = plain(line(job["message"], 2000), names) if job["message"] else None
    if r["state"] == "failed":
        return {**out, "state": "failed", "said": line(message or "These files couldn't be read. Nothing was saved.", 1000)}, [], False
    if r["state"] == "discarded":
        told = job["message"] or ""   # (one that held nothing to add says what was lost, but for what its message names; one turned down says nothing more)
        left = [w for w in lost(job["warnings"], names) if w not in told] if told.startswith(jobs.NOTHING) else []
        return {**out, "state": "nothing", "said": line(message or "This wasn't added. Nothing was saved.", 1000),
                "notes": _capped(_said_after(job), _said_by_import({"warnings": left}, names))}, [], False
    if r["state"] in ("queued", "running") and r["stage"] != "saving":
        return out, [], False
    if summary.get("keep") or summary.get("kept"):
        return {**out, **_document(db, pid, r, summary, names)}, [], False
    s, state = split(job, phone_), {"preview": "review", "done": "saved"}.get(r["state"], "saving")
    counts, back = _phone_counts(job, phone_), phone_.get("back") or {}
    shown, out["state"] = s["records"] - s["later"], state
    if state == "saved":
        n = shown or s["later"]
        left, stays = phone_undo.left(db, pid, r["import_id"])
        out["headline"] = _n(n, "record", "records") + " added" if n else "This import changed your records" if stays == phone_undo.CANT_SAID else "Your records are updated"
        return {**out, "import": r["import_id"], "stays": stays, **({"stays_notes": left} if left else {}), "later": _later(counts, job.get("restored") or {}, saved=True),
                "notes": _capped(_said_after(job, summary.get("about") or []), _said_by_import(job, names, summary), _unread(job, summary, names))}, [], False
    has_tests = db.execute("SELECT 1 FROM series WHERE profile_id=? LIMIT 1", (pid,)).fetchone() is not None
    asks, first = _asks(summary, mod, has_tests) if state == "review" else ([], False)
    asks = _kept(asks, summary.get("answers"))
    if asks and asks[0]["kind"] == "born" and asks[0]["ask"]["picked"] in (None, "other"):   # whose it is comes before all else of it
        del asks[1:]
    todo, again = _open(asks), first or any(_changed(asks, k) for k in ("pay", "sign", "columns"))
    out["asks"], unseen = _shown_asks(asks)
    whose = _whose(phone_, any(q["kind"] == "born" for q in asks))
    if first:
        n = len([q for q in asks if q["ask"]["must"]])
        twice = _twice(asks)
        kind = "columns" if summary.get("columns") else "payments"
        none = kind == "payments" and not asks   # (a statement of money that came in, say: read again with no choice, it's refused)
        out.update(headline="Pick the columns again" if summary.get("match_again") else NONE_TO_CHOOSE[0] if none else f"Check the {kind} first" if not n
                   else "One question first" if n == 1 else f"{n:,} questions first",
                   can_add=not (todo or twice or none), said=TWICE if twice else NONE_TO_CHOOSE[1] if none else None,
                   button=None if none else "Read the spreadsheet" if kind == "columns" else "Read the payments",
                   notes=_capped(whose + unseen + ([] if summary.get("match_again") else _columns_taken(summary)), _said_by_import(job, names, summary), _unread(job, summary, names)))
        return out, asks, True
    if again:   # (what's to be read by other answers isn't known yet)
        out.update(headline="Read again with your changes", button="Pick the columns" if _changed(asks, "columns") else "Read the payments", can_add=not todo,
                   notes=_capped(whose + unseen, _said_by_import(job, names, summary), _unread(job, summary, names)))
        return out, asks, True
    fix, adds, meds = back.get("fix") or {}, back.get("adds") or {}, phone_.get("meds") or []
    changes, about = bool(fix.get("said") or fix.get("fresh") or meds), phone_.get("about") or {}
    born = next((q["ask"]["picked"] for q in asks if q["kind"] == "born"), None)
    more, about = phone_move.adds(about), phone_move.answered(about, born)
    if born in ("keep", "export"):   # (the same person, they said)
        whose = [(False, x) for _, x in whose]
    out.update({"from": phone_.get("from"), "to": phone_.get("to")}, later=_later(counts, adds),
               groups=([phone_move.group(db, pid, about)] if about.get("rows") else []) + _groups(db, pid, counts, phone_, _names_as_saved(asks, summary.get("units"))),
               already=f"{s['skipped']:,} {'is' if s['skipped'] == 1 else 'are'} here already and won't be added again" if s["skipped"] else None)
    fresh = max(0, shown - s["same"] - s["copies"]) if shown else s["later"]   # (of what the button counts)
    updated = s["updates"] + s["changed"]
    out["headline"] = (_n(fresh, "new record", "new records") if fresh else f"{_n(s['same'], 'result', 'results')} that may be here already" if s["same"]
                       else f"{_n(updated, 'record', 'records')} to update" if updated else f"{_n(s['copies'], 'result', 'results')} here already, with more said of {'it' if s['copies'] == 1 else 'them'}" if s["copies"]
                       else "Changes to your records" if changes else "More from your export" if adds or about.get("rows") or about.get("doses") or more and born != "keep" else "Nothing new")
    adds = shown or s["later"]
    button = (f"Add {_n(adds, 'record', 'records')}" if adds else f"Update {_n(updated, 'record', 'records')}" if updated
              else "Make these changes" if changes else "Add these")
    notes = [(True, x) for x in fix.get("said") or []]
    if fix.get("more"):
        here = fix["more_here"]
        notes.append((True, f"And {_n(fix['more'], 'more change', 'more changes')}, {f'{here:,}' if here else 'none'} to records already here"))
    if fresh_ := fix.get("fresh"):
        n = sum(fresh_.values())
        notes.append((False, f"This export also brings {_n(n, 'earlier change', 'earlier changes')} to what isn't here yet: {_and([_n(fresh_[k], *w) for k, w in FRESH.items() if fresh_.get(k)])}."))
    of_move = phone_move.notes(about) if about else []
    out["notes"] = _capped(whose + [(True, x) for x in meds] + _columns_kept(summary) + unseen + _said_as_chosen(phone_.get("chosen") or [], counts) + notes + _said_by_counts(job, s) + _said_of_export(back) + of_move + _said_of_today(phone_, about, settings_today(db, pid)), _said_by_import(job, names, summary), _unread(job, summary, names))
    read = [_said_of(w, names) for w in job.get("warnings") or [] if isinstance(w, str) and w]
    out["left"] = _left(read, summary.get("keepable") or [], back, phone_move.lost(about) if about else 0) if state == "review" else None
    whole = not (out["left"] or of_move) and all(kind == "repeat" for kind, *_ in read)   # (nothing at all is said that may be of something not added)
    if phone_.get("cant"):
        return {**out, "said": line(plain(phone_["cant"]), 1000)}, asks, False
    if state == "review" and not job["new"]:
        if summary.get("choices"):
            return {**out, "headline": "Nothing new", "said": "None of the payments you chose are new."}, asks, False
        return {**out, "state": "nothing", "headline": "Nothing new", "said": (ALL_HERE if whole else ALL_BUT_LEFT) if s["here"] or back.get("here") else EMPTY, "groups": [], "asks": []}, [], False
    if born == "keep" and more and out["headline"] == "Nothing new" and not (out["groups"] or out["later"]):   # (all it had was another birth date, or what goes with that)
        return {**out, "said": phone_move.NOTHING}, asks, False
    checked = not (getattr(mod, "READS_SCAN", False) and jobs._undecided(summary.get("scan")))
    out.update(button=button, can_add=not todo and checked, said=None if checked else plain(jobs.SCAN_UNDECIDED))
    if any(q["kind"] == "born" and q["ask"]["picked"] == "other" for q in asks):
        out.update(can_add=False, said=phone_move.NOT_THEIRS)
    return (out if state == "review" else {**out, "button": None, "can_add": False}), asks, False


def _document(db, pid, r, summary, names):
    """What the answer has of files that hold no records: waiting to be kept as documents, or kept."""
    if kept := summary.get("kept"):
        return {"state": "saved", "title": "Document" if kept == 1 else "Documents", "headline": _n(kept, "document", "documents") + " kept",
                "import": r["import_id"], "stays": phone_undo.left(db, pid, r["import_id"])[1]}
    keep, many = summary["keep"], summary["keep"]["n"] > 1
    return {"state": "review", "title": "Documents" if many else "Document", "headline": f"Keep {'them as documents' if many else 'it as a document'}?",
            "said": phone_keep.CANT_READ[many], "keep": {k: keep[k] for k in ("n", "pictures", "title")},
            "notes": _capped([], first=[(False, plain(summary["why"], names).removesuffix(phone_keep.NOTHING_SAID), False)] if summary.get("why") else [])}


def _file_names(db, pid, upload_id):
    """The names of an import's files, whole and without their folders, as its notes may say them."""
    try:
        names = [e["p"] for e in uploads.ready_entries(db, pid, upload_id)]
    except uploads.UploadError:   # discarded since
        return set()
    return {line(f(n), 2000) for n in names for f in (str, posixpath.basename, _payments.masked_filename)}


def _groups(db, pid, counts, phone_, saved_as):
    """saved_as: _names_as_saved's."""
    zone, today, out = zone_of(db, pid), settings_today(db, pid), []
    for name, ks in SHOWN:
        n = sum(counts.get(k, 0) for k in ks)
        if not n:
            continue
        held = (phone_.get("rows") or {}).get("lab" if name == "Lab results" and not counts.get("results") else name) or []
        rows = [{"what": what, "value": value or None, "day": _day(t, zone), "ahead": False}
                for what, value, t, i in ((line(saved_as.get(i, what)), value, t, i) for what, value, t, i in held)]
        ahead = [{**x, "ahead": True} for x in rows if x["day"] and x["day"] > today]
        rows = sorted((x for x in rows if not (x["day"] and x["day"] > today)), key=lambda x: x["day"] or "", reverse=True)
        rows = rows[:ROWS - bool(ahead)] + ahead[:1] if rows else ahead[:ROWS]   # (one of them, last: never the latest)
        out.append({"name": name, "n": n, "rows": rows, "more": max(0, n - len(rows))})
    return out


def settings_today(db, pid):
    """The person's today (ISO), where zone_of has them."""
    return clock.now(zone_of(db, pid)).date().isoformat()


def _later(counts, brought, saved=False):
    """What has no screen yet, in words, or None: that it's kept all the same, said before it's added, or that it was."""
    n = collections.Counter()
    for k, v in counts.items():
        if k not in _GROUP:
            n[LATER.get(k, ("other record", "other records"))] += v
    said = [_n(v, *words) for words, v in n.most_common()] + [_n(brought[k], *w[:2]) for k, w in BRINGS.items() if not w[2] and brought.get(k)]
    if not said:
        return None
    return "Saved, but not shown in this version: " + _and(said) if saved else f"Also in the file, and kept, but this version can't show it: {', '.join(said)}."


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
        names = list(dict.fromkeys(quoted(x.get("title"), 60) for x in d["changed"].get("items") or [] if x.get("title")))
        out.append((True, f"{_n(s['changed'], 'record', 'records')} already here {'is' if s['changed'] == 1 else 'are'} updated with what this file says now"
                          + (f": {', '.join(names[:3])}" + (" and others" if len(names) > 3 else "") if names else "") + "."))
    return out


def _said_of_export(back):
    """[(open, words)] of what an export adds besides records and changes, and what of it can't be put back."""
    out, adds, left = [], back.get("adds") or {}, back.get("left") or {}
    if said := [_n(adds[k], *w[:2]) for k, w in BRINGS.items() if w[2] and adds.get(k)]:
        out.append((True, f"This export also adds {_and(said)}."))
    for t, what in (("med_doses", "logged doses it also adds"), ("med_reminders", "medication reminders it also adds"), ("journal", "side effects among its journal entries")):
        out += [(True, x) for x in _listed(f"The {what} are for ", (back.get("of") or {}).get(t) or [])]
    if left.get("own"):
        out.append((True, OWN_ALL if left["own"] == "all" else OWN_SOME))
    for k, one, many, why in (("ahead", *BRINGS["doses"][:2], f"{'it is' if left.get('ahead') == 1 else 'they are'} dated later than now"), ("prep", *BRINGS["prep"][:2], "there are too many"), ("ownRoom", *BRINGS["prepOwn"][:2], "there are too many"),
                              ("links", "document link", "document links", "what they link to isn't in it"), ("photos", "photo", "photos", "the export doesn't hold them")):
        if left.get(k):
            out.append((True, f"{_n(left[k], one, many)} of this export can't be kept: {why}."))
    return out


def _said_of_today(phone_, about, today):
    """[(open, words)] of the logged doses of an export that are of today (ISO). Typed and a watch's: one can stand for a dose of the
    schedule, whose reminder then doesn't come. Typed for a time hours ahead: it never does. Those counted on an earlier day are of
    today no more."""
    (n, typed, far), (day, sent) = phone_.get("logged") or (0, 0, 0), about.get("today") or (None, 0)
    if str(phone_.get("until"))[:10] != today:
        typed = far = 0
    k = typed + (sent if day == today else 0)
    one = n + (about.get("doses") or 0) == 1
    out = [(True, f"{'The logged dose this export adds is' if one else f'{k:,} of the logged doses this export adds ' + ('is' if k == 1 else 'are')} from today, "
                  "so a reminder of today may not come.")] if k else []
    if far:
        out.append((True, f"{_n(far, *BRINGS['doses'][:2])} in this export {'is for a time' if far == 1 else 'are for times'} more than two hours ahead. "
                          f"{'Its reminder still comes' if far == 1 else 'Their reminders still come'}, so look at today's doses after adding."))
    return out


def _listed(words, names, end="."):
    """words, every one of names and end, in as many notes as they need."""
    out, some = [], []
    for name in names:
        if some and len(words + _and([*some, name]) + end) > NOTE - 1:
            out.append(f"{words}{_and(some)}{end}")
            some = []
        some.append(name)
    return [*out, f"{words}{_and(some)}{end}"] if some else out


def _said_after(job, about=()):
    """[(open, words)] of what an export did once it's added (jobs._save). about: phone_move.Move's said."""
    out, back = [], job.get("restored") or {}
    if said := [*about] + [_n(back[k], *w[:2]) for k, w in {"corrections": ("change", "changes", True), **BRINGS}.items() if w[2] and back.get(k)]:
        out.append((True, f"Also from this export: {_and(said)}."))
    if job.get("prepOwnNote"):
        out.append((True, plain(job["prepOwnNote"])))
    if back.get("dosesAhead"):
        out.append((True, f"{_n(back['dosesAhead'], *BRINGS['doses'][:2])} of this export {'was' if back['dosesAhead'] == 1 else 'were'} left out: dated later than now."))
    if back.get("prepLeft"):
        out.append((True, f"{_n(back['prepLeft'], *BRINGS['prep'][:2])} of this export weren't kept: there are too many."))
    if job.get("links_dropped"):
        out.append((True, f"{_n(job['links_dropped'], 'document link', 'document links')} of this export {'was' if job['links_dropped'] == 1 else 'were'} "
                          "left out: what they link to isn't in it."))
    return out


_LEFT_OUT = re.compile(r"\b(?:left out|skipped|(?:weren't|wasn't) read|can't be added|dated after today|used for the flag)\b", re.I)   # import-jobs.js SAYS_LEFT_OUT, and a date or a range to look at
# The notes of the importers and jobs that say of no loss, {} for whatever stands there: every other note does. All there are are listed in
# tests/test_phone_review.py, which fails on one that's in none of its lists. A loss is what the files have and the records don't get.
REPEATS = (   # the same thing twice, added once
    "Left out {} that this upload also has as processed or voided.", "Left out {} that another file of this upload has too.",
    "{} claim{} appeared twice (same claim number and date) and {} left out.", "Left out {} claim{} listed twice (same date, provider and amounts).",
    "{} entry repeats another exactly, so it's added once.", "{} entries repeat others exactly, so each is added once.", "{} entr{} repeated another exactly and {} left out.",
    "Left out {} result{} that appeared twice (same test, date and value).", "Left out {} result{} that appeared twice (same test, time and value).",
    "Left out {} payment{} that another file of this upload has too.", "{} is the same file as {} and was read once.")
NEITHER = (   # how something was read, or a thing to look at
    "These files also look like {}; read them as {}.",
    "{} lab result{} dated after today ({}{}). If {} a typo, cancel and correct the file: saved, {} would be shown as dated ahead of today.",
    "{} record{} already here {} marked as cancelled, withdrawn or entered in error in this upload: {}{}. Adding it leaves {} here as {}.",
    "Some amounts are in {}. Costs converts no currency: it keeps each number as written and shows it in dollars.",
    "{} claim{} the insurer marked voided or cancelled {} counted as $0.",
    "{} claim number{} different rows in two files of this upload, and they were added up as lines of one claim. Check the amounts if one file corrects the other.",
    "{} claim number{} other amounts in another file of this upload. Those kept are from the file with the latest claims, or the higher share where the files don't tell. Check them.",
    "{} claim{} replaced by an adjusted claim: {} kept as \"Replaced\", with no amounts, so the Costs tab counts only the adjusted one.",
    "{} of the {} payments chosen are money in by this file's signs, so they're counted as refunds. Some cards write what you paid that way: if these are payments, cancel this file and use the card's CSV download, whose review can turn the signs.",
    "{}: {} row{} with a blank or unknown Transaction Type {} read by the file's signs, {} amounts as money paid out{}{}",
    "{}: {} amounts were read as money paid out, as chosen in the review{}",
    "{}: every {}amount is negative, as a bank or budgeting app writes money paid out, so they were read as payments.",
    "{}: most amounts are negative, as a bank or budgeting app writes money paid out, so they were read as payments and the {} positive as {}.",
    "{}: most amounts are negative, as a bank or budgeting app writes money paid out, so they were read as payments.",
    "{}: {} amount{} negative, read as {}.",
    "Counted {} deposit{} as money paid back, as the file also has money paid to the same payee. Check {}: money put into an account isn't a refund.",
    "{}: dates like 03{}04{}2025 could be read either way and nothing in the file settles it, so they were read as {}. Check the dates if that's wrong.",
    "{}: the file's other numbers don't settle whether the comma in a number like \"1,250\" groups thousands or is a decimal comma, so they weren't read. A value like that is kept as text, not charted.",
    "{} value{} couldn't be read as a number, so {} kept as text, not charted{}", "{}: {} value{} couldn't be read as a number, so {} kept as text, not charted: {}{}.",
    "{} value{} a number, so {} kept as a text result, not charted{}", "{} value{} may go on after the comma, but {} read as {}: check {}",
    "{} range{} couldn't be read, so {}'t used for the flag{}",   # (each is kept as printed)
    "In {} row{} the low and high limits contradict each other, so the printed range was used for the flag{}",
    "Skipped {} row{} repeating the column names: {}.",
    "The export doesn't name the clinic, so its records are labelled \"{}\". Rename the source to the clinic's name.",
    "The export has no carespace_ccd.xml, so only its lab results and documents were read (no visits, medications, problems or vitals).",
    "The C-CDA document was read but held no visits, results, vitals, medications, problems, immunizations or family history.",
    "The Epic MyChart export was read but held no results, messages, letters, documents or visits.",
    "The export holds none of the data the Body and activity tab shows (steps, heart rate, sleep, weight and body composition, workouts, ECGs){}",
    "Left out of the current medicines, as the newest visit's list ({}) doesn't have {}: {}. The records don't say whether {} stopped. If {}'s still taken, add it under Medications.",
    "Listed with other directions on the newest visit's list ({}): {}.",
    "{}: page{}: no results table was read on it.", "{}: page{}: no results table was read on them.")


UNREAD = (   # that a whole file wasn't read, of those that say of a loss
    "Not read in this import: {}", "Not read: {}", "Also not read: {}", "Some files weren't checked, so some may not have been read.{}", "{} inside a zip, so it wasn't opened{}", "{} inside a zip, so they weren't opened{}",
    "{} so it was not read.", "{} so it wasn't read.", "{} so the file was not read.", "{} isn't valid JSON and was skipped.", "{} can't be read: it says it's written in a text encoding Sanguity doesn't know.",
    "{} not well-formed XML ({}", "{} is XML but not an HL7 C-CDA ClinicalDocument.", "{} too large for a health summary.",
    "{} isn't well-formed XML ({}", "{} file can't be read, so {}", "{} files can't be read, so {}", "{} visit record can't be read, so {}", "{} visit records can't be read, so {}",
    "{} ECG file{} in the export couldn't be read, so {} left out.", "The test results file can't be read, so {}", "The Health Records in this export can't be read, so {}")


_KINDS = [(kind, re.sub(_IN_QUOTES, "\0", x)) for kind, those in (("repeat", REPEATS), ("neither", NEITHER)) for x in those]


def _reads_as(template, text):
    """Whether text is template with something, or nothing, at each {}. (No pattern: a file writes some of the text, and this takes no longer for any.)"""
    first, *between = template.split("{}")
    if not between:
        return text == template
    last, at = between.pop(), len(first)
    if not (text.startswith(first) and text.endswith(last) and len(text) >= len(first) + len(last)):
        return False
    end = len(text) - len(last)
    for part in between:
        if (i := text.find(part, at, end)) < 0:
            return False
        at = i + len(part)
    return True


def _said_of(note, names=()):
    """(what an importer's note is of: "repeat", "neither", else "lost"; how many things are lost, None where it has no number; whether it's one to
    look at). What's in quotes and the files' names count for none of it."""
    def of(text):
        text = re.sub(_IN_QUOTES, "\0", text)
        kind = next((k for k, x in _KINDS if _reads_as(x, text)), "lost")
        return kind, common.cant_add(text) if kind == "lost" else None, kind == "lost" or bool(_LEFT_OUT.search(text))
    text = note.replace("\0", "")
    got = of(text)
    if got[:2] != ("lost", None) and (held := sorted((n for n in names if n in text and not re.fullmatch(r"\w+", n)), key=len, reverse=True)):   # (an export can hold thousands)
        return of(re.sub("|".join(rf"(?<!\w){re.escape(n)}(?!\w)" for n in held), "\0", text))
    return got


def _of_unread(note):
    """Whether an importer's note says that a whole file wasn't read, whatever the file is called."""
    text = re.sub(_IN_QUOTES, "\0", note.replace("\0", ""))
    return any(_reads_as(x, text) for x in UNREAD)


def lost(notes, names=()):
    """Those of an import's notes that say what of the files can't be added."""
    return [w for w in notes if isinstance(w, str) and w and _said_of(w, names)[0] == "lost"]


def _left(notes, keepable, back, told=0):
    """What of the files can't be added, counted where each note of it has a number: "3 things can't be added. See below.", or None.
    notes: _said_of's of the importer's; keepable: the photos and PDFs that weren't read; told: how many of an export's settings and doses are left out (phone_move.lost)."""
    n = told + len(keepable) + sum(v for v in (back.get("left") or {}).values() if isinstance(v, int))
    lost = [k for kind, k, _ in notes if kind == "lost"]
    some, n = bool((back.get("left") or {}).get("own")) or None in lost, n + sum(k or 0 for k in lost)
    return "Some things can't be added. See below." if some else f"{_n(n, 'thing', 'things')} can't be added. See below." if n else None


def in_quotes(people, called):
    """(people, called) of _people.said's, each name there is in quotes."""
    name = lambda n: quoted(n, _people.NAME_MAX) if n else ""   # noqa: E731
    return [{**p, "name": name(p["name"])} for p in people], name(called)


def _whose(phone_, asked=False):
    """[(open, words)]: whose records the files say they hold, where they say (_people.said), as the page has it over what's new:
    open, to be seen before adding, where that's another than the profile's own person or can't be told. Several notes where it's
    long, so nothing of it is cut off. asked: a question gives the two birth dates (phone_move.born_ask), so no note does."""
    out, whose = [], phone_.get("whose") or {}
    text = [x for x in whose.get("text") or [] if not (asked and x.startswith("This profile's birth date is another"))]
    for part in re.split(r"(?<=[.;]) (?![^“]*”)| (?=or “)", " ".join(plain(line(x, 4000)) for x in text)):
        if out and len(out[-1]) + 1 + len(part) <= NOTE:
            out[-1] += " " + part
        elif part:
            out.append(part)
    return [(not whose.get("sure"), x) for x in out]


def _said_by_import(job, names=(), summary=None):
    """[(open, words, whether that's of a file that wasn't read)]: the notes of who read the files, open those to look at before adding
    and those that say something was left out (_said_of), those of unread files first, but for _unread's. names: plain's."""
    check, first = set(job.get("check") or []), (summary or {}).get("unread_notes") or []
    out = [(w in check or _said_of(w, names)[2], w, _of_unread(w)) for w in job.get("warnings") or [] if isinstance(w, str) and w and w not in first]
    out.sort(key=lambda x: (not x[2], not x[0]))
    out[:NOTES] = [(o, plain(line(w, 2000), names), un) for o, w, un in out[:NOTES]]   # (the rest are only counted: _capped)
    return out


def _unread(job, summary, names=()):
    """What says that a file wasn't read, before all else and always open: _capped's first."""
    return [(True, w, False) for _, w in _set_aside(summary)] + [(True, plain(line(w, 2000), names), True) for w in summary.get("unread_notes") or [] if w in (job.get("warnings") or [])]


def _set_aside(summary):
    """[(open, words)] of the photos and PDFs among the files picked that hold no records: each can be kept by itself."""
    files = summary.get("keepable") or []
    if not files:
        return []
    one = len(files) == 1
    return [(True, f"Not read in this import: {_first([quoted(f, 60) for f in files], jobs.NAMED)}. Add {'it again by itself to keep it as a document' if one else 'each again by itself to keep it as a document'}.")]


def _columns_taken(summary):
    """Which columns the engine is sure of, said beside what it asks."""
    out = []
    for rel, x in sorted((summary.get("columns") or {}).items()):
        sure = _takes(x["headers"], {i: g["field"] for i, g in x["guess"].items() if not g.get("guessed")})
        if sure:
            out.append((True, (f"{quoted(rel, 60)}: " if len(summary["columns"]) > 1 else "") + f"Sanguity takes {_and(sure)}."))
    return out


def _capped(notes, read=(), first=()):
    """The app's own notes, each as it is, and of read (_said_by_import's) the first there's room for, told apart ("read"). Those that say a file
    wasn't read, first ([(open, words, "read")]) and then read's own, are "unread" and come before all others."""
    room = max(NOTES - len(notes) - len(first), NOTES // 4)
    out = [{"open": o, "said": line(w, NOTE), "read": r, "unread": True} for o, w, r in first]
    out += [{"open": o, "said": line(w, NOTE), "read": False} for o, w in notes]
    out += [{"open": o, "said": line(w, NOTE), "read": True, **({"unread": True} if un else {})} for o, w, un in read[:room]]
    if len(read) > room:
        out.append({"open": read[room][0], "said": f"And {_n(len(read) - room, 'more note', 'more notes')}", "read": True})
    return sorted(out, key=lambda x: (not x.get("unread"), not x["open"]))


def _shown_asks(asks):
    """(the first ASKS, marked "shown", those still to answer before the others where there are more; [(open, words)] of
    those that aren't: to be answered after these, or left as the file has it)."""
    def waits(q):
        return q["ask"]["must"] and q["ask"]["picked"] is None
    for q in sorted(asks, key=lambda q: not waits(q))[:ASKS]:
        q["shown"] = True
    later, out = [q for q in asks if not q.get("shown") and not q.get("answered")], []
    if n := sum(map(waits, later)):
        out.append((True, f"{_n(n, 'more question comes', 'more questions come')} after these."))
    if n := sum(q["kind"] in ("name", "unit") and not waits(q) for q in later):
        out.append((True, f"{_n(n, 'more lab name', 'more lab names')} could be one of your tests. {'It stays' if n == 1 else 'They stay'} as the file has {'it' if n == 1 else 'them'}."))
    if n := sum(q["kind"] == "sign" for q in later):
        out.append((True, f"{_n(n, 'more file is', 'more files are')} read as most of {'it' if n == 1 else 'each'} has the amounts."))
    return [q["ask"] for q in asks if q.get("shown")], out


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
        kept = {i: [q["mark"], q["ask"]["picked"]] for i, q in asks.items() if q.get("answered")}
        for i, v in answers.items():
            q = asks.get(i)
            if q is None or not (v is None or _fits(q, v)):
                raise jobs.Refused(NOT_ASKED, 400)
            kept.pop(i, None)
            v = [o["value"] for o in q["ask"]["options"] if o["value"] in v] if isinstance(v, list) else v
            if v is not None:
                kept[i] = [q["mark"], v]
        summary["answers"] = kept
        for q in asks.values():
            q["ask"]["picked"] = q["sure"]
        now = _kept(list(asks.values()), kept)
        if _changed(now, "pay") and _changed(now, "sign"):   # (each has the file read again, with one of the two)
            raise jobs.Refused(ONE_CHANGE, 400)
        db.execute("UPDATE jobs SET summary=? WHERE id=? AND state='preview'", (crypto.enc(json.dumps(summary)), jid))
    return _marked(jid, _worded(db, pid, *_read(db, pid, jid, uid))[0])


def add(db, pid, jid, who, mark, ip=None):
    """Save a waiting job with its answers, or have its file read again with them, and the review then. who: the account;
    mark: the "mark" of the review they saw. Raises Look (409) where that isn't the review it has now, while a question is
    open, or with nothing to add."""
    jobs.freshen(db, pid, jid)
    r, summary, job = _read(db, pid, jid, who["id"])
    out, asks, again = _worded(db, pid, r, summary, job)
    out = _marked(jid, out)
    if r["state"] != "preview":
        try:
            jobs._refuse_not_preview(db, pid, jid)
        except jobs.Refused as e:
            raise Look(plain(str(e)), out) from None
    if mark != out["mark"]:
        raise Look(SEEN, out)
    if _open(asks):
        raise Look(OPEN, out)
    if not out["can_add"]:
        raise Look(out["said"] or ALL_BUT_LEFT, out)
    if again:
        _read_again(db, pid, jid, summary, asks, who, ip)
    else:
        done = jobs.confirm(db, pid, jid, who["id"], ip=ip, agreed=(r["summary"], mark),
                            labs={**{q["ref"]: None for q in asks if q["kind"] == "name" and q["before"]},   # (one not shown stays as the file has it)
                                  **{q["ref"]: q["send"][q["ask"]["picked"]] for q in _applied(asks) if q["kind"] == "name"}},
                            units={q["ref"]: q["send"][q["ask"]["picked"]] for q in _applied(asks) if q["kind"] == "unit"})
        if not done:   # its review was read again, or answered, since it was asked for above
            raise Look(SEEN, review(db, pid, jid, who["id"]))
    return _marked(jid, _worded(db, pid, *_read(db, pid, jid, who["id"]))[0])


def _read_again(db, pid, jid, summary, asks, who, ip):
    if isinstance(summary.get("columns"), dict):
        columns = {rel: {i: g["field"] for i, g in x["guess"].items() if not (summary.get("match_again") or g.get("guessed"))} for rel, x in summary["columns"].items()}
        for q in asks:
            if q["ask"]["picked"] not in (None, "none"):
                columns[q["rel"]][q["ask"]["picked"]] = q["field"]
        return jobs.reread(db, pid, jid, None, ip, columns=columns, who=who)
    if _changed(asks, "columns"):
        return jobs.reread(db, pid, jid, None, ip, who=who, match_again=True)
    if any(q["kind"] == "sign" and q["ask"]["picked"] != q["sure"] for q in asks):
        return jobs.reread(db, pid, jid, {q["rel"]: q["ask"]["picked"] for q in asks if q["kind"] == "sign"}, ip, who=who)
    choose = {}
    for q in asks:
        if q["kind"] == "pay":
            v, send = q["ask"]["picked"], q["send"]
            choose[q["key"]] = [send[x] for x in v or []] if q["ask"]["many"] else [send[v]] if q["key"] == "dates" else send[v or "no"]
    return jobs.reread(db, pid, jid, None, ip, choose=choose, who=who)
