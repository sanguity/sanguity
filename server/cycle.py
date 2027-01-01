"""Menstrual cycle tracking from the phone apps, opt-in (#183): which records are read, what the watch receiver keeps
of them, and what the page is given. Standard library only: watch/receiver.py imports it, and so does the app
(server/routes_cycle.py, which has the setting, the reading and the deletion).

Privacy first. This is among the most sensitive data a person has, so:
  - It is off for every profile until one of its owners turns it on (Sources → Phone and watch). While it is off the
    receiver takes every cycle record out of an upload before the upload is archived (keep()), so it is never stored
    anywhere: not in the receiver's database, not in its raw/ archive of uploads, not in any summary.
  - Sexual activity (Health Connect's SexualActivityRecord, HealthKit's HKCategoryTypeIdentifierSexualActivity) is
    taken out of every upload, on or off, and never kept: nothing Sanguity shows needs it, it says more about a
    person than anything else the phone sends, and a record that isn't kept can't be leaked, subpoenaed or shown to
    the wrong person.
  - Basal body temperature is cycle data too (it is how temperature-based cycle tracking works): it is taken out
    while tracking is off, and while it is on it stays in the archived uploads only (nothing shows it yet).
  - What is kept is in the receiver's own database, sealed with the app's key like the rest of it (watch/receiver.py),
    and in its own summary file, cycle.json beside daily.json, sealed the same way. It is never in daily.json, so
    nothing that reads the watch summary (the Body and activity tab, share links, the export's watch/daily.json, the
    visit summary) can carry it by accident. The app's database never holds the records: only the setting.
  - Only owners and editors see it; viewers don't, and aren't told it exists. It is never in a share link; it is in
    the export and the visit summary only when ticked at the time, each time.
  - The words describe what was recorded ("Flow recorded on 4 days", "Ovulation test: positive"); nothing here
    predicts a period, a fertile window or ovulation, or says what a record means.

Record types (both apps' payloads are worked out from the receiver's existing patterns; neither app documents these
types for us, so the field names below are assumptions, and anything unexpected is skipped rather than guessed):
  Health Connect, via Life Dashboard: a list per record type, under the type's name in snake case, each
  entry with "uuid", "time" (an instant, ISO 8601) and "source", like its other samples; deletions in
  "deleted_records" with that type name. Values are Health Connect's own constants, as numbers or their names:
    menstruation_flow        {"flow": 0 unknown, 1 light, 2 medium, 3 heavy}
    menstruation_period      {"start_time", "end_time"}, like sleep and exercise sessions (a period as the person
                             logged it)
    ovulation_test           {"result": 0 inconclusive, 1 positive, 2 high, 3 negative}
    cervical_mucus           {"appearance": 1 dry, 2 sticky, 3 creamy, 4 watery, 5 egg white, 6 unusual;
                              "sensation": 1 light, 2 medium, 3 heavy}
    intermenstrual_bleeding  (nothing but its time): spotting
    sexual_activity          never kept (above)
  Health Auto Export also sends a list "cycleTracking" ({"start", "end", "name", "value", "isCycleStart"}) and
  "symptoms" entries that may say "cycleStart"; nothing reads either, and strip takes out of them what isn't kept.
  Apple Health, via Health Auto Export (#148): a metric per type in "data.metrics", named in snake case like its other
  metrics ("menstrual_flow", "ovulation_test_result", "cervical_mucus_quality", "intermenstrual_bleeding",
  "sexual_activity"; HealthKit's own identifiers, HKCategoryTypeIdentifierMenstrualFlow and so on, are read too), each
  row {"date" (or "startDate"), "value" (or "qty"), "source"}. A value is HealthKit's word ("Medium", "LH surge",
  "HKCategoryValueCervicalMucusQualityEggWhite") or its number:
    menstrual_flow           1 unspecified, 2 light, 3 medium, 4 heavy, 5 none; a row marked as a cycle's start
                             ("isCycleStart", HealthKit's HKMenstrualCycleStart) starts a new run of days
    ovulation_test_result    1 negative, 2 positive (LH surge), 3 inconclusive (indeterminate), 4 high (estrogen surge)
    cervical_mucus_quality   1 dry, 2 sticky, 3 creamy, 4 watery, 5 egg white
    intermenstrual_bleeding  spotting
HealthKit has no period record: a period is the days with flow, as Health Connect's flow records are when no period
was logged. Each record's day is its own local date (Health Connect's in the upload's time zone, Health Auto Export's
in the offset written with it). A flow of "none" is a day logged as no flow, and isn't shown. Symptoms (cramps and
the like) aren't read. An uploaded Apple Health export.xml's are read (#223, server/importers/apple_health.py, with
from_hae) only for a profile with tracking on (cycle_tracking.is_on), and kept apart from its records and its watch
summary (cycle_tracking.save_imported); its upload is kept as it came.

What the page gets (view()): spans, each a period as logged in Health Connect, or a run of consecutive days with flow
recorded outside any logged period, with each day's flow; and marks: ovulation tests, cervical mucus and spotting,
each on its day. On a day both apps sent flow, Health Connect's is the day's, as for the other metrics; the same mark
from both apps is shown once. One source's "none" never takes away flow another's record of that day has, and of
two sources' flows in one app the heaviest is the day's. A period two apps logged with different dates is one entry that
says each app's own dates (_together).

Which app (#1966): the table's app is "hae" for Health Auto Export's, else which Life Dashboard Protocol sender's
(watch/receiver.py ld_app): "hc" for the Android app's (and one from before #1966 whose sender isn't known), IPHONE for
an iPhone's (those from before too: from_before), another sender's own source for another's. cycle.json says it as the receiver's vitals do (app_name):
Health Connect, Apple Health (Health Auto Export's and an iPhone's), "Another app: <its source>"; a record from an
iPhone or another sender also says "via": "ldp", so it's shown first on a day as when it was kept as Health Connect's.
"""
import functools, hashlib, json, re
from datetime import date, datetime, timedelta, timezone
from . import crypto

APP = {"hc": "Health Connect", "hae": "Apple Health"}
IPHONE = "healthkit_ios"   # (#1966) an iPhone's records' app (watch/receiver.py's IOS): Apple Health's
LDP = "ldp"   # (#1966) a record's "via" in cycle.json: sent over the Life Dashboard Protocol, by an iPhone or another

# ---------------------------------------------------------------- which records are cycle records
HC = {"menstruation_flow": "flow", "menstruation_period": "period", "ovulation_test": "ovulation",
      "cervical_mucus": "mucus", "intermenstrual_bleeding": "spotting"}
HC_NEVER = {"sexual_activity"}                 # never kept, on or off
HC_ALSO = {"basal_body_temperature"}           # cycle data the receiver doesn't show: off, it isn't kept either
HAE = {"menstrual_flow": "flow", "menstruation": "flow", "menstruation_flow": "flow",
       "ovulation_test_result": "ovulation", "ovulation_test": "ovulation",
       "cervical_mucus_quality": "mucus", "cervical_mucus": "mucus",
       "intermenstrual_bleeding": "spotting", "spotting": "spotting",
       "hkcategorytypeidentifiermenstrualflow": "flow", "hkcategorytypeidentifierovulationtestresult": "ovulation",
       "hkcategorytypeidentifiercervicalmucusquality": "mucus",
       "hkcategorytypeidentifierintermenstrualbleeding": "spotting"}
HAE_NEVER = {"sexual_activity", "hkcategorytypeidentifiersexualactivity"}
# (#1239.5) HealthKit's other reproductive-health records, by its identifiers and Health Auto Export's names (worked
# out from its other metrics' names: HealthKit's words in snake case, unchecked against the app): pregnancy and its
# tests, contraceptive, progesterone tests, lactation, and the cycle-deviation notices. Nothing reads them; off,
# they aren't kept either.
REPRODUCTIVE = ("pregnancy", "pregnancy_test_result", "contraceptive", "lactation", "progesterone_test_result",
                "irregular_menstrual_cycles", "infrequent_menstrual_cycles", "prolonged_menstrual_periods",
                "persistent_intermenstrual_bleeding", "bleeding_during_pregnancy", "bleeding_after_pregnancy")
HAE_ALSO = {"basal_body_temperature", "hkquantitytypeidentifierbasalbodytemperature"} | set(REPRODUCTIVE) | \
    {"hkcategorytypeidentifier" + n.replace("_", "") for n in REPRODUCTIVE}
# names Health Auto Export shows for some of them, beside those above
SHOWN = ("Infrequent Menstrual Cycle", "Prolonged Menstrual Period", "Persistent Menstrual Bleeding")
# a key that marks a record as a cycle's start
START = ("isCycleStart", "is_cycle_start", "cycleStart", "HKMenstrualCycleStart", "menstrualCycleStart")


def _plain(name):
    """A name as strip compares it: its letters and digits, lower-cased."""
    return (_plain_kept if len(name) <= 64 else _plain_kept.__wrapped__)(name)   # (a file's odd long keys aren't held)


@functools.lru_cache(maxsize=1024)
def _plain_kept(name):
    return "".join(c for c in name.lower() if c.isalnum())


def _listed(names):
    return {_plain(n) for n in names}


_NEVER = _listed(HAE_NEVER | HC_NEVER)   # what strip takes out, on or off
_OFF = _NEVER | _listed(set(HAE) | HAE_ALSO | set(HC) | HC_ALSO | set(SHOWN))   # ... and while tracking is off
_MARKS = _listed(START)
# what strip takes out, as the receiver marks an archive cleaned: one cleaned of less is cleaned again once
LEFT_OUT = hashlib.sha256(",".join(sorted(_OFF | _MARKS | {"cycletracking", "symptoms"})).encode()).hexdigest()[:16]

LABEL = {"flow": "Flow", "period": "Period", "ovulation": "Ovulation test", "mucus": "Cervical mucus",
         "spotting": "Spotting"}

# values: Health Connect's numbers, HealthKit's numbers, and the words either may send
FLOW = {"hc": {0: "unspecified", 1: "light", 2: "medium", 3: "heavy"},
        "hae": {1: "unspecified", 2: "light", 3: "medium", 4: "heavy", 5: "none"}}
FLOW_WORDS = {"light": "light", "medium": "medium", "heavy": "heavy", "unspecified": "unspecified",
              "unknown": "unspecified", "none": "none", "noflow": "none"}
OVULATION = {"hc": {0: "inconclusive", 1: "positive", 2: "high", 3: "negative"},
             "hae": {1: "negative", 2: "positive", 3: "inconclusive", 4: "high"}}
OVULATION_WORDS = {"positive": "positive", "negative": "negative", "high": "high", "inconclusive": "inconclusive",
                   "indeterminate": "inconclusive", "luteinizinghormonesurge": "positive", "lhsurge": "positive",
                   "estrogensurge": "high"}
MUCUS = {"hc": {1: "dry", 2: "sticky", 3: "creamy", 4: "watery", 5: "egg white", 6: "unusual"},
         "hae": {1: "dry", 2: "sticky", 3: "creamy", 4: "watery", 5: "egg white"}}
MUCUS_WORDS = {"dry": "dry", "sticky": "sticky", "creamy": "creamy", "watery": "watery", "eggwhite": "egg white",
               "unusual": "unusual"}
SENSATION = {1: "light", 2: "medium", 3: "heavy"}
SENSATION_WORDS = {"light": "light", "medium": "medium", "heavy": "heavy"}
PREFIXES = ("hkcategoryvaluemenstrualflow", "hkcategoryvalueovulationtestresult", "hkcategoryvaluecervicalmucusquality",
            "flow", "result", "appearance", "sensation")

TABLE = """CREATE TABLE IF NOT EXISTS cycle(app TEXT, kind TEXT, id TEXT, src TEXT, day TEXT, end_day TEXT, v TEXT,
    v2 TEXT, PRIMARY KEY(app, kind, id)) WITHOUT ROWID;"""


def hae_name(name):
    """A Health Auto Export metric's name as the tables above spell it: lower case, words joined by _."""
    s = str(name or "").strip().lower()
    return s if s.startswith("hk") else "_".join(s.replace("-", " ").split())


def _value(v, numbers, words, app):
    """A value as its word, from a number (that app's) or a word; None when it's neither."""
    if isinstance(v, bool) or v is None:
        return None
    if isinstance(v, (int, float)) and v == int(v):
        return numbers[app].get(int(v)) if isinstance(numbers, dict) and app in numbers else numbers.get(int(v))
    w = re.sub(r"[^a-z0-9]", "", str(v).lower())
    if w.isdigit():
        return _value(int(w), numbers, words, app)
    for p in PREFIXES:
        if w.startswith(p) and w != p:
            w = w[len(p):]
            break
    return words.get(w)


def _parse(kind, r, app):
    """(value, detail) of one record, or None when it can't be read. detail: cervical mucus's sensation, or "start"
    for flow marked as a cycle's start."""
    if kind == "flow":
        v = _value(r.get("flow", r.get("value", r.get("qty"))), FLOW, FLOW_WORDS, app)
        start = any(r.get(k) in (True, 1, "1", "true", "yes", "Yes") for k in START)
        return (v, "start" if start else None) if v else None
    if kind == "ovulation":
        v = _value(r.get("result", r.get("value", r.get("qty"))), OVULATION, OVULATION_WORDS, app)
        return (v, None) if v else None
    if kind == "mucus":
        v = _value(r.get("appearance", r.get("value", r.get("qty"))), MUCUS, MUCUS_WORDS, app)
        s = _value(r.get("sensation"), SENSATION, SENSATION_WORDS, app)
        return (v, s) if v or s else None
    return (None, None)   # spotting: its day is all it says


def _instant(s):
    """A record's time, or None: unreadable, or in year 1 or 9999, which its offset can carry past the calendar's ends
    (#1486)."""
    if not isinstance(s, str):
        return None
    try:
        t = datetime.fromisoformat(s.replace("Z", "+00:00"))
    except ValueError:
        return None
    if t.year in (1, 9999):
        return None
    return t if t.tzinfo else t.replace(tzinfo=timezone.utc)


def _put(c, app, kind, rid, src, day, end, v, v2):
    c.execute("INSERT OR REPLACE INTO cycle VALUES(?,?,?,?,?,?,?,?)", (app, kind, str(rid), src, day, end, v, v2))


# ---------------------------------------------------------------- the receiver: leaving out, then keeping
def strip(p, on):
    """Take out of an upload (a parsed payload, changed in place) what isn't kept, at its top level and under "data":
    sexual activity always (a key, a metric, a symptom, a "cycleTracking" entry or a deletion of that name), and while
    tracking is off (on False, or None when it isn't known) every cycle record too, by those names, "cycleTracking"
    whole, and the marks of a cycle's start on symptoms and metric rows. On, the rest of "cycleTracking" stays as sent:
    nothing reads it yet. Names are compared by their letters and digits alone, lower-cased. Returns how many keys,
    entries and marks went: over 0 whenever the payload changed."""
    if not isinstance(p, dict):
        return 0
    new, n = _cut(p, on)
    if n:
        p.clear()
        p.update(new)
    return n


def _cut(p, on):
    """(p as strip leaves it, how many went), p itself left as it is."""
    new, n = _cut_object(p, on)
    if isinstance(new.get("data"), dict):
        new["data"], more = _cut_object(new["data"], on)
        n += more
    return new, n


def _cut_object(o, on):
    """_cut of one object of an upload's: the payload itself, or its "data"."""
    out, n = {}, 0
    for key, value in o.items():
        name = _plain(key)
        # "cycleTracking" goes whole while tracking is off, whatever it holds
        if (not on or _named(value, "name", on)) if name == "cycletracking" else _goes(name, on):
            n += 1
            continue
        more = 0
        if name == "metrics":
            value, more = _cut_metrics(value, on)
        elif name in ("cycletracking", "symptoms", "deletedrecords") and isinstance(value, list):
            field = "type" if name == "deletedrecords" else "name"
            kept = [x for x in value if not _named(x, field, on)]
            more = len(value) - len(kept)
            if name == "symptoms" and not on:
                unmarked = [_unmark(x) for x in kept]
                kept = [x for x, _ in unmarked]
                more += sum(c for _, c in unmarked)
            if more:
                value = kept
        out[key] = value
        n += more
    return out, n


def _goes(name, on):
    """Whether what has this plain name is taken out of an upload."""
    return name in (_NEVER if on else _OFF)


def _named(item, field, on):
    """Whether an object's text under field is the name of something taken out."""
    return isinstance(item, dict) and isinstance(item.get(field), str) and _goes(_plain(item[field]), on)


def _cut_metrics(metrics, on):
    """_cut of "metrics": a list of objects with a "name", or an object keyed by name."""
    if isinstance(metrics, list):
        kept = [(None, m) for m in metrics if not _named(m, "name", on)]
    elif isinstance(metrics, dict):
        kept = [(k, m) for k, m in metrics.items() if not _goes(_plain(k), on)]
    else:
        return metrics, 0
    n = len(metrics) - len(kept)
    if not on:
        unmarked = [(k, _unmark_metric(m)) for k, m in kept]
        kept = [(k, m) for k, (m, _) in unmarked]
        n += sum(c for _, (_, c) in unmarked)
    if not n:
        return metrics, 0
    return ([m for _, m in kept] if isinstance(metrics, list) else dict(kept)), n


def _unmark(item):
    """(item without a cycle's start marks, how many there were)."""
    if not isinstance(item, dict) or not any(_plain(k) in _MARKS for k in item):
        return item, 0
    kept = {k: v for k, v in item.items() if _plain(k) not in _MARKS}
    return kept, len(item) - len(kept)


def _unmark_metric(metric):
    """_unmark of a metric and its rows: the metric an object with its rows under "data", or the rows themselves."""
    metric, n = _unmark(metric)
    rows = metric.get("data") if isinstance(metric, dict) else metric
    if isinstance(rows, list):
        unmarked = [_unmark(r) for r in rows]
        if more := sum(c for _, c in unmarked):
            rows = [r for r, _ in unmarked]
            metric = {**metric, "data": rows} if isinstance(metric, dict) else rows
            n += more
    return metric, n


def keep(body, on):
    """An upload's bytes as the receiver may archive and fold them in: unchanged when there's nothing to take out
    (the same object), else the payload written again without it. One that repeats a key is written again too: what was
    read is the last of them, and the bytes as sent hold them all."""
    repeated = []

    def once(pairs):
        d = dict(pairs)
        if len(d) != len(pairs):
            repeated.append(True)
        return d
    p = json.loads(body, object_pairs_hook=once)
    if not strip(p, on) and not repeated:
        return body
    return crypto.utf8(json.dumps(p, separators=(",", ":"), ensure_ascii=False))   # (#1892)


def holds(p):
    """Whether strip(p, False) would take anything out of an upload (a parsed payload, left as it is): a cycle record
    or a deletion of one, a cycle's start mark, basal temperature, sexual activity."""
    return isinstance(p, dict) and _cut(p, False)[1] > 0


def has_any(p):
    """Whether an upload holds a cycle record (or a deletion of one)."""
    if not isinstance(p, dict):
        return False
    d = p.get("data")
    if isinstance(d, dict) and isinstance(d.get("metrics"), list):
        return any(isinstance(m, dict) and hae_name(m.get("name")) in HAE for m in d["metrics"])
    return any(p.get(k) for k in HC) or any(isinstance(x, dict) and _type(x) in HC for x in _deletions(p))


def _deletions(p):
    """An upload's deleted_records when it's a list, else none (#1479)."""
    d = p.get("deleted_records")
    return d if isinstance(d, list) else []


def _type(d):
    """A deleted record's type when it's a word, else None (a list can't be looked up)."""
    return d.get("type") if isinstance(d.get("type"), str) else None


def _replaced(c, kind, r):
    """(#1966) An iPhone's record is kept as its own: its copy from before, kept as "hc", goes, as server/glucose.py
    _replaced does it (never for another sender's, nor one without a uuid)."""
    if r.get("uuid"):
        c.execute("DELETE FROM cycle WHERE app='hc' AND kind=? AND id=? AND src=?", (kind, str(r["uuid"]), str(r.get("source") or "")))


def from_before(c, p):
    """(#1966) An iPhone's upload's records that a version from before kept as "hc" are made the iPhone's; one it has as
    its own too is the newer, and stays. No record is added. One sent without a uuid goes by its source, kind and time,
    the id from_health_connect keeps it under."""
    for key, kind in HC.items():
        for r in p.get(key) or []:
            if not isinstance(r, dict):
                continue
            at = r.get("start_time" if kind == "period" else "time")
            if r.get("uuid") or at:
                c.execute(f"UPDATE OR IGNORE cycle SET app='{IPHONE}' WHERE app='hc' AND kind=? AND id=? AND src=?",
                          (kind, str(r.get("uuid") or f"{kind}@{at}"), str(r.get("source") or "")))
                _replaced(c, kind, r)


def from_health_connect(c, p, tz, app="hc"):
    """Fold a Life Dashboard upload's cycle records in (tz: the upload's zone, for each record's day; app: its sender's
    key, see the docstring). Returns how many were kept. A deletion takes the record out whichever sender sent it, as
    the receiver's other samples' do; never Health Auto Export's."""
    n = 0
    day = lambda t: t.astimezone(tz).date().isoformat()
    for key, kind in HC.items():
        for r in p.get(key) or []:
            if not isinstance(r, dict):
                continue
            src = str(r.get("source") or "")
            if kind == "period":
                s, e = _instant(r.get("start_time")), _instant(r.get("end_time"))
                if s is None or e is None or e < s or e - s > timedelta(days=31):
                    continue
                last = e - timedelta(microseconds=1) if e > s else e   # an end at midnight is the day before's
                _put(c, app, kind, r.get("uuid") or f"period@{r['start_time']}", src, day(s), day(last), None, None)
            else:
                t, got = _instant(r.get("time")), _parse(kind, r, "hc")
                if t is None or got is None:
                    continue
                _put(c, app, kind, r.get("uuid") or f"{kind}@{r['time']}", src, day(t), None, *got)
            if app == IPHONE:
                _replaced(c, kind, r)
            n += 1
    for d in p.get("deleted_records") or []:
        if isinstance(d, dict) and _type(d) in HC and d.get("uuid"):
            c.execute("DELETE FROM cycle WHERE app != 'hae' AND kind=? AND id=?", (HC[d["type"]], str(d["uuid"])))
    return n


def from_hae(c, m, when):
    """Fold a Health Auto Export cycle metric in (when: the receiver's reading of its dates, an aware datetime in the
    record's own offset). Returns how many were kept. A row sent again (the same source and time) replaces itself."""
    kind, n = HAE.get(hae_name(m.get("name"))), 0
    if not kind:
        return 0
    for r in m.get("data") or []:
        if not isinstance(r, dict):
            continue
        t = when(r.get("date")) or when(r.get("startDate"))
        got = _parse(kind, r, "hae")
        if t is None or got is None:
            continue
        src = str(r.get("source") or "")
        _put(c, "hae", kind, f"{src}|{t.isoformat()}", src, t.date().isoformat(), None, *got)
        n += 1
    return n


def app_name(key):
    """(#1966) A record's app as cycle.json says it, from the table's key: as watch/receiver.py app_name says a home
    reading's, Health Connect, Apple Health (an iPhone's too), or another sender's, "Another app: <its source>"."""
    return APP[key] if key in APP else APP["hae"] if key == IPHONE else f"Another app: {key}" if key else "Another app"


def records(con):
    """Every cycle record kept, for cycle.json: [{kind, day, end?, value?, detail?, app, source, via?}], by day."""
    out = []
    for app, kind, src, day, end, v, v2 in con.execute(
            "SELECT app, kind, src, day, end_day, v, v2 FROM cycle ORDER BY day, kind, app, src, id"):
        r = {"kind": kind, "day": day, "app": app_name(app)}
        if end:
            r["end"] = end
        if v:
            r["value"] = v
        if v2:
            r["detail"] = v2
        if src:
            r["source"] = src
        if app not in APP:   # (#1966) an iPhone's or another sender's: shown first on a day, as the Android app's
            r["via"] = LDP
        out.append(r)
    return out


# ---------------------------------------------------------------- what the page is given
def _d(s):
    try:
        return date.fromisoformat(str(s)[:10])
    except ValueError:
        return None


HEAVY = {"unspecified": 1, "light": 2, "medium": 3, "heavy": 4}   # a day's flows, the heaviest last


def _names(names):
    """Apps' names once each, Health Connect's and Apple Health's first: "Health Connect and Apple Health"."""
    names = sorted(dict.fromkeys(n for n in names if n and isinstance(n, str)), key=lambda n: (n != APP["hc"], n != APP["hae"]))
    return ", ".join(names[:-1]) + " and " + names[-1] if len(names) > 1 else "".join(names)


def _together(periods):
    """Logged periods (view()'s spans), those that are one period logged in two apps or more with different dates made one
    entry: its "from" and "to" the first of them's, its "periods" each app's own [{from, to, app, source}], no dates or
    length made from both. Only where each app has one of them and each shares more than an end day with every other:
    any others stay as logged."""
    def one(g):   # by first day: whether each has the last one's first day before its own last, and no app has two
        sources = {}
        for p in g:
            sources.setdefault(p["app"], []).append(p["source"])
        return all(g[-1]["from"] < p["to"] for p in g[:-1]) and all(
            len(xs) == 1 or all(xs) and len(set(xs)) == len(xs) for xs in sources.values())
    groups, end = [], None   # those that overlap, one another's or through others, together; end: the last day of the last group's
    for p in sorted(periods, key=lambda p: (p["from"], p["to"])):
        if groups and p["from"] < end:
            groups[-1].append(p)
            end = max(end, p["to"])
        else:   # (they come by first day: none after it reaches an earlier group either)
            groups.append([p])
            end = p["to"]
    out = []
    for g in groups:
        if len(g) == 1 or not one(g):
            out += g
            continue
        out.append({**g[0], "app": _names(p["app"] for p in g) or None, "source": _names(p["source"] for p in g) or None,
                    "periods": [{k: p[k] for k in ("from", "to", "app", "source") if p[k]} for p in g]})
    return out


def _day_flow(rs, ldp):
    """A day's flow record of rs, all that day's, a Life Dashboard Protocol sender's first: each app's source's own (its
    first, or the one marked as a cycle's start), then between sources Health Connect's (#1966: an iPhone's or another
    sender's, as it), any over a "none", and of one app's sources the heaviest. A start marked by any is the day's."""
    own = {}
    for r in rs:
        k = (r.get("app"), r.get("source") or "")
        if k not in own or r.get("detail") == "start":
            own[k] = r
    best = None
    for r in own.values():
        if best is None or best.get("value") == "none":
            best = r
        elif r.get("app") == best.get("app") and ldp(r) == ldp(best) and HEAVY.get(r.get("value"), 0) > HEAVY.get(best.get("value"), 0):
            best = r
    return {**best, "detail": "start"} if any(r.get("detail") == "start" for r in own.values()) else best


def view(recs):
    """{"spans": [{from, to, logged, flow: [[day, value]], app, source, periods?}], "marks": [{kind, day, value?, detail?, app,
    source?}]} from cycle.json's records (see the docstring). Only what was recorded: no day is added or guessed."""
    recs = [r for r in recs or [] if isinstance(r, dict) and r.get("kind") in LABEL and _d(r.get("day"))]
    ldp = lambda r: r.get("app") == APP["hc"] or r.get("via") == LDP   # (#1966) any Life Dashboard Protocol sender's
    hc_first = lambda r: (r["day"], not ldp(r), r.get("source") or "")
    periods, seen = [], set()
    for r in sorted((r for r in recs if r["kind"] == "period" and _d(r.get("end") or r["day"])), key=hc_first):
        a, b = r["day"], max(r["day"], r.get("end") or r["day"])
        if (a, b) not in seen:
            seen.add((a, b))
            periods.append({"from": a, "to": b, "logged": True, "flow": [], "app": r.get("app"), "source": r.get("source")})
    periods = _together(periods)
    days = {}
    for r in sorted((r for r in recs if r["kind"] == "flow"), key=hc_first):
        days.setdefault(r["day"], []).append(r)
    flows = {day: _day_flow(rs, ldp) for day, rs in days.items()}
    runs, apps, last = [], [], None   # apps: each run's apps' names (#1966)
    for day in sorted(flows):
        r = flows[day]
        if r.get("value") == "none":
            continue
        inside = next((p for p in periods if any(x["from"] <= day <= x["to"] for x in p.get("periods") or [p])), None)
        if inside:
            inside["flow"].append([day, r["value"]])
            continue
        d = _d(day)
        if runs and last is not None and d - last == timedelta(days=1) and r.get("detail") != "start":
            runs[-1]["to"] = day
            runs[-1]["flow"].append([day, r["value"]])
            apps[-1].append(r.get("app"))
        else:
            runs.append({"from": day, "to": day, "logged": False, "flow": [[day, r["value"]]], "app": r.get("app"), "source": r.get("source")})
            apps.append([r.get("app")])
        last = d
    for run, names in zip(runs, apps):   # a run from two apps or more names each: Health Connect's, Apple Health's, others'
        run["app"] = _names(names) or run["app"]
    marks, seen = [], set()
    for r in sorted((r for r in recs if r["kind"] in ("ovulation", "mucus", "spotting")), key=hc_first):
        k = (r["kind"], r["day"], r.get("value"), r.get("detail"))
        if k in seen:
            continue
        seen.add(k)
        marks.append({x: r[x] for x in ("kind", "day", "value", "detail", "app", "source") if r.get(x)})
    spans = sorted(periods + runs, key=lambda s: (s["from"], s["to"]))
    for s in spans:
        if not s["source"]:
            del s["source"]
    return {"spans": spans, "marks": sorted(marks, key=lambda m: (m["day"], m["kind"]))}


def words(span, day=str):
    """A span's title and line in plain words: what was recorded, never what it means. day: how a "YYYY-MM-DD" is written."""
    a, b = _d(span["from"]), _d(span["to"])
    days = (b - a).days + 1
    if span.get("periods"):   # logged in each app with its own dates: no length is said, as they don't agree on one
        when = lambda p: f"from {day(p['from'][:10])} to {day(p['to'][:10])}" if p["from"][:10] != p["to"][:10] else f"on {day(p['from'][:10])}"
        said = [f"{when(p)} in {p.get('app') or 'a phone app'}" + (f" ({p['source']})" if p.get("source") else "")
                for p in span["periods"]]
        title = "Period, with different dates in each app"
        line = "Logged as a period " + ", ".join(said[:-1]) + " and " + said[-1]
    elif span.get("logged"):
        title = f"Period, {days} day{'s' if days != 1 else ''}"
        line = f"Logged as a period in {span.get('app') or 'the phone app'}"
    else:
        title = f"Flow recorded on {len(span['flow'])} day{'s' if len(span['flow']) != 1 else ''}"
        line = f"From {span.get('app') or 'the phone app'}"
    levels = [v for _, v in span.get("flow") or [] if v and v != "unspecified"]
    if levels:
        line += " · flow " + ", ".join(dict.fromkeys(levels))
    return title, line


def mark_words(m):
    if m["kind"] == "spotting":
        return "Spotting"
    if m["kind"] == "mucus":
        v = m.get("value")
        return "Cervical mucus" + (f": {v}" if v else "") + (f" (sensation: {m['detail']})" if m.get("detail") else "")
    return f"{LABEL[m['kind']]}: {m.get('value')}"
