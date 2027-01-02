"""Acts (acts.py): visit prep and the emergency card. A prep made for an appointment, moved, matched to its visit,
marked done and removed; its items of each kind, shared or Only me, changed, moved, carried and followed up; a draft
of questions written out as items at its writer's first change; each person's own items never another's, whatever
their role. The card saved, previewed, printed and shown."""
import datetime

from acts import Parts

AT = datetime.datetime(2026, 11, 15, 12, tzinfo=datetime.timezone.utc).timestamp()

MODULES = ("visitprep", "routes_prep", "routes_emergency", "ecard", "emergency")
ROUTES = ("prep", "emergency")
UNREACHED = {
    "the route's shape refuses it first, with 422": (
        "ecard.check: raise ValueError(\"The emergency card must be an object.\")",
    ),
    "the path's prep is looked up first, in the same transaction": (
        "visitprep.candidates: raise NotHere(NO_PREP)",
        "visitprep._prep_body: raise NotHere(NO_PREP)",
        "visitprep.move: raise NotHere(NO_PREP)",
    ),
    "only loading an export reaches it: for the imports' cases": (
        "visitprep._export_item: raise PrepError(EXPORT_SHAPE)",
        "visitprep._export_item: raise PrepError(KIND_SAID)",
        "visitprep._export_items: raise PrepError(EXPORT_SHAPE)",
        "visitprep.from_export: raise PrepError(EXPORT_SHAPE)",
        "visitprep.from_export: raise PrepError(EXPORT_APPT)",
        "visitprep.from_export: raise PrepError(EXPORT_VISIT)",
        "visitprep.from_export: raise PrepError(EXPORT_DONE)",
        "visitprep.own_from_export: raise PrepError(EXPORT_SHAPE)",
        "visitprep.own_from_export: raise PrepError(EXPORT_APPT)",
    ),
}
MEANWHILE = "the membership another connection changes as the change begins (a step before it)"
REFUSED_WRITES = (
    (403, r"/emergency$", MEANWHILE),
    (404, r"/prep/[0-9]+$", MEANWHILE),
)
# requests whose answer stays whole where the case keeps only a part: each route's answer whole once
WHOLE = {
    "acts/card": (
        ("GET", r"/emergency$"),
        ("POST", r"/emergency/image$"),
        ("POST", r"/emergency/preview$"),
    ),
    "acts/prep": (
        ("DELETE", r"/prep/[^/]+$"),
        ("POST", r"/prep/[^/]+/items/[^/]+/followup$"),
        ("PUT", r"/prep/[^/]+$"),
        ("PUT", r"/prep/[^/]+/items/[^/]+$"),
    ),
    "acts/prep-draft": (
        ("DELETE", r"/prep/[^/]+/items/[^/]+$"),
    ),
    "acts/prep-items": (
        ("POST", r"/followups$"),
        ("POST", r"/journal$"),
        ("POST", r"/prep/[^/]+/carry$"),
    ),
    "acts/prep-moved": (
        ("POST", r"/edits/result-day$"),
        ("POST", r"/imports/[^/]+/undo$"),
    ),
    "acts/prep-today": (
        ("PUT", r"/settings/[^/]+$"),
    ),
}

FIRST, SECOND, THIRD = "upcoming|made:appt1", "upcoming|made:appt2", "upcoming|made:appt3"


def cases(fixtures):
    return []   # record.py's cases: none of these is one


def acts_cases():
    late = datetime.datetime(2026, 11, 15, 3, tzinfo=datetime.timezone.utc).timestamp()   # the 14th in New York
    return [(f"acts/{name}", "UTC", AT, play) for name, play in (
        ("prep", preps), ("prep-items", items), ("prep-draft", draft), ("card", card), ("card-lines", card_lines),
        ("prep-moved", moved_since), ("prep-second", second_profile))] + [
        ("acts/prep-today", "America/New_York", late, today)]


def today(s):
    """The appointment's day is today where the server is and past for a person whose time zone is Tokyo, and a card
    saved then is dated by the person's day."""
    records = _records()
    records["upcoming"][0]["t"] = "2026-11-14T10:00:00"
    records["events"] = []   # no visit yet: "since" goes back its default days
    records["details"] = {}
    records["labs"].append({"name": "Zinc", "unit": "ug/dL", "panel": "Made", "key": "made:zinc",
                            "pts": [["2026-11-01", 200, 60, 120]], "txt": []})
    records["labs"].append({"name": "Made culture", "unit": "", "panel": "Made", "key": "made:culture", "pts": [],
                            "txt": [["2026-11-01", "Positive", "Negative", True]]})
    s.records(records)
    s.ask("editor", "PUT", "settings/dates.timeZone", {"value": "Asia/Tokyo"})
    s.brief({})
    brief(s, s.ask("editor", "PUT", "emergency", {"card": {"name": "Made Person"}}))
    s.ask("editor", "POST", "prep", {"appt_ident": FIRST}, want=404)
    brief(s, s.ask("owner", "POST", "prep", {"appt_ident": FIRST}, want=201))
    s.ask("editor", "GET", "prep")
    one = s.ask("owner", "POST", "prep", {"appt_ident": SECOND}, want=201)["id"]
    s.brief({"id": one})
    s.ask("owner", "GET", f"prep/{one}/candidates")
    path = f"prep/{one}/items"
    brief(s, s.ask("owner", "POST", path, {"kind": "result", "ref": {"name": "Made culture", "unit": "", "d": "2026-11-01", "words": True}},
                   want=201))
    brief(s, s.ask("owner", "POST", path, {"kind": "result", "ref": {"name": "ALT", "unit": "U/L", "d": "2026-11-01"}}, want=201))
    s.ask("owner", "POST", path, {"kind": "result", "ref": {"name": "Made culture", "unit": "", "d": "2025-01-01", "words": True}}, want=404)
    s.ask("owner", "GET", f"prep/{one}/candidates")
    s.ask("owner", "GET", "prep")
    # a key lab comes first among those flagged alike
    s.ask("owner", "PUT", "settings/overview.keyLabs", {"value": ["Zinc"]})
    s.brief({})
    s.ask("owner", "GET", f"prep/{one}/candidates")
    # follow-ups by their due day, whatever the order they were made in
    for text, due in (("Later", "2026-12-20"), ("Sooner", "2026-12-01")):
        s.ask("owner", "POST", "followups", {"text": text, "due": due}, want=201)
        s.brief({})
    s.ask("owner", "GET", f"prep/{one}/candidates")
    for method, to, body, want in (("POST", "prep", {"appt_ident": 1}, 422), ("PUT", f"prep/{one}", {"done": "maybe"}, 422),
                                   ("PUT", f"prep/{one}", {"done": "true"}, 200), ("POST", f"prep/{one}/carry", {"items": ["1"]}, 422),
                                   ("POST", path, {"kind": 1}, 422), ("PUT", f"{path}/1", {"position": -1}, 422),
                                   ("PUT", f"{path}/1", {"position": 10_001}, 422),
                                   ("POST", f"{path}/1/followup", {"text": 1}, 422)):
        got = s.ask("owner", method, to, body, want=want)
        if want != 422:
            s.brief({})
    s.ask(None, "DELETE", f"prep/{one}", want=401)
    s.ask("owner", "PUT", f"prep/general/items/{2 ** 63}", {"state": "asked"}, want=404)
    s.ask("owner", "PUT", "prep/general/items/-999999999999999999999999", {"state": "asked"}, want=404)

    def blank(db):
        from server import crypto, db as dbm
        import json
        with dbm.transaction(db):
            who = db.execute("SELECT id FROM users WHERE username='recorder'").fetchone()[0]
            db.execute("INSERT INTO visit_prep_items(prep_id, profile_id, private_to, position, body, created_by, created_name, "
                       "created) VALUES(NULL, ?, ?, 0, ?, ?, 'recorder', ?)", (s.pid, who, crypto.enc(json.dumps("\n")), who, dbm.now()))
    s.step("an empty draft of the owner's", blank)
    brief(s, s.ask("owner", "POST", "prep/general/items", {"kind": "note", "text": "After the empty draft"}, want=201))
    s.ask("owner", "PUT", "emergency", {"card": []}, want=422)
    s.ask("owner", "POST", "emergency/pdf", {"paper": "legal"}, want=422)
    s.ask("owner", "POST", "emergency/image", {"wallet": 2}, want=422)


def _records():
    appts = [{"t": f"2026-{day}T10:00:00", "title": f"Made-up appointment {n}", "who": "Dr Made", "where": "Made Clinic",
              "key": f"made:appt{n}"} for n, day in ((1, "11-20"), (2, "12-01"), (3, "12-10"))]
    return {"events": [{"id": 1, "k": "visit", "t": "2026-10-01T09:00:00", "title": "Made-up earlier visit", "key": "made:v0"},
                       {"id": 2, "k": "visit", "t": "2026-11-20T10:00:00", "title": "Made-up visit", "key": "made:v1"}],
            "details": {"2": {"who": "Dr Made", "where": "Made Clinic"}}, "costs": [], "upcoming": appts,
            "labs": [{"name": "ALT", "unit": "U/L", "panel": "Made", "key": "made:alt", "pts": [["2026-11-01", 80, 5, 40]],
                      "txt": []}]}


def brief(s, answer):
    """The last step's answer, the visit prep whole, kept as what it says of the change."""
    s.brief({k: answer[k] for k in ("id", "made", "carried", "removed", "followup", "role", "only_me")
                                       if k in answer})


def rev(answer, iid):
    """The version of item iid in an answer's visit prep."""
    for group in [answer.get("general") or {}, *(answer.get("preps") or [])]:
        for x in group.get("items") or []:
            if x["id"] == iid:
                return x["rev"]
    raise AssertionError(f"no item {iid}")


def preps(s):
    s.records(_records())
    for by, want in (("none", 404), (None, 401)):
        s.ask(by, "POST", "prep", {"appt_ident": FIRST}, want=want)
        s.ask(by, "GET", "prep", want=want)
    made = s.ask("viewer", "POST", "prep", {"appt_ident": FIRST}, want=201)
    one = made["id"]
    brief(s, s.ask("editor", "POST", "prep", {"appt_ident": FIRST}, want=200))
    two = s.ask("owner", "POST", "prep", {"appt_ident": SECOND}, want=201)["id"]
    s.ask("editor", "POST", "prep", {"appt_ident": "upcoming|gone"}, want=404)
    for by, want in (("viewer", 403), ("none", 404)):
        s.ask(by, "PUT", f"prep/{one}", {"done": True}, want=want)
        s.ask(by, "DELETE", f"prep/{one}", want=want)
    for bad in ("999", "x", "general"):
        s.ask("editor", "PUT", f"prep/{bad}", {"done": True}, want=404)
        s.ask("editor", "DELETE", f"prep/{bad}", want=404)
    s.ask("editor", "PUT", f"prep/{one}", {"appt_ident": SECOND}, want=409)
    s.ask("editor", "PUT", f"prep/{one}", {"appt_ident": "upcoming|gone"}, want=404)
    brief(s, s.ask("editor", "PUT", f"prep/{two}", {"appt_ident": THIRD}))
    brief(s, s.ask("editor", "PUT", f"prep/{two}", {"appt_ident": THIRD}))   # its own already: nothing logged
    for done in (True, True, False, True):
        brief(s, s.ask("owner", "PUT", f"prep/{one}", {"done": done}))
    # before its day has passed no visit is offered, and none can be named
    s.ask("editor", "PUT", f"prep/{one}", {"visit": {"id": 2}}, want=404)
    s.clock(datetime.datetime(2026, 11, 22, 12, tzinfo=datetime.timezone.utc).timestamp())
    s.ask("viewer", "GET", f"prep/{one}/match")
    for visit in ({"id": 1}, {"id": "x"}, {}):
        s.ask("editor", "PUT", f"prep/{one}", {"visit": visit}, want=404)
    for visit in ({"id": 2}, {"id": 2}, None, {"id": 2}):
        brief(s, s.ask("editor", "PUT", f"prep/{one}", {"visit": visit}))
    asked = s.ask("editor", "POST", f"prep/{one}/items", {"kind": "question", "text": "After the visit?"}, want=201)
    brief(s, asked)
    brief(s, s.ask("editor", "PUT", f"prep/{one}/items/{asked['id']}", {"state": "asked"}))
    got = s.ask("editor", "POST", f"prep/{one}/items/{asked['id']}/followup", {"text": "About the visit", "due": "2026-12-05"}, want=201)
    s.brief({"followup": got["followup"]})
    # removing: an editor's while its shared items are all their own, else an owner's; another's Only me items stay theirs
    for by, private in (("owner", False), ("editor", False), ("owner", True), ("viewer", True)):
        brief(s, s.ask(by, "POST", f"prep/{two}/items", {"kind": "question", "text": "Made up?", "private": private}, want=201))
    s.ask("editor", "DELETE", f"prep/{two}", want=403)
    brief(s, s.ask("owner", "DELETE", f"prep/{two}"))
    brief(s, s.ask("editor", "DELETE", f"prep/{one}"))
    s.fill("visit_preps", s.ask("editor", "POST", "prep", {"appt_ident": THIRD}, want=201)["id"], 199)
    s.ask("editor", "POST", "prep", {"appt_ident": THIRD}, want=200)
    brief(s, {})
    s.ask("editor", "POST", "prep", {"appt_ident": SECOND}, want=400)


def items(s):
    s.records(_records())
    one = s.ask("editor", "POST", "prep", {"appt_ident": FIRST}, want=201)["id"]
    two = s.ask("editor", "POST", "prep", {"appt_ident": SECOND}, want=201)["id"]
    journal = s.ask("editor", "POST", "journal", {"kind": "note", "t": "2026-11-10", "note": "Made up"}, want=201)["id"]
    s.brief({"id": journal})
    follow = s.ask("editor", "POST", "followups", {"text": "Made-up follow-up", "due": "2026-12-01"}, want=201)["id"]
    s.brief({"id": follow})
    s.short()
    path = f"prep/{one}/items"
    s.ask("editor", "GET", f"prep/{one}/candidates")
    for by, want in (("none", 404), (None, 401)):
        s.ask(by, "POST", path, {"kind": "note", "text": "x"}, want=want)
        s.ask(by, "PUT", f"{path}/1", {"state": "asked"}, want=want)
        s.ask(by, "DELETE", f"{path}/1", want=want)
        s.ask(by, "POST", f"prep/{one}/carry", {"items": [1], "to": "general"}, want=want)
        s.ask(by, "POST", f"{path}/1/followup", {"text": "x"}, want=want)

    def new(body, by="editor", to=path):
        got = s.ask(by, "POST", to, body, want=201)
        brief(s, got)
        return got["id"]
    question = new({"kind": "question", "text": "  A made-up question?  "})
    note = new({"kind": "note", "text": "A made-up note", "state": "not_asked"}, "owner")
    entry = new({"kind": "journal", "ref": {"id": journal, "other": 1}})
    result = new({"kind": "result", "ref": {"name": "ALT", "unit": "U/L", "d": "2026-11-01"}, "text": "High?"})
    follows = new({"kind": "followup", "ref": {"id": follow}})
    mine = new({"kind": "question", "text": "Only mine?", "private": True}, "owner")
    seen = new({"kind": "question", "text": "A viewer's own?"}, "viewer")
    new({"kind": "question", "text": "In the general prep?"}, to="prep/general/items")
    s.ask("viewer", "POST", path, {"kind": "note", "text": "Shared", "private": False}, want=403)
    for bad in ({"kind": "idea", "text": "x"}, {"kind": "question", "text": " "}, {"kind": "note", "text": "x" * 1001},
                {"kind": "journal", "text": "x" * 1001, "ref": {"id": journal}}, {"kind": "note", "text": "x", "answer": "x" * 2001},
                {"kind": "note", "text": "x", "state": "maybe"}, {"kind": "journal", "ref": {"id": 0}},
                {"kind": "journal", "ref": None}, {"kind": "result", "ref": {"name": "ALT"}}):
        s.ask("editor", "POST", path, bad, want=400)
    for bad in ({"kind": "journal", "ref": {"id": 999}}, {"kind": "followup", "ref": {"id": 999}},
                {"kind": "result", "ref": {"name": "ALT", "unit": "U/L", "d": "2026-01-01"}}):
        s.ask("editor", "POST", path, bad, want=404)
    new({"kind": "note", "text": "x" * 1000, "answer": "x" * 2000, "position": 0, "carried_from": mine, "followup": 999})
    # each change, by what the page read
    got = s.ask("editor", "GET", "prep")
    change = f"{path}/{question}"
    for by, body in (("viewer", {"state": "asked"}), ("viewer", {"private": True})):
        s.ask(by, "PUT", change, body, want=403)
    s.ask("editor", "PUT", f"{path}/{seen}", {"state": "asked"}, want=404)     # another's Only me item isn't there
    s.ask("owner", "DELETE", f"{path}/{seen}", want=404)
    s.ask("editor", "PUT", f"{path}/999", {"state": "asked"}, want=404)
    s.ask("editor", "PUT", f"prep/{two}/items/{question}", {"state": "asked"}, want=404)
    s.ask("viewer", "DELETE", change, want=403)
    s.ask("editor", "PUT", change, {"text": "Changed"}, want=409)              # words need the version read
    s.ask("editor", "PUT", change, {"text": "Changed", "was": "x"}, want=409)
    after = s.ask("editor", "PUT", change, {"text": "Changed?", "was": rev(got, question)})
    brief(s, after)
    brief(s, s.ask("editor", "PUT", change, {"answer": "Made answer", "state": "asked", "was": rev(after, question)}))
    brief(s, s.ask("editor", "PUT", change, {"state": "asked"}))               # held already: nothing logged
    for position in (3, 10_000, 0):
        brief(s, s.ask("editor", "PUT", change, {"position": position}))
    s.ask("editor", "PUT", f"{path}/{note}", {"private": True}, want=403)      # only its writer takes a shared one back
    brief(s, s.ask("owner", "PUT", f"{path}/{note}", {"private": True}))
    brief(s, s.ask("owner", "PUT", f"{path}/{note}", {"private": False}))
    s.ask("viewer", "PUT", f"{path}/{seen}", {"private": False}, want=403)
    for bad in ({"state": "maybe"}, {"state": "x" * 20}):
        s.ask("editor", "PUT", change, bad, want=400)
    # carried to another prep: only what was marked not asked
    for by, body, to, want in (("editor", {"items": [question], "to": str(two)}, one, 400),
                               ("editor", {"items": [note], "to": str(one)}, one, 400),
                               ("editor", {"items": [seen], "to": str(two)}, one, 404),
                               ("viewer", {"items": [note], "to": str(two)}, one, 403),
                               ("editor", {"items": [note], "to": "999"}, one, 404)):
        s.ask(by, "POST", f"prep/{to}/carry", body, want=want)
    for by in ("editor", "editor"):                                            # once: carried already, not again
        brief(s, s.ask(by, "POST", f"prep/{one}/carry", {"items": [note, note], "to": str(two)}))
    brief(s, s.ask("viewer", "PUT", f"{path}/{seen}", {"state": "not_asked"}))
    brief(s, s.ask("viewer", "POST", f"prep/{one}/carry", {"items": [seen], "to": "general"}))
    # a follow-up from a question asked
    body = {"text": "From the question", "due": "2026-12-20"}
    for by, want in (("viewer", 403),):
        s.ask(by, "POST", f"{change}/followup", body, want=want)
    s.ask("editor", "POST", f"{path}/{note}/followup", body, want=400)
    s.ask("editor", "POST", f"{change}/followup", {"text": " "}, want=400)
    got = s.ask("editor", "POST", f"{change}/followup", body, want=201)
    s.brief({"followup": got["followup"]})
    s.ask("editor", "POST", f"{change}/followup", body, want=409)
    theirs = new({"kind": "question", "text": "The owner's, asked?", "state": "asked"}, "owner")
    got = s.ask("owner", "POST", f"{path}/{theirs}/followup", body, want=201)
    s.brief({"followup": got["followup"]})
    left = new({"kind": "note", "text": "Not asked of the owner's", "state": "not_asked"}, "owner")
    brief(s, s.ask("owner", "POST", f"prep/{one}/carry", {"items": [left], "to": str(two)}))
    general = new({"kind": "question", "text": "Asked in general?", "state": "asked"}, to="prep/general/items")
    got = s.ask("editor", "POST", f"prep/general/items/{general}/followup", body, want=201)
    s.brief({"followup": got["followup"]})
    # removed, and put back by an Undo
    for iid in (entry, result, follows):
        brief(s, s.ask("editor", "DELETE", f"{path}/{iid}"))
    brief(s, s.ask("viewer", "DELETE", f"{path}/{seen}"))
    new({"kind": "question", "text": "Put back?", "carried_from": question, "followup": got["followup"], "position": 1})
    s.fill("visit_prep_items", question, 60)
    s.ask("editor", "POST", path, {"kind": "note", "text": "One more"}, want=400)
    s.ask("editor", "POST", f"prep/{one}/carry", {"items": [note], "to": "general"}, want=200)
    brief(s, {})


def draft(s):
    """A draft of questions moved from an older version: one row of the general prep, its writer's alone."""
    ids = {r["username"]: r["id"] for r in s.db.execute("SELECT id, username FROM users")}

    def moved(db):
        from server import crypto, db as dbm
        import json
        with dbm.transaction(db):
            for name, text in (("editor", "First made question?\nSecond made question?\nThird?"),
                               ("viewer", "A viewer's made question?"), ("recorder", "The owner's made question?")):
                db.execute("INSERT INTO visit_prep_items(prep_id, profile_id, private_to, position, body, created_by, created_name, "
                           "created) VALUES(NULL, ?, ?, 0, ?, ?, ?, ?)",
                           (s.pid, ids[name], crypto.enc(json.dumps(text)), ids[name], name, dbm.now()))
    s.records(_records())
    s.step("a draft of questions of the editor's, the viewer's and the owner's", moved)
    general = "prep/general/items"
    got = s.ask("editor", "GET", "prep")
    lines = got["general"]["items"]
    first, second, third = (x["id"] for x in lines)
    s.ask("viewer", "PUT", f"{general}/{first}", {"state": "asked"}, want=404)       # another's line isn't there
    one = s.ask("editor", "POST", "prep", {"appt_ident": FIRST}, want=201)["id"]
    s.ask("editor", "PUT", f"prep/{one}/items/{first}", {"state": "asked"}, want=404)
    s.ask("editor", "PUT", f"{general}/{first}", {"text": "x", "was": "x"}, want=409)
    s.ask("editor", "PUT", f"{general}/{first - 100}", {"text": "x", "was": "x"}, want=404)
    s.ask("editor", "PUT", f"{general}/{first - 100}", {"state": "asked"}, want=404)
    # the first change with words, by the version read: the draft is written out as items
    brief(s, s.ask("editor", "PUT", f"{general}/{second}", {"text": "Second, changed?", "was": lines[1]["rev"]}))
    s.ask("editor", "PUT", f"{general}/{third}", {"text": "Third, changed?", "was": lines[2]["rev"]}, want=409)
    s.ask("editor", "PUT", f"{general}/{first}", {"state": "asked"}, want=404)       # its line's number is gone
    # each of the others unfolds at its writer's first write
    brief(s, s.ask("viewer", "POST", general, {"kind": "question", "text": "And another?"}, want=201))
    theirs = s.ask("owner", "GET", "prep")["general"]["items"]
    mine = next(x["id"] for x in theirs if x["id"] < 0)
    brief(s, s.ask("owner", "DELETE", f"{general}/{mine}"))


def card(s):
    s.records(_records())
    for by, want in (("viewer", 403), ("none", 404), (None, 401)):
        s.ask(by, "PUT", "emergency", {"card": {}}, want=want)
    for by, want in (("none", 404), (None, 401)):
        for end in ("preview", "pdf", "image"):
            s.ask(by, "POST", f"emergency/{end}", {"card": {}}, want=want)
    empty = s.ask("viewer", "GET", "emergency")
    s.brief({"version": empty["version"]})

    def kept(answer):
        s.brief({k: answer[k] for k in ("card", "version", "newSince") if k in answer})
    for by in ("viewer", "editor", "owner"):
        got = s.ask(by, "POST", "emergency/preview", {"card": {"name": "Made Person"}})
        s.brief({"qr": got["qr"]["text"]})
    saved = s.ask("editor", "PUT", "emergency", {"card": {"name": "Made Person", "details": {"language": "Made"}},
                                                 "was": empty["version"]})
    kept(saved)
    s.ask("owner", "PUT", "emergency", {"card": {"name": "Other"}, "was": empty["version"]}, want=409)
    kept(s.ask("owner", "PUT", "emergency", {"card": {"name": "Made Person"}}))
    s.ask("editor", "PUT", "emergency", {"card": {"name": 1}}, want=400)
    s.ask("viewer", "POST", "emergency/preview", {"card": {"name": 1}}, want=400)
    now = s.ask("viewer", "GET", "emergency")
    s.brief({"version": now["version"]})
    text = s.ask("viewer", "POST", "emergency/preview", {"card": now["card"]})["qr"]["text"]
    s.brief({"qr": text})
    grid = ["01" * 10 + "0"] * 21
    for bad in (["0"], ["2" * 21] * 21, [1] * 21):
        s.ask("viewer", "POST", "emergency/pdf", {"qr": bad, "qrText": text}, want=400 if bad != [1] * 21 else 422)
    s.ask("viewer", "POST", "emergency/pdf", {"qr": grid, "qrText": "other"}, want=409)
    s.ask("viewer", "POST", "emergency/pdf", {"was": empty["version"]}, want=409)
    for by, body in (("viewer", {"was": now["version"]}), ("editor", {"form": "wallet", "paper": "a4", "qr": grid, "qrText": text}),
                     ("owner", {})):
        got = s.ask(by, "POST", "emergency/pdf", body)
        s.steps[-1]["answer"] = {"bytes": len(got), "sha": s.digest(got)}
    for by, body in (("viewer", {}), ("editor", {"wallet": True}), ("owner", {})):
        got = s.ask(by, "POST", "emergency/image", body)
        s.brief({"filename": got["filename"]})


def card_lines(s):
    """A card with lines, a section of one's own, its order, what is printed and what is on the lock screen, its text
    cleaned, and each limit."""
    s.records(_records())
    lines = [{"text": "A made-up allergy"}, {"text": "Another made-up one", "from": "0123456789abcdef"}, "A third",
             {"text": "  "}, {"text": "Made\u202e\u0007Lab", "from": "not a key"}]
    card = {"name": "Made\u202e\u0007Lab", "details": {"language": "Made\u202e\u0007Lab"},
            "detailsFrom": {"language": "abc123", "dob": "abc123"},
            "order": ["custom-1", "allergies", "nothing", "allergies", "alerts"],
            "sections": {"allergies": {"print": False, "lock": False, "lines": lines},
                         "alerts": {"lines": [{"text": "A made-up alert"}]},
                         "custom-1": {"heading": " Made\u202e\u0007section ", "print": True, "lock": True,
                                      "lines": [{"text": "Of its own", "from": "abc123"}]},
                         "custom-2": {"heading": " ", "lines": [{"text": "Dropped"}]}, "other": {"lines": ["Dropped"]}},
            "qr": {"on": False, "lock": True}, "seen": ["abc", "abc", "not a key", 3], "saved": "2020-01-01"}
    s.ask("editor", "PUT", "emergency", {"card": card})
    now = s.ask("viewer", "GET", "emergency")
    s.brief({"version": now["version"]})
    got = s.ask("viewer", "POST", "emergency/preview", {"card": now["card"]})
    s.brief({"qr": got["qr"]["text"]})
    got = s.ask("viewer", "POST", "emergency/pdf", {})
    s.steps[-1]["answer"] = {"bytes": len(got), "sha": s.digest(got)}
    brief(s, s.ask("editor", "PUT", "emergency", {"card": {"qr": {"on": True, "lock": True}}}))
    full = {"lines": [f"Made line {n}" for n in range(40)]}
    brief(s, s.ask("editor", "PUT", "emergency", {"card": {"sections": {"allergies": full}}}))
    brief(s, s.ask("editor", "PUT", "emergency", {"card": {"sections": {"allergies": {"lines": ["x" * 300]}}}}))
    for bad in ({"sections": {"allergies": {"lines": ["x"] * 41}}}, {"sections": {"allergies": {"lines": ["x" * 301]}}},
                {"sections": {"allergies": {"lines": "x"}}}, {"sections": {"custom-1": {"heading": "x" * 41}}},
                {"name": "x" * 121}, {"details": {"donor": 1}}):
        s.ask("editor", "PUT", "emergency", {"card": bad}, want=400)
    s.meanwhile("editor", "viewer")
    s.ask("editor", "PUT", "emergency", {"card": {"name": "Late"}}, want=403)


def moved_since(s):
    """What a prep holds after the records change: an appointment moved, a result's day fixed, visits a day either side,
    an answer emptied, and the most items as each person counts them."""
    records = _records()
    records["events"] += [{"id": 3, "k": "visit", "t": "2026-12-02T10:00:00", "title": "Made-up visit a day after", "key": "made:v2"},
                          {"id": 4, "k": "visit", "t": "2026-12-09T10:00:00", "title": "Made-up visit a day before", "key": "made:v3"}]
    records["details"].update({str(n): {"who": "Dr Made", "where": "Made Clinic"} for n in (3, 4)})
    first, = s.records(records)
    one = s.ask("editor", "POST", "prep", {"appt_ident": FIRST}, want=201)["id"]
    two = s.ask("editor", "POST", "prep", {"appt_ident": SECOND}, want=201)["id"]
    three = s.ask("editor", "POST", "prep", {"appt_ident": THIRD}, want=201)["id"]
    path = f"prep/{one}/items"
    s.ask("editor", "POST", path, {"kind": "result", "ref": {"name": "ALT", "unit": "U/L", "d": "2026-11-01"}}, want=201)
    made = s.ask("editor", "POST", path, {"kind": "question", "text": "Made up?", "answer": "An answer"}, want=201)
    brief(s, s.ask("editor", "PUT", f"{path}/{made['id']}", {"answer": "", "was": rev(made, made["id"])}))
    s.ask("editor", "POST", "edits/result-day", {"imp": first, "test": "ALT", "unit": "U/L", "t": "2026-11-01", "value": "80", "day": "2026-10-30"}, want=201)
    s.brief({})
    s.ask("editor", "GET", "prep")
    mine = s.ask("viewer", "POST", "prep/general/items", {"kind": "note", "text": "Only mine", "private": True}, want=201)["id"]
    s.brief({"id": mine})
    s.short()
    s.fill("visit_prep_items", mine, 59)
    brief(s, s.ask("editor", "POST", "prep/general/items", {"kind": "note", "text": "Still room"}, want=201))
    s.ask("viewer", "POST", "prep/general/items", {"kind": "note", "text": "No room", "private": True}, want=400)
    s.ask("editor", "POST", f"imports/{first}/undo")
    s.brief({})
    later = {**records, "upcoming": [{**records["upcoming"][0], "t": "2026-11-25T15:30:00"}, *records["upcoming"][1:]]}

    def again(db):
        from server import db as dbm, records as rec
        with dbm.transaction(db):
            rec.store(db, s.pid, later, "upload")
    s.step("the records come again with the first appointment moved", again)
    brief(s, s.ask("editor", "POST", "prep", {"appt_ident": FIRST}, want=200))
    s.ask("editor", "GET", "prep")
    s.clock(datetime.datetime(2026, 12, 20, 12, tzinfo=datetime.timezone.utc).timestamp())
    for pid in (one, two, three):
        s.ask("viewer", "GET", f"prep/{pid}/match")
    s.meanwhile("editor")
    s.ask("editor", "PUT", f"prep/{one}", {"done": True}, want=404)


def second_profile(s):
    """A second profile of the editor's, asked with the ids of the first's preps and items."""
    s.records(_records())
    one = s.ask("owner", "POST", "prep", {"appt_ident": FIRST}, want=201)["id"]
    item = s.ask("owner", "POST", f"prep/{one}/items", {"kind": "question", "text": "The first's?"}, want=201)["id"]
    s.brief({})
    general = s.ask("owner", "POST", "prep/general/items", {"kind": "question", "text": "In general?", "state": "not_asked"}, want=201)
    gid = general["general"]["items"][-1]["id"]
    s.brief({})
    second = s.ask("editor", "POST", "/api/profiles", {"name": "Second"})["id"]
    base = f"/api/profiles/{second}/"
    mine = s.ask("editor", "POST", f"{base}prep/general/items", {"kind": "note", "text": "Of the second", "state": "not_asked"}, want=201)
    mid = mine["general"]["items"][-1]["id"]
    s.brief({})
    body = {"text": "x", "due": "2026-12-01"}
    for method, path, sent in (("PUT", f"prep/{one}", {"done": True}), ("DELETE", f"prep/{one}", None),
                               ("PUT", f"prep/{one}", {"appt_ident": FIRST}), ("GET", f"prep/{one}/candidates", None),
                               ("GET", f"prep/{one}/match", None),
                               ("POST", f"prep/{one}/items", {"kind": "note", "text": "x"}),
                               ("PUT", f"prep/general/items/{gid}", {"state": "asked"}),
                               ("DELETE", f"prep/general/items/{gid}", None),
                               ("POST", f"prep/general/items/{gid}/followup", body),
                               ("PUT", f"prep/general/items/{item}", {"state": "asked"}),
                               ("POST", "prep/general/carry", {"items": [mid], "to": str(one)}),
                               ("POST", "prep/general/carry", {"items": [gid], "to": "general"}),
                               ("POST", f"prep/{one}/carry", {"items": [item], "to": "general"})):
        s.ask("editor", method, base + path, sent, want=400 if sent == {"items": [gid], "to": "general"} else 404)
    s.ask("editor", "GET", f"{base}prep")
    s.ask("owner", "GET", "prep")
