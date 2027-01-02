"""records_review: what 0.4.2's own server/preview.py and crossmatch.for_preview make of made-up uploads held against
made-up profiles. A line is "review", then a JSON list of one object, then JSON; the server's modules are the
checkout's, and the profile's rows are put in a database in memory.

  the object  rows (the recorder's rows layer, only the tables that have any), fmt, data, whole and source (a pull's),
              ticks, gone (what the upload withdraws) and day (an Apple Health export's)
  the result  keys (the keys of data's events and list entries after the duplicate check), find, possible, report,
              keep, trim, held, updates, changes, adds, withdrawn, dated

Where 0.4.2's answer depends on Python's order of a set, it is asked in the upload's order."""
import base64, copy, json, random, sqlite3

from pycompat_tables._labs import line, server

CRATE = "records"
UNICODE = "15.0.0"
GZIP = True
CASES = 420
PEPPER = bytes(range(32, 64))

# the tables of a profile's rows, which a reader asks for whether or not they hold any
TABLES = (
    "activity calendar_feeds claim_appeals connect_pending connections cost_bills cost_marks cost_plans csv_maps "
    "doc_catalog doc_links doc_rules doc_tags document_text documents edits events family_entries followups "
    "import_undos imports insurance_plans jobs journal journal_photos journal_spots labmap_changes labmaps latest_seen "
    "look_marks med_doses med_entries med_reminders med_supply memberships news_seen notify_optins notify_sent "
    "notify_topics outside_contacts profiles records_requests results same_results series settings share_links "
    "sync_changes sync_removed sync_skipped unit_choices upload_files uploads users visit_prep_items visit_preps").split()

SERVERS = ["http://one.made.test/r4", "http://two.made.test/r4/", "HTTP://One.made.test/r4", "http://one.made.test/r4#9"]
DAYS = ["2026-01-04", "2026-01-05", "2026-02-10", "2026-02-11"]
STAMPS = ["2026-03-01T00:00:00Z", "2026-04-01T00:00:00+02:00", "2026-04-01T00:00:00Z", "2026-05-01", "0", ""]
TESTS = [("Glucose", "2345-7"), ("Glucose (urine)", "5792-7"), ("Glucose, Blood", None), ("Glucose, Urine", None),
         ("Potassium", "2823-3"), ("Madeium", None), ("MADEIUM", None), ("Hemoglobin", "718-7"),
         ("Vitamin D", None), ("Protein (urine)", None), ("Protein", None)]
UNITS = ["mg/dL", "mg/dL", "mmol/L", "", "g/dL", "MG/DL"]
FORMATS = ["fhir", "fhir", "fhir", "ccda", "sanguity", "apple-health"]


def modules():
    """(preview, crossmatch, jobs, records, crypto, db), asked in the order the lists are in"""
    server()
    from server import atrest, config, crossmatch, crypto, db as dbm, jobs, preview, records
    return atrest, config, crossmatch, crypto, dbm, jobs, preview, records


def plain(v):
    """v as a recording holds it: a set as a sorted list, a key that is a tuple as its parts joined by "|" """
    if isinstance(v, dict):
        return {"|".join(map(str, k)) if isinstance(k, tuple) else str(k): plain(x) for k, x in v.items()}
    if isinstance(v, (set, frozenset)):
        return sorted(map(plain, v))
    if isinstance(v, (list, tuple)):
        return list(map(plain, v))
    return v


# ---------------------------------------------------------------- a made-up profile

def some(r, x, p=0.5):
    return x if r.random() < p else None


def version(r):
    v = {}
    for key, choices, p in (("server", SERVERS, .4), ("source", ["Made Clinic", "Other Clinic"], .2),
                            ("at", STAMPS, .35), ("of", DAYS, .35)):
        if r.random() < p:
            v[key] = r.choice(choices)
    return v


def source_key(r, kind, n):
    """A source key of each shape: a plain id, one naming its server, a hash, a day's, a C-CDA's, or none"""
    return r.choice([f"fhir:{kind}/{n}", f"fhir:{kind}/{n}", f"fhir:{kind}/{n}",
                     f"fhir:http://one.made.test/r4|{kind}/{n}", f"ccda:1.2^{n}", f"x:h:{n}abc",
                     f"fhir:labday:2026-01-0{n}", f"x:{n}|a", None])


def row_key(r, n):
    return r.choice([f"fhir:Observation/{n}", f"fhir:http://one.made.test/r4|Observation/{n}",
                     f"fhir:http://two.made.test/r4|Observation/{n}", f"ccda:9^{n}", "", "x:h:1"])


def an_event(r, n):
    kind = r.choice(["med", "visit", "imm", "proc", "claim", "note"])
    e = {"t": r.choice(DAYS), "k": kind, "title": r.choice(["Madeofin", "Otherin", "Made visit", ""]),
         "sub": r.choice(["", "New", "Done"])}
    if (key := source_key(r, "Thing", r.randint(1, 5))) is not None:
        e["key"] = key
    if v := version(r):
        e["ver"] = v
    if r.random() < .1:
        e["hidden"] = 1
    if r.random() < .15:
        e["end"] = r.choice(DAYS)
    detail = {"type": kind}
    if r.random() < .6:
        detail["status"] = r.choice(["Active", "Stopped", "void", ""])
    if r.random() < .3:
        detail["insurer"] = r.choice(["Made Mutual", "made mutual ", "Other Co"])
    if r.random() < .25:
        detail["charged"] = r.choice([0, 12.5, -0.0, 40.0, 100])
        detail["lines"] = [{"charged": detail["charged"]}]
    if r.random() < .2:
        detail["comments"] = [r.choice(["a", "b"])]
    return e, detail if r.random() < .75 else None


def a_result(r):
    name, code = r.choice(TESTS)
    value = r.choice([5, 5.0, 5.5, 101, 0.3, "<5", "Negative", "Trace"])
    low = r.choice([None, None, 3, 4.5])
    return {"name": name, "code": code, "unit": r.choice(UNITS), "t": r.choice(DAYS) + r.choice(["", "T09:00:00", "T09:00:00+00:00", "T00:00:00"]),
            "value": value, "low": low, "high": None if low is None else r.choice([6, 100]),
            "flag": r.choice(["", "", "H", "L"]), "src": r.choice(["", "FHIR", "Made Lab"]), "n": r.randint(1, 8)}


def point(x):
    v = x["value"]
    n = float(v[1:]) if isinstance(v, str) and v.startswith("<") else v
    return [x["t"], n, x["low"], x["high"], x["flag"], str(v), x["src"]]


def header(r, x, how):
    """A series of a result: keyed by its code, its name, or nothing"""
    s = {"name": x["name"], "unit": x["unit"], "panel": r.choice(["Made panel", "Made panel", "Vitals"])}
    if how == "code" and x["code"]:
        s["key"], s["loinc"] = f"loinc:{x['code']}", x["code"]
    elif how != "none":
        s["key"] = f"name:{x['name'].lower()}"
    if r.random() < .1:
        s["reported"] = r.choice([t[0] for t in TESTS])
    return s


def shown(x):
    return [x["name"], str(x["value"]), x["unit"], "" if x["low"] is None else f"{x['low']}-{x['high']}", x["flag"]]


def lab_events(r, results, how):
    """The result events of some results, and the lab days over them: [(body, detail)], the days' ids as positions"""
    out, by_day = [], {}
    rest = list(results)
    while rest:
        size = r.choice([1, 1, 2, 3])
        group, rest = rest[:size], rest[size:]
        t = group[0]["t"]
        body = {"t": t, "k": "labitem", "title": group[0]["name"] if len(group) == 1 else "Made panel"}
        keyed = r.choice(["rows", "rows", "event", "day", "none"])
        detail = {"type": "result", "rows": [shown(x) for x in group]}
        if keyed in ("rows", "event"):
            body["key"] = row_key(r, group[0]["n"])
        elif keyed == "day":
            body["key"] = f"x:labitem:{t[:10]}"
        if keyed == "rows":
            detail["keys"] = [row_key(r, x["n"]) for x in group]
        if r.random() < .15:
            detail["specimen"] = r.choice(["urine", "blood", "Urine"])
        if r.random() < .15:
            detail["order"] = r.choice(["Urinalysis", "Made panel"])
        if v := version(r):
            body["ver"] = v
        if r.random() < .2:
            body["abn"] = 1
        if r.random() < .08:
            body["hidden"] = 1
        by_day.setdefault(t[:10], []).append(len(out))
        out.append((body, detail))
    days = []
    for day, ids in by_day.items():
        if r.random() < .8:
            body = {"t": day, "k": "lab", "title": f"{len(ids)} lab results", "sub": ""}
            if r.random() < .5:
                body["key"] = f"fhir:labday:{day}"
            days.append((body, ids))
    return out, days


def entries(r):
    """The profile-wide lists of one import"""
    meta = {}
    if r.random() < .5:
        meta["problems"] = []
        for i in r.sample(range(1, 6), r.randint(1, 3)):
            x = {"name": r.choice(["Made cough", "Made ache"]), "type": r.choice(["Problem", "Allergy"]),
                 "status": r.choice(["Active", "Resolved", ""]), "date": r.choice(DAYS + [""])}
            if r.random() < .8:
                x["key"] = r.choice([f"ccda:2^{i}", f"fhir:Condition/{i}", f"fhir:AllergyIntolerance/{i}"])
            if v := version(r):
                x["ver"] = v
            if r.random() < .2:
                x["substance"], x["note"] = "Made dust", r.choice(["dry", ""])
            meta["problems"].append(x)
    if r.random() < .4:
        payments = []
        for i in r.sample(range(1, 6), r.randint(1, 3)):
            x = {"date": r.choice(DAYS), "amount": r.choice([5, 12.5, 1250000.0, -3.25]), "who": "Made Pharmacy",
                 "key": f"csv:pay{i}"}
            if r.random() < .3:
                x["before"] = f"csv:old{i}"
            payments.append(x)
        meta["outOfPocket"] = {"payments": payments}
    if r.random() < .2:
        meta["upcoming"] = [{"t": r.choice(DAYS), "title": "Made visit", "key": f"fhir:Appointment/{r.randint(1, 3)}"}]
    return meta


def profile(r):
    """[(import: format, connection, meta, events, days, series)]"""
    out = []
    for i in range(r.randint(1, 3)):
        fmt = r.choice(FORMATS)
        results = [a_result(r) for _ in range(r.randint(0, 8))]
        how = r.choice(["code", "name", "name", "none"])
        series = {}
        for x in results:
            s = series.setdefault((x["name"], x["unit"]), (header(r, x, how), [], []))
            if isinstance(x["value"], str) and not x["value"].startswith("<"):
                s[2].append([x["t"], x["value"]])
            else:
                s[1].append(point(x))
        if r.random() < .08:
            series[("Empty", "")] = ({"name": "Empty", "unit": "", "key": "name:empty"}, [], [])
        items, days = lab_events(r, results, how)
        events = [an_event(r, n) for n in range(r.randint(0, 5))]
        out.append({"format": fmt, "connection": SERVERS[r.randrange(2)] if r.random() < .3 else None,
                    "at": 1_767_000_000 + i * 900_000, "meta": entries(r), "events": events, "items": items,
                    "days": days, "series": list(series.values()), "results": results, "how": how})
    return out


# ---------------------------------------------------------------- an upload made from it

def change_result(r, x):
    x = dict(x)
    for field, choices, p in (("value", [5, 5.0, 7, "<5", "Negative", "Trace"], .2), ("unit", UNITS, .1),
                              ("t", [d + "T09:00:00" for d in DAYS] + DAYS, .08), ("low", [None, 2, 3, 4.5], .2),
                              ("flag", ["", "H", "L"], .15), ("src", ["", "Other Lab"], .1),
                              ("name", [t[0] for t in TESTS], .08), ("n", list(range(1, 9)), .08)):
        if r.random() < p:
            x[field] = r.choice(choices)
    if x["low"] is None:
        x["high"] = None
    elif x["high"] is None:
        x["high"] = 100
    return x


def change_event(r, body, detail):
    body, detail = copy.deepcopy(body), copy.deepcopy(detail)
    for field, choices, p in (("title", ["Madeofin", "Otherin", "Madeofin XR", ""], .2), ("sub", ["", "New", "Stopped"], .25),
                              ("t", DAYS, .1), ("end", DAYS, .05)):
        if r.random() < p:
            body[field] = r.choice(choices)
    if r.random() < .35:
        body["ver"] = version(r)
    if r.random() < .08:
        body.pop("key", None)
    if detail:
        for field, choices, p in (("status", ["Active", "Stopped", "void", ""], .25), ("charged", [0, 12.5, 40, -0.0], .3),
                                  ("insurer", ["Made Mutual", "Other Co"], .1), ("comments", [["c"], []], .1)):
            if r.random() < p:
                detail[field] = r.choice(choices)
    if r.random() < .15:
        was = {"charged": r.choice([0, 12.5, 40.0, 100])}
        body["reread"] = was
    return body, detail


def upload(r, made):
    """data: some of what the profile has, as its source sends it again, changed here and there, and some new"""
    events, details, labs, meta = [], {}, {}, {}
    serial = iter(range(1, 500))

    def put(body, detail):
        n = next(serial)
        events.append({"id": n, **body})
        if detail is not None:
            details[str(n)] = detail
        return n

    again = r.choice([1.0, 0.8, 0.5])
    for imp in made:
        for body, detail in imp["events"]:
            if r.random() < again:
                put(*(change_event(r, body, detail) if r.random() < .5 else (body, detail)))
                if r.random() < .12:   # two under one key
                    put(*change_event(r, body, detail))
        sent = [x if r.random() < .6 else change_result(r, x) for x in imp["results"] if r.random() < again]
        sent += [a_result(r) for _ in range(r.choice([0, 0, 1, 3]))]
        if imp["results"] and r.random() < .15:
            sent.append(dict(r.choice(imp["results"])))
        how = imp["how"] if r.random() < .75 else r.choice(["code", "name", "none"])
        if r.random() < .55 and how == imp["how"]:
            # the same result events, as they were or changed
            ids = []
            for body, detail in imp["items"]:
                body, detail = copy.deepcopy(body), copy.deepcopy(detail)
                if r.random() < .25:
                    body["ver"] = version(r)
                if r.random() < .25:
                    row = r.choice(detail["rows"])
                    row[r.choice([1, 3, 4])] = r.choice(["7", "3-6", "H", ""])
                if r.random() < .1:
                    detail["rows"].append(["Madeium", "9", "mg/dL", "", ""])
                    if "keys" in detail:
                        detail["keys"].append(row_key(r, r.randint(1, 8)))
                if r.random() < .1:
                    detail.pop("keys", None)
                ids.append(put(body, detail))
            for body, of in imp["days"]:
                put(copy.deepcopy(body), {"type": "labday", "ids": [ids[i] for i in of]})
        else:
            items, days = lab_events(r, sent, how)
            ids = [put(body, detail) for body, detail in items]
            for body, of in days:
                put(body, {"type": "labday", "ids": [ids[i] for i in of]})
        for x in sent:
            s = labs.get((x["name"], x["unit"]))
            if s is None:
                s = labs[(x["name"], x["unit"])] = {**header(r, x, how), "pts": [], "txt": []}
            if isinstance(x["value"], str) and not x["value"].startswith("<"):
                s["txt"].append([x["t"], x["value"]] if r.random() < .8 else [x["t"], x["value"].lower()])
            else:
                s["pts"].append(point(x))
        for path, xs in (("problems", imp["meta"].get("problems")), ("upcoming", imp["meta"].get("upcoming")),
                         ("outOfPocket.payments", (imp["meta"].get("outOfPocket") or {}).get("payments"))):
            for x in xs or []:
                if r.random() >= again:
                    continue
                x = copy.deepcopy(x)
                for field, choices, p in (("status", ["Active", "Resolved", ""], .25), ("name", ["Made cough", "Made itch"], .1),
                                          ("note", ["", "wet"], .15), ("title", ["Made visit", "Other visit"], .15),
                                          ("date", DAYS, .1)):
                    if field in x and r.random() < p:
                        x[field] = r.choice(choices)
                if "name" in x and r.random() < .25:
                    x["ver"] = version(r)
                if "amount" in x:
                    if r.random() < .3:
                        x["before"] = x["key"]
                        x["key"] = x["key"].replace("pay", "new")
                    if r.random() < .25:
                        x["reread"] = {"amount": x["amount"]}
                        x["amount"] = r.choice([1250.0, 0, 7.5])
                meta.setdefault(path, []).append(x)
    series = [s for s in labs.values() if s["pts"] or s["txt"]]
    if r.random() < .08:
        series.append({"name": "Empty", "unit": "", "key": "name:empty", "pts": [], "txt": []})
    r.shuffle(series)
    data = {"events": events, "details": details, "labs": series, "costs": []}
    for e in events:
        if e["k"] == "claim" and r.random() < .5:
            data["costs"].append({"id": e["id"], "paid": r.choice([0, 12.5])})
    if problems := meta.get("problems"):
        data["problems"] = problems
    if upcoming := meta.get("upcoming"):
        data["upcoming"] = upcoming
    if payments := meta.get("outOfPocket.payments"):
        data["outOfPocket"] = {"payments": payments}
    if r.random() < .15 and events:
        data["details"]["999"] = {"type": "labday", "ids": [e["id"] for e in events[:2]]}
        data["events"].append({"id": 999, "t": DAYS[0], "k": "lab", "title": "2 lab results"})
    return data


def ticks(r, data, dups):
    pool = [f"e:{e['id']}" for e in data["events"]] + [f"x:{e['id']}" for e in data["events"]]
    pool += [f"s:{i}" for i in range(len(data["labs"]))]
    for i, of in (dups.get("updates") or {}).items():
        pool += [f"x:r{i}-{n}" for n in of] * 4
    for i, of in (dups.get("older") or {}).items():
        pool += [f"u:r{i}-{n}" for n in of] * 4
    for path, ns in ((dups.get("changed") or {}).get("meta") or {}).items():
        pool += [f"x:{path}#{n}" for n in ns] * 4
    pool += [f"e:{e}" for e in dups.get("events") or []]
    out = [x for x in sorted(pool) if r.random() < .3]
    if r.random() < .1:
        out += ["s:+0", "x:problems#+0", "x:r+0-0", "s: 1", "x:r0000000000-0", "s:0000000000", "zz"]
    return sorted(set(out))


def gone(r, made):
    out = []
    for imp in made:
        held = [(b.get("key"), b, b.get("title")) for b, _ in imp["events"]]
        held += [(k, b, row[0]) for b, d in imp["items"] for k, row in zip(d.get("keys") or [], d["rows"])]
        held += [(x.get("key"), x, x.get("name") or x.get("title")) for x in imp["meta"].get("problems") or []]
        for key, body, name in held:
            if key and r.random() < .35:
                # (a key with its source left out, where what is left is still one)
                bare = key.split("|")[0].split(":")[0] + ":" + key.split("|")[-1]
                g = {"key": key if r.random() < .8 else bare,
                     "what": [r.choice([name, (name or "").upper(), "Something else"])]}
                if r.random() < .5:
                    g["server"] = r.choice(SERVERS)
                if r.random() < .4:
                    g["at"] = r.choice(STAMPS)
                out.append(g)
    return out


# ---------------------------------------------------------------- cases made by hand, each of one rule

DAY = "2026-01-04"
ONE = "http://one.made.test/r4"


def an_import(items=(), events=(), series=(), meta=None):
    return {"format": "fhir", "connection": None, "at": 1_767_000_000, "meta": meta or {}, "events": list(events),
            "items": list(items), "days": [], "series": list(series)}


def a_series(name, points, key=None, txt=()):
    head = {"name": name, "unit": "mg/dL", "panel": "Made panel", "key": key or f"name:{name.lower()}"}
    return head, [list(p) for p in points], [list(t) for t in txt]


def a_point(value=5, low=None, high=None, flag="", t=DAY):
    return [t, value, low, high, flag, str(value), ""]


def a_report(key, rows, keys=None, ver=None):
    """A result event: [(test, value)], each row's own key"""
    body = {"t": DAY, "k": "labitem", "title": rows[0][0], "key": key}
    detail = {"type": "result", "rows": [[name, str(value), "mg/dL", "", ""] for name, value in rows]}
    if keys:
        detail["keys"] = list(keys)
    if ver:
        body["ver"] = ver
    return body, detail


def a_med(key, title="Madeofin", sub="New", t=DAY, ver=None, **detail):
    body = {"t": t, "k": "med", "title": title, "sub": sub}
    if key:
        body["key"] = key
    if ver:
        body["ver"] = ver
    return body, {"type": "med", **detail}


def sent(events=(), series=(), **lists):
    """An upload: [(body, detail)] numbered from 1, and its series"""
    data = {"events": [], "details": {}, "labs": [], "costs": [], **lists}
    for n, (body, detail) in enumerate(events, start=1):
        data["events"].append({"id": n, **body})
        data["details"][str(n)] = detail
    for head, points, txt in series:
        data["labs"].append({**head, "pts": points, "txt": txt})
    return data


def case(here, data, ticks=()):
    return [here], data, list(ticks)


def versions():
    """Records a source sends again: which is the newer, and whose each is"""
    at = lambda stamp: {"server": ONE, "at": stamp}
    plain = "fhir:Thing/1"
    yield "a plain id that no server names, of another date", case(
        an_import(events=[a_med(plain)]),
        sent([a_med(plain, sub="Done", t="2026-01-05", ver={"of": "2027-01-01T00:00:00Z"})]))
    yield "an export made before the record here was saved", case(
        an_import(events=[a_med(plain)]), sent([a_med(plain, sub="Done", ver={"of": "2020-01-01T00:00:00Z"})]))
    yield "a field longer than the review shows", case(
        an_import(events=[a_med(plain, ver=at("2026-01-01T00:00:00Z"))]),
        sent([a_med(plain, ver=at("2026-02-01T00:00:00Z"), status="long " * 30)]))
    yield "a key that names no day, having no name before it", case(
        an_import(events=[a_med(":labday:2026-01-04")]), sent([a_med(":labday:2026-01-04", sub="Done")]))
    yield "instants of two offsets", case(
        an_import(events=[a_med(plain, ver=at("2026-03-31T23:00:00Z"))]),
        sent([a_med(plain, sub="Done", ver=at("2026-04-01T00:00:00+02:00"))]))
    yield "a time on the day of a date with none", case(
        an_import(events=[a_med(plain, ver=at("2026-04-01T10:00:00Z"))]),
        sent([a_med(plain, sub="Done", ver=at("2026-04-01"))]))
    pay = {"date": DAY, "who": "Made Pharmacy", "key": "csv:h:1"}
    yield "an amount read again, under a key of no one record", case(
        an_import(meta={"outOfPocket": {"payments": [{**pay, "amount": 5}]}}),
        sent(outOfPocket={"payments": [{**pay, "amount": 12.5, "reread": {"amount": 5}}]}))
    yield "a payment with no day in its date", case(
        an_import(), sent(outOfPocket={"payments": [{"d": "soon", "amount": 5, "key": "csv:pay9"}]}))


def results():
    """Results sent again"""
    key, own = "fhir:DiagnosticReport/1", "fhir:Observation/1"
    at = lambda stamp, **more: {"server": ONE, "rows": {own: {"at": stamp}}, **more}

    def here(ver):
        return an_import(items=[a_report(key, [("Madeium", 5)], [own], ver)], series=[a_series("Madeium", [a_point()])])

    def again(ver, value=7):
        return sent([a_report(key, [("Madeium", value)], [own], ver)], [a_series("Madeium", [a_point(value)])])

    april, march = at("2026-04-01T00:00:00Z"), at("2026-03-01T00:00:00Z")
    yield "an older result taken after all", case(here(april), again(march), ["u:r0-0"])
    yield "a result updated, and its event kept as new", case(here(march), again(april), ["e:1"])
    yield "a result newer by one date and older by the other", case(
        here({"server": ONE, "of": "2026-03-01T00:00:00Z"}),
        again(at("2026-06-01T00:00:00Z", of="2026-01-05T00:00:00Z")))
    yield "a text result that a point here reads as", case(
        an_import(series=[a_series("Madeium", [a_point()])]),
        sent(series=[a_series("Madeium", [], txt=[[DAY, "5.0"]])]))
    yield "two of one record, saying two things", case(
        here(march), sent([a_report(key, [("Madeium", 7), ("Madeium", 8)], [own, own], april)],
                          [a_series("Madeium", [a_point(7), a_point(8)])]))
    two = an_import(items=[a_report(key, [("Madeium", 5)], [own], march)],
                    series=[a_series("Madeium", [a_point(), a_point(5, 3, 6, "H")])])
    yield "one row for two results, told apart by range and flag", case(
        two, again(april))
    yield "a series with no key, sent again", case(
        an_import(series=[({"name": "Madeium", "unit": "mg/dL"}, [a_point()], [])]),
        sent(series=[({"name": "Madeium", "unit": "mg/dL"}, [a_point()], [])]))


def specimens():
    """Blood and urine of one test"""
    urine, blood = "Glucose (urine)", "Glucose"
    report, own = "fhir:DiagnosticReport/2", "fhir:Observation/2"
    five = [a_point()]
    yield "a coded series is not another code's", case(
        an_import(series=[a_series(blood, five, "loinc:2345-7")]),
        sent(series=[a_series(blood, five, "loinc:9999-9")]))
    for what, mine, theirs in (
            ("with a query", "fhir:http://one.made.test/r4|Observation/2?a", "fhir:Observation/2?a"),
            ("with no type", "fhir:http://one.made.test/r4|/2", "fhir:/2")):
        yield f"a record's key {what}, under another server", case(
            an_import(items=[a_report("fhir:DiagnosticReport/9", [(blood, 5)], [theirs])],
                      series=[a_series(blood, five)]),
            sent([a_report(report, [(blood, 5)], [mine])], [a_series(urine, five)]))
    both = a_report(report, [(blood, 5), (blood, 5)], [own, ""])
    yield "a row found by its record, and one with none of its own", case(
        an_import(items=[both], series=[a_series(blood, five)]),
        sent([both], [a_series(urine, five * 2)]))
    one = a_report(report, [(blood, 5)], [own])
    twice = sent([one, one], [a_series(urine, five * 2)])
    twice["events"][1]["id"], twice["details"] = 1, {"1": one[1]}
    yield "two events of the upload with one id", case(an_import(items=[one], series=[a_series(blood, five)]), twice)
    yield "the urine series' own beside one that is another's", case(
        an_import(items=[one], series=[a_series(urine, five), a_series(blood, five)]),
        sent([one], [a_series(urine, five), a_series(urine, five, "name:other")]))
    yield "a urine result that is new leaves the blood one here", case(
        an_import(series=[a_series(blood, five)]), sent(series=[a_series(blood, five), a_series(urine, five)]))


def by_hand():
    for group in (versions, results, specimens):
        yield from group()


# ---------------------------------------------------------------- what 0.4.2 makes of it

class Made:
    def __init__(self):
        atrest, config, crossmatch, crypto, dbm, jobs, preview, records = modules()
        self.crossmatch, self.dbm, self.jobs, self.preview, self.records, self.crypto = crossmatch, dbm, jobs, preview, records, crypto
        crypto.keyring.hand_over([bytes(range(32, 64))])
        db = sqlite3.connect(":memory:", isolation_level=None, factory=dbm.Connection)
        db.row_factory = sqlite3.Row
        dbm.upgrade(db)
        db.execute("PRAGMA foreign_keys=OFF")
        dbm.meta_set(db, "pepper", crypto.enc(base64.b64encode(PEPPER).decode()))
        atrest.load_pepper(db)
        self.db = db

    def patched(self):
        """A set's order, asked in the upload's: a result's name before its code, and of events alike the first"""
        crossmatch, preview = self.crossmatch, self.preview
        tests, changed = crossmatch._tests, preview._changed

        def in_order(db, pid, data, dups):
            order = {str(e["id"]): n for n, e in enumerate(data.get("events") or [])}
            return changed(db, pid, data, {**dups, "events": sorted(dups["events"], key=lambda i: order.get(i, -1))})
        crossmatch._tests = lambda s: sorted(tests(s), reverse=True)
        preview._changed = in_order

        def undo():
            crossmatch._tests, preview._changed = tests, changed
        return undo

    def rows(self, made):
        """The profile's rows put in the database; the rows layer of them"""
        db, records = self.db, self.records
        for table in ("profiles", "imports", "connections", "events", "series", "results"):
            db.execute(f"DELETE FROM {table}")
        db.execute("INSERT INTO profiles (id, name, created) VALUES (1, 'Made up', 1767000000)")
        layer = {"imports": [], "connections": [], "events": [], "series": [], "results": []}
        event_id = result_id = series_id = 0
        for i, imp in enumerate(made, start=1):
            connection = None
            if imp["connection"]:
                connection = i
                db.execute("INSERT INTO connections (id, profile_id, source, issuer, fhir_base, state, created) "
                           "VALUES (?, 1, 'made', 'made', ?, 'active', 1767000000)", (i, imp["connection"]))
                # every column, as the database has them; those holding JSON are empty
                row = db.execute("SELECT * FROM connections WHERE id=?", (i,)).fetchone()
                layer["connections"].append({k: row[k] for k in row.keys()})
            db.execute("INSERT INTO imports (id, profile_id, at, origin, format, meta, connection_id) VALUES (?, 1, ?, 'upload', ?, ?, ?)",
                       (i, imp["at"], imp["format"], records._enc(imp["meta"]), connection))
            layer["imports"].append({"id": i, "profile_id": 1, "at": imp["at"], "origin": "upload",
                                     "format": imp["format"], "meta": imp["meta"], "synced": None,
                                     "connection_id": connection, "note": None, "name": None, "created_by": None})
            first = event_id + 1
            bodies = [(b, d) for b, d in imp["events"]] + [(b, d) for b, d in imp["items"]]
            bodies += [(b, {"type": "labday", "ids": [first + len(imp["events"]) + n for n in of]}) for b, of in imp["days"]]
            for body, detail in bodies:
                event_id += 1
                body = {k: v for k, v in body.items() if k != "reread"}
                hashed = records.key_hashes(db, [body.get("key")]).get(body.get("key"), "")   # ("": no key)
                db.execute("INSERT INTO events (id, profile_id, import_id, body, detail, key_hash) VALUES (?, 1, ?, ?, ?, ?)",
                           (event_id, i, records._enc(body), None if detail is None else records._enc(detail), hashed))
                layer["events"].append({"id": event_id, "profile_id": 1, "import_id": i, "body": body, "detail": detail,
                                        "cost": None, "cost_seq": None, "key_hash": hashed})
            for head, points, txt in imp["series"]:
                series_id += 1
                body = {**head, "n": len(points), "txt": txt}
                hashed = records.key_hashes(db, [body.get("key")]).get(body.get("key"), "")   # ("": no key)
                db.execute("INSERT INTO series (id, profile_id, import_id, body, key_hash) VALUES (?, 1, ?, ?, ?)",
                           (series_id, i, records._enc(body), hashed))
                layer["series"].append({"id": series_id, "profile_id": 1, "import_id": i, "body": body, "key_hash": hashed})
                for p in points:
                    result_id += 1
                    db.execute("INSERT INTO results (id, profile_id, import_id, series_id, body) VALUES (?, 1, ?, ?, ?)",
                               (result_id, i, series_id, records._enc(p)))
                    layer["results"].append({"id": result_id, "profile_id": 1, "import_id": i, "series_id": series_id, "body": p})
        return {k: v for k, v in layer.items() if v}

    def review(self, seed):
        """(what is asked, what 0.4.2 answers) of a made-up profile and upload"""
        r = random.Random(seed)
        made = profile(r)
        data = upload(r, made)
        fmt = r.choice([made[0]["format"]] * 4 + FORMATS)
        day = r.choice(DAYS) if fmt == "apple-health" and r.random() < .6 else None
        pull = r.random() < .12
        source = SERVERS[r.randrange(2)] if pull else None
        return self.answer(made, data, fmt, day, pull, source, gone(r, made), lambda dups: ticks(r, data, dups))

    def answer(self, made, data, fmt, day, pull, source, withdrawn, pick):
        """(what is asked, what 0.4.2 answers). pick: the ticks, from the duplicates found."""
        db, preview = self.db, self.preview
        layer = self.rows(made)
        dated = None
        if day:
            preview.dated(data, day)
            dated = copy.deepcopy(data)
        whole = copy.deepcopy(data) if pull else None
        asked = {"rows": layer, "fmt": fmt, "data": copy.deepcopy(data), "whole": whole, "source": source,
                 "gone": withdrawn, "day": day}
        dups = preview.find(db, 1, fmt, data, whole, source)
        said = {"keys": [[e.get("key") for e in data["events"]],
                         {path: [x.get("key") for x in xs] for path, xs in preview._meta_lists(data).items()}],
                "find": plain(dups), "possible": self.crossmatch.for_preview(db, 1, data, dups),
                "report": preview.report(data, dups, self.jobs.summarise),
                "held": plain(preview.held_by(db, 1, data, dups)), "updates": preview.updates(dups),
                "changes": preview.changes(dups), "adds": preview.adds_anything(preview.trim(data, dups)),
                "withdrawn": preview.withdrawn(db, 1, withdrawn), "dated": dated}
        asked["ticks"] = pick(dups)
        kept = preview.keep(data, dups, asked["ticks"])
        trimmed = preview.trim(data, kept)
        said.update(keep=plain(kept), trim=trimmed, kept_updates=preview.updates(kept),
                    kept_changes=preview.changes(kept), kept_adds=preview.adds_anything(trimmed),
                    kept_held=plain(preview.held_by(db, 1, data, kept)))
        return asked, said


def written(asked, said):
    # (the answer's keys sorted: 0.4.2 fills some of its dicts from sets)
    return line("review", [asked], json.loads(json.dumps(said, sort_keys=True)))


def lines():
    made = Made()
    undo = made.patched()
    try:
        out = []
        for _, (here, data, refs) in by_hand():
            asked, said = made.answer(here, data, "fhir", None, False, None, [], lambda _: refs)
            out.append(written(asked, said))
        for seed in range(CASES):
            try:
                asked, said = made.review(seed)
            except (KeyError, TypeError, AttributeError, IndexError):
                continue   # 0.4.2 stops on it: there is nothing to hold to
            out.append(written(asked, said))
        return out
    finally:
        undo()
