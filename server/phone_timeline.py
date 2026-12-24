"""The phone app's Timeline (routes_phone.py): a profile's records as pages of rows under their months, with the search,
and one record in words. The screens hold no rule: what's listed, in what order, and every sentence is worked out here.

The list is the records page's: not hidden, of a kind that's shown (www/js/core.js visible), newest first (timeline.js
tlListed), a lab draw with its own results' count out of range (tlAbn), its panels as Labs names them. A search finds what
that page's does, a record's own words or its documents' text, all of what was typed in one piece; an accent typed or
not is the same here. tests/test_phone_timeline.py runs the page's own code beside it. A search is logged nowhere.

Times are read as the page reads them (dates.js): one with an offset is an instant, and its day the person's; one without
is their wall clock. Days and times are given as ISO text, for the app to write its way. Texts are plain words: a letter's
or a message's HTML is read for its words alone, so nothing in it is a picture or a way out.
"""
import base64
import datetime
import json
import re
import time

from . import edits, keydocs, labday, ocr, ranges, records, settings, summary, units
from .importers import common
from .plainwords import cut, line, plain

# The kinds of record this version of the app shows: (kind, its name, the events' kinds in it), util-app.js CATS. The
# others have no screen there yet: LATER's are kept and only counted.
SHOWN = (("stay", "Hospital stays", ("stay",)), ("visit", "Visits", ("visit",)), ("contact", "Chart activity", ("contact",)),
         ("lab", "Labs", ("lab",)), ("imaging", "Imaging", ("imaging",)), ("procedure", "Procedures", ("procedure",)),
         ("immunization", "Immunizations", ("immunization",)), ("study", "Reports & studies", ("study",)),
         ("message", "Messages", ("message", "appt_msg", "auto_msg")), ("letter", "Letters & docs", ("letter", "document")),
         ("med", "Medications", ("med", "rx")))
LATER = frozenset(("claim", "exercise", "ecg", "rhythm", "journal", "mood", "cycle"))
KIND_OF = {k: kind for kind, _, ks in SHOWN for k in ks}
LABEL = {"lab": "Lab draw", "imaging": "Imaging", "procedure": "Procedure", "study": "Report / study", "message": "Conversation",
         "appt_msg": "Appointment message", "auto_msg": "Automated message", "letter": "Letter", "document": "Document",
         "stay": "Hospital stay", "visit": "Visit", "contact": "Chart activity", "med": "Medication", "rx": "Pharmacy fill",
         "immunization": "Immunization"}   # util-app.js KIND_LABEL
KIND_WORDS = {"immunization": "immunizations vaccines vaccinations shots"}
KEY_WORDS = {"poa": "power of attorney proxy", "polst": "physician orders", "dnr": "do not resuscitate", "organ": "donor"}
FLAGS = {"H": ("high", "High"), "L": ("low", "Low")}

PAGE = 100                    # rows in one answer
PAGE_BYTES = 180_000          # and what they may come to
RECORD_BYTES = 150_000        # a record's lines
BESIDE_BYTES = 10_000         # and each of its lists beside them
TITLE_MOST, UNDER_MOST = 300, 300   # characters of a row, and of a line's label
NAME_MOST = 100               # and of a name in a sentence
QUERY_MOST = 200
CUT_SAID = "This record is longer than what's shown here."


class BadCursor(ValueError):
    """An `after` that no page of the list gave."""


# ---------------------------------------------------------------- times (dates.js)

_TIME = re.compile(r"(\d{4})(?:-(\d\d)(?:-(\d\d)(?:[T ](.+))?)?)?", re.ASCII)
_EPOCH = datetime.date(1970, 1, 1).toordinal()


class _Times:
    """Times in one person's zone (tz: None for this machine's)."""
    def __init__(self, tz):
        self.tz, self.kept = tz, {}

    def _offset(self, s):
        k = int(s // 900)   # an offset changes on a quarter of an hour
        if k not in self.kept:
            try:
                self.kept[k] = datetime.datetime.fromtimestamp(k * 900, datetime.timezone.utc).astimezone(self.tz).utcoffset().total_seconds()
            except (OverflowError, ValueError, OSError):   # the first or last day there is
                self.kept[k] = 0
        return self.kept[k]

    def at(self, t):
        """zParse: the instant in ms, or None for one that isn't a time. A day alone is its noon, and a 30 February
        2 March, as in a browser."""
        m = _TIME.fullmatch(t) if isinstance(t, str) else None
        if not m:
            return None
        y, mo, d, clock = m.groups()
        try:
            day = datetime.date(int(y), int(mo or 1), 1) + datetime.timedelta(int(d or 1) - 1)
            if not 1 <= int(d or 1) <= 31:
                return None
            x = datetime.datetime.fromisoformat(f"{day}T{clock.upper() if clock else '12:00' if d else '00:00'}")
            if x.tzinfo:
                return round(x.timestamp() * 1000)
            w = x.replace(tzinfo=datetime.timezone.utc).timestamp()
        except (ValueError, OverflowError):
            return None
        return round((w - self._offset(w - self._offset(w))) * 1000)

    def day(self, ms):
        """isoDay"""
        n = int((ms / 1000 + self._offset(ms / 1000)) // 86400) + _EPOCH
        return datetime.date.fromordinal(max(1, min(n, datetime.date.max.toordinal()))).isoformat()

    def said(self, t):
        """A record's time as the app is given it: "2026-03-02", or "2026-03-02T08:30" on the person's clock; None for one
        that isn't a time."""
        ms = self.at(t)
        if ms is None:
            return None
        if len(t) <= 10:
            return self.day(ms)
        s = int(ms / 1000 + self._offset(ms / 1000)) % 86400
        return f"{self.day(ms)}T{s // 3600:02d}:{s // 60 % 60:02d}"


def _list(v):
    return v if isinstance(v, list) else []


def _dict(v):
    return v if isinstance(v, dict) else {}


# ---------------------------------------------------------------- the lab results of a draw

def _value_key(t):
    """drawer.js rowSaid: a value as reported, one number written two ways the same."""
    t = str("" if t is None else t).strip()
    x = common.value_number(t)
    return t if x is None else (ranges.comparator(t), float(x))


def _labs(data, cfg, times):
    """The records' lab series, each result judged by its report's range or the person's own, then in their units
    (store.js storeRecords)."""
    rcfg, out = ranges.config(cfg), []
    for s in _list(data.get("labs")):
        if not isinstance(s, dict) or s.get("watch") or not isinstance(s.get("name"), str):
            continue
        test, unit = units.test_of(s), s["unit"] if isinstance(s.get("unit"), str) else ""
        unlisted, apart, pts = _dict(s.get("unlisted")), _dict(s.get("apart")), []
        for n, p in enumerate(_list(s.get("pts"))):
            at = times.at(p[0]) if isinstance(p, list) and p else None
            if at is not None:
                p = [None if isinstance(x, (int, float)) and not common.finite(x) else x for x in p]   # (a number past the largest)
                raw = p[5] if len(p) > 5 and p[5] not in (None, "") else p[1] if len(p) > 1 else ""
                pts.append({**summary._judged(summary._pt(p), test, unit, rcfg), "at": at, "day": times.day(at), "raw": _value_key(raw),
                            "imp": s.get("imp"), "off": bool(unlisted.get(str(n))), "apart": str(apart.get(str(n)))})
        out.append({"name": s["name"], "panel": s["panel"] if isinstance(s.get("panel"), str) else "", "unit": unit, "uk": s.get("uk"),
                    "imp": s.get("imp"), "pts": pts, "moved": False, "conv": s.get("conv"), "join": s.get("join"),
                    "txt": {at for x in _list(s.get("txt")) if isinstance(x, list) and x and (at := times.at(x[0])) is not None}})
    for s in out:
        if uc := units.choose(s["conv"], cfg.get("units") or {}):
            _convert(s, *uc)
    first = {}
    for s in out:
        if s["pts"]:
            first.setdefault(s["name"], s)
    for s in out:   # in its test's first series' unit (units.js ucJoin)
        to, j = first.get(s["name"]), s["join"]
        if not s["moved"] and isinstance(j, list) and len(j) == 2 and to and to is not s and not to["moved"] and to["unit"] == j[0] \
                and common.finite(j[1]) and j[1] > 0:
            _convert(s, j[0], float(j[1]), 0.0)
    for s in out:
        s["unit"] = units.said(s["unit"]) or ""
    return out


def _convert(s, to, a, b):
    pts = [summary.convert(p, s["unit"], to, a, b) for p in s["pts"]]
    if all(p is not None for p in pts):
        s.update(pts=pts, unit=to, uk=None, moved=True)


def _joined(labs):
    """same.js joinSeries: [(a test's name, its panel, its results)], one that came twice once, with each import it came in
    but those whose reports were hidden by hand."""
    form, by = {s["unit"]: s["uk"] for s in labs if isinstance(s["uk"], str)}, {}
    for s in labs:
        _, _, kept = by.setdefault((s["name"], s["uk"] if isinstance(s["uk"], str) else form.get(s["unit"], s["unit"])), (s["name"], s["panel"], {}))
        for p in s["pts"]:
            q = kept.setdefault((p["t"], p["v"], p["text"], p["lo"], p["hi"], p["flag"], p["edge"], p["rs"], p["apart"]), {**p, "imps": []})
            if not p["off"]:
                q["imps"].append(p["imp"])
    return [(name, panel, list(kept.values())) for name, panel, kept in by.values()]


def _drawn(draws, listed, series, times):
    """util-app.js labDraws: {lab draw's id: [(its test's place in series, the result)]}. A result is the draw's that lists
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
        for k in {(times.day(a), f[0], n) for f in into if (a := times.at(f[1])) is not None for n in f[2] if isinstance(n, str)}:
            fold.setdefault(k, []).append(e["id"])
    for n, (name, panel, pts) in enumerate(series):
        if panel == "Vitals":   # readings at a visit, no draw's
            continue
        for p in pts:
            if not p["imps"]:   # its reports hidden by hand: on no draw
                continue
            of = [fold.get((p["day"], i, name)) or held.get((p["day"], i)) or by.get((p["day"], i)) for i in p["imps"]]
            for i in dict.fromkeys(min(ids, key=lambda i: min(abs(a - p["at"]) for a in near[i])) for ids in of if ids) or by.get(p["day"], ()):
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
    def __init__(self, data, cfg, times):
        self.times, self.labs = times, _labs(data, cfg, times)
        self.nick, self.names = cfg.get("labNicknames") or {}, data.get("labNames")
        self.imports = _dict(data.get("imports"))
        self.edits, self.possible = _list(data.get("edits")), _list(data.get("possible"))
        details = _dict(data.get("details"))
        self.events = {e["id"]: e for e in _list(data.get("events")) if isinstance(e, dict) and isinstance(e.get("id"), int)}
        at = {i: times.at(e.get("t")) for i, e in self.events.items()}
        self.listed = {}   # a lab draw's reports, [(event, its instant)]
        for i, e in self.events.items():
            if e.get("k") == "lab":
                ids = _list(_dict(details.get(str(i))).get("ids"))
                self.listed[i] = [(self.events[x], at[x]) for x in ids if isinstance(x, int) and at.get(x) is not None]
        series = _joined(self.labs)
        self.tests = [[ocr._flat(x) for x in (name, self.nice(name), panel, common.panel_name(panel))] if panel != "Vitals" else []
                      for name, panel, _ in series]   # what a search names a test by (timeline.js tlTestsHit)
        draws = _drawn([(e, at[i]) for i, e in self.events.items() if i in self.listed and at[i] is not None], self.listed, series, times)
        self.rows, self.later = [], sum(1 for x in _list(data.get("journal")) if isinstance(x, dict))
        for i, e in self.events.items():
            k = e.get("k")
            if e.get("hidden") or at[i] is None or not isinstance(k, str):
                continue
            if k in KIND_OF:
                self.rows.append(self._row(e, k, at[i], [(n, series[n][0], p) for n, p in draws.get(i, ())]))
            elif k in LATER:
                self.later += 1
        self.rows.sort(key=_place)
        for x in self.edits:   # a record of a day alone moved to another: a day still, though it's kept as that day's midnight
            if x.get("action") == "date" and _day_alone(x):
                for i in _list(x.get("ids")):
                    if i in self.events and self.events[i].get("t") == x["value"]["t"]:
                        self.events[i]["t"] = x["value"]["t"][:10]
        self.by_id = {r["id"]: r for r in self.rows}

    def nice(self, name):
        return common.display_name(name, self.nick, self.names)

    def named(self, imp):
        """Where a record came from: the name the person gave it, or its importer's."""
        x = _dict(self.imports.get(str(imp)))
        return line(x.get("name")) or line(x.get("label"))

    def _row(self, e, k, at, res):
        title, sub = line(e.get("title")), line(e.get("sub"))
        words = [title, sub, LABEL[k], KIND_WORDS.get(k, "")]
        if key := _dict(e.get("keyDoc")).get("kind"):
            words += ["key document", keydocs.KINDS.get(key, ""), KEY_WORDS.get(key, "")]
        if k == "lab":
            items = self.listed[e["id"]]
            titles, names, times = [line(x.get("title")) for x, _ in items], dict.fromkeys(n for _, n, _ in res), {a for _, a in items}
            words += [*titles, *names, *map(self.nice, names), *(s["name"] for s in self.labs if s["txt"] & times)]
            sub = _panels(sub, titles)
        return {"id": e["id"], "k": k, "kind": KIND_OF[k], "title": title or LABEL[k], "sub": sub, "at": at, "day": self.times.day(at),
                "words": ocr._flat(" ".join(words)), "drawn": bool(res), "flags": [(n, p["flag"]) for n, _, p in res if p["flag"]],
                "abn": e["abn"] if isinstance(e.get("abn"), int) and not isinstance(e.get("abn"), bool) else 0}

    def under(self, r, tests=None):
        """The line under a row's title: how many of a draw's results are out of range (only the tests a search names,
        where it names any), then who, where or what; its kind where it says nothing."""
        flags, n = [], r["abn"]
        if r["k"] == "lab" and (tests or r["drawn"]):
            flags = [f for i, f in r["flags"] if not tests or i in tests]
            n = len(flags)
        out = " · ".join(x for x in (f"{n} {ranges.flagged_words(flags, 'short')}" if n else "", r["sub"]) if x)
        return out or (LABEL[r["k"]] if r["title"] != LABEL[r["k"]] else "")


def _day_alone(x):
    """Whether this edit of a date moved a record that has no time to another day."""
    was, t = _dict(x.get("was")).get("t"), _dict(x.get("value")).get("t")
    return isinstance(was, str) and isinstance(t, str) and len(was) <= 10 and len(t) > 10 and t[10:] == "T00:00:00"


def _place(r):
    """Newest first. A record's own time and id alone, so another that comes, goes or moves changes no place."""
    return -r["at"], r["id"]


def _ready(db, pid, uid):
    cfg, tz = settings.merged(db, pid, uid), summary.time_zone(db, uid)
    stamp = json.dumps([cfg.get(k) for k in ("units", "labNicknames", "ranges", "person")] + [str(tz or time.tzname)], sort_keys=True)
    return records.made(db, pid, ("timeline", uid), stamp, lambda page, ids: _Ready(json.loads(page), cfg, _Times(tz)))


def day_moved(db, pid, uid, eid, t):
    """The time a record is moved to: t as it was given, but a day alone with the time the record has on their clock ("it was
    on the 3rd" says nothing of its hour)."""
    t = (t or "").strip()
    got = _ready(db, pid, uid) if re.fullmatch(r"\d{4}-\d\d-\d\d", t, re.ASCII) else None
    now = got and got.times.said(got.events.get(eid, {}).get("t"))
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


def timeline(db, pid, uid, kind="", q="", after=""):
    """{"groups": [{"month": "2026-12", "rows": [{"id", "kind", "title", "under", "day", "docs"}]}], "next", "counts"}:
    PAGE rows, newest first, under the month each day is in (one that goes on on the next page is there again). next: the
    `after` of the next page, or null. counts: {"all", "kinds": [{"kind", "label", "n"}], "later"}: every row the search
    finds, whatever kind is chosen, and how many records are of LATER's kinds, whatever is searched for. Raises BadCursor,
    and KeyError for a kind that isn't one of SHOWN's."""
    if kind and kind not in {k for k, _, _ in SHOWN}:
        raise KeyError(kind)
    after = _after(after) if after else None
    got = _ready(db, pid, uid)
    if got is None:
        return {"groups": [], "next": None, "counts": {"all": 0, "kinds": [], "later": 0}}
    q = ocr._flat(q[:QUERY_MOST])
    tests = {n for n, words in enumerate(got.tests) if any(q in w for w in words)} if q else set()
    found = _found(db, pid, q) if len(q) >= ocr.MIN_QUERY else frozenset()
    rows, n = [r for r in got.rows if not q or q in r["words"] or r["id"] in found], {}
    for r in rows:
        n[r["kind"]] = n.get(r["kind"], 0) + 1
    have = {r["kind"] for r in got.rows}
    counts = {"all": len(rows), "kinds": [{"kind": k, "label": label, "n": n.get(k, 0)} for k, label, _ in SHOWN if k in have], "later": got.later}
    docs = {}
    for doc, x in _doc_list(db, pid).items():
        for i in x["events"]:
            docs.setdefault(i, []).append(_doc(doc, x))
    rows = [r for r in rows if (not kind or r["kind"] == kind) and (after is None or _place(r) > after)]
    groups, size, last = [], 0, None
    for r in rows[:PAGE]:
        row = {"id": r["id"], "kind": r["kind"], "title": cut(r["title"], TITLE_MOST), "under": cut(got.under(r, tests), UNDER_MOST),
               "day": r["day"], "docs": docs.get(r["id"], [])}
        size += len(records._dumps(row))
        if last and size > PAGE_BYTES:
            break
        if not groups or groups[-1]["month"] != r["day"][:7]:
            groups.append({"month": r["day"][:7], "rows": []})
        groups[-1]["rows"].append(row)
        last = r
    return {"groups": groups, "next": _cursor(last) if last and last is not rows[-1] else None, "counts": counts}


# ---------------------------------------------------------------- one record in words

class _Lines:
    """A record's lines, {"label", "said"}, each fact once; one whose said is a day or a time has "date": true."""
    def __init__(self, times):
        self.times, self.out, self.said = times, [], set()

    def fact(self, label, *values, **more):
        said = "; ".join(dict.fromkeys(x for v in values if (x := plain(v))))
        if said and (label, said) not in self.said:
            self.said.add((label, said))
            self.out.append({"label": label, "said": said, **more})

    def date(self, label, t, **more):
        at = self.times.said(t) if isinstance(t, str) else None
        if at:
            self.out.append({"label": label, "said": at, "date": True, **more})
        else:
            self.fact(label, t, **more)   # as the record words it

    def text(self, label, v, is_html=False, **more):
        if said := plain(v, is_html):
            self.out.append({"label": label, "said": said, **more})


def _dash(t):
    """drawer.js rangeDash: a printed range's two numbers with a dash between them."""
    m = re.fullmatch(r"([\d.,]+)\s*[-–−]\s*([\d.,]+)", t)
    return f"{m[1]}–{m[2]}" if m else t


def _row_result(got, e, d, i, came):
    """drawer.js rowPoint: (the series, the result) a report's row i shows, or None: of its import, on its day, with its value."""
    name = _list(d.get("series"))[i] if i < len(_list(d.get("series"))) else None
    name, (imp, t), value = name if isinstance(name, str) else d["rows"][i][0], came, _value_key(d["rows"][i][1])
    at = got.times.at(t)
    if at is None:
        return None
    day = got.times.day(at)
    for s in got.labs:
        if s["name"] != name or (imp is not None and s["imp"] is not None and s["imp"] != imp):
            continue
        on = [p for p in s["pts"] if p["day"] == day]
        p = next((p for p in on if p["raw"] == value), on[0] if len(on) == 1 else None)
        if p:
            return s, p
    return None


def _results(got, e, d, **more):
    """A report's results: {"label": the test, "said": its value and unit, "flag", "flag_said", "range_said"}, read as Labs
    reads them; one in words, or that's in no series, as its report has it."""
    out, rows, came = [], _list(d.get("rows")), edits.rows_from(e, d)
    for i, row in enumerate(rows):
        if not (isinstance(row, list) and len(row) > 1 and isinstance(row[0], str)):
            continue
        name, value, unit, printed, flag = (*row, *[None] * 5)[:5]
        hit = _row_result(got, e, d, i, came[i])
        series = _list(d.get("series"))
        sn = hit[0]["name"] if hit else series[i] if i < len(series) and isinstance(series[i], str) else name
        own = common._nickname(got.nick, name) if sn != name and common._nickname(got.nick, sn) is None \
            and not any(s["name"] == name for s in got.labs) else None   # (labRowShown)
        printed = plain(printed)
        if hit:
            s, p = hit
            said, flag = f"{summary.value_text(p)} {s['unit']}", p["flag"]
            words = summary.range_words(p["lo"], p["hi"], p["edge"], labday.stored)
            words = words + (" (range from settings)" if words and p["rs"] == ranges.SOURCE else "") or _dash(printed)
        else:
            said = f"{plain(value)} {units.said(unit) if isinstance(unit, str) else ''}"
            flag, words = ranges.read_flag(flag, None, None, None), _dash(printed)
        f = FLAGS.get(flag[:1].upper(), ("flagged", "Flagged")) if flag else (None, None)
        out.append({"label": line(own or got.nice(sn)), "said": plain(said), "flag": f[0], "flag_said": f[1],
                    "range_said": f"Range {words}" if words else None, **more})
    return out


def _report(got, lines, e, d, **more):
    """A report's results, then its texts and comments (drawer.js resultBody)."""
    lines.out += _results(got, e, d, **more)
    for x in _list(d.get("report")):
        if isinstance(x, list) and len(x) > 1 and isinstance(x[0], str):
            lines.text("Report" if x[0] == "combinedRTFNarrativeImpression" else x[0][:1].upper() + x[0][1:], x[1], bool(len(x) > 2 and x[2]), **more)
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
                lines.text(plain(m.get("from")) or "Message", m.get("body"), **({"at": at} if at else {}))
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
            date("Discharged", e.get("end"))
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
    return " ".join(cut(y, NAME_MOST) for y in (line(x.get("name")), plain(x.get("value")), units.said(plain(x.get("unit")))) if y)


def record(db, pid, uid, eid):
    """One record of the list, in words, or None when it isn't one: {"id", "kind", "kind_said", "title", "under", "day", "at",
    "end", "lines": [{"label", "said"}], "docs": [{"id", "title"}], "can", "edits", "same", "possible"}.

    lines: as _said gives them; one of a result with its "flag", "flag_said" and "range_said", and in a lab draw its report's
    name as its "group". at: its time ("2026-03-02T08:30"), null for a day alone; end: the last day of one of several.
    docs: its own file and the documents linked to it. can: the corrections it takes ("same": possible has some).
    edits: those made to it, each with the id that undoes it and how many that takes back ({"id", "said", "n"}); same: results of it that also came from
    elsewhere, with the id that shows them apart again; possible: results that may be another's, [{"ref", "said", "day"}].
    Each of these lists as far as BESIDE_BYTES goes."""
    got = _ready(db, pid, uid)
    r = got and got.by_id.get(eid)
    if not r:
        return None
    e, ids = got.events[eid], [eid, *(x["id"] for x, _ in got.listed.get(eid, ()))]
    made = {}
    for n in range(0, len(ids), records.DETAILS_MAX):
        made.update(json.loads(records.details(db, pid, ids[n:n + records.DETAILS_MAX])[0])["details"])
    end = got.times.at(e.get("end"))
    docs = [_doc(doc, x) for doc, x in _doc_list(db, pid).items()
            if eid in x["events"] or any(y.get("type") == "event" and y.get("id") in ids for y in x.get("links") or ())]
    same, possible = [], []
    for i in ids:
        d = _dict(made.get(str(i)))
        for x in _list(d.get("same")):
            row = _list(d.get("rows"))[x["row"]:x["row"] + 1]
            name = cut(line(row[0][0] if row else x.get("name")), NAME_MOST) or "Result"
            same.append({"id": x["link"], "said": f"{name}: the same result also came from {cut(got.named(x.get('imp')), NAME_MOST) or 'another source'}"})
    for x in got.possible:
        for me, other in ((x["a"], x["b"]), (x["b"], x["a"])):
            if me.get("row") and me["row"][0] in ids:
                possible.append({"ref": x["ref"], "said": f"{_side(me)}: possibly the same result as {_side(other)}, from "
                                 f"{cut(got.named(other.get('imp')), NAME_MOST) or 'another source'}", "day": (got.times.said(other.get("t")) or "")[:10] or None})
                break
    can = [] if e.get("synthetic") or not 0 < eid < edits.SYNTH_BASE else ["rename", "date", "hide"]
    at = got.times.said(e["t"])
    beside = {"docs": docs, "edits": [_edit(got, x) for x in got.edits if eid in _list(x.get("ids"))], "same": same, "possible": possible}
    few = {k: _some(xs) for k, xs in beside.items()}
    return {"id": eid, "kind": r["kind"], "kind_said": LABEL[r["k"]], "title": cut(r["title"], TITLE_MOST), "under": cut(got.under(r), UNDER_MOST), "day": r["day"],
            "at": at if "T" in at else None, "end": got.times.day(end) if end is not None and end - r["at"] > 86400000 else None,
            "lines": _fitted(_said(got, e, _dict(made.get(str(eid))), made), few != beside), "can": can + (["same"] if possible else []), **few}
