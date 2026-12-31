"""The phone app's cases, for phone.py alone (record.py has none of them: cases() is empty). Together they ask every kind of
request the app's own answer makers ask (its scripts/make_*_answers.py): each method, route, query and status.

A case is play(s), s a phone.Session: s.ask is a request, and what comes of one (an id, a mark) goes into the next. What
is set up beside the requests goes through s's builders, which the recording holds as rows. All of it is made up."""
import io, json, os, struct, zipfile

NY = "America/New_York"
DAILY = ["mo", "tu", "we", "th", "fr", "sa", "su"]
TABLET, TWO = {"amount": 1, "unit": "tablet"}, {"amount": 2, "unit": "tablets"}
BASE = "2026-12-11T12:00"   # a Friday noon in New York
LONG = "Bartholomewin-Featherstonehaugh antibodies, immunoglobulin G, quantitative, by immunoassay"


def cases(fixtures):
    return []


# ---------------------------------------------------------------- what the files of a portal would bring

def med(name, day, dose="", status="Active", **d):
    return "med", name, day, {"type": "med", "instructions": dose, "status": status, **d}


def rx(name, day, kind="med", **d):
    return "rx", name, day, {"type": kind, **d}


def listed(*rows):
    return {"events": [{"id": i, "t": t, "k": k, "title": name, "sub": ""} for i, (k, name, t, _) in enumerate(rows, 1)],
            "details": {str(i): d for i, (_, _, _, d) in enumerate(rows, 1)}}


def ev(i, k, t, title="Office visit", sub="", detail=None, **kw):
    return {"id": i, "k": k, "t": t, "title": title, "sub": sub, **kw}, detail


def of(*made, **more):
    return {"events": [e for e, _ in made], "details": {str(e["id"]): d for e, d in made if d is not None}, **more}


def report(i, t, title, rows, facts=None, **kw):
    detail = {"type": "result", "order": title, "provider": "Dr. Avery Lin", "status": "Final", "rows": rows, **(facts or {})}
    return ev(i, "labitem", t, title, "Dr. Avery Lin · Final", detail, hidden=1, **kw)


def lab(name, unit, pts, panel="", txt=(), **kw):
    return {"name": name, "unit": unit, "panel": panel, "pts": [[*p, *[""] * (7 - len(p))] for p in pts],
            "txt": [list(t) for t in txt], **kw}


def points(low, high, *rows, at="T08:30:00"):
    return [[day + at, float(said), low, high, "", said] for day, said in rows]


def clinic():
    return of(
        report(1, "2026-03-02T08:30:00", "CBC W/O DIFF", [["Hemoglobin", "11.4", "g/dL", "12.0 - 15.5", "L"],
                                                          ["Platelet Count", "250", "10*3/uL", "150-400", ""]]),
        report(2, "2026-03-02T08:30:00", "VITAMIN D, 25-HYDROXY", [["Vitamin D", "20", "ng/mL", "30 - 100", "A"],
                                                                   ["Color of Urine", "Yellow", "", "Yellow", ""]],
               {"status": "Preliminary", "specimen": "Blood", "lab": "Riverbend Lab", "dx": ["Anemia", "Fatigue"]}),
        ev(3, "lab", "2026-03-02T08:30:00", "4 lab results", "CBC W/O DIFF, VITAMIN D", {"type": "labday", "ids": [1, 2]}, abn=2),
        ev(6, "visit", "2026-03-02T09:00:00", "Office visit", "Dr. Ana Pérez · Riverbend Clinic",
           {"type": "visit", "who": "Dr. Ana Pérez", "where": "Riverbend Clinic", "dx": "Anemia", "procs": ["Blood draw"],
            "note": 'See <a href="https://example.org/x">the plan</a>.<br>TSH <a lot below 5'}),
        ev(7, "claim", "2026-03-02T12:00:00", "Office visit", "Example Health Plan", {"type": "claim", "insurer": "Example Health Plan"}),
        ev(9, "letter", "2026-04-22", "After-visit letter", "Riverbend Clinic",
           {"type": "letter", "html": "<h3>Plan</h3><p>Iron,&nbsp;daily.</p><script>alert(1)</script>"}),
        ev(10, "message", "2026-04-23T19:05:00Z", "Iron", "2 messages", {"type": "conversation", "messages": [
            {"from": "You", "t": "2026-04-23T19:05:00Z", "body": "With food?", "att": []},
            {"from": "Dr. Ana Pérez", "t": "2026-04-24T02:05:00Z", "body": "<div>Yes.</div>", "att": ["Leaflet.pdf"]}]}),
        ev(11, "immunization", "2026-02-01", "Influenza vaccine", "", {"type": "immunization", "vaccine": "Influenza vaccine"}),
        ev(12, "stay", "2026-01-28T21:40:00", "Hospital stay · Northfield General", "Fever",
           {"type": "stay", "discharge": True, "where": "Northfield General"}, end="2026-02-01T14:10:00"),
        ev(13, "med", "2026-03-05", "Iron 65 mg", "", {"type": "med", "instructions": "1 daily", "end": "2026-06-01"}),
        ev(14, "imaging", "2026-02-20", "Chest X-ray", "Riverside Imaging",
           {"type": "result", "rows": [], "report": [["impression", "Clear lungs."]]}),
        labs=[lab("Hemoglobin", "g/dL", [["2026-03-02T08:30:00", 11.4, 12.0, 15.5, "L", "11.4"]], "CBC W/O DIFF"),
              lab("Platelet Count", "10*3/uL", [["2026-03-02T08:30:00", 250, 150, 400, "", "250"]], "CBC W/O DIFF"),
              lab("Vitamin D", "ng/mL", [["2026-03-02T08:30:00", 20, None, None, "A", "20"]], "VITAMIN D, 25-HYDROXY"),
              lab("Color of Urine", "", [], txt=[["2026-03-02T08:30:00", "Yellow"]])])


def outside():
    return of(report(21, "2026-03-02T08:30:00", "Outside panel", [["Hemoglobin", "114", "g/L", "120-155", "L"]]),
              ev(22, "lab", "2026-03-02T08:30:00", "1 lab result", "Outside panel", {"type": "labday", "ids": [21]}),
              labs=[lab("Hemoglobin", "g/L", [["2026-03-02T08:30:00", 114, 120, 155, "L", "114"]], "Outside panel")])


# ---------------------------------------------------------------- shared builders

def line(s, pid, key, times=(), amounts=None, days=DAILY, start="2026-12-01", until=None, on=True, paused=False, dose=None,
         tz=NY):
    from server import med_reminders

    def do(db):
        r = med_reminders.check(db, pid, key, list(times), list(days), start, until, tz, None, amounts and list(amounts),
                                not times, dose)
        rid = med_reminders.add(db, pid, s.who(db), r, on)
        if paused:
            med_reminders.change(db, pid, rid, s.who(db), paused=True)
        return rid
    return s.change(do)


def took(s, pid, key, t, status="taken", slot=None, amount=None, note=None, need=False):
    from server import med_log
    return s.change(lambda db: med_log.add(db, pid, s.who(db), med_log.check(db, pid, key, t, status, note, slot, None, None,
                                                                            amount, need)))


def meds_of(s, pid):
    from server import records
    return json.loads(records.served(s.db, pid))["medications"]


def usual(s, name="Ben"):
    pid = s.profile(name)
    s.bring(pid, listed(
        med("Metformin 500 mg", "2024-03-04", "Take 1 tablet twice a day"), med("Lisinopril 10 mg", "2023-06-12", "Take 1 tablet daily"),
        med("Albuterol inhaler", "2025-02-01", "2 puffs when needed"), rx("Lisinopril 10 mg", "2026-11-16", daysSupply="30", pharmacy="Corner Pharmacy"),
        med("Amoxicillin 500 mg", "2022-01-10", end="2022-01-20"), med("Omeprazole 20 mg", "2021-05-01", end="2021-07-01")), "csv-labs")
    line(s, pid, "metformin", ["08:00", "18:00"], [TABLET, TABLET], on=False)
    line(s, pid, "lisinopril", ["08:00"], [TABLET])
    line(s, pid, "albuterol", dose={"amount": 2, "unit": "puffs"}, on=False)
    took(s, pid, "lisinopril", "2026-12-11T08:06", slot="08:00", amount=TABLET)
    took(s, pid, "metformin", "2026-12-10T08:02", slot="08:00", amount=TABLET)
    return pid


class Book:
    """One profile's routes under /api/profiles/{pid}/."""
    def __init__(self, s, pid):
        self.s, self.pid = s, pid

    def __call__(self, method, path, body=None):
        return self.s.ask(method, f"/api/profiles/{self.pid}/{path}".rstrip("/"), body)

    def meds(self, query=""):
        return self("GET", f"phone/medications{query}")

    def page(self, key, query=""):
        return self("GET", f"phone/medications/{ref(key)}{query}")

    def lines(self, key):
        return self("GET", f"phone/medications/{ref(key)}/schedule")

    def schedule(self, method, key, body=None, rid=None):
        return self(method, f"phone/medications/{ref(key)}/schedule" + (f"/{rid}" if rid else ""), body)

    def tap(self, row, state="taken", **more):
        return self("POST", "phone/doses", {"dose": row["id"], "state": state, "seen": row["seen"], **more})

    def undo(self, did):
        return self("DELETE", f"phone/doses/{did}")


def ref(key):
    from server import phone_meds
    return phone_meds.ref(key)


def row(rows, start, at=None):
    return next(r for r in rows if r["name"].startswith(start) and (at is None or r["at"] == at))


# ---------------------------------------------------------------- medications and doses

def doses(s):
    s.put(dates__timeZone=NY, dates__format="mdy")
    pid = usual(s)
    b = Book(s, pid)
    first = b.meds()
    for key in ("metformin", "lisinopril", "albuterol", "amoxicillin"):
        b.page(key)
        b.lines(key)
    b.page("nosuchmedication")
    b.lines("nosuchmedication")
    morning, evening = row(first["today"], "Metformin", "08:00"), row(first["today"], "Metformin", "18:00")
    spare = first["any_time"][0]
    out = b.tap(morning)
    b.meds()
    b.tap(morning)
    b.tap(evening)
    now = {**evening, "seen": [*evening["seen"], out["logged_id"]]}
    b.tap(now)
    b.tap(now, early=True)
    b.meds()
    b.undo(out["logged_id"])
    b.undo(out["logged_id"])
    morning = row(b.meds()["today"], "Metformin", "08:00")
    for state, more in (("skipped", {}), ("late", {}), ("taken", {"at": "09:15"})):
        b.undo(b.tap(morning, state, **more)["logged_id"])
    b.tap(morning, at="23:00")
    out = b.tap(spare)
    b.meds()
    b.tap(spare)
    b.undo(out["logged_id"])
    b.tap({"id": morning["id"][:-4] + "0000", "seen": []})   # a dose there isn't
    log = b.page("metformin")["log"]
    b.tap(log["dose"])
    b.tap(log["dose"])
    b.page("metformin")
    s.clock("2026-12-12T00:05")
    b.tap(morning)
    b.meds()
    b.page("metformin")
    s.clock("2026-12-12T02:00", "Asia/Tokyo")
    s.set_zone("Asia/Tokyo")
    s.put(dates__timeZone="Asia/Tokyo", dates__format="dmy")
    b.meds()
    s.set_zone(NY)
    s.put(dates__timeZone=NY, dates__format="mdy")
    s.clock(BASE)
    from server import medications
    s.change(lambda db: medications.mark_stopped(db, pid, s.who(db), "metformin", "2026-12-10", ""))
    b.tap(evening)


def schedules(s):
    s.put(dates__timeZone=NY, dates__format="mdy")
    b = Book(s, usual(s))
    first = b.meds()
    morning = row(first["today"], "Metformin")
    b.page("metformin")
    now = b.lines("metformin")
    mine, new = now["lines"][0], now["new"]
    rid = mine["id"]

    def form(of_):
        return {k: of_[k] for k in ("times", "days", "from", "until", "asneeded", "usual", "on", "was")}

    def times(*rows):
        return [{"at": at, "amount": amount, "unit": unit} for at, amount, unit in rows]
    for more in ({"times": []}, {"times": times(("08:00", "1", "tablet"), ("18:00", "none", "tablet"))}, {"days": []},
                 {"from": None}, {"until": "2020-01-01"}, {"asneeded": True, "usual": {"amount": "0", "unit": "puffs"}},
                 {"times": times(("08:00", "1,250", "mg"), ("18:00", "1", "tablet"))}):
        b.schedule("PUT", "metformin", {**form(mine), **more}, rid)
    b.tap(morning)
    moved = {**form(mine), "times": times(("09:30", "1", "tablet"), ("18:00", "1", "tablet"))}
    b.schedule("PUT", "metformin", moved, rid)
    b.schedule("PUT", "metformin", moved, rid)
    b.schedule("PUT", "metformin", form(mine), rid)
    b.page("metformin")
    b.lines("metformin")
    b.meds()
    for body in ({"on": True}, {"on": False}, {"paused": True}, {"paused": False}, {"on": True}):
        b.schedule("PATCH", "metformin", body, rid)
    b.schedule("POST", "metformin", {**new, "times": times(("21:00", "2", "tablets")), "days": ["mo", "we"], "until": "2027-01-31"})
    b.schedule("POST", "metformin", {**new, "times": []})
    b.lines("metformin")
    b.schedule("DELETE", "metformin", rid=rid)
    b.schedule("DELETE", "metformin", rid=rid)
    b.lines("metformin")
    b.page("metformin")
    b.meds()


def taking(s):
    """Stopped and started again by the person, and taken back."""
    s.put(dates__timeZone=NY, dates__format="mdy")
    b = Book(s, usual(s))
    b.meds()
    was = b.page("metformin")["taking"]
    b.page("omeprazole")
    form = {"can": "stop", "day": "2026-12-11", "why": "", "was": was["was"]}

    def sent(**more):
        return b("POST", f"phone/medications/{ref('metformin')}/taking", {**form, **more})

    def take_back():
        rows = b("GET", "phone/changes")["rows"]
        which = next(r["undo"]["id"] for r in rows if r["undo"] and r["undo"]["kind"] == "taking")
        b("DELETE", f"phone/medications/taking/{which}")
        return which
    sent(day="2020-01-01")
    sent(why="x" * 501)
    sent(was="another")
    sent(why="Upset stomach")
    b.page("metformin")
    b("DELETE", f"phone/medications/taking/{take_back()}")
    form["was"] = b.page("metformin")["taking"]["was"]
    sent(day="2026-12-10", why="Upset stomach")
    b.meds()
    again = b.page("metformin")["taking"]
    b.lines("metformin")
    sent(can="again", day="2026-12-01", why=None, was=again["was"])
    sent(can="again", why=None, was=again["was"])
    b.page("metformin")
    b.lines("metformin")
    b.meds()
    b("GET", "phone/changes")


def pages(s):
    """More of everything than one answer has."""
    s.put(dates__timeZone=NY, dates__format="mdy")
    pid = s.profile("Many")
    word = lambda n: chr(97 + n // 26) + chr(97 + n % 26)   # noqa: E731  (a number in a name is taken for its strength)
    rows = [med(f"Currentol{word(n)} 5 mg", "2026-01-01", "One a day") for n in range(104)]
    rows += [med(f"Pastine{word(n)} 5 mg", "2020-01-01", end="2020-03-01") for n in range(104)]
    rows += [rx("Currentolaa 5 mg", f"{2021 + n // 12}-{n % 12 + 1:02d}-03", daysSupply="30") for n in range(52)]
    rows += [med("Changeol 5 mg", f"{2021 + n // 12}-{n % 12 + 1:02d}-01", f"Take {n % 2 + 1} a day") for n in range(52)]
    s.bring(pid, listed(*rows), "csv-labs")
    for n in range(52):
        took(s, pid, "currentolaa", f"2026-{n // 28 + 9:02d}-{n % 28 + 1:02d}T08:00")
    b = Book(s, pid)
    got = b.meds()
    b.meds(f"?now={got['now_next']}")
    b.meds(f"?ended={got['ended_next']}")
    page = b.page("currentolaa")
    b.page("currentolaa", f"?after={page['log']['next']}")
    b.page("currentolaa", f"?fills={page['fills']['next']}")
    other = b.page("changeol")
    b.page("changeol", f"?changes={other['changes']['next']}")
    b.page("changeol", f"?listings={other['listings']['next']}")


def own(s):
    """A medication of their own: added, changed, scheduled, stopped, removed, and what's refused."""
    s.put(dates__timeZone=NY, dates__format="mdy")
    pid = s.ask("POST", "/api/profiles", {"name": "Ben"})["id"]
    b = Book(s, pid)
    fields = {"name": "Fictionamide", "strength": "10 mg", "dose": "1 tablet in the morning", "route": "", "prescriber": "Dr. Ada Quorvane",
              "note": "", "reason": "", "start": "2026-11-02", "stop": ""}
    b.meds()
    b("POST", "medications/own", {**fields, "start": ""})
    b("POST", "medications/own", {**fields, "name": ""})
    one = f"medications/own/{b('POST', 'medications/own', fields)['id']}"
    key = b.meds()["now"][0]["key"]
    was = b("GET", f"phone/medications/{key}")["own"]["was"]
    b("GET", f"phone/medications/{key}/schedule")
    changed = {**fields, "name": "Fictionamide XR", "strength": "5 mg"}
    b("PUT", one, {**fields, "stop": "2026-10-01", "was": was})
    b("PUT", one, {**changed, "was": was})
    b("PUT", one, {**changed, "strength": "20 mg", "was": was})
    b("POST", f"phone/medications/{key}/schedule", {"times": [{"at": "20:00", "amount": 1, "unit": "tablets"}], "days": DAILY,
                                                    "from": "2026-12-11", "on": True})
    was = b("GET", f"phone/medications/{key}")["own"]["was"]
    b("PUT", one, {**changed, "stop": "2026-11-18", "was": was})
    b.meds()
    b("GET", f"phone/medications/{key}")
    b("DELETE", one)
    b("DELETE", one)
    added = b("POST", "medications/own", {**fields, "name": "Otheramide"})
    dose = b("GET", f"phone/medications/{added['page']}")["log"]["dose"]
    b.tap(dose)
    b("DELETE", f"medications/own/{added['id']}")


def reminders(s):
    """More reminders than a phone keeps, those that came and still stand, a weekly one, and a profile's that can't be worked out."""
    s.put(dates__timeZone=NY, dates__format="mdy")
    for name in ("Ada", "Ben"):
        pid = usual(s, name)
        times = ["01:30", "02:30", "06:00", "07:00", "09:00", "10:00", "11:00", "13:00", "15:00", "23:30"]   # two at the clocks' changes
        line(s, pid, "metformin", times, [TABLET] * len(times))
    weekly = s.profile("Weekly")
    s.bring(weekly, listed(med("Weeklol 5 mg", "2026-01-01", "One a week")), "csv-labs")
    line(s, weekly, "weeklol", ["08:00"], [TABLET], ["mo"])
    b = Book(s, weekly)
    b.meds()
    s.clock("2026-12-12T20:30")
    b.meds()
    s.clock("2026-12-15T08:00")
    b.meds()
    s.clock("2027-03-13T23:00")   # over the night the clocks go forward
    b.meds()
    s.clock("2027-11-06T23:00")   # and back
    b.meds()
    s.snapshot()
    s.spoil("med_reminders", "body", weekly)
    b.meds()
    b("GET", "phone/overview")
    s.spoil("med_reminders", "body", weekly, mend=True)
    b("GET", "phone/overview")


# ---------------------------------------------------------------- typed in

def typed_row(test="", value="", unit="", low="", high=""):
    return {"test": test, "value": value, "unit": unit, "low": low, "high": high}


def typing(s):
    """Results and a visit typed in: each slip, each thing asked, saved and undone."""
    DAY = "2026-12-09"
    s.put(dates__timeZone=NY, dates__format="mdy", units={"lab": "reported"})

    def hb(*values, unit="g/dL", name="Hemoglobin", low=11.7, high=15.5):
        return lab(name, unit, [[f"{d}T08:00:00", v, low, high, "", str(v)]
                                for d, v in zip(("2026-05-04", "2026-08-04"), values)])
    pid = s.profile("Ben", {"labs": [hb(11.2, 12.4), hb(71, 80, unit="ug/dL", name="Zinc", low=60, high=120),
                                     hb(1.1, 1.2, unit="", name="INR", low=.8, high=1.2),
                                     hb(5.4, 5.6, unit="%", name="Hemoglobin A1c", low=4, high=5.6),
                                     hb(1.0, 1.1, unit="mg/dL", name="Creatinine", low=.7, high=1.3),
                                     lab("Creatinine (LOINC 2161-8)", "g/L", [["2026-03-02T08:00:00", 1.4, None, None, "", "1.4"]],
                                         loinc="2161-8", key="loinc:2161-8")]})
    b = Book(s, pid)

    def typed(rows, day=DAY, time="", lab_="", answers=None, save=False, mark=None):
        body = {"kind": "labs", "day": day, "time": time, "lab": lab_, "rows": rows, "answers": answers or {}}
        if save and mark is None:
            mark = b("POST", "phone/type", body).get("mark")
        return b("POST", "phone/type", {**body, **({"save": True, "mark": mark} if save else {})})

    def visit(day=DAY, save=False, **fields):
        body = {"kind": "visit", "day": day, "time": "", "title": "", "who": "", "where": "", "dx": "", "note": "",
                "answers": {}, **fields}
        if save:
            body = {**body, "save": True, "mark": b("POST", "phone/type", body).get("mark")}
        return b("POST", "phone/type", body)

    def undone(got):
        b("POST", f"imports/{got['import']}/undo", {})
    b("GET", "phone/type")
    HB = typed_row("Hemoglobin", "11.4", "g/dL", "11.7", "15.5")
    ZINC = typed_row("Zinc", "80", "µg/dL", "60", "120")
    NEW = typed_row("Quorvelin antibody", "Negative")
    typed([typed_row()], day="")
    typed([HB], day="")
    typed([HB])
    typed([{**HB, "value": "11,4"}])
    typed([{**HB, "value": "1,250"}], save=True)
    typed([{**HB, "value": "114"}])
    typed([{**HB, "value": ""}])
    typed([typed_row()], save=True)
    typed([HB, {**ZINC, "value": "8O"}, NEW], save=True)
    typed([HB, ZINC, NEW], time="08:30", lab_="Quest")
    undone(typed([HB, ZINC, NEW], time="08:30", lab_="Quest", save=True))
    furlongs = typed_row("Zinc", "12", "furlongs")
    asked = typed([furlongs])["asks"]
    typed([furlongs], save=True)
    for option in asked[0]["options"]:
        typed([furlongs], answers={asked[0]["id"]: option["value"]})
    typed([HB], save=True)
    asked = typed([HB])["asks"]
    typed([HB], save=True)
    typed([HB], answers={asked[0]["id"]: "again"})
    typed([HB], answers={asked[0]["id"]: "again"}, save=True)
    for wanted in (typed_row("a1c", "6,5"), typed_row("Creatinine", "1.1", "g/L")):
        asked = typed([wanted])["asks"]
        typed([wanted], save=True)
        for option in asked[0]["options"] if asked else ():
            typed([wanted], answers={asked[0]["id"]: option["value"]})
    visit(title="Checkup", who="Dr. Ada Quorvane", where="Riverbend Clinic", dx="Low iron", note="Come back in May.\nBring the tablets.")
    undone(visit(title="Checkup", who="Dr. Ada Quorvane", note="Come back in May.", save=True))
    visit()
    visit(save=True)
    look = typed([typed_row("Zinc", "90", "µg/dL")], day="2026-12-10")
    s.bring(pid, {"labs": [lab("Zinc", "ug/dL", [["2026-12-10T08:00:00", 91, 60, 120, "", "91"]])]})
    typed([typed_row("Zinc", "90", "µg/dL")], day="2026-12-10", save=True, mark=look["mark"])
    typed([typed_row("Zinc", "90", "µg/dL")], day="2026-12-10", save=True)
    typed([typed_row(LONG, "2.9", "nanomol/min/mg protein", "1.5", "3.5")], lab_="Bartholomew-Featherstonehaugh Laboratories")


# ---------------------------------------------------------------- timeline, records, corrections

def timeline(s):
    s.put(dates__timeZone=NY, dates__format="mdy", units={"lab": "reported"})
    pid = s.profile("Made up", clinic(), outside())
    s.put(pid, labNicknames={"Hemoglobin": "Hb"})
    b = Book(s, pid)
    first = b("GET", "phone/timeline")
    for kind in first["counts"]["kinds"]:
        b("GET", f"phone/timeline?kind={kind['kind']}")
    for q in ("iron", "ir", "nothing+has+this"):
        b("GET", f"phone/timeline?q={q}")
    b("GET", "phone/timeline?q=iron&kind=visit")
    ids = {}
    for group in first["groups"]:
        for r in group["rows"]:
            ids.setdefault(r["title"], r["id"])
            b("GET", f"phone/records/{r['id']}")
    b("GET", "phone/records/999999")
    visit, draw, letter = ids["Office visit"], next(i for t, i in ids.items() if t.endswith("lab results")), ids["After-visit letter"]

    def edit(event, action, **more):
        return b("POST", "edits", {"event": event, "action": action, **more}).get("id")

    def undo(did):
        b("DELETE", f"edits/{did}")

    def look():
        b("GET", f"phone/records/{visit}")
        b("GET", "phone/timeline")
    one = edit(visit, "rename", title="Yearly check-up")
    look()
    edit(visit, "rename", title=" ")
    two = edit(visit, "rename", title="Check-up with Dr. Pérez")
    look()
    undo(one)
    undo(two)
    for event, t in ((visit, "2026-06-05"), (visit, "2026-06-05T07:45"), (letter, "2026-04-20")):
        did = edit(event, "date", t=t)
        look()
        undo(did)
    hidden = edit(visit, "hide")
    look()
    undo(hidden)
    edit(999999, "rename", title="X")
    match = b("GET", f"phone/records/{draw}")["possible"]
    for same in (True, False):
        body = {"ref": match[0]["ref"], "same": same}
        did = b("POST", "same", body)["id"]
        b("GET", f"phone/records/{draw}")
        b("POST", "same", body)
        b("DELETE", f"same/{did}")
        b("DELETE", f"same/{did}")


def found(s):
    """One import's part of the Timeline, what a search finds besides records, more than one page, and none."""
    s.put(dates__timeZone=NY, dates__format="mdy")
    pid = s.profile("Found")
    first = s.bring(pid, {**of(ev(1, "visit", "2026-02-12", "Office visit", "Dr. Avery Lin"), ev(2, "letter", "2026-02-14", "Letter about your sugar")),
                          "labs": [lab("Glucose", "mg/dL", [["2026-02-12T08:30:00", 99, 70, 99, "", "99"]])]})
    new = s.bring(pid, of(ev(3, "visit", "2026-12-01T09:30:00", "Phone visit", "Dr. Avery Lin"), ev(4, "imaging", "2026-12-02", "Chest X-ray")))
    said = s.bring(pid, {"problems": [{"type": "Allergy", "name": "Penicillin G", "status": "Active"},
                                      {"type": "Problem", "name": "Asthma", "status": "Active"}]})
    b = Book(s, pid)
    for query in ("", "?q=sugar", "?q=glucose", "?q=glucose&kind=visit", "?q=penicillin", "?q=asthma", "?q=pe", f"?added={new}",
                  f"?added={new}&kind=visit", f"?added={new}&q=walrus", f"?added={said}"):
        b("GET", f"phone/timeline{query}")
    b("POST", f"imports/{first}/undo", {})
    b("GET", f"phone/timeline?added={first}")
    many = s.profile("Many", of(*(ev(i, "visit", f"{2026 - i // 72}-{12 - i // 6 % 12:02d}-{28 - i % 6 * 4:02d}", f"Visit {i}", "Dr. Avery Lin")
                                  for i in range(1, 121))))
    m = Book(s, many)
    got = m("GET", "phone/timeline")
    m("GET", f"phone/timeline?after={got['next']}")
    Book(s, s.profile("New"))("GET", "phone/timeline")
    Book(s, s.profile("Long", of(ev(1, "visit", "2026-12-03T09:15:00", LONG * 3, "Riverbend Community Hospital and Clinics"))))("GET", "phone/timeline")


# ---------------------------------------------------------------- labs

def labs(s):
    s.put(dates__timeZone=NY, dates__format="mdy", units={"lab": "reported"})
    CBC, METABOLIC = "CBC W/O DIFF", "BASIC METABOLIC PANEL"
    hemoglobin = [("2024-12-03", "13.1"), ("2025-06-10", "12.4"), ("2025-12-02", "12.0"), ("2026-08-04", "11.5")]
    pid = s.profile("Ben", {"labs": [
        lab("Hemoglobin", "g/dL", points(11.7, 15.5, *hemoglobin), CBC),
        lab("Creatinine", "mg/dL", points(.7, 1.3, ("2025-12-02", "0.9")), METABOLIC),
        lab("Ferritin", "ng/mL", points(20, 200, ("2023-05-09", "64")))]})
    b = Book(s, pid)
    newest = b("GET", "phone/labs")["newest"]
    b("PUT", "latest/seen", {"import": newest})
    s.bring(pid, {"labs": [lab("Hemoglobin", "g/dL", points(11.7, 15.5, ("2026-11-12", "11.4")), CBC),
                           lab("Glucose", "mg/dL", points(70, 99, ("2026-11-12", "104")), METABOLIC)]})
    s.put(pid, milestones=[{"date": "2026-01-20", "label": "Iron tablets started"}])

    def page(book, key, query=""):
        return book("GET", f"phone/labs/{key}{query}")

    def each(book):
        got = book("GET", "phone/labs?show=all")
        return got, {r["name"]: r["key"] for g in got["groups"] for r in g["labs"]}
    newest = b("GET", "phone/labs?show=all")["newest"]
    for show in ("outside", "since"):
        b("GET", f"phone/labs?show={show}")
    keys = each(b)[1]
    for key in keys.values():
        page(b, key)
    for span in ("1y", "2y", "all"):
        page(b, keys["Hemoglobin"], f"?span={span}")
    page(b, "0000")
    b("PUT", "latest/seen", {"import": newest})
    b("GET", "phone/labs?show=since")

    numbers = [[f"{2020 + n // 12}-{n % 12 + 1:02d}-03T08:00:00", 5, 3, 10, "", "5"] for n in range(56)]
    words = [[f"{2020 + n // 12}-{n % 12 + 1:02d}-17T08:00:00", "Hemolyzed"] for n in range(54)]
    odd = Book(s, s.profile("Odd", {"labs": [
        lab("Mixed (fictional)", "mg/L", numbers, txt=words),
        lab("Virus antibody (fictional)", "", [], txt=[["2026-01-10T08:00:00", "Non-reactive"], ["2025-02-10T08:00:00", "Not detected"]]),
        lab("No range (fictional)", "mg/L", [["2026-05-01T08:00:00", 5, None, None, "", "5"], ["2026-06-01T08:00:00", 6, None, None, "", "<6"]]),
        lab("Tie (fictional)", "ng/mL", [["2026-05-01T08:00:00", 30.25, 20, 200, "", "30.25"], ["2026-05-01T08:00:00", 12, 20, 200, "", "12"]]),
        lab("Ahead (fictional)", "ug/dL", [["2027-03-01T08:00:00", 130, 60, 120, "", "130"]]),
        lab("Marked (fictional)", "mg/dL", [["2026-02-10T08:00:00", 5, None, None, "A", "5"]]),
        lab(LONG, "nanomol/min/mg protein", [["2026-11-10T08:30:00", 1234567.89, .5, 1000000, "", "1234567.89"]])]}))
    keys = each(odd)[1]
    for key in keys.values():
        page(odd, key)
    got = page(odd, keys["Mixed (fictional)"])
    page(odd, keys["Mixed (fictional)"], f"?after={got['next']}&texts_after={got['texts_next']}")
    page(odd, keys["Mixed (fictional)"], f"?after={got['next']}")
    page(odd, keys["Mixed (fictional)"], f"?texts_after={got['texts_next']}")

    name = lambda n: f"Marker {chr(97 + n // 26)}{chr(97 + n % 26)} (fictional)"   # noqa: E731
    many = Book(s, s.profile("Many", {"labs": [lab(name(n), "mg/L", points(1, 9, ("2026-05-05", "2.2"))) for n in range(204)]}))
    got = many("GET", "phone/labs?show=all")
    many("GET", f"phone/labs?show=all&after={got['next']}")
    Book(s, s.profile("New"))("GET", "phone/labs?show=all")


# ---------------------------------------------------------------- overview

def overview(s):
    s.put(dates__timeZone=NY, dates__format="mdy", units={"lab": "reported"})
    pid = s.profile("Ben", {"labs": [lab("Hemoglobin", "g/dL", points(11.7, 15.5, ("2025-12-02", "12.0"), ("2026-08-04", "11.5"))),
                                     lab("Creatinine", "mg/dL", points(.7, 1.3, ("2026-08-04", "0.9")))]})
    s.bring(pid, listed(med("Metformin 500 mg", "2024-03-04", "Take 1 tablet twice a day"), med("Lisinopril 10 mg", "2023-06-12", "Take 1 tablet daily"),
                        med("Albuterol inhaler", "2025-02-01", "2 puffs when needed")), "csv-labs")
    line(s, pid, "metformin", ["08:00", "18:00"], [TABLET, TABLET], on=False)
    line(s, pid, "lisinopril", ["08:00"], [TABLET])
    line(s, pid, "albuterol", dose={"amount": 2, "unit": "puffs"}, on=False)
    took(s, pid, "lisinopril", "2026-12-11T08:06", slot="08:00", amount=TABLET)
    b = Book(s, pid)
    newest = s.db.execute("SELECT MAX(id) FROM imports WHERE profile_id=?", (pid,)).fetchone()[0]
    b("PUT", "news/seen", {"import": newest})
    s.bring(pid, {"events": [{"id": 1, "t": "2026-12-09T10:00:00", "k": "visit", "title": "Office visit"}],
                  "labs": [lab("Glucose", "mg/dL", points(70, 99, ("2026-12-02", "104")))],
                  "upcoming": [{"t": "2026-12-18T09:30:00", "title": "Annual physical", "who": "Dr. Avery Lin"}]})

    def both():
        got = b("GET", "phone/overview")
        b.meds()
        return got
    first = both()
    morning = row(first["doses"]["today"], "Metformin")
    out = b.tap(morning)
    both()
    b.tap(morning)
    b.undo(out["logged_id"])
    b.undo(out["logged_id"])
    b.tap(morning, at="23:00")
    out = b.tap(first["doses"]["any_time"][0])
    b.undo(out["logged_id"])
    evening = row(first["doses"]["today"], "Metformin", "18:00")
    b.tap(evening)
    out = b.tap(evening, early=True)
    b.tap(morning)
    both()
    b.undo(out["logged_id"])
    b("PUT", "news/seen", {"import": first["new"]["import"]})
    b("GET", "phone/overview")
    with s.during("little-room"):
        got = both()
        b.tap(got["doses"]["today"][0])
        both()
    day = "2026-11-19"
    for name, data in (("Ada", {"labs": [lab("Ada's own marker", "mg/L", points(1, 9, (day, "12.2")))]}),
                       ("Fine", {"labs": [lab("Zinc", "ug/dL", points(60, 120, (day, "80")))]}),
                       ("No range", {"labs": [lab("Zinc", "ug/dL", points(None, None, (day, "80")))]}),
                       ("Words", {"labs": [lab("HIV 1/2 Antibody", "", [], txt=[[day + "T08:30:00", "Non-reactive"]])]}),
                       ("Visits", of(ev(1, "visit", "2026-12-09T10:00:00"))), ("New", {})):
        other = Book(s, s.profile(name, data))
        other("GET", "phone/overview")
        other.meds()


# ---------------------------------------------------------------- documents

def pdf(pages_=1, text="Page"):
    from server import pdfdoc
    doc = pdfdoc.Document(title="Made up")
    for n in range(pages_):
        doc.page().text(50, 740, f"{text} {n + 1}", size=12)
    return doc.output()


def png(w=200, h=260):
    import zlib

    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 0, 0, 0, 0)) + chunk(b"IDAT", b"made up")
            + chunk(b"IEND", b""))


def documents_of(s, pid, files, *made):
    """Records (ev) whose files' url names one of files {name: bytes}, each sealed as an import seals them."""
    from server import crypto, profiles as prof, records
    s.touch()
    folder = os.path.join(s.work_dir, "profiles", str(pid), "imported", "1")
    os.makedirs(folder, exist_ok=True)
    at = {}
    for n, (name, raw) in enumerate(files.items()):
        at[name] = os.path.join(folder, f"stored-{n}-{name}")
        crypto.write_file(at[name], raw)
    data = json.loads(json.dumps({"labs": [], **of(*made)}))

    def do(db):
        keep, _ = prof.index_documents(db, pid, data["details"], lambda url: at.get((url or "").split("#")[0]))
        prof.link_documents(db, records.store(db, pid, data, "upload", "fhir"), keep)
    s.change(do)
    return at


def file_of(i, t, title, name, k="document"):
    return ev(i, k, t, title, "", {"type": "file", "url": name})


def doc_id(s, pid, name):
    """The id of the document whose file was added as name."""
    from server import crypto
    for r in s.db.execute("SELECT id, path FROM documents WHERE profile_id=? ORDER BY rowid", (pid,)):
        if crypto.dec(r["path"]).endswith(f"-{name}"):
            return r["id"]
    raise LookupError(name)


def documents(s):
    s.put(dates__timeZone=NY, dates__format="mdy")
    pid = s.profile("Made up")
    at = documents_of(
        s, pid, {"letter.pdf": pdf(3), "scan.png": png(), "notes.txt": b"Bring your records.", "page.html": b"<p>Hello</p>", "x.docx": b"PK"},
        file_of(1, "2026-03-02T23:30:00-05:00", "Letter from Dr. Ana Pérez", "letter.pdf", "letter"),
        file_of(2, "2026-03-02T09:00:00", "Office visit", "letter.pdf#page=2", "visit"), file_of(3, "2026-04-01", "Consent form", "scan.png"),
        file_of(4, "2026-03-31", "Document", "notes.txt"), file_of(5, "2025-12-31T23:59:00", "After-visit page", "page.html", "contact"),
        file_of(8, "2024-02-29", "A form to fill in", "x.docx"))
    from server import crypto, doccat, records
    scan_id = doc_id(s, pid, "scan.png")
    s.change(lambda db: db.execute("INSERT INTO document_text(doc_id, state, source, body, pages, read, tries, at) VALUES(?, 'found', 'ocr', ?, 3, 3, 1, ?)",
                                   (scan_id, crypto.enc("The word gravel and a café, read from the scan"), 1770000000)))
    s.change(lambda db: doccat.change(db, pid, records.document_key(db, pid, doc_id(s, pid, "page.html")),
                                      lambda was: {**was, "kind": "referral", "from": "Riverbend Clinic", "note": "Ask about it", "filed": True}, s.uid))
    b = Book(s, pid)
    listing = b("GET", "phone/documents")
    for kind in b("GET", "phone/documents?kind=letter")["counts"]:
        if kind["kind"] != "letter":
            b("GET", f"phone/documents?kind={kind['kind']}")
    for query in ("?q=form", "?q=form&kind=letter", "?q=gravel", "?q=nothing"):
        b("GET", f"phone/documents{query}")
    letter, scan = (f"phone/documents/{doc_id(s, pid, t)}" for t in ("letter.pdf", "scan.png"))
    with s.during("drawing"):
        for r in listing["rows"]:
            b("GET", f"phone/documents/{r['id']}")
        b("GET", f"{scan}/pages/9")
        with s.during("reader.none"):
            b("GET", f"{letter}/pages/1")
            b("GET", f"{letter}/pages")
            b("GET", letter)
        with s.during("reader.busy"):
            b("GET", f"{letter}/pages/1")
            b("GET", f"{letter}/pages")
        with s.during("reader.late"):
            b("GET", f"{letter}/pages/1")
        b("GET", f"{letter}/pages")
        b("GET", f"{letter}/pages/1")
        b("GET", f"{letter}/pages/2?width=400")
        b("GET", letter)
        b("POST", f"{scan}/copy", {})
        b("POST", f"{scan}/copy/done", {})
    with s.during("drawing.broken"):
        b("GET", f"{letter}/pages/3")
        with s.during("reader.password"):
            b("GET", f"{letter}/pages")
    b("GET", f"{letter}/pages")
    b("GET", "phone/documents/nosuchdocument")
    b("GET", "phone/records/999999")
    record = b("GET", letter)["records"][0]["event"]
    b("GET", f"phone/records/{record}")

    many = s.profile("Many")
    documents_of(s, many, {f"{n}.txt": b"x" for n in range(104)},
                 *(file_of(n + 1, f"{2026 - n // 60}-{12 - n // 5 % 12:02d}-{28 - n % 5 * 5:02d}", f"Note {n}", f"{n}.txt") for n in range(104)))
    m = Book(s, many)
    got = m("GET", "phone/documents")
    m("GET", f"phone/documents?after={got['next']}")
    long_ = s.profile("Long")
    text = "\n".join(f"{n}. We talked about the results and what comes next. The plan stays as it is." for n in range(1, 2200))
    documents_of(s, long_, {"long.txt": text.encode()}, file_of(1, "2026-12-03", LONG, "long.txt", "letter"))
    ln = Book(s, long_)
    ln("GET", f"phone/documents/{ln('GET', 'phone/documents')['rows'][0]['id']}")
    Book(s, s.profile("New"))("GET", "phone/documents")
    damaged = f"phone/documents/{doc_id(s, pid, 'notes.txt')}"
    s.damage(at["notes.txt"])
    b("GET", damaged)
    b("POST", f"{damaged}/copy", {})


# ---------------------------------------------------------------- More: changes, what else is kept, the profile, the export

def more(s):
    s.put(dates__timeZone=NY, dates__format="mdy", units={"lab": "reported"})
    events = [ev(100 + n, "visit", f"2025-{1 + n % 12:02d}-{1 + n % 28:02d}T09:00:00", f"Visit {n}") for n in range(1, 55)]
    pid = s.profile("Ben", clinic(), of(*events, problems=[
        {"type": "Allergy", "name": "Penicillin G", "reactions": ["Hives"], "severity": "Moderate", "date": "2010-07-01", "status": "Active", "src": "Riverbend Clinic"},
        {"type": "Allergy", "name": "Sulfa", "status": "Resolved", "src": "Riverbend Clinic"},
        {"type": "Problem", "name": "Asthma", "date": "2019-05-04", "status": "Active", "src": "Riverbend Clinic"}]))
    s.change(lambda db: db.execute("INSERT INTO journal(profile_id, body, created_name, created) VALUES(?, ?, 'phone', ?)",
                                   (pid, _sealed({"id": 1, "kind": "note", "t": "2026-01-01T10:00", "title": "Kept", "note": "Fictional"}), 1770000000)))
    b = Book(s, pid)

    def every():
        for page in ("profile", "also", "changes"):
            b("GET", f"phone/{page}")

    def set_(key, value):
        return b("PUT", "phone/profile", {"key": key, "value": value})
    every()
    for key, value in (("sex", ""), ("name", "Benedict"), ("name", " "), ("name", "Ben"), ("birthDate", "1980-04-30"),
                       ("birthDate", "2999-01-01"), ("sex", "female"), ("units.lab", "si"), ("units.lab", "reported"), ("theme", "dark")):
        set_(key, value)
    r = {"lab": "Magnesium", "unit": "mg/dL", "sex": "any", "ageFrom": None, "ageTo": None, "low": 1.6, "high": 2.4}
    for ranges in ([r], [r, {**r, "low": 1}], [{**r, "low": "1.6x"}],
                   [{**r, "sex": "female", "ageFrom": 18, "ageTo": 50, "high": None}, {**r, "sex": "male", "ageFrom": 18, "low": None}], []):
        set_("ranges", ranges)
    ids = {}
    for group in b("GET", "phone/timeline")["groups"]:
        for row_ in group["rows"]:
            ids.setdefault(row_["title"], row_["id"])
    for n in range(1, 52):
        event = ids.get(f"Visit {n}")
        if event:
            b("POST", "edits", {"action": "hide", "event": event})
    for title in [t for t in ids if not t.startswith("Visit ")][:2]:
        b("POST", "edits", {"action": "rename", "event": ids[title], "title": "Renamed " + title[:20]})
    got = b("GET", "phone/changes")
    if got["next"]:
        b("GET", f"phone/changes?after={got['next']}")
    kinds = {"edit": "edits", "same": "same"}
    first = got["rows"][0]["undo"]
    for _ in range(2):
        b("DELETE", f"{kinds[first['kind']]}/{first['id']}")
    b("GET", "phone/changes")
    b("DELETE", "same/999999")

    def export():
        b("POST", "phone/export")
        b("DELETE", "phone/export")
    export()
    for fault in ("export.stopped", "export.no-room", "export.just-room", "export.failed"):
        with s.during(fault):
            b("POST", "phone/export")
    b("POST", "phone/export/done")
    for table, column in (("journal", "body"), ("edits", "value")):
        s.spoil(table, column, pid)
        b("GET", "phone/also" if table == "journal" else "phone/changes")
        if table == "journal":
            export()
        s.spoil(table, column, pid, mend=True)
    s.spoil("settings", "sealed", pid)
    b("GET", "phone/profile")
    s.spoil("settings", "sealed", pid, mend=True)
    b("DELETE", "", {"confirm_name": "Bern"})
    s.spoil("events", "body", pid)
    b("GET", "phone/timeline")
    with s.during("profile.damaged"):
        b("DELETE", "", {"confirm_name": "Ben"})
    s.spoil("events", "body", pid, mend=True)
    s.ask("POST", "/api/profiles", {"name": "Theo"})
    s.ask("POST", "/api/profiles", {"name": "ben"})
    Book(s, s.ask("POST", "/api/profiles", {"name": "New"})["id"])("DELETE", "", {"confirm_name": "New"})
    with s.during("nothing-may-be-cleared"):
        Book(s, s.ask("POST", "/api/profiles", {"name": "Copy"})["id"])("DELETE", "", {"confirm_name": "Copy"})


def _sealed(value):
    from server import crypto
    return crypto.enc(json.dumps(value))


# ---------------------------------------------------------------- adding files

STAMP = (2026, 1, 1, 0, 0, 0)
HEAD = "Date,Test,Result,Unit,Range\n"


def zipped(files):
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for name, raw in files.items():
            z.writestr(zipfile.ZipInfo(name, STAMP), raw, zipfile.ZIP_DEFLATED)
    return out.getvalue()


def tree(s, *parts):
    """{path: bytes} of a fixture's folder."""
    top = os.path.join(s.fixtures, *parts)
    out = {}
    for folder, folders, names in os.walk(top):
        folders.sort()
        for name in sorted(names):
            with open(os.path.join(folder, name), "rb") as f:
                out[os.path.relpath(os.path.join(folder, name), top)] = f.read()
    return out


def page(s, n, high=None):
    """A JPEG of a page n pixels wide, as its header has it."""
    with open(os.path.join(s.fixtures, "ocr", "scan.jpg"), "rb") as f:
        raw = f.read()
    i = 2
    while raw[i + 1] != 0xC0:
        i += 2 + int.from_bytes(raw[i + 2:i + 4], "big")
    raw = raw[:i + 7] + struct.pack(">H", n) + raw[i + 9:]
    return raw if high is None else raw[:i + 5] + struct.pack(">H", high) + raw[i + 7:]


class Adding(Book):
    def send(self, files):
        """files ({name: bytes or text}) as the app hands them over: the job's number."""
        self.s.leave("adding", [raw if isinstance(raw, bytes) else raw.encode() for raw in files.values()])
        return self("POST", "phone/add", {"names": list(files)}).get("id")

    def review(self, jid):
        return self("GET", f"jobs/{jid}/review")

    def read(self, files):
        jid = self.send(files)
        self.s.work()
        return jid, self.review(jid)

    def add(self, jid, review):
        self("POST", f"jobs/{jid}/add", {"mark": review["mark"]})
        self.s.work()
        return self.review(jid)

    def keep(self, jid, title=None, day=None, one=True):
        return self("POST", f"jobs/{jid}/keep", {"title": title, "day": day, "one": one})

    def answer(self, jid, answers):
        return self("POST", f"jobs/{jid}/review", {"answers": answers})


def says(review, answers):
    """{question: the start of what an option says} as {question: its value}."""
    options = {a["id"]: a["options"] for a in review["asks"]}

    def value(ask, said):
        return next(o["value"] for o in options[ask] if o["said"].startswith(said))
    return {ask: [value(ask, x) for x in said] if isinstance(said, list) else value(ask, said) for ask, said in answers.items()}


def new_book(s, name):
    return Adding(s, s.ask("POST", "/api/profiles", {"name": name})["id"])


def undo_import(b, one, at=True):
    b("POST", f"imports/{one['id']}/undo" + (f"?at={one['at']}" if at else ""), None if at else {})


def imports(s):
    s.put(dates__timeZone="America/Chicago", dates__format="mdy")
    b = new_book(s, "Ben")
    b("GET", "imports")
    files = {"MyChart.zip": zipped(tree(s, "importers", "epic-mychart", "willowbrook-export"))}
    jid = b.send(files)
    b.review(jid)
    b("GET", f"jobs/{jid}")
    s.work()
    r = b.review(jid)
    b("GET", "jobs?state=preview")
    b("POST", f"jobs/{jid}/add", {"mark": "0" * 32})
    b.add(jid, r)
    b("POST", f"jobs/{jid}/add", {"mark": r["mark"]})
    b("GET", "jobs?state=preview")
    listed_ = b("GET", "imports")["imports"]
    b.read(files)
    jid, r = b.read({"labs.csv": HEAD + "2026-03-09,Ferritin,41,ng/mL,20-200\n2026-03-09,Glucose,91,mg/dL,70-99\n"})
    b("POST", f"jobs/{jid}/discard")
    b.review(jid)
    b("POST", f"jobs/{jid}/discard")
    undo_import(b, listed_[0])
    undo_import(b, listed_[0])
    b("GET", "imports")
    b.read({"holiday.txt": "nothing of the sort"})
    s.leave("adding", [b""])
    b("POST", "phone/add", {"names": ["labs.csv"]})
    jid = b.send(files)
    s.ask("POST", "/api/phone/reading/stop", {"job": jid})
    b.review(jid)
    b("GET", "jobs/999999/review")


def asks(s):
    """What has to be asked: each answered, refused, taken back, and what then comes of the file."""
    s.put(dates__timeZone="America/Chicago", dates__format="mdy")
    b = new_book(s, "Unit")
    b.add(*b.read({"a.csv": HEAD + "2025-03-14,Quixotin,12,ng/mL,\n"}))
    jid, r = b.read({"b.csv": HEAD + "2025-04-14,Quixotin,3,mmol/L,\n"})
    apart = says(r, {"unit:0": "Keep them as their own chart"})
    b.answer(jid, apart)
    b.answer(jid, {"unit:0": None})
    b.answer(jid, {"unit:0": "nothing of the sort"})
    b("POST", f"jobs/{jid}/add", {"mark": b.review(jid)["mark"]})
    b.add(jid, b.answer(jid, apart))
    b.answer(jid, apart)
    b = new_book(s, "Columns")
    odd = "When,What,How much,Of\n2025-04-01,Ferritin,41,ng/mL\n2025-05-02,Ferritin,43,ng/mL\n"
    jid, r = b.read({"odd.csv": odd})
    b.answer(jid, says(r, {"column:0:date": "“When”"}))
    b.answer(jid, says(r, {"column:0:test": "“What”", "column:0:value": "“What”", "column:0:unit": "None of them"}))
    b.answer(jid, says(r, {"column:0:value": "“How much”"}))
    s.work()
    b.add(jid, b.review(jid))
    b.add(jid, b.review(jid))
    jid, r = b.read({"odd.csv": odd.replace("2025", "2026")})
    r = b.answer(jid, says(r, {"columns": "Yes"}))
    s.work()
    b.add(jid, b.review(jid))
    b = new_book(s, "Payments")
    with open(os.path.join(s.fixtures, "payments-choose", "actual-budget.csv"), "rb") as f:
        raw = f.read()
    jid, r = b.read({"actual.csv": raw})
    care = says(r, {"flag:0": "Yes"}) if any(a["id"] == "flag:0" for a in r["asks"]) else {}
    b.answer(jid, care)
    s.work()
    b.answer(jid, {"flag:0": None})
    s.work()
    b.answer(jid, care)
    b.answer(jid, care)
    s.work()
    b.add(jid, b.review(jid))
    two = new_book(s, "Both")
    jid, r = two.read({"actual.csv": raw})
    pay = next(a for a in r["asks"] if a["id"] == "pay:0")["options"]
    two.answer(jid, {a["id"]: [a["options"][0]["value"]] if a["many"] else "no" for a in r["asks"]})
    r = two.add(jid, two.review(jid))   # read with it: what was read by the amounts' signs is asked from here on
    sign = next(a for a in r["asks"] if a["id"] == "sign:0")
    two.answer(jid, {"pay:0": [pay[1]["value"]], "sign:0": next(o["value"] for o in sign["options"] if o["value"] != sign["picked"])})   # one at a time


def born(s):
    s.put(dates__timeZone="America/Chicago", dates__format="mdy")
    b = new_book(s, "Born")
    b("PUT", "phone/profile", {"key": "birthDate", "value": "2015-05-02"})
    from server import settings
    about = {"_format": settings.FORMAT, "person": {"birthDate": "1986-03-14", "sex": "male"}}
    data = {"events": [{"id": 1, "t": "2026-01-06T10:00:00", "k": "visit", "title": "Eye exam", "key": "fict:visit:1"}],
            "details": {}, "labs": [], "costs": [], "corrections": {}}
    jid, r = b.read({"Sanguity-export.zip": zipped({"README.txt": "Sanguity export:\n", "data.json": json.dumps(data),
                                                    "settings.json": json.dumps(about)})})
    for option in r["asks"][0]["options"]:
        b.answer(jid, {"born": option["value"]})


def kept(s):
    """Photos and PDFs nobody reads results out of, kept as documents, and each kind of thing added listed and undone."""
    s.put(dates__timeZone="America/Chicago", dates__format="mdy")
    b = new_book(s, "Keeps")
    letter = {"Letter from the clinic.jpg": page(s, 301)}
    jid, _ = b.read(letter)
    b("GET", "jobs?state=preview")
    b.keep(jid, "Cardiology letter", "2026-11-30")
    b.review(jid)
    b.keep(jid)
    jid, _ = b.read(letter)
    b.keep(jid)
    jid, _ = b.read({"IMG_4021.jpg": page(s, 302), "IMG_4022.jpg": page(s, 303)})
    b.keep(jid, "Discharge letter")
    jid, _ = b.read({"IMG_4023.jpg": page(s, 304), "leaflet.pdf": pdf(1, "Dear Ben")})
    b.keep(jid, one=False)
    jid, _ = b.read({"locked.pdf": _locked(pdf(1, "Dear Ben"))})
    b.keep(jid)
    jid, _ = b.read({"Damaged.jpg": page(s, 315)})
    newest = s.db.execute("SELECT MAX(id) FROM uploads").fetchone()[0]
    folder = os.path.join(s.work_dir, "profiles", str(b.pid), "uploads", str(newest))
    s.damage(folder)   # the upload's one file, by a name the app drew
    b.keep(jid, "Damaged")
    jid = b.send({"Refused.jpg": page(s, 314)})
    s.work()
    b.keep(jid, "x", "1800-01-01")
    b.read({"cut.jpg": page(s, 312)[:400]})
    b.read({"wide.jpg": page(s, 12000, 9000)})
    s.leave("scan", [page(s, 307)])
    scanned = b("POST", "phone/scan", {"title": "Referral, as scanned", "day": None, "pages": 1})
    typed = {"kind": "labs", "day": "2026-12-09", "time": "", "lab": "",
             "rows": [typed_row("Ferritin", "41", "ng/mL")], "answers": {}}
    b("POST", "phone/type", {**typed, "save": True, "mark": b("POST", "phone/type", typed)["mark"]})
    b.add(*b.read({"labs.csv": HEAD + "2026-10-02,Hemoglobin,11.4,g/dL,11.7-15.5\n"}))
    for r in b("GET", f"phone/timeline?added={scanned['import']}")["groups"][0]["rows"]:
        b("POST", "edits", {"action": "hide", "event": r["id"]})
    listed_ = b("GET", "imports")["imports"]
    undo_import(b, next(x for x in listed_ if x["file"] == "Cardiology letter"))
    b("GET", "imports")


def _locked(raw):
    import pypdf
    w, out = pypdf.PdfWriter(clone_from=io.BytesIO(raw)), io.BytesIO()
    w.encrypt("fictional", algorithm="RC4-128")   # AES would draw from the system
    w.write(out)
    return out.getvalue()


def undoing(s):
    """What the person changed since stays; and an import that can't be undone."""
    s.put(dates__timeZone="America/Chicago", dates__format="mdy")

    def export(*events):
        data = {"events": list(events), "details": {}, "labs": [], "costs": [], "corrections": {}}
        return {"Sanguity-export.zip": zipped({"README.txt": "Sanguity export:\n", "data.json": json.dumps(data)})}

    def visit(i, title, day="2026-01-05", k="visit"):
        return {"id": i, "t": day + "T10:00:00", "k": k, "title": title, "key": f"fict:visit:{i}"}
    b = new_book(s, "Stays")
    b.add(*b.read(export(visit(1, "Fictipril 5 mg", "2026-10-01", "med"), visit(2, "Office visit"))))
    listed_ = b.meds()["now"][0]
    new = b("GET", f"phone/medications/{listed_['key']}/schedule")
    b("POST", f"phone/medications/{listed_['key']}/schedule", {**new["new"], "times": [{"at": "08:00", "amount": "1", "unit": "tablet"}]})
    one = b("GET", "imports")["imports"][0]
    b.review(one["job"])
    undo_import(b, one)
    b = new_book(s, "Unread")
    for title in ("Office visit", "Office visit, amended"):
        b.add(*b.read(export(visit(1, title), visit(2, "Eye exam", "2026-01-06"))))
    s.spoil("sync_changes", "previous", b.pid)
    one = b("GET", "imports")["imports"][0]
    b.review(one["job"])
    undo_import(b, one)


def mixed(s):
    """A file read beside others that weren't, a second backup, and files beside which some added are gone."""
    s.put(dates__timeZone="America/Chicago", dates__format="mdy")
    b = new_book(s, "Mixed")
    with open(os.path.join(s.fixtures, "importers", "ccda", "maple-grove-ccd", "maple-grove-ccd.xml"), "rb") as f:
        xml = f.read()
    b.add(*b.read({"My labs.csv": HEAD + "2026-10-02,Hemoglobin,11.4,g/dL,11.7-15.5\n", "A summary.xml": xml,
                   "notes.txt": "a note"}))
    b("POST", "phone/export")
    b("POST", "phone/export/done")
    b("DELETE", "phone/export")
    from server import crypto
    s.leave("adding", [crypto.STREAM + b"made up"])   # begins as a backup does; a real one is another at each making
    b("POST", "phone/add", {"names": ["Sanguity backup.sanguity"]})


def scans(s):
    """A scan saved, each way it isn't, what's still being read, and what a scan's page says of its words."""
    s.put(dates__timeZone=NY, dates__format="mdy")
    b = new_book(s, "Rosalind Fictional")

    def scan(pages_, said=None, **about):
        if pages_:
            s.leave("scan", pages_)
        return b("POST", "phone/scan", {"title": about.get("title"), "day": about.get("day"),
                                        "pages": len(pages_) if said is None else said})
    one = scan([page(s, 300)], title="Referral letter", day="2026-03-02")
    for group in b("GET", "phone/timeline")["groups"]:
        for r in group["rows"]:
            b("GET", f"phone/records/{r['id']}")
    five = scan([page(s, 400 + n) for n in range(5)])
    scan([page(s, 300)])
    s.ask("POST", "/api/phone/scan/done", {})
    scan([], said=1)
    scan([page(s, 500), page(s, 501)], said=1)
    s.ask("POST", "/api/phone/scan/done", {})
    scan([page(s, 502)], day="2027-01-09")
    with s.during("scan.no-room"):
        scan([page(s, 502)])
    scan([b"no picture"])
    b("GET", "phone/words")
    b("GET", f"phone/documents/{one['doc']}")
    with s.during("reading"):
        b("GET", "phone/words")
    s.words({"300": "", **{str(400 + n): "Quorvelin 5 mg" for n in range(5)}})
    with s.during("reading"):
        b("GET", "phone/words")
    b("GET", f"phone/documents/{one['doc']}")
    b("GET", f"phone/documents/{five['doc']}")


def backups(s):
    """A backup made, said to be saved, and what's said then, whole and with files gone or damaged."""
    s.put(dates__timeZone=NY, dates__format="mdy")
    pid = s.profile("Ben")
    at = documents_of(s, pid, {"a.txt": b"Ben's own words", "b.txt": b"More of them"},
                      file_of(1, "2026-12-08", "A letter", "a.txt", "letter"), file_of(2, "2026-12-07", "Another", "b.txt", "letter"))
    b = Book(s, pid)

    def saved(body):
        name = s.ask("POST", "/api/phone/backup", body)["name"]
        s.ask("POST", "/api/phone/backup/done", {"name": name, "saved": True})
        s.ask("GET", "/api/phone/backup")
        b("GET", "phone/overview")
    s.ask("GET", "/api/phone/backup")
    saved(None)
    s.touch()
    os.remove(at["a.txt"])
    saved({})
    s.touch()
    with open(at["b.txt"], "wb") as f:
        f.write(b"\0")
    saved(None)


def lost(s):
    """An export on a phone that lost whose the added files are."""
    s.put(dates__timeZone=NY, dates__format="mdy")
    b = new_book(s, "Lost")
    b.add(*b.read({"a.csv": HEAD + "2026-10-02,Ferritin,41,ng/mL,20-200\n"}))
    s.change(lambda db: db.execute("DELETE FROM jobs WHERE profile_id=?", (b.pid,)))
    b("POST", "phone/export")
    b("POST", "phone/export/done")


# ---------------------------------------------------------------- doses refused, and what a schedule changed after a dose says

def refusals(s):
    s.put(dates__timeZone=NY, dates__format="mdy")
    pid = s.profile("Ben")
    s.bring(pid, listed(med("Metformin 500 mg", "2024-03-04", "Take 1 tablet twice a day"), med("Lisinopril 10 mg", "2023-06-12", "Take 1 tablet daily"),
                        med("Albuterol inhaler", "2025-02-01", "2 puffs when needed"), med("Weeklol 5 mg", "2026-01-01", "One a week"),
                        med("Pausol 5 mg", "2026-01-01", "One a day"), med("Movol 5 mg", "2026-01-01", "Take 1 tablet twice a day")), "csv-labs")
    weekly = line(s, pid, "weeklol", ["08:00"], [TABLET], ["mo"])
    paused = line(s, pid, "pausol", ["09:00"], [TABLET])
    line(s, pid, "albuterol", dose={"amount": 2, "unit": "puffs"}, on=False)
    b = Book(s, pid)
    b.meds()
    b.schedule("PATCH", "pausol", {"paused": True}, paused)
    got = b.meds()
    idle = [r for r in got["any_time"] if r["at_said"] in ("Not today", "Paused")]
    for r in idle:
        b.tap(r)
    b.schedule("PATCH", "pausol", {"paused": False}, paused)
    for r in idle:
        b.tap(r)   # as it was shown: the schedule changed since
    spare = row(got["any_time"], "Albuterol")
    b.tap({**spare, "id": spare["id"][:-4] + "0000"})
    early = row(b.meds()["today"], "Pausol")
    b.tap(early, "late", at="07:00")
    b.tap(early, "late")

    def form(line_, *times):
        return {**{k: line_[k] for k in ("days", "from", "until", "asneeded", "usual", "on", "was")},
                "times": [{"at": at, "amount": "1", "unit": "tablet"} for at in times]}

    def moved(*times):
        mine = b.lines("metformin")["lines"][0]
        b.schedule("PUT", "metformin", form(mine, *times), mine["id"])
    # a dose shown at 08:00, its schedule moved to 09:00 since: the row that was shown is none of today's
    rid = line(s, pid, "metformin", ["08:00", "11:00"], [TABLET, TABLET], on=False)   # (before any schedule is changed: a later rows step would hold the version a kept line's body has)
    mover = line(s, pid, "movol", ["08:00", "11:00"], [TABLET, TABLET])
    old = row(b.meds()["today"], "Movol", "08:00")
    b.schedule("PUT", "movol", form(b.lines("movol")["lines"][0], "09:00", "11:00"), mover)
    b.tap(old)
    b.schedule("PATCH", "movol", {"paused": True}, mover)
    b.schedule("PATCH", "movol", {"on": False}, mover)   # changed while paused: it keeps the moment it was paused
    b.tap(row(b.meds()["today"], "Metformin", "08:00"))
    moved("09:00", "11:00")   # one logged, and a time it wasn't at
    moved("09:00", "11:00", "14:00")
    b.tap(row(b.meds()["today"], "Metformin", "11:00"))
    moved("09:30", "10:30", "14:00")
    moved("07:00", "09:30", "10:30")
    b.schedule("DELETE", "metformin", rid=rid)
    b.schedule("POST", "metformin", {**b.lines("metformin")["new"], "times": [{"at": "10:00", "amount": "1.1234567", "unit": "tablet"}]})
    mine = b.lines("weeklol")["lines"][0]
    b.schedule("PUT", "weeklol", {**form(mine, "08:00"), "from": "2026-12-01", "until": "2026-12-11"}, weekly)
    b.meds()
    s.clock("2026-12-12T00:05")
    yesterday = row(b.meds()["any_time"], "Albuterol")
    log = b.page("albuterol")["log"]["dose"]
    b.tap(log)
    b.tap(yesterday)
    b.meds()
    # the phone carried to another zone: what was logged says where
    s.set_zone("America/Los_Angeles")
    s.put(dates__timeZone="America/Los_Angeles")
    b("GET", "phone/overview")
    b.meds()
    b.page("metformin")
    s.set_zone("Asia/Tokyo")
    s.put(dates__timeZone="Asia/Tokyo")
    b("GET", "phone/overview")
    b.meds()


# ---------------------------------------------------------------- an export that holds corrections, doses and the rest

def export_of(events, corrections=None, about=None, only_me=None, **more):
    files = {"README.txt": "Sanguity export:\n",
             "data.json": json.dumps({"events": events, "details": {}, "labs": [], "costs": [], "corrections": corrections or {}, **more})}
    if about:
        files["settings.json"] = json.dumps(about)
    if only_me:
        files["prep/only-me.json"] = json.dumps(only_me)
    return {"Sanguity-export.zip": zipped(files)}


def visit(i, title, day="2026-02-14", k="visit"):
    return {"id": i, "t": day + "T10:00:00", "k": k, "title": title, "key": f"fict:visit:{i}"}


HERE_ = [visit(1, "Infusion"), visit(2, "Infusion", "2026-03-14"), visit(3, "Office visit", "2026-01-05"), visit(4, "Eye exam", "2026-01-06"),
         visit(5, "Hospital stay", "2026-01-07", "stay"), visit(6, "Scan", "2026-01-08", "document"),
         visit(7, "Atorvastatin 20 mg tablet", "2025-01-08", "med"), visit(8, "Skin check", "2026-01-09"), visit(9, "Eye check", "2026-01-09"),
         visit(10, "Claimed", "2026-01-10", "claim"), visit(11, "Fictipril 5 mg", "2026-10-01", "med"),
         visit(12, "Fictiprilat 5 mg", "2026-10-02", "med"), visit(13, "Plumbum 10 mg", "2025-05-01", "med")]
BASE_MORE = {
    "familyHistory": [{"relation": "Mother", "name": "Ann", "conditions": [{"name": "Asthma"}], "key": "fict:fam:1"},
                      {"relation": "Father", "conditions": [{"name": "Gout"}], "key": "fict:fam:2"}],
    "labs": [{"name": "Quixotin", "unit": "ng/mL", "key": "fict:s:1",
              "pts": [["2025-03-14T09:00:00", 12, None, None, "", "12", ""], ["2025-04-14T09:00:00", 13, None, None, "", "13", ""]]},
             {"name": "Plumbine", "unit": "ng/mL", "key": "fict:s:2", "pts": [["2025-03-14T09:00:00", 4, None, None, "", "4", ""]]}]}


def restore(s):
    s.put(dates__timeZone=NY, dates__format="mdy")
    b = new_book(s, "Ben")
    b.add(*b.read(export_of(HERE_, **BASE_MORE)))
    for key, times in (("atorvastatin", ["08:00"]), ("fictipril", ["09:00", "21:00"]), ("fictiprilat", ["10:00"]), ("plumbum", ["07:00"])):
        line(s, b.pid, key, times, [TABLET] * len(times))
    took(s, b.pid, "fictipril", "2026-12-11T09:05", slot="09:00", amount=TABLET)
    took(s, b.pid, "fictiprilat", "2026-12-11T10:05", slot="10:00", amount=TABLET)
    took(s, b.pid, "plumbum", "2026-12-10T07:05", slot="07:00", amount=TABLET)
    from server import crossmatch, family, records
    series = next(x for x in records.assemble(s.db, b.pid, raw=True)["labs"] if x["name"] == "Quixotin")
    first, second = (crossmatch.result_key(series, i) for i in range(2))
    mother = next(family.entry_key(x) for x in records.assemble(s.db, b.pid)["familyHistory"] if x["relation"] == "Mother")
    by, was = {"at": 1770000000, "by": "rosalind"}, {"was": {"k": "visit", "t": "2020-01-01", "title": "A lie about it"}}
    v = lambda n: f"fict:visit:{n}"   # noqa: E731

    def edit(action, key, value, **more):
        return {"action": action, "key": key, "value": value, **more, **by}
    med_was = lambda title, t: {"was": {"k": "med", "t": t, "title": title}}   # noqa: E731
    fix = {"edits": [
        edit("kind_rule", "rule:1", {"from": "visit", "k": "procedure", "title": "Infusion", "source": "upload|sanguity"}, moved=[v(1), v(20)]),
        edit("rename", v(3), {"title": "Check-up", **was}), edit("hide", v(4), was), edit("date", v(8), {"t": "2026-01-11T10:00:00", **was}),
        edit("not_stay", v(5), {"title": "Overdose, brought in by police", **was}), edit("merge", v(9), was, other=v(8)),
        edit("result_day", first, {"day": "2025-03-15", "days": 1, "was": {"t": "2025-03-14T09:00:00"}}),
        edit("rename", v(7), {"title": "Atorvastat 20 mg tablet", **med_was("Atorvastatin 20 mg tablet", "2025-01-08")}),
        edit("rename", v(12), {"title": "Fictipril 5 mg", **med_was("Fictiprilat 5 mg", "2026-10-02")}),
        edit("hide", v(13), med_was("Plumbum 10 mg", "2025-05-01"))],
        "same": [{"a": first, "b": second, "same": False, "value": {}, **by}], "marks": [{"key": v(10), "value": {"hsa": "HSA"}, **by}],
        "labmaps": [{"importer": "csv", "name": "HGB x", "unit": "g/dL", "loinc": "", "target": "Hemoglobin", "checked": True, **by}],
        "refiled": [{"key": "fict:s:2", "name": "Plumbine", "unit": "ng/mL", "as": "Lead"}],
        "look": [{"kind": "not_same_visit", "of": "event", "key": v(3), "other": v(4), "value": {"batch": "0123456789abcdef", "n": 1}, **by}],
        "columns": [{"headers": ["When", "What", "How much", "Of"], "columns": {"0": "date", "1": "test", "2": "value", "3": "unit"}, **by}],
        "units": [{"test": "Quixotin", "unit": "ng/mL", "loinc": "", "choice": "apart", "to_unit": "mmol/L", **by}]}
    prep = {"kind": "question", "text": "A fictional question?", "at": 1770000000, "by": "rosalind"}

    def dose(medication, t, status="taken", **more):
        return {"med": medication, "t": t, "status": status, **more, **by}
    doses = [dose("atorvastatin", f"2026-11-{d:02}T08:00", amount=1 + d % 7, unit="tablets") for d in range(1, 15)]
    doses += [dose("atorvastatin", "2026-11-20T08:00", "skipped"), dose("fictipril", "2026-12-11T08:30"), dose("fictipril", "2026-12-11T11:30", "late"),
              dose("atorvastatin", "2026-12-11T07:00"), dose("atorvastatin", "2026-12-25T08:00"), dose("atorvastatin", "2026-12-11T11:59", slot="08:00")]
    more = {
        "journal": [{"id": 1, "kind": "note", "t": "2026-01-01T10:00", "title": "Kept", "note": "Fictional", "photos": [{"file": "journal/photos/1.jpg"}], **by},
                    {"id": 2, "kind": "note", "t": "2026-01-02T10:00", "title": "About it", "note": "Fictional", "med": "atorvastatin", **by}],
        "doses": doses,
        "reminders": [{"med": "atorvastatin", "times": ["08:00"], "days": ["mo"], "from": "2026-01-01", "paused": True, **by},
                      {"med": "fictipril", "times": ["12:00"], "days": DAILY, "from": "2026-12-01", "amounts": [{"amount": 1, "unit": "tablet"}], **by}],
        "medEntries": [{"key": "atorvastatin", "dose": "Half a tablet", **by}, {"key": "own:0123456789abcdef", "own": True, "name": "Fictin", "start": "2026-01-01", **by}],
        "supply": [{"med": "atorvastatin", "usual_days": 30, **by}],
        "costPlans": [{"start": "2026-01-01", "deductible": 500, "oop": 2000}], "costBills": [{"service": "2026-01-01", "provider": "Fict Clinic", "amount": 20}],
        "familyEntries": [{"key": mother, "hidden": True, **by}, {"key": "own:0123456789abcdef", "own": True, "relation": "Sister", "conditions": [{"name": "Asthma"}], **by}],
        "insurance": [{"name": "Fict Plan", "member": "F1", **by}], "followups": [{"id": 1, "text": "Call back", **by}],
        "requests": [{"id": 1, "to": "Fict Clinic", "what": "Notes", "sent": "2026-01-01", **by}],
        "appeals": [{"id": 1, "claim": v(10), "care": "after", **by}], "prep": [{"appt": None, "items": [{**prep, "id": 1}]}],
        "docCatalog": [{"key": v(6), "kind": "report", "note": "Read “this” first", "tags": ["Eyes"], **by}], "docTags": [{"name": "Eyes", "colour": 1}],
        "docLinks": [{"doc": v(6), "rec": {"type": "event", "key": v(3)}, "state": "linked"}, {"doc": v(6), "rec": {"type": "journal", "id": 99}, "state": "linked"}],
        "docRules": [{"match": "any", "field": "text", "words": "retina", "tags": ["Eyes"]}]}
    from server import settings
    about = {"_format": settings.FORMAT, "person": {"birthDate": "1986-03-14", "sex": "female"},
             "units": {"lab": "si"}, "labNicknames": {"Quixotin": "Qx", "Plumbine": "Pb"},
             "ranges": {"overrides": [{"lab": "Quixotin", "unit": "ng/mL", "sex": "any", "ageFrom": None, "ageTo": None, "low": 1, "high": 20}]},
             "med_dose": {"amount": 1}}
    only_me = [{"appt_ident": None, "items": [{**prep, "id": 2, "text": "One?"}]}]
    every = export_of([visit(20, "Infusion", "2026-05-01"), visit(21, "New visit", "2026-05-02"),
                       visit(22, "Fictipril 10 mg", "2026-11-01", "med")], fix, about, only_me,
                      clinicWeights=[["2026-05-01T09:00:00", 150.0, "Fict Clinic"]], **more)
    jid, r = b.read(every)
    for ask in r["asks"]:
        b.answer(jid, {ask["id"]: ask["options"][-1]["value"]})
        b.answer(jid, {ask["id"]: ask["options"][0]["value"]})
    b.add(jid, b.review(jid))

    def look():
        b.meds()
        for key in ("atorvastatin", "atorvastat", "fictipril"):
            b.page(key)
            b.lines(key)
        got = b("GET", "phone/changes")
        b("GET", "phone/also")
        b("GET", "phone/profile")
        b("GET", "phone/timeline")
        b("GET", "phone/overview")
        return got
    look()
    b.read(every)   # all of it here already
    one = b("GET", "imports")["imports"][0]
    b.review(one["job"])
    undo_import(b, one)
    look()


# ---------------------------------------------------------------- the Overview's one sentence

def headlines(s):
    s.put(dates__timeZone=NY, dates__format="mdy", units={"lab": "reported"})
    day = "2026-11-19"

    def one(name, *labs_, events=()):
        days = sorted({p[0][:10] for x in labs_ for p in (*x["pts"], *x["txt"])})   # each draw its day's lab event
        events = events or [ev(n + 1, "lab", f"{d}T08:30:00", "1 lab result", "", {"type": "labday", "ids": []}) for n, d in enumerate(days)]
        pid = s.profile(name, {"labs": list(labs_), **of(*events)})
        Book(s, pid)("GET", "phone/overview")
        return Book(s, pid)

    def num(name, said, low=1, high=9, at=day, flag=""):
        return lab(name, "mg/L", [[at + "T08:30:00", float(said), low, high, flag, said]])

    def words(name, said, flag="", at=day, expected=""):
        return lab(name, "", [], txt=[[at + "T08:30:00", said, flag, expected]])
    fine = [num(f"Marker {x}", "5") for x in "abcd"]
    one("One of five", *fine, num("Marker e", "12"))
    one("Only one", num("Marker a", "12"))
    one("Flagged", *fine, num("Marker e", "5", None, None, flag="A"))
    one("Bare", num("Marker a", "5", None, None), num("Marker b", "6", None, None))
    one("Some bare", num("Marker a", "5"), num("Marker b", "6", None, None))
    one("Words", num("Marker a", "5"), words("Virus antibody", "Positive", "A"), words("Urine colour", "Cloudy"))
    one("Unjudged", num("Marker a", "5"), words("Urine colour", "Cloudy"))
    one("Only words", words("HIV 1/2 Antibody", "Non-reactive"), words("Urine colour", "Cloudy"))
    one("Before words", lab("Marker f", "mg/L", [[day + "T08:00:00", 12, 1, 9, "H", "12"]], txt=[[day + "T09:00:00", "Hemolyzed"]]), num("Marker a", "5"))
    one("Two days", num("Marker a", "5", at="2026-11-18"), num("Marker b", "5"))
    one("Three days", num("Marker a", "5", at="2026-11-17"), num("Marker b", "5", at="2026-11-18"), num("Marker c", "5"))
    one("Twice in a day", lab("Marker a", "mg/L", points(1, 9, (day, "12"))+ points(1, 9, (day, "5"), at="T14:00:00")))
    one("Newer elsewhere", num("Marker a", "12", at="2026-05-05"), words("Urine colour", "Cloudy"))
    many = [num(f"Marker {chr(97 + n)}", str(10 + n)) for n in range(17)]
    one("Sixteen out", *many)
    one("Bare beside words", num("Marker a", "5", None, None), words("Urine colour", "Cloudy"))
    one("Older flag", num("Marker a", "5"), num("Marker b", "12", at="2026-11-18", flag="H"), num("Marker b", "5"))
    moved = one("Moved", num("Marker a", "5"), num("Marker b", "12", at="2026-08-01"),
                events=[ev(1, "lab", "2026-11-19T08:30:00", "1 lab result", "", {"type": "labday", "ids": []}),
                        ev(2, "lab", "2026-08-01T08:30:00", "1 lab result", "", {"type": "labday", "ids": []})])
    for r in moved("GET", "phone/timeline")["groups"]:
        for x in r["rows"]:
            moved("POST", "edits", {"action": "date", "event": x["id"], "t": "2026-11-19"})
    moved("GET", "phone/overview")
    soon = s.profile("Soon")
    s.bring(soon, listed(med("Laterol 5 mg", "2026-12-20", "One a day")), "csv-labs")
    Book(s, soon)("GET", "phone/overview")
    s.bring(soon, listed(med("Afterol 5 mg", "2026-12-22", "One a day")), "csv-labs")
    Book(s, soon)("GET", "phone/overview")


# ---------------------------------------------------------------- charts of many results

def charts(s):
    s.put(dates__timeZone=NY, dates__format="mdy", units={"lab": "reported"})

    def run(n, flagged):
        out = []
        for i in range(n):
            value, flag = 5 + i % 4, ""
            if flagged(i):
                value, flag = (20 + i % 11, "H") if i % 2 else (round(.1 + i % 7 / 10, 1), "L")
            out.append([f"{2000 + i // 24}-{i // 2 % 12 + 1:02d}-{i % 2 * 14 + 1:02d}T08:00:00", value, 1, 10, flag, str(value)])
        return out
    lots = [lab("Sparse flags (fictional)", "mg/L", run(230, lambda i: i % 13 == 0)),
            lab("Many flags (fictional)", "mg/L", run(330, lambda i: i % 2 == 0 or i % 5 == 0)),
            lab("Just enough (fictional)", "mg/L", run(200, lambda i: False)),
            lab("Ranges differ (fictional)", "mg/L", [[f"202{n}-06-01T08:00:00", 5, n / 10, 10 + n, "", "5"] for n in range(6)]),
            lab("Long ago (fictional)", "mg/L", [["2019-06-01T08:00:00", 5, 1, 10, "", "5"]])]
    b = Book(s, s.profile("Ben", {"labs": lots}))
    got = b("GET", "phone/labs?show=all")
    for group in got["groups"]:
        for r in group["labs"]:
            b("GET", f"phone/labs/{r['key']}?span=all")
            if not r["name"].endswith("flags (fictional)"):
                b("GET", f"phone/labs/{r['key']}?span=1y")


# ---------------------------------------------------------------- one profile's ids asked for under another

def others(s):
    """Each id of Ada's asked for as Ben's: nothing of hers is answered, and nothing of hers changes."""
    s.put(dates__timeZone=NY, dates__format="mdy", units={"lab": "reported"})
    ada = new_book(s, "Ada")
    ada.add(*ada.read({"a.csv": HEAD + "2026-10-02,Adamarker,41,ng/mL,20-200\n"}))
    s.bring(ada.pid, listed(med("Adapril 10 mg", "2023-06-12", "Take 1 tablet daily")), "csv-labs")
    documents_of(s, ada.pid, {"ada.txt": b"Ada's letter"}, file_of(1, "2026-03-02", "Ada's letter", "ada.txt", "letter"))
    own_ = ada("POST", "medications/own", {"name": "Adamide", "strength": "", "dose": "", "route": "", "prescriber": "", "note": "",
                                           "reason": "", "start": "2026-11-02", "stop": ""})["id"]
    rid = line(s, ada.pid, "adapril", ["08:00"], [TABLET])
    doc = doc_id(s, ada.pid, "ada.txt")
    today = ada.meds()
    dose_row = row(today["today"], "Adapril")
    logged = ada.tap(dose_row)["logged_id"]
    record = ada("GET", "phone/timeline")["groups"][0]["rows"][0]["id"]
    edit = ada("POST", "edits", {"action": "rename", "event": record, "title": "Ada's own name for it"}).get("id")
    chart = ada("GET", "phone/labs?show=all")["groups"][0]["labs"][0]["key"]
    job, _ = ada.read({"b.csv": HEAD + "2026-11-02,Adamarker,43,ng/mL,20-200\n"})
    added = ada("GET", "imports")["imports"][0]

    ben = new_book(s, "Ben")
    s.bring(ben.pid, listed(med("Benol 5 mg", "2023-06-12", "Take 1 tablet daily")), "csv-labs")
    line(s, ben.pid, "benol", ["08:00"], [TABLET])
    ben.tap(dose_row)
    ben("POST", "phone/doses", {"dose": dose_row["id"], "state": "taken", "seen": []})
    ben.undo(logged)
    for path in (f"phone/documents/{doc}", f"phone/documents/{doc}/pages", f"phone/documents/{doc}/pages/1"):
        ben("GET", path)
    ben("POST", f"phone/documents/{doc}/copy", {})
    ben("POST", f"phone/documents/{doc}/copy/done", {})
    ben("GET", f"phone/records/{record}")
    ben("POST", "edits", {"action": "rename", "event": record, "title": "Ben's"})
    ben("DELETE", f"edits/{edit}")
    ben.page("adapril")
    ben.lines("adapril")
    ben.schedule("PUT", "benol", {**ben.lines("benol")["lines"][0], "times": [], "days": DAILY}, rid)
    ben.schedule("PATCH", "benol", {"paused": True}, rid)
    ben.schedule("DELETE", "benol", rid=rid)
    ben("DELETE", f"medications/own/{own_}")
    ben("PUT", f"medications/own/{own_}", {"name": "Benamide", "was": ""})
    ben("GET", f"phone/labs/{chart}")
    ben("GET", f"jobs/{job}")
    ben("GET", f"jobs/{job}/review")
    ben("POST", f"jobs/{job}/add", {"mark": "0" * 32})
    ben("POST", f"jobs/{job}/discard")
    ben("POST", f"jobs/{job}/keep", {"title": "x", "day": None, "one": True})
    ben("POST", f"imports/{added['id']}/undo?at={added['at']}")
    ben("GET", f"phone/timeline?added={added['id']}")
    ben("GET", "phone/timeline?added=999999")
    ben("GET", "phone/changes")
    ada.meds()
    ada("GET", "phone/timeline")
    ada("GET", "phone/changes")


# ---------------------------------------------------------------- at the edges

# 298 letters of two bytes, a space, then more: a cut at 300 characters leaves the space at its end
EDGE = "é" * 298 + " " + "ø" * 20
DOC_TITLE = "Ünïcode " * 24 + "Ünïcod"   # 198 characters, more bytes


def limits(s):
    s.put(dates__timeZone=NY, dates__format="mdy")
    b = Book(s, usual(s))
    s.ask("GET", "/api/me")
    s.ask("GET", "/api/uploads/limits")
    s.ask("GET", "/api/phone/reminders")
    was = b.page("metformin")["taking"]["was"]
    for why in ("é" * 501, "é" * 499 + " x", "é" * 500):
        b("POST", f"phone/medications/{ref('metformin')}/taking", {"can": "stop", "day": "2026-12-11", "why": why, "was": was})
    many = s.profile("Hundred")   # exactly a page, of documents and so of the Timeline: no next
    documents_of(s, many, {f"{n}.txt": b"x" for n in range(100)},
                 *(file_of(n + 1, f"2024-{1 + n % 11:02d}-{1 + n % 27:02d}", "Café report" if n == 3 else EDGE if n == 4 else f"Note {n}", f"{n}.txt")
                   for n in range(100)))
    m = Book(s, many)
    first = m("GET", "phone/documents")
    m("GET", "phone/timeline")
    for path in ("phone/timeline", "phone/documents"):
        for q in ("cafe", "CAF%C3%89", "caf%C3%A9+report", "x" * 201, "x" * 2000, "visit+" + "%C3%A9" * 200):
            m("GET", f"{path}?q={q}")
    for path in ("phone/timeline", "phone/documents", "phone/changes", "phone/labs"):
        for after in ("nonsense", "0", "2026-01-01.999999", "-1"):
            m("GET", f"{path}?after={after}")
    # a cursor of another profile's list
    other = s.profile("Other", of(*(ev(i, "visit", f"{2026 - i // 72}-{12 - i // 6 % 12:02d}-{28 - i % 6 * 4:02d}", f"Visit {i}") for i in range(1, 121))))
    cursor = Book(s, other)("GET", "phone/timeline")["next"]
    m("GET", f"phone/timeline?after={cursor}")
    b("GET", f"phone/timeline?after={cursor}")
    b("GET", f"phone/documents?after={first.get('next') or cursor}")
    k = new_book(s, "Titles")
    for n, title in enumerate((DOC_TITLE + "éé ", DOC_TITLE + "é x", DOC_TITLE + "ééé")):
        jid, _ = k.read({f"{n}.jpg": page(s, 601 + n)})
        k.keep(jid, title)
    for n, title in enumerate((DOC_TITLE + "éé", DOC_TITLE + "ééé")):
        s.leave("scan", [page(s, 611 + n)])
        k("POST", "phone/scan", {"title": title, "day": None, "pages": 1})
    k("GET", "phone/documents")
    k("GET", "phone/timeline")


# ---------------------------------------------------------------- what's handed to the phone, and back

def handover(s):
    """A backup and an export read back, a backup handed back whole, cut short and with other bytes, and under a password."""
    s.put(dates__timeZone=NY, dates__format="mdy")
    pid = s.profile("Ben", clinic())
    at = documents_of(s, pid, {"a.txt": b"Ben's own words", "p.html": b'<p>Hi</p><img src="dot.png">'},
                      file_of(101, "2026-12-08", "A letter", "a.txt", "letter"), file_of(102, "2026-12-07", "A page", "p.html", "letter"))
    crypto_write(s, os.path.join(os.path.dirname(at["p.html"]), "dot.png"), png(4, 4))
    s.bring(pid, listed(med("Metformin 500 mg", "2024-03-04", "Take 1 tablet twice a day")), "csv-labs")
    line(s, pid, "metformin", ["08:00"], [TABLET])
    b = Book(s, pid)
    b("POST", "phone/export")
    b("POST", "phone/export/done")
    b("POST", f"phone/documents/{doc_id(s, pid, 'a.txt')}/copy", {})
    b("POST", f"phone/documents/{doc_id(s, pid, 'a.txt')}/copy/done", {})

    def hand(password=None):
        made_ = s.ask("POST", "/api/phone/backup")["name"]
        s.carry("backup")
        for typed in dict.fromkeys((password, None, "not the password at all")):
            s.look(typed)
        b("POST", "phone/add", {"names": ["Sanguity backup.sanguity"]})
        s.ask("POST", "/api/phone/backup/done", {"name": made_, "saved": True})
    s.ask("GET", "/api/phone/backup/password")
    for text in ("short", "é" * 11, "x" * 2000, None, "mot de passe é très long"):
        s.ask("POST", "/api/phone/backup/password", {"password": text})
    s.ask("GET", "/api/phone/backup/password")
    s.ask("GET", "/api/phone/backup")
    hand("mot de passe é très long")
    for name in ("Ada", "Bea", "Cleo", "Dov", "Eda"):
        s.ask("POST", "/api/profiles", {"name": name})
    s.ask("DELETE", "/api/phone/backup/password")
    s.ask("GET", "/api/phone/backup/password")
    hand()
    made_ = s.ask("POST", "/api/phone/backup")["name"]
    s.ask("POST", "/api/phone/backup/done", {"name": made_, "saved": False})
    for raw in (b"", b"SGS1" + b"\0" * 96, b"Sanguity backup, it says" * 40, b"x" * 100 + b"SGBKUP1", b"x" * 100 + b"SGBKUP2"):
        s.leave("adding", [raw])
        b("POST", "phone/add", {"names": ["Sanguity backup.sanguity"]})
        s.leave("adding", [raw])
        s.look()
    b("GET", "imports")
    # files gone, damaged, and an insurance card: the export says what it lacks
    s.change(lambda db: db.execute("INSERT INTO insurance_plans(profile_id, body, front, front_type, created_name, created) VALUES(?, ?, 'gone', 'png', 'phone', 1770000000)",
                                   (pid, _sealed({"name": "Fict Plan", "member": "F1"}))))
    b("POST", "phone/export")
    b("POST", "phone/export/done")
    s.spoil("journal", "body", pid) if s.db.execute("SELECT 1 FROM journal").fetchone() else s.spoil("events", "body", pid)
    s.damage(at["a.txt"])
    s.damage(os.path.join(os.path.dirname(at["p.html"]), "dot.png"))
    b("POST", "phone/export")
    b("POST", "phone/export/done")
    s.ask("POST", "/api/phone/backup")
    b("GET", f"phone/documents/{doc_id(s, pid, 'p.html')}")


def crypto_write(s, path, raw):
    from server import crypto
    s.touch()
    crypto.write_file(path, raw)


# ---------------------------------------------------------------- a profile removed, with what it had

def removal(s):
    s.put(dates__timeZone=NY, dates__format="mdy")
    pid = usual(s, "Ben")
    documents_of(s, pid, {"a.txt": b"Ben's own words"}, file_of(101, "2026-12-08", "A letter", "a.txt", "letter"))
    keep = usual(s, "Ada")
    documents_of(s, keep, {"b.txt": b"Ada's words"}, file_of(101, "2026-12-08", "A letter", "b.txt", "letter"))
    b = Adding(s, pid)
    b.add(*b.read({"a.csv": HEAD + "2026-10-02,Ferritin,41,ng/mL,20-200\n"}))
    jid, _ = b.read({"b.csv": HEAD + "2026-11-02,Ferritin,43,ng/mL,20-200\n"})
    kept_, _ = b.read({"Letter.jpg": page(s, 320)})
    b.keep(kept_, "A kept letter", "2026-11-30")
    b("POST", f"phone/documents/{doc_id(s, pid, 'a.txt')}/copy", {})
    b("POST", "phone/export")
    Book(s, keep)("POST", "phone/export")   # the second profile's, while the first is there too
    b.meds()
    s.ask("GET", "/api/phone/reminders")
    b("DELETE", "", {"confirm_name": "Ben"})
    s.ask("GET", "/api/phone/reminders")
    b("GET", f"jobs/{jid}/review")
    Book(s, keep).meds()
    s.ask("POST", "/api/profiles", {"name": "Ben"})


# ---------------------------------------------------------------- what's said of a dose taken once its schedule changed

def notes(s):
    s.put(dates__timeZone=NY, dates__format="mdy")
    pid = s.profile("Ben")
    s.bring(pid, listed(med("Metformin 500 mg", "2024-03-04", "Take 1 tablet twice a day")), "csv-labs")
    b = Book(s, pid)

    def put(times, on=True, days=DAILY):
        new = b.lines("metformin")["new"]
        b.schedule("POST", "metformin", {**new, "times": [{"at": at, "amount": "1", "unit": "tablet"} for at in times], "days": days,
                                         "on": on, "from": "2026-12-11"})
        return b.lines("metformin")["lines"][-1]["id"]

    def drop():
        for mine in b.lines("metformin")["lines"]:
            b.schedule("DELETE", "metformin", rid=mine["id"])

    def log(*at):
        for when in at:
            took(s, pid, "metformin", f"2026-12-11T{when}", slot=when, amount=TABLET)
    for logged, after in ((["08:00"], ["23:00"]), (["08:00"], ["22:00", "23:00"]), (["09:00", "10:00"], ["23:00"]),
                          (["09:00", "10:00"], ["08:00", "10:00", "23:00"]), (["09:00"], ["09:00", "09:00", "23:30"])):
        put(logged)
        log(*logged)
        drop()
        put(after)
        drop()
        s.change(lambda db: db.execute("DELETE FROM med_doses WHERE profile_id=?", (pid,)))
    rid = put(["08:00", "23:00"])
    b.tap(row(b.meds()["today"], "Metformin", "08:00"))
    b.schedule("PATCH", "metformin", {"paused": True}, rid)
    b.schedule("PATCH", "metformin", {"paused": False}, rid)
    mine = b.lines("metformin")["lines"][0]
    b.schedule("PUT", "metformin", {**{k: mine[k] for k in ("days", "from", "until", "asneeded", "usual", "on", "was")},
                                    "times": [{"at": "21:00", "amount": "1", "unit": "tablet"}], "from": "2026-12-01"}, rid)
    evening = row(b.meds()["today"], "Metformin", "23:00")
    s.clock("2026-12-12T00:05")
    b.tap(b.page("metformin")["log"]["dose"], "late")
    b.tap(evening, "late")   # yesterday's row: late needs the time it was
    b.tap(evening, "taken")
    for left in b.page("metformin")["log"]["yesterday"]["open"]:
        b.tap(left, "late")
        b.tap(left, "taken")
    b.schedule("PATCH", "metformin", {"on": False}, rid)


# ---------------------------------------------------------------- supply, and listings that are odd

def supplies(s):
    s.put(dates__timeZone=NY, dates__format="mdy")
    pid = s.profile("Ben")
    s.bring(pid, listed(
        med("Daysol 5 mg", "2026-01-01", "One a day"), rx("Daysol 5 mg", "2026-11-20", daysSupply="30", pharmacy="Corner Pharmacy", quantity="30 tablets", prescriber="Dr. Avery Lin"),
        rx("Daysol 5 mg", "2026-10-28", daysSupply="30"),
        med("Unitol 5 mg", "2026-01-01", "Take 1 tablet daily"), rx("Unitol 5 mg", "2026-11-30", quantity="60 tablets"),
        med("Countol 5 mg", "2026-01-01", "Take 1 tablet daily"), med("Offol 5 mg", "2026-01-01", "One a day"),
        med("Lowol 5 mg", "2026-01-01", "One a day"), rx("Lowol 5 mg", "2026-09-01", daysSupply="30"),
        med("Nofillol 5 mg", "2026-01-01", "One a day"), rx("Fillonly 5 mg", "2024-01-01", daysSupply="30"),
        med("Stopol 5 mg", "2025-01-01", status="Stopped"), med("Todayol 5 mg", "2026-01-01", "One a day", end="2026-12-11"),
        med("Twol 5 mg", "2026-01-01", "One a day"), med("Twol 10 mg", "2026-02-01", "Two a day"),
        med("Undated 5 mg", "", "One a day"), med("Shortol 5 mg", "2026-01-01T09:00:00+00:00", "One a day"), med("Skipol 5 mg", "2026-01-01", "One a day"),
        med("Lastol 5 mg", "2026-01-01", "One a day")), "csv-labs")
    from server import med_supply
    for med_, more in (("daysol", {"usual_days": 30, "remind": True, "lead": 25}), ("unitol", {"usual_qty": {"amount": 60, "unit": "tablets"}}),
                       ("countol", {"counts": [{"day": "2026-12-01", "amount": 20, "unit": "tablets"}]}),
                       ("offol", {"off": True}), ("skipol", {"off": True}),
                       ("shortol", {"counts": [{"day": "2026-11-01", "amount": 5, "unit": "tablets"}]}), ("twol", {"counts": [{"day": "2026-11-01", "amount": 5, "unit": "tablets"}]}), ("lowol", {"usual_days": 30}), ("nofillol", {"usual_days": 30})):
        s.change(lambda db: med_supply.put(db, pid, s.who(db), med_supply.clean({"med": med_, **more})))
    for key in ("unitol", "countol"):
        line(s, pid, key, ["08:00"], [TABLET])
    line(s, pid, "daysol", ["08:00", "20:00"], [TABLET, None])
    line(s, pid, "lowol", ["09:00", "09:00"], [None, None])
    line(s, pid, "offol", ["08:00"], [TABLET])
    for key in ("shortol", "skipol", "lastol"):
        line(s, pid, key, ["08:00"], [TABLET])
    s.bring(pid, listed(med("Lastol 5 mg", "2026-12-11", "One a day", "Stopped")), "csv-labs")   # stopped today: its doses still on Today
    from server import medications
    s.change(lambda db: medications.mark_stopped(db, pid, s.who(db), "offol", "2026-12-11", ""))
    b = Book(s, pid)
    got = b.meds()
    for r in (*got["now"], *got["ended"]):
        b("GET", f"phone/medications/{r['key']}")
        b("GET", f"phone/medications/{r['key']}/schedule")
    paused = line(s, pid, "countol", ["21:00"], [None], paused=True)   # changed while paused: it keeps the moment it was paused
    was = next(x for x in b.lines("countol")["lines"] if x["id"] == paused)
    b.schedule("PUT", "countol", {**was, "times": ["22:00"]}, paused)
    b("GET", "phone/overview")
    b("GET", "phone/timeline?q=daysol")
    for group in b("GET", "phone/timeline?q=daysol")["groups"]:
        for r in group["rows"]:
            b("GET", f"phone/records/{r['id']}")
    # the next day: yesterday's doses and its Log a dose, taken with a time and without
    s.clock("2026-12-12T00:05")
    was = b.page("shortol")["log"]["yesterday"]
    for dose in was["open"]:
        b.tap(dose, "late")
        b.tap(dose)
    b.tap(was)
    b.tap(b.page("skipol")["log"]["yesterday"])


# ---------------------------------------------------------------- allergies, conditions, watch data, a record's odd parts

def also(s):
    s.put(dates__timeZone=NY, dates__format="mdy", units={"lab": "reported"})

    def allergy(name, **more):
        return {"type": "Allergy", "name": name, "status": "Active", "src": "Riverbend Clinic", **more}

    def problem(name, **more):
        return {"type": "Problem", "name": name, "status": "Active", "src": "Riverbend Clinic", **more}
    pid = s.profile("Ben", {"problems": [
        allergy("Penicillin G", reactions=["Anaphylaxis"]), allergy("Sulfa"), allergy("Latex"), allergy("Peanut"), allergy("Iodine", date="2010"),
        allergy("", reactions=["Hives"]), allergy("No known drug allergies"), allergy("No known drug allergies", src="Other Clinic"),
        allergy("Aspirin", status="Resolved"), allergy("Sulfa", status="Resolved", src="Other Clinic"),
        problem("Allergy to shellfish"), problem("Allergic to penicillin"), problem("History of anaphylaxis to bee stings"),
        problem("Allergic rhinitis"), problem("Asthma", date="2019-13-40"), problem("Gout", date="2019-04"), problem("Flu", status="Resolved"),
        problem("Cold", status="Inactive", date=""), problem("Allergy to " + "x" * 220), problem("Taken back", status="Entered in error")]})
    s.bring(pid, {"labs": [lab("Ferritin", "ng/mL", [["2026-10-02T08:00:00", 400, 20, 200, "H", "400"], ["2026-11-02T08:00:00", 410, 20, 200, "H", "410"]])]}, "csv-labs")
    b = Book(s, pid)
    from server import watch_store
    s.change(lambda db: watch_store.save_import(db, pid, {"metrics": [{"id": "steps", "name": "Steps", "unit": "steps",
                                                                      "pts": [["2026-12-10", 4000], ["2026-12-09", 3000]]}]}, import_id=None))
    for page_ in ("overview", "also", "profile", "timeline"):
        b("GET", f"phone/{page_}")
    none = Book(s, s.profile("None", {"problems": [allergy("No known allergies")]}))
    for page_ in ("overview", "also"):
        none("GET", f"phone/{page_}")
    empty = Book(s, s.ask("POST", "/api/profiles", {"name": "Empty"})["id"])
    empty("GET", "phone/profile")
    empty("GET", "phone/overview")
    Book(s, s.profile("Listed", {"problems": [allergy(f"Thing {n}") for n in range(2)]}))("GET", "phone/overview")
    # a record whose file isn't there, one of a great many words, and a fill
    long_ = s.profile("Long", of(ev(1, "document", "2026-12-01", "A scan", "", {"type": "file", "url": "gone.pdf"}),
                                 ev(2, "letter", "2026-12-02", "A long letter", "", {"type": "letter", "html": "<p>" + "Words without end. " * 9700 + "</p>"}),
                                 ev(4, "document", "2026-12-04", "A scan with no file", "", {"type": "file"}),
                                 ev(3, "rx", "2026-12-03", "Daysol", "", {"type": "rx", "pharmacy": "Corner Pharmacy", "quantity": "30", "daysSupply": "30", "prescriber": "Dr. Lin"})))
    lo = Book(s, long_)
    for group in lo("GET", "phone/timeline")["groups"]:
        for r in group["rows"]:
            lo("GET", f"phone/records/{r['id']}")


# ---------------------------------------------------------------- settings an export brings, and names asked about

def settled(s):
    s.put(dates__timeZone=NY, dates__format="mdy")
    from server import settings
    ranges_ = [{"lab": "Quixotin", "unit": "ng/mL", "sex": "female", "ageFrom": 18, "ageTo": None, "low": 1, "high": 20}]
    about = {"_format": settings.FORMAT, "person": {"birthDate": "2025-03-14", "sex": "female"}, "units": {"lab": "si"},
             "labNicknames": {"Quixotin": "Qx", "Plumbine": "Pb"}, "ranges": {"overrides": ranges_}}
    every = export_of([visit(1, "Eye exam", "2026-01-06")], about=about,
                      journal=[{"id": 1, "kind": "note", "t": "2026-01-01T10:00", "title": "Kept", "note": "Fictional", "by": "r", "at": 1770000000}])
    b = new_book(s, "Bare")
    b.add(*b.read(every))
    b("GET", "phone/profile")
    c = new_book(s, "Chosen")
    c("PUT", "phone/profile", {"key": "birthDate", "value": "1950-01-01"})
    c("PUT", "phone/profile", {"key": "ranges", "value": [{**ranges_[0], "sex": "any", "ageFrom": 80}]})
    jid, r = c.read(every)
    for ask in r["asks"]:
        for option in ask["options"]:
            c.answer(jid, {ask["id"]: option["value"]})
    d = new_book(s, "Names")
    first = HEAD + "".join(f"2026-03-02,{t},{v},{u},\n" for t, v, u in (("Hemoglobin", 13, "g/dL"), ("Glucose", 90, "mg/dL"), ("TSH", 2, "mIU/L"),
                                                                        ("Quorvelin", 5, "ng/mL"), ("Zorblax", 5, "ng/mL")))
    d.add(*d.read({"a.csv": first}))
    second = {"b.csv": HEAD + "".join(f"2026-04-02,{t},{v},{u},\n" for t, v, u in (("HGB", 13, "g/dL"), ("Hgb", 130, "g/L"), ("Fasting Glucose", 90, "mg/dL"),
                                                                                 ("Thyroid Stimulating Hormone", 2, "mIU/L"), ("Quorvelin Level", 5, "pmol/L")))}
    jid, r = d.read(second)
    picks = {a["id"]: a["options"][0]["value"] for a in r["asks"] if a["options"]}
    d.answer(jid, picks)
    d.answer(jid, {k: None for k in picks})
    d.answer(jid, picks)
    s.work()
    d.add(jid, d.review(jid))
    one = d("GET", "imports")["imports"][0]
    undo_import(d, one)
    jid, r = d.read(second)
    d.add(jid, r)
    # a name one test's is part of: picked, kept apart, and asked again as it was chosen before
    g = new_book(s, "Alike")
    g.add(*g.read({"a.csv": HEAD + "2025-03-14,Quixotin Level,12,ng/mL,\n2025-03-14,Quixotin Serum,12,ng/mL,\n"}))
    for month, pick in (("04", "own"), ("05", None), ("06", 0)):
        jid, r = g.read({f"{month}.csv": HEAD + f"2025-{month}-14,Quixotin,13,ng/mL,\n"})
        for ask in r["asks"]:
            if pick is not None:
                g.answer(jid, {ask["id"]: ask["options"][pick]["value"] if pick == 0 else pick})
        g.add(jid, g.review(jid))
    h = new_book(s, "Itself")
    jid, r = h.read({"a.csv": HEAD + "2025-03-14,Hepatitis C Antibody,0.1,s/co,\n2025-04-14,HEPATITIS C ANTIBODY,0.2,s/co,\n2025-05-14,Hepatitis C Ab,0.3,s/co,\n"})
    h.add(jid, r)
    # a file among others that isn't read
    d.read({"c.csv": HEAD + "2026-05-02,TSH,3,mIU/L,\n", "picture.png": png(), "letter.pdf": pdf(1, "Dear Ben")})
    # more questions than are shown at once
    e = new_book(s, "Many asks")
    names = [f"Quix{chr(97 + n // 26)}{chr(97 + n % 26)}" for n in range(45)]
    e.add(*e.read({"a.csv": HEAD + "".join(f"2025-03-14,{t},12,ng/mL,\n" for t in names)}))
    e.read({"b.csv": HEAD + "".join(f"2025-04-14,{t},3,mmol/L,\n" for t in names)})


def typed_more(s):
    s.put(dates__timeZone=NY, dates__format="mdy", units={"lab": "reported"})

    def had(name, unit, v, **more):
        return lab(name, unit, [["2026-05-04T08:00:00", v, None, None, "", str(v)]], **more)
    pid = s.profile("Ben", {"labs": [had("Zinc", "ug/dL", 80), had("Zinc", "umol/L", 12), had("Neutrophils", "%", 60), had("Neutrophils", "10*3/uL", 4),
                                     had("Hemoglobin", "g/dL", 13), had("Magnesium", "", 2),
                                     had("Creatinine (LOINC 2160-0)", "mg/dL", 1, loinc="2160-0", key="loinc:2160-0")]})
    b = Book(s, pid)

    def typed(*rows, save=False, answers=None, day="2026-12-09"):
        body = {"kind": "labs", "day": day, "time": "", "lab": "", "rows": list(rows), "answers": answers or {}}
        got = b("POST", "phone/type", body)
        for ask in got.get("asks") or ():
            for option in ask["options"][:3]:
                got = b("POST", "phone/type", {**body, "answers": {**body["answers"], ask["id"]: option["value"]}})
        if save:
            b("POST", "phone/type", {**body, "save": True, "mark": got.get("mark")})
        return got
    for said in ("1,5", ",5", "1,250", "1.250,5", "2-1,250", "<1,5", "1,5-2", "12,345,678", "1,2,3", "abc", "1 000", "5,", "+,5", "1,250,5"):
        typed(typed_row("Zinc", said, "ug/dL"))
    typed(typed_row("Zinc", "12"))
    typed(typed_row("Neutrophils", "55"))
    typed(typed_row("Magnesium", "2", "mg/dL"))
    typed(typed_row("Hemoglobin", "13", "mmol/L"), typed_row("Hemoglobin", "12", "g/dL"))
    typed(typed_row("Zinc", "80", "ug/dL"), typed_row("zinc", "81", "ug/dL"))
    typed(typed_row("Hemoglobin", "13", "g/dL"), typed_row("Hemoglobin", "13", "g/dL"))
    typed(typed_row("Zinc", "12", "mg/L"), typed_row("Zinc", "12", "mg/L"))
    s.bring(pid, {"labs": [had("HGB", "g/dL", 12), had("Haemoglobin", "g/dL", 12)]})
    typed(typed_row("Hb", "13", "g/dL"), typed_row("Hemoglobin", "13", "g/dL"), save=True)
    typed(typed_row("Magnesium", "2", "mmol/L"), typed_row("Hemoglobin", "13", "%"))
    typed(typed_row("Neutrophils %", "5", "10*3/uL"), typed_row("Creatinine (LOINC 2160-0)", "1", "umol/L"))
    typed(typed_row("Creatinine", "1", "mg/dL"), typed_row("Creatinine (LOINC 2160-0)", "2", "mg/dL"), save=True)
    typed(typed_row("Zorblax", "1", "", "", ""), typed_row("Zorblax", "2", "mg/L"), save=True)

    def of(name, value, unit, day, **more):
        return lab(name, unit, [[f"{day}T08:00:00", float(value), None, None, "", value]], **more)
    # two tests of one name in two units: a unit that would make another lab of the one picked
    b = Book(s, s.profile("Coded", {"labs": [of("Creatinine", "1.0", "mg/dL", "2026-02-01", loinc="2160-0", key="loinc:2160-0|mg/dL"),
                                             of("Creatinine", "1.4", "g/L", "2026-03-02", loinc="2161-8", key="loinc:2161-8|g/L")]}))
    typed(typed_row("Creatinine", "1.1", "g/L"), save=True)
    # two charts of one test in one unit, one with the test's code and one without
    name = "Lipoprotein (a)"
    b = Book(s, s.profile("Charts", {"labs": [of(name, "9", "mg/dL", "2026-02-01", loinc="30522-7", key="loinc:30522-7|mg/dL"),
                                              of(name, "9", "nmol/L", "2026-02-01", loinc="30522-7", key="loinc:30522-7|nmol/L"),
                                              of(name, "9", "nmol/L", "2026-02-01", key="csv:beside")]}))
    typed(typed_row(name, "52", "nmol/L"), save=True)


# ---------------------------------------------------------------- the Overview with much to leave out

def crowded(s):
    s.put(dates__timeZone=NY, dates__format="mdy", units={"lab": "reported"})
    day = "2026-11-19"

    def num(name, said, low=1, high=9, at=day):
        return lab(name, "mg/L", [[at + "T08:30:00", float(said), low, high, "", said]])
    for name, labs_ in (("Unranged", [num("Marker a", "5", None, None), lab("Urine colour", "", [], txt=[[day + "T08:30:00", "Cloudy"]])]),
                        ("Many words", [lab(f"Antibody {n}", "", [], txt=[[day + "T08:30:00", "Positive", "A"]]) for n in range(18)]),
                        ("Old words", [num("Marker a", "12", at="2026-05-05"), lab("Urine colour", "", [], txt=[["2026-06-05T08:30:00", "Cloudy"]])])):
        Book(s, s.profile(name, {"labs": labs_}))("GET", "phone/overview")
    pid = s.profile("Many doses")
    names = [f"Longname{chr(97 + n // 26)}{chr(97 + n % 26)} extended release 5 mg" for n in range(12)]
    s.bring(pid, listed(*(med(n, "2026-01-01", "One a day") for n in names)), "csv-labs")
    from server import medications
    for n in names:
        line(s, pid, medications.med_key(n), ["08:00", "13:00", "20:00"], [TABLET] * 3)
    b = Book(s, pid)
    b("GET", "phone/overview")
    with s.during("little-room"):
        b("GET", "phone/overview")
    Book(s, s.profile("Imported", of()))("GET", "phone/overview")


# ---------------------------------------------------------------- one medication made two, by the person and by an export

def parted(s):
    s.put(dates__timeZone=NY, dates__format="mdy")

    def split(name, both=False):
        b = new_book(s, name)
        first = [visit(32, "Splitol 5 mg", "2026-10-01", "med")] + ([visit(31, "Splitol 5 mg", "2025-01-08", "med")] if both else [])
        b.add(*b.read(export_of(first)))
        line(s, b.pid, "splitol", ["08:00", "20:00"], [TABLET, TABLET])
        took(s, b.pid, "splitol", "2026-12-10T08:05", slot="08:00", amount=TABLET)
        took(s, b.pid, "splitol", "2026-12-11T08:05", slot="08:00", amount=TABLET)
        if not both:   # a second record of it, after what was set
            b.add(*b.read(export_of([visit(31, "Splitol 5 mg", "2025-01-08", "med")])))
        return b

    def look(b):
        got = b.meds()
        for r in (*got["now"], *got["ended"]):
            b("GET", f"phone/medications/{r['key']}")
            b("GET", f"phone/medications/{r['key']}/schedule")
        b("GET", "phone/changes")
        return got
    mine = split("Own")
    look(mine)
    rows = [r for g in mine("GET", "phone/timeline")["groups"] for r in g["rows"]]
    edits = []
    for r in rows:   # one record renamed, then the other
        edits.append(mine("POST", "edits", {"action": "rename", "event": r["id"], "title": "Otherol 5 mg"}).get("id"))
        look(mine)
    for did in reversed(edits):
        mine("DELETE", f"edits/{did}")
    look(mine)
    theirs = split("File")
    look(theirs)
    one_ = split("Both", True)
    for r in [r for g in one_("GET", "phone/timeline")["groups"] for r in g["rows"]]:
        did = one_("POST", "edits", {"action": "rename", "event": r["id"], "title": "Otherol 5 mg"}).get("id")
        look(one_)
        one_("DELETE", f"edits/{did}")
        look(one_)
    fix = {"edits": [{"action": "rename", "key": "fict:visit:32", "at": 1770000000, "by": "rosalind",
                      "value": {"title": "Otherol 5 mg", "was": {"k": "med", "t": "2026-10-01", "title": "Splitol 5 mg"}}}]}
    jid, r = theirs.read(export_of([visit(33, "Another visit", "2026-05-01")], fix))
    theirs.add(jid, r)
    look(theirs)
    one = theirs("GET", "imports")["imports"][0]
    theirs.review(one["job"])
    undo_import(theirs, one)
    look(theirs)


def joined(s):
    """Schedules and doses of two medications a correction made one, parted again; and a schedule a correction would have run again."""
    s.put(dates__timeZone=NY, dates__format="mdy")
    b = new_book(s, "Joined")
    b.add(*b.read(export_of([visit(32, "Alphol 5 mg", "2026-10-01", "med"), visit(31, "Betol 5 mg", "2025-01-08", "med")])))
    first = next(r for g in b("GET", "phone/timeline")["groups"] for r in g["rows"] if r["title"].startswith("Alphol"))
    edit = b("POST", "edits", {"action": "rename", "event": first["id"], "title": "Betol 5 mg"})["id"]
    line(s, b.pid, "betol", ["08:00", "20:00"], [TABLET, TABLET])
    took(s, b.pid, "betol", "2026-12-10T08:05", slot="08:00", amount=TABLET)
    took(s, b.pid, "betol", "2026-12-11T08:05", slot="08:00", amount=TABLET)
    b.meds()
    b("DELETE", f"edits/{edit}")
    for r in b.meds()["now"]:
        b("GET", f"phone/medications/{r['key']}")
        b("GET", f"phone/medications/{r['key']}/schedule")
    # set while one medication, of one record alone: a second of the name arrives, and the first is taken back
    c = new_book(s, "Later")
    c.add(*c.read(export_of([visit(32, "Gammol 5 mg", "2026-10-01", "med")])))
    one = next(r for g in c("GET", "phone/timeline")["groups"] for r in g["rows"])
    edit = c("POST", "edits", {"action": "rename", "event": one["id"], "title": "Delol 5 mg"})["id"]
    line(s, c.pid, "delol", ["08:00", "20:00"], [TABLET, TABLET])
    took(s, c.pid, "delol", "2026-12-10T08:05", slot="08:00", amount=TABLET)
    c.add(*c.read(export_of([visit(31, "Delol 5 mg", "2025-01-08", "med")])))
    c("DELETE", f"edits/{edit}")
    for r in c.meds()["now"]:
        c("GET", f"phone/medications/{r['key']}")
        c("GET", f"phone/medications/{r['key']}/schedule")


def phone_cases():
    """[(id, instant, zone, play)]."""
    from phone import stamp
    plays = [("doses", doses), ("schedules", schedules), ("taking", taking), ("meds-pages", pages), ("own", own),
             ("reminders", reminders), ("typing", typing), ("timeline", timeline), ("found", found), ("labs", labs),
             ("overview", overview), ("documents", documents), ("more", more), ("imports", imports), ("asks", asks),
             ("born", born), ("kept", kept), ("undoing", undoing), ("mixed", mixed), ("scans", scans),
             ("backups", backups), ("lost", lost), ("refusals", refusals), ("restore", restore), ("headlines", headlines),
             ("charts", charts), ("others", others), ("limits", limits), ("handover", handover), ("removal", removal),
             ("notes", notes), ("supplies", supplies), ("also", also), ("settled", settled), ("typed-more", typed_more), ("crowded", crowded), ("parted", parted), ("joined", joined)]
    return [(f"phone/{name}", stamp(BASE, NY), NY, play) for name, play in plays]


# what a case makes the server log as an ERROR, on purpose: (logger, message) pairs that fail no case
_UNREAD_FILE = ("sanguity.jobs", "import job %s (profile %s, upload %s) failed while %s")
EXPECTED = {
    "phone/imports": (_UNREAD_FILE,),   # a file that is nothing the app reads
    # a picture cut short, one too wide, and one damaged before it's kept
    "phone/kept": (_UNREAD_FILE, ("sanguity", "import job %s: its files couldn't be kept: a copy is damaged or gone")),
    "phone/more": (("sanguity", "the phone's export failed: %s"), ("sanguity", "%s %s: a profile's records can't all be read: %s"),
                   ("sanguity", "a part of More is made of what can be read: %s")),   # what's damaged on purpose
    "phone/reminders": (("sanguity.phone_reminders", "%s of profile %d couldn't be worked out: %s"),),   # a damaged line
    "phone/restore": (_UNREAD_FILE,),
    # files and a row damaged on purpose
    "phone/handover": (("sanguity.phone_reminders", "%s of profile %d couldn't be worked out: %s"),
                       ("sanguity", "%s %s: a profile's records can't all be read: %s")),
}
