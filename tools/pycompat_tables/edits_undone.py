"""Entries merged, and corrections of every kind undone, with all that were made at once with them (`_corrected.py` says
what a line is)"""
from ._corrected import Made, a_correction, an_event, drawn
from .edits_made import a_profile, edit

CRATE = "actions"
GZIP = True
ACTIONS = ("merge", "merge", "merge", "merge", "hide", "rename", "date", "not_stay", "kind", "kind")
WEIGHTS = {"edit": 9, "undo": 7, "list": 2, "arrive": 1}


def by_hand(s):
    visit = lambda n, k="visit", detail=None, **more: an_event(n, k, f"2026-03-0{n}T10:00:00", "Made visit", detail, **more)   # noqa: E731
    undo = lambda n: {"do": "undo", "id": n}   # noqa: E731
    listed = {"do": "list"}
    same = [visit(1), visit(2), visit(3)]
    # one undo of any of them takes the whole batch and its rule
    for which in (1, 2, 3):
        yield a_profile(*same), [edit(1, "kind", k="contact", also=[2], rule=True), edit(3, "hide"), undo(which), listed, undo(which)], False
    # a file the other holds stays in sight: two copies of one are one, whatever else isn't
    file = lambda n, doc, kind="file": visit(n, "document", {"type": kind, "url": f"/documents/{doc}"})   # noqa: E731
    docs = [{"id": i, "profile_id": 1, "path": "made up", "ext": "pdf", "import_id": None, "sha": sha, "rules_run": 0} for i, sha in (("a", "x"), ("b", "x"), ("c", "y"), ("d", None), ("e", ""), ("f", ""))]
    held = (file(1, "a"), file(2, "b"), file(3, "c"), file(4, "d"), file(5, "e"), visit(6, detail={"type": "visit"}), visit(7), file(8, "f"), file(9, "gone"))
    for a, b in ((1, 2), (1, 3), (1, 4), (4, 1), (5, 8), (6, 1), (1, 6), (7, 1), (9, 1), (1, 9)):
        yield {**a_profile(*held), "documents": docs}, [edit(a, "merge", other=b), listed], False
    # a file merged in before counts as the first's own
    yield {**a_profile(*held), "documents": docs}, [edit(7, "merge", other=1), edit(7, "merge", other=3), edit(7, "merge", other=2)], False
    # the same two merged again are merged once, and one merged with two keeps both
    yield a_profile(*same), [edit(1, "merge", other=2), edit(1, "merge", other=3), edit(1, "merge", other=2), listed, undo(1), undo(2), undo(3)], False
    # one that says another thing of its batch, its record or its title, and one that is no object
    for value in ({"batch": 5, "was": {"k": "visit"}}, {"batch": "", "was": {"title": "T"}}, {"batch": ["a"]}, {"was": {}}, {}, None, [], "x", 5, {"title": "x"}):
        rows = [a_correction(s, 1, "made:1", "hide", None, value), a_correction(s, 2, "made:2", "rename", None, {"batch": 5, "title": "y", "was": {"k": "visit", "title": "U"}}), a_correction(s, 3, "made:3", "kind", None, {"batch": ["a"], "k": "letter"})]
        yield a_profile(*same, edits=rows), [undo(1), undo(2)], False
    yield a_profile(*same, edits=[a_correction(s, 1, "rule:x", "kind_rule", None, {"k": "letter", "from": "visit", "title": "T", "source": "upload|csv"})]), [listed, undo(1)], False
    yield a_profile(*same), [edit(1, "hide"), edit(2, "rename", title="x"), undo(1), undo(2)], True


def lines():
    made = Made()
    for rows, steps, phone in by_hand(made.s):
        yield made.case(rows, steps, phone)
    yield from drawn(made, 332, 110, WEIGHTS, ACTIONS, ("hide", "rename", "date", "kind", "kind_rule", "merge"), phones=("hide", "rename", "date"))
