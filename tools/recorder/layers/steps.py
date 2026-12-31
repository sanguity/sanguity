"""What each step of putting a profile's records together is given and leaves (records._assemble), taken by wrapping the
functions it calls while records.assemble runs: {step: {"in": {...}, "out": {...}}} in the order of the steps. All the
records are compared, once before a step's first function and once after its last: "in" holds the parts other than the
last step left them (what assembly itself did between the two, such as sorting), "out" those the step changed; null is a
part that is gone. The last step's "out" is all that assembly gives."""
import functools, importlib, sys

import canon

NAME = "steps"

# the function "module.name" of server/ -> its step, in the order assembly takes them
STEPS = {
    "records._merge": "merged",
    "labmap.refiled_as": "series", "labmap.listed": "series",
    "records._panels": "panels",
    "encounters.tidy": "visits",
    "edits.apply": "edits",
    "crossmatch.apply": "same", "crossmatch.copies": "same", "crossmatch.unlisted": "same",
    "crossmatch.word_flags": "same",
    "records._name_units": "apart", "records._row_series": "apart",
    "oop.annotate": "costs", "records._no_huge_money": "costs",
    "doccat.annotate": "catalogue",
    "problems.marked": "conditions",
    "appeals.annotate": "appeals",
    "medications.assembled": "medications",
    "family.assembled": "family",
    "records._lab_names": "labnames",
    "units.annotate": "units",
}
# what else it calls: reading rows and the person's own lists, what is done to one record, and the as-imported branch
NOT_STEPS = {
    "records.meta_of", "records.body_of", "records.detail_of", "records.cost_of", "records.point_of", "records._source",
    "records._unversioned", "records._series_body", "records._dec", "edits.keys_of", "kinds.shown", "units._loinc",
    "labmap._reported", "crossmatch.not_same", "oop.stamp", "medications.listing", "family.listing", "followups.any_",
    "followups.listing", "rec_requests.any_", "rec_requests.listing", "costplan.any_", "costplan.plans",
    "costplan.bills", "appeals.any_", "appeals.for_export", "journal.listing", "med_reminders.listing",
    "med_log.listing", "med_supply.listing",
}


# parts no one is served, by document, made from sets: their order says nothing and is another in every process, so
# they are written in the documents' order in _docKeys, which is the records'
_UNORDERED = ("_docMade", "_docLinks")


def _module(name):
    return importlib.import_module(f"server.{name.split('.')[0]}")


def target(name):
    """The function that "module.name" is now."""
    return getattr(_module(name), name.split(".")[1])


def _texts(records):
    """{part: its canonical text}, in the records' order."""
    place = {doc: n for n, doc in enumerate(records.get("_docKeys") or ())}
    ordered = lambda v: dict(sorted(v.items(), key=lambda x: place.get(x[0], len(place))))   # noqa: E731
    return {k: canon.dumps(ordered(v) if k in _UNORDERED else v) for k, v in records.items()}


def _copy(value):
    return canon.loads(canon.dumps(value))   # the steps after change the value itself


def _parts(old, new):
    """The parts of new other than in old, in new's order; then those of old that are gone, as None."""
    return {**{k: canon.loads(t) for k, t in new.items() if old.get(k) != t},
            **{k: None for k in old if k not in new}}


class _Taken:
    """The steps as they happen. last: all the records as the last step left them; before, after: as the step now open
    found them and, so far, leaves them; extra: what it leaves besides."""

    def __init__(self, assembly):
        self.assembly, self.steps, self.step = assembly, {}, None
        self.last, self.before, self.after, self.extra = {}, {}, {}, {}

    def close(self):
        if self.step:
            out = self.steps[self.step]["out"]
            if self.step == "units":   # the last: all of it
                out.update({k: canon.loads(t) for k, t in self.after.items()})
            else:
                out.update(_parts(self.before, self.after))
            out.update(self.extra)
            self.last, self.step, self.extra = self.after, None, {}

    def wrapped(self, name, function):
        step, (given, left) = STEPS[name], _SHAPES[name]

        @functools.wraps(function)
        def call(*args):
            frame = sys._getframe(1)
            if frame.f_code is not self.assembly:   # a step's own calls (_merge calls itself)
                return function(*args)
            records, extra = given(frame, *args)
            if step != self.step:
                self.close()
                self.step, self.before = step, _texts(records)
                self.steps.setdefault(step, {"in": {}, "out": {}})["in"].update(_parts(self.last, self.before))
            found = self.steps[step]["in"]
            for k, v in extra.items():
                v = _copy(v)
                if k == "metas":   # one each import
                    found.setdefault(k, []).extend(v)
                else:
                    found[k] = v
            result = function(*args)
            records, extra = left(frame, result, *args)
            self.after = _texts(records)
            self.extra.update({k: _copy(v) for k, v in extra.items()})
            return result
        return call


def _held(frame):
    """All the records as assembly holds them: out, and until the corrections put them into it, the rows beside it."""
    local = frame.f_locals
    out = local["out"]
    if "events" in out:
        return out
    return {**out, **{k: local[k] for k in ("events", "details", "labs", "costs") if k in local}}


# a function that changes some part of what assembly holds, in place
_HELD = (lambda f, *args: (_held(f), {})), (lambda f, result, *args: (_held(f), {}))
# one that changes the records it is given as its last argument in place, and one that gives them anew
_IN_PLACE = (lambda f, *args: (args[-1], {})), (lambda f, result, *args: (args[-1], {}))
_ANEW = (lambda f, *args: (args[-1], {})), (lambda f, result, *args: (result, {}))


def _entries(key, hidden, replaces):
    """medications.assembled and family.assembled, as assembly puts their (entries, the hidden ones) into the records:
    each only when there are some; replaces: what was there under key goes first."""
    def left(f, result, db, pid, data):
        records = {k: v for k, v in data.items() if not (replaces and k == key)}
        records.update({k: v for k, v in zip((key, hidden), result) if v})
        return records, {}
    return _IN_PLACE[0], left


# the function -> (what it is given, what it leaves), from assembly's frame, its arguments (and result): each (all the
# records, what else)
_SHAPES = {
    "records._merge": (lambda f, into, meta: (into, {"metas": [meta]}), lambda f, result, *args: (result, {})),
    "labmap.refiled_as": (_HELD[0], lambda f, result, *args: (_held(f), {"refiled": result})),
    "labmap.listed": (lambda f, db, pid, shown, series: (_held(f), {"saved": series}),
                      lambda f, result, *args: (_held(f), {"joined": result})),
    "records._panels": _HELD,
    "encounters.tidy": _HELD,
    "edits.apply": _ANEW,
    "crossmatch.apply": _ANEW,
    "crossmatch.copies": (lambda f, data, apart: (data, {"apart": apart}), lambda f, result, data, apart: (data, {})),
    "crossmatch.unlisted": (lambda f, data, hidden: (data, {"hidden": hidden}),
                            lambda f, result, data, hidden: (data, {})),
    "crossmatch.word_flags": (lambda f, data, hidden: (data, {}), lambda f, result, data, hidden: (data, {})),
    "records._name_units": _IN_PLACE,
    "records._row_series": _IN_PLACE,
    "oop.annotate": (lambda f, db, pid, data, imps: (data, {"payImps": imps}), _ANEW[1]),
    "records._no_huge_money": _IN_PLACE,
    "doccat.annotate": _IN_PLACE,
    "problems.marked": (_HELD[0], lambda f, result, rows: ({**_held(f), "problems": result}, {})),
    "appeals.annotate": _IN_PLACE,
    "medications.assembled": _entries("medications", "hiddenMeds", False),
    "family.assembled": _entries("familyHistory", "hiddenFamily", True),
    "records._lab_names": (_IN_PLACE[0], lambda f, result, data: ({**data, "labNames": result}, {})),
    "units.annotate": _ANEW,
}


def record(run):
    from server import records
    taken, real = _Taken(records._assemble.__code__), {name: target(name) for name in STEPS}
    try:
        for name, function in real.items():
            setattr(_module(name), name.split(".")[1], taken.wrapped(name, function))
        data = records.assemble(run.db, run.pid)
    finally:
        for name, function in real.items():
            setattr(_module(name), name.split(".")[1], function)
    taken.close()
    return None if data is None else taken.steps
