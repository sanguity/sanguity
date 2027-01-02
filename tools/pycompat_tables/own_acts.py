"""What people write themselves, one thing after another, on a made-up profile: journal entries with their photos and
spots, family history, follow-ups and records requests, and an export's of them loaded back. Each step is asked of the
routes themselves (routes_journal.py, routes_family.py, routes_followups.py, routes_requests.py, export.restore), and
what it was answered and left in the tables is written down. A photo's file is said by its row's number, its name being
drawn; the random words of a key are counted, so that another writer's own can be put in their place; a version is said
as "now", "old" or none."""
import base64, contextlib, hashlib, json, os, random, secrets, sqlite3, struct, sys, tempfile, time, types, zlib
from datetime import datetime, timedelta, timezone

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
CRATE = "actions"
GZIP = True
TODAY = datetime(2026, 11, 15, 12, tzinfo=timezone.utc)
DAYS = [(TODAY + timedelta(days=n)).date().isoformat() for n in (-400, -60, -31, -3, -2, -1, 0, 0, 1, 30, 366)]
ODD_DAYS = ["", "soon", "2026-02-30", "2026-11-1", "2201-01-01", "2200-12-31", "1899-12-31", "1900-01-01", " 2026-11-10 ", "2026-11-10\n",
            "2026-11-1\uff10", "\uff12026-11-10", "202\uff16-11-10", "1\uff1999-11-10", "2026-1\uff11-10", "2026-11-3\uff10", "2026-11-2\u0663",
            "2026-11-0\uff11", "0000-01-01", "9999-12-31", "2027-11-16", "2027-11-17", "\u202e2026-11-10"]
TIMES = ["T09:00", "T23:59", "T24:00", "T2\uff13:00", "T1\uff13:5\uff10", "T09:60", "T9:00", "t09:00", "T09:00:00"]
WORDS = ["", "Made-up words", "  spaced   out ", "Left\u202e arm", "line\nbreak ", "\u00e9\u00e9", "\u00a0wide\u2003space\u00a0", "\u202e", " "]
SPOTS = ["Left arm", "LEFT  arm", "Right arm", "Stra\u00dfe", "STRASSE", "Knee\u202e", " ", None, None, "x" * 80, "x" * 81]
PLACES = ["neck", "head", "r-hand", "l-heel", "back-head", "groin", "l-calf", "chest", "lower-back", "r-foot", "l-foot", "upper-back", "l-knee"]
MEDS = ["Examplol 10 mg", "Fictivam", "Hidden\u202eol", "Hiddenol", "Homemade", "Nothing listed", "Exam\u202eplol 10 mg", " Fictivam ", "examplol 10 mg"]
AUNT = "c:" + hashlib.sha256(json.dumps({"relation": "Aunt", "conditions": []}, sort_keys=True).encode()).hexdigest()[:16]   # the key of one that has none
ZONES = ["America/Los_Angeles", "Asia/Tokyo", "Pacific/Kiritimati", "Made/Up", ""]
TABLES = ("journal", "journal_photos", "journal_spots", "family_entries", "followups", "records_requests")
PEOPLE = {1: "recorder", 2: "editor", 3: "another", 4: "gone", 5: "left"}   # owner, editor, editor, disabled, no member


def server():
    if ROOT not in sys.path:
        sys.path.insert(0, ROOT)
    from server import main   # noqa: F401 - first: the routes are read by it
    from server import (atrest, clock, config, crypto, db as dbm, doccat, export, journal, journal_photos, records, routes_family,
                        routes_followups, routes_journal, routes_requests, stale)
    return types.SimpleNamespace(**{k: v for k, v in locals().items()})


# ---------------------------------------------------------------- pictures

def png(n=1, *more):
    chunk = lambda typ, body: struct.pack(">I", len(body)) + typ + body + struct.pack(">I", zlib.crc32(typ + body))   # noqa: E731
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", n, 1, 8, 2, 0, 0, 0)) + b"".join(chunk(*x) for x in more) \
        + chunk(b"IDAT", b"made up") + chunk(b"IEND", b"")


def jpeg(way=6):
    exif = b"Exif\0\0II*\0\x08\0\0\0\x02\0\x12\x01\x03\0\x01\0\0\0" + bytes([way, 0, 0, 0]) + b"\x25\x88\x04\0\x01\0\0\0\0\0\0\0" + b"\0" * 4
    block = lambda m, body: b"\xff" + bytes([m]) + struct.pack(">H", len(body) + 2) + body   # noqa: E731
    return b"\xff\xd8" + block(0xE1, exif) + block(0xDB, b"\0" * 65) + block(0xDA, b"\x01\x01\0\0?\0") + b"made up\xff\xd9"


WEBP = b"RIFF\x12\0\0\0WEBPVP8L\x05\0\0\0/\0\0\0\0\0"
PICTURES = [png(), png(2, (b"tEXt", b"GPS made up")), png(3, (b"tIME", b"\x07\xe7\x01\x01\0\0\0")), jpeg(), jpeg(1), WEBP]
NO_PICTURES = [b"", b"plain text", b"GIF89a made up", b"\0\0\0\x18ftypheic\0\0\0\0", b"\xff\xd8\xff", png()[:40]]


# ---------------------------------------------------------------- what is there, and what is done

def day(r, odd=0.12):
    return r.choice(ODD_DAYS) if r.random() < odd else r.choice(DAYS)


def text_of(r, most):
    return "\u00e9" * (most + r.choice((0, 1))) if r.random() < .06 else r.choice(WORDS)


def some(r, x, chance):
    """x's keys, each there only by chance"""
    return {k: v for k, v in x.items() if r.random() < chance}


def rows_of(r):
    """The records: medications, one hidden and one of their own, and a family history"""
    made = {"created_by": 2, "created_name": "editor", "created": 1794700000, "changed_by": None, "changed_name": None, "changed": None}
    event = lambda n, title, kind="med": {"id": n, "profile_id": 1, "import_id": 1, "detail": None, "cost": None, "cost_seq": None, "key_hash": "",   # noqa: E731
                                          "body": {"t": "2026-09-01T09:00:00", "k": kind, "title": title}}
    return {
        "imports": [{"id": 1, "profile_id": 1, "at": r.choice((1794700001, 1794729600, 1794787199)), "origin": "upload", "format": "fhir", "synced": None,
                     "connection_id": None, "note": None, "name": None, "created_by": None,
                     "meta": {"familyHistory": [{"key": "made:father", "relation": "Father", "conditions": [{"name": "Made up"}]},
                                                {"relation": "Aunt", "conditions": []}]}}],
        "events": [event(1, "Examplol 10 mg"), event(2, "Fictivam", "rx"), event(3, "Hiddenol"), event(4, "Made-up visit", "visit")],
        "med_entries": [{"id": i, "profile_id": 1, "body": b, **made} for i, b in enumerate((
            {"key": "hiddenol", "hidden": True}, {"key": "own:00000000000000aa", "own": True, "name": "Homemade", "start": "2026-10-01"}), 1)],
        "settings": [{"id": i, "key": "dates.timeZone", "profile_id": None, "user_id": u, "value": z, "sealed": None, "changed": 1794700000, "changed_by": None}
                     for i, (u, z) in enumerate(((u, r.choice(ZONES)) for u in (None, 2) if r.random() < .5), 1)],
    }


def entry(r):
    kind = r.choice(("note", "symptom", "symptom", "side_effect", "mood", "mood"))
    t = day(r) + (r.choice(TIMES) if r.random() < .2 else "")
    out = {"kind": kind, "t": t, **some(r, {"note": text_of(r, 5000)}, .8)}
    if kind == "mood":
        return {**out, **some(r, {"mood": r.choice((0, 4, 10, 11, -1)), "energy": r.choice((0, 7, 10, 11))}, .8), **some(r, {"title": "x", "severity": 1, "med": "x", "group": "x"}, .03)}
    out["title"] = text_of(r, 200) if r.random() < .4 else "Made-up ache"
    if kind == "note":
        return {**out, **some(r, {"severity": 1, "med": "x", "where": ["head"], "mood": 1}, .03)}
    where = r.sample(PLACES, r.choice((0, 1, 2, 12, 13))) + r.choice(([], [], [], ["head"], ["moon"]))
    return {**out, **some(r, {"severity": r.choice((0, 3, 10, 11, -1)), "med": r.choice(MEDS), "where": where, "group": text_of(r, 80)}, .5), **some(r, {"energy": 1}, .02)}


def with_photos(r, x):
    photos = range(1, 8) if r.random() < .2 else range(1, r.choice((4, 5)))
    n = r.choice((0, 0, 1, 1, 2, 2, 3, 6, 7))
    n = min(n, len(photos)) if r.random() < .9 else 7
    photos = range(1, 8) if n > len(photos) else photos
    ids = [r.choice(photos) for _ in range(n)] if r.random() < .05 else r.sample(photos, n)
    return {**x, "photos": [{"id": i, **some(r, {"alt": text_of(r, 300), "spot": r.choice(SPOTS)}, .7)} for i in ids]} if n else x


def relative(r):
    conditions = [some(r, {"name": r.choice(("Made-up condition", "Another", "", "n" * r.choice((200, 201)))), "onset": r.choice(("52", "", "o" * 40, "o" * 41))}, .8)
                  for _ in range(r.choice((0, 0, 1, 2, 3, 30, 31)))]
    return {**some(r, {"name": text_of(r, 100), "note": text_of(r, 2000), "status": r.choice(("living", "deceased", "deceased", "", "unsure"))}, .6),
            "relation": r.choice(("Mother", "Mother", "Aunt  Made", text_of(r, 100))), "conditions": conditions, **some(r, {"deathAge": r.choice(("78", " ", "a" * 41))}, .25)}


def followup(r):
    about = {"about": r.choice((None, {}, {"id": 1, "title": "Made  up", "t": "2026-10-31T09:00:00"}, {"title": "t" * 201}, {"title": "x", "t": day(r, .4)},
                                {"id": True, "title": None}, {"title": 5}, {"title": "x", "t": "9999-06-01"}))}
    due = r.choice(({"due": day(r)}, {"due": day(r)}, {"in_n": r.choice((0, 1, 2, 3, 600, 601)), "in_unit": r.choice(("days", "weeks", "months")), **some(r, {"from": day(r)}, .5)},
                    {"due": "2026-12-15", "said": r.choice(("in 1 month", "in 12 weeks", "in 1234 days", "in \u0663 days", "in 2 months ", "in a day")),
                     "from": r.choice(("2026-11-15", "9999-12-31", "x", "2026-02-30", ""))}, {}))
    return {"text": text_of(r, 300) if r.random() < .3 else "  Ask about   it ", **due, **some(r, about, .5),
            **some(r, {"show": r.choice((True, False)), "show_others": r.choice((True, False)), "done": r.choice((True, False))}, .35)}


def asking(r):
    return {"to": text_of(r, 200) if r.random() < .2 else " Made   Clinic", **some(r, {
        "how": r.choice(("portal", "in person", "pigeon", "")), "sent": day(r), "rule": r.choice(("hipaa", "gdpr", "other", "other", "law", "")),
        "days": r.choice((0, 1, 365, 366)), "ext_days": r.choice((0, 1, 365, 366)), "extended": r.choice((True, False)),
        "status": r.choice(("waiting", "extended", "received", "closed", "lost")), "received": day(r), "from": day(r), "until": day(r),
        "kinds": text_of(r, 300), "format": r.choice(("fhir", "any", "clay")), "name": text_of(r, 200), "note": text_of(r, 2000),
        "show": r.choice((True, False)), "show_others": r.choice((True, False))}, .3)}


def stamps(r):
    return some(r, {"by": r.choice(("editor", "recorder", "", "b" * 201, 5)), "at": r.choice((1794744060, 1794744120, 1794744180, 1700000000, 0, -1, "x", True)),
                    "changed": r.choice((1700000060, None, "x")), "changed_by": r.choice(("editor", "", None, 5))}, .9)


PLAIN = lambda x: all(not isinstance(v, str) or len(v) < 80 for v in x.values())   # noqa: E731
GOOD = {   # what is nearly always taken
    entry: lambda x: x["t"][:10] in DAYS and x["t"][10:] in ("", *TIMES[:2] * (x["kind"] != "mood")) and PLAIN(x) and "moon" not in x.get("where", ()) and len(x.get("where", ())) < 12
    and all(x.get(k, 0) in range(11) for k in ("mood", "energy", "severity")) and (x["kind"] == "mood") == any(k in x for k in ("mood", "energy"))
    and (x["kind"] != "note" or "med" not in x and "where" not in x and "severity" not in x and x.get("note", "").strip("\u202e ")) and (x["kind"] != "mood" or "title" not in x and "group" not in x),
    relative: lambda x: PLAIN(x) and x["relation"].strip("\u202e\u00a0\u2003 ") and len(x["conditions"]) < 31 and x.get("status") != "unsure"
    and all(c.get("name") and len(c["name"]) < 201 and len(c.get("onset", "")) < 41 for c in x["conditions"]) and ("deathAge" not in x or x.get("status") == "deceased" and len(x["deathAge"]) < 41),
    followup: lambda x: PLAIN(x) and x["text"].strip("\u00a0\u2003 ") and all(x.get(k, "") in ("", *DAYS) for k in ("due", "from")) and x.get("in_n", 1) in (1, 2, 3)
    and (x.get("about") or {}).get("title") != 5 and ((x.get("about") or {}).get("t") or "2026-10-31")[:10] in (*DAYS, "2026-10-31", "9999-06-01"),
    asking: lambda x: PLAIN(x) and x["to"].strip("\u00a0\u2003 ") and all(x.get(k, "") in ("", *DAYS) for k in ("sent", "from", "until", "received")) and x.get("rule") != "law"
    and x.get("status") != "lost" and x.get("how") != "pigeon" and x.get("format") != "clay" and x.get("from", "") <= x.get("until", "9")
    and (x.get("rule") != "other" or x.get("days") in (1, 365) and x.get("ext_days", 1) in (1, 365) and ("ext_days" in x or not x.get("extended") and x.get("status") != "extended")),
}


def drawn_fields(r, make, tidy=None):
    """What make() draws: where tidy, or three times of four, such as is nearly always taken"""
    tidy = r.random() < .75 if tidy is None else tidy
    return next(x for x in (make(r) for _ in range(5000)) if not tidy or GOOD[make](x))


def export_of(r, tidy):
    """An export's data and the photos it names; tidy: nothing in it is refused, or hardly anything"""
    ids = lambda: r.choice((r.randrange(1, 9), r.randrange(1, 9), 0, True, None))   # noqa: E731
    odd = lambda x, *others: r.choice(others) if not tidy and r.random() < .05 else x   # noqa: E731
    pick = lambda make: drawn_fields(r, make, tidy)   # noqa: E731
    made, photos = {}, {}
    journal = []
    for _ in range(r.choice((0, 1, 2, 4))):
        x = pick(entry)
        for _ in range(r.choice((0, 0, 1, 2, *(() if tidy else (7,))))):
            name = f"journal/photos/{len(photos) + 1}.png"
            photos[name] = base64.b64encode(r.choice(PICTURES if tidy or r.random() < .9 else NO_PICTURES)).decode()
            spot = r.choice(SPOTS[:-1])
            x.setdefault("photos", []).append(odd({**some(r, {"alt": text_of(r, 300)}, .8), "file": r.choice((name, name, name, "gone.png")),
                                                   **some(r, {"spot": r.choice((spot, {"id": 9, "name": spot}, 5))}, .8)}, 5, {"file": 5}))
        journal.append(odd({"id": ids(), **x, **stamps(r)}, {}, None, {**x, "photos": "x"}, {**x, "severity": "7"}, {**x, "title": 5}))
    made["journal"] = journal
    deceased = lambda x: {**{k: v for k, v in x.items() if k != "status"}, **({"deceased": x["status"] == "deceased"} if x.get("status") else {})}   # noqa: E731
    made["familyEntries"] = [odd({"id": ids(), **(r.choice((
        {"key": "made:father", "hidden": True}, {"key": "k" * 4001, "hidden": True},
        {"key": f"own:{r.randrange(1, 5):016x}", "own": True, **deceased(pick(relative))}))), **stamps(r)},
        5, {"key": " "}, {"key": "made:aunt"}, {"key": "own:zz", "own": True}) for _ in range(r.choice((0, 1, 3)))]
    made["followups"] = [odd({"id": ids(), **{k: v for k, v in pick(followup).items() if k != "show_others"}, **stamps(r),
                              **some(r, {"done_at": r.choice((1700000000, "x", True))}, .3)}, 5, {"text": ["x"], "due": 5}) for _ in range(r.choice((0, 1, 3)))]
    made["requests"] = [odd({"id": ids(), "sent": r.choice(DAYS), **{k: v for k, v in pick(asking).items() if v != ""}, **stamps(r)}, 5, {"to": "x"}, {"to": "x", "sent": "9999-12-31", "days": 5.0, "rule": "other"})
                        for _ in range(r.choice((0, 1, 2)))]
    if not tidy and r.random() < .1:
        made[r.choice(list(made))] = r.choice(({}, "x", None))
    return {"do": "restore", "data": made, "photos": photos}


def drawn_step(r):
    version = lambda: r.choice(("now",) * 8 + ("old", "", None))   # noqa: E731
    what = r.choice(("photo",) * 5 + ("entry",) * 5 + ("entry.change",) * 5 + ("group", "entry.remove", "entry.remove", "spot.rename", "spot.rename", "spot.merge", "spot.untag", "restore",
                    "relative", "relative", "relative.change", "relative.change", "relative.remove", "hide", "hide", "followup", "followup", "followup", "followup.change",
                    "followup.change", "followup.change", "followup.mark", "followup.mark", "followup.remove", "request", "request", "request", "request.change", "request.change",
                    "request.link", "request.link", "request.remove"))
    who = {"by": r.choice((1, 2, 2, 2, 3))}
    if r.random() < .03:
        who["wait"] = 86400
    which = {"id": r.choice((1, 1, 1, 1, 1, 2, 2, 2, 3, 99))}
    was = {"was": version()}
    if what == "photo":
        return {"do": what, **who, "data": base64.b64encode(r.choice(PICTURES if r.random() < .85 else NO_PICTURES)).decode()}
    if what in ("entry", "entry.change"):
        x = drawn_fields(r, entry)
        x = x if x["kind"] == "mood" and r.random() < .9 else with_photos(r, x)
        return {"do": what, **who, "fields": x, **({} if what == "entry" else {**which, **was})}
    if what == "entry.remove":
        return {"do": what, **who, **which, **was}
    if what == "group":
        items = [some(r, {"title": r.choice(("Made-up ache", "Made-up fog", "")), "severity": r.choice((0, 5, 11)), "where": [r.choice(PLACES)]}, .9) for _ in range(r.choice((0, 1, 2, 2, 12, 13)))]
        return {"do": what, **who, "fields": {"group": r.choice(("Made day", "Made day", "\u202e", text_of(r, 80))), "t": day(r), "note": r.choice(WORDS), "items": items}}
    if what == "spot.rename":
        return {"do": what, **who, **which, "name": r.choice([s for s in SPOTS if s])}
    if what == "spot.merge":
        return {"do": what, **who, **which, "into": r.choice((1, 2, 3, 99))}
    if what in ("spot.untag", "relative.remove", "followup.remove", "request.remove"):
        return {"do": what, **who, **which}
    if what == "relative":
        return {"do": what, **who, "fields": drawn_fields(r, relative), **({"key": r.choice(("own:0000000000000001", "own:0000000000000002", "own:00000000000000ff\n", "made:father", "", "own:zz"))} if r.random() < .3 else {})}
    if what == "hide":
        return {"do": what, **who, "key": r.choice(("made:father", "made:father", AUNT, "made:nobody", "own:0000000000000001")), "hidden": r.random() < .6}
    if what == "followup.mark":
        return {"do": what, **who, **which, "done": r.random() < .7}
    if what == "request.link":
        return {"do": what, **who, **which, "import": r.choice((1, 1, None, 99))}
    if what == "restore":
        return {**export_of(r, r.random() < .7), **who}
    fields = drawn_fields(r, {"relative": relative, "followup": followup, "request": asking}[what.split(".")[0]])
    return {"do": what, **who, "fields": fields, **({**which, **was} if "." in what else {})}


# ---------------------------------------------------------------- by hand

def by_hand():
    """Steps of one rule each, which drawn ones meet seldom"""
    photo = lambda data=PICTURES[0]: {"do": "photo", "by": 2, "data": base64.b64encode(data).decode()}   # noqa: E731
    add = lambda by=2, **x: {"do": "entry", "by": by, "fields": x}   # noqa: E731
    change = lambda id, was="now", by=2, **x: {"do": "entry.change", "by": by, "id": id, "was": was, "fields": x}   # noqa: E731
    note = {"kind": "note", "t": "2026-11-10", "note": "Made-up words"}
    ache = {"kind": "symptom", "t": "2026-11-10", "title": "Made-up ache"}
    mood = lambda t, n=4: {"kind": "mood", "t": t, "mood": n}   # noqa: E731
    yield [add(**{**note, "t": d + t}) for t in ("", "T09:00") for d in ODD_DAYS]
    yield [add(**{**note, "t": "2026-11-10" + t}) for t in TIMES + ["T0\uff19:00", "T19:\uff10" + "0", "T\uff119:00", "T00:00\n"]]
    for key, most, of in (("note", 5000, note), ("title", 200, ache), ("group", 80, ache), ("med", 300, ache)):
        yield [add(**{**of, key: c * n}) for c in ("x", "\u00e9", "\u202ex") for n in (most, most + 1)]
    yield [add(**{**ache, "where": w}) for w in (PLACES[:12], PLACES, ["head", "head"] + PLACES[:11], ["head", "Head"])]
    yield [add(**{**ache, "med": m}) for m in MEDS]
    yield [add(**mood("2026-11-10")), add(**mood("2026-11-10", 5)), change(1, **mood("2026-11-10", 6)), add(**mood("2026-11-11")), change(2, **mood("2026-11-10")),
           add(**note), change(3, **mood("2026-11-11")), change(3, **mood("2026-11-12"))]
    # an entry's photos: kept, dropped, another's, made a mood
    yield [photo(), photo(PICTURES[3]), photo(WEBP), add(**note, photos=[{"id": 1, "spot": "Arm"}, {"id": 2, "alt": "x", "spot": "ARM"}]), add(**note, photos=[{"id": 1}]),
           add(**note, photos=[{"id": 3}]), change(1, photos=[{"id": 3}], **note), change(1, **mood("2026-11-12")), change(1, photos=[{"id": 2, "spot": " "}], **note),
           change(1, **mood("2026-11-12")), change(1, "old", photos=[], **note), change(1, None, **note), change(1, **mood("2026-11-12")), {"do": "entry.remove", "by": 2, "id": 2, "was": "old"},
           {"do": "entry.remove", "by": 2, "id": 2, "was": None}]
    # photos that waited over a day go as another is sent or an entry saved
    yield [photo(), photo(), {**photo(), "wait": 86000}, {**photo(), "wait": 340}, photo(), {"do": "entry", "by": 2, "wait": 86400, "fields": note}]
    yield [photo() for _ in range(31)] + [add(**note, photos=[{"id": 1}]), photo()]
    # spots: one name in any case, told apart, renamed, joined, taken off
    spots = [photo(), photo(), photo(), add(**ache, photos=[{"id": 1, "spot": "Stra\u00dfe"}, {"id": 2, "spot": "STRASSE"}, {"id": 3, "spot": "Arm"}])]
    rename = lambda id, name: {"do": "spot.rename", "by": 1, "id": id, "name": name}   # noqa: E731
    yield spots + [rename(1, "strasse"), rename(1, "ARM"), rename(1, "x" * 81), rename(9, "x" * 81), rename(2, "\u202e"), {"do": "spot.merge", "by": 2, "id": 1, "into": 1},
                   {"do": "spot.merge", "by": 2, "id": 9, "into": 9}, {"do": "spot.merge", "by": 2, "id": 1, "into": 2}, {"do": "spot.untag", "by": 2, "id": 1}, {"do": "spot.untag", "by": 2, "id": 2},
                   {"do": "spot.untag", "by": 2, "id": 2}, {"do": "spot.untag", "by": 2, "id": 3}]
    # whose feeds show an item's words: one's own choice alone, an owner's over others', and those who can't see it any more
    follow = lambda by, **x: {"do": "followup.change", "by": by, "id": 1, "was": "now", "fields": {"text": "x", **x}}   # noqa: E731
    yield [{"do": "followup", "by": 2, "fields": {"text": "x", "show": True}}, follow(1, show=True), follow(3, show=True), follow(3, show_others=False), {"do": "followup.mark", "by": 1, "id": 1, "done": True},
           {"do": "leaves", "id": 3}, follow(2), {"do": "disabled", "id": 1}, follow(2), follow(2, show=False)]
    yield [{"do": "request", "by": 2, "fields": {"to": "x", "show": True}}, {"do": "request.change", "by": 1, "id": 1, "was": "now", "fields": {"to": "x", "show_others": False}}]
    # the words "in N", kept while their day is
    yield [{"do": "followup", "by": 2, "fields": {"text": "x", "in_n": n, "in_unit": u, "from": f}} for n, u in ((1, "days"), (1, "weeks"), (1, "months"), (600, "months")) for f in ("2026-01-31", "2024-01-31", "2200-12-01", "9999-12-31")] + [
           {"do": "followup", "by": 2, "fields": {"text": "x", "in_n": 1, "in_unit": "days", "about": {"title": "x", "t": t}}} for t in ("1899-12-31", "1900-01-01")]
    yield [{"do": "followup", "by": 2, "fields": {"text": "x", "in_n": 2, "in_unit": "weeks"}}, follow(2, due="2026-11-29"), follow(2, due="2026-11-30"), follow(2, due="2026-11-29", said="in 2 weeks", **{"from": "2026-11-15"}),
           {"do": "followup.mark", "by": 2, "id": 1, "done": True}, {"do": "followup.mark", "by": 2, "id": 1, "done": True}, {"do": "followup.mark", "by": 2, "id": 1, "done": False}, follow(2, done=True)]
    # a day past the calendar, which an export may bring, stays while it isn't changed
    yield [{"do": "restore", "by": 2, "photos": {}, "data": {"followups": [{"text": "x", "due": "9998-01-01", "show": True}, {"text": "y", "by": "z", "at": 0, "changed": 0, "changed_by": "w"}], "requests": [{"to": "x", "sent": "9999-12-31", "rule": "gdpr"}]}},
           {"do": "followup.mark", "by": 2, "id": 1, "done": True}, follow(2, due="9998-01-01"), follow(2, due="9998-01-02"), {"do": "request.link", "by": 2, "id": 1, "import": 1}]
    asked = {"do": "request", "by": 2, "fields": {"to": "x", "rule": "other"}}
    yield [{**asked, "fields": {**asked["fields"], **x}} for x in ({"days": 1, "ext_days": 0, "extended": True}, {"days": 1, "status": "extended"}, {"days": 1, "ext_days": 1, "status": "extended"},
                                                                 {"days": 365}, {"days": 366}, {"days": 1, "ext_days": 366}, {"ext_days": 1})]
    yield [asked | {"fields": {"to": "x", "from": a, "until": b}} for a, b in (("2026-01-02", "2026-01-02"), ("2026-01-02", "2026-01-01"), ("2026-01-02", ""))] + [
        {"do": "request.link", "by": 2, "id": 1, "import": i} for i in (1, None, 1, 9)]
    # a relative's key, its removal undone
    kin = lambda **x: {"do": "relative", "by": 2, "fields": {"relation": "Mother", "conditions": [], **x}}   # noqa: E731
    yield [kin(), {"do": "relative.remove", "by": 2, "id": 1}] + [{**kin(), "key": "own:" + "a" * n + end} for n in (7, 8, 32, 33) for end in ("", "\n")] + [{**kin(), "key": "own:" + "A" * 8}]
    yield [{"do": "hide", "by": 2, "key": k, "hidden": h} for k, h in (("made:father", True), ("made:father", True), ("made:father", False), ("made:father", False), ("made:nobody", False))] + [
        {"do": "hide", "by": 2, "key": "made:father", "hidden": True}, {"do": "relative.change", "by": 2, "id": 2, "was": "now", "fields": {"relation": "x", "conditions": []}},
        {"do": "relative.change", "by": 2, "id": 2, "was": "old", "fields": {"relation": "x", "conditions": []}}, {"do": "relative.remove", "by": 2, "id": 2}]
    # an export loaded into the profile it came from, and twice: one made by the same person at the same moment is here
    data = {"journal": [{"id": 1, **note, "by": "editor", "at": 1794744060}, {"id": 2, **mood("2026-11-11"), "by": "x", "at": 5}, {"id": 3, **mood("2026-11-11"), "by": "y", "at": 6},
                        {"id": 4, **note, "by": "editor", "at": 1794744060}, {"id": 4, **note, "by": "editor"}],
            "followups": [{"id": 1, "text": "x", "by": "z", "at": 7}], "requests": [{"id": 1, "to": "x", "sent": "2026-01-01", "by": "z", "at": 7}],
            "familyEntries": [{"key": "own:0000000000000001", "own": True, "relation": "Aunt"}, {"key": "made:father", "hidden": True}, {"key": "made:father", "hidden": True}]}
    yield [add(**note), kin(), *[{"do": "restore", "by": 2, "data": data, "photos": {}}] * 2]
    shown = {"journal": [{**note, "photos": [{"file": "a", "alt": "  x ", "spot": {"name": "arm"}}, {"file": "b", "spot": "Leg"}, {"file": "c"}, {"alt": "x"}]}, {**mood("2026-11-11"), "photos": [{"file": "a"}]}]}
    files = {"a": base64.b64encode(PICTURES[1]).decode(), "b": base64.b64encode(PICTURES[3]).decode()}
    yield [photo(), add(**note, photos=[{"id": 1, "spot": "Arm"}]), {"do": "restore", "by": 2, "data": shown, "photos": files}]
    for data in NO_PICTURES:
        yield [{"do": "restore", "by": 2, "data": shown, "photos": {**files, "c": base64.b64encode(data).decode()}}, photo(data)]


# ---------------------------------------------------------------- what 0.4.2 makes of it

class Made:
    def __init__(self, data):
        s = self.s = server()
        s.config.DATA_DIR = data
        s.crypto.keyring.hand_over([bytes(range(32, 64))])
        db = self.db = sqlite3.connect(":memory:", isolation_level=None, factory=s.dbm.Connection)
        db.row_factory = sqlite3.Row
        s.dbm.upgrade(db)
        s.dbm.meta_set(db, "pepper", s.crypto.enc(base64.b64encode(bytes(range(32, 64))).decode()))
        s.atrest.load_pepper(db)
        db.execute("PRAGMA foreign_keys=ON")

    @contextlib.contextmanager
    def held(self, at):
        """The clock, the random words, and the answers without the records, which take long to write"""
        s, self.at, self.n, self.idmap = self.s, at, 0, {}
        zone = os.environ.get("TZ")
        os.environ["TZ"] = "UTC"
        time.tzset()

        def counted(nbytes=None):
            if nbytes == 8:   # a key; the files' names aren't written down
                self.n += 1
                return f"{self.n:016x}"
            return os.urandom(nbytes).hex()

        def links(db, pid, got, idmap):
            self.idmap = dict(idmap)
            return 0, 0, 0
        plain = lambda db, pid, reply, status=200: reply   # noqa: E731
        new = ((s.clock, "today", lambda: datetime.fromtimestamp(self.at, timezone.utc).date()), (s.dbm, "now", lambda: self.at), (s.clock, "time", lambda: self.at),
               (secrets, "token_hex", counted), (s.doccat, "restore_links", links), *((m, "_reply", plain) for m in (s.routes_family, s.routes_followups, s.routes_requests)))
        old = [(m, k, getattr(m, k)) for m, k, _ in new]
        for m, k, v in new:
            setattr(m, k, v)
        try:
            yield
        finally:
            for m, k, v in old:
                setattr(m, k, v)
            os.environ.pop("TZ")
            if zone is not None:
                os.environ["TZ"] = zone
            time.tzset()

    def put(self, rows):
        s, db = self.s, self.db
        s.records.forget()
        folder = s.journal_photos.folder(1)
        for f in os.listdir(folder) if os.path.isdir(folder) else ():
            os.remove(os.path.join(folder, f))
        db.execute("PRAGMA foreign_keys=OFF")
        for t in ("users", "profiles", "memberships", "activity", "settings", *rows, *TABLES):
            db.execute(f"DELETE FROM {t}")
        db.execute("DELETE FROM sqlite_sequence")
        db.execute("PRAGMA foreign_keys=ON")
        for i, name in PEOPLE.items():
            db.execute("INSERT INTO users(id, username, pw_hash, created) VALUES (?, ?, 'made-up', 1794700000)", (i, name))
        db.execute("INSERT INTO profiles(id, name, created, records_rev) VALUES (1, 'Made up', 1794700000, 1)")
        for i, role in ((1, "owner"), (2, "editor"), (3, "editor"), (4, "editor")):
            db.execute("INSERT INTO memberships(user_id, profile_id, role) VALUES (?, 1, ?)", (i, role))
        for table, all_of in rows.items():
            for row in all_of:
                row = {k: s.records._enc(v) if k in ("body", "detail", "meta") and v is not None else json.dumps(v) if table == "settings" and k == "value" else v for k, v in row.items()}
                db.execute(f"INSERT INTO {table}({', '.join(row)}) VALUES ({', '.join('?' * len(row))})", tuple(row.values()))

    def tables(self):
        """{table: its rows, opened}, and what each photo's file holds"""
        out, names = {}, {}
        for t in TABLES:
            out[t] = []
            for r in self.db.execute(f"SELECT * FROM {t} ORDER BY id"):
                row = {k: r[k] for k in r.keys() if k != "profile_id"}
                if t == "journal_photos":
                    names[row.pop("file")] = row["id"]
                out[t].append({k: json.loads(self.s.crypto.dec(v)) if k == "body" else self.s.crypto.dec(v) if (t, k) == ("journal_spots", "name") else v for k, v in row.items()})
        folder = self.s.journal_photos.folder(1)
        files = os.listdir(folder) if os.path.isdir(folder) else ()
        out["files"] = sorted([names.get(f, 0), base64.b64encode(self.s.crypto.read_file(os.path.join(folder, f))).decode()] for f in files)
        return out

    def step(self, x):
        s, db = self.s, self.db
        j, fam, fol, req = s.routes_journal, s.routes_family, s.routes_followups, s.routes_requests
        from starlette.responses import Response
        who = {"id": x.get("by"), "username": PEOPLE.get(x.get("by")), "is_admin": 0}
        request, reply = types.SimpleNamespace(client=types.SimpleNamespace(host="127.0.0.1")), Response()
        do, i, fields = x["do"], x.get("id"), x.get("fields")

        def was(now):
            return {"was": now if x["was"] == "now" else "0" * 20 if x["was"] == "old" else x["was"]}

        def rev(table):
            row = db.execute(f"SELECT body, changed FROM {table} WHERE id=?", (i,)).fetchone()
            return s.stale.rev(row) if row else ""
        if do == "photo":
            return j._store_photo(db, 1, who["id"], base64.b64decode(x["data"]))
        if do == "entry":
            return j.add_entry(1, j.Entry(**fields), request, reply, who, db)
        if do == "entry.change":
            return j.change_entry(1, i, j.Entry(**fields, **was(s.journal.current(db, 1, i) or "")), request, reply, who, db)
        if do == "entry.remove":
            return j.remove_entry(1, i, request, reply, was(s.journal.current(db, 1, i) or "")["was"], who, db)
        if do == "group":
            return j.add_group(1, j.Group(**fields), request, reply, who, db)
        if do == "spot.rename":
            return j.rename_spot(1, i, j.SpotName(name=x["name"]), request, reply, who, db)
        if do == "spot.merge":
            return j.merge_spots(1, i, j.SpotMerge(into=x["into"]), request, reply, who, db)
        if do == "spot.untag":
            return j.untag_photo(1, i, request, reply, who, db)
        if do == "relative":
            return fam.add_own(1, fam.FamilyFields(**fields, key=x.get("key")), request, who, db)
        if do == "relative.change":
            return fam.change_own(1, i, fam.FamilyFields(**fields, **was(rev("family_entries"))), request, who, db)
        if do == "relative.remove":
            return fam.remove_own(1, i, request, who, db)
        if do == "hide":
            return fam.hide(1, fam.Hidden(key=x["key"], hidden=x["hidden"]), request, who, db)
        if do == "followup":
            return fol.add(1, fol.NewFollowUp(**fields), request, who, db)
        if do == "followup.change":
            return fol.change(1, i, fol.FollowUp(**fields, **was(rev("followups"))), request, who, db)
        if do == "followup.mark":
            return fol.mark(1, i, fol.Done(done=x["done"]), request, who, db)
        if do == "followup.remove":
            return fol.remove(1, i, request, who, db)
        if do == "request":
            return req.add(1, req.NewRequest(**fields), request, who, db)
        if do == "request.change":
            return req.change(1, i, req.RecordsRequest(**fields, **was(rev("records_requests"))), request, who, db)
        if do == "request.link":
            return req.link(1, i, req.Link(import_id=x["import"]), request, who, db)
        if do == "request.remove":
            return req.remove(1, i, request, who, db)
        if do == "leaves":
            db.execute("DELETE FROM memberships WHERE user_id=?", (i,))
            return {}
        if do == "disabled":
            db.execute("UPDATE users SET disabled=1 WHERE id=?", (i,))
            return {}
        assert do == "restore", do
        # a link, so that what the export's numbers became is asked for
        data = {**x["data"], "docLinks": [{"doc": "made:1", "rec": {"type": "followup", "id": 1}, "state": "linked"}]}
        photo = lambda name: base64.b64decode(x["photos"][name]) if name in x["photos"] else None   # noqa: E731
        with s.export.photo_files(1) as written, s.dbm.transaction(db):
            n = s.export.restore(db, 1, data, photo, written)
        return {"counts": {k: v for k, v in n.items() if v}, "ids": sorted([k, a, b] for (k, a), b in self.idmap.items())}

    def names_another_s_or_an_old_photo(self, x):
        """Whether x saves an entry that names a waiting photo someone else sent, or one that has waited over a day. The
        port answers these by rules of its own (a waiting photo is its sender's, and one the save names stays), which
        its tests hold it to apart."""
        if x["do"] not in ("entry", "entry.change"):
            return False
        for photo in x["fields"].get("photos") or ():
            row = self.db.execute("SELECT entry_id, created_by, created FROM journal_photos WHERE id=?", (photo["id"],)).fetchone()
            if row and row["entry_id"] is None and (row["created_by"] != x.get("by") or row["created"] < self.at - 86400):
                return True
        return False

    def case(self, rows, steps):
        from fastapi import HTTPException
        at = int(TODAY.timestamp())
        said = []
        with self.held(at):
            self.put(rows)
            before = self.tables()
            for x in steps:
                self.at += 60 + x.get("wait", 0)
                if self.names_another_s_or_an_old_photo(x):
                    return None
                try:
                    answer = self.step(x)
                except HTTPException as error:
                    answer = [error.status_code, error.detail]
                except ValueError as error:   # a photo's, or an export's
                    answer = [getattr(error, "status", 400), str(error)]
                now = self.tables()
                line = self.db.execute("SELECT COUNT(*), MAX(id) FROM activity").fetchone()
                detail = self.db.execute("SELECT action, detail FROM activity WHERE id=?", (line[1],)).fetchone()
                rev = self.db.execute("SELECT records_rev FROM profiles").fetchone()[0]
                changed = {t: v for t, v in now.items() if json.dumps(v) != json.dumps(before[t])}
                said.append([answer, changed, line[0], detail and [detail[0], json.loads(self.s.crypto.dec(detail[1]))], rev])
                before = now
        return json.dumps([{"at": at, "rows": rows, "steps": steps}, said], separators=(",", ":"))


LISTS = ("followup", "request", "restore"), ("followups", "requests")          # the steps of one kind, and the lists an export has of it
FAMILY = ("relative", "hide", "restore"), ("familyEntries",)


def drawn(made, seed, cases, steps=12, only=None):
    """only: steps of these kinds alone, and the export's lists. Cases are drawn until there are as many as asked for
    that case() keeps"""
    r = random.Random(seed)

    def one():
        x = next(x for x in iter(lambda: drawn_step(r), None) if only is None or x["do"].split(".")[0] in only[0])
        return {**x, "data": {k: v for k, v in x["data"].items() if k in only[1]}, "photos": {}} if only and x["do"] == "restore" else x
    kept = 0
    while kept < cases:
        rows = rows_of(r)
        first = [{"do": "photo", "by": 2, "data": base64.b64encode(r.choice(PICTURES)).decode()} for _ in range(r.choice((2, 3, 4)))] + [
            {"do": do, "by": 2, "fields": drawn_fields(r, make, True)} for do, make in (("entry", entry), ("relative", relative), ("followup", followup), ("request", asking)) if r.random() < .8]
        for x in first:
            if x["do"] == "entry" and x["fields"]["kind"] != "mood":
                x["fields"]["photos"] = [{"id": i, "spot": r.choice(SPOTS[:5])} for i in (1, 2)]
        case = made.case(rows, [x for x in first if only is None or x["do"] in only[0]] + [one() for _ in range(steps)])
        if case is not None:
            kept += 1
            yield case


def lines():
    with tempfile.TemporaryDirectory() as data:
        made = Made(data)
        rows = rows_of(random.Random(5))
        for steps in by_hand():
            case = made.case({**rows, "settings": []}, steps)
            assert case is not None, steps
            yield case
        yield from drawn(made, 1138, 30, only=LISTS)
        yield from drawn(made, 1134, 30, only=FAMILY)
        yield from drawn(made, 4021, 90)
