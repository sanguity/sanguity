"""Acts (acts.py): what a person puts right. Corrections to records and their undoing, with what follows a renamed
medication; lab results said to be the same; lab names matched to tests; a lab spreadsheet's columns matched; and
Waiting for you's answers about dates, visits, payments and units. Each by the owner and an editor, tried by a viewer
and by people the profile isn't shared with, and refused in each way it can be."""
import datetime, json

AT = datetime.datetime(2026, 11, 15, 12, tzinfo=datetime.timezone.utc).timestamp()

# the modules of server/ whose every refusal is reached here (tests/test_recorder_acts.py), the routes_<name>.py whose
# writing routes each role tries, and what no case reaches, by why
MODULES = ("edits", "labmap", "crossmatch", "csvmap", "unitchoices", "look", "lookmarks", "routes_edits",
           "routes_same", "routes_look", "routes_labmaps")
ROUTES = ("edits", "same", "look", "labmaps")
UNREACHED = {
    "only by loading an export": (
        "csvmap.check_export: raise ValueError(\"The export's corrections.columns isn't a list, so it can't be loaded.\")",
        "csvmap.check_export: raise ValueError(\"it has no columns\")",
        "csvmap.check_export: raise ValueError(f\"The export's spreadsheet column match {n + 1} can't be loaded: {str(e).rstrip('.')}.\") from None",
        "labmap._bad: raise ValueError",
        "labmap.check_export: raise ValueError(f\"The export's lab name match {n + 1} can't be loaded: it isn't one Sanguity writes.\") from None",
        "labmap.check_export: raise ValueError(f\"The export's re-filed lab {n + 1} can't be loaded: it isn't one Sanguity writes.\") from None",
        "lookmarks._checked: raise ValueError(NOT_ONE)", "lookmarks._checked: raise ValueError(NOT_ONE) (2)",
        "lookmarks._key: raise ValueError(f\"its {what} isn't text of at most {KEY_MAX} characters\")",
        "lookmarks.check_export: raise ValueError(\"The export's corrections.look isn't a list, so it can't be loaded.\")",
        "lookmarks.check_export: raise ValueError(f\"The export's Waiting for you answer {n + 1} can't be loaded: {str(e).rstrip('.')}.\") from None",
        "unitchoices._checked: raise ValueError(\"it has no test name\")",
        "unitchoices._checked: raise ValueError(\"it has no unit it was made against\")",
        "unitchoices._checked: raise ValueError(\"it has no unit\")",
        "unitchoices._checked: raise ValueError(\"its choice isn't one Sanguity keeps\")",
        "unitchoices._checked: raise ValueError(f\"its code isn't text of at most {CODE_MAX} characters\")",
        "unitchoices.check_export: raise ValueError(\"The export's corrections.units isn't a list, so it can't be loaded.\")",
        "unitchoices.check_export: raise ValueError(f\"The export's unit choice {n + 1} can't be loaded: {str(e).rstrip('.')}.\") from None",
    ),
    "the shape the route asks for refuses it first, with 422": (
        "edits.add: raise EditError(\"Unknown kind of edit.\")",
        "lookmarks.write: raise ValueError(f\"No such answer: {kind!r}\")",
        "unitchoices.write: raise ValueError(f\"No such unit choice: {choice!r}\")",
    ),
    "only the phone app": (
        "edits.add: raise EditError(f\"That title is too long. {TITLE_MAX} characters at most.\" if title else \"Type a title.\")",
        "routes_edits.add_edit: raise HTTPException(404, NOT_FOUND_SAID)",
    ),
    "the headers are those of a file that was read, which has columns and keeps at most as many, each cut to length": (
        "csvmap.check_columns: raise ValueError(\"it has no columns\")",
        "csvmap.check_columns: raise ValueError(f\"a column's name isn't text of at most {csv_labs.MAX_HEADER} characters\")",
        "csvmap.check_columns: raise ValueError(f\"it has more than {MAX_COLUMNS} columns\")",
    ),
    "the route asks for a batch only with a rename or a change of category": (
        "edits.add_batch: raise EditError(\"Only a rename or a change of category can be made to similar entries.\")",
    ),
    "a date the route takes can always be moved to: an end that can't be is left as it was": (
        "edits.add: raise EditError(\"This entry's date can't be changed to that.\") from None",
    ),
    "Waiting for you's date item is refused as gone before a batch of none is asked for": (
        "edits.add_result_day_batch: raise EditError(\"No results to move.\")",
    ),
    "only a value damaged in the database": (
        "edits.result_shift: raise EditError(\"How far to move the result isn't a number of days.\")",
        "lookmarks.move_keys: raise",
    ),
    "only the one-time move of corrections.json, at a start": (
        "edits.migrate_corrections: raise ValueError(\"not corrections\")",
    ),
    "the route takes only a pair it has just found among the results, by keys that differ and hash back to the flag": (
        "crossmatch.decide: raise ValueError(\"A result can't be the same as itself.\")",
    ),
    "reached by the same words raised first; this one keeps an answer to an item that no longer matches what is listed, which one kept list and the records it was read from don't give": (
        "look.choose_unit: raise Gone() (2)",
        "look.fix_date: raise Gone() (2)",
        "look.say: raise Gone() (2)", "look.say: raise Gone() (3)",
    ),
    "a day of more than 2,000 results: the rows it takes are too large for the recordings": (
        "look.fix_date: raise TooMany()",
        "look.say: raise TooMany()",
        "routes_look.fix_date: raise HTTPException(400, look.TOO_MANY) from None",
        "routes_look.mark: raise HTTPException(400, look.TOO_MANY) from None",
    ),
}


def _brief(play):
    """The case with the records its answers carry written by their keys (acts.briefly): the steps hold the rows."""
    def run(s):
        s.by_keys = True
        play(s)
    return run


def cases(fixtures):
    return []


def acts_cases():
    return [(f"acts/{name}", "UTC", AT, _brief(play)) for name, play in (
        ("edits", edits), ("renames", renames), ("lab-day", lab_day), ("similar", similar), ("same", same),
        ("lab-names", lab_names), ("imports", imports), ("waiting", waiting), ("units", units),
        ("dated", dated), ("limits", limits), ("again", again), ("matched", matched), ("told", told), ("shapes", shapes))]


# ---------------------------------------------------------------- made-up things

def _records(*events, labs=(), costs=(), **more):
    """events: (id, kind, time, title, details or None)."""
    return {"events": [{"id": i, "k": k, "t": t, "title": title} for i, k, t, title, _ in events],
            "details": {str(i): d for i, _, _, _, d in events if d}, "labs": list(labs), "costs": list(costs), **more}


def _visit(i, t="2026-03-01T10:00:00", title="Made visit", k="visit", details=None):
    return i, k, t, title, details


def _series(name, unit, *pts, loinc=None, key=None, **more):
    """A lab series; pts: (time, value) each."""
    return {"name": name, "unit": unit, "panel": "Made panel", "key": key or f"made:{name}:{unit}",
            "pts": [[t, v, None, None, "", "", ""] for t, v in pts], **({"loinc": loinc} if loinc else {}), **more}


def chosen(s, key, value):
    """The editor's setting, put as the Settings area's own request would, as a step of its own: the answer to that
    request is every setting there is."""
    def put(db):
        from server import db as dbm, settings
        uid = db.execute("SELECT id FROM users WHERE username='editor'").fetchone()[0]
        with dbm.transaction(db):
            settings.put(db, key, value, pid=s.pid, uid=uid, by=uid)
    s.step(f"the editor's {key} is {value}", put)


def denied(s, method, path, body=None):
    """The request as a viewer and as someone the profile isn't shared with: nothing written."""
    s.ask("viewer", method, path, body, want=403)
    s.ask("none", method, path, body, want=404)


def refused(s, method, path, bodies, want=400, by="editor"):
    for body in bodies:
        s.ask(by, method, path, body, want=want)


# ---------------------------------------------------------------- corrections

def edits(s):
    docs = [c * 32 for c in "ab"]
    from server import crypto
    data = _records(_visit(1), (2, "stay", "2026-03-02T14:00:00", "Made stay", None),
                       _visit(3, "2026-03-01T11:00:00", "Other visit"),
                       _visit(4, "2026-03-05T09:00:00", "Letter A", "document", {"type": "file", "url": f"/documents/{docs[0]}"}),
                       _visit(5, "2026-03-05T09:30:00", "Letter B", "document", {"type": "file", "url": f"/documents/{docs[1]}"}),
                       _visit(6, "2026-03-07T09:00:00", "Twin"), _visit(7, "2026-03-07T09:00:00", "Twin"),
                       (8, "labitem", "2026-03-08T09:00:00", "Ferritin", None))
    data["events"][0]["end"] = "2026-03-01T11:30:00"
    s.records(data)
    for d in docs:
        s.db.execute("INSERT INTO documents(id, profile_id, path, ext) VALUES(?, ?, ?, 'pdf')", (d, s.pid, crypto.enc(d)))
    path = "edits"
    body = {"event": 1, "action": "rename", "title": "Renamed visit"}
    first = s.ask("editor", "POST", path, body, want=201)["id"]
    denied(s, "POST", path, body)
    refused(s, "POST", path, [
        {"event": 99, "action": "hide"}, {"event": 1, "action": "rename", "title": " "},
        {"event": 1, "action": "rename", "title": "t" * 301}, {"event": 1, "action": "date", "t": "1 March"},
        {"event": 1, "action": "date", "t": "9999-99-99"}, {"event": 1, "action": "not_stay"},
        {"event": 1, "action": "merge"}, {"event": 1, "action": "merge", "other": 1},
        {"event": 8, "action": "merge", "other": 1}, {"event": 4, "action": "merge", "other": 5},
        {"event": 6, "action": "merge", "other": 7}, {"event": 1, "action": "kind", "k": "claim"},
        {"event": 2, "action": "kind", "k": "visit"},
        {"event": 1, "action": "rename", "title": "x", "rule": True}])
    s.ask("editor", "GET", "edits")
    one = f"{path}/{first}"
    denied(s, "DELETE", one)
    s.ask("editor", "DELETE", one)
    s.ask("editor", "DELETE", one, want=404)
    for by, edit in (("owner", {"event": 1, "action": "rename", "title": "r" * 300}), ("editor", {"event": 3, "action": "hide"}),
                     ("editor", {"event": 1, "action": "date", "t": "2026-02-28T23:59"}),
                     ("owner", {"event": 2, "action": "not_stay"}), ("editor", {"event": 1, "action": "kind", "k": "procedure"}),
                     ("editor", {"event": 1, "action": "merge", "other": 3})):
        made = s.ask(by, "POST", path, edit, want=201)["id"]
        s.ask(by, "DELETE", f"{path}/{made}")


def renames(s):
    """A medication renamed by a correction takes its schedule, doses, supply, changes and side effect with it, and the
    undo brings them back; renamed onto one with settings of its own, that one's stay."""
    med = lambda i, title: (i, "med", "2026-09-01T09:00:00", title, {"type": "med", "instructions": "One a day", "status": "Active"})   # noqa: E731
    from server import db as dbm, journal, med_log, med_reminders, med_supply, medications, records
    s.records(_records(med(1, "Fictionol 10 mg tablet"), med(2, "Madeupine 5 mg capsule")))
    db, pid, who = s.db, s.pid, {"id": 1, "username": "recorder"}
    with dbm.transaction(db):
        for name, count in (("fictionol", 20), ("madeupine", 5)):
            med_reminders.add(db, pid, who, med_reminders.check(db, pid, name, ["08:00"], ["mo"], "2026-11-01", None, "UTC"))
            med_supply.put(db, pid, who, med_supply.clean({"med": name, "usual_days": count}))
            medications.set_change(db, pid, who, name, medications.record_listed(db, pid, name),
                                   fields={"note": f"Made-up note on {name}"})
        med_log.add(db, pid, who, med_log.check(db, pid, "fictionol", "2026-11-15T08:00", "taken"))
        entry = {"kind": "side_effect", "t": "2026-11-02", "title": "Made-up ache", "med": "Fictionol 10 mg tablet"}
        journal.add(db, pid, who, journal.check(db, pid, entry))
    records.forget()
    for title in ("Renamedol 10 mg tablet", "Madeupine 5 mg capsule"):
        made = s.ask("editor", "POST", "edits", {"event": 1, "action": "rename", "title": title}, want=201)["id"]
        s.ask("editor", "DELETE", f"edits/{made}")
    # a rename of a rename: one undo takes back all that followed
    s.ask("editor", "POST", "edits", {"event": 1, "action": "rename", "title": "Renamedol 10 mg tablet"}, want=201)
    made = s.ask("owner", "POST", "edits", {"event": 1, "action": "rename", "title": "Thirdol 10 mg tablet"}, want=201)["id"]
    s.ask("owner", "DELETE", f"edits/{made}")


def lab_day(s):
    """A result, and a lab day, moved over midnight."""
    late = "2026-04-02T23:40:00"
    s.records(_records((1, "lab", late, "Lab draw", {"type": "labday", "ids": [2]}), (2, "labitem", late, "Ferritin", None),
                       labs=[_series("Ferritin", "ng/mL", (late, 50), ("2026-05-01T08:00:00Z", 60))]))
    path = "edits/result-day"
    at = {"day": "2026-04-03", "imp": 1, "test": "Ferritin", "unit": "ng/mL", "t": late, "value": "50"}
    denied(s, "POST", path, at)
    refused(s, "POST", path, [{**at, "day": "April"}, {**at, "day": "2026-02-30"}, {**at, "day": "1899-12-31"},
                              {**at, "day": "2199-01-01"}, {"day": "2026-04-03"}, {**at, "day": "2026-04-02"}])
    chosen(s, "person.birthDate", "1990-01-01")
    refused(s, "POST", path, [{**at, "day": "1989-12-30"}])
    s.ask("editor", "POST", path, {**at, "value": "51"}, want=409)
    s.ask("editor", "POST", path, {"day": "2026-04-03", "edit": 99}, want=404)
    eid = s.ask("editor", "POST", path, at, want=201)["id"]
    s.ask("owner", "POST", path, {"day": "2026-04-02", "edit": eid}, want=201)   # back on its own day: no edit left
    eid = s.ask("owner", "POST", path, {**at, "days": 1, "mins": 60}, want=201)["id"]
    s.ask("editor", "DELETE", f"edits/{eid}")
    # a time with an offset moves by what the page says its viewer sees
    other = {"imp": 1, "test": "Ferritin", "unit": "ng/mL", "t": "2026-05-01T08:00:00Z", "value": "60", "day": "2026-05-02"}
    s.ask("editor", "POST", path, {**other, "days": 5_000_000}, want=400)
    s.ask("editor", "POST", path, {**other, "days": 2, "mins": -60}, want=201)
    # the whole lab day, by a person whose time zone is set
    chosen(s, "dates.timeZone", "America/New_York")
    made = s.ask("editor", "POST", "edits", {"event": 1, "action": "date", "t": "2026-04-03T00:20"}, want=201)["id"]
    s.ask("editor", "POST", path, {"day": "2026-04-03", "edit": made}, want=404)   # not a result's date
    refused(s, "POST", "edits", [{"event": 1, "action": "date", "t": "2201-01-01"}])
    s.ask("editor", "DELETE", f"edits/{made}")


def similar(s):
    """A batch: one change made to the similar entries too, with a rule, and undone whole."""
    s.records(_records(*(_visit(i, f"2026-03-0{i}T10:00:00") for i in (1, 2, 3)), _visit(4, title="Other visit")))
    s.ask("editor", "GET", "edits/similar?event=1")
    s.ask("editor", "GET", "edits/similar?event=99", want=404)
    path = "edits"
    s.ask("editor", "POST", path, {"event": 1, "action": "rename", "title": "x", "also": [4]}, want=400)
    # more at once than are changed; the ids as bytes, as a line each would be most of the recording
    many = {"event": 1, "action": "rename", "title": "Yearly visit", "also": list(range(2, 2003))}
    s.ask("editor", "POST", path, json.dumps(many, separators=(",", ":")).encode(), want=400,
          headers={"content-type": "application/json"})
    made = s.ask("editor", "POST", path, {"event": 1, "action": "rename", "title": "Yearly visit", "also": [2, 3]}, want=201)
    s.ask("owner", "DELETE", f"edits/{made['ids'][1]}")
    made = s.ask("owner", "POST", path, {"event": 1, "action": "kind", "k": "contact", "also": [2], "rule": True}, want=201)
    s.ask("editor", "DELETE", f"edits/{made['id']}")


# ---------------------------------------------------------------- the same result from two sources

def same(s):
    pts = [(f"2026-03-0{d}T09:00:00", v) for d, v in ((1, 90), (2, 95))]
    s.records(_records(labs=[_series("Glucose", "mg/dL", *pts, loinc="2345-7", key="a:glu")]),
              _records(labs=[_series("Glucose, fasting", "mg/dL", *pts, loinc="2345-7", key="b:glu")]))
    from server import records
    possible = records.assemble(s.db, s.pid)["possible"]
    ref = possible[0]["ref"]
    denied(s, "POST", "same", {"ref": ref})
    s.ask("editor", "POST", "same", {"ref": "nothing"}, want=409)
    made = s.ask("editor", "POST", "same", {"ref": ref}, want=201)["id"]
    s.ask("editor", "POST", "same", {"ref": ref}, want=409)
    denied(s, "DELETE", f"same/{made}")
    s.ask("editor", "DELETE", f"same/{made}")
    s.ask("editor", "DELETE", f"same/{made}", want=404)
    made = s.ask("owner", "POST", "same", {"ref": possible[1]["ref"], "same": False}, want=201)["id"]
    s.ask("owner", "DELETE", f"same/{made}")


# ---------------------------------------------------------------- lab names

def _sugars():
    return _records(labs=[_series("Glucose", "mg/dL", ("2026-03-01T09:00:00", 90), loinc="2345-7", key="made:glu"),
                          _series("Made sugar", "mg/dL", ("2026-04-01T09:00:00", 99), key="made:sugar")])


def lab_names(s):
    from server import crypto, labmap
    s.records(_sugars())
    # one an admin made for every profile
    s.db.execute("INSERT INTO labmaps(lookup, importer, source, target, created_by, created_name, created, checked) "
                 "VALUES(?, 'upload', ?, ?, 5, 'admin', 1790000000, 1790000000)",
                 (labmap.lookup("upload", "Made sugar", "mg/dL", None),
                  crypto.enc('{"name": "Made sugar", "unit": "mg/dL", "loinc": null}'), crypto.enc("Glucose")))
    s.db.execute("UPDATE users SET totp_secret=? WHERE username='admin'", (crypto.enc("made"),))   # an admin needs one
    mine = "labmaps"
    add = {"name": "Made sugar", "target": "Glucose"}
    made = s.ask("owner", "POST", mine + "?records=1", add)
    denied(s, "POST", mine, add)
    s.ask("editor", "POST", mine, {"name": "No  such"}, want=404)
    s.ask("editor", "POST", mine, {"name": "Glucose", "target": "Nothing"}, want=400)
    mid = made["matches"][0]
    one = f"{mine}/{mid}"
    denied(s, "PATCH", one, {"target": None})
    s.ask("editor", "PATCH", f"{mine}/999", {"target": None}, want=404)
    s.ask("editor", "PATCH", one, {"target": "Nothing"}, want=400)
    s.ask("editor", "PATCH", one, {"target": "Glucose", "keep": True})
    s.ask("editor", "PATCH", one, {"target": "Other", "keep": True}, want=409)
    changed = s.ask("owner", "PATCH", one, {"target": None})["change"]
    undo = f"{mine}/undo/{made['change']}"
    denied(s, "POST", undo)
    s.ask("editor", "POST", undo, want=409)   # changed since
    s.ask("editor", "POST", f"{mine}/undo/{changed}")
    s.ask("editor", "POST", f"{mine}/undo/{changed}", want=404)
    denied(s, "DELETE", one)
    gone = s.ask("owner", "DELETE", one)["change"]
    s.ask("editor", "DELETE", one, want=404)
    s.ask("owner", "POST", f"{mine}/undo/{gone}")
    s.ask("viewer", "GET", mine)

    # the one for every profile: an admin's, made from this profile's card
    def join(db):
        db.execute("INSERT INTO memberships(user_id, profile_id, role) VALUES(5, ?, 'viewer')", (s.pid,))
    s.step("the admin is a viewer of the profile", join)
    s.ask("admin", "GET", mine)
    every = "/api/labmaps/1"
    at = f"?profile={s.pid}"
    for by, want in (("owner", 403), ("editor", 403), ("viewer", 403), ("none", 403)):
        s.ask(by, "PATCH", every, {"target": None}, want=want)
        s.ask(by, "DELETE", every, want=want)
        s.ask(by, "POST", f"/api/labmaps/undo/1{at}", want=want)
    s.ask("admin", "PATCH", "/api/labmaps/999", {"target": None}, want=404)
    s.ask("admin", "PATCH", every, {"target": "Other", "keep": True}, want=409)
    s.ask("admin", "PATCH", every, {"target": "Glucose", "keep": True})
    changed = s.ask("admin", "PATCH", every + at, {"target": None})["change"]
    s.ask("editor", "POST", f"{mine}/undo/{changed}", want=404)   # not one of the profile's own changes
    removed = s.ask("admin", "DELETE", every + at)["change"]
    s.ask("admin", "POST", f"/api/labmaps/undo/{changed}{at}", want=409)
    s.ask("admin", "POST", f"/api/labmaps/undo/{removed}{at}")
    s.ask("admin", "POST", f"/api/labmaps/undo/{removed}{at}", want=404)


# ---------------------------------------------------------------- an import meanwhile, and a spreadsheet's columns

def _upload(s, name, text):
    """A CSV file uploaded and read: the job's id."""
    up = s.ask("editor", "POST", "uploads")["id"]
    s.ask("editor", "PUT", f"uploads/{up}/files?path={name}", text.encode())
    s.ask("editor", "POST", f"uploads/{up}/finish")
    jid = s.ask("editor", "POST", f"uploads/{up}/import", want=202)["id"]
    s.work()
    return jid


def imports(s):
    """A lab name matched on Settings is used by an import, changed and undone meanwhile; the import is a spreadsheet
    whose columns are matched by hand."""
    from server import db as dbm, records
    with dbm.transaction(s.db):   # as a spreadsheet brought them, so the match is one a spreadsheet's is read by
        records.store(s.db, s.pid, _sugars(), "upload", "csv")
    made = s.ask("editor", "POST", "labmaps", {"name": "Made sugar", "target": "Glucose", "move": False})
    jid = _upload(s, "odd.csv", "When taken,Analyte examined,Measured,Measure\n2026-05-01,Made sugar,101,mg/dL\n"
                  "2026-05-01,Made ferritin,40,ng/mL\n")
    columns = {"0": "date", "1": "test", "2": "value", "3": "unit"}
    again = f"jobs/{jid}/reread"
    for bad in ({"0": "date", "1": "test", "9": "value"}, {"0": "date", "1": "test", "2": "colour"},
                {"0": "date", "1": "date", "2": "value"}, {"0": "date"}):
        s.ask("editor", "POST", again, {"columns": {"odd.csv": bad}}, want=400)
    s.ask("editor", "POST", again, {"columns": {"odd.csv": columns}}, want=202)
    s.work()
    s.ask("editor", "POST", f"jobs/{jid}/confirm", {"labs": {"s:0": "Made nonsense"}}, want=400)
    s.ask("editor", "POST", f"jobs/{jid}/confirm", {"labs": {"s:0": "Glucose"}}, want=202)
    s.work()
    changed = s.ask("owner", "PATCH", f"labmaps/{made['matches'][0]}", {"target": None, "move": False})["change"]
    s.ask("editor", "POST", f"labmaps/undo/{made['change']}", want=409)
    s.ask("editor", "POST", f"labmaps/undo/{changed}")
    s.ask("editor", "POST", f"labmaps/undo/{made['change']}")


# ---------------------------------------------------------------- Waiting for you

def _claim(i, title, owe):
    return {"id": i, "d": "2026-03-10", "billed": 900, "paid": 500, "owe": owe, "prov": "Made Imaging", "title": title}


def waiting(s):
    """A date that can't be right, two records of one visit, and a payment that may have paid part of a claim."""
    ahead = "2190-01-01T09:00:00"
    first = _records(_visit(1, ahead, "Early visit"), _visit(2, "2026-03-02T09:00:00"),
                     (3, "claim", "2026-03-10T12:00:00", "Made scan", None), costs=[_claim(3, "Made scan", 250)])
    second = _records(_visit(1, "2026-03-02T09:00:00"), outOfPocket={"payments": [
        {"d": "2026-03-20", "payee": "Made Imaging", "amount": 100, "group": "Medical bills", "key": "pay:1"}]})
    first["events"][1]["key"], second["events"][0]["key"] = "first:visit", "second:visit"
    s.records(first, second, _records(labs=[_series("Ferritin", "ng/mL", (ahead, 50))]))
    got = s.ask("editor", "GET", "look")
    date = next(x for x in got["dates"] if x["kind"] == "visit")
    lab = next(x for x in got["dates"] if x["kind"] == "lab")
    visit = next(x for x in got["same"] if x["kind"] == "visit")
    part = next(x for x in got["same"] if x["kind"] == "part")
    marks = "look/marks"
    body = {"ref": date["ref"], "kind": "date_ok"}
    denied(s, "POST", marks, body)
    s.ask("editor", "POST", marks, {**body, "ref": "nothing"}, want=409)
    s.ask("editor", "POST", marks, {**body, "ref": visit["ref"]}, want=409)
    first = s.ask("editor", "POST", marks, body, want=201)["id"]
    s.ask("editor", "POST", marks, body, want=409)
    denied(s, "DELETE", f"{marks}/{first}")
    s.ask("editor", "DELETE", f"{marks}/{first}")
    s.ask("editor", "DELETE", f"{marks}/{first}", want=404)
    for ref in (visit["ref"], part["ref"]):
        made = s.ask("owner", "POST", marks, {"ref": ref, "kind": "not_same_visit"}, want=201)["id"]
        s.ask("owner", "DELETE", f"{marks}/{made}")

    dates = "look/dates"
    fix = {"ref": lab["ref"], "day": "2026-01-01"}
    denied(s, "POST", dates, fix)
    refused(s, "POST", dates, [{**fix, "day": "2199-01-01"}, {**fix, "day": "soon"}])
    s.ask("editor", "POST", dates, {**fix, "ref": date["ref"]}, want=409)
    s.ask("owner", "POST", dates, {**fix, "days": 0, "mins": 0}, want=201)
    s.ask("editor", "POST", dates, fix, want=409)
    s.ask("owner", "POST", marks, body, want=201)
    s.ask("editor", "GET", "look")


def units(s):
    """Results in a unit that can't be converted: kept apart, said to be the chart's written another way, or charted as
    another test."""
    day = lambda d: f"2026-0{d}-01T09:00:00"   # noqa: E731
    s.records(_records(labs=[_series("Madeglobin", "mg/dL", (day(1), 5), loinc="1111-1", key="a"),
                             _series("Otherglobin", "mmol/L", (day(1), 3), loinc="2222-2", key="b")]),
              _records(labs=[_series("Madeglobin", "arb'U/mL", (day(2), 6), loinc="1111-1", key="c"),
                             _series("Thirdglobin", "mg/dL", (day(1), 7), loinc="3333-3", key="d")]),
              _records(labs=[_series("Madeglobin", "mmol/L", (day(3), 2), loinc="1111-1", key="e")]))
    items = {x["unit"]: x for x in s.ask("editor", "GET", "look")["units"]}
    written, molar = items["arb'U/mL"], items["mmol/L"]
    path = "look/units"
    body = {"ref": written["ref"], "choice": "apart"}
    denied(s, "POST", path, body)
    s.ask("editor", "POST", path, {**body, "ref": "nothing"}, want=409)
    s.ask("editor", "POST", path, {"ref": molar["ref"], "choice": "alias"}, want=400)
    s.ask("editor", "POST", path, {"ref": molar["ref"], "choice": "other", "target": "Nothing"}, want=400)
    cid = s.ask("editor", "POST", path, body, want=201)["id"]
    denied(s, "DELETE", f"{path}/{cid}")
    s.ask("editor", "DELETE", f"{path}/{cid}")
    s.ask("editor", "DELETE", f"{path}/{cid}", want=404)
    cid = s.ask("owner", "POST", path, {"ref": written["ref"], "choice": "alias"}, want=201)["id"]
    s.ask("owner", "DELETE", f"{path}/{cid}")
    s.ask("editor", "POST", path, {"ref": molar["ref"], "choice": "other", "target": molar["targets"][0]["name"]},
          want=201)
    s.ask("editor", "POST", path, {"ref": written["ref"], "choice": "apart"}, want=201)


# ---------------------------------------------------------------- a day of results with a date that can't be right

def _pt(t, v):
    return [t, v, None, None, "", "", ""]


def dated(s):
    """A day of three results, one of them text, said to be right and moved, each undone by one of its rows; then one
    result of another day's already said right, which stays where it is."""
    from server import db as dbm, records
    ahead = "2190-01-01T09:00:00"
    s.records(_records(labs=[_series("Ferritin", "ng/mL", (ahead, 50)), _series("Iron", "ug/dL", (ahead, 70)),
                             _series("Made culture", "", txt=[_pt(ahead, "Negative")])]))

    def item():
        return next(x for x in s.ask("editor", "GET", "look")["dates"] if x["kind"] == "lab")

    said = s.ask("editor", "POST", "look/marks", {"ref": item()["ref"], "kind": "date_ok"}, want=201)
    s.ask("editor", "DELETE", f"look/marks/{said['id'] + 1}")
    made = s.ask("editor", "POST", "look/dates", {"ref": item()["ref"], "day": "2026-03-01"}, want=201)
    s.ask("editor", "DELETE", f"edits/{made['ids'][1]}")
    s.ask("editor", "POST", "look/marks", {"ref": item()["ref"], "kind": "date_ok"}, want=201)

    def more(db):
        with dbm.transaction(db):
            records.store(db, s.pid, _records(labs=[_series("Ferritin", "ng/mL", (ahead, 50)),
                                                    _series("Zinc", "ug/dL", (ahead, 90))]), "upload")
    s.step("more results of that day arrive", more)
    s.ask("editor", "POST", "look/dates", {"ref": item()["ref"], "day": "2026-03-01"}, want=201)


def limits(s):
    """The first and last day a result can be moved to, by the day it is and by the birth date."""
    t = "2026-04-02T09:00:00"
    s.records(_records(labs=[_series("Ferritin", "ng/mL", (t, 50))]))
    path = "edits/result-day"
    at = {"day": "2026-11-16", "imp": 1, "test": "Ferritin", "unit": "ng/mL", "t": t, "value": "50.0"}

    def move(day, want=201):
        made = s.ask("editor", "POST", path, {**at, "day": day}, want=want)
        if want == 201:
            s.ask("editor", "DELETE", f"edits/{made['id']}")

    for day, want in (("2026-11-16", 201), ("2026-11-17", 400), ("1900-01-02", 201), ("1900-01-01", 400), ("1899-12-31", 400)):
        move(day, want)
    chosen(s, "person.birthDate", "1990-01-01")
    move("1989-12-31")
    move("1989-12-30", 400)


# ---------------------------------------------------------------- a correction made again

def again(s):
    """A second correction of a kind in place of the first; a date alone; lab days hidden and joined; another import's
    entry of the same words; a rule made twice; similar entries by source and letter case; and a text result moved."""
    from server import db as dbm, records
    drawn = "2026-04-02T09:00:00"

    def day(i, t, ids):
        return i, "lab", t, "Lab draw", {"type": "labday", "ids": ids}

    def item(i, name, t):   # a result with its row, which an edit of it or its day keeps
        return i, "labitem", t, name, {"type": "lab", "rows": [[name, "50", "ng/mL"]]}

    labs = [_series("Ferritin", "ng/mL", (drawn, 50)), _series("Made culture", "", txt=[_pt(drawn, "Negative")])]
    s.records(_records(_visit(1), _visit(2, "2026-03-02T10:00:00", "made VISIT "), day(3, drawn, [4]),
                       item(4, "Ferritin", drawn), day(5, "2026-04-03T09:00:00", [6]),
                       item(6, "Iron", "2026-04-03T09:00:00"), labs=labs))
    with dbm.transaction(s.db):   # another source
        records.store(s.db, s.pid, _records(_visit(1, "2026-03-09T10:00:00"), day(3, drawn, [4]),
                                            item(4, "Zinc", drawn)),
                      "upload", "csv")
    path = "edits"
    draws = [e["id"] for e in records.assemble(s.db, s.pid)["events"] if e["k"] == "lab" and e["t"] == drawn]
    s.ask("editor", "GET", "edits/similar?event=2")
    for eid in draws:   # each import's own day of that moment keeps its own
        s.ask("editor", "POST", path, {"event": eid, "action": "rename", "title": "Draw of one import"}, want=201)
    for body in ({"event": 1, "action": "rename", "title": "First"}, {"event": 1, "action": "rename", "title": "Second"},
                 {"event": 1, "action": "date", "t": "2026-02-27"},
                 {"event": 1, "action": "date", "t": "2026-02-26T10:00"},
                 {"event": 1, "action": "kind", "k": "procedure"}, {"event": 1, "action": "kind", "k": "contact"},
                 {"event": 3, "action": "rename", "title": "Draw one"}):
        s.ask("editor", "POST", path, body, want=201)
    events = s.ask("editor", "GET", "edits")["edits"]
    s.ask("editor", "DELETE", f"{path}/{events[0]['id']}")
    for k in ("procedure", "contact"):
        s.ask("editor", "POST", path, {"event": 2, "action": "kind", "k": k, "rule": True}, want=201)
    made = s.ask("editor", "POST", "edits/result-day",
                 {"day": "2026-04-01", "imp": 1, "test": "Made culture", "t": drawn, "value": "Negative"}, want=201)
    dated_ = s.ask("editor", "POST", path, {"event": 3, "action": "date", "t": "2026-04-05"}, want=201)
    s.ask("editor", "POST", "edits/result-day", {"day": "2026-04-02", "edit": made["id"]}, want=201)
    s.ask("editor", "DELETE", f"{path}/{dated_['id']}")
    s.ask("editor", "POST", path, {"event": 3, "action": "merge", "other": 5}, want=201)
    s.ask("editor", "POST", path, {"event": 4, "action": "merge", "other": 6}, want=201)
    s.ask("editor", "POST", path, {"event": 3, "action": "hide"}, want=201)


# ---------------------------------------------------------------- a lab name matched to itself, and old changes

def matched(s):
    """A name matched to itself, a target's spaces, the records answered where asked for, and an old change that moved
    nothing, no longer there to undo after its week."""
    s.records(_sugars())
    mine = "labmaps"
    made = s.ask("editor", "POST", mine, {"name": "Made sugar", "target": " Made  sugar "}, want=200)
    one = f"{mine}/{made['matches'][0]}"
    changed = s.ask("editor", "PATCH", one + "?records=1", {"target": "  Glucose ", "move": False})["change"]
    s.ask("editor", "POST", f"{mine}/undo/{changed}?records=1")
    kept = s.ask("editor", "PATCH", one, {"target": "Glucose", "move": False})["change"]
    s.clock(AT + 8 * 86400)
    s.ask("editor", "DELETE", one + "?records=1")
    s.ask("editor", "POST", f"{mine}/undo/{kept}", want=404)


# ---------------------------------------------------------------- what can't be told apart, or is refused by name

def told(s):
    """One import's same result in two series of one name, and another test whose name has two spaces."""
    pts = [(f"2026-03-0{d}T09:00:00", v) for d, v in ((1, 90), (2, 95))]
    s.records(_records(labs=[_series("Glucose", "mg/dL", *pts, loinc="2345-7", key="a:glu"),
                             _series("Glucose", "mg/dL", *pts, loinc="2345-7", key="a:glu2")]),
              _records(labs=[_series("Glucose, fasting", "mg/dL", *pts, loinc="2345-7", key="b:glu")]),
              _records(labs=[_series("Madeglobin", "mg/dL", (pts[0][0], 5), loinc="1111-1", key="c"),
                             _series("Other  globin", "mmol/L", (pts[0][0], 3), loinc="2222-2", key="d")]),
              _records(labs=[_series("Madeglobin", "mmol/L", (pts[1][0], 2), loinc="1111-1", key="e")]))
    from server import records
    flagged = records.assemble(s.db, s.pid)["possible"]
    s.ask("editor", "POST", "same", {"ref": flagged[2]["ref"]}, want=409)   # the second series' pair of that day
    s.ask("editor", "POST", "same", {"ref": flagged[0]["ref"]}, want=201)
    item = next(x for x in s.ask("editor", "GET", "look")["units"] if x["unit"] == "mmol/L" and x["test"] == "Madeglobin")
    s.ask("editor", "POST", "look/units", {"ref": item["ref"], "choice": "other", "target": item["targets"][0]["name"]},
          want=400)


# ---------------------------------------------------------------- a body the route's shape refuses, or converts

def shapes(s):
    """One of each body with a field that isn't its type or is too long (422), numbers given as text and true, and a
    request signed out."""
    t = "2026-04-02T09:00:00"
    s.records(_records(_visit(1), labs=[_series("Ferritin", "ng/mL", (t, 50))]))
    s.ask(None, "POST", "edits", {"event": 1, "action": "hide"}, want=401)
    for method, path, body in (
            ("POST", "edits", {"event": "one", "action": "hide"}), ("POST", "edits", {"event": 1, "action": "undo"}),
            ("POST", "edits/result-day", {"day": "2026-04-01", "days": 1.5}),
            ("POST", "same", {"ref": "r" * 65}), ("POST", "labmaps", {"name": "n" * 201}),
            ("PATCH", "labmaps/1", {"move": "maybe"}), ("POST", "look/marks", {"ref": "x", "kind": "maybe"}),
            ("POST", "look/units", {"ref": "x", "choice": "other", "target": "t" * 201}),
            ("POST", "look/dates", {"ref": "r" * 65, "day": "2026-04-01"}), ("DELETE", "edits/one", None)):
        s.ask("editor", method, path, body, want=422)
    s.ask("editor", "POST", "edits", {"event": "1", "action": "hide"}, want=201)
    s.ask("editor", "POST", "edits/result-day", {"day": "2026-04-03", "imp": "1", "test": "Ferritin", "unit": "ng/mL",
                                                 "t": t, "value": "50", "days": "1", "mins": True}, want=201)
