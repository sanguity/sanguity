"""A whole profile brought from an "Export everything" zip (phone mode only): what an export holds besides the records and what
export.restore puts back, which are the profile's settings, the watch data with its home readings and ECG recordings, and the
units its person looks at ("_display" in settings.json).

  read(files, base, data, ...)     in the phone app's reader, for the importer (importers/sanguity.py): settings.json into
                                   data["settings"] and the watch data into data["watch"], within limits asked before
                                   each file is parsed
  watch_ok(watch)                  in the app, of the watch data a reader answers with: whether it's what read gives
  cleaned(data)                    in the app: that settings.json checked, setting by setting, kept with the preview ("about")
  Move(db, pid, about, watch, ...) what of it goes into profile pid: told() for its review, fill() as it's saved

- The settings come only into a profile without records of any kind (bare), beside those the person chose there: what they
  chose stays, by name where the export says something else, and what comes has to fit with it. Any other profile keeps its
  own, and the review says so. The units are the person's, for every profile: each comes only while they've chosen none
  there. Own ranges are theirs or the export's as a whole, since two sets can say two things of one test.
- Where both say a birth date and it isn't the same, the review asks first whose export it is (born), and nothing else
  until that's answered.
- The file is anyone's: a setting or an entry that isn't as Sanguity has it is left out alone, and said by a name of the app's.
- What's written is noted and undone as all of an import is (phone_undo.py).
"""
import collections, functools, hashlib, itertools, json, posixpath, re
from datetime import datetime, timedelta, timezone

from . import clock, ecg, glucose, kinds, med_log, med_reminders, milestones, person, phone, phone_undo, plainwords, settings, watch_store
from .importers import _payments, common

SETTINGS_BYTES, SETTINGS_DEEP, SETTINGS_ITEMS = 1_000_000, 12, 50_000   # of a settings.json at most
SETTINGS_LIST = 1_000   # entries of a list in one setting at most: more than any setting takes
STAYS_BEHIND = ("costs.paymentChoices",)   # settings no export brings: it answers the questions of a payments file added later
TEXT = 300          # characters of a text in the watch data at most
UNIT = 30           # of a logged dose's unit
APPS = ("Apple Health", "Health Connect")   # that a dose is from, as watch/receiver.py writes them (APP)
DOSES_A_DAY, DOSES = 100, 50_000   # logged doses kept at most, the newest: the pages and the reminders go through all of them
VALUES = 1_000      # numbers in one day's value at most (a glucose sensor's day)
NO_NUMBER = float("nan")   # the one in the place of a number in a file that no app can read (_marked)
NO_SETTINGS = "This export's settings couldn't be read, so they're left out."
NO_WATCH = "This export's watch data and home readings couldn't be read, so they're left out."
STAY = "This profile's own settings stay as they are."
JUDGED = "Results whose report gives no range, also ones you add later, are judged by these ranges."
RANGES = "The export's own ranges don't come, as you have your own here."
EVERYONE = "The units are for every profile on this phone."
NOTHING = "With this answer there's nothing to add."
NOT_THEIRS = "Then this isn't added here. Open the profile it's for, or make one, and add it there."
FINE = (("dose", "logged dose", "logged doses"), ("time", "schedule time", "schedule times"), ("usual", "as-needed dose", "as-needed doses"),
        ("quantity", "usual quantity", "usual quantities"), ("count", "supply count", "supply counts"))   # what too_fine's are of
# what reading a value nobody checked can raise, besides the check's own refusal (a ValueError)
BROKEN = (ValueError, TypeError, LookupError, AttributeError, ArithmeticError, RecursionError)


# ---------------------------------------------------------------- in the reader

def read(files, base, data, spent, exported=True):
    """The export's settings and watch data (its files, base: the folder of its data.json) into data, in place of any that
    data.json names itself. spent: what reading data.json took (common.load_json). exported: whether it's an export at all, else
    there are no settings, and a watch summary in it is made one, without doses. -> notes of what couldn't be read."""
    notes, at = [], lambda *names: posixpath.join(base, *names)
    data.pop("settings", None)
    if not exported:
        if isinstance(data.get("watch"), dict):
            data["watch"], left, _ = clean({k: v for k, v in data["watch"].items() if k != "med_doses"})
            if left:
                notes.append(_odd(left, "file"))
        if parts := _beside(files, at):
            notes.append(f"This export's {parts} are left out: Sanguity's README.txt isn't with them.")
            for rel in [at("settings.json")] * ("settings" in parts) + [at("watch", "daily.json")] * ("watch" in parts):
                common.told(rel, notes[-1])
        return [common.Check(n) for n in notes]
    data.pop("watch", None)
    if (rel := at("settings.json")) in files:
        try:
            data["settings"] = _settings_read(files[rel], rel)
        except (ValueError, RecursionError):   # (TooLarge, JSONDecodeError and UnicodeDecodeError are ValueErrors)
            notes.append(NO_SETTINGS)
    if (rel := at("watch", "daily.json")) in files:
        try:
            watch, left, amounts, over = _watch_read(files[rel], rel, spent, common.file_size(files[at("data.json")]))
        except (ValueError, RecursionError):
            notes.append(NO_WATCH)
        else:
            waves, lost = _recordings(files, at, watch)
            data["watch"] = {**watch, **({"ecg_waves": waves} if waves else {})}
            if left or amounts:   # (one note of all that isn't right)
                notes.append(" ".join([_odd(left, "export")] * bool(left) + [
                    f"The amounts of {amounts:,} logged doses in this export aren't as Sanguity has them, so they're left out." if amounts > 1
                    else "The amount of 1 logged dose in this export isn't as Sanguity has it, so it's left out."] * bool(amounts)))
            if over:
                notes.append(f"{over:,} logged {'dose' if over == 1 else 'doses'} of this export {'is' if over == 1 else 'are'} left out: "
                             f"at most {DOSES_A_DAY} a day and {DOSES:,} in all are kept, the newest.")
            if lost:
                notes.append(f"The recording{'' if lost == 1 else 's'} of {lost:,} ECG{'' if lost == 1 else 's'} in this export couldn't be read, so "
                             + ("it's" if lost == 1 else "they're") + " left out.")
    return [common.Check(n) for n in notes]


def too_fine(data):
    """Out of what data.json has of the medications, each amount with more decimals than are kept (med_reminders.over): never
    rounded, as that would be another dose, and none alone costs the rest of the file. What it was of stays, without one; a
    count of what was left goes. -> the note that says so, in a list, or none."""
    of, amounts = collections.Counter(), lambda what, x: _fine(of, what, x)
    rows = lambda k: [x for x in data.get(k) or () if isinstance(x, dict)] if isinstance(data.get(k), list) else []   # noqa: E731
    for d in rows("doses"):
        if amounts("dose", d):
            d.update(amount=None, unit="")
    for r in rows("reminders"):
        if isinstance(r.get("amounts"), list):
            r["amounts"] = [None if amounts("time", x) else x for x in r["amounts"]]
        if amounts("usual", r.get("dose")):
            r["dose"] = None
    for s in rows("supply"):
        if amounts("quantity", s.get("usual_qty")):
            s["usual_qty"] = None
        if isinstance(s.get("counts"), list):
            s["counts"] = [c for c in s["counts"] if not amounts("count", c)]
    if not (n := of.total()):
        return []
    kinds_ = [f"{of[k]:,} {one if of[k] == 1 else many}" for k, one, many in FINE if of[k]]
    whose = " and ".join(filter(None, (", ".join(kinds_[:-1]), kinds_[-1])))
    return [common.Check(f"{n:,} amounts in this file (of {whose}) have more decimals than are kept ({med_reminders.KEPT}), so they're left out." if n > 1
                         else f"1 amount in this file (of {whose}) has more decimals than are kept ({med_reminders.KEPT}), so it's left out.")]


def _fine(of, what, x):
    """Whether x ({amount, unit}) has such an amount, counted in of under what. One that's no amount at all is the export's own check's to refuse."""
    v = x.get("amount") if isinstance(x, dict) else None
    found = _number(v) and 0 < v <= med_reminders.AMOUNT_MAX and med_reminders.over(v)
    of[what] += found
    return found


def _beside(files, at):
    """What of an export lies beside a data.json that has no README.txt of one, in words; "" with nothing."""
    is_set, watch = False, at("watch", "daily.json") in files
    if (rel := at("settings.json")) in files:
        with common.opened(files[rel]) as f:   # (with more in it than its format)
            is_set = re.match(rb'\s*\{\s*"_format"\s*:\s*"sanguity-settings/\d+"\s*,', f.read(200)) is not None
    return "settings, watch data and home readings" if is_set and watch else "settings" if is_set else "watch data and home readings" if watch else ""


def _odd(n, what):
    return (f"{n:,} entries of this {what}'s watch data and home readings aren't as Sanguity has them, so they're left out." if n > 1
            else f"1 entry of this {what}'s watch data and home readings isn't as Sanguity has it, so it's left out.")


def _settings_read(file, rel):
    if common.file_size(file) > SETTINGS_BYTES:
        raise ValueError("too large")
    obj = common.load_json(file, rel, **common.finite_json([0]))
    if not isinstance(obj, dict) or not _within(obj):
        raise ValueError("not settings, or too many")
    return obj


def _levels(x):
    """The values in x, a level at a time: walked, never recursed."""
    now = [x]
    while now:
        yield now
        now = [v for x in now for v in (x.values() if isinstance(x, dict) else x if isinstance(x, list) else ())]


def _within(obj):
    """Whether settings are within the limits: how deep, how many values, and how much there is written in them."""
    n = size = 0
    for level, now in enumerate(_levels(obj), 1):
        n += len(now)
        if level > SETTINGS_DEEP or n > SETTINGS_ITEMS:
            return False
        for x in now:
            size += (len(x) if isinstance(x, str) else x.bit_length() * 3 // 10 if isinstance(x, int) else sum(map(len, x)) if isinstance(x, dict) else 0)
        if size > SETTINGS_BYTES:
            return False
    return True


def _watch_read(file, rel, spent, beside):
    """(the watch data as Sanguity has it, how many entries were left out, how many logged doses' amounts, and how many
    doses past those kept). beside: the bytes of data.json, which go back
    to the app with it."""
    from . import sandbox
    hurt = [0]
    watch = common.load_json(file, rel, spent, **{k: _marked(read) for k, read in common.finite_json(hurt).items()})
    if not isinstance(watch, dict):
        raise ValueError("not watch data")
    if hurt[0]:
        doses = watch.get("med_doses")
        said = [d for d in doses if isinstance(d, list) and len(d) > 3 and d[3] is NO_NUMBER] if isinstance(doses, list) else ()
        _unmarked(watch)
        for d in said:   # (left out by _dose, and counted)
            d[3] = NO_NUMBER
    watch, left, amounts = clean(watch)
    over = 0
    if watch.get("med_doses"):
        watch["med_doses"], ahead, over = _past(watch["med_doses"])
        left += ahead
    if len(json.dumps(watch)) + beside > sandbox.MAX_RESULT * 0.9:
        raise ValueError("too large")
    return watch, left, amounts, over


def _marked(read):
    """common.finite_json's hook, with NO_NUMBER for a number it leaves out."""
    return lambda s: NO_NUMBER if (v := read(s)) is None else v


def _unmarked(x):
    """None in the place of each NO_NUMBER in x, a file's lists and objects."""
    todo = [x]
    while todo:
        x = todo.pop()
        for k, v in list(x.items() if isinstance(x, dict) else enumerate(x)):
            if v is NO_NUMBER:
                x[k] = None
            elif isinstance(v, (dict, list)):
                todo.append(v)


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


def _moment(v):
    """A time that says whose it is, by its offset."""
    return _time(v) and datetime.fromisoformat(v.replace("Z", "+00:00")).tzinfo is not None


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
          "med_doses": _row(_moment, _text, lambda v: _text(v) and v in med_log.PHONE, _maybe(_number), rest=lambda v: True)}   # (_dose, for the rest)
_SAID = {"updated": _maybe(_text), "tz": _maybe(_text), "last_payload": _maybe(_text), "source": _maybe(_text)}


def _dose(d):
    """A logged dose with only a unit and an app the pages can say as they are, in the app's own words; without either that isn't,
    and with the unit its amount, a number that would say nothing alone; nor one that's no number (NO_NUMBER)."""
    unit, app = (*d[4:6], None, None)[:2]
    plain = unit is None or isinstance(unit, str) and _payments.clean(unit, UNIT + 1) == unit and len(unit) <= UNIT
    return [*d[:3], *[d[3] if plain and d[3] is not NO_NUMBER else None][:len(d) - 3], *[unit if plain else None, app if isinstance(app, str) and app in APPS else None][:max(0, len(d) - 4)]]


@functools.cache
def known_units():
    """{a daily measure's key: the one unit Sanguity writes it in} (watch/receiver.py's). In another it isn't Sanguity's, and
    watch_store.merge, which keeps one unit for a measure, would have its numbers read as that."""
    from .importers import apple_health
    return {**{k: unit for meta in (apple_health.META, apple_health.VITALS_META, glucose.META) for k, (_, unit, _) in meta.items()},
            "hrv_sdnn": "ms", "skin_temp": "°C", "bone_mass": "lb", "water_mass": "lb", "bmr": "kcal/day"}


def _entry(kind):
    """Whether an entry holds the kinds of value importers.check asks of it (kinds.WATCH's), which refuses a whole file otherwise."""
    return lambda x: next(iter(kind.wrong(x, ())), None) is None


def clean(watch):
    """(watch (an object) with only what a watch summary has, how many entries of it were left out, how many logged doses' amounts)."""
    out, left, amounts = {}, 0, 0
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
            fits = _entry(kinds.WATCH.fields[k].of) if k != "med_doses" else lambda x: True   # (_dose takes off what isn't right of those)
            out[k] = [x for x in v if _LISTS[k](x) and fits(x)]
            left += len(v) - len(out[k])
            if k == "med_doses":
                was, out[k] = out[k], list(map(_dose, out[k]))
                amounts = sum(a[3:4] != b[3:4] for a, b in zip(was, out[k]))
        elif k == "metrics":
            out[k], seen, fits = [], set(), _entry(kinds.WATCH.fields[k].of.fields["pts"].of)
            for m in v:
                if not _metric(m) or m["key"] in seen or known_units().get(m["key"], m.get("unit")) != m.get("unit"):
                    left += 1
                    continue
                seen.add(m["key"])
                pts = [p for p in m.get("pts") or [] if _point(p) and fits(p)]
                left += len(m.get("pts") or []) - len(pts)
                out[k].append({**m, "pts": pts})
        else:
            out[k] = v
    return {"metrics": [], "exercise": [], **out}, left, amounts


def _past(doses):
    """(the logged doses that are kept, how many are of a time to come, how many are more than are kept). One of a time to come
    would stand for a dose not taken yet. A day is one of UTC's, whatever offset a dose says."""
    most, days, kept = (clock.now(timezone.utc) + timedelta(minutes=5)).timestamp(), collections.Counter(), []
    at = [datetime.fromisoformat(d[0].replace("Z", "+00:00")).timestamp() for d in doses]
    past = sorted((i for i, t in enumerate(at) if t <= most), key=lambda i: at[i], reverse=True)
    for i in past:   # (newest first)
        day = at[i] // 86400
        if days[day] < DOSES_A_DAY and len(kept) < DOSES:
            days[day] += 1
            kept.append(i)
    return [doses[i] for i in sorted(kept)], len(doses) - len(past), len(past) - len(kept)


def watch_ok(watch):
    """Whether watch data a reader answered with is as read gives it, its recordings apart (importers.in_child checks those). A
    dose of a time to come is taken out of it, and those past what's kept."""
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
    if not _within(obj):   # (the reader has asked the same: this is no answer of one that did)
        from . import jobs
        raise jobs.Failed(jobs.MADE_UP)
    fit, left = _without_long(obj)
    values = settings.from_file(fit, left=left)
    if "milestones" not in values and "milestones" not in left and (old := milestones.old(data)):
        try:
            if len(old) > SETTINGS_LIST:
                raise ValueError("too many")
            values["milestones"] = settings.get_def("milestones").clean([{k: m[k] for k in ("date", "label", "primary") if m.get(k) is not None} for m in old])
        except BROKEN:
            left.append("milestones")
    left += _fit(values, {})
    units, shown = None, obj.get("_display")
    if isinstance(shown, dict) and "units" in shown:
        try:
            units = settings.get_def("units").clean(shown["units"])
        except BROKEN:
            left.append("units")
    return {"values": values, "units": units if units != settings.get_def("units").default else None,
            "left": [k for k in settings.SETTINGS if k in left], "unknown": _unknown(obj)}


def _without_long(obj):
    """(settings without STAYS_BEHIND and those that hold a list longer than any setting takes, the keys of the latter),
    so that such a list costs only its own setting."""
    out, left = {k: dict(v) if isinstance(v, dict) else v for k, v in obj.items()}, []
    for k in [k for k, s in settings.SETTINGS.items() if s.scope == "profile"] + [*settings.LEGACY]:
        group, _, name = k.rpartition(".")
        at = out.get(group) if group else out
        if isinstance(at, dict) and k in STAYS_BEHIND:
            at.pop(name, None)
        elif isinstance(at, dict) and name in at and any(isinstance(x, list) and len(x) > SETTINGS_LIST for now in _levels(at[name]) for x in now):
            del at[name]
            left.append(settings.LEGACY.get(k, k))
    return out, left


def _together(values):
    try:
        person.check_together(values.get("person.birthDate"), values.get("person.heights"), values.get("person.dueDate"))
        return True
    except person.PersonError:
        return False


def _fit(values, kept):
    """Take out of values what can't be so together with kept (settings that stay), the least that does. -> their keys."""
    may = [k for k in ("person.dueDate", "person.heights", "person.birthDate") if k in values]
    for go in (x for n in range(len(may) + 1) for x in itertools.combinations(may, n)):
        if _together({**kept, **{k: v for k, v in values.items() if k not in go}}):
            break
    return [k for k in go if values.pop(k)]   # (one that says nothing is none)


def _unknown(obj):
    """How many settings of a settings.json aren't a profile's, or are none an export brings."""
    known = {k for k, s in settings.SETTINGS.items() if s.scope == "profile" and k not in STAYS_BEHIND} | settings.LEGACY.keys()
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
          "person.maxHr": ("Maximum heart rate", "maximum heart rate", None), "person.targets": ("Own targets", "target for home readings", "targets for home readings"),
          "person.contacts": ("Emergency contacts", "emergency contact", "emergency contacts"), "emergency.card": ("Emergency card", "emergency card", None),
          "ranges.overrides": ("Own range", "own range", "own ranges"), "labNicknames": ("Lab name", "lab name", "lab names"),
          "sources": ("Names of sources", "name of a source", "names of sources"), "milestones": ("Milestones", "milestone", "milestones"),
          "journal.groups": ("Symptom groups", "symptom group", "symptom groups"), "trends.views": ("Saved lab views", "saved lab view", "saved lab views"),
          "keyDocs": ("Key documents", "key document", "key documents"), "units": ("Units", "units", None)}


_UNIT = {part: f"{part} unit" for part in settings.UNIT_CHOICES}   # one of the units, where it stays and others come


_long = plainwords.day_said


def _range_row(r):
    """Own ranges as More has them, a name or a unit of the file's told from the app's words."""
    from .phone_more import _range_said
    from .phone_review import bare
    return _range_said({**r, "lab": bare(r["lab"], TEXT), "unit": bare(r["unit"], TEXT)})


def _name_rows(names):
    """What each lab name that isn't as every profile has it does."""
    from .phone_review import bare
    was = settings.get_def("labNicknames").default
    return [f"{bare(k, TEXT)} is shown as {bare(names[k], TEXT)}" if k in names else f"{bare(k, TEXT)} isn't shown as {bare(was[k], TEXT)}"
            for k in {**was, **names} if was.get(k) != names.get(k)]


def _rows(values, units):
    """[(a row's name, its value or None, the same in a list or None: said with the row before)] of the settings (_choices')
    and units that come. Own ranges and lab names change how results read, so each has a row, all of them."""
    out, rest = [], len(values.keys() - _WORDS.keys())
    for k, (what, one, many) in _WORDS.items():
        v = values.get(k) if k != "units" else units
        if not v:
            continue
        if many:
            each = list(map(_range_row, v)) if k == "ranges.overrides" else _name_rows(v) if k == "labNicknames" else None
            n = len(v if each is None else each)
            listed = f"{n:,} {one if n == 1 else many}"
            out += [(what, listed, listed)] if each is None else [(what, x, None if i else listed) for i, x in enumerate(each)]
            continue
        said = (_long(v) if k in ("person.birthDate", "person.dueDate") else person.SEXES[v] if k == "person.sex" else None if k == "emergency.card"
                else ", ".join(settings.UNIT_CHOICES[part][x] for part, x in v.items() if x != "reported") if k == "units" else str(v))
        out.append((what, said, one))
    if rest:
        said = f"{rest:,} other {'setting' if rest == 1 else 'settings'}"
        out.insert(len(out) - bool(units), ("Other settings", said, said))
    return out


def _names(keys):
    """The settings' names, in the app's order."""
    from .phone_review import quoted
    keys = [k for k in settings.SETTINGS if k in keys and k != "units"] + [k for k in ("units", *_UNIT) if k in keys]
    return [_UNIT[k] if k in _UNIT else _WORDS[k][2] or _WORDS[k][1] if k in _WORDS else quoted(settings.get_def(k).label) for k in keys]


def _many(names):
    """Whether a sentence of these names is of more than one thing."""
    return len(names) > 1 or names[0] in {"units", *(many for *_, many in _WORDS.values() if many)}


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


def bare(db, pid):
    """Whether profile pid has no record of any kind, nothing the person typed, scanned or scheduled among them. (Its settings are none.)"""
    return not any(t != "settings" and db.execute(f"SELECT 1 FROM {t} WHERE profile_id=? LIMIT 1", (pid,)).fetchone()
                   for t in ("imports", "events", "series", "results", "documents", *phone_undo.tables(db)))


def _others(db, pid):
    """Whether the phone has another profile."""
    return db.execute("SELECT 1 FROM profiles WHERE id<>? LIMIT 1", (pid,)).fetchone() is not None


def stamp(db, pid):
    """What a review's words of these stand on, for jobs._stamp."""
    return f"about.{int(bare(db, pid))}{int(_others(db, pid))}." + hashlib.sha256(json.dumps([list(r) for r in _set_rows(db, pid)]).encode()).hexdigest()[:16]


# ---------------------------------------------------------------- into a profile

class Move:
    """What of a file's settings (about: cleaned's) and logged doses goes into profile pid, as it is now: values, units
    (units_new: those of them that come), and watch as it's to be saved. born: (the birth date the file has, the profile's) where those differ, else None; pick: what was answered of it."""

    def __init__(self, db, pid, about, watch=None, pick=None):
        about = about or {"values": {}, "units": None, "left": [], "unknown": 0}
        self.uid, self.bare, self.file, self.refused = phone.person_id(db), bare(db, pid), about, []
        have, rows = settings.stored(db, "profile", pid), [r for r in _set_rows(db, pid) if _chosen(r)]
        chosen, seen = {r["key"] for r in rows if r["profile_id"] is not None}, settings.stored(db, "user", uid=self.uid).get("units")
        theirs, own = about["values"].get("person.birthDate"), have.get("person.birthDate")
        self.born = (theirs, own) if theirs and own and theirs != own else None
        self.may = self.born and _together({**have, "person.birthDate": theirs})   # (the file's day can be this profile's)
        self.becomes = theirs if self.may and pick == "export" else None
        if self.becomes:
            chosen.discard("person.birthDate")
        self.values = {k: v for k, v in about["values"].items() if k not in chosen} if self.bare else {"person.birthDate": theirs} if self.becomes else {}
        self.unfit = _fit(self.values, {k: v for k, v in have.items() if k in chosen}) if self.bare else []
        try:   # (a part it lacks is as reported)
            seen = seen and settings.get_def("units").clean(seen)
        except BROKEN:
            seen = None
        shut = seen is None and any(r["key"] == "units" for r in rows)   # (theirs can't be read: all of them stay)
        asked, mine = {p: x for p, x in (about["units"] or {}).items() if x != "reported"}, seen or settings.get_def("units").default
        self.units_new = {p: x for p, x in asked.items() if mine[p] == "reported"} if self.bare and not shut else {}
        self.units = {**mine, **self.units_new} if self.units_new else None
        self.everyone = bool(self.units) and _others(db, pid)
        # what the export says otherwise than the profile, and doesn't change
        differs = [k for k, v in _choices(about["values"]).items() if have.get(k) != v and (k in chosen or not self.bare)]
        self.stay = not self.bare and bool(differs or asked and seen != about["units"])
        self.ranges_stay = self.bare and "ranges.overrides" in differs and any(x not in have.get("ranges.overrides", ()) for x in about["values"]["ranges.overrides"])
        units_stay = [p for p, x in asked.items() if shut or mine[p] not in ("reported", x)]
        self.stays = [k for k in differs if k != "ranges.overrides"] + (units_stay if self.units_new else ["units"] * bool(units_stay)) if self.bare else []
        doses = (watch or {}).get("med_doses") or []
        self.doses, self.watch, self.doses_stay = len(doses) if self.bare else 0, watch, 0
        if doses and not self.bare:
            self.watch = {k: v for k, v in watch.items() if k != "med_doses"}
            here = {json.dumps(d) for d in (watch_store.load(db, pid) or {}).get("med_doses") or []}
            self.doses_stay = sum(json.dumps(d) not in here for d in doses)
        self.today = [None, 0]   # the person's day, and how many of the doses that come are of it
        if self.doses:
            from .phone_review import zone_of
            zone = zone_of(db, pid)
            day = clock.now(zone).date()
            self.today = [day.isoformat(), sum(datetime.fromisoformat(d[0].replace("Z", "+00:00")).astimezone(zone).date() == day for d in doses)]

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
        return _rows({k: v for k, v in _choices(self.values).items() if k not in self.refused}, self.units_new)

    def told(self):
        """For the review's summary."""
        return {"rows": [[what, value] for what, value, _ in self.rows()], "doses": self.doses, "today": self.today, "doses_stay": self.doses_stay, "stay": self.stay,
                "stays": _names(self.stays), "unfit": _names(self.unfit), "ranges_stay": self.ranges_stay,
                "judged": bool(self.values.get("ranges.overrides")) and "ranges.overrides" not in self.refused, "everyone": self.everyone, "becomes": self.becomes if not self.bare else None,
                "left": _names([*self.file["left"], *self.refused]) if self.bare else [], "unknown": self.file["unknown"] if self.bare else 0,
                "born": list(self.born) if self.born else None, "may": bool(self.may)}

    def said(self):
        """What came, for its import once it's saved."""
        return [words for *_, words in self.rows() if words] + ([_doses(self.doses)] if self.doses else [])


def told(db, pid, about, watch, move):
    """move's told, and with "export" what it would be were the birth date the export's: the review is made before that's answered."""
    out = move.told()
    if move.may:
        other = Move(db, pid, about, watch, "export")
        other.refused = move.refused
        out["export"] = other.told()
    return out


def answered(about, pick):
    """told's, as it is with what's answered of the birth date now. Until it's known whose export it is: what comes either way."""
    if not about.get("born") or pick == "keep":
        return about
    other = about.get("export") or about
    if pick == "export":
        return other
    return {**about, "rows": [x for x in about["rows"] if x in other["rows"]], "stay": False, "stays": [], "unfit": [], "ranges_stay": False}


def adds(about):
    """Whether told's has anything to add, whichever is answered. (With records in the profile its birth date alone isn't something new.)"""
    return bool(about.get("rows") or about.get("doses") or "export" in about and not about["export"]["becomes"] and about["export"]["rows"])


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
    out, stays, unfit = [], about["stays"], about["unfit"]
    if about["becomes"]:
        out.append(f"This profile's birth date becomes {_long(about['becomes'])}. Its other settings stay as they are.")
    elif about["stay"]:
        out.append(STAY)
    if stays:
        out += _listed("Your ", stays, " here stay as they are." if _many(stays) else " here stays as it is.")
    if about["judged"]:
        out.append(JUDGED)
    if about["ranges_stay"]:
        out.append(RANGES)
    if unfit:
        out += _listed("The export's ", unfit, " don't fit with what you chose here, so they're left out." if _many(unfit)
                       else " doesn't fit with what you chose here, so it's left out.")
    if about["everyone"]:
        out.append(EVERYONE)
    if about["doses"]:
        out.append(f"This export also adds {_doses(about['doses'])}.")
    if about["doses_stay"]:
        out.append(f"{_doses(about['doses_stay'])} {'isn' if about['doses_stay'] == 1 else 'aren'}'t added: this profile has records of its own.")
    return [(True, x) for x in out + left_out(about)]


def left_out(about):
    """What told's says of the export's settings that aren't right or that no profile has."""
    from .phone_review import _listed
    out, left, n = [], about["left"], about["unknown"]
    if left:
        out += _listed("One of the export's settings isn't as Sanguity has it, so it's left out: " if len(left) == 1
                       else "These of the export's settings aren't as Sanguity has them, so they're left out: ", left)
    if n:
        out.append(f"{n:,} {'more of its' if left else 'of the export' + chr(39) + 's'} settings "
                   + ("isn't one this app takes, so it's left out." if n == 1 else "aren't ones this app takes, so they're left out."))
    return out


def lost(about):
    """How many things of told's notes() says are left out."""
    return len(about["unfit"]) + about["doses_stay"] + len(about["left"]) + about["unknown"]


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
