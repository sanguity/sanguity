"""Acts (acts.py): medications. Schedule lines and their switches, the log of doses, what's left of a supply, and a
person's own medications and changes to the records' ones (Stopped taking, Started again, Hide), each by the owner and an
editor, tried by a viewer and by people the profile isn't shared with, changed from a page read before, and refused in
each way it can be; doses on the night clocks change, and a "today" in another zone than the server's."""
import datetime, json

AT = datetime.datetime(2026, 11, 15, 12, tzinfo=datetime.timezone.utc).timestamp()
NIGHT = AT - 9 * 3600   # 03:00 UTC: still the evening before in New York
CHANGE = datetime.datetime(2026, 11, 1, 12, tzinfo=datetime.timezone.utc).timestamp()   # the day New York's clocks go back

# the modules of server/ whose every refusal is reached here (tests/test_recorder_acts.py), the routes_<name>.py whose
# writing routes each role tries, and what no case reaches, by why
MODULES = ("medications", "med_log", "med_reminders", "med_supply", "routes_meds")
ROUTES = ("meds",)
UNREACHED = {
    "the shape the route asks for refuses it first, with 422": (
        "medications.put_taking: raise EntryError(\"Nothing to put back.\")",
        "med_log.check: raise DoseError(\"The note must be text.\")",
        "med_reminders.amount: raise ReminderError(\"Give the unit as words: tablets, ml.\", \"amount\")",
        "med_supply.clean: raise SupplyError(SAYS[\"usual_qty\"])",
    ),
    "only the phone app keeps amounts to six decimals": (
        "med_reminders.amount: raise ReminderError(f\"The {what} has more decimals than are kept ({KEPT}).\", \"amount\")",
        "med_supply._amount: raise SupplyError(f\"An amount has more decimals than are kept ({med_reminders.KEPT}).\")",
    ),
    "only a line or a row that was damaged in the database, or a phone's unreadable one": (
        "med_reminders.fit: raise ValueError(\"not a schedule line\")",
        "medications._kept: raise ValueError(\"no medication's key\")",
        "medications._kept: raise",
        "med_reminders.listing: raise",
        "medications.whole: raise",
        "medications.ahead: raise",
    ),
    "the route builds the object, the name and the counts itself, from the records and what it checked": (
        "med_supply.clean: raise SupplyError(SAYS[\"object\"])",
        "med_supply.clean: raise SupplyError(SAYS[\"name\"])", "med_supply.clean: raise SupplyError(SAYS[\"name\"]) (2)",
        "med_supply.clean: raise SupplyError(SAYS[\"counts\"])",
        "med_supply.clean: raise SupplyError(SAYS[\"count\"])",
    ),
    "an own medication that is listed has its entry; a line or dose found before the transaction is gone inside it only when another request removes it in between": (
        "medications.mark_stopped: raise LookupError(key)",
        "medications.started_again: raise LookupError(key)",
        "routes_meds.change_reminder: raise HTTPException(404, \"No such reminder.\") (2)",
        "routes_meds.change_dose: raise HTTPException(404, \"No such dose in the log.\") (2)",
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
        ("reminders", reminders), ("doses", doses), ("supply", supply), ("own", own), ("listed", listed),
        ("taking", taking), ("often", often), ("middle", middle), ("today", today), ("beside", beside),
        ("own-taking", own_taking), ("followed", followed), ("shapes", shapes), ("counted", counted))] + [
        ("acts/night", "America/New_York", CHANGE, _brief(night)), ("acts/zones", "America/New_York", NIGHT, _brief(zones))]


# ---------------------------------------------------------------- made-up things

def _med(i, title, status="Active", t="2026-09-01T09:00:00", dose="One tablet twice a day"):
    return {"id": i, "t": t, "k": "med", "title": title}, {"type": "med", "instructions": dose, "status": status}


def _data(*meds):
    return {"events": [e for e, _ in meds], "details": {str(e["id"]): d for e, d in meds}, "costs": [], "labs": []}


def _two():
    return _data(_med(1, "Fictionol 10 mg tablet"), _med(2, "Madeupine 5 mg capsule", dose="One at night"))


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
    """Each of bodies, refused."""
    for body in bodies:
        s.ask(by, method, path, body, want=want)


def _line(**more):
    return {"med": "fictionol", "times": ["08:00"], "amounts": [{"amount": 1, "unit": "tablet"}],
            "days": ["mo", "su"], "start": "2026-11-01", "tz": "America/New_York", **more}


def _dose(t="2026-11-15T08:00", **more):
    return {"med": "fictionol", "t": t, "status": "taken", **more}


# ---------------------------------------------------------------- schedules

def reminders(s):
    s.records(_two())
    path = "medications/reminders"
    made = s.ask("editor", "POST", path, _line(until="2026-12-31", times=["08:00", "20:00"],
                                              amounts=[{"amount": 1, "unit": "tablet"}, None]), want=201)
    rid, was = made["id"], made["reminders"][0]
    denied(s, "POST", path, _line())
    s.ask("admin", "POST", path, _line(), want=404)   # an admin it isn't shared with either
    s.ask("owner", "POST", path, _line(med="madeupine", asneeded=True, times=[], amounts=None, on=False,
                                       dose={"amount": 0.5, "unit": "ml"}), want=201)
    refused(s, "POST", path, [
        _line(med="nothing"), _line(times=[]), _line(times=["8:00"]), _line(times=["08:00"] * 25, amounts=None),
        _line(times=["08:00", "20:00"], amounts=[None]), _line(days=[]), _line(days=["xx"]), _line(start="1 Nov"), _line(start="2026-02-30"),
        _line(start="1899-12-31"), _line(until="2201-01-01"), _line(until="2026-10-31"), _line(tz="Made/Up"),
        _line(amounts=[{"amount": 0}]), _line(amounts=[{"amount": 100000.5}]),
        _line(amounts=[{"amount": 0.0000009}]), _line(amounts=[{"unit": "u" * 41}])])
    s.ask("editor", "POST", path, _line(times=["%02d:00" % h for h in range(24)], amounts=None, until="2200-12-31",
                                        start="1900-01-01"), want=201)
    s.ask("editor", "POST", path, _line(times=["09:00", "09:00"], days=["su", "mo"], on=False, amounts=[
        {"amount": 100000, "unit": "u" * 40}, {"amount": 0.000001, "unit": " drops  of "}]), want=201)

    # changed in its middle: the days before keep what they had, on a line of their own
    one = f"{path}/{rid}"
    changed = _line(times=["07:30"], amounts=[{"amount": 2, "unit": "tablet"}], start="2026-11-01", until="2026-12-31")
    denied(s, "PUT", one, {**changed, "was": was["rev"]})
    s.ask("editor", "PUT", one, changed, want=409)
    s.ask("editor", "PUT", f"{path}/999", {**changed, "was": was["rev"]}, want=404)
    refused(s, "PUT", one, [{**changed, "was": was["rev"], "times": ["25:00"]}])
    new = s.ask("editor", "PUT", one, {**changed, "was": was["rev"]})["reminders"][0]
    s.ask("editor", "PUT", one, {**changed, "was": was["rev"]}, want=409)
    refused(s, "PUT", one, [{**changed, "start": "2026-11-01", "until": "2026-11-05", "was": new["rev"]}])
    # a dose of today's logged against the line, then changed again: today keeps what it had
    s.ask("editor", "POST", "medications/doses", _dose("2026-11-15T07:30", slot="07:30", day="2026-11-15"), want=201)
    new = s.ask("owner", "PUT", one, {**changed, "times": ["06:45"], "start": "2026-11-15", "was": new["rev"]})["reminders"][0]
    # a From put back before the kept lines: they end sooner, or go
    s.ask("owner", "PUT", one, {**changed, "times": ["05:00"], "start": "2026-10-01", "was": new["rev"]})

    for body, by, want in (({"on": False}, "editor", 200), ({"on": True}, "owner", 200), ({"paused": True}, "editor", 200),
                           ({"paused": False}, "editor", 200), ({"on": False, "paused": True}, "owner", 200),
                           ({}, "editor", 400)):
        s.ask(by, "PATCH", one, body, want=want)
    denied(s, "PATCH", one, {"on": True})
    s.ask("editor", "PATCH", f"{path}/999", {"on": True}, want=404)
    denied(s, "DELETE", one)
    s.ask("editor", "DELETE", one)
    s.ask("editor", "DELETE", one, want=404)
    s.ask("owner", "DELETE", f"{path}/2")


# ---------------------------------------------------------------- the log of doses

def _phone(s):
    """The phone's doses of today and the evening before, as the watch receiver keeps them."""
    from server import watch_store
    rows = [["2026-11-15T07:05:00-05:00", "Fictionol 10 mg tablet", "taken", 1, "tablet", "Apple Health"],
            ["2026-11-14T23:50:00-05:00", "Fictionol 10 mg tablet", "skipped", None, "", "Apple Health"]]
    watch_store.save_import(s.db, s.pid, {"tz": "America/New_York", "med_doses": rows})


def doses(s):
    from server import med_log
    s.records(_two())
    path = "medications/doses"
    made = s.ask("editor", "POST", path, _dose(note="with food", amount=1, unit="tablet", day="2026-11-15"), want=201)
    did = made["id"]
    denied(s, "POST", path, _dose())
    s.ask("owner", "POST", path, _dose("2026-11-14T20:00", status="late", asneeded=True), want=201)
    s.ask("owner", "POST", path, _dose("2026-11-16T00:00", status="skipped", med="madeupine"), want=201)   # a day's grace
    refused(s, "POST", path, [
        _dose(med="nothing"), _dose(status="maybe"), _dose("2026-11-15 08:00"), _dose("2026-02-30T08:00"),
        _dose("2026-11-17T00:00"), _dose(note="n" * (med_log.NOTE_MAX + 1)), _dose(slot="24:00"), _dose(amount=0),
        _dose(unit="u" * 41)])
    s.ask("editor", "POST", path, _dose(day="2026-11-14"), want=409)
    s.ask("editor", "POST", path, _dose("2026-11-15T06:00", note="n" * med_log.NOTE_MAX, asneeded=True, slot="06:00"),
          want=201)
    # another's dose of that day the page didn't show: said, then logged once it's seen
    said = s.ask("owner", "POST", path, _dose("2026-11-15T08:05", seen=[]), want=409)
    s.ask("owner", "POST", path, _dose("2026-11-15T08:05", seen=said["unseen"]), want=201)
    one = f"{path}/{did}"
    rev = made["doses"][0]["rev"]
    denied(s, "PUT", one, _dose(was=rev))
    changed = s.ask("owner", "PUT", one, _dose("2026-11-15T08:10", status="late", note="", was=rev))["doses"][0]
    s.ask("editor", "PUT", one, _dose(was=rev), want=409)
    refused(s, "PUT", one, [_dose(status="maybe", was=changed["rev"])])
    s.ask("editor", "PUT", one, _dose("2026-11-15T08:15", amount=100000, unit="ml"))   # none sent: not asked
    s.ask("editor", "PUT", f"{path}/999", _dose(), want=404)
    denied(s, "DELETE", one)
    s.ask("editor", "DELETE", one)
    s.ask("editor", "DELETE", one, want=404)
    s.ask("owner", "DELETE", f"{path}/2")


def supply(s):
    from server import med_supply
    s.records(_data(_med(1, "Fictionol 10 mg tablet"), _med(2, "Madeupine 5 mg capsule", status="Stopped")))
    path = "medications/supply"
    s.ask("editor", "DELETE", path + "/counts/0", {"med": "fictionol", "was": ""}, want=404)   # no numbers kept yet
    settings = {"med": "fictionol", "usual_days": 30, "usual_qty": {"amount": 60, "unit": "tablets"}, "lead": 7,
                "remind": True, "off": False}
    row = s.ask("editor", "PUT", path, {**settings, "was": ""})["supply"][0]
    denied(s, "PUT", path, {**settings, "was": row["rev"]})
    s.ask("editor", "PUT", path, settings, want=409)
    s.ask("editor", "PUT", path, {**settings, "was": row["rev"]})   # nothing changed: nothing written
    refused(s, "PUT", path, [{**settings, "was": row["rev"], **bad} for bad in (
        {"usual_days": 0}, {"usual_days": 401}, {"usual_days": 2.5}, {"usual_qty": {"amount": 0}},
        {"usual_qty": {"amount": 100001}},
        {"usual_qty": {"amount": 0.00001}}, {"usual_qty": {"amount": 1, "unit": "u" * 41}}, {"lead": 0}, {"lead": 61})])
    s.ask("editor", "PUT", path, {**settings, "med": "madeupine", "was": ""}, want=404)
    row = s.ask("owner", "PUT", path, {"med": "fictionol", "usual_days": 400, "lead": 60, "off": True,
                                       "usual_qty": {"amount": 100000, "unit": "u" * 40}, "was": row["rev"]})["supply"][0]
    row = s.ask("owner", "PUT", path, {"med": "fictionol", "usual_days": 1, "lead": 1, "was": row["rev"]})["supply"][0]

    counts = path + "/counts"
    count = {"med": "fictionol", "day": "2026-11-10", "amount": 12.5, "unit": "tablets"}
    s.ask("editor", "POST", counts, count, want=201)
    denied(s, "POST", counts, count)
    two = s.ask("owner", "POST", counts, {**count, "day": "2026-11-16", "amount": 0, "unit": "ml"}, want=201)
    refused(s, "POST", counts, [{**count, **bad} for bad in (
        {"day": "10 Nov"}, {"day": "2026-02-30"}, {"day": "1899-12-31"}, {"day": "2026-11-17"}, {"amount": -1},
        {"amount": 100001}, {"amount": None})])
    s.ask("editor", "POST", counts, {**count, "med": "madeupine"}, want=404)
    # the numbers set with counts kept: the counts stay
    rev = s.ask("editor", "PUT", path, {"med": "fictionol", "usual_days": 30.0, "lead": 7.0, "was": two["supply"][0]["rev"],
                                        "usual_qty": {"amount": 12.123456, "unit": " tab\u202e  lets "}})["supply"][0]["rev"]
    s.ask("editor", "DELETE", counts + "/-1", {"med": "fictionol", "was": rev}, want=404)
    for amount in (7, 3):   # two of one day, in the order they were given
        s.ask("editor", "POST", counts, {**count, "day": "2026-11-13", "amount": amount, "unit": " tab\u200f  lets "}, want=201)

    def more(db):
        row, body = med_supply.find(db, s.pid, "fictionol")
        kept = [{"day": "2026-10-%02d" % d, "amount": float(d), "unit": "tablets"} for d in range(1, 16)]
        med_supply.put(db, s.pid, {"id": 1, "username": "recorder"}, med_supply.clean({**body, "counts": body["counts"] + kept}))
    s.step("15 counts of October", more)
    s.ask("editor", "POST", counts, {**count, "day": "2026-11-11", "amount": 100000}, want=201)   # the 20th
    made = s.ask("editor", "POST", counts, {**count, "day": "2026-11-12"}, want=201)   # the latest 20 are kept
    rev = made["supply"][0]["rev"]
    gone = {"med": "fictionol", "was": rev}
    denied(s, "DELETE", counts + "/0", gone)
    s.ask("editor", "DELETE", counts + "/0", {"med": "fictionol"}, want=409)
    s.ask("editor", "DELETE", counts + "/20", gone, want=404)
    s.ask("editor", "DELETE", counts + "/0", {"med": "madeupine", "was": rev}, want=404)
    rev = s.ask("editor", "DELETE", counts + "/0", gone)["supply"][0]["rev"]
    s.ask("owner", "DELETE", counts + "/18", {"med": "fictionol", "was": rev})


def counted(s):
    """What every medication's supply comes to, as it is read: before anything is set, counted by its schedule, by the
    phone's doses too, and running low by the profile's days before or its own."""
    from server import db as dbm, settings, watch_store
    s.records(_data(_med(1, "Fictionol 10 mg tablet"), _med(2, "Madeupine 5 mg capsule"), _med(3, "Ended 1 mg tablet", status="Stopped")))
    path = "medications/supply"
    s.ask("viewer", "GET", path)
    s.ask("none", "GET", path, want=404)
    s.ask(None, "GET", path, want=401)
    every = ["mo", "tu", "we", "th", "fr", "sa", "su"]
    for med, amount in (("fictionol", 0.5), ("madeupine", 2)):
        s.ask("editor", "POST", "medications/reminders", _line(med=med, days=every, tz="UTC", amounts=[{"amount": amount, "unit": "tablet"}]),
              want=201)
        s.ask("editor", "POST", path + "/counts", {"med": med, "day": "2026-11-15", "amount": 10, "unit": "tablets"}, want=201)
    s.ask("viewer", "GET", path)
    s.step("the phone sends a dose", lambda db: watch_store.save_import(db, s.pid, {"tz": "UTC", "med_doses": [
        ["2026-11-15T09:05:00+00:00", "Fictionol 10 mg tablet", "taken", 1, "tablet", "Apple Health"]]}))
    s.ask("viewer", "GET", path)

    def lead(db):
        with dbm.transaction(db):
            settings.put(db, "meds.refillLead", 30, pid=s.pid, by=1)
    s.step("the profile's meds.refillLead is 30", lead)
    s.ask("viewer", "GET", path)
    rev = next(x for x in s.ask("editor", "POST", path + "/counts", {"med": "fictionol", "day": "2026-11-15", "amount": 9, "unit": "tablets"},
                                want=201)["supply"])["rev"]
    s.ask("editor", "PUT", path, {"med": "fictionol", "lead": 3, "remind": True, "was": rev})
    s.ask("viewer", "GET", path)


# ---------------------------------------------------------------- a person's own, and changes to the records' ones

OWN = {"name": "Homemade 2 mg", "strength": "2 mg", "dose": "One a day", "route": "By mouth", "start": "2026-10-01",
       "stop": "", "status": "Active", "prescriber": "Dr. Made", "note": "Made-up note", "reason": ""}


def _lengths(s):
    """The longest text each field of a medication keeps, and one more."""
    from server import medications
    longest = {k: "x" * n for k, n in medications.FIELD_MAX.items()}
    body = {**longest, "start": "2026-10-01", "stop": "2026-10-02"}
    s.ask("editor", "POST", "medications/own", body, want=201)
    refused(s, "POST", "medications/own", [{"name": "x", "start": "2026-10-01", k: "x" * (n + 1)}
                                           for k, n in medications.FIELD_MAX.items()])


def own(s):
    from server import crypto
    doc = "d" * 32
    data = _two()
    data["events"].append({"id": 3, "k": "document", "t": "2026-09-02T09:00:00", "title": "Made-up letter"})
    data["details"]["3"] = {"type": "file", "url": f"/documents/{doc}"}
    s.records(data)
    s.db.execute("INSERT INTO documents(id, profile_id, path, ext) VALUES(?, ?, ?, 'pdf')", (doc, s.pid, crypto.enc("made.pdf")))
    path = "medications/own"
    made = s.ask("editor", "POST", path, OWN, want=201)
    eid, key = made["id"], made["key"]
    denied(s, "POST", path, OWN)
    refused(s, "POST", path, [{**OWN, **bad} for bad in (
        {"name": " "}, {"start": ""}, {"start": "October"}, {"start": "2026-02-30"}, {"start": "2201-01-01"},
        {"stop": "2026-09-30"})])
    s.ask("owner", "POST", path, {"name": "Second  own‮", "start": "2026-11-01", "stop": "2026-11-10"}, want=201)
    # what hangs on it follows a new name
    s.ask("editor", "POST", "journal", {"kind": "side_effect", "t": "2026-11-02", "title": "Made-up ache",
                                        "med": "Homemade 2 mg"}, want=201)
    one = f"{path}/{eid}"
    rows = s.ask("viewer", "GET", "medications/entries")["entries"]
    rev = next(x["rev"] for x in rows if x["id"] == eid)
    renamed = {**OWN, "name": "Homebrew 2 mg"}
    denied(s, "PUT", one, {**renamed, "was": rev})
    s.ask("editor", "PUT", one, renamed, want=409)
    s.ask("editor", "PUT", f"{path}/999", {**renamed, "was": rev}, want=404)
    refused(s, "PUT", one, [{**renamed, "was": rev, "name": ""}])
    s.ask("owner", "PUT", one, {**renamed, "was": rev})
    s.ask("editor", "PUT", one, {**renamed, "was": rev}, want=409)
    s.ask("editor", "POST", f"documents/{doc}/links", {"rec": {"type": "med", "id": eid}}, want=201)
    denied(s, "DELETE", one)
    gone = s.ask("editor", "DELETE", one)
    s.ask("editor", "DELETE", one, want=404)
    # its Undo: back with the key it had, the times it was started again and its documents
    again = [{"from": "2026-10-20", "to": "2026-10-25", "reason": "Made-up"}, {"from": "2026-11-05", "to": "", "reason": ""}]
    back = {**renamed, "key": key, "again": again, "links": gone["links"], "stop": "2026-10-15"}
    refused(s, "POST", path, [{**back, "key": "fictionol"}, {**back, "stop": ""}, {**back, "stop": "2026-10-21"}])
    s.ask("editor", "POST", path, back, want=201)
    s.ask("editor", "POST", path, back, want=400)
    rev = next(x["rev"] for x in s.ask("viewer", "GET", "medications/entries")["entries"] if x.get("key") == key)
    eid = next(x["id"] for x in s.ask("viewer", "GET", "medications/entries")["entries"] if x.get("key") == key)
    s.ask("editor", "PUT", f"{path}/{eid}", {**renamed, "stop": "2026-10-21", "was": rev}, want=400)
    s.ask("owner", "DELETE", f"{path}/2")
    _lengths(s)


def listed(s):
    s.records(_two())
    path = "medications/listed"
    fields = {"key": "fictionol", "name": "Fictionol 10 mg tablet", "strength": "10 mg", "dose": "One each morning",
              "route": "By mouth", "start": "2026-09-01", "stop": "", "status": "Active", "prescriber": "Dr. Made",
              "note": "Made-up note", "reason": ""}
    denied(s, "PUT", path, {**fields, "was": ""})
    s.ask("editor", "PUT", path, fields, want=409)
    s.ask("editor", "PUT", path, {**fields, "key": "nothing", "was": ""}, want=404)
    s.ask("editor", "PUT", path, {**fields, "key": "own:0123456789abcdef", "was": ""}, want=404)
    refused(s, "PUT", path, [{**fields, "start": "2026-13-01", "was": ""}, {**fields, "again": [{"from": "May"}], "was": ""}])
    s.ask("editor", "PUT", path, {**fields, "was": ""})
    rows = s.ask("viewer", "GET", "medications/entries")["entries"]
    s.ask("owner", "PUT", path, {**fields, "stop": "2026-10-01", "was": rows[0]["rev"]})

    hidden = "medications/hidden"
    body = {"key": "madeupine", "hidden": True}
    denied(s, "PUT", hidden, body)
    s.ask("editor", "PUT", hidden, {**body, "key": "nothing"}, want=404)
    s.ask("editor", "PUT", hidden, body)
    s.ask("owner", "PUT", hidden, {**body, "hidden": False})
    s.ask("owner", "PUT", hidden, {"key": "fictionol", "hidden": True})
    # put back as listed: every field as the records say it
    rows = s.ask("viewer", "GET", "medications/entries")["entries"]
    as_listed = {"key": "fictionol", "name": "Fictionol 10 mg tablet", "strength": "", "dose": "One tablet twice a day",
                 "route": "", "start": "2026-09-01", "stop": "", "status": "Active", "prescriber": "", "note": "",
                 "reason": ""}
    s.ask("editor", "PUT", path, {**as_listed, "was": rows[0]["rev"]})


def taking(s):
    s.records(_data(_med(1, "Fictionol 10 mg tablet"), _med(2, "Madeupine 5 mg capsule"),
                    _med(3, "Ended 1 mg tablet", status="Completed")))
    stopped, again, back = "medications/stopped", "medications/again", "medications/taking"
    stop = {"key": "fictionol", "day": "2026-11-10", "reason": "Made-up reason", "ahead": False}
    s.ask("editor", "POST", "medications/reminders", _line(until=None), want=201)
    denied(s, "POST", stopped, stop)
    s.ask("editor", "POST", stopped, {**stop, "key": "nothing"}, want=404)
    refused(s, "POST", stopped, [{**stop, "day": "10 Nov"}, {**stop, "day": "2026-02-30"}, {**stop, "day": "2201-01-01"},
                                 {**stop, "day": "2026-08-31"}, {**stop, "reason": "r" * 501},
                                 {"key": "ended", "day": "2026-11-10"}])
    was = s.ask("editor", "POST", stopped, stop)["was"]
    s.ask("editor", "POST", stopped, stop, want=400)
    denied(s, "POST", again, {"key": "fictionol", "day": "2026-11-12"})
    s.ask("editor", "POST", again, {"key": "nothing", "day": "2026-11-12"}, want=404)
    refused(s, "POST", again, [{"key": "fictionol", "day": "2026-11-09"}, {"key": "madeupine", "day": "2026-11-12"},
                               {"key": "fictionol", "day": "12 Nov"}])
    s.ask("owner", "POST", again, {"key": "fictionol", "day": "2026-11-12"})
    s.ask("owner", "POST", stopped, {"key": "fictionol", "day": "2026-11-14"})   # the time started again ends
    s.ask("editor", "POST", again, {"key": "ended", "day": "2026-10-01"})
    s.ask("editor", "POST", stopped, {"key": "ended", "day": "2026-10-05", "reason": ""})   # stopped by its record before
    # a day still to come: marked as ahead
    s.ask("editor", "POST", stopped, {"key": "madeupine", "day": "2026-12-01", "ahead": True})
    denied(s, "PUT", back, {"key": "fictionol", "was": was})
    s.ask("editor", "PUT", back, {"key": "nothing", "was": {}}, want=404)
    s.ask("editor", "PUT", back, {"key": "own:0123456789abcdef", "was": {}}, want=404)
    refused(s, "PUT", back, [{"key": "fictionol", "was": {"stop": "soon"}}, {"key": "fictionol", "was": {"reason": 1}}], want=400)
    one = {"from": "2026-11-11", "to": "2026-11-13", "reason": ""}
    refused(s, "PUT", back, [{"key": "fictionol", "was": {"stop": "2026-11-10", "again": bad}} for bad in (
        "often", [0] * 101, ["once"], [{**one, "from": "May"}], [{**one, "to": "2026-02-30"}],
        [{**one, "reason": "r" * 501}], [one, {**one, "from": "2026-11-12"}], [{**one, "to": ""}, one])])
    s.ask("editor", "PUT", back, {"key": "fictionol", "was": {"stop": "2026-11-12", "again": [one]}}, want=400)
    s.ask("editor", "PUT", back, {"key": "fictionol", "was": was})
    s.ask("owner", "PUT", back, {"key": "madeupine", "was": {}})


def often(s):
    """As many times started again as are kept: one more is refused, of a start and of a stop."""
    from server import db as dbm, medications, records
    s.records(_two())
    days = [str(datetime.date(2021, 1, 1) + datetime.timedelta(days=2 * i)) for i in range(100)]
    again = [{"from": d, "to": d, "reason": ""} for d in days]
    with dbm.transaction(s.db):
        medications.put_taking(s.db, s.pid, {"id": 1, "username": "recorder"}, "fictionol",
                               {"stop": "2020-02-01", "again": again})
    records.forget()
    # listed with an end before today, so stopped
    s.ask("editor", "POST", "medications/again", {"key": "fictionol", "day": "2026-10-01"}, want=400)

    def listed_again(db):
        with dbm.transaction(db):
            records.store(db, s.pid, _data(_med(9, "Fictionol 20 mg tablet", t="2026-10-20T09:00:00", dose="One at night")),
                          "upload")
    s.step("fictionol listed again", listed_again)
    s.ask("editor", "POST", "medications/stopped", {"key": "fictionol", "day": "2026-11-10"}, want=400)


# ---------------------------------------------------------------- the night the clocks change

def night(s):
    """New York, 1 November 2026: 01:30 comes twice."""
    s.records(_two())
    chosen(s, "dates.timeZone", "America/New_York")
    s.ask("editor", "POST", "medications/reminders", _line(times=["01:30", "02:30"], amounts=None, start="2026-10-01"),
          want=201)
    at = _dose("2026-11-01T01:30", slot="01:30", day="2026-11-01", seen=[])
    first = s.ask("editor", "POST", "medications/doses", at, want=201)
    said = s.ask("editor", "POST", "medications/doses", at, want=409)
    s.ask("editor", "POST", "medications/doses", {**at, "seen": said["unseen"]}, want=201)
    s.ask("editor", "POST", "medications/doses", _dose("2026-11-01T02:30", slot="02:30", seen=said["unseen"]), want=409)
    # one taken late the evening before stands for the time after midnight
    s.ask("editor", "POST", "medications/doses", _dose("2026-10-31T23:55"), want=201)
    s.ask("owner", "POST", "medications/doses", _dose("2026-11-01T00:10", seen=[first["id"]]), want=409)
    one = s.ask("viewer", "GET", "medications/reminders")["reminders"][0]
    s.ask("editor", "PUT", "medications/reminders/1",
          {**_line(times=["01:00"], amounts=None, start="2026-10-01"), "was": one["rev"]})


# ---------------------------------------------------------------- the person's day

def zones(s):
    """At 03:00 UTC, the server in New York: "today" is the server's until a person has a time zone of their own, and a
    schedule line's is its zone's."""
    s.records(_two())
    _phone(s)
    # no zone chosen: a line without one is on UTC's clock, and a dose names no zone
    s.ask("editor", "POST", "medications/doses", _dose("2026-11-15T07:00", seen=[]), want=201)
    for zone, late, after in (("Asia/Tokyo", "2026-11-16", "2026-11-17"), ("America/Los_Angeles", "2026-11-15", "2026-11-16")):
        chosen(s, "dates.timeZone", zone)
        # a day after the person's today is taken, the next refused; a count's day up to a day after it
        s.ask("editor", "POST", "medications/doses", _dose(f"{late}T23:00", status="skipped"), want=201)
        s.ask("editor", "POST", "medications/doses", _dose(f"{after}T00:00", status="skipped"), want=400)
        if late == "2026-11-16":   # stopped today there, tomorrow on the server's clock: not a day still to come
            s.ask("editor", "POST", "medications/stopped", {"key": "madeupine", "day": "2026-11-15"})
        s.ask("editor", "POST", "medications/supply/counts",
              {"med": "fictionol", "day": "2026-11-16", "amount": 3, "unit": "ml"}, want=201 if late == "2026-11-16" else 400)
        if late == "2026-11-16":   # a line with no zone is on the person's clock
            made = s.ask("editor", "POST", "medications/reminders", _line(tz=None, start="2026-11-01"), want=201)
            s.ask("editor", "PUT", f"medications/reminders/{made['id']}",
                  {**_line(tz=None, times=["09:00"], amounts=None), "was": made["reminders"][0]["rev"]})
    # the phone's doses of this morning and the evening before, not among those the page showed
    said = s.ask("editor", "POST", "medications/doses", _dose("2026-11-15T07:10", seen=[1]), want=409)
    s.ask("editor", "POST", "medications/doses",
          _dose("2026-11-15T07:10", seen=[1, *(x for x in said["unseen"] if x > 0)],
                seen_phone=[-x for x in said["unseen"] if x < 0]), want=201)
    s.ask("editor", "POST", "medications/stopped", {"key": "fictionol", "day": "2026-11-15"})


# ---------------------------------------------------------------- a change to a line that has changes before it

def middle(s):
    """A From put before the lines that keep the days before earlier changes: one ends sooner, one goes; a line that
    is paused, ends today, turns As needed, goes to another medication, or whose medication has stopped."""
    s.records(_two())
    path = "medications/reminders"

    def make(**more):
        made = s.ask("editor", "POST", path, _line(**more), want=201)
        return f"{path}/{made['id']}", made["reminder"]["rev"] if "rev" in made["reminder"] else made["reminders"][0]["rev"]

    def put(one, rev, want=200, **more):
        got = s.ask("editor", "PUT", one, {**_line(**more), "was": rev}, want=want)
        return got["reminders"][0]["rev"] if want == 200 else got

    for first, then in (("2026-11-01", "2026-11-20"), ("2026-11-15", "2026-11-15")):
        one, rev = make(start=first)
        rev = put(one, rev, times=["07:00"], amounts=None, start="2026-12-01")
        put(one, rev, times=["06:00"], amounts=None, start=then)
    one, rev = make()
    s.ask("editor", "PATCH", one, {"paused": True})
    rev = s.ask("viewer", "GET", path)["reminders"][-1]["rev"]
    put(one, rev, times=["10:00"], amounts=None)
    s.ask("editor", "PATCH", one, {"on": True, "paused": False})
    # ends today, and today's dose is logged: today stays as it was
    one, rev = make(until="2026-11-15", times=["08:00"], amounts=None)
    s.ask("editor", "POST", "medications/doses", _dose(slot="08:00"), want=201)
    put(one, rev, times=["09:00"], amounts=None, until="2026-11-15")
    # amounts to more decimals than a supply keeps, and as text and true
    two = ["08:00", "20:00"]
    one, rev = make(med="madeupine", times=two, amounts=[{"amount": 1.23456789, "unit": "ml"}, {"amount": "2", "unit": "ml"}])
    rev = put(one, rev, med="madeupine", times=two, amounts=[{"amount": True}, {"amount": 2.0000001}])
    # As needed, Remind me off: the days before keep Remind me as it was
    one, rev = make(med="madeupine")
    rev = put(one, rev, med="madeupine", asneeded=True, times=[], amounts=None, on=False, dose={"amount": "2", "unit": "ml"})
    # As needed given a time, with another dose logged today: none of the line's own is asked for twice
    s.ask("editor", "POST", "medications/doses", _dose("2026-11-15T03:00", med="madeupine"), want=201)
    put(one, rev, med="madeupine")
    one, rev = make()
    put(one, rev, med="madeupine")
    # the medication has a new name, then isn't current: its line is still changed
    one, rev = make()
    fields = {"key": "fictionol", "name": "Renamed 10 mg tablet", "start": "2026-09-01", "status": "Active", "was": ""}
    s.ask("editor", "PUT", "medications/listed", fields)
    rev = put(one, rev, times=["11:00"], amounts=None)
    s.ask("editor", "POST", "medications/stopped", {"key": "fictionol", "day": "2026-11-14"})
    rev = put(one, rev, times=["12:00"], amounts=None)
    put(one, rev, want=400, med="nothing")


# ---------------------------------------------------------------- whose today, and a listing that stops

def today(s):
    """A line's day is on its own clock, the person's and the server's being others; a dose logged on another clock,
    and the phone's, count for it; and a line set before a listing of its medication stopped runs again once turned on."""
    from server import db as dbm, records, watch_store
    s.records(_two())
    path = "medications/reminders"
    chosen(s, "dates.timeZone", "America/New_York")

    def changed(tz, *times, then="18:00", dose=None, phone=None):
        """A line in tz at times, changed after dose or phone: the answer of the change."""
        made = s.ask("editor", "POST", path, _line(tz=tz, times=list(times), amounts=None), want=201)
        if dose:
            s.ask("editor", "POST", "medications/doses", dose, want=201)
        if phone:
            s.step("the phone sends a dose", lambda db: watch_store.save_import(db, s.pid, {
                "tz": "America/New_York", "med_doses": [[phone, "Fictionol 10 mg tablet", "taken", 1, "tablet", "Apple Health"]]}))
        got = s.ask("editor", "PUT", f"{path}/{made['id']}",
                    {**_line(tz=tz, times=[then], amounts=None), "was": made["reminders"][0]["rev"]})
        s.ask("editor", "DELETE", f"{path}/{made['id']}")
        return got

    changed("Pacific/Kiritimati", "08:00")   # the 16th there
    changed("UTC", "12:00", phone="2026-11-15T07:05:00-05:00")
    # logged in Tokyo after midnight: the evening before on the line's clock
    chosen(s, "dates.timeZone", "Asia/Tokyo")
    changed("UTC", "20:00", dose=_dose("2026-11-16T05:00"))
    chosen(s, "dates.timeZone", "Pacific/Kiritimati")
    made = s.ask("editor", "POST", path, _line(tz="UTC", start="2026-10-01"), want=201)

    def stopped_listing(db):
        with dbm.transaction(db):
            records.store(db, s.pid, _data(_med(9, "Fictionol 20 mg tablet", t="2026-10-20T09:00:00", status="Stopped",
                                               dose="One at night")),
                          "upload")
    s.step("a stronger listing arrives, stopped", stopped_listing)
    one = f"{path}/{made['id']}"
    s.ask("editor", "PATCH", one, {"on": True})
    got = s.ask("editor", "PATCH", one, {"paused": False})
    # put on another medication: what it kept of this one's stops doesn't go with it
    s.ask("editor", "PUT", one, {**_line(med="madeupine", tz="UTC", start="2026-10-01"), "was": got["reminders"][0]["rev"]})


# ---------------------------------------------------------------- doses beside one another

def beside(s):
    """A dose of the day before or after that stands for the same time, another medication's, the words the refusal
    says in each date format, a correction that keeps its zone, and one after its medication's records have gone."""
    from server import db as dbm, records, watch_store
    got = s.records(_two())
    path, lines = "medications/doses", "medications/reminders"
    chosen(s, "dates.timeZone", "America/New_York")
    # three lines at one time: over, not begun and running; a dose's zone is the running one's
    for tz, start, until in (("Asia/Tokyo", "2026-10-01", "2026-10-31"), ("Asia/Kolkata", "2026-12-01", None),
                             ("Europe/Paris", "2026-11-01", None)):
        s.ask("editor", "POST", lines, _line(tz=tz, times=["23:30"], amounts=None, start=start, until=until,
                                             days=["mo", "tu", "we", "th", "fr", "sa", "su"]), want=201)
    first = s.ask("editor", "POST", path, _dose("2026-11-15T00:10", note="  with  food  ", amount=0.123456789), want=201)
    s.ask("editor", "POST", path, _dose("2026-11-14T23:35", seen=[]), want=409)
    s.ask("editor", "POST", path, _dose("2026-11-14T23:30", slot="23:30", seen=[first["id"]]), want=201)
    # another medication's, typed and the phone's, aren't asked about
    s.ask("editor", "POST", path, _dose("2026-11-12T09:00", med="madeupine"), want=201)
    s.step("the phone sends doses", lambda db: watch_store.save_import(db, s.pid, {"tz": "America/New_York", "med_doses": [
        ["2026-11-12T09:00:00-05:00", "Madeupine 5 mg capsule", "taken", 1, "capsule", "Apple Health"]]}))
    s.ask("editor", "POST", path, _dose("2026-11-12T09:05", seen=[]), want=201)
    # four and more of one day, at midnight and noon, in each way of writing a date
    for day, fmt in (("2026-11-10", None), ("2025-11-08", "ymd"), ("2025-11-07", "dmy"), ("2025-11-06", None)):
        chosen(s, "dates.format", fmt or "mdy")
        for hour in ("00:00", "12:00", "13:00", "14:00")[:4 if day == "2026-11-10" else 1]:
            s.ask("editor", "POST", path, _dose(f"{day}T{hour}"), want=201)
        s.ask("editor", "POST", path, _dose(f"{day}T15:00", seen=[]), want=409)
    # a correction keeps the zone it was logged in, whatever the person's is now
    chosen(s, "dates.timeZone", "Asia/Tokyo")
    one = f"{path}/{first['id']}"
    rev = first["doses"][0]["rev"]
    rev = s.ask("editor", "PUT", one, _dose("2026-11-15T00:20", amount="2", was=rev))["doses"][0]["rev"]

    def undone(db):
        with dbm.transaction(db):
            records.drop(db, s.pid, got)
    s.step("the records' import is undone", undone)
    s.ask("editor", "PUT", one, _dose("2026-11-15T00:30", amount=True, was=rev))


# ---------------------------------------------------------------- your own, stopped and started again

def own_taking(s):
    """An own medication stopped and started again; a start to come giving way; what Undo puts back; and what Edit
    keeps of them."""
    from server import db as dbm, records
    s.records(_two())
    stopped, again, back = "medications/stopped", "medications/again", "medications/taking"
    made = s.ask("editor", "POST", "medications/own", OWN, want=201)
    eid, key = made["id"], made["key"]

    seen = {"rev": made["records"]["medications"]}

    def rev():
        """The own entry's version, as the latest answer's records give it."""
        return next(m["own"]["rev"] for m in seen["rev"] if m["key"] == key)

    def ask(*args, **kw):
        got = s.ask(*args, **kw)
        if "records" in got:
            seen["rev"], seen["key"] = got["records"]["medications"], got.get("key")
        return got

    was = ask("editor", "POST", stopped, {"key": key, "day": "2026-11-10"})["was"]
    one = f"medications/own/{eid}"
    kept = {**OWN, "stop": "2026-11-10", "status": "Stopped"}
    ask("editor", "PUT", one, {**kept, "note": "Another note", "was": rev()})   # the moment it was stopped, kept
    then = ask("editor", "POST", again, {"key": key, "day": "2026-11-12"})["was"]
    ask("editor", "PUT", back, {"key": key, "was": then})   # the stop put back, with the moment it was pressed
    coming = {"from": "2026-12-01", "to": "2026-12-15", "reason": ""}   # a time to come, put as Undo puts it
    ask("editor", "PUT", back, {"key": key, "was": {"stop": "2026-11-10", "status": "Stopped", "again": [coming]}})
    ask("editor", "PUT", one, {**kept, "dose": "Two a day", "was": rev()})
    then = ask("editor", "POST", again, {"key": key, "day": "2026-12-20"})["was"]   # a start after it
    ask("editor", "POST", again, {"key": key, "day": "2026-12-20"}, want=400)
    ask("editor", "PUT", back, {"key": key, "was": then})   # the start taken away, the stop's moment back with it
    ask("editor", "PUT", back, {"key": key, "was": was})
    # a stop to come, and a start after it, stopped in its turn
    ask("editor", "POST", stopped, {"key": key, "day": "2026-12-01", "ahead": True})
    ask("editor", "POST", again, {"key": key, "day": "2026-12-05"})
    ask("editor", "POST", stopped, {"key": key, "day": "2026-12-10", "reason": "Made-up"})   # that start ends
    # changes to one of the records: started again, then put back as listed, and that undone
    listed = "medications/listed"
    ask("editor", "POST", stopped, {"key": "fictionol", "day": "2026-11-10"})
    ask("editor", "POST", again, {"key": "fictionol", "day": "2026-11-12"})
    as_listed = {"key": "fictionol", "name": "Fictionol 10 mg tablet", "strength": "", "dose": "One tablet twice a day",
                 "route": "", "start": "2026-09-01", "stop": "", "status": "Active", "prescriber": "", "note": "",
                 "reason": ""}

    def change():
        return next(m["change"] for m in seen["rev"] if m["key"] == "fictionol")

    before = ask("editor", "PUT", listed, {**as_listed, "was": change()["rev"]})["was"]
    periods = [{"from": "2026-11-12", "to": "", "reason": ""}]
    ask("editor", "PUT", listed, {**as_listed, "stop": "2026-11-10", "status": "Stopped", "again": periods, "was": ""})
    ask("editor", "PUT", listed, {**as_listed, "dose": "One at night", "stop": "2026-11-10", "status": "Stopped",
                                    "strength": "10 mg", "route": "By mouth", "prescriber": "Dr. Made",
                                    "note": "Made-up note", "reason": "Made-up", "was": change()["rev"]})
    # stopped by its record on the very day it's started again; a stop before a second strength began
    def more(db):
        with dbm.transaction(db):
            records.store(db, s.pid, _data(_med(7, "Twofold 5 mg tablet"), _med(8, "Twofold 10 mg tablet", t="2026-10-01T09:00:00"),
                                           _med(9, "Ended 1 mg tablet", status="Stopped", t="2026-10-01T09:00:00")), "upload")
    s.step("more records arrive", more)
    ask("editor", "POST", stopped, {"key": "twofold", "day": "2026-09-15"}, want=400)
    ask("editor", "POST", again, {"key": "ended", "day": "2026-10-01"})


# ---------------------------------------------------------------- what follows a rename back

def followed(s):
    """What was added under a new name goes back with the rename's undo, but what has moved elsewhere since stays; a
    rename of two at once; and two records joined, which moves nothing."""
    s.records(_data(_med(1, "Fictionol 10 mg tablet"), _med(2, "Madeupine 5 mg capsule"),
                    _med(3, "Fictionol 10 mg tablet", t="2026-09-01T10:00:00")))
    doses, path = "medications/doses", "edits"
    moved = s.ask("editor", "POST", doses, _dose("2026-11-15T07:00"), want=201)
    made = s.ask("editor", "POST", path, {"event": 1, "action": "rename", "title": "Renamedol 10 mg tablet", "also": [3]},
                 want=201)
    s.ask("editor", "POST", "medications/reminders", _line(med="renamedol"), want=201)
    s.ask("editor", "POST", doses, _dose("2026-11-15T09:00", med="renamedol"), want=201)
    s.ask("editor", "PUT", f"{doses}/{moved['id']}",
          _dose("2026-11-15T07:00", med="madeupine", was=s.ask("viewer", "GET", doses)["doses"][0]["rev"]))
    s.ask("editor", "DELETE", f"{path}/{made['id']}")   # the batch, undone as one
    made = s.ask("editor", "POST", path, {"event": 1, "action": "merge", "other": 2}, want=201)
    s.ask("editor", "DELETE", f"{path}/{made['id']}")


# ---------------------------------------------------------------- a body the route's shape refuses, or converts

def shapes(s):
    """One of each body with a field that isn't its type (422), the lengths of the lists of doses seen, a request
    signed out, and a medication whose key is longer than a supply's row takes."""
    s.records(_data(*(_med(1, "Fictionol 10 mg tablet"), _med(2, "Madeupine 5 mg capsule", dose="One at night"),
                      _med(3, "Longol " + "x" * 300))))
    long = "longol " + "x" * 300
    s.ask("editor", "PUT", "medications/supply", {"med": long, "was": ""}, want=400)
    s.ask("editor", "POST", "medications/supply/counts", {"med": long, "day": "2026-11-10", "amount": 1, "unit": "ml"}, want=400)
    base = "medications/"
    s.ask(None, "POST", base + "doses", _dose(), want=401)
    s.ask(None, "GET", base + "reminders", want=401)
    for method, path, body in (
            ("POST", "reminders", _line(times="08:00")), ("PATCH", "reminders/1", {"on": "maybe"}),
            ("POST", "doses", _dose(seen=[1.5])), ("POST", "doses", _dose(amount="two")), ("POST", "own", {"name": 5}),
            ("PUT", "listed", {"key": "fictionol", "again": "often"}), ("POST", "stopped", {"key": "fictionol"}),
            ("PUT", "taking", {"key": "fictionol", "was": []}), ("PUT", "hidden", {"key": "fictionol", "hidden": "maybe"}),
            ("PUT", "supply", {"med": "fictionol", "usual_days": "30"}),
            ("PUT", "supply", {"med": "fictionol", "remind": 1}),
            ("PUT", "supply", {"med": "fictionol", "usual_qty": {"amount": True, "unit": "ml"}}),
            ("POST", "supply/counts", {"med": "fictionol", "day": "2026-11-10", "amount": "2", "unit": "ml"}),
            ("DELETE", "supply/counts/x", {"med": "fictionol"})):
        s.ask("editor", method, base + path, body, want=422)
    many = lambda n, name: json.dumps(_dose(**{"seen": [], name: list(range(2, n + 2))}), separators=(",", ":")).encode()   # noqa: E731
    head = {"content-type": "application/json"}
    for name in ("seen", "seen_phone"):
        s.ask("editor", "POST", base + "doses", many(1001, name), want=422, headers=head)
    s.ask("editor", "POST", base + "doses", many(1000, "seen"), want=201, headers=head)
