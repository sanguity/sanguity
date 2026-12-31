"""Each review an upload went through before it was saved, in order: "rows", the rows layer as it was then; "parsed",
what the importer gave; "answers", what was sent back for it; and "plan", what matching made of it: labmap.plan's
("labmap"), the lab names and unit questions as the review asks them ("labs", "units"), preview.find's ("find"),
crossmatch.for_preview's ("possible"), and "report", what the page is given, corrected_here.py's lines among it.
Nothing where the case had no review.

The reviews are made while the case loads, so watch() is called before it: it looks on as server/jobs.py makes each
and passes everything through."""
import importlib.util, json, os, types

NAME = "matching"
# of a report: how the tables stood by row count and latest id, not part of the plan
STAMPS = ("stamp", "stamp_rev")


def plain(value):
    """value as the recording holds it: a set as a sorted list, a key that is a tuple as its parts joined by "|"."""
    if isinstance(value, dict):
        return {"|".join(map(str, k)) if isinstance(k, tuple) else k: plain(v) for k, v in value.items()}
    if isinstance(value, (set, frozenset)):
        return sorted(map(plain, value))
    if isinstance(value, (list, tuple)):
        return list(map(plain, value))
    return value


def _held(value):
    """value as a waiting preview's file holds it: a copy, so that what matching changes in place isn't in it."""
    return json.loads(json.dumps(value))


def _rows_layer():
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "rows.py")
    spec = importlib.util.spec_from_file_location("recorder_matching_rows", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def watch(run):
    """Look on at the reviews of the uploads that follow; run.matching holds them. Returns what stops it."""
    from server import crossmatch, jobs, labmap, preview, unitreview
    rows = _rows_layer()
    reviews = run.matching = []   # [job id, review]
    run.matching_failed = None
    now = {"job": None, "making": None, "saving": None, "keep": (), "labmap": None, "find": None,
           "possible": None}
    taken = []

    def wrap(module, name, around):
        real = getattr(module, name)
        taken.append((module, name, real))
        setattr(module, name, lambda *args, **kwargs: around(real, *args, **kwargs))

    def noted(take):
        """take(), its failure kept for record(): the import goes on as it would."""
        try:
            take()
        except Exception as e:
            run.matching_failed = run.matching_failed or f"{type(e).__name__}: {e}"   # the first says why

    def review_of(jid):
        return next((r for j, r in reversed(reviews) if j == jid), None)

    def of_job(at):
        """A call whose argument `at` is the job the reviews it makes belong to."""
        def around(real, *args, **kwargs):
            before, now["job"] = now["job"], args[at]
            try:
                return real(*args, **kwargs)
            finally:
                now["job"] = before
        return around

    def lab_plan(real, db, pid, importer, data, keep=()):
        out = real(db, pid, importer, data, keep=keep)
        noted(lambda: now.update(keep=sorted(keep), labmap=_held(plain(out))))
        return out

    def report(real, db, pid, name, data, watched, labs, units=None, people=None, own=None, names=(), about=None):
        review = {}

        def before():
            seen = types.SimpleNamespace(db=db, pid=pid, given=run.given)
            parsed = {"importer": name, "data": data, "watch": watched, "paths": sorted(names), "people": people}
            if now["keep"]:
                parsed["keep"] = now["keep"]
            review.update(rows=rows.record(seen), parsed=_held(parsed), answers=None,
                          plan=_held({"labmap": now["labmap"], "labs": plain(labs), "units": plain(units)}))
        noted(before)
        now["making"] = True
        try:
            out = real(db, pid, name, data, watched, labs, units, people, own, names, about)
        finally:
            now["making"] = False

        def after():
            review["plan"].update(find=_held(plain(now["find"])), possible=_held(plain(now["possible"])),
                                  report=_held({k: v for k, v in plain(out).items() if k not in STAMPS}))
            reviews.append((now["job"], review))
        noted(after)
        return out

    def made(part):
        """What the review being made got from this call."""
        def around(real, *args, **kwargs):
            out = real(*args, **kwargs)
            if now["making"]:
                noted(lambda: now.update({part: plain(out)}))
            return out
        return around

    def saved(part):
        """What the answers made of the plan, as the save works it out."""
        def around(real, *args, **kwargs):
            out = real(*args, **kwargs)
            if (review := review_of(now["saving"])) is not None:
                noted(lambda: review["plan"].setdefault("saved", {}).update({part: _held(plain(out))}))
            return out
        return around

    def save(real, db, j, *args, **kwargs):
        now["saving"] = j["id"]
        try:
            return real(db, j, *args, **kwargs)
        finally:
            now["saving"] = None

    def answered(jid, sent):
        if (review := review_of(jid)) is not None:
            noted(lambda: review.update(answers=_held({k: v for k, v in sent.items() if v})))

    def confirm(real, db, pid, jid, uid, keep=None, ip=None, labs=None, same=None, units=None, agreed=None):
        out = real(db, pid, jid, uid, keep, ip, labs, same, units, agreed)
        answered(jid, {"keep": keep, "labs": labs, "same": same, "units": units})
        return out

    def reread(real, db, pid, jid, money_out, ip=None, choose=None, who=None, columns=None, match_again=False,
               dates=None):
        out = real(db, pid, jid, money_out, ip, choose, who, columns, match_again, dates)
        answered(jid, {"money_out": money_out, "choose": choose, "columns": columns, "match_again": match_again,
                       "dates": dates})
        return out

    def stop():
        while taken:
            setattr(*taken.pop())
    try:
        wrap(jobs, "run", of_job(0))
        wrap(jobs, "_freshen", of_job(2))
        wrap(jobs, "_report", report)
        wrap(jobs, "_save", save)
        wrap(jobs, "confirm", confirm)
        wrap(jobs, "reread", reread)
        wrap(labmap, "plan", lab_plan)
        wrap(labmap, "choices", saved("names"))
        wrap(unitreview, "choices", saved("units"))
        wrap(preview, "find", made("find"))
        wrap(crossmatch, "for_preview", made("possible"))
        wrap(preview, "keep", saved("find"))
    except BaseException:   # none of them left wrapped
        stop()
        raise
    return stop


def record(run):
    from record import Failed
    reviews = [review for _, review in getattr(run, "matching", [])]
    if getattr(run, "matching_failed", None):
        raise Failed(f"a review couldn't be taken down: {run.matching_failed}", reviews)
    return reviews or None


def sections(value):
    """A large recording summed up by review and by what was made: "12 rows", "12 parsed", "12 plan.find"."""
    out = {}
    for number, review in enumerate(value):
        for part, said in review.items():
            if part == "plan":
                out.update({f"{number} plan.{name}": made for name, made in said.items()})
            else:
                out[f"{number} {part}"] = said
    return out
