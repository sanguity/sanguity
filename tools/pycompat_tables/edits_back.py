"""An export's corrections put back, beside those the profile has (`_corrected.py` says what a line is)"""
from ._corrected import Made, a_correction, an_event, drawn
from .edits_made import a_profile

CRATE = "actions"
GZIP = True
ACTIONS = ("hide", "rename", "kind", "merge")
WEIGHTS = {"load": 10, "undo": 3, "edit": 2, "list": 2}


def by_hand(s):
    visit = lambda n: an_event(n, "visit", f"2026-03-0{n}T10:00:00", "Made visit", key=f"made:{n}")   # noqa: E731
    events = [{"id": n, **visit(n)["body"]} for n in (1, 2)]
    load = lambda *edits, **more: {"do": "load", "data": {"events": events, "details": {}, "labs": [], "corrections": {"edits": list(edits)}, **more}}   # noqa: E731
    was = {"k": "visit", "t": "2026-03-01T10:00:00", "title": "Made visit"}
    hide = {"action": "hide", "key": "made:1", "value": {"was": was}, "at": 1700000000, "by": "someone"}
    yield a_profile(visit(1)), [load(hide), load(hide, hide), {"do": "list"}, {"do": "undo", "id": 1}, load(hide, hide)], False
    # a rule's entries are moved by themselves, and one undo takes them all
    rule = {"action": "kind_rule", "key": "rule:made", "value": {"k": "letter", "from": "visit", "title": "Made visit", "source": "upload|csv", "label": "", **{}}, "moved": ["made:1", "made:2", "made:2", "gone"],
            "at": 1700000000, "by": "someone"}
    yield a_profile(visit(1), visit(2)), [load(rule), {"do": "list"}, load(rule), {"do": "undo", "id": 2}], False
    yield a_profile(visit(1), visit(2)), [load({**rule, "value": {**rule["value"], "batch": None}, "by": ""}, {**rule, "key": "rule:other"}), {"do": "undo", "id": 1}], False
    # two records of one key, told apart by what each held, against one here and each other
    held = lambda *what, **more: {"action": "hide", "key": "day:1", "value": {"holds": list(what)}, **more}   # noqa: E731
    for here in (["a", "b"], [], None):
        mine = a_correction(s, 3, "day:1", "hide", None, {} if here is None else {"holds": here})
        yield a_profile(visit(1), edits=[mine]), [load(held("b"), held("c"), held("c"), held("c", "d"), held(), held(5))], False
    merge = {"action": "merge", "key": "made:1", "other": "made:2", "value": {}}
    yield a_profile(visit(1), visit(2)), [load(merge, {**merge, "other": "made:3"}, merge), load({**merge, "other": "made:1"}), load({**merge, "other": None}), load({**hide, "other": "made:2"})], False
    # the first of those in place of each other, by its place in the export
    day = lambda n, first=None, **more: {"action": "result_day", "key": f"pt\x1fn:alt\x1f\x1f2026-03-0{n}\x1f5", "value": {"day": "2026-03-08", "days": 8 - n, "was": {"t": f"2026-03-0{n}"}, **({} if first is None else {"first": first}), **more}}   # noqa: E731
    for first in (0, 1, 2, 3, 9, -1, "1", True):
        yield a_profile(visit(1), edits=[a_correction(s, 7, "x", "hide", None, {})]), [load(day(1), day(2, 1), hide, day(3, first))], False
        yield a_profile(visit(1)), [load(day(1, first))], False
    # each field at what it holds and one past it, of another kind, blank and not there
    good = {"hide": hide, "rename": {**hide, "action": "rename", "value": {"title": "T"}}, "date": {**hide, "action": "date", "value": {"t": "2026-03-01"}}, "merge": merge, "kind": {**hide, "action": "kind", "value": {"k": "letter"}},
            "kind_rule": rule, "result_day": day(1)}
    odd = lambda most=0: [None, "", " ", 5, True, 0, [], {}, [1], {"a": 1}, -1, 253370764799, 253370764800, *(["y" * most, "y" * (most + 1)] if most else [])]   # noqa: E731
    for action, one in good.items():
        for field, most in (("key", 4000), ("at", 0), ("by", 200), ("value", 0), *((("other", 4000),) if action == "merge" else ()), *((("moved", 0),) if action == "kind_rule" else ())):
            if action in ("hide", "merge", "kind_rule") or field == "value":
                yield a_profile(), [load({k: v for k, v in one.items() if k != field}), *(load({**one, field: v}) for v in odd(most))], False
        for field, most in {"rename": (("title", 300), ("was", 0)), "date": (("t", 0),), "kind": (("k", 0), ("batch", 0)), "kind_rule": (("k", 0), ("from", 0), ("title", 300), ("source", 4000), ("batch", 0)),
                            "result_day": (("day", 0), ("days", 0), ("mins", 0), ("was", 0))}.get(action, ()):
            yield a_profile(), [load({**one, "value": {**one["value"], field: v}}) for v in odd(most)], False
    for t in ("2026-03-01T08:30", "2026-03-01T08:30:15", "2026-03-01T08:30:15\n", "2026-02-30", "2026-03-01T08:30Z", "2026-03-01 08:30"):
        yield a_profile(), [load({**good["date"], "value": {"t": t}})], False
    for keys in (["y" * 4000], ["y" * 4001], [" "], [5]):
        yield a_profile(), [load({**rule, "moved": keys})], False
    for what in (None, [], {}, "", "ab", {"a": 1}, [None], [5], [hide, {**hide, "action": "undo"}], [{"action": []}]):
        yield a_profile(), [{"do": "load", "data": {"corrections": {"edits": what}}}], False
    yield a_profile(visit(1)), [load(hide, {**hide, "action": "date", "value": {"t": "2026-03-01"}}, {**good["rename"], "value": {"title": "T", "was": was}}), {"do": "undo", "id": 1}], True


def lines():
    made = Made()
    for rows, steps, phone in by_hand(made.s):
        yield made.case(rows, steps, phone)
    yield from drawn(made, 334, 120, WEIGHTS, ACTIONS, ("hide", "rename", "kind", "merge"), steps=4)
