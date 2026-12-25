"""The phone app's Timeline (routes_phone.py): a profile's records as pages of rows under their months, with the search,
and one record in words. The screens hold no rule: what's listed, in what order, and every sentence is worked out here.

The list is the records page's: not hidden, of a kind that's shown (www/js/core.js visible), newest first (timeline.js
tlListed), a lab draw with its own results' count out of range (tlAbn), its panels as Labs names them. A search finds what
that page's does, a record's own words or its documents' text, all of what was typed in one piece; an accent typed or
not is the same here. It finds more than the page's: what a record's messages, comments, reports, letter and note say
(_Ready.texts), and the tests themselves (phone_labs.search). tests/test_phone_timeline.py runs the page's own code beside it.
A search is logged nowhere.

Times are read as the page reads them (dates.js): one with an offset is an instant, and its day the person's; one without
is their wall clock, but for one at exactly noon or midnight, which is how a record with its day alone is kept (crossmatch.py): it's
said as the day. Days and times are given as ISO text, for the app to write its way. Texts are plain words: a letter's
or a message's HTML is read for its words alone, so nothing in it is a picture or a way out.
"""
import base64
import datetime
import json
import re
from typing import NamedTuple

from . import crypto, edits, keydocs, ocr, phone_labs, ranges, records, series, settings, steady, summary, units
from .importers import common
from .plainwords import cut, line, no_day, plain

# The kinds of record this version of the app shows: (kind, its name, the events' kinds in it), util-app.js CATS. The
# others have no screen there yet: LATER's are kept and only counted.
SHOWN = (("stay", "Hospital stays", ("stay",)), ("visit", "Visits", ("visit",)), ("contact", "Chart activity", ("contact",)),
         ("lab", "Labs", ("lab",)), ("imaging", "Imaging", ("imaging",)), ("procedure", "Procedures", ("procedure",)),
         ("immunization", "Immunizations", ("immunization",)), ("study", "Reports & studies", ("study",)),
         ("message", "Messages", ("message", "appt_msg", "auto_msg")), ("letter", "Letters & docs", ("letter", "document")),
         ("med", "Medications", ("med", "rx")))
LATER = frozenset(("claim", "exercise", "ecg", "rhythm", "journal", "mood", "cycle"))
KIND_OF = {k: kind for kind, _, ks in SHOWN for k in ks}
LABEL = {"lab": "Lab results", "imaging": "Imaging", "procedure": "Procedure", "study": "Report / study", "message": "Messages",
         "appt_msg": "Appointment message", "auto_msg": "Automated message", "letter": "Letter", "document": "Document",
         "stay": "Hospital stay", "visit": "Visit", "contact": "Chart activity", "med": "Medication", "rx": "Pharmacy fill",
         "immunization": "Immunization"}   # util-app.js KIND_LABEL, but for the kinds in WAS
WAS = {"lab": "Lab draw", "message": "Conversation"}   # what the page calls them: a search finds them by that too
KIND_WORDS = {"immunization": "immunizations vaccines vaccinations shots"}
KEY_WORDS = {"poa": "power of attorney proxy", "polst": "physician orders", "dnr": "do not resuscitate", "organ": "donor"}

PAGE = 100                    # rows in one answer
PAGE_BYTES = 180_000          # and what they may come to
RECORD_BYTES = 150_000        # a record's lines
BESIDE_BYTES = 10_000         # and each of its lists beside them
TITLE_MOST, UNDER_MOST = 300, 300   # characters of a row, and of a line's label
NAME_MOST = 100               # and of a name in a sentence
QUERY_MOST = 200
CUT_SAID = "This record is longer than what's shown here."
NOT_FOUND = "{} has this as you typed it. Searched: the names of records, tests, allergies, conditions, medications and appointments, messages, comments, reports, letters, notes, and the documents Sanguity can read."
TOO_SHORT = "No record or test has this in its name. Type three letters or more to search messages, comments, reports, letters, notes and documents too."
STILL_READING = "Some documents are still being read, so there may be more later."


class BadCursor(ValueError):
    """An `after` that no page of the list gave."""


class NoImport(LookupError):
    """An import the profile doesn't have."""


_DAY_ALONE = re.compile(r".{10}T(?:00|12):00(?::00(?:\.0+)?)?", re.S)   # a time as a record with its day alone is kept


class _Times(series._Zone):
    """Times in one person's zone (tz: None for this machine's), read as their lab series' are."""
    def said(self, t):
        """at(t), but for a day alone as records keep it: the day."""
        return self.at(t[:10] if isinstance(t, str) and _DAY_ALONE.fullmatch(t) else t)

    def at(self, t):
        """A record's time as the app is given it: "2026-03-02", or "2026-03-02T08:30" on the person's clock; None for one
        that isn't a time, or that's written some other way: the app shows that as the record has it, as the page does."""
        ms = self.instant(t) if isinstance(t, str) and series._TIME.fullmatch(t) else None
        if ms is None:
            return None
        if ":" not in t:
            return self.day(ms)
        s = (ms + self.offset(ms)) // 1000 % 86400
        return f"{self.day(ms)}T{s // 3600:02d}:{s // 60 % 60:02d}"


def _list(v):
    return v if isinstance(v, list) else []


def _dict(v):
    return v if isinstance(v, dict) else {}


def _seen(v):
    """A text of the records as plain words (plain), each of its lines with nothing in it that can't be seen."""
    return "\n".join(map(line, plain(v).split("\n")))


def _text(part, v):
    """A text of a report as it's read: an addendum is kept as its export's JSON ({"text": "..."}), of which the texts are said, a line each."""
    if part != "addendum" or not isinstance(v, str):
        return v
    try:
        left, out = [json.loads(v)], []
    except (ValueError, RecursionError):
        return v
    if isinstance(left[0], (int, float)):   # (words that happen to be JSON)
        return v
    while left:
        x = left.pop()
        if isinstance(x, str):
            out.append(x)
        elif isinstance(x, dict):   # (one text given twice is said once)
            left += [y for k, y in reversed(x.items()) if k != "contentAsHtml" or not x.get("contentAsString")]
        elif isinstance(x, list):
            left += reversed(x)
    return "\n".join(out)


def _texts(d):
    """What a record's details (d) say in someone's own words, for a search: [(a text, whether it's HTML)]."""
    out = [(d.get("note"), False), (d.get("html"), True), *((x, False) for x in _list(d.get("comments")))]
    out += [(_text(x[0], x[1]), bool(len(x) > 2 and x[2])) for x in _list(d.get("report")) if isinstance(x, list) and len(x) > 1]
    for m in _list(d.get("messages")):
        if isinstance(m, dict):
            out += [(x, False) for x in (m.get("from"), m.get("body"), *_list(m.get("att")))]
    return out


# ---------------------------------------------------------------- the lab results of a draw

def _value_key(t):
    """drawer.js rowSaid: a value as reported, one number written two ways the same."""
    t = str("" if t is None else t).strip()
    x = common.value_number(t)
    return t if x is None else (ranges.comparator(t), float(x))


class _Result(NamedTuple):
    """A result as an import brought it, what its report's row in a draw is found by; and as Labs shows it."""
    imp: int | None
    day: str
    raw: object                   # its value as reported (_value_key)
    off: bool                     # its report was hidden by hand
    shown: series.Point | None    # None: on no chart, so its row reads as its report has it
    unit: str                     # as Labs writes it


def _labs(data, times, ready):
    """([(a test's name, its import, its results, the instants it has words at)], as the records hold them, and [(the name,
    panel, [(a result as Labs shows it, each import whose report of it wasn't hidden by hand)])] of ready's series). Which
    results a point stands for, one that came twice as one, is series.py's to say (Point.copies)."""
    labs, held, results = _list(data.get("labs")), [], {}
    shown = {c: (p, s.unit) for s in ready for p in s.points for c in p.copies}
    for i, s in enumerate(labs):
        if not isinstance(s, dict) or s.get("watch") or not isinstance(s.get("name"), str):
            continue
        unlisted, mine = _dict(s.get("unlisted")), []
        for n, p in enumerate(_list(s.get("pts"))):
            t = times.instant(p[0]) if isinstance(p, list) and p else None
            if t is not None:
                raw = p[5] if len(p) > 5 and p[5] not in (None, "") else p[1] if len(p) > 1 else ""
                r = results[i, n] = _Result(s.get("imp"), times.day(t), _value_key(raw), bool(unlisted.get(str(n))), *shown.get((i, n), (None, "")))
                mine.append(r)
        held.append((s["name"], s.get("imp"), mine, {times.instant(w[0]) for w in _list(s.get("txt")) if isinstance(w, list) and w}))
    joined = []
    for s in ready:
        first = labs[s.labs[0]].get("panel") if s.labs else None
        joined.append((s.recorded, first if isinstance(first, str) else "",
                       [(p, [r.imp for c in p.copies if (r := results.get(c)) and not r.off]) for p in s.points]))
    return held, joined


def _drawn(draws, listed, joined, times):
    """util-app.js labDraws: {lab draw's id: [(its test's place in joined, the result)]}. A result is the draw's that lists
    the report holding it, by its import and day (one merged into another report by its test too); of several, the
    nearest in time; one no draw lists a report of is its import's draw's that day, else every draw's that day."""
    out, by, held, fold = {e["id"]: [] for e, _ in draws}, {}, {}, {}
    near = {}
    for e, at in draws:
        day, items = times.day(at), listed[e["id"]]
        near[e["id"]] = [a for _, a in items] or [at]
        by.setdefault((day, e.get("imp")), []).append(e["id"])
        by.setdefault(day, []).append(e["id"])
        for k in {(times.day(a), x.get("imp")) for x, a in items}:
            held.setdefault(k, []).append(e["id"])
        into = [f for x, _ in items for f in _list(x.get(edits.FOLDED)) if isinstance(f, list) and len(f) == 3 and isinstance(f[2], list)]
        for k in {(times.day(a), f[0], n) for f in into if (a := times.instant(f[1])) is not None for n in f[2] if isinstance(n, str)}:
            fold.setdefault(k, []).append(e["id"])
    for n, (name, panel, pts) in enumerate(joined):
        if panel == "Vitals":   # readings at a visit, no draw's
            continue
        for p, imps in pts:
            if not imps:   # its reports hidden by hand: on no draw
                continue
            of = [fold.get((p.day, i, name)) or held.get((p.day, i)) or by.get((p.day, i)) for i in imps]
            for i in dict.fromkeys(min(ids, key=lambda i: min(abs(a - p.t) for a in near[i])) for ids in of if ids) or by.get(p.day, ()):
                out[i].append((n, p))
    return out


def _panels(sub, titles):
    """util-app.js labDaySub: the panels a lab draw's line names, as Labs names them; one with a comma in it whole."""
    known, out, s, room = sorted(filter(None, titles), key=len, reverse=True), [], sub, UNDER_MOST
    while s and room >= 0:   # (no more than a row shows)
        k = next((x for x in known if s == x or s.startswith(x + ", ")), None) or s.partition(", ")[0]
        out.append("…" if k == s and len(sub) == 160 and k not in known and not k.endswith("…") else common.panel_name(k))
        s, room = s[len(k) + 2:], room - len(out[-1]) - 2
    return ", ".join(out)


# ---------------------------------------------------------------- the records, ready to list

class _Ready:
    """What the answers are made from, kept with the records (records.made)."""
    def __init__(self, data, cfg, times, ready):
        self.times = times
        self.labs, joined = _labs(data, times, ready)
        self.nick, self.names = cfg.get("labNicknames") or {}, data.get("labNames")
        self.imports = _dict(data.get("imports"))
        self.edits, self.possible, self.same = (_list(data.get(k)) for k in ("edits", "possible", "same"))
        details = _dict(data.get("details"))
        self.events = {e["id"]: e for e in _list(data.get("events")) if isinstance(e, dict) and isinstance(e.get("id"), int)}
        at = {i: times.instant(e.get("t")) for i, e in self.events.items()}
        self.listed = {}   # a lab draw's reports, [(event, its instant)]
        for i, e in self.events.items():
            if e.get("k") == "lab":
                ids = _list(_dict(details.get(str(i))).get("ids"))
                self.listed[i] = [(self.events[x], at[x]) for x in ids if isinstance(x, int) and at.get(x) is not None]
        self.tests = [[ocr._flat(x) for x in (name, self.nice(name), panel, common.panel_name(panel))] if panel != "Vitals" else []
                      for name, panel, _ in joined]   # what a search names a test by (timeline.js tlTestsHit)
        self.brought = {}   # {a lab's key: the imports it's from}
        for s in ready:
            self.brought.setdefault(s.key, set()).update(_list(data.get("labs"))[i].get("imp") for i in s.labs)
        draws = _drawn([(e, at[i]) for i, e in self.events.items() if i in self.listed and at[i] is not None], self.listed, joined, times)
        self.rows, self.later = [], [x.get("imp") for x in _list(data.get("journal")) if isinstance(x, dict)]   # later: the import of each
        for i, e in self.events.items():
            k = e.get("k")
            if e.get("hidden") or at[i] is None or not isinstance(k, str):
                continue
            if k in KIND_OF:
                self.rows.append(self._row(e, k, at[i], [(n, joined[n][0], p) for n, p in draws.get(i, ())]))
            elif k in LATER:
                self.later.append(e.get("imp"))
        self.rows.sort(key=_place)
        for x in self.edits:   # a record of a day alone moved to another: a day still, though it's kept as that day's midnight
            if x.get("action") == "date" and _day_alone(x):
                for i in _list(x.get("ids")):
                    if i in self.events and self.events[i].get("t") == x["value"]["t"]:
                        self.events[i]["t"] = x["value"]["t"][:10]
        self.by_id = {r["id"]: r for r in self.rows}
        self._days, self._beside = None, None   # (_row_result's and _record's look-ups, made at the first: a list needs neither)
        self._texts = None   # (texts', at the first search)

    def texts(self, db, pid):
        """{a record's id: what it says in someone's own words (_texts), its reports' too, as ocr._flat has a text}, of those that say any."""
        if self._texts is None:
            of, out = {}, {}
            for r in self.rows:
                for i in (r["id"], *(x["id"] for x, _ in self.listed.get(r["id"], ()))):
                    of.setdefault(i, []).append(r["id"])
            ids = list(of)
            for n in range(0, len(ids), records.DETAILS_MAX):
                got = records.details(db, pid, ids[n:n + records.DETAILS_MAX])
                for i, d in (json.loads(got[0])["details"] if got else {}).items():
                    if words := "\n".join(filter(None, (ocr._flat(plain(*x)) for x in _texts(_dict(d)) if x[0]))):
                        for r in of[int(i)]:
                            out.setdefault(r, []).append(words)
            self._texts = {i: "\n".join(x) for i, x in out.items()}
        return self._texts

    def days(self, name):
        """[(its import, {day: its one result that day, or {value: the first with it} of several})] of the series of that name,
        in the records' order."""
        if self._days is None:
            days = {}
            for test, imp, results, _ in self.labs:
                on = {}
                for p in results:
                    was = on.setdefault(p.day, p)
                    if was is not p:
                        if isinstance(was, _Result):
                            was = on[p.day] = {was.raw: was}
                        was.setdefault(p.raw, p)
                days.setdefault(test, []).append((imp, on))
            self._days = days
        return self._days.get(name, ())

    def beside(self, listed):
        """(listed's documents (_doc_list's), {a record's id: the edits of it}, {a record's id: the places in self.possible that name a
        result of it}, {a record's id: the places in the first of the documents that are its own}, the same of those linked to it)."""
        kept = self._beside   # (another request may put its own there meanwhile)
        if kept is None or kept[0] is not listed:
            edited, possible, own, linked = {}, {}, {}, {}
            for x in self.edits:
                for i in {i for i in _list(x.get("ids")) if isinstance(i, int)}:
                    edited.setdefault(i, []).append(x)
            for n, x in enumerate(self.possible):
                for i in {me["row"][0] for me in (x["a"], x["b"]) if me.get("row")}:
                    possible.setdefault(i, []).append(n)
            for n, x in enumerate(listed.values()):
                for i in set(x["events"]):
                    own.setdefault(i, []).append(n)
                for i in {y.get("id") for y in x.get("links") or () if y.get("type") == "event"}:
                    linked.setdefault(i, []).append(n)
            kept = self._beside = listed, list(listed.items()), edited, possible, own, linked
        return kept[1:]

    def nice(self, name):
        return common.display_name(name, self.nick, self.names)

    def named(self, imp):
        """Where a record came from: the name the person gave it, or its importer's."""
        x = _dict(self.imports.get(str(imp)))
        return line(x.get("name")) or line(x.get("label"))

    def _row(self, e, k, at, res):
        title, sub = line(e.get("title")), line(e.get("sub"))
        words = [title, sub, LABEL[k], WAS.get(k, ""), KIND_WORDS.get(k, "")]
        if key := _dict(e.get("keyDoc")).get("kind"):
            words += ["key document", keydocs.KINDS.get(key, ""), KEY_WORDS.get(key, "")]
        imps = {e.get("imp")}
        if k == "lab":
            items = self.listed[e["id"]]
            imps |= {x.get("imp") for x, _ in items} | {f[0] for x, _ in items for f in _list(x.get(edits.FOLDED)) if isinstance(f, list) and f and isinstance(f[0], int)}
            titles, names, times = [line(x.get("title")) for x, _ in items], dict.fromkeys(n for _, n, _ in res), {a for _, a in items}
            words += [*titles, *names, *map(self.nice, names), *(name for name, _, _, at in self.labs if at & times)]
            sub = _panels(sub, titles)
        return {"id": e["id"], "k": k, "kind": KIND_OF[k], "title": title or LABEL[k], "sub": sub, "imps": imps, "at": at, "day": self.times.day(at),
                "words": ocr._flat(" ".join(words)), "drawn": bool(res), "flags": [(n, p.flag) for n, _, p in res if p.flag],
                "abn": e["abn"] if isinstance(e.get("abn"), int) and not isinstance(e.get("abn"), bool) else 0}

    def flagged(self, r, tests=None):
        """{"flag", "flag_said"}: how many of a draw's results are outside their range, "2 outside range", or "2 outside range or flagged"
        where one is only flagged by its report or that can't be told, "2 flagged" where all are (of the tests a search names, where it
        names any); both null with none."""
        flags, n = None, r["abn"]
        if r["k"] == "lab" and (tests or r["drawn"]):
            flags = [f for i, f in r["flags"] if not tests or i in tests]
            n = len(flags)
        # (None: a record of another kind, or a day whose results aren't here, has the number alone)
        odd = None if flags is None else sum(map(ranges.says_neither, flags))
        said = f"{n} {'flagged' if odd == n else 'outside range or flagged' if odd != 0 else 'outside range'}" if n else None
        return {"flag": said and "flagged", "flag_said": said}

    def under(self, r):
        """The line under a row's title: who, where or what; its kind where the record says nothing."""
        return r["sub"] or (LABEL[r["k"]] if r["title"] != LABEL[r["k"]] else "")


def _day_alone(x):
    """Whether this edit of a date moved a record that has no time to another day."""
    was, t = _dict(x.get("was")).get("t"), _dict(x.get("value")).get("t")
    return isinstance(was, str) and isinstance(t, str) and len(was) <= 10 and len(t) > 10 and t[10:] == "T00:00:00"


def _place(r):
    """Newest first. A record's own time and id alone, so another that comes, goes or moves changes no place."""
    return -r["at"], r["id"]


def _ready(db, pid, uid):
    def make(page, ids):
        return _Ready(steady.loads(page), cfg, _Times(tz), series.ready(db, pid, datetime.date.today(), uid))
    with records._snapshot(db):   # (the settings, the series and the records of one moment)
        cfg, tz = settings.merged(db, pid, uid), summary.time_zone(db, uid)
        uses = [cfg.get(k) for k in ("units", "labNicknames", "ranges", "person")] + [str(tz)]
        return series.made(db, pid, ("timeline", uid), uses, make)


def day_moved(db, pid, uid, eid, t):
    """The time a record is moved to: t as it was given, but a day alone with the time the record has on their clock ("it was
    on the 3rd" says nothing of its hour)."""
    t = (t or "").strip()
    got = _ready(db, pid, uid) if re.fullmatch(r"\d{4}-\d\d-\d\d", t, re.ASCII) else None
    now = got and got.times.at(got.events.get(eid, {}).get("t"))
    return t + now[10:] if now else t


def _found(db, pid, q):
    """The ids of the records whose document has q in its text. The last search's are kept with the records, for its next
    pages: made again when a text was read since or its document went. No text is kept."""
    texts = [tuple(r) for r in db.execute("""SELECT t.doc_id, t.at, t.tries FROM document_text t JOIN documents d ON d.id = t.doc_id
                                             WHERE d.profile_id=? AND t.state='found' ORDER BY t.doc_id""", (pid,))]
    return records.made(db, pid, "timeline search", (q, texts), lambda page, ids: frozenset(ocr.search(db, pid, q))) or frozenset()


# ---------------------------------------------------------------- a page of the list

def _cursor(r):
    return base64.urlsafe_b64encode(f"{r['at']}.{r['id']}".encode()).decode().rstrip("=")


def _after(text):
    try:
        m = re.fullmatch(r"(-?\d{1,18})\.(\d{1,18})", base64.b64decode(text + "=" * (-len(text) % 4), altchars=b"-_", validate=True).decode())
    except ValueError:
        m = None
    if not m:
        raise BadCursor("Start the list again from the top.")
    return -int(m[1]), int(m[2])


def _doc_list(db, pid):
    return (records.document_list(db, pid) or (None, {}))[1]


def _doc(doc, x):
    return {"id": doc, "title": cut(line(x.get("title")), TITLE_MOST) or LABEL["document"]}


def _import(db, pid, uid, imp, n):
    """{"title": what the import is called, "day": when it was added, "said": how much of it is here, and of which file}. n: how many records of it are listed.
    Raises NoImport."""
    from . import history
    r = db.execute("SELECT i.at, i.origin, i.format, i.name, (SELECT MIN(j.id) FROM jobs j WHERE j.import_id = i.id) AS job FROM imports i WHERE i.id=? AND i.profile_id=?",
                   (imp, pid)).fetchone()
    if r is None:
        raise NoImport(imp)
    file = line(history._file(db, pid, {"job": r["job"], "format": r["format"]}))
    title = line(crypto.dec(r["name"]) if r["name"] else "") or records.source_label(r["origin"], r["format"])
    return {"title": cut(title, NAME_MOST), "day": _Times(summary.time_zone(db, uid)).day(int(r["at"] * 1000)),
            "said": f"{n:,} record{'' if n == 1 else 's'}" + (f", from {cut(file, NAME_MOST)}" if file else "")}


def timeline(db, pid, uid, kind="", q="", after="", added=None):
    """{"groups": [{"month": "2026-12", "rows": [{"id", "kind", "title", "under", "flag", "flag_said", "day",
    "docs"}]}], "next", "counts"}:
    PAGE rows, newest first, under the month each day is in (one that goes on on the next page is there again). next: the
    `after` of the next page, or null. counts: {"all", "kinds": [{"kind", "label", "n"}], "later"}: every row the search
    finds, whatever kind is chosen, and how many records are of LATER's kinds, whatever is searched for.

    And "tests", of a search's first page without a kind or among the labs: the tests themselves (phone_labs.search), else []; "none": of a search that finds
    nothing, not even a test, that and where it looked, else null; "added": null, or with added, the id of an import, _import's of it, and all the rest is of the
    records that it, or a report in them, came with, or a document of theirs. Raises BadCursor, KeyError for a kind that isn't one of SHOWN's, and NoImport."""
    if kind and kind not in {k for k, _, _ in SHOWN}:
        raise KeyError(kind)
    after = _after(after) if after else None
    got, listed = _ready(db, pid, uid), _doc_list(db, pid)
    mine, later = (got.rows, got.later) if got else ([], [])
    if added is not None:
        files = {d for d, in db.execute("SELECT id FROM documents WHERE import_id=? AND profile_id=?", (added, pid))}
        files = {i for d, x in listed.items() if d in files for i in x["events"]}
        mine, later = [r for r in mine if added in r["imps"] or r["id"] in files], [i for i in later if i == added]
    about = None if added is None else _import(db, pid, uid, added, len(mine))
    q = ocr._flat(q[:QUERY_MOST])
    if got is None:
        return {"groups": [], "next": None, "counts": {"all": 0, "kinds": [], "later": 0}, "tests": [], "none": _none(db, pid, q, 0, 0, added) if q else None, "added": about}
    tests = {n for n, words in enumerate(got.tests) if any(q in w for w in words)} if q else set()
    found, texts = (_found(db, pid, q), got.texts(db, pid)) if len(q) >= ocr.MIN_QUERY else (frozenset(), {})
    rows, n = [r for r in mine if not q or q in r["words"] or r["id"] in found or q in texts.get(r["id"], "")], {}
    for r in rows:
        n[r["kind"]] = n.get(r["kind"], 0) + 1
    have = {r["kind"] for r in mine}
    counts = {"all": len(rows), "kinds": [{"kind": k, "label": label, "n": n.get(k, 0)} for k, label, _ in SHOWN if k in have], "later": len(later)}
    docs = {}
    for doc, x in listed.items():
        for i in x["events"]:
            docs.setdefault(i, []).append(_doc(doc, x))
    only = None if added is None else {k for k, imps in got.brought.items() if added in imps}
    labs = [] if not q or after or kind not in ("", "lab") else phone_labs.search(db, pid, uid, q, only)
    rows = [r for r in rows if (not kind or r["kind"] == kind) and (after is None or _place(r) > after)]
    groups, size, last = [], 0, None
    for r in rows[:PAGE]:
        row = {"id": r["id"], "kind": r["kind"], "title": cut(r["title"], TITLE_MOST), "under": cut(got.under(r), UNDER_MOST), **got.flagged(r, tests),
               "day": r["day"], "docs": docs.get(r["id"], [])}
        size += len(records._dumps(row))
        if last and size > PAGE_BYTES:
            break
        if not groups or groups[-1]["month"] != r["day"][:7]:
            groups.append({"month": r["day"][:7], "rows": []})
        groups[-1]["rows"].append(row)
        last = r
    return {"groups": groups, "next": _cursor(last) if last and last is not rows[-1] else None, "counts": counts, "tests": labs,
            "none": _none(db, pid, q, counts["all"], 0 if kind in ("", "lab") else len(phone_labs.search(db, pid, uid, q, only)), added)
            if q and not (rows or labs or after) else None, "added": about}


def _none(db, pid, q, others, tests, added):
    """What's said of a search that found nothing: what has it all the same and is no record, with where that is (phone_more.elsewhere). others, tests:
    how many records of another kind than the one chosen, or tests, it did find."""
    from . import phone_more
    if others:
        return f"Nothing of this kind has it. {others:,} other record{' does' if others == 1 else 's do'}."
    if tests:
        return f"Nothing of this kind has it. {tests:,} test{' does' if tests == 1 else 's do'}."
    beside, unread = phone_more.elsewhere(db, pid, q)
    whose = "" if added is None else " from this import"
    said = TOO_SHORT if len(q) < ocr.MIN_QUERY else f"No record or document{whose} has it." if beside else NOT_FOUND.format(f"Nothing{whose}")
    return " ".join([*beside, said, *([unread] if unread else []), *([STILL_READING] if len(q) >= ocr.MIN_QUERY and ocr.still_reading(db, pid) else [])])


# ---------------------------------------------------------------- one record in words

class _Lines:
    """A record's lines, {"label", "said"}, each fact once; one whose said is a day or a time has "date": true."""
    def __init__(self, times):
        self.times, self.out, self.said = times, [], set()

    def fact(self, label, *values, **more):
        said = "; ".join(dict.fromkeys(x for v in values if (x := _seen(v).strip())))
        if said and (label, said) not in self.said:
            self.said.add((label, said))
            self.out.append({"label": label, "said": said, **more})

    def date(self, label, t, **more):
        if no_day(t):   # (no start, or no end)
            return
        at = self.times.said(t) if isinstance(t, str) else None
        if at:
            self.out.append({"label": label, "said": at, "date": True, **more})
        else:
            self.fact(label, t, **more)   # as the record words it

    def text(self, label, v, is_html=False, **more):
        if said := plain(v, is_html):
            self.out.append({"label": label, "said": said, **more})


_NUMBER = re.compile(r"\W*\d")   # a range that begins with one


def _dash(t):
    """drawer.js rangeDash: a printed range's two numbers with a dash between them."""
    m = re.fullmatch(r"([\d.,]+)\s*[-–−]\s*([\d.,]+)", t)
    return f"{m[1]}–{m[2]}" if m else t


def _row_result(got, d, i, came):
    """drawer.js rowPoint: (the test's name, the result) a report's row i shows, of its import, on its day, with
    its value; None for one there's none of, or that's on no chart."""
    name = _list(d.get("series"))[i] if i < len(_list(d.get("series"))) else None
    name, (imp, t), value = name if isinstance(name, str) else d["rows"][i][0], came, _value_key(d["rows"][i][1])
    at = got.times.instant(t)
    if at is None:
        return None
    day = got.times.day(at)
    for of, days in got.days(name):
        if imp is not None and of is not None and of != imp:
            continue
        p = days.get(day)
        if isinstance(p, dict):
            p = p.get(value)
        if p:
            return (name, p) if p.shown else None
    return None


def _results(got, e, d, **more):
    """A report's results: {"label": the test, "said": its value and unit, "flag", "flag_said", "range_said", "place"}, as
    Labs has them (series.Point); one in words, or that's in no series, as its report has it."""
    out, rows, came = [], _list(d.get("rows")), edits.rows_from(e, d)
    for i, row in enumerate(rows):
        if not (isinstance(row, list) and len(row) > 1 and isinstance(row[0], str)):
            continue
        name, value, unit, printed, flag = (*row, *[None] * 5)[:5]
        hit = _row_result(got, d, i, came[i])
        of = _list(d.get("series"))
        sn = hit[0] if hit else of[i] if i < len(of) and isinstance(of[i], str) else name
        own = common._nickname(got.nick, name) if sn != name and common._nickname(got.nick, sn) is None \
            and not got.days(name) else None   # (labRowShown)
        printed = line(plain(printed))
        if hit:
            p = hit[1].shown
            said, flag, words, place = f"{p.said} {hit[1].unit}", p.flag, p.range_said or _dash(printed), p.place
        else:
            said, words, place = f"{line(plain(value))} {units.said(unit) if isinstance(unit, str) else ''}", _dash(printed), None
            flag = ranges.read_flag(flag, None, None, None)
            flag = series.FLAGS.get(flag[:1].upper(), "flagged") if flag else None
        out.append({"label": line(own or got.nice(sn)), "said": line(plain(said)), "flag": flag, "flag_said": flag and flag.capitalize(),
                    "range_said": f"Range{'' if _NUMBER.match(words) else ':'} {words}" if words else None, "place": place, **more})
    return out


def _report(got, lines, e, d, **more):
    """A report's results, then its texts and comments (drawer.js resultBody)."""
    lines.out += _results(got, e, d, **more)
    for x in _list(d.get("report")):
        if isinstance(x, list) and len(x) > 1 and isinstance(x[0], str):
            lines.text("Report" if x[0] == "combinedRTFNarrativeImpression" else x[0][:1].upper() + x[0][1:], _text(x[0], x[1]), bool(len(x) > 2 and x[2]), **more)
    for x in _list(d.get("comments")):
        lines.text("Provider comment", x, **more)


def _said(got, e, d, all_details):
    """The record's lines, as its panel on the records page says them (drawer.js openEvent), kind by kind."""
    lines, kind = _Lines(got.times), d.get("type")
    fact, date = lines.fact, lines.date
    if kind == "result":
        fact("Ordered by", d.get("provider"))
        fact("Status", d.get("status"))
        fact("Lab", d.get("lab"))
        fact("Specimen", d.get("specimen"))
        fact("Order", common.panel_name(d["order"]) if isinstance(d.get("order"), str) else None)
        date("Collected", d.get("collected"))
        date("Resulted", d.get("resulted"))
        fact("Diagnosis", *_list(d.get("dx")))
        _report(got, lines, e, d)
    elif kind == "labday":
        of = [(x, r) for x, _ in got.listed.get(e["id"], ()) if isinstance(r := all_details.get(str(x["id"])), dict)]
        fact("Results", sum(len(_list(r.get("rows"))) for _, r in of))
        fact("Ordered by", *(r.get("provider") for _, r in of))
        fact("Lab", *(r.get("lab") for _, r in of))
        for x, r in of:   # each report's own facts: a preliminary one's results aren't a final one's
            sub, more = _Lines(got.times), {"group": cut(common.panel_name(line(r.get("order")) or line(x.get("title"))), TITLE_MOST)}
            sub.date("Collected", r.get("collected"), **more)
            sub.date("Resulted", r.get("resulted"), **more)
            for label, k in (("Ordered by", "provider"), ("Status", "status"), ("Lab", "lab"), ("Specimen", "specimen")):
                sub.fact(label, r.get(k), **more)
            sub.fact("Diagnosis", *_list(r.get("dx")), **more)
            _report(got, sub, x, r, **more)
            lines.out += sub.out
    elif kind == "conversation":
        for m in _list(d.get("messages")):
            if isinstance(m, dict):
                at = got.times.said(m.get("t"))
                lines.text(line(plain(m.get("from"))) or "Message", m.get("body"), **({"at": at} if at else {}))
                lines.text("Attachments", ", ".join(filter(None, map(plain, _list(m.get("att"))))))
    elif kind == "letter":
        lines.text("Letter", d.get("html"), True)
    elif kind == "file":
        if not d.get("url"):
            fact("File", "Its file wasn't found in what was imported, so there's nothing to show.")
    elif kind == "stay":
        if d.get("discharge"):
            for label, k in (("Where", "where"), ("Admission", "admission"), ("Transferred from", "transfer_from"), ("Transferred to", "transfer_to")):
                fact(label, d.get(k))
            date("Admitted", e.get("t"))
            end = e.get("end")   # (one with its day alone is kept to that day's last minute: common.stay)
            date("Discharged", end[:10] if isinstance(end, str) and re.fullmatch(r".{10}T23:59:00", end) and end != d["discharge"] else end)
            fact("Recorded as", d.get("how"))
        else:
            date("Admitted", d.get("admit"))
            date("Last result", d.get("lastResult"))
            fact("Inpatient results", d.get("results"))
            fact("Note", "Estimated: no admission record was available, so the end date is the last inpatient lab result.")
    elif kind == "visit":
        for label, k in (("Provider", "who"), ("Location", "where"), ("Diagnosis", "dx"), ("Billed as", "billed")):
            fact(label, *(d[k] if isinstance(d.get(k), list) else [d.get(k)]))
        for x in _list(d.get("procs")):
            fact("Recorded that day", x)
    elif kind == "immunization":
        code = plain(d.get("code"))
        for label, v in (("Dose", d.get("dose")), ("Given by", d.get("performer")), ("Where", d.get("where")), ("Status", d.get("status")),
                         ("Vaccine", d.get("vaccine")), ("Code", f"{plain(d.get('system'))} {code}" if code else None), ("Amount", d.get("amount")),
                         ("Route", d.get("route")), ("Site", d.get("site")), ("Lot", d.get("lot")), ("Made by", d.get("manufacturer")),
                         ("Reason", d.get("reason"))):
            fact(label, v)
    elif kind == "med" and e["k"] == "rx":
        for label, k in (("Pharmacy", "pharmacy"), ("Quantity", "quantity"), ("Days' supply", "daysSupply"), ("Prescribed by", "prescriber"),
                         ("Instructions", "instructions"), ("Status", "status")):
            fact(label, d.get(k))
        date("Filled", e.get("t"))
    elif kind == "med":
        for label, k in (("Instructions", "instructions"), ("Status", "status"), ("Prescribed by", "prescriber")):
            fact(label, d.get(k))
        typed = d.get("src") == "Typed in"
        date("Started" if typed else "Listed since", e.get("t"))
        date("Stopped", d.get("end"))
        if not typed:
            fact("Note", "From the clinic's medication list. The date is when it was recorded there, not necessarily when you started it.")
    lines.text("Note", d.get("note"))
    if key := _dict(e.get("keyDoc")):
        fact("Key document", keydocs.KINDS.get(key.get("kind"), "Key document"))
        fact("Kept at", key.get("kept"))
    fact("Source", got.named(e.get("imp")))
    return lines.out


def _fitted(lines, more=False):
    """The lines as far as RECORD_BYTES goes, the last of them cut, and a line that says so (more: something beside them was
    left out)."""
    out, room = [], RECORD_BYTES
    for x in lines:
        x = {**x, **{k: cut(x[k], TITLE_MOST) for k in ("label", "group", "range_said") if x.get(k)}}
        size = len(records._dumps(x))
        if size > room:
            said = x["said"][:room]
            while said and len(records._dumps({**x, "said": said + "…"})) > room:
                said = said[:len(said) // 2]
            if said:
                out.append({**x, "said": said + "…"})
            more = True
            break
        out.append(x)
        room -= size
    return [*out, {"label": "", "said": CUT_SAID}] if more else out


def _some(xs):
    """The last of xs that BESIDE_BYTES has room for, in their order; the others come as those are dealt with."""
    room, n = BESIDE_BYTES, 0
    for x in reversed(xs):
        room -= len(records._dumps(x)) + 1
        if room < 0:
            break
        n += 1
    return xs[len(xs) - n:]


def _edit(got, x):
    """drawer.js describeEdit: {"id", "said", "n"}, with a date changed as "from" and "to", for the app to write. n: how many
    corrections its undo takes back, those made at once with it too (batchOf)."""
    was, v, act = _dict(x.get("was")), _dict(x.get("value")), x.get("action")
    quoted = lambda t: f"“{cut(line(t), TITLE_MOST) or 'an event'}”"   # noqa: E731
    batch = v.get("batch")
    out = {"id": x.get("id"), "said": "Edited", "n": sum(1 for y in got.edits if _dict(y.get("value")).get("batch") == batch) if batch else 1}
    if act == "rename":
        out["said"] = f"Renamed {quoted(was.get('title'))} to {quoted(v.get('title'))}"
    elif act == "date":
        out.update(said=f"Date of {quoted(was.get('title'))} changed", **{"from": got.times.said(was.get("t")), "to": got.times.said(v["t"][:10] if _day_alone(x) else v.get("t"))})
    elif act == "result_day":
        out.update(said=f"Date of {cut(line(was.get('name')), NAME_MOST) or 'a lab result'} changed", **{"from": (got.times.said(was.get("t")) or "")[:10] or None, "to": (got.times.said(v.get("day")) or "")[:10] or None})
    elif act == "not_stay":
        out["said"] = f"{quoted(was.get('title'))} marked as not a hospital stay"
    elif act == "merge":
        out["said"] = f"{quoted(_dict(x.get('other') or v.get('other')).get('title'))} merged into {quoted(was.get('title'))}"
    elif act == "hide":
        out["said"] = f"Hidden: {quoted(was.get('title'))}"
    elif act == "kind":
        out["said"] = f"{quoted(was.get('title'))} moved to {LABEL.get(v.get('k'), 'another category')}"
    elif act == edits.RULE:
        out["said"] = f"Rule: entries titled {quoted(v.get('title'))} go to {LABEL.get(v.get('k'), 'another category')}"
    return out


def _side(x):
    return " ".join(cut(y, NAME_MOST) for y in (line(x.get("name")), line(plain(x.get("value"))), line(units.said(plain(x.get("unit"))))) if y)


def record(db, pid, uid, eid):
    """One record of the list, in words, or None when it isn't one: {"id", "kind", "kind_said", "title", "under", "flag", "flag_said", "day",
    "at", "end", "lines": [{"label", "said"}], "docs": [{"id", "title"}], "can", "edits", "same", "possible"}.

    lines: as _said gives them; one of a result with its "flag", "flag_said", "range_said" and "place" (0 to 1, the range the
    middle half; null without a low and a high), and in a lab draw its report's name as its "group". at: its time
    ("2026-03-02T08:30"), null for a day alone; end: the last day of one of several.
    docs: its own file and the documents linked to it. can: the corrections it takes ("same": possible has some).
    edits: those made to it, each with the id that undoes it and how many that takes back ({"id", "said", "n"}); same: results of it that also came from
    elsewhere, with the id that shows them apart again; possible: results that may be another's, [{"ref", "said", "day"}].
    Each of these lists as far as BESIDE_BYTES goes."""
    got = _ready(db, pid, uid)
    r = got and got.by_id.get(eid)
    return _record(db, pid, got, r, _doc_list(db, pid)) if r else None


def sound(db, pid, uid, since=None):
    """Builds the page of each record, or of those with a higher event id than since: raises what one can't be built for (phone_try.py)."""
    if got := _ready(db, pid, uid):
        docs = _doc_list(db, pid)
        for i, r in got.by_id.items():
            if since is None or i > since:
                _record(db, pid, got, r, docs)


def _record(db, pid, got, r, listed):
    """record()'s, of the row r. listed: _doc_list's."""
    eid = r["id"]
    e, ids = got.events[eid], [eid, *(x["id"] for x, _ in got.listed.get(eid, ()))]
    made = {}
    for n in range(0, len(ids), records.DETAILS_MAX):
        made.update(json.loads(records.details(db, pid, ids[n:n + records.DETAILS_MAX])[0])["details"])
    end = None if no_day(e.get("end")) else got.times.instant(e.get("end"))
    docs, edited, beside, own, linked = got.beside(listed)
    docs = [_doc(*docs[n]) for n in sorted({*own.get(eid, ()), *(n for i in ids for n in linked.get(i, ()))})]
    same, possible = [], []
    for i in ids:
        d = _dict(made.get(str(i)))
        for x in _list(d.get("same")):
            row = _list(d.get("rows"))[x["row"]:x["row"] + 1]
            name = cut(line(row[0][0] if row else x.get("name")), NAME_MOST) or "Result"
            same.append({"id": x["link"], "said": f"{name}. Also in: {cut(got.named(x.get('imp')), NAME_MOST) or 'another source'}"})
    ids = set(ids)
    for x in (got.possible[n] for n in sorted({n for i in ids for n in beside.get(i, ())})):
        for me, other in ((x["a"], x["b"]), (x["b"], x["a"])):
            if me.get("row") and me["row"][0] in ids:
                possible.append({"ref": x["ref"], "said": f"{_side(me)}. Possibly the same result as {_side(other)}, in: "
                                 f"{cut(got.named(other.get('imp')), NAME_MOST) or 'another source'}", "day": (got.times.said(other.get("t")) or "")[:10] or None})
                break
    can = [] if e.get("synthetic") or not 0 < eid < edits.SYNTH_BASE else ["rename", "date", "hide"]
    at = got.times.said(e["t"])
    beside = {"docs": docs, "edits": [_edit(got, x) for x in edited.get(eid, ())], "same": same, "possible": possible}
    few = {k: _some(xs) for k, xs in beside.items()}
    return {"id": eid, "kind": r["kind"], "kind_said": LABEL[r["k"]], "title": cut(r["title"], TITLE_MOST), "under": cut(got.under(r), UNDER_MOST), **got.flagged(r),
            "day": r["day"], "at": at if at and "T" in at else None, "end": got.times.day(end) if end is not None and end - r["at"] > 86400000 else None,
            "lines": _fitted(_said(got, e, _dict(made.get(str(eid))), made), few != beside), "can": can + (["same"] if possible else []), **few}
