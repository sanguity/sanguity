"""A whole profile brought from an "Export everything" zip (phone mode only): what an export holds besides the records and what
export.restore puts back, which are the profile's settings, the watch data with its home readings and ECG recordings, and the
units its person looks at ("_display" in settings.json).

  read(files, base, data, ...)     in the phone app's reader, for the importer (importers/sanguity.py): settings.json into
                                   data["settings"] and the watch data into data["watch"], within limits asked before
                                   each file is parsed
  watch_ok(watch)                  in the app, of the watch data a reader answers with: whether it's what read gives
  cleaned(data)                    in the app: that settings.json checked, setting by setting, kept with the preview ("about")
  Move(db, pid, about, watch, ...) what of it goes into profile pid: told() for its review, fill() as it's saved

- The settings come only into a profile with nothing in it (empty): no record, nothing of the person's own, no setting they
  chose. Any other keeps its own, and the review says so. The units are the person's, so they come only while they've
  chosen none.
- Where both say a birth date and it isn't the same, the review asks first whose export it is (born), and nothing else
  until that's answered.
- The file is anyone's: a setting or an entry that isn't as Sanguity has it is left out alone, and said by a name of the app's.
- What's written is noted and undone as all of an import is (phone_undo.py).
"""
import hashlib, json, posixpath, re
from datetime import datetime, timedelta, timezone

from . import clock, ecg, med_log, milestones, person, phone, phone_undo, settings, watch_store
from .importers import common

SETTINGS_BYTES, SETTINGS_DEEP, SETTINGS_ITEMS = 1_000_000, 12, 50_000   # of a settings.json at most
TEXT = 300          # characters of a text in the watch data at most
VALUES = 1_000      # numbers in one day's value at most (a glucose sensor's day)
NO_SETTINGS = "This export's settings couldn't be read, so they're left out."
NO_WATCH = "This export's watch data and home readings couldn't be read, so they're left out."
STAY = "This profile's own settings stay as they are."
UNITS_STAY = "The units you chose on this phone stay."
NOT_THEIRS = "Then this isn't added here. Open the profile it's for, or make one, and add it there."
# what reading a value nobody checked can raise, besides the check's own refusal (a ValueError)
BROKEN = (ValueError, TypeError, LookupError, AttributeError, ArithmeticError, RecursionError)
_MONTHS = "January February March April May June July August September October November December".split()


# ---------------------------------------------------------------- in the reader

def read(files, base, data, spent, exported=True):
    """The export's settings and watch data (its files, base: the folder of its data.json) into data, in place of any that
    data.json names itself. spent: what reading data.json took (common.load_json). exported: whether it's an export at all, else
    there are no settings, and a watch summary in it is only made one. -> notes of what couldn't be read."""
    notes, at = [], lambda *names: posixpath.join(base, *names)
    data.pop("settings", None)
    if not exported:
        if isinstance(data.get("watch"), dict):
            data["watch"] = clean({k: v for k, v in data["watch"].items() if k != "med_doses"})[0]
        return []
    data.pop("watch", None)
    if (rel := at("settings.json")) in files:
        try:
            data["settings"] = _settings_read(files[rel], rel)
        except (ValueError, RecursionError):   # (TooLarge, JSONDecodeError and UnicodeDecodeError are ValueErrors)
            notes.append(NO_SETTINGS)
    if (rel := at("watch", "daily.json")) in files:
        try:
            watch, left = _watch_read(files[rel], rel, spent, common.file_size(files[at("data.json")]))
        except (ValueError, RecursionError):
            notes.append(NO_WATCH)
        else:
            waves, lost = _recordings(files, at, watch)
            data["watch"] = {**watch, **({"ecg_waves": waves} if waves else {})}
            if left:
                notes.append(f"{left:,} entries of this export's watch data and home readings aren't as Sanguity has them, so they're left out."
                             if left > 1 else "1 entry of this export's watch data and home readings isn't as Sanguity has it, so it's left out.")
            if lost:
                notes.append(f"The recording{'' if lost == 1 else 's'} of {lost:,} ECG{'' if lost == 1 else 's'} in this export couldn't be read, so "
                             + ("it's" if lost == 1 else "they're") + " left out.")
    return [common.Check(n) for n in notes]


def _settings_read(file, rel):
    if common.file_size(file) > SETTINGS_BYTES:
        raise ValueError("too large")
    obj, n, level = common.load_json(file, rel, **common.finite_json([0])), 0, 0
    if not isinstance(obj, dict):
        raise ValueError("not settings")
    now = [obj]
    while now:   # (walked a level at a time, never recursed)
        level, n = level + 1, n + len(now)
        if level > SETTINGS_DEEP or n > SETTINGS_ITEMS:
            raise ValueError("too deep, or too many")
        now = [v for x in now for v in (x.values() if isinstance(x, dict) else x if isinstance(x, list) else ())]
    return obj


def _watch_read(file, rel, spent, beside):
    """(the watch data as Sanguity has it, how many entries were left out). beside: the bytes of data.json, which go back
    to the app with it."""
    from . import sandbox
    watch = common.load_json(file, rel, spent, **common.finite_json([0]))
    if not isinstance(watch, dict):
        raise ValueError("not watch data")
    watch, left = clean(watch)
    if watch.get("med_doses"):
        watch["med_doses"], ahead = _past(watch["med_doses"])
        left += ahead
    if len(json.dumps(watch)) + beside > sandbox.MAX_RESULT * 0.9:
        raise ValueError("too large")
    return watch, left


def _recordings(files, at, watch):
    """({key: an ECG's samples, packed (ecg.as_text)} of those the summary lists, how many couldn't be read), those without
    any said to have none."""
    from . import importers
    out, lost, samples, size = {}, 0, 0, 0
    for e in watch.get("ecg") or []:
        file = files.get(at("watch", "ecg", ecg.file_name(e["key"]).removesuffix(".gz")))
        if file is None and not e.get("wave"):
            continue
        raw = _recording(file, e["key"]) if file is not None else None
        n = ecg.sound(e["key"], raw) if raw else None
        if n is None or samples + n > importers.MAX_WAVE_SAMPLES or size + len(raw) > importers.MAX_WAVE_BYTES or len(raw) * 4 / 3 > importers.MAX_TEXT - 4:
            lost += 1
            e.pop("wave", None)
            continue
        samples, size, out[e["key"]] = samples + n, size + len(raw), ecg.as_text(raw)
    return out, lost


def _recording(file, key):
    if common.file_size(file) > ecg.MAX_SAMPLES * 25 + 10_000:   # (as ecg.sound has it)
        return None
    try:
        w = common.load_json(file, key, **common.finite_json([0]))
        return ecg.pack({k: w[k] for k in ("key", "rate", "unit", "lead", "samples") if k in w})
    except (ValueError, RecursionError, AttributeError, TypeError):   # (no object, too)
        return None


# ---------------------------------------------------------------- the shape of a watch summary (watch_store.py)

def _text(v, most=TEXT):
    return isinstance(v, str) and len(v) <= most


def _number(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def _maybe(ok):
    return lambda v: v is None or ok(v)


def _time(v):
    """A day, or a time of one."""
    if not _text(v, 40) or not re.match(r"(?:19|20|21)\d\d-\d\d-\d\d", v):
        return False
    try:
        datetime.fromisoformat(v.replace("Z", "+00:00"))
        return True
    except ValueError:
        return False


def _value(v):
    return _number(v) or isinstance(v, list) and len(v) <= VALUES and all(map(_number, v))


def _row(*first, rest=_maybe(_text), most=8):
    """A list whose first entries are each as first says, and the others as rest does."""
    return lambda r: isinstance(r, list) and len(first) <= len(r) <= most and all(ok(v) for ok, v in zip(first, r)) and all(map(rest, r[len(first):]))


def _fields(need, may):
    """An object with need's fields and any of may's, each as it says; any other field is a plain one."""
    plain = lambda v: v is None or isinstance(v, bool) or _number(v) or _text(v)   # noqa: E731
    return lambda x: isinstance(x, dict) and need.keys() <= x.keys() and all(_text(k, 40) and {**need, **may}.get(k, plain)(v) for k, v in x.items())


_point = _row(_time, _value, most=2)
_metric = _fields({"key": lambda v: _text(v, 60) and v, "name": _text}, {"unit": _maybe(_text), "group": _maybe(_text), "pts": lambda v: isinstance(v, list),
                                                                        "typed": lambda v: isinstance(v, list) and all(map(_time, v))})
_beats = _fields({}, {"avg": _maybe(_number), "max": _maybe(_number), "hist": lambda v: isinstance(v, list) and len(v) <= VALUES and all(map(_row(_number, _number, most=2), v))})
_event = _fields({"key": lambda v: _text(v) and ecg.KEY_RE.fullmatch(v), "type": lambda v: v in ("ecg", "irregular_rhythm"), "start": _time},
                 {"end": _maybe(_time), "rate": _maybe(_number), "samples": _maybe(_number), "avg_hr": _maybe(_number)})
_LISTS = {"exercise": _fields({"start": _time, "name": _maybe(_text)}, {"end": _maybe(_time), "kind": _maybe(_text), "minutes": _maybe(_number), "key": _text, "hr": _beats}),
          "bp_readings": _row(_time, _number, _number, _maybe(_number)), "temp_readings": _row(_time, _number), "spo2_readings": _row(_time, _number),
          "glucose_readings": _row(_time, _number), "heights": _row(_time, _number),
          "ecg": lambda x: _event(x) and x["key"].startswith("ecg:") == (x["type"] == "ecg"),
          "med_doses": _row(_time, _text, lambda v: _text(v) and v in med_log.PHONE, _maybe(_number))}
_SAID = {"updated": _maybe(_text), "tz": _maybe(_text), "last_payload": _maybe(_text), "source": _maybe(_text)}


def clean(watch):
    """(watch (an object) with only what a watch summary has, how many entries of it were left out)."""
    out, left = {}, 0
    for k, v in watch.items():
        if k in ("cycle", "ecg_waves"):   # (neither is ever in an export's: cycle records are taken out as it's added, recordings have a file each)
            continue
        if k in _SAID:
            ok = _SAID[k](v)
        elif k == "metrics" or k in _LISTS:
            ok = isinstance(v, list)
        else:
            ok = False
        if not ok:
            left += 1
        elif k in _LISTS:
            out[k] = [x for x in v if _LISTS[k](x)]
            left += len(v) - len(out[k])
        elif k == "metrics":
            out[k], seen = [], set()
            for m in v:
                if not _metric(m) or m["key"] in seen:
                    left += 1
                    continue
                seen.add(m["key"])
                pts = [p for p in m.get("pts") or [] if _point(p)]
                left += len(m.get("pts") or []) - len(pts)
                out[k].append({**m, "pts": pts})
        else:
            out[k] = v
    return {"metrics": [], "exercise": [], **out}, left


def _past(doses):
    """(the logged doses that aren't of a time to come, how many are): one of those would stand for a dose not taken yet."""
    most = clock.now(timezone.utc) + timedelta(minutes=5)

    def ahead(t):
        t = datetime.fromisoformat(t.replace("Z", "+00:00"))
        return t > most if t.tzinfo else t > most.replace(tzinfo=None) + timedelta(hours=14)   # (over wherever that was)
    kept = [d for d in doses if not ahead(d[0])]
    return kept, len(doses) - len(kept)


def watch_ok(watch):
    """Whether watch data a reader answered with is as read gives it, its recordings apart (importers.in_child checks those). A
    dose of a time to come is taken out of it."""
    mine = {k: v for k, v in watch.items() if k != "ecg_waves"}
    if clean(mine)[0] != {"metrics": [], "exercise": [], **mine}:
        return False
    if watch.get("med_doses"):
        watch["med_doses"] = _past(watch["med_doses"])[0]
    return True


# ---------------------------------------------------------------- the settings of the file, as they'd be kept

def cleaned(data):
    """The settings a file brings (data["settings"]: its settings.json), kept with its preview: {"values": {key: value}, "units":
    the units its person looks at, or None, "left": the keys of those that aren't right, "unknown": how many no profile
    has}. None without any. An export from before the milestones were a setting has them among its records."""
    obj = data.get("settings")
    if not isinstance(obj, dict):
        return None
    left = []
    values = settings.from_file(obj, left=left)
    if "milestones" not in values and "milestones" not in left and (old := milestones.old(data)):
        try:
            values["milestones"] = settings.get_def("milestones").clean([{k: m[k] for k in ("date", "label", "primary") if m.get(k) is not None} for m in old])
        except BROKEN:
            left.append("milestones")
    if not _together(values):   # (what can't be so with the birth date goes, the least that does)
        due, heights = {"person.dueDate"}, {"person.heights"}
        go = next(x for x in (due, heights, due | heights) if _together({k: v for k, v in values.items() if k not in x}))
        left += [k for k in go if values.pop(k, None)]
    units, shown = None, obj.get("_display")
    if isinstance(shown, dict) and "units" in shown:
        try:
            units = settings.get_def("units").clean(shown["units"])
        except BROKEN:
            left.append("units")
    return {"values": values, "units": units if units != settings.get_def("units").default else None,
            "left": [k for k in settings.SETTINGS if k in left], "unknown": _unknown(obj)}


def _together(values):
    try:
        person.check_together(values.get("person.birthDate"), values.get("person.heights"), values.get("person.dueDate"))
        return True
    except person.PersonError:
        return False


def _unknown(obj):
    """How many settings of a settings.json aren't a profile's."""
    known = {k for k, s in settings.SETTINGS.items() if s.scope == "profile"} | settings.LEGACY.keys()
    groups, n = {k.split(".")[0] for k in known if "." in k}, 0
    for k, v in obj.items():
        if k == "_display":
            n += len(v.keys() - {"units"}) if isinstance(v, dict) else 1
        elif k in groups and isinstance(v, dict):
            n += sum(f"{k}.{x}" not in known for x in v)
        elif k != "_format" and k not in known:
            n += 1
    return n


def _choices(values):
    """Those of the values that aren't what every profile has."""
    return {k: v for k, v in values.items() if v != settings.get_def(k).default}


def holds(about):
    """Whether cleaned's answer has anything to add."""
    return bool(about and (_choices(about["values"]) or about["units"]))


# ---------------------------------------------------------------- in words

# a setting as the review has it: its row, and one and more of it in a list (None: it's said without a number)
_WORDS = {"person.birthDate": ("Birth date", "birth date", None), "person.sex": ("Sex", "sex", None), "person.bloodType": ("Blood type", "blood type", None),
          "person.dueDate": ("Due date", "due date", None), "person.heights": ("Height", "height", "heights"),
          "person.maxHr": ("Maximum heart rate", "maximum heart rate", None), "person.targets": ("Own targets", "own target", "own targets"),
          "person.contacts": ("Emergency contacts", "emergency contact", "emergency contacts"), "emergency.card": ("Emergency card", "emergency card", None),
          "ranges.overrides": ("Own ranges", "own range", "own ranges"), "labNicknames": ("Lab names", "lab name", "lab names"),
          "sources": ("Names of sources", "name of a source", "names of sources"), "milestones": ("Milestones", "milestone", "milestones"),
          "journal.groups": ("Symptom groups", "symptom group", "symptom groups"), "trends.views": ("Saved lab views", "saved lab view", "saved lab views"),
          "keyDocs": ("Key documents", "key document", "key documents"), "units": ("Units", "units", None)}


def _long(day):
    """14 March 1986."""
    d = datetime.fromisoformat(day)
    return f"{d.day} {_MONTHS[d.month - 1]} {d.year}"


def _rows(values, units):
    """[(a row's name, its value or None, the same in a list)] of the settings (_choices') and units that come."""
    out, rest = [], len(values.keys() - _WORDS.keys())
    for k, (what, one, many) in _WORDS.items():
        v = values.get(k) if k != "units" else units
        if not v:
            continue
        if many:
            n = len(v)
            if k == "labNicknames":
                was = settings.get_def(k).default
                n = sum(was.get(x) != v.get(x) for x in {*was, *v})
            out.append((what, f"{n:,}", f"{n:,} {one if n == 1 else many}"))
            continue
        said = (_long(v) if k in ("person.birthDate", "person.dueDate") else person.SEXES[v] if k == "person.sex" else None if k == "emergency.card"
                else ", ".join(settings.UNIT_CHOICES[part][x] for part, x in v.items() if x != "reported") if k == "units" else str(v))
        out.append((what, said, one))
    if rest:
        out.insert(len(out) - bool(units), ("Other settings", f"{rest:,}", f"{rest:,} other {'setting' if rest == 1 else 'settings'}"))
    return out


def _left_words(keys):
    from .phone_review import quoted
    return [_WORDS[k][2] or _WORDS[k][1] if k in _WORDS else quoted(settings.get_def(k).label) for k in keys]


# ---------------------------------------------------------------- whether a profile has anything in it

def _set_rows(db, pid):
    """The profile's own settings and the person's units, as rows."""
    return db.execute("""SELECT id, key, value, sealed, profile_id, changed FROM settings WHERE profile_id=?
                         OR profile_id IS NULL AND user_id=? AND key='units' ORDER BY id""", (pid, phone.person_id(db))).fetchall()


def _chosen(r):
    """Whether a setting's row says anything but what everyone has. One that can't be read did."""
    s = settings.SETTINGS.get(r["key"])
    try:
        return s is not None and settings._value(s, r) != s.default
    except settings._unread():
        return True


def empty(db, pid):
    """Whether profile pid has nothing in it: no record, nothing else of the person's, and no setting they chose."""
    for t in ("imports", "events", "series", "results", "documents", *phone_undo.tables(db)):
        if t != "settings" and db.execute(f"SELECT 1 FROM {t} WHERE profile_id=? LIMIT 1", (pid,)).fetchone():
            return False
    return not any(_chosen(r) for r in _set_rows(db, pid) if r["profile_id"] is not None)


def stamp(db, pid):
    """What a review's words of these stand on, for jobs._stamp."""
    return f"about.{int(empty(db, pid))}." + hashlib.sha256(json.dumps([list(r) for r in _set_rows(db, pid)]).encode()).hexdigest()[:16]


# ---------------------------------------------------------------- into a profile

class Move:
    """What of a file's settings (about: cleaned's) and logged doses goes into profile pid, as it is now: values, units, and watch as it's to
    be saved. born: (the birth date the file has, the profile's) where those differ, else None; pick: what was answered of it."""

    def __init__(self, db, pid, about, watch=None, pick=None):
        about = about or {"values": {}, "units": None, "left": [], "unknown": 0}
        self.uid, self.empty, self.file, self.refused = phone.person_id(db), empty(db, pid), about, []
        have = settings.stored(db, "profile", pid)
        mine = next((r for r in _set_rows(db, pid) if r["key"] == "units" and _chosen(r)), None)
        theirs, own = about["values"].get("person.birthDate"), have.get("person.birthDate")
        self.born = (theirs, own) if theirs and own and theirs != own else None
        self.may = self.born and _together({**have, "person.birthDate": theirs})   # (the file's day can be this profile's)
        self.values = about["values"] if self.empty else {"person.birthDate": theirs} if self.may and pick == "export" else {}
        self.units = about["units"] if self.empty and mine is None else None
        chosen = {**_choices(about["values"]), **({"units": about["units"]} if about["units"] else {})}
        self.stay = not self.empty and any(have.get(k) != v for k, v in chosen.items() if k != "units") or \
            not self.empty and bool(about["units"]) and settings.stored(db, "user", uid=self.uid).get("units") != about["units"]
        self.units_stay = self.empty and bool(about["units"]) and mine is not None and settings.stored(db, "user", uid=self.uid).get("units") != about["units"]
        doses = (watch or {}).get("med_doses") or []
        self.doses, self.watch, self.doses_stay = len(doses) if self.empty else 0, watch, 0
        if doses and not self.empty:
            self.watch = {k: v for k, v in watch.items() if k != "med_doses"}
            here = {json.dumps(d) for d in (watch_store.load(db, pid) or {}).get("med_doses") or []}
            self.doses_stay = sum(json.dumps(d) not in here for d in doses)

    def __bool__(self):
        return bool(_choices(self.values) or self.units or self.doses)

    def fill(self, db, pid):
        """Set them, in the caller's transaction, once the file's records are in (a key document is one of those)."""
        for k, v in self.values.items():
            try:
                settings.put(db, k, v, "profile", pid)
            except BROKEN:   # (more key documents than a profile keeps, say)
                settings.clear(db, [k], "profile", pid)
                self.refused.append(k)
        if self.units:
            settings.put(db, "units", self.units, "user", uid=self.uid)

    def rows(self):
        return _rows({k: v for k, v in _choices(self.values).items() if k not in self.refused}, self.units)

    def told(self):
        """For the review's summary."""
        return {"rows": [[what, value] for what, value, _ in self.rows()], "doses": self.doses, "doses_stay": self.doses_stay, "stay": self.stay,
                "units_stay": self.units_stay, "left": _left_words([*self.file["left"], *self.refused]) if self.empty else [],
                "unknown": self.file["unknown"] if self.empty else 0, "born": list(self.born) if self.born else None, "may": bool(self.may)}

    def said(self):
        """What came, for its import once it's saved."""
        return [words for *_, words in self.rows()] + ([_doses(self.doses)] if self.doses else [])


def _doses(n):
    return f"{n:,} {'dose' if n == 1 else 'doses'} a phone or watch logged"


def group(db, pid, about):
    """The review's group about the person, all of it shown."""
    from .phone_review import line
    name = line(db.execute("SELECT name FROM profiles WHERE id=?", (pid,)).fetchone()[0], 60)
    return {"name": f"About {name or 'this person'}", "n": len(about["rows"]), "more": 0,
            "rows": [{"what": what, "value": value, "day": None, "ahead": False} for what, value in about["rows"]]}


def notes(about):
    """[(open, words)] of told's, beside the group."""
    from .phone_review import _listed
    out, left, n = [], about["left"], about["unknown"]
    if about["stay"]:
        out.append(STAY)
    if about["units_stay"]:
        out.append(UNITS_STAY)
    if about["doses"]:
        out.append(f"This export also adds {_doses(about['doses'])}.")
    if about["doses_stay"]:
        out.append(f"{_doses(about['doses_stay'])} {'isn' if about['doses_stay'] == 1 else 'aren'}'t added: this profile has records of its own.")
    if left:
        out += _listed("One of the export's settings isn't as Sanguity has it, so it's left out: " if len(left) == 1
                       else "These of the export's settings aren't as Sanguity has them, so they're left out: ", left)
    if n:
        out.append(f"{n:,} {'more of its' if left else 'of the export' + chr(39) + 's'} settings "
                   + ("isn't one this app takes, so it's left out." if n == 1 else "aren't ones this app takes, so they're left out."))
    return [(True, x) for x in out]


def born_ask(about):
    """The question whose export it is (phone_review._ask's), or None."""
    if not about.get("born"):
        return None
    from .phone_review import _ask
    theirs, mine = map(_long, about["born"])
    options = [("keep", f"The same person, born {mine}"), *([("export", f"The same person, born {theirs}")] if about["may"] else []), ("other", "Someone else")]
    return _ask("born", f"This export is for someone born {theirs}. This profile says {mine}.", options, True, kind="born")


def picked(summary):
    """What was answered of born_ask in a job's summary, or None."""
    had = (summary.get("answers") or {}).get("born")
    return had[1] if isinstance(had, list) and len(had) == 2 else None
