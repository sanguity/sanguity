"""Entries hidden, renamed, dated anew, no longer a stay and moved to another category, by themselves and with those like
them, and as they are listed then (`_corrected.py` says what a line is)"""
from ._corrected import Made, a_correction, an_event, an_import, drawn

CRATE = "actions"
GZIP = True
ACTIONS = ("hide", "rename", "rename", "date", "date", "not_stay", "kind", "kind")
WEIGHTS = {"edit": 12, "similar": 2, "list": 2, "arrive": 2}


def a_profile(*events, edits=(), imports=(1,), settings=()):
    return {"imports": [an_import(n) for n in imports], "events": list(events), "series": [], "results": [], "documents": [], "edits": list(edits), "settings": list(settings)}


def edit(event, action, **more):
    return {"do": "edit", "body": {"event": event, "action": action, **more}}


def by_hand(s):
    """(rows, steps, whether on a phone): a rule each, where drawn steps seldom meet it"""
    visit = lambda n, t="2026-03-01T10:00:00", imp=1, **more: an_event(n, "visit", t, "Made visit", imp=imp, **more)   # noqa: E731
    listed = {"do": "list"}
    # a second correction of a kind takes the first's place; another kind's stays
    yield a_profile(visit(1)), [edit(1, "rename", title="One"), edit(1, "hide"), edit(1, "rename", title="Two"), listed], False
    # a title and a day at what each takes and past it
    yield a_profile(visit(1)), [edit(1, "rename", title=t) for t in ("x", "x" * 300, "x" * 301, "\u00e9" * 300, " \u3000", " y\n")], False
    yield a_profile(visit(1)), [edit(1, "rename", title=t) for t in ("x" * 300, "x" * 301, " ", None)], True
    item = lambda n, *tests, key="day:1", imp=1, **more: an_event(n, "labitem", "2026-03-02T09:00:00", "Panel", {"type": "lab", "rows": [[t, "5", "", "", ""] for t in tests], **more}, imp, key=key)   # noqa: E731
    yield a_profile(item(1, "ALT"), settings=[{"id": 1, "key": "person.birthDate", "profile_id": 1, "user_id": None, "value": None, "sealed": "1980-06-15", "changed": 1, "changed_by": None}]), [
        edit(1, "date", t=t) for t in ("1900-01-01", "1970-01-01", "1980-06-13", "1980-06-14", "2026-11-16", "2026-11-17", "2026-11-17T08:30", "x", "2026-02-30")], False
    # of lab events that share a key each keeps its own correction, by what it holds: its rows' records, else their tests
    both = (item(1, "ALT", "AST", imp=1), item(2, "ast ", "Glucose", imp=2), item(3, "Iron", imp=3), item(4, "Iron", imp=3, keys=["obs:4"]), item(5, imp=3))
    yield a_profile(*both, imports=(1, 2, 3)), [edit(n, "rename", title=f"Report {n}") for n in (3, 4, 1, 2, 5, 3)], False
    # a lab day by those of the lab events it lists, whatever else its list holds
    days = [an_event(n, "lab", "2026-03-02T09:00:00", "Lab draw", {"type": "labday", "ids": ids}, key="labday:1") for n, ids in ((6, [1, 99, "2", None, 2.0]), (7, [3, True]), (8, []))]
    yield a_profile(*both, *days, imports=(1, 2, 3)), [*(edit(n, "hide") for n in (6, 7, 8, 7)), listed], False
    # the same for all those like it, and for what comes in later from the same source alone
    same = [visit(n, f"2026-03-0{n}T10:00:00") for n in (1, 2, 3)]
    later = {"do": "arrive", "rows": {"imports": [an_import(2), an_import(3, "manual")], "events": [visit(11, "2026-04-01", 2), visit(12, "2026-04-02", 3)]}}
    yield a_profile(*same), [{"do": "similar", "event": 1}, edit(1, "kind", k="contact", also=[2], rule=True), listed, later, listed, edit(3, "kind", k="letter", also=[11], rule=True), listed], False
    yield a_profile(*same), [edit(1, "kind", k="contact", rule=True), edit(1, "kind", k="letter", rule=True), edit(2, "kind", k="letter", rule=True), listed], False
    yield a_profile(*same), [edit(1, "rename", title="A", also=[1]), edit(1, "rename", title="B", also=[2, 2, 1]), edit(1, "rename", title="C", also=[]), edit(1, "rename", title="C", rule=True),
                             edit(1, "rename", title="", also=[2]), edit(1, "kind", k="claim", also=[2]), edit(1, "rename", title="D", also=[3, 4])], False
    # two of one minute and title have one key, and so one correction
    yield a_profile(visit(1), visit(2), visit(3)), [edit(1, "rename", title="Twin", also=[2, 3]), listed], False
    # a phone: a day alone keeps the record's hour as the person's clock shows it
    zone = [{"id": 2, "key": "dates.timeZone", "profile_id": None, "user_id": 2, "value": "America/New_York", "sealed": None, "changed": 1, "changed_by": None}]
    times = ("2026-03-01T10:00:00", "2026-03-01T02:30:00Z", "2026-03-01", "2026-03-01T23:30:59+05:30", "March 1, 2026 10:30", "2026-07-01T02:30Z", "1/2/2026")
    yield a_profile(*(visit(n, t) for n, t in enumerate(times, 1)), settings=zone), [edit(n, "date", t=" 2026-03-10 ") for n in range(1, 9)], True
    yield a_profile(visit(1), settings=zone), [edit(1, "date", t="2026-03-10"), edit(1, "date", t="2026-03-10T07:45"), edit(1, "date", t="2026-03-11"), edit(1, "not_stay"), edit(1, "kind", k="letter"),
                                               edit(1, "rename", title="x", also=[1])], True
    # a correction that says nothing of what its record held is replaced by one that does
    old = a_correction(s, 2, "day:1", "rename", None, {"title": "Old"})
    yield a_profile(both[0], both[1], edits=[old], imports=(1, 2)), [edit(2, "rename", title="New"), edit(1, "rename", title="Newer")], False


def lines():
    made = Made()
    for rows, steps, phone in by_hand(made.s):
        yield made.case(rows, steps, phone)
    yield from drawn(made, 331, 110, WEIGHTS, ACTIONS, ("hide", "rename", "date", "kind", "kind_rule", "merge"), phones=("hide", "rename", "date", "date", "kind"))
