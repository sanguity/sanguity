"""Acts (acts.py): what people write themselves. The journal with its photos and spots, family history, follow-ups,
records requests, marks on costs, plan years, bills, appeals and insurance cards, each added, changed and removed by
an editor and the owner, tried by a viewer and by people the profile isn't shared with, changed from a page read
before, and refused in each way it can be."""
import base64, datetime, json, os, struct, zlib

from acts import Parts

AT = datetime.datetime(2026, 11, 15, 12, tzinfo=datetime.timezone.utc).timestamp()
NIGHT = AT - 9 * 3600   # 03:00 UTC: still the evening before in New York

# the modules of server/ whose every refusal is reached here (tests/test_recorder_acts.py), the routes_<name>.py whose
# writing routes each role tries, and what no case reaches, by why
MODULES = ("journal", "journal_photos", "family", "followups", "rec_requests", "oop", "costplan", "appeals",
           "insurance", "routes_journal", "routes_family", "routes_followups", "routes_requests", "routes_costs",
           "routes_insurance", "routes_appeals")
ROUTES = ("journal", "family", "followups", "requests", "costs", "insurance", "appeals")
UNREACHED = {
    "the shape the route asks for refuses it first, with 422": (
        "journal.check: raise JournalError(\"An entry is a note, a symptom, a side effect or a mood.\")",
        "journal_photos.check: raise PhotoError(\"The photos must be a list.\")",
        "family._line: raise EntryError(f\"The {what} must be text.\")",
        "family.check: raise EntryError(\"A condition must have a name.\")",
        "rec_requests._text: raise RequestError(f\"The {what} must be text.\")",
        "appeals._text: raise AppealError(f\"The {what} is text.\", field)",
        "appeals._days: raise AppealError(OWN_DAYS, \"days_file\")",
        "appeals.check: raise AppealError(\"There's nothing to save.\")",
        "appeals.check: raise AppealError(f\"An appeal keeps no “{k}”.\")",
        "insurance._text: raise InsuranceError(f\"The {what} must be text.\")",
        "insurance.check: raise InsuranceError(\"A plan must be an object.\")",
        "insurance.check: raise InsuranceError(\"The phone numbers must be a list.\")",
        "insurance.check: raise InsuranceError(\"Each phone number must be an object.\")",
    ),
    "no picture is known that ends here: each way a picture is taken apart checks its own lengths": (
        "journal_photos.strip: raise PhotoError(NOT_A_PHOTO) from None",
    ),
    "only an export being loaded reaches it": (
        "journal_photos.from_export: raise ValueError(f\"{what} {why}\")",
        "family.restore_body: raise ValueError(\"it has no key\")",
        "family.restore_body: raise ValueError(\"its key isn't one of an entry of your own\")",
        "family.restore_body: raise ValueError(\"it changes nothing\")",
        "followups.from_export: raise ValueError(\"it isn't an object\")",
        "rec_requests.from_export: raise ValueError(\"it isn't an object\")",
        "rec_requests.from_export: raise ValueError(\"it doesn't say when it was sent\")",
        "costplan._restore: raise PlanError(f\"A profile keeps at most {cap:,} {what}, and this export would bring it past that. Remove some \"",
        "appeals.from_export: raise ValueError(\"it isn't an object\")",
        "insurance.restore: raise InsuranceError(f\"The export's insurance plans would make more than {MAX_PLANS} for this profile.\")",
    ),
    "only the phone app's own reader reaches it": (
        "journal_photos.heard: raise sandbox.Refused()",
        "journal_photos.taken: raise sandbox.Refused()",
        "journal_photos.taken: raise",
    ),
    "the route refuses a picture that large itself, before this": (
        "journal_photos.add: raise too_big()",
        "insurance.set_photo: raise photos.too_big()",
    ),
    "passes on the failure of a write: no request makes one fail": (
        "journal_photos.add: raise",
        "insurance.set_photo: raise",
    ),
    "a row that can't be read, met as an appeal follows its claim in a rebuild or a re-key: recorded with the imports": (
        "appeals.move_keys: raise",
    ),
    "the route says so first, and a change keeps the appeal's claim or bill": (
        "appeals.check: raise AppealError(BILL_NO_CLAIM)",
        "appeals.check: raise AppealError(CLAIM_NO_BILL)",
    ),
    "the route takes no side but front and back: another is answered 422": (
        "insurance.set_photo: raise InsuranceError(\"A card has a front and a back.\", 404)",
    ),
    "the entry was just read in the same transaction": (
        "routes_journal.change_entry: raise HTTPException(404, \"No such journal entry.\") (2)",
    ),
    "a known gap: text recognition is off where this is recorded, so neither what a card's reading writes (an activity "
    "line, {\"change\": \"read\"}) nor these four refusals of it are recorded": (
        "routes_insurance.read: raise photos.too_big()",
        "routes_insurance.read: raise photos.too_big() (2)",
        "routes_insurance.read: raise photos.PhotoError(\"That file is empty.\")",
        "routes_insurance.read: raise HTTPException(getattr(x, \"status\", 400), str(x) if hasattr(x, \"status\") else \"Send the photo as the request body.\")",
    ),
}
# ((status, path pattern, why),): the refused requests that write all the same
REFUSED_WRITES = ()


def cases(fixtures):
    return []   # record.py's cases: none of these is one


def acts_cases():
    return [*((f"acts/{name}", "UTC", AT, play) for name, play in (
        ("journal", journal), ("journal-photos", photos), ("journal-spots", spots), ("family", family),
        ("followups", followups), ("requests", requests), ("cost-marks", marks), ("cost-plans", plans),
        ("cost-bills", bills), ("appeals", appeals), ("insurance", insurance), ("lengths", lengths), ("long-key", long_key),
        ("limits", limits))), ("acts/zones", "America/New_York", NIGHT, zones)]


# ---------------------------------------------------------------- made-up things

def denied(s, method, path, body=None):
    """The request as a viewer, as someone the profile isn't shared with and as an admin it isn't: nothing written."""
    s.ask("viewer", method, path, body, want=403)
    s.ask("none", method, path, body, want=404)
    s.ask("admin", method, path, body, want=404)


def refused(s, method, path, bodies, want=400, by="editor"):
    """Each of bodies, refused."""
    for body in bodies:
        s.ask(by, method, path, body, want=want)


def _png(*extra, size=1):
    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", size, 1, 8, 2, 0, 0, 0))
            + b"".join(chunk(kind, data) for kind, data in extra)
            + chunk(b"IDAT", zlib.compress(b"\x00" + b"\xff\x00\x00" * size)) + chunk(b"IEND", b""))


def _tiff_taken():
    """An EXIF block's data: when it was taken, the camera's serial number and its lens."""
    def entry(tag, kind, value):
        return struct.pack("<HHI4s", tag, kind, 4 if kind == 2 else 1, value)
    first = entry(0x0132, 2, b"now\x00") + entry(0x8769, 4, struct.pack("<I", 38))
    second = entry(0x9003, 2, b"now\x00") + entry(0xA431, 2, b"SN1\x00") + entry(0xA434, 2, b"len\x00")
    return (b"II*\x00" + struct.pack("<IH", 8, 2) + first + b"\x00" * 4
            + struct.pack("<H", 3) + second + b"\x00" * 4)


def _tiff():
    """An EXIF block's data: a camera's make, how it's turned, and where it was taken."""
    entries = (struct.pack("<HHI4s", 0x010F, 2, 4, b"Cam\x00") + struct.pack("<HHIHH", 0x0112, 3, 1, 6, 0)
               + struct.pack("<HHII", 0x8825, 4, 1, 0))
    return b"II*\x00" + struct.pack("<IH", 8, 3) + entries + b"\x00" * 4


def _segment(marker, body):
    return bytes((0xFF, marker)) + struct.pack(">H", len(body) + 2) + body


def _jpeg():
    """A JPEG with a place, a thumbnail, XMP, a comment and something after its end."""
    return (b"\xff\xd8" + _segment(0xE0, b"JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x01\x01\x7f\x7f\x7f")
            + _segment(0xE1, b"Exif\x00\x00" + _tiff()) + _segment(0xE1, b"http://ns.adobe.com/xap/1.0/\x00GPS")
            + _segment(0xE2, b"ICC_PROFILE\x00made") + _segment(0xFE, b"made up") + _segment(0xDB, b"\x00" * 65)
            + _segment(0xDA, b"\x01\x01\x00\x00\x3f\x00") + b"\x2a\xff\x00\x2a\xff\xd9" + b"after")


def _webp():
    def chunk(kind, data):
        return kind + struct.pack("<I", len(data)) + data + b"\x00" * (len(data) & 1)
    body = (b"WEBP" + chunk(b"VP8X", b"\x0c" + b"\x00" * 9) + chunk(b"VP8L", b"\x2f\x00\x00\x00\x00")
            + chunk(b"EXIF", _tiff()) + chunk(b"XMP ", b"GPS"))
    return b"RIFF" + struct.pack("<I", len(body)) + body


# what isn't a picture that can be kept, one for each way of saying so
NOT_PHOTOS = (
    b"plain text", b"GIF89a made up", b"\x00\x00\x00\x18ftypheic\x00\x00\x00\x00",
    b"\xff\xd8\xff", b"\xff\xd8\xff\xd9", b"\xff\xd8\xff\xd0\x00\x00", b"\xff\xd8\xff\xe0\x00\x00\x00\x00",
    Parts((b"\xff\xd8", 1), (b"\xff\xe1\x00\x02", 100_500)), b"\xff\xd8\xff\xda\x00\x02\x00\x00",
    b"\x89PNG\r\n\x1a\nshort", b"\x89PNG\r\n\x1a\n" + struct.pack(">I", 0) + b"IEND\x00\x00\x00\x00",
    b"RIFF\xff\xff\x00\x00WEBPVP8 ", b"RIFF\x08\x00\x00\x00WEBPabcd", b"RIFF\x0c\x00\x00\x00WEBPVP8 \xff\x00\x00\x00",
    b"RIFF\x04\x00\x00\x00WEBP",
)


def _event(n, k, t, title, key=None):
    return {"id": n, "k": k, "t": t, "title": title, "key": key or f"made:{n}"}


def _claims():
    """Claims with a share to pay, payments for two of them, a medication and a relative: every case's answers carry
    them, so they are few and short."""
    events = [_event(1, "claim", "2026-10-01T09:00:00", "Made-up claim"),
              _event(2, "claim", "2026-10-05T09:00:00", "Made-up second claim"),
              _event(3, "claim", "2026-09-20T09:00:00", "Made-up third claim"),
              _event(4, "rx", "2026-10-01T10:00:00", "Examplol")]
    costs = [{"id": 1, "d": "2026-10-01", "billed": 200, "paid": 150, "owe": 50, "ded": 50, "prov": "Made Clinic"},
             {"id": 2, "d": "2026-10-05", "billed": 90, "paid": 60, "owe": 30, "prov": "Made Lab"},
             {"id": 3, "d": "2026-09-20", "billed": 10, "paid": 0, "owe": 10, "prov": "Made Imaging"}]
    pays = [{"d": "2026-10-08", "amount": 50, "payee": "Made Clinic", "key": "manual:made-1"},
            {"d": "2026-10-09", "amount": 30, "payee": "Made Lab", "key": "manual:made-2"},
            {"d": "2026-10-09", "amount": 30, "payee": "Made Lab", "key": "payments-csv:made-3"}]
    family = [{"relation": "Father", "code": "FTH", "src": "Made Clinic", "key": "made:father",
               "conditions": [{"name": "Made-up condition", "onset": "52"}]}]
    return {"events": events, "details": {}, "labs": [], "costs": costs, "outOfPocket": {"payments": pays},
            "familyHistory": family}


def _file():
    """One import holding a document, for a bill's file."""
    return {"events": [_event(1, "document", "2026-10-02T09:00:00", "A made-up bill", "made:file")], "details": {},
            "labs": [], "costs": []}


def _document(s):
    """Before the first step: a document with a file of its own, -> its id."""
    from server import config, db as dbm, profiles, records
    top = os.path.join(config.RECORDS_DIR, "made")
    os.makedirs(top, exist_ok=True)
    with open(os.path.join(top, "letter.txt"), "w", encoding="utf-8", newline="\n") as f:
        f.write("A made-up letter.\n")
    data = {"events": [_event(1, "document", "2026-10-04T09:00:00", "A made-up letter", "made:letter")],
            "details": {"1": {"type": "file", "url": "made/letter.txt"}}, "labs": [], "costs": []}
    with dbm.transaction(s.db):
        made, _ = profiles.index_documents(s.db, s.pid, data["details"],
                                           lambda url: os.path.join(config.RECORDS_DIR, *url.split("/")))
        profiles.link_documents(s.db, records.store(s.db, s.pid, data, "upload"), made)
    return sorted(made)[0]


def _chosen(s, path, list_, rid, answer, body):
    """Whose feeds an item's words show in, as one saver after another leaves it: the editor's and the owner's choices,
    a save that says nothing of either, an editor's end of the others' (it ends no one's), the owner's, then the last
    choice turned off. -> the last answer"""
    def save(by, answer, **said):
        return s.ask(by, "PUT", path, {**body, **said, "was": _row(answer, list_, rid)["rev"]})
    answer = save("editor", answer, show=True)
    answer = save("owner", answer, show=True)
    answer = save("editor", answer)
    answer = save("editor", answer, show_others=False)
    answer = save("owner", answer, show_others=False)
    return save("owner", answer, show=False)


def _row(answer, list_, rid):
    """The entry of id rid in answer["records"][list_] (an appeal's, a follow-up's…)."""
    return next(x for x in answer["records"][list_] if x["id"] == rid)


# ---------------------------------------------------------------- the journal

def journal(s):
    s.records(_claims())
    note = {"kind": "note", "t": "2026-11-10T09:00", "title": "A note", "note": "Made-up words"}
    s.ask(None, "POST", "journal", note, want=401)
    denied(s, "POST", "journal", note)
    s.ask("editor", "POST", "journal", note, want=201)
    symptom = s.ask("owner", "POST", "journal", {"kind": "symptom", "t": "2026-11-11", "title": "Made-up ache",
                                                "severity": 3, "where": ["neck", "head"], "group": "Made day",
                                                "med": "Examplol"}, want=201)
    s.ask("editor", "POST", "journal", {"kind": "side_effect", "t": "2026-11-11T21:30", "title": "Made-up nausea"},
          want=201)
    mood = {"kind": "mood", "t": "2026-11-12", "mood": 4, "energy": 6}
    s.ask("editor", "POST", "journal", mood, want=201)
    refused(s, "POST", "journal", [
        {**mood, "mood": 2},   # a second one of that day
        {**note, "t": "10/11/2026"}, {**note, "t": "2026-02-30"}, {**note, "t": "2028-01-01"},
        {**mood, "t": "2026-11-13T09:00"}, {**mood, "t": "2026-11-13", "mood": 11},
        {**mood, "t": "2026-11-13", "mood": None, "energy": None}, {**mood, "t": "2026-11-13", "title": "x"},
        {**note, "mood": 2}, {**note, "note": ""}, {**note, "severity": 1}, {**note, "where": ["head"]},
        {**note, "note": "x" * 5001},
        {"kind": "symptom", "t": "2026-11-11"}, {"kind": "symptom", "t": "2026-11-11", "title": "x", "severity": 11},
        {"kind": "symptom", "t": "2026-11-11", "title": "x", "med": "Nothing listed"},
        {"kind": "symptom", "t": "2026-11-11", "title": "x", "where": [5]},
        {"kind": "symptom", "t": "2026-11-11", "title": "x", "where": [
            "head", "neck", "chest", "upper-abdomen", "lower-abdomen", "groin", "back-head", "back-neck", "upper-back",
            "lower-back", "r-hand", "l-hand", "r-foot"]}])
    group = {"group": "Made day", "t": "2026-11-13T08:00", "note": "Made-up",
             "items": [{"title": "Made-up ache", "severity": 2}, {"title": "Made-up fog", "where": ["head"]}]}
    denied(s, "POST", "journal/group", group)
    s.ask("editor", "POST", "journal/group", group, want=201)
    s.ask("owner", "POST", "journal/group", {**group, "t": "2026-11-14"}, want=201)
    refused(s, "POST", "journal/group", [
        {**group, "items": []}, {**group, "items": [{"title": "x"}] * 13}, {**group, "group": "\u202e"},
        {**group, "items": ["x"]}, {**group, "items": [{"title": 5}]}])

    # a change, from the page as it is and from one read before
    sid = symptom["id"]
    rev = next(e for e in symptom["journal"] if e["id"] == sid)["rev"]
    change = {"kind": "symptom", "t": "2026-11-11", "title": "Made-up ache, worse", "severity": 7, "was": rev,
              "med": "Examplol"}
    denied(s, "PUT", f"journal/{sid}", change)
    after = s.ask("editor", "PUT", f"journal/{sid}", change)["journal"][0]
    s.ask("owner", "PUT", f"journal/{sid}", {**change, "severity": 1}, want=409)
    s.ask("owner", "DELETE", f"journal/{sid}?was={rev}", want=409)
    after = s.ask("owner", "PUT", f"journal/{sid}", {**change, "was": after["rev"]})["journal"][0]
    s.ask("editor", "PUT", f"journal/{sid}", {**change, "was": rev}, want=409)
    s.ask("editor", "PUT", f"journal/{sid}", {**change, "was": None, "title": "Sent with no version"})
    s.ask("editor", "PUT", "journal/999", change, want=404)
    kept = s.ask("editor", "POST", "journal", {**mood, "t": "2026-11-09"}, want=201)
    s.ask("owner", "PUT", f"journal/{kept['id']}", {**mood, "t": "2026-11-09", "mood": 9, "note": "Better",
                                                    "was": kept["journal"][0]["rev"]})
    placed = s.ask("editor", "POST", "journal", {"kind": "symptom", "t": "2026-11-09", "title": "Made-up itch"}, want=201)
    s.ask("editor", "PUT", f"journal/{placed['id']}", {"kind": "symptom", "t": "2026-11-09", "title": "Made-up itch",
                                                       "where": ["chest", "head"], "group": "Made day",
                                                       "was": placed["journal"][0]["rev"]})
    once = {"x-sanguity-once": "made-once-1"}
    for _ in range(2):   # the second is the first's answer again, with nothing written
        s.ask("editor", "POST", "journal", {**note, "title": "Sent twice"}, want=201, headers=once)
    denied(s, "DELETE", f"journal/{sid}")
    s.ask("editor", "DELETE", f"journal/{sid}")
    s.ask("editor", "PUT", f"journal/{sid}", {**change, "was": after["rev"]}, want=404)
    s.ask("owner", "DELETE", f"journal/{sid}", want=404)
    s.ask("owner", "DELETE", "journal/1")

    # the symptom groups, a setting
    key = "settings/journal.groups"
    groups = [{"name": "Made day", "symptoms": ["Made-up ache", "made-up ache", "Made-up fog"]}]
    s.ask("editor", "PUT", key, {"value": groups})
    refused(s, "PUT", key, [{"value": v} for v in (
        "x", [{"name": f"g{n}", "symptoms": ["x"]} for n in range(21)], ["x"], [{"name": "", "symptoms": ["x"]}],
        [*groups, {"name": "MADE DAY", "symptoms": ["x"]}], [{"name": "g"}], [{"name": "g", "symptoms": ["x"] * 121}],
        [{"name": "g", "symptoms": [""]}], [{"name": "g", "symptoms": [f"s{n}" for n in range(13)]}])])


def _send(s, data, by="editor", want=201):
    return s.ask(by, "PUT", "journal/photos", data, want=want)


def photos(s):
    """A photo sent, taken into an entry, listed, dropped from it and removed with it."""
    s.records(_claims())
    denied(s, "PUT", "journal/photos", _png())
    one = _send(s, _jpeg())["id"]
    two = _send(s, _png((b"tEXt", b"GPS made up"), (b"tIME", b"\x07\xea\x01\x01\x00\x00\x00"), (b"eXIf", _tiff())),
                by="owner")["id"]
    three = _send(s, _webp())["id"]
    frame = _segment(0xC0, b"\x08\x00\x01\x00\x01\x01\x01\x11\x00")
    _send(s, b"\xff\xd8" + _segment(0xE1, b"Exif\x00\x00" + _tiff_taken()) + frame + _jpeg()[2:])
    _send(s, _png((b"vpAg", b"made up")))
    for data in (b"", *NOT_PHOTOS):
        _send(s, data, want=400)
    big = Parts((b"\x00" * 4096, 5121))
    _send(s, big, want=413)
    s.ask("editor", "PUT", "journal/photos", big, want=413, headers={"content-length": None})
    s.ask("editor", "PUT", "journal/photos", _png(), want=400, headers={"content-length": "many"})
    entry = {"kind": "note", "t": "2026-11-10", "note": "With pictures",
             "photos": [{"id": one, "alt": "A made-up square"}, {"id": two, "alt": "Another"}]}
    made = s.ask("editor", "POST", "journal", entry, want=201)
    jid = made["id"]
    s.ask("viewer", "GET", f"journal/photos/{one}")
    s.ask("viewer", "GET", f"journal/photos/{three}", want=404)   # in no entry yet
    refused(s, "POST", "journal", [
        {**entry, "photos": [{"id": one}]}, {**entry, "photos": [{"id": 999}]},
        {**entry, "photos": [{"id": three}, {"id": three}]}, {**entry, "photos": [{"id": three, "alt": "x" * 301}]},
        {**entry, "photos": [{"id": three, "spot": 5}]}, {**entry, "photos": [{"id": three, "spot": "x" * 81}]},
        {**entry, "photos": [{"id": n} for n in range(7)]},
        {"kind": "mood", "t": "2026-11-10", "mood": 1, "photos": [{"id": three}]}])
    s.ask("editor", "PUT", f"journal/{jid}", {"kind": "mood", "t": "2026-11-10", "mood": 1}, want=400)
    rev = made["journal"][0]["rev"]
    s.ask("owner", "PUT", f"journal/{jid}", {**entry, "photos": [{"id": one, "alt": "A made-up square"},
                                                                {"id": three, "alt": "A third"}], "was": rev})
    s.ask("editor", "DELETE", f"journal/{jid}")
    # one left waiting for a day goes when the next is sent
    four = _send(s, _png(size=2))["id"]
    s.clock(AT + 2 * 86400)
    _send(s, _png(size=3))
    refused(s, "POST", "journal", [{**entry, "photos": [{"id": four}]}])


def spots(s):
    s.records(_claims())
    ids = [_send(s, _png(size=n))["id"] for n in (1, 2, 3)]
    made = s.ask("editor", "POST", "journal", {"kind": "symptom", "t": "2026-11-10", "title": "Made-up rash", "photos": [
        {"id": ids[0], "spot": " Left  arm "}, {"id": ids[1], "spot": "Right arm"}, {"id": ids[2]}]}, want=201)
    by_photo = {p["id"]: p.get("spot") for p in made["journal"][0]["photos"]}
    left, right = by_photo[ids[0]]["id"], by_photo[ids[1]]["id"]
    rename, merge = f"journal/spots/{left}", f"journal/spots/{left}/merge"
    untag = f"journal/spots/photos/{ids[1]}"
    denied(s, "PUT", rename, {"name": "Left forearm"})
    denied(s, "POST", merge, {"into": right})
    denied(s, "DELETE", untag)
    s.ask("editor", "PUT", rename, {"name": "Left forearm"})
    s.ask("owner", "PUT", rename, {"name": "LEFT FOREARM"})
    refused(s, "PUT", rename, [{"name": " "}, {"name": "x" * 81}])
    s.ask("editor", "PUT", rename, {"name": "right ARM"}, want=409)
    s.ask("editor", "PUT", "journal/spots/999", {"name": "x"}, want=404)
    refused(s, "POST", merge, [{"into": left}])
    s.ask("editor", "POST", merge, {"into": 999}, want=404)
    s.ask("editor", "DELETE", untag)
    s.ask("editor", "DELETE", untag, want=404)
    third = s.ask("editor", "POST", "journal", {"kind": "note", "t": "2026-11-12", "note": "One more", "photos": [
        {"id": _send(s, _png(size=4))["id"], "spot": "left forearm"}]}, want=201)["journal"][0]["photos"][0]
    s.ask("owner", "DELETE", f"journal/spots/photos/{ids[0]}")
    s.ask("owner", "POST", merge, {"into": right}, want=404)   # no photo is of Right arm any more
    new = s.ask("owner", "POST", "journal", {"kind": "note", "t": "2026-11-13", "note": "Again", "photos": [
        {"id": _send(s, _png(size=5))["id"], "spot": "Knee"}]}, want=201)["journal"][0]["photos"][0]["spot"]["id"]
    s.ask("editor", "POST", merge, {"into": new})
    s.ask("owner", "POST", f"journal/spots/{new}/merge", {"into": third["spot"]["id"]}, want=404)


# ---------------------------------------------------------------- family history

def family(s):
    s.records(_claims())
    mother = {"relation": "Mother", "name": "Ann", "status": "deceased", "deathAge": "78", "note": "Made up",
              "conditions": [{"name": "Made-up condition", "onset": "52"}, {"name": "", "onset": ""}]}
    denied(s, "POST", "family/own", mother)
    made = s.ask("editor", "POST", "family/own", mother, want=201)
    eid, key = made["id"], made["key"]
    other = s.ask("owner", "POST", "family/own", {"relation": "Brother", "status": "living"}, want=201)
    refused(s, "POST", "family/own", [
        {"relation": " "}, {"relation": "x" * 101}, {"relation": "Aunt", "conditions": [{"name": "a"}] * 31},
        {"relation": "Aunt", "conditions": [{"onset": "5"}]}, {"relation": "Aunt", "status": "unsure"},
        {"relation": "Aunt", "deathAge": "60"}, {"relation": "Aunt", "key": "made:father"},
        {"relation": "Aunt", "key": key}])

    def rev(answer, rid):
        return next(x["own"]["rev"] for x in answer["records"]["familyHistory"] if x.get("own", {}).get("id") == rid)
    was = rev(other, eid)
    change = {**mother, "note": "Changed", "was": was}
    denied(s, "PUT", f"family/own/{eid}", change)
    after = s.ask("editor", "PUT", f"family/own/{eid}", change)
    s.ask("owner", "PUT", f"family/own/{eid}", {**change, "note": "Mine"}, want=409)
    after = s.ask("owner", "PUT", f"family/own/{eid}", {**change, "note": "Mine", "was": rev(after, eid)})
    s.ask("editor", "PUT", f"family/own/{eid}", change, want=409)
    s.ask("editor", "PUT", f"family/own/{eid}", {**change, "was": None}, want=409)
    s.ask("editor", "PUT", "family/own/999", change, want=404)
    denied(s, "DELETE", f"family/own/{eid}")
    gone = s.ask("editor", "DELETE", f"family/own/{eid}")["removed"]
    s.ask("editor", "PUT", f"family/own/{eid}", {**change, "was": rev(after, eid)}, want=404)
    s.ask("owner", "DELETE", f"family/own/{eid}", want=404)
    s.ask("editor", "POST", "family/own", gone, want=201)   # the removal undone
    s.ask("owner", "DELETE", f"family/own/{other['id']}")

    hidden = {"key": "made:father", "hidden": True}
    denied(s, "PUT", "family/hidden", hidden)
    s.ask("editor", "PUT", "family/hidden", hidden)
    hiding = s.ask("owner", "PUT", "family/hidden", hidden)["id"]
    refused(s, "PUT", "family/hidden", [{"key": "made:nobody", "hidden": True}, {"key": key, "hidden": True}], 404)
    s.ask("editor", "PUT", f"family/own/{hiding}", {"relation": "Aunt", "was": "x"}, want=409)
    s.ask("owner", "DELETE", f"family/own/{hiding}", want=404)   # a hiding is no entry of one's own
    s.ask("editor", "PUT", "family/hidden", {**hidden, "hidden": False})
    s.ask("owner", "PUT", "family/hidden", {**hidden, "hidden": False})


# ---------------------------------------------------------------- follow-ups and records requests

def _link(s, doc, kind, rid):
    s.ask("editor", "POST", f"/api/profiles/{s.pid}/documents/{doc}/links", {"rec": {"type": kind, "id": rid}}, want=201)


def followups(s):
    s.records(_claims())
    doc = _document(s)
    dated = {"text": "  Ask about   the made-up result ", "due": "2026-12-01"}
    denied(s, "POST", "followups", dated)
    first = s.ask("editor", "POST", "followups", dated, want=201)["id"]
    counted = s.ask("owner", "POST", "followups", {
        "text": "Book again", "in_n": 2, "in_unit": "weeks", "show": True,
        "about": {"id": 1, "title": "Made-up claim", "t": "2026-10-01T09:00:00"}}, want=201)["id"]
    made = s.ask("editor", "POST", "followups", {"text": "From today", "in_n": 1, "in_unit": "months"}, want=201)
    third = made["id"]
    refused(s, "POST", "followups", [
        {"text": " "}, {"text": "x" * 301}, {"text": "x", "about": {"title": 5}},
        {"text": "x", "in_n": 0, "in_unit": "days"}, {"text": "x", "due": "1/12/2026"},
        {"text": "x", "due": "2026-02-30"}, {"text": "x", "due": "2300-01-01"},
        {"text": "x", "in_n": 600, "in_unit": "months", "from": "2200-01-01"}])
    was = _row(made, "followups", first)["rev"]
    change = {"text": "Ask again", "due": "2026-12-08", "was": was}
    denied(s, "PUT", f"followups/{first}", change)
    after = s.ask("editor", "PUT", f"followups/{first}", change)
    s.ask("owner", "PUT", f"followups/{first}", {**change, "text": "Mine"}, want=409)
    after = s.ask("owner", "PUT", f"followups/{first}", {**change, "text": "Mine", "was": _row(after, "followups", first)["rev"]})
    s.ask("editor", "PUT", f"followups/{first}", change, want=409)
    s.ask("editor", "PUT", f"followups/{first}", {"text": "No version"}, want=409)
    s.ask("editor", "PUT", "followups/999", change, want=404)
    _chosen(s, f"followups/{first}", "followups", first, after, {"text": "Ask again", "due": "2026-12-08"})
    denied(s, "PATCH", f"followups/{counted}", {"done": True})
    s.ask("editor", "PATCH", f"followups/{counted}", {"done": True})
    s.ask("owner", "PATCH", f"followups/{counted}", {"done": True})
    s.ask("owner", "PATCH", f"followups/{counted}", {"done": False})
    s.ask("editor", "PATCH", "followups/999", {"done": True}, want=404)
    _link(s, doc, "followup", third)
    denied(s, "DELETE", f"followups/{third}")
    gone = s.ask("editor", "DELETE", f"followups/{third}")
    s.ask("owner", "DELETE", f"followups/{third}", want=404)
    removed = gone["removed"]
    s.ask("editor", "POST", "followups", {**{k: removed[k] for k in ("text", "due", "said", "from", "done")},
                                          "links": gone["links"]}, want=201)
    s.ask("owner", "DELETE", f"followups/{counted}")


def requests(s):
    brought, = s.records(_claims())
    doc = _document(s)
    ask = {"to": "Made Clinic", "sent": "2026-11-01", "how": "portal", "kinds": "labs", "from": "2025-01-01",
           "until": "2025-12-31", "note": "Made up", "name": "Fictional"}
    denied(s, "POST", "requests", ask)
    first = s.ask("editor", "POST", "requests", ask, want=201)["id"]
    second = s.ask("owner", "POST", "requests", {"to": "Made Lab", "rule": "gdpr", "format": "fhir"}, want=201)["id"]
    made = s.ask("editor", "POST", "requests", {"to": "Made Office", "rule": "other", "days": 10, "ext_days": 5,
                                                "extended": True, "show": True}, want=201)
    third = made["id"]
    refused(s, "POST", "requests", [
        {"to": " "}, {**ask, "to": "x" * 201}, {**ask, "rule": "law"}, {**ask, "status": "lost"},
        {**ask, "how": "pigeon"}, {**ask, "format": "clay"}, {**ask, "sent": "1/11/2026"},
        {**ask, "sent": "2026-02-30"}, {**ask, "sent": "2300-01-01"}, {"to": "x", "rule": "other"},
        {"to": "x", "rule": "other", "days": 0}, {"to": "x", "rule": "other", "days": 3, "extended": True},
        {**ask, "until": "2024-01-01"}])
    was = _row(made, "requests", first)["rev"]
    change = {**ask, "status": "extended", "was": was}
    denied(s, "PUT", f"requests/{first}", change)
    after = s.ask("editor", "PUT", f"requests/{first}", change)
    s.ask("owner", "PUT", f"requests/{first}", {**change, "note": "Mine"}, want=409)
    after = s.ask("owner", "PUT", f"requests/{first}", {**change, "note": "Mine", "was": _row(after, "requests", first)["rev"]})
    s.ask("editor", "PUT", f"requests/{first}", change, want=409)
    s.ask("editor", "PUT", f"requests/{first}", ask, want=409)
    s.ask("editor", "PUT", "requests/999", change, want=404)
    after = _chosen(s, f"requests/{first}", "requests", first, after, {**ask, "status": "extended"})
    after = s.ask("editor", "PUT", f"requests/{first}", {**ask, "rule": "other", "days": 20, "ext_days": 10,
                                                         "format": "pdf", "was": _row(after, "requests", first)["rev"]})
    s.ask("editor", "POST", "requests", {"to": "Made Records", "sent": "2026-10-01", "status": "received",
                                         "received": "2026-11-10"}, want=201)
    s.ask("owner", "POST", "requests", {"to": "Made Archive", "sent": "2026-10-01", "status": "closed"}, want=201)
    linked = {"import_id": brought}
    denied(s, "PUT", f"requests/{first}/import", linked)
    s.ask("editor", "PUT", f"requests/{first}/import", linked)
    s.ask("owner", "PUT", f"requests/{first}/import", {"import_id": None})
    s.ask("owner", "PUT", f"requests/{second}/import", linked)
    s.ask("editor", "PUT", f"requests/{first}/import", {"import_id": 999}, want=404)
    s.ask("editor", "PUT", "requests/999/import", linked, want=404)
    _link(s, doc, "request", third)
    denied(s, "DELETE", f"requests/{third}")
    gone = s.ask("editor", "DELETE", f"requests/{third}")
    s.ask("owner", "DELETE", f"requests/{third}", want=404)
    back = ("to", "rule", "days", "ext_days", "extended", "status", "how", "format", "sent", "name", "kinds", "note")
    s.ask("editor", "POST", "requests", {**{k: gone["removed"][k] for k in back}, "links": gone["links"]}, want=201)
    s.ask("owner", "DELETE", f"requests/{second}")


# ---------------------------------------------------------------- costs

def _claim_ids(s):
    """Before the first step: {amount billed: the claim's id as served}."""
    from server import records
    return {c["billed"]: c["id"] for c in records.assemble(s.db, s.pid)["costs"]}


def marks(s):
    s.records(_claims())
    claims = _claim_ids(s)
    first, second = claims[200], claims[90]
    mark = {"payment": "manual:made-1", "hsa": "HSA"}
    denied(s, "PUT", "costs/mark", mark)
    s.ask("editor", "PUT", "costs/mark", mark)
    s.ask("owner", "PUT", "costs/mark", {**mark, "hsa": "FSA", "claim": second})
    s.ask("editor", "PUT", "costs/mark", {"payment": "manual:made-2", "claim": first})
    s.ask("editor", "PUT", "costs/mark", {"payment": "manual:made-1", "claim": 0})
    s.ask("owner", "PUT", "costs/mark", {"payment": "payments-csv:made-3", "same": False})
    s.ask("owner", "PUT", "costs/mark", {"payment": "payments-csv:made-3", "same": True})
    s.ask("editor", "PUT", "costs/mark", {"payment": "manual:made-2", "claim": -1, "same": "auto"})
    s.ask("editor", "PUT", "costs/mark", {"payment": "manual:made-1", "hsa": "none"})
    s.ask("editor", "PUT", "costs/mark", {"payment": "manual:made-1", "hsa": "auto", "claim": -1})
    s.ask("editor", "PUT", "costs/mark", {"event": first, "hsa": "HSA"})
    s.ask("owner", "PUT", "costs/mark", {"event": first, "hsa": "auto"})
    refused(s, "PUT", "costs/mark", [
        {"hsa": "HSA"}, {**mark, "event": first}, {"payment": "manual:made-1", "claim": 999},
        {"event": first, "claim": second}, {"payment": "manual:made-1"}, {"event": first}])
    refused(s, "PUT", "costs/mark", [{**mark, "payment": "manual:nothing"}, {"event": 999, "hsa": "HSA"}], 404)


def plans(s):
    s.records(_claims())
    year = {"start": "2026-01-01", "deductible": 500, "oop": "3,000", "familyDeductible": "", "familyOop": 6000}
    denied(s, "POST", "costs/plans", year)
    s.ask("editor", "POST", "costs/plans", year, want=201)
    made = s.ask("owner", "POST", "costs/plans", {"start": "2025-01-01", "deductible": 0, "oop": 100,
                                                  "familyDeductible": 100}, want=201)
    first, second = (next(p["id"] for p in made["oop"]["plans"] if p["start"] == start)
                     for start in ("2026-01-01", "2025-01-01"))
    new = {"start": "2027-01-01", "deductible": 1, "oop": 2}
    refused(s, "POST", "costs/plans", [
        {**new, "start": "2026-06-01"}, {**new, "start": "2027"}, {**new, "start": "2027-02-30"},
        {**new, "start": "1800-01-01"}, {**new, "oop": None}, {**new, "oop": "1,2,3"}, {**new, "oop": "lots"},
        {**new, "oop": -1}, {**new, "deductible": 3}, {**new, "familyDeductible": 5, "familyOop": 4}])
    s.ask("editor", "POST", "costs/plans", json.dumps(new).replace('"oop": 2', '"oop": 1e999').encode(), want=400,
          headers={"content-type": "application/json"})

    def rev(answer, rid):
        return next(p["rev"] for p in answer["oop"]["plans"] if p["id"] == rid)
    change = {**year, "oop": 4000, "was": rev(made, first)}
    denied(s, "PUT", f"costs/plans/{first}", change)
    after = s.ask("editor", "PUT", f"costs/plans/{first}", change)
    s.ask("owner", "PUT", f"costs/plans/{first}", {**change, "oop": 5000}, want=409)
    after = s.ask("owner", "PUT", f"costs/plans/{first}", {**change, "oop": 5000, "was": rev(after, first)})
    s.ask("editor", "PUT", f"costs/plans/{first}", change, want=409)
    s.ask("editor", "PUT", f"costs/plans/{first}", {**year, "deductible": 600})   # no version sent: saved
    s.ask("editor", "PUT", "costs/plans/999", year, want=400)   # it overlaps the one there
    s.ask("editor", "PUT", "costs/plans/999", new, want=404)
    denied(s, "DELETE", f"costs/plans/{second}")
    s.ask("editor", "DELETE", f"costs/plans/{second}")
    s.ask("owner", "DELETE", f"costs/plans/{second}", want=404)
    s.ask("owner", "DELETE", f"costs/plans/{first}")
    s.ask("viewer", "GET", "costs/tax-report?year=1800", want=400)


def bills(s):
    _, held = s.records(_claims(), _file())
    claims = _claim_ids(s)
    bill = {"service": "2026-10-01", "provider": " Made   Clinic ", "amount": 50, "due": "2026-11-30"}
    denied(s, "POST", "costs/bills", bill)
    made = s.ask("editor", "POST", "costs/bills", bill, want=201)
    first = made["oop"]["bills"][0]["id"]
    s.ask("owner", "POST", "costs/bills", {**bill, "amount": "80.00", "claim": claims[90]}, want=201)
    s.ask("editor", "POST", "costs/bills", {**bill, "service": "2026-10-02", "claim": 0}, want=201)
    made = s.ask("editor", "POST", "costs/bills", {**bill, "file_import": held, "claim": -1}, want=201)
    oop = made["records"]["oop"]   # (a file attached: the records come whole)
    filed = max(b["id"] for b in oop["bills"])
    refused(s, "POST", "costs/bills", [
        {**bill, "service": "soon"}, {**bill, "provider": " "}, {**bill, "provider": "x" * 301},
        {**bill, "amount": ""}, {**bill, "due": "2300-01-01"}, {**bill, "claim": 999},
        {**bill, "file_import": 999}])

    def rev(answer, rid):
        return next(b["rev"] for b in answer["oop"]["bills"] if b["id"] == rid)
    change = {**bill, "amount": 55, "was": rev(made["records"], filed)}
    denied(s, "PUT", f"costs/bills/{filed}", change)
    after = s.ask("editor", "PUT", f"costs/bills/{filed}", change)
    s.ask("owner", "PUT", f"costs/bills/{filed}", {**change, "amount": 56}, want=409)
    after = s.ask("owner", "PUT", f"costs/bills/{filed}", {**change, "amount": 56, "was": rev(after, filed)})
    s.ask("editor", "PUT", f"costs/bills/{filed}", change, want=409)
    s.ask("editor", "PUT", f"costs/bills/{filed}", bill, want=409)
    s.ask("editor", "PUT", f"costs/bills/{filed}", {**bill, "drop_file": True, "was": rev(after, filed)})
    s.ask("editor", "PUT", f"costs/bills/{first}", {**bill, "file_import": held,
                                                    "was": rev(after, first)})
    s.ask("editor", "PUT", "costs/bills/999", {**bill, "was": "x"}, want=404)
    after = s.ask("editor", "POST", "costs/bills", {**bill, "service": "2026-10-03"}, want=201)
    added = max(b["id"] for b in after["oop"]["bills"])
    s.ask("editor", "PUT", f"costs/bills/{added}", {**bill, "claim": claims[90], "was": rev(after, added)})
    report = "costs/tax-report?year=2026"
    for by, want in ((None, 401), ("none", 404), ("admin", 404)):
        s.ask(by, "GET", report, want=want)
    s.ask("viewer", "GET", report + "&preview=1")
    for by in ("viewer", "editor", "owner"):
        s.ask(by, "GET", report)
    denied(s, "DELETE", f"costs/bills/{first}")
    s.ask("editor", "DELETE", f"costs/bills/{first}")
    s.ask("owner", "DELETE", f"costs/bills/{first}", want=404)
    s.ask("owner", "DELETE", f"costs/bills/{filed}")


# ---------------------------------------------------------------- appeals

def appeals(s):
    s.records(_claims())
    doc = _document(s)
    claims = _claim_ids(s)
    claim, other = claims[200], claims[90]
    bill = s.ask("editor", "POST", "costs/bills", {"service": "2026-10-01", "provider": "Made Clinic", "amount": 50},
                 want=201)["oop"]["bills"][0]["id"]
    first = {"claim": claim, "care": "before", "denied": "2026-10-10", "amount": "50", "ref": " R1 ", "note": "Made up"}
    denied(s, "POST", "appeals", first)
    made = s.ask("editor", "POST", "appeals", first, want=201)
    one = made["id"]
    dispute = s.ask("owner", "POST", "appeals", {"of": "bill", "bill": bill, "rule": "other",
                                                 "days": {"file": 30, "decide": 20}, "denied": "2026-11-02"},
                    want=201)["id"]
    base = {"claim": claim, "care": "after"}
    sent = {**base, "status": "sent", "filed": "2026-10-20"}
    decided = {**sent, "status": "decided", "decided": "2026-11-01", "outcome": "upheld"}
    refused(s, "POST", "appeals", [
        {"care": "after"}, {**base, "bill": bill}, {"of": "bill", "bill": bill, "claim": claim}, {"of": "bill"},
        {"of": "bill", "bill": 0}, {**base, "of": "dream"}, {"of": "bill", "bill": bill, "rule": "aca"},
        {"of": "bill", "bill": bill, "level": "alj"}, {"of": "bill", "bill": bill, "care": "after"},
        {**base, "rule": "moon"}, {**base, "level": "alj"}, {**base, "status": "lost"}, {"claim": claim},
        {**base, "rule": "medicare"}, {**base, "care": "drug"}, {**base, "status": "sent"},
        {**sent, "denied": "2026-10-30"}, {**sent, "status": "decided"}, {**decided, "decided": "2026-10-19"},
        {**decided, "outcome": None}, {**decided, "outcome": "ignored"}, {**base, "prev": 0},
        {**base, "amount": "lots"}, {**base, "ref": "x" * 101}, {**base, "note": "x" * 2001},
        {**base, "denied": "soon"}, {**base, "denied": "2026-02-30"}, {**base, "denied": "2300-01-01"},
        {**base, "rule": "other", "care": None, "days": {"file": 0}}])
    for body in ({**base, "claim": 999}, {"of": "bill", "bill": 999}, {**base, "prev": 999}):
        s.ask("editor", "POST", "appeals", body, want=404)
    refused(s, "POST", "appeals", [{**base, "claim": other, "prev": one}, {"of": "bill", "bill": bill, "prev": one}])
    after_one = s.ask("editor", "POST", "appeals", {**decided, "prev": one, "level": "external"}, want=201)["id"]
    was = _row(s.ask("owner", "PUT", f"appeals/{dispute}/show", {"show": True}), "appeals", one)["rev"]
    change = {**decided, "was": was}
    del change["claim"]
    denied(s, "PUT", f"appeals/{one}", change)
    after = s.ask("editor", "PUT", f"appeals/{one}", change)
    s.ask("owner", "PUT", f"appeals/{one}", {**change, "note": "Mine"}, want=409)
    after = s.ask("owner", "PUT", f"appeals/{one}", {**change, "note": "Mine", "was": _row(after, "appeals", one)["rev"]})
    s.ask("editor", "PUT", f"appeals/{one}", change, want=409)
    s.ask("editor", "PUT", f"appeals/{one}", {**change, "was": None}, want=409)
    refused(s, "PUT", f"appeals/{one}", [{**change, "prev": one, "was": _row(after, "appeals", one)["rev"]}])
    # the statuses and rules, and a change of each thing an appeal keeps
    s.ask("editor", "POST", "appeals", {"claim": other, "care": "after", "status": "withdrawn"}, want=201)
    earlier = s.ask("editor", "POST", "appeals", {"claim": other, "care": "before", "status": "sent",
                                                  "filed": "2026-10-20"}, want=201)["id"]
    s.ask("owner", "POST", "appeals", {"claim": other, "rule": "medicare", "level": "alj"}, want=201)
    s.ask("editor", "POST", "appeals", {"claim": other, "rule": "ma", "care": "drug"}, want=201)
    made = s.ask("editor", "POST", "appeals", {"claim": other, "rule": "partd", "care": "urgent"}, want=201)
    last = made["id"]
    made = s.ask("editor", "PUT", f"appeals/{last}", {
        "rule": "other", "level": "internal2", "days": {"file": 45, "decide": 15}, "prev": earlier, "amount": 75.5,
        "denied": "2026-11-01", "was": _row(made, "appeals", last)["rev"]})
    s.ask("editor", "POST", "appeals", {"claim": other, "care": "after", "again": earlier}, want=201)
    s.ask("editor", "PUT", "appeals/999", change, want=404)
    s.ask("editor", "PUT", "appeals/0", change, want=404)

    # each person's own choice for their own calendar feed, any member's
    show = f"appeals/{one}/show"
    s.ask("none", "PUT", show, {"show": True}, want=404)
    s.ask("admin", "PUT", show, {"show": True}, want=404)
    s.ask("viewer", "PUT", show, {"show": True})
    s.ask("editor", "PUT", show, {"show": True})
    s.ask("editor", "PUT", show, {"show": True})   # so already: nothing written
    s.ask("editor", "PUT", show, {"show": False})
    s.ask("owner", "PUT", show, {"show": True, "show_others": False})
    s.ask("editor", "PUT", "appeals/999/show", {"show": True}, want=404)
    s.ask("editor", "PUT", "appeals/0/show", {"show": True}, want=404)
    # a change by another keeps each person's choice; only an owner ends the others'
    s.ask("viewer", "PUT", show, {"show": True})
    now = s.ask("editor", "PUT", show, {"show": True})
    s.ask("owner", "PUT", f"appeals/{one}", {**change, "note": "Still chosen", "was": _row(now, "appeals", one)["rev"]})
    s.ask("editor", "PUT", show, {"show": True, "show_others": False})
    s.ask("owner", "PUT", show, {"show": False, "show_others": False})
    s.ask("editor", "PUT", show, {"show": True})
    s.ask("editor", "PUT", show, {"show": False})

    _link(s, doc, "appeal", one)
    denied(s, "DELETE", f"appeals/{one}")
    gone = s.ask("owner", "DELETE", f"appeals/{one}")
    s.ask("editor", "DELETE", f"appeals/{one}", want=404)
    s.ask("editor", "DELETE", "appeals/0", want=404)
    s.ask("owner", "POST", "appeals", {**{k: v for k, v in gone["removed"].items() if v is not None and k in (
        "of", "rule", "level", "status", "care", "outcome", "denied", "filed", "decided", "amount", "ref", "note",
        "show")}, "claim": claim, "links": gone["links"], "again": one}, want=201)
    s.ask("editor", "DELETE", f"appeals/{after_one}")
    s.ask("editor", "DELETE", f"appeals/{dispute}")


# ---------------------------------------------------------------- insurance cards

def insurance(s):
    s.records(_claims())
    plan = {"name": "Made Plan", "member": "M1", "group": "G1", "phones": [{"label": "Help", "number": "1-800-555-0100"},
            {"label": "", "number": ""}], "kind": "medical", "order": "primary", "start": "2026-01-01",
            "website": "www.example.com", "payers": ["Made Insurer", "made insurer"], "card": ["kind", "phones"],
            "appeals": "aca"}
    denied(s, "POST", "insurance", plan)
    made = s.ask("editor", "POST", "insurance", plan, want=201)
    first = made["id"]
    second = s.ask("owner", "POST", "insurance", {"name": "Second"}, want=201)["id"]
    refused(s, "POST", "insurance", [
        {"name": " "}, {"name": "x" * 121}, {**plan, "phones": [{"label": "Help"}]},
        {**plan, "phones": [{"number": "call me!"}]}, {**plan, "phones": [{"number": "1"}] * 5},
        {**plan, "end": "2025-01-01"}, {**plan, "payers": ["x"] * 21}, {**plan, "kind": "pet"},
        {**plan, "start": "soon"}, {**plan, "website": "nowhere"}, {**plan, "website": "http://[x"},
        {**plan, "website": "example.com/" + "x" * 200}, {**plan, "website": "a.example.com/" + "x" * 183}])

    def rev(answer, rid):
        return next(p["rev"] for p in answer["plans"] if p["id"] == rid)
    change = {**plan, "member": "M2", "was": rev(made, first)}
    del change["appeals"]
    denied(s, "PUT", f"insurance/{first}", change)
    after = s.ask("editor", "PUT", f"insurance/{first}", change)
    s.ask("owner", "PUT", f"insurance/{first}", {**change, "member": "M3"}, want=409)
    after = s.ask("owner", "PUT", f"insurance/{first}", {**change, "member": "M3", "appeals": "",
                                                         "was": rev(after, first)})
    s.ask("editor", "PUT", f"insurance/{first}", change, want=409)
    s.ask("editor", "PUT", f"insurance/{first}", {**change, "was": None}, want=409)
    s.ask("editor", "PUT", "insurance/999", change, want=404)
    whole = {**plan, "holder": "Fictional Holder", "relation": "spouse", "end": "2026-12-31", "rxbin": "000000",
             "rxpcn": "MADE", "rxgroup": "RX1", "payer": "P0001", "years": ["2026-01-01", "2025-01-01"]}
    s.ask("editor", "PUT", f"insurance/{second}", {**whole, "was": rev(after, second)})

    front, back = f"insurance/{first}/front", f"insurance/{first}/back"
    denied(s, "PUT", front, _png())
    s.ask("editor", "PUT", front, _jpeg(), want=201)
    s.ask("owner", "PUT", front, _webp(), want=201)   # in place of the one there
    s.ask("owner", "PUT", back, _png(), want=201)
    s.ask("editor", "PUT", front, b"", want=400)
    s.ask("editor", "PUT", front, b"not a picture", want=400)
    big = Parts((b"\x00" * 4096, 5121))
    s.ask("editor", "PUT", front, big, want=413)
    s.ask("editor", "PUT", front, big, want=413, headers={"content-length": None})
    s.ask("editor", "PUT", front, _png(), want=400, headers={"content-length": "many"})
    s.ask("editor", "PUT", "insurance/999/front", _png(), want=404)
    s.ask("viewer", "GET", front)
    denied(s, "DELETE", front)
    s.ask("editor", "DELETE", front)
    s.ask("editor", "DELETE", front, want=404)
    s.ask("viewer", "GET", front, want=404)
    s.ask("owner", "DELETE", back)

    # a card read for suggestions: text recognition is off where this is recorded, and nothing is kept
    denied(s, "POST", "insurance/read", _png())
    s.ask("editor", "POST", "insurance/read", _png())
    s.ask("owner", "POST", "insurance/read", _png())

    s.ask("editor", "PUT", back, _png(), want=201)
    denied(s, "DELETE", f"insurance/{first}")
    s.ask("editor", "DELETE", f"insurance/{first}")   # its photos with it
    s.ask("editor", "DELETE", f"insurance/{first}", want=404)
    s.ask("owner", "DELETE", f"insurance/{second}")


# ---------------------------------------------------------------- the longest texts

def long_key(s):
    """A claim whose key is past the longest a bill or an appeal keeps. A case of its own: every answer carries it."""
    s.records({"events": [_event(1, "claim", "2026-09-20T09:00:00", "A claim with a very long key", "made:" + "k" * 4000)],
               "details": {}, "labs": [], "costs": [{"id": 1, "d": "2026-09-20", "billed": 10, "paid": 0, "owe": 10}]})
    claim = _claim_ids(s)[10]
    refused(s, "POST", "costs/bills", [{"service": "2026-10-01", "provider": "Made Clinic", "amount": 1, "claim": claim}])
    refused(s, "POST", "appeals", [{"claim": claim, "care": "after"}])

def _over(s, path, body, longest, by="editor"):
    """body saved, then refused once for each of longest's values made one longer: {field: its longest value}."""
    s.ask(by, "POST", path, {**body, **longest}, want=201)
    refused(s, "POST", path, [{**body, **longest, k: v + v[-1]} for k, v in longest.items()])


def lengths(s):
    data = _claims()
    data["events"].append(_event(5, "rx", "2026-10-01T11:00:00", "m" * 300))
    s.records(data)
    billed = _claim_ids(s)[200]
    _over(s, "costs/bills", {"service": "2026-10-01", "amount": 10_000_000}, {"provider": "p" * 300})
    refused(s, "POST", "costs/bills", [{"service": "2026-10-01", "provider": "p", "amount": 10_000_000.01}])

    plan = {"name": "n" * 120, "member": "m" * 60, "group": "g" * 60, "holder": "h" * 120, "rxbin": "b" * 60,
            "rxpcn": "c" * 60, "rxgroup": "r" * 60, "payer": "y" * 60, "website": "a.example.com/" + "x" * 178,
            "phones": [{"label": "l" * 40, "number": "1" * 40}] * 4, "payers": [f"Made {n}" for n in range(20)],
            "years": [f"{2000 + n}-01-01" for n in range(20)]}
    s.ask("editor", "POST", "insurance", plan, want=201)
    refused(s, "POST", "insurance", [{**plan, k: plan[k] + "x"} for k in (
        "name", "member", "group", "holder", "rxbin", "rxpcn", "rxgroup", "payer")])
    refused(s, "POST", "insurance", [
        {**plan, "phones": [{"label": "l" * 41, "number": "1"}]}, {**plan, "phones": [{"number": "1" * 41}]},
        {**plan, "phones": plan["phones"] + [{"number": "1"}]}, {**plan, "payers": plan["payers"] + ["One more"]},
        {**plan, "years": plan["years"] + ["2030-01-01"]}])

    _over(s, "followups", {"about": {"title": "t" * 201}}, {"text": "x" * 300})   # (a record's title is cut, not refused)
    far = {"text": "x", "from": "2026-11-01", "in_unit": "days"}
    s.ask("editor", "POST", "followups", {**far, "in_n": 600}, want=201)
    refused(s, "POST", "followups", [{**far, "in_n": 601}])

    own = {"rule": "other", "days": 365, "ext_days": 365, "extended": True}
    _over(s, "requests", own, {"to": "t" * 200, "name": "n" * 200, "kinds": "k" * 300, "note": "x" * 2000})
    refused(s, "POST", "requests", [{"to": "x", **own, "days": 366}, {"to": "x", **own, "ext_days": 366}])

    claim = {"claim": billed, "rule": "other", "days": {"file": 365, "decide": 365}}
    _over(s, "appeals", claim, {"ref": "r" * 100, "note": "x" * 2000})
    refused(s, "POST", "appeals", [{**claim, "days": {"file": 366}}, {**claim, "days": {"decide": 366}}])

    relative = {"relation": "r" * 100, "name": "n" * 100, "status": "deceased", "deathAge": "a" * 40, "note": "x" * 2000,
                "conditions": [{"name": "c" * 200, "onset": "o" * 40}] + [{"name": "c"}] * 29}
    s.ask("editor", "POST", "family/own", relative, want=201)
    refused(s, "POST", "family/own", [{**relative, k: relative[k] + "x"} for k in ("relation", "name", "deathAge", "note")])
    refused(s, "POST", "family/own", [
        {**relative, "conditions": [{"name": "c" * 201}]}, {**relative, "conditions": [{"name": "c", "onset": "o" * 41}]},
        {**relative, "conditions": relative["conditions"] + [{"name": "c"}]}])

    photos = [{"id": _send(s, _png(size=n))["id"]} for n in range(1, 8)]
    entry = {"kind": "symptom", "t": "2026-11-10", "title": "t" * 200, "note": "x" * 5000, "group": "g" * 80,
             "med": "m" * 300, "where": ["head", "neck", "chest", "upper-abdomen", "lower-abdomen", "groin", "back-head",
                                         "back-neck", "upper-back", "lower-back", "r-hand", "l-hand"],
             "photos": [{**photos[0], "alt": "a" * 300, "spot": "s" * 80}, *photos[1:6]]}
    s.ask("editor", "POST", "journal", entry, want=201)
    refused(s, "POST", "journal", [{**entry, "photos": [], k: entry[k] + "x"} for k in ("title", "note", "group", "med")])
    refused(s, "POST", "journal", [{**entry, "photos": photos}])
    item = {"title": "x"}
    group = {"group": "g" * 80, "t": "2026-11-11", "items": [item] * 12}
    s.ask("editor", "POST", "journal/group", group, want=201)
    key = "settings/journal.groups"
    most = [{"name": "g" * 80, "symptoms": [f"s{n}" for n in range(12)]},
            *({"name": f"g{n}", "symptoms": ["x"] * 120} for n in range(19))]
    s.ask("editor", "PUT", key, {"value": most})
    refused(s, "PUT", key, [{"value": [{"name": "g" * 81, "symptoms": ["x"]}]}])


# ---------------------------------------------------------------- the person's day

def zones(s):
    """At 03:00 UTC, in New York: "today" is the server's day until the person has a time zone of their own, and a
    linked import's day is UTC's until then."""
    brought, = s.records(_claims())
    follow = {"text": "In three days", "in_n": 3, "in_unit": "days"}
    ask = {"to": "Made Clinic"}

    def save():
        s.ask("editor", "POST", "followups", follow, want=201)
        rid = s.ask("editor", "POST", "requests", ask, want=201)["id"]
        s.ask("editor", "PUT", f"requests/{rid}/import", {"import_id": brought})
    save()
    for zone in ("Asia/Tokyo", "America/Los_Angeles"):
        s.ask("editor", "PUT", "settings/dates.timeZone", {"value": zone})
        save()


# ---------------------------------------------------------------- as many as a profile keeps

def limits(s):
    """One of each that has a limit, copied to one short of it, then the last one it takes and one more."""
    s.records(_claims())
    claim = _claim_ids(s)[200]
    year = {"start": "2026-01-01", "deductible": 1, "oop": 2}
    s.ask("editor", "POST", "costs/plans", year, want=201)
    s.fill("cost_plans", 1, 98)
    s.ask("editor", "POST", "costs/plans", {**year, "start": "2027-06-01"}, want=201)
    s.ask("editor", "POST", "costs/plans", {**year, "start": "2029-06-01"}, want=400)
    appeal = {"claim": claim, "care": "after"}
    s.ask("editor", "POST", "appeals", appeal, want=201)
    s.fill("claim_appeals", 1, 498)
    s.ask("editor", "POST", "appeals", appeal, want=201)
    s.ask("editor", "POST", "appeals", appeal, want=400)
    s.ask("editor", "POST", "insurance", {"name": "Made Plan"}, want=201)
    s.fill("insurance_plans", 1, 8)
    s.ask("editor", "POST", "insurance", {"name": "The last"}, want=201)
    s.ask("editor", "POST", "insurance", {"name": "One more"}, want=409)
    _send(s, _png())
    s.fill("journal_photos", 1, 28)
    _send(s, _png())
    _send(s, _png(), want=409)
    # bills last: a saved change answers with all of them
    bill = {"service": "2026-10-01", "provider": "Made Clinic", "amount": 1}
    s.ask("editor", "POST", "costs/bills", bill, want=201)
    s.fill("cost_bills", 1, 1998)
    s.ask("editor", "POST", "costs/bills", bill, want=201)
    s.ask("editor", "POST", "costs/bills", bill, want=400)
