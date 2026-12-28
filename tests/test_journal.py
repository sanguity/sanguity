#!/usr/bin/env python3
"""The journal (server/journal.py, server/routes_journal.py, issue #49): notes, symptoms and side effects added,
changed and deleted; what can't be saved; roles and the CSRF check; the activity log (the kind, never the words);
encryption at rest; the entries in the records the page loads, kept when an import is undone; and in "Export
everything". And #161: symptom groups (the setting, and a group logged in one go), where on the body, a day's mood
and energy, and photos (checked by type, their metadata taken out, sealed, served to viewers only, with their entry
or not at all, in the export, and in a share link only when ticked). Fictional data only.

  python3 tests/test_journal.py
"""
import base64, io, json, os, re, shutil, struct, sys, tempfile, unittest, unittest.mock, zipfile, zlib

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TMP = tempfile.mkdtemp(prefix="sanguity-journal-test-")
BUILD = os.path.join(TMP, "build")
os.environ.update(SANGUITY_DATA=TMP, SANGUITY_RECORDS=os.path.join(TMP, "records"), SANGUITY_BUILD=BUILD,
                  SANGUITY_WATCH_FILE=os.path.join(TMP, "watch", "daily.json"), SANGUITY_LEGACY_WWW=os.path.join(TMP, "www"),
                  PASSWORD_MIN_LENGTH="12", SANGUITY_KEY_FILE=os.path.join(TMP, "keys", "data_key"),
                  SANGUITY_CORRECTIONS=os.path.join(TMP, "config", "corrections.json"))
for d in ("records", "keys", "build", "config"):
    os.makedirs(os.path.join(TMP, d))
sys.path.insert(0, ROOT)

from fastapi.testclient import TestClient   # noqa: E402

from server import accounts, config, crypto, db as dbm, export, journal, journal_photos, main, records   # noqa: E402
import logging   # noqa: E402

logging.getLogger("sanguity.security").setLevel(logging.ERROR)
H = {"X-Sanguity": "1"}
PW = {"robin": "harbour lantern pebble crow", "kim": "seventeen quiet orange kites", "lee": "maple tunnel brisk saddle"}

BUILT = {
    "built": "2026-11-01T00:00:00+00:00", "source": "fictional",
    "events": [
        {"id": 1, "t": "2026-02-10T09:15:00", "k": "visit", "title": "Outpatient visit", "sub": "Dr. Fictional"},
        {"id": 2, "t": "2026-03-01T08:00:00", "k": "med", "title": "Examplomab 10 mg", "sub": "Active"},
        {"id": 3, "t": "2026-04-02T08:00:00", "k": "rx", "title": "Fictorin 5 mg tablet", "sub": "Pharmacy fill"},
    ],
    "details": {"2": {"type": "med", "instructions": "Once daily", "status": "Active", "src": "Fictional clinic"}},
    "labs": [], "upcoming": [], "problems": [], "milestones": [], "costs": [],
}
SECRET = "Fictional throbbing behind the left eye"

# (#161) tiny fictional pictures, as a browser's canvas writes them (a pink patch with a red spot)
JPEG = base64.b64decode(
    "/9j/4AAQSkZJRgABAQAAAQABAAD/4gHYSUNDX1BST0ZJTEUAAQEAAAHIAAAAAAQwAABtbnRyUkdCIFhZWiAH4AABAAEAAAAAAABhY3NwAAAAAAAAAAAAAAAA"
    "AAAAAAAAAAAAAAAAAAAAAQAA9tYAAQAAAADTLQAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAlkZXNjAAAA8AAA"
    "ACRyWFlaAAABFAAAABRnWFlaAAABKAAAABRiWFlaAAABPAAAABR3dHB0AAABUAAAABRyVFJDAAABZAAAAChnVFJDAAABZAAAAChiVFJDAAABZAAAAChjcHJ0"
    "AAABjAAAADxtbHVjAAAAAAAAAAEAAAAMZW5VUwAAAAgAAAAcAHMAUgBHAEJYWVogAAAAAAAAb6IAADj1AAADkFhZWiAAAAAAAABimQAAt4UAABjaWFlaIAAA"
    "AAAAACSgAAAPhAAAts9YWVogAAAAAAAA9tYAAQAAAADTLXBhcmEAAAAAAAQAAAACZmYAAPKnAAANWQAAE9AAAApbAAAAAAAAAABtbHVjAAAAAAAAAAEAAAAM"
    "ZW5VUwAAACAAAAAcAEcAbwBvAGcAbABlACAASQBuAGMALgAgADIAMAAxADb/2wBDAA0JCgsKCA0LCgsODg0PEyAVExISEyccHhcgLikxMC4pLSwzOko+MzZG"
    "NywtQFdBRkxOUlNSMj5aYVpQYEpRUk//2wBDAQ4ODhMREyYVFSZPNS01T09PT09PT09PT09PT09PT09PT09PT09PT09PT09PT09PT09PT09PT09PT09PT09P"
    "T0//wAARCAAIAAwDASIAAhEBAxEB/8QAFQABAQAAAAAAAAAAAAAAAAAAAAX/xAAiEAABAgMJAAAAAAAAAAAAAAAAEhMBAxQCBREyQUJRYXH/xAAVAQEBAAAA"
    "AAAAAAAAAAAAAAAEBf/EABYRAQEBAAAAAAAAAAAAAAAAAAEAIv/aAAwDAQACEQMRAD8AqXrWvS6ZxGGznsoyls2HM6YK91ACVNcl/9k=")
PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAwAAAAICAYAAADN5B7xAAAAkUlEQVR4AZSNPQuCUBSGX6zhEkFbEURTzU1BY3t/oR/X0E+o3VFwctZJBD82QeQOinLOdI4i"
    "4oX38vLc89zjZL9PtyQOxGlqi9T1EX7/HOrExAiUUHgByihGay2HOrFJoUpy+cZ9yNQGnpi5lLA9HUbjQ6aE/eOG3eWMlTEc6sTkL0pYbwyOzzuu7xeHOjEp"
    "9AAAAP//+kSG+wAAAAZJREFUAwB8M1DV/aRUjAAAAABJRU5ErkJggg==")
WEBP = base64.b64decode(
    "UklGRjYCAABXRUJQVlA4WAoAAAAgAAAACwAABwAASUNDUMgBAAAAAAHIAAAAAAQwAABtbnRyUkdCIFhZWiAH4AABAAEAAAAAAABhY3NwAAAAAAAAAAAAAAAA"
    "AAAAAAAAAAAAAAAAAAAAAQAA9tYAAQAAAADTLQAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAlkZXNjAAAA8AAA"
    "ACRyWFlaAAABFAAAABRnWFlaAAABKAAAABRiWFlaAAABPAAAABR3dHB0AAABUAAAABRyVFJDAAABZAAAAChnVFJDAAABZAAAAChiVFJDAAABZAAAAChjcHJ0"
    "AAABjAAAADxtbHVjAAAAAAAAAAEAAAAMZW5VUwAAAAgAAAAcAHMAUgBHAEJYWVogAAAAAAAAb6IAADj1AAADkFhZWiAAAAAAAABimQAAt4UAABjaWFlaIAAA"
    "AAAAACSgAAAPhAAAts9YWVogAAAAAAAA9tYAAQAAAADTLXBhcmEAAAAAAAQAAAACZmYAAPKnAAANWQAAE9AAAApbAAAAAAAAAABtbHVjAAAAAAAAAAEAAAAM"
    "ZW5VUwAAACAAAAAcAEcAbwBvAGcAbABlACAASQBuAGMALgAgADIAMAAxADZWUDggSAAAADACAJ0BKgwACAACgEIlqAJ0ugACdohgoHgAAP7rhX9v7A06s3Qe"
    "Pe3qdvD4Av+i2I1jp2BeAu3+FsTU+/gu/7pYbzMSkAAAAA==")
MAKE, PLACE = b"FictionalPhone", b"GPS 51.5007N fictional"


def tiff_with(orientation=6):
    """EXIF (big-endian TIFF): orientation, a camera make, a time taken, and a GPS block with a fictional place."""
    entries = [(0x010F, 2, len(MAKE) + 1, None), (0x0112, 3, 1, orientation), (0x0132, 2, 20, None), (0x8825, 4, 1, None)]
    n = len(entries)
    data_at = 8 + 2 + 12 * n + 4
    blobs, out = b"", []
    for tag, typ, count, v in entries:
        if tag == 0x010F:
            out.append(struct.pack(">HHII", tag, typ, count, data_at + len(blobs))); blobs += MAKE + b"\0"
        elif tag == 0x0132:
            out.append(struct.pack(">HHII", tag, typ, count, data_at + len(blobs))); blobs += b"2026:04:03 08:15:00\0"
        elif tag == 0x0112:
            out.append(struct.pack(">HHIHH", tag, typ, count, v, 0))
        else:
            gps_at = data_at + len(blobs)
            out.append(struct.pack(">HHII", tag, typ, count, gps_at))
            blobs += struct.pack(">H", 1) + struct.pack(">HHII", 0x0001, 2, 2, 0x4E000000) + b"\0\0\0\0" + PLACE
    return b"MM\x00*" + struct.pack(">I", 8) + struct.pack(">H", n) + b"".join(out) + b"\0\0\0\0" + blobs


def jpeg_with_metadata():
    """The JPEG with EXIF (place, camera, time, turned on its side), XMP naming the place, a comment, and a second
    picture after its end, as phones append."""
    def seg(m, body):
        return b"\xff" + bytes([m]) + struct.pack(">H", len(body) + 2) + body
    xmp = seg(0xE1, b"http://ns.adobe.com/xap/1.0/\0<x:xmpmeta><exif:GPSLatitude>51,30N</exif:GPSLatitude>" + PLACE + b"</x:xmpmeta>")
    return JPEG[:20] + seg(0xE1, b"Exif\0\0" + tiff_with()) + xmp + seg(0xFE, b"Fictional comment " + MAKE) + JPEG[20:] + JPEG


def png_with_metadata():
    def chunk(typ, data):
        import zlib
        return struct.pack(">I", len(data)) + typ + data + struct.pack(">I", zlib.crc32(typ + data) & 0xFFFFFFFF)
    at = PNG.index(b"IDAT") - 4
    return PNG[:at] + chunk(b"tEXt", b"Comment\0" + PLACE) + chunk(b"eXIf", tiff_with(1)) + chunk(b"tIME", b"\x07\xea\x04\x03\x08\x0f\x00") + PNG[at:]


def webp_with_metadata():
    exif = tiff_with(1)
    body = WEBP[12:] + b"EXIF" + struct.pack("<I", len(exif)) + exif + (b"\0" if len(exif) & 1 else b"")
    vp8x = bytearray(body)
    vp8x[8] |= 0x08   # the header says there's EXIF
    body = b"WEBP" + bytes(vp8x)
    return b"RIFF" + struct.pack("<I", len(body)) + body


def client():
    return TestClient(main.app, base_url="http://testserver")


class Journal(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with open(os.path.join(BUILD, "data.json"), "w", encoding="utf-8") as f:
            json.dump(BUILT, f)
        cls.ctx = client().__enter__()
        db = dbm.connect()
        uids = {n: accounts.create(db, n, password=pw)[0] for n, pw in PW.items()}
        cls.pid = db.execute("SELECT id FROM profiles WHERE linked_build=1").fetchone()[0]
        for who, role in (("robin", "owner"), ("lee", "editor"), ("kim", "viewer")):
            db.execute("INSERT INTO memberships(user_id, profile_id, role) VALUES(?, ?, ?)", (uids[who], cls.pid, role))
        db.close()
        cls.robin, cls.kim, cls.lee = (cls.login(n) for n in ("robin", "kim", "lee"))

    @classmethod
    def tearDownClass(cls):
        cls.ctx.__exit__(None, None, None)
        shutil.rmtree(TMP, True)

    @staticmethod
    def login(name):
        c = client()
        r = c.post("/api/login", json={"username": name, "password": PW[name]}, headers=H)
        assert r.status_code == 200, r.text
        return c

    def setUp(self):
        db = dbm.connect()
        db.execute("DELETE FROM journal")
        db.execute("DELETE FROM journal_photos")
        db.execute("DELETE FROM journal_spots")
        db.execute("DELETE FROM settings WHERE key='journal.groups'")
        records._bump(db, self.pid)
        db.close()

    def url(self, rest=""):
        return f"/api/profiles/{self.pid}/journal{rest}"

    def add(self, c=None, status=201, **entry):
        r = (c or self.robin).post(self.url(), json=entry, headers=H)
        self.assertEqual(r.status_code, status, r.text)
        return r.json()

    def data(self, c=None):
        r = (c or self.robin).get(f"/api/profiles/{self.pid}/data")
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def test_add_change_delete(self):
        sid = self.add(kind="symptom", t="2026-04-03", title="Headache", severity=6, note=SECRET)["id"]
        nid = self.add(kind="note", t="2026-04-04T21:30", note="Slept badly, fictional")["id"]
        fid = self.add(kind="side_effect", t="2026-04-05T08:00", title="Nausea", severity=3, med="Fictorin 5 mg tablet")["id"]
        listed = self.robin.get(self.url()).json()
        self.assertEqual(listed["medications"], ["Examplomab 10 mg", "Fictorin 5 mg tablet"])
        got = {e["id"]: e for e in listed["entries"]}
        self.assertEqual([e["id"] for e in listed["entries"]], [sid, nid, fid], "oldest first, by date")
        self.assertEqual({k: got[sid][k] for k in ("kind", "t", "title", "severity", "note", "med", "by")},
                         {"kind": "symptom", "t": "2026-04-03", "title": "Headache", "severity": 6, "note": SECRET, "med": None, "by": "robin"})
        self.assertEqual((got[nid]["kind"], got[nid]["severity"], got[nid]["t"]), ("note", None, "2026-04-04T21:30"))
        self.assertEqual(got[fid]["med"], "Fictorin 5 mg tablet")

        r = self.lee.put(self.url(f"/{sid}"), json={"kind": "symptom", "t": "2026-04-03T07:00", "title": "Headache", "severity": 8}, headers=H)
        self.assertEqual(r.status_code, 200, r.text)
        e = {x["id"]: x for x in self.robin.get(self.url()).json()["entries"]}[sid]
        self.assertEqual((e["severity"], e["t"], e["note"], e["by"], e["changed_by"]), (8, "2026-04-03T07:00", "", "robin", "lee"))
        self.assertTrue(e["changed"])

        self.assertEqual(self.robin.delete(self.url(f"/{nid}"), headers=H).status_code, 200)
        self.assertEqual(self.robin.delete(self.url(f"/{nid}"), headers=H).status_code, 404)
        self.assertEqual(self.robin.put(self.url(f"/{nid}"), json={"kind": "note", "t": "2026-04-04", "note": "x"}, headers=H).status_code, 404)
        self.assertEqual([x["id"] for x in self.robin.get(self.url()).json()["entries"]], [sid, fid])

    def test_replies_carry_what_changed(self):
        """#271: each change's reply has the entries it changed as the records list them, so the page updates in place"""
        j = self.add(kind="symptom", t="2026-04-03", title="Headache", severity=6, where=["head"])
        listed = lambda: {e["id"]: e for e in self.data()["journal"]}
        self.assertEqual(j["journal"], [listed()[j["id"]]])
        r = self.lee.put(self.url(f"/{j['id']}"), json={"kind": "symptom", "t": "2026-04-03T07:00", "title": "Headache", "severity": 8}, headers=H)
        self.assertEqual(r.json()["journal"], [listed()[j["id"]]])
        self.assertEqual(r.json()["journal"][0]["changed_by"], "lee")
        r = self.robin.delete(self.url(f"/{j['id']}"), headers=H)
        self.assertEqual(r.json(), {"ok": True, "removed": [j["id"]]})

    def test_replies_say_the_records_revision(self):
        """#405: each change's reply says the records' revision after it, as the page's data does, so the offline copy
        can follow the change"""
        rev = lambda: self.robin.get(f"/api/profiles/{self.pid}/data").headers["X-Records-Rev"]
        before = rev()
        r = self.robin.post(self.url(), json={"kind": "note", "t": "2026-04-03", "note": "Fictional"}, headers=H)
        self.assertEqual(r.headers["X-Records-Rev"], rev())
        self.assertNotEqual(r.headers["X-Records-Rev"], before)
        jid = r.json()["id"]
        for change in (lambda: self.robin.post(self.url("/group"), json={"group": "Fictional", "t": "2026-04-03", "items": [{"title": "Cough", "severity": 2}]}, headers=H),
                       lambda: self.robin.put(self.url(f"/{jid}"), json={"kind": "note", "t": "2026-04-04", "note": "Fictional, changed"}, headers=H),
                       lambda: self.robin.delete(self.url(f"/{jid}"), headers=H)):
            r = change()
            self.assertIn(r.status_code, (200, 201), r.text)
            self.assertEqual(r.headers["X-Records-Rev"], rev())

    def test_a_group_far_over_its_limit_is_counted_first(self):
        """Refused for its length before its symptoms are read (the first is no text); one with repeats is still taken."""
        group = lambda *syms: [{"name": "Fictional day", "symptoms": list(syms)}]   # noqa: E731
        with self.assertRaisesRegex(journal.JournalError, "at most 12 symptoms"):
            journal.check_groups(group(5, *["Headache"] * 120))
        self.assertEqual(journal.check_groups(group(*["Headache"] * 24)), group("Headache"))
        with self.assertRaisesRegex(journal.JournalError, "at most 12 symptoms"):
            journal.check_groups(group(*(f"Symptom {i}" for i in range(13))))

    def test_a_journal_with_nothing_imported(self):
        """#472: a profile with journal entries but no records has its journal as its records' data (no records but
        the journal), so the records page shows it and the palette finds it; with none, it has no records yet (204)"""
        r = self.robin.post("/api/profiles", json={"name": "Journal only, fictional"}, headers=H)
        self.assertEqual(r.status_code, 200, r.text)
        pid = r.json()["id"]
        data = lambda: self.robin.get(f"/api/profiles/{pid}/data")
        self.assertEqual(data().status_code, 204)
        r = self.robin.post(f"/api/profiles/{pid}/journal", json={"kind": "note", "t": "2026-04-03", "note": "Fictional"}, headers=H)
        self.assertEqual(r.status_code, 201, r.text)
        got = data()
        self.assertEqual(got.status_code, 200, got.text)
        self.assertEqual(got.headers["X-Records-Rev"], r.headers["X-Records-Rev"])
        d = got.json()
        self.assertEqual((d["events"], d["labs"], d["imports"], [e["note"] for e in d["journal"]]), ([], [], {}, ["Fictional"]))
        self.assertEqual(d["labNames"], {}, "no labs, none of Sanguity's names for them (#1332)")
        self.assertEqual(self.kim.get(f"/api/profiles/{pid}/data").status_code, 404)   # still only for its members
        self.robin.delete(f"/api/profiles/{pid}/journal/{r.json()['id']}", headers=H)
        self.assertEqual(data().status_code, 204)

    def test_a_watch_with_nothing_imported(self):
        """#477: a profile with a phone connected and nothing imported, no journal either, has the same data (no
        records, no entries), so the records page opens on Body and activity rather than "no records yet"; while the
        phone has sent nothing, it has no records yet (204)"""
        r = self.robin.post("/api/profiles", json={"name": "Watch only, fictional"}, headers=H)
        self.assertEqual(r.status_code, 200, r.text)
        pid = r.json()["id"]
        wf = os.path.join(TMP, "watch477", "daily.json")
        db = dbm.connect()
        db.execute("UPDATE profiles SET watch_file=? WHERE id=?", (wf, pid))
        db.close()
        data = lambda: self.robin.get(f"/api/profiles/{pid}/data")
        self.assertEqual(data().status_code, 204)   # connected, nothing sent yet
        os.makedirs(os.path.dirname(wf), exist_ok=True)
        with open(wf, "w") as f:
            json.dump({"metrics": [{"key": "steps", "name": "Steps", "unit": "steps", "group": "activity", "pts": [["2026-04-03", 5000]]}]}, f)
        got = data()
        self.assertEqual(got.status_code, 200, got.text)
        d = got.json()
        self.assertEqual((d["events"], d["labs"], d["imports"], d["journal"]), ([], [], {}, []))
        self.assertEqual(self.robin.get(f"/api/profiles/{pid}/watch").status_code, 200)
        self.assertEqual(self.kim.get(f"/api/profiles/{pid}/data").status_code, 404)   # still only for its members
        os.remove(wf)
        self.assertEqual(data().status_code, 204)

    def test_a_symptom_can_be_left_unrated(self):
        """(#1362) The slider left alone sends no severity: saved with none, read back as none (not 5)."""
        j = self.add(kind="symptom", t="2026-04-03", title="Cough")
        got = {e["id"]: e for e in self.data()["journal"]}
        self.assertEqual((got[j["id"]]["kind"], got[j["id"]]["severity"]), ("symptom", None))

    def test_what_cant_be_saved(self):
        bad = [
            {"kind": "mood", "t": "2026-04-03", "note": "x"},
            {"kind": "note", "t": "2026-04-03", "note": "   "},                                       # empty note
            {"kind": "note", "t": "2026-04-03", "note": "x", "severity": 4},                         # notes aren't rated
            {"kind": "symptom", "t": "2026-04-03", "title": "Cough", "severity": 5.5},                # not a whole number
            {"kind": "symptom", "t": "2026-04-03", "title": "Cough", "severity": True},               # not a number: not saved as 1
            {"kind": "symptom", "t": "2026-04-03", "title": "Cough", "severity": "7"},                # a string: not saved as 7
            {"kind": "symptom", "t": "2026-04-03", "title": "Cough", "severity": 11},
            {"kind": "symptom", "t": "2026-04-03", "title": "Cough", "severity": -1},
            {"kind": "symptom", "t": "2026-04-03", "severity": 2},                                   # what was it?
            {"kind": "symptom", "t": "03/04/2026", "title": "Cough", "severity": 2},
            {"kind": "symptom", "t": "2026-02-30", "title": "Cough", "severity": 2},
            {"kind": "side_effect", "t": "2026-04-03", "title": "Rash", "severity": 2, "med": "Not in the records"},
            {"kind": "note", "t": "2026-04-03", "note": "x" * 5001},
            {"kind": "note", "t": "2207-11-20", "note": "a year typed wrong"},                         # more than a year ahead (#479)
        ]
        for b in bad:
            r = self.robin.post(self.url(), json=b, headers=H)
            self.assertIn(r.status_code, (400, 422), b)
        self.assertEqual(self.robin.get(self.url()).json()["entries"], [])

    def test_roles_csrf_and_activity(self):
        jid = self.add(c=self.lee, kind="symptom", t="2026-04-03", title="Fatigue", severity=4, note=SECRET)["id"]   # editors may
        self.assertEqual(self.kim.get(self.url()).status_code, 200, "viewers read")
        self.assertEqual([e["title"] for e in self.data(self.kim)["journal"]], ["Fatigue"])
        self.add(c=self.kim, status=403, kind="note", t="2026-04-03", note="x")
        self.assertEqual(self.kim.put(self.url(f"/{jid}"), json={"kind": "note", "t": "2026-04-03", "note": "x"}, headers=H).status_code, 403)
        self.assertEqual(self.kim.delete(self.url(f"/{jid}"), headers=H).status_code, 403)
        self.assertEqual(self.robin.post(self.url(), json={"kind": "note", "t": "2026-04-03", "note": "x"}).status_code, 403, "CSRF: no X-Sanguity")
        self.assertEqual(self.robin.delete(self.url(f"/{jid}")).status_code, 403)
        self.assertEqual(client().get(self.url()).status_code, 401)
        self.assertEqual(self.robin.put(self.url(f"/{jid}"), json={"kind": "symptom", "t": "2026-04-03", "title": "Fatigue", "severity": 5}, headers=H).status_code, 200)
        self.assertEqual(self.robin.delete(self.url(f"/{jid}"), headers=H).status_code, 200)
        log = self.robin.get(f"/api/profiles/{self.pid}/activity?action=journal").json()
        entries = log["entries"] if isinstance(log, dict) else log
        self.assertEqual([(e["actor"], e["detail"]) for e in entries][:3],
                         [("robin", {"action": "delete", "kind": "symptom"}), ("robin", {"action": "change", "kind": "symptom"}),
                          ("lee", {"action": "add", "kind": "symptom"})])
        self.assertNotIn("Fatigue", json.dumps(entries))

    def test_encrypted_at_rest(self):
        self.add(kind="side_effect", t="2026-04-05", title="Fictional tingling", severity=7, note=SECRET, med="Examplomab 10 mg")
        db = dbm.connect()
        rows = db.execute("SELECT * FROM journal").fetchall()
        db.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        db.close()
        self.assertEqual(len(rows), 1)
        self.assertTrue(rows[0]["body"].startswith(crypto.FIELD))
        raw = json.dumps([tuple(r) for r in rows])
        for plain in (SECRET, "Fictional tingling", "Examplomab", "side_effect", "2026-04-05"):
            self.assertNotIn(plain, raw)
        for path in (config.DB_PATH, config.DB_PATH + "-wal"):
            if os.path.exists(path):
                with open(path, "rb") as f:
                    blob = f.read()
                self.assertNotIn(SECRET.encode(), blob, path)
                self.assertNotIn(b"Fictional tingling", blob, path)

    def test_in_the_records_and_kept_through_undo(self):
        self.add(kind="symptom", t="2026-04-03", title="Headache", severity=6)
        d = self.data()
        self.assertEqual([(e["kind"], e["title"], e["severity"]) for e in d["journal"]], [("symptom", "Headache", 6)])
        self.assertEqual(len(d["events"]), len(BUILT["events"]), "entries are their own list, not events")
        # an import added and undone: the journal stays
        db = dbm.connect()
        with dbm.transaction(db):
            iid = records.store(db, self.pid, {"events": [{"id": "a", "t": "2026-05-01T10:00:00", "k": "visit", "title": "Video visit",
                                                           "key": "fhir:Encounter/fict-9"}], "details": {}, "labs": [], "costs": []},
                                "upload", fmt="fhir")
        db.close()
        self.assertEqual(len(self.data()["events"]), len(BUILT["events"]) + 1)
        db = dbm.connect()
        with dbm.transaction(db):
            records.drop(db, self.pid, [iid])
        db.close()
        self.assertEqual([e["title"] for e in self.data()["journal"]], ["Headache"])
        # a stored import never takes a journal list in (an export's data.json has one)
        db = dbm.connect()
        with dbm.transaction(db):
            iid = records.store(db, self.pid, {"events": [], "journal": [{"kind": "note", "t": "2026-01-01", "note": "from a file"}]}, "upload")
            records.drop(db, self.pid, [iid])
        db.close()
        self.assertEqual(len(self.data()["journal"]), 1)

    def test_direction_controls_are_left_out(self):   # #1818
        """Journal text typed with a right-to-left override (or another direction control) is kept without it, so the
        page shows it as typed: an entry's title, note, medication and group, an entry changed, a group logged in one go,
        the symptom groups setting, a photo's description and its spot's name (named on an entry, or renamed), and an
        entry put back from Export everything. Right-to-left letters themselves are kept."""
        o = "\u202e"
        self.put_groups([{"name": f"Mig{o}raine 1818", "symptoms": [f"Head{o}ache", "\u2066Nausea\u2069"]}])
        self.assertEqual(self.robin.get(f"/api/profiles/{self.pid}/settings").json()["journal"]["groups"],
                         [{"name": "Migraine 1818", "symptoms": ["Headache", "Nausea"]}])
        sent = self.photo(JPEG)
        jid = self.add(kind="side_effect", t="2026-04-03", title=f"Rash{o} hsar", severity=4, note=f"Itchy{o} \u200fyhcti",
                       med=f"Fictorin{o} 5 mg tablet", group=f"Mig{o}raine 1818",
                       photos=[{"id": sent["id"], "alt": f"Patch{o} 1818", "spot": f"Left{o} forearm"}])["id"]
        nid = self.add(kind="note", t="2026-04-04", note="ملاحظة\u061c 1818 \u05d4\u05e2\u05e8\u05d4")["id"]
        self.add(status=400, kind="note", t="2026-04-05", note=o + "\u2066")   # only controls: nothing written
        got = {e["id"]: e for e in self.robin.get(self.url()).json()["entries"]}
        self.assertEqual({k: got[jid][k] for k in ("title", "note", "med", "group")},
                         {"title": "Rash hsar", "note": "Itchy yhcti", "med": "Fictorin 5 mg tablet", "group": "Migraine 1818"})
        self.assertEqual((got[jid]["photos"][0]["alt"], got[jid]["photos"][0]["spot"]["name"]), ("Patch 1818", "Left forearm"))
        self.assertEqual(got[nid]["note"], "ملاحظة 1818 \u05d4\u05e2\u05e8\u05d4", "right-to-left letters kept")
        # changed, and a group logged in one go
        r = self.lee.put(self.url(f"/{nid}"), json={"kind": "note", "t": "2026-04-04", "title": f"Day{o} 1818", "note": f"Better{o} now"}, headers=H)
        self.assertEqual(r.status_code, 200, r.text)
        r = self.lee.post(f"/api/profiles/{self.pid}/journal/group", headers=H,
                          json={"group": f"Mig{o}raine 1818", "t": "2026-04-06", "note": f"Dark{o} room", "items": [{"title": f"Head{o}ache", "severity": 5}]})
        self.assertEqual(r.status_code, 201, r.text)
        sid = got[jid]["photos"][0]["spot"]["id"]
        r = self.lee.put(f"/api/profiles/{self.pid}/journal/spots/{sid}", json={"name": f"Fore{o}arm 1818"}, headers=H)
        self.assertEqual(r.status_code, 200, r.text)
        got = self.robin.get(self.url()).json()["entries"]
        said = json.dumps(got, ensure_ascii=False)
        self.assertNotRegex(said, "[\u061c\u200e\u200f\u202a-\u202e\u2066-\u2069]")
        self.assertEqual([(e["title"], e["note"]) for e in got if e["t"] >= "2026-04-04"],
                         [("Day 1818", "Better now"), ("Headache", "Dark room")])
        self.assertIn("Forearm 1818", said)
        # put back from Export everything: one written with the controls (a hand-made or older data.json) is kept without them
        db = dbm.connect()
        try:
            with dbm.transaction(db):
                n = export.restore(db, self.pid, {"journal": [
                    {"kind": "symptom", "t": "2026-04-07", "title": f"Cough{o} 1818", "severity": 2, "note": f"Dry{o} hguoc", "med": f"Example{o}mab",
                     "by": "robin", "at": "2026-04-07T08:00:00",
                     "photos": [{"file": "journal/photos/1.jpg", "alt": f"Throat{o} 1818", "spot": {"name": f"Thr{o}oat"}}]}]},
                    lambda f: JPEG, [])
        finally:
            db.close()
        self.assertEqual(n["journal"], 1)
        back = next(e for e in self.robin.get(self.url()).json()["entries"] if e["t"] == "2026-04-07")
        self.assertEqual((back["title"], back["note"], back["med"], back["photos"][0]["alt"], back["photos"][0]["spot"]["name"]),
                         ("Cough 1818", "Dry hguoc", "Examplemab", "Throat 1818", "Throat"))

    def test_a_medication_whose_title_has_a_direction_control(self):   # #1818, review
        """An imported medication whose title holds a direction control (U+200F) is still picked for a side effect: the
        entry keeps the title without it. One linked to it before #1818 (stored with the control) saves again, and a
        group of only direction controls is no group."""
        db = dbm.connect()
        with dbm.transaction(db):
            iid = records.store(db, self.pid, {"events": [{"id": "m", "t": "2026-03-05T08:00:00", "k": "med", "title": "Rtlomab\u200f 1818",
                                                           "key": "fhir:MedicationRequest/fict-1818"}], "details": {}, "labs": [], "costs": []},
                                "upload", fmt="fhir")
        db.close()
        self.addCleanup(lambda: (lambda d: (records.drop(d, self.pid, [iid]), d.close()))(dbm.connect()))
        self.assertIn("Rtlomab\u200f 1818", self.robin.get(self.url()).json()["medications"])
        for sent in ("Rtlomab\u200f 1818", "Rtlomab 1818"):
            j = self.add(kind="side_effect", t="2026-04-03", title="Nausea", severity=2, med=sent)
            self.assertEqual(j["journal"][0]["med"], "Rtlomab 1818", sent)
        self.add(status=400, kind="side_effect", t="2026-04-03", title="Nausea", severity=2, med="Rtlomab 18")
        # linked before #1818, the control kept: saved again as it is
        db = dbm.connect()
        with dbm.transaction(db):
            old = journal.add(db, self.pid, {"id": None, "username": "robin"}, {"kind": "side_effect", "t": "2026-04-04", "title": "Rash",
                                                                                "severity": 1, "note": "", "med": "Rtlomab\u200f 1818"})
        db.close()
        r = self.lee.put(self.url(f"/{old}"), json={"kind": "side_effect", "t": "2026-04-04", "title": "Rash", "severity": 3,
                                                    "med": "Rtlomab\u200f 1818"}, headers=H)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["journal"][0]["med"], "Rtlomab 1818")
        g = f"/api/profiles/{self.pid}/journal/group"
        r = self.robin.post(g, json={"group": "\u202e\u2066", "t": "2026-04-05", "items": [{"title": "Headache", "severity": 2}]}, headers=H)
        self.assertEqual((r.status_code, r.json()["detail"]), (400, "Say which group this is."))

    def test_in_export(self):
        self.add(kind="symptom", t="2026-04-03", title="Headache", severity=6, note=SECRET)
        self.add(kind="note", t="2026-04-04", note="Fictional note for the export")
        r = self.lee.get(f"/api/profiles/{self.pid}/export")
        self.assertEqual(r.status_code, 200)
        with zipfile.ZipFile(io.BytesIO(r.content)) as z:
            data = json.loads(z.read("data.json"))
            readme = z.read("README.txt").decode()
        self.assertEqual([(e["kind"], e.get("title"), e["note"]) for e in data["journal"]],
                         [("symptom", "Headache", SECRET), ("note", "", "Fictional note for the export")])
        self.assertIn('"journal": 2 entries', readme)
        self.assertEqual(self.kim.get(f"/api/profiles/{self.pid}/export").status_code, 403)

    def test_medication_kept_after_its_import_goes(self):
        db = dbm.connect()
        with dbm.transaction(db):
            iid = records.store(db, self.pid, {"events": [{"id": "m", "t": "2026-06-01T08:00:00", "k": "med", "title": "Fictazole 2 mg",
                                                           "key": "fhir:MedicationRequest/fict-1"}]}, "upload", fmt="fhir")
        db.close()
        jid = self.add(kind="side_effect", t="2026-06-02", title="Dizziness", severity=2, med="Fictazole 2 mg")["id"]
        db = dbm.connect()
        with dbm.transaction(db):
            records.drop(db, self.pid, [iid])
        db.close()
        self.assertNotIn("Fictazole 2 mg", self.robin.get(self.url()).json()["medications"])
        ok = {"kind": "side_effect", "t": "2026-06-02", "title": "Dizziness", "severity": 4, "med": "Fictazole 2 mg"}
        self.assertEqual(self.robin.put(self.url(f"/{jid}"), json=ok, headers=H).status_code, 200, "its own link is kept")
        self.add(status=400, **ok)   # but a new entry can't link to it

    def test_profile_deleted_takes_its_journal(self):
        db = dbm.connect()
        pid = db.execute("INSERT INTO profiles(name, created) VALUES('Temp (fictional)', 1)").lastrowid
        uid = db.execute("SELECT id FROM users WHERE username='robin'").fetchone()[0]
        db.execute("INSERT INTO memberships(user_id, profile_id, role) VALUES(?, ?, 'owner')", (uid, pid))
        db.execute("INSERT INTO journal(profile_id, body, created_name, created) VALUES(?, ?, 'robin', 1)", (pid, crypto.enc("{}")))
        db.execute("DELETE FROM profiles WHERE id=?", (pid,))
        self.assertEqual(db.execute("SELECT COUNT(*) FROM journal WHERE profile_id=?", (pid,)).fetchone()[0], 0)
        db.close()

    # ---------------------------------------------------------------- #161

    def test_where_on_the_body(self):
        jid = self.add(kind="symptom", t="2026-04-03", title="Aching", severity=5, where=["r-knee", "lower-back", "r-knee"])["id"]
        e = {x["id"]: x for x in self.robin.get(self.url()).json()["entries"]}[jid]
        self.assertEqual(e["where"], ["lower-back", "r-knee"], "once each, in the outline's order")
        for bad in ({"where": ["elbow-ish"]}, {"where": "r-knee"}, {"where": list(journal.REGIONS)[:13]}, {"where": [3]}):
            r = self.robin.post(self.url(), json={"kind": "symptom", "t": "2026-04-03", "title": "Aching", "severity": 5, **bad}, headers=H)
            self.assertIn(r.status_code, (400, 422), bad)
        self.add(status=400, kind="note", t="2026-04-03", note="x", where=["head"])   # only a symptom or side effect
        self.add(kind="side_effect", t="2026-04-04", title="Rash", severity=3, where=["l-forearm"])
        self.assertEqual(len(journal.REGIONS), 44)
        self.assertEqual(journal.REGIONS["r-forearm-back"], "Back of the right forearm and elbow")

    def test_regions_are_the_ones_the_page_draws(self):
        with open(os.path.join(ROOT, "www", "js", "journal-body.js"), encoding="utf-8") as f:
            js = f.read()
        table = js[js.index("const JB_REGIONS = ["):]
        drawn = re.findall(r'\["([a-z-]+)",\s*"(?:f|b)"', table[:table.index("\n];")])
        self.assertEqual(sorted(drawn), sorted(journal.REGIONS), "every region drawn once, and only those")

    def test_mood_and_energy(self):
        mid = self.add(kind="mood", t="2026-04-03", mood=7, energy=4, note="Fictional good day")["id"]
        self.add(kind="mood", t="2026-04-04", energy=2)
        got = {e["t"]: e for e in self.robin.get(self.url()).json()["entries"]}
        self.assertEqual({k: got["2026-04-03"][k] for k in ("kind", "mood", "energy", "note", "severity", "title")},
                         {"kind": "mood", "mood": 7, "energy": 4, "note": "Fictional good day", "severity": None, "title": ""})
        self.assertEqual((got["2026-04-04"]["mood"], got["2026-04-04"]["energy"]), (None, 2))
        for bad in ({"t": "2026-04-05"}, {"t": "2026-04-05", "mood": 11}, {"t": "2026-04-05", "mood": True},
                    {"t": "2026-04-05T08:00", "mood": 5}, {"t": "2026-04-05", "mood": 5, "severity": 3},
                    {"t": "2026-04-05", "mood": 5, "title": "x"}, {"t": "2026-04-05", "mood": 5, "where": ["head"]}):
            r = self.robin.post(self.url(), json={"kind": "mood", **bad}, headers=H)
            self.assertIn(r.status_code, (400, 422), bad)
        r = self.add(status=400, kind="mood", t="2026-04-03", mood=2)
        self.assertIn("already", r["detail"], "one a day")
        self.add(status=400, kind="symptom", t="2026-04-05", title="Cough", severity=2, mood=3)
        r = self.robin.put(self.url(f"/{mid}"), json={"kind": "mood", "t": "2026-04-03", "mood": 8}, headers=H)
        self.assertEqual(r.status_code, 200, "its own day is fine")
        log = self.robin.get(f"/api/profiles/{self.pid}/activity?action=journal").json()
        entries = log["entries"] if isinstance(log, dict) else log
        self.assertEqual(entries[0]["detail"], {"action": "change", "kind": "mood"})

    def test_two_moods_for_one_day_sent_at_once_save_one(self):   # #925
        """Two moods for the same day sent at the same moment (a double tap, two people): each request's check that the
        day has no mood yet is held until the other's has run too, or for 2 seconds. One is saved, the other refused,
        and the one saved can be changed; the same for a note changed into that day's mood while another is added."""
        import threading
        real = journal.check

        def race(*sends):
            both = threading.Barrier(len(sends), timeout=2)

            def held(*a, **k):
                out = real(*a, **k)
                try:
                    both.wait()   # with the check outside the write, both pass it before either saves
                except threading.BrokenBarrierError:
                    pass          # inside it, the other is waiting for the write lock
                return out
            got = [None] * len(sends)

            def go(i, send):
                got[i] = send().status_code
            with unittest.mock.patch.object(journal, "check", held):
                ts = [threading.Thread(target=go, args=(i, send)) for i, send in enumerate(sends)]
                [t.start() for t in ts]
                [t.join(30) for t in ts]
            return sorted(got)

        def moods(day):
            return [e for e in self.robin.get(self.url()).json()["entries"] if e["kind"] == "mood" and e["t"] == day]

        mood = lambda c, m: lambda: c.post(self.url(), json={"kind": "mood", "t": "2026-04-06", "mood": m}, headers=H)
        self.assertEqual(race(mood(self.robin, 6), mood(self.lee, 3)), [201, 400])
        kept = moods("2026-04-06")
        self.assertEqual(len(kept), 1, "one mood a day")
        r = self.robin.put(self.url(f"/{kept[0]['id']}"), json={"kind": "mood", "t": "2026-04-06", "mood": 7}, headers=H)
        self.assertEqual(r.status_code, 200, "the one saved can be changed")

        nid = self.add(kind="note", t="2026-04-07", note="Fictional note")["id"]
        to_mood = lambda: self.robin.put(self.url(f"/{nid}"), json={"kind": "mood", "t": "2026-04-07", "mood": 5}, headers=H)
        add = lambda: self.lee.post(self.url(), json={"kind": "mood", "t": "2026-04-07", "mood": 4}, headers=H)
        self.assertIn(race(to_mood, add), ([200, 400], [201, 400]), "whichever comes first is saved, the other refused")
        self.assertEqual(len(moods("2026-04-07")), 1, "one mood a day")

        db = dbm.connect()   # two moods of one day saved at once before #925: each can still be changed
        robin = dict(db.execute("SELECT id, username FROM users WHERE username='robin'").fetchone())
        two = [journal.add(db, self.pid, robin, {"kind": "mood", "t": "2026-04-08", "mood": m, "energy": None, "note": ""})
               for m in (6, 3)]
        db.close()
        for jid in two:
            r = self.robin.put(self.url(f"/{jid}"), json={"kind": "mood", "t": "2026-04-08", "mood": 5}, headers=H)
            self.assertEqual(r.status_code, 200, r.text)
        r = self.robin.put(self.url(f"/{nid}"), json={"kind": "mood", "t": "2026-04-08", "mood": 5}, headers=H)
        self.assertEqual(r.status_code, 400, "another entry can't become that day's mood")

    def put_groups(self, groups, c=None, status=200):
        r = (c or self.robin).put(f"/api/profiles/{self.pid}/settings/journal.groups", json={"value": groups}, headers=H)
        self.assertEqual(r.status_code, status, r.text)
        return r

    def test_symptom_groups(self):
        self.put_groups([{"name": " Migraine  day ", "symptoms": ["Headache", "Nausea", "headache", "Light sensitivity", " "]}])
        got = self.robin.get(f"/api/profiles/{self.pid}/settings").json()["journal"]["groups"]
        self.assertEqual(got, [{"name": "Migraine day", "symptoms": ["Headache", "Nausea", "Light sensitivity"]}])
        self.assertEqual(self.kim.get(f"/api/profiles/{self.pid}/settings").json()["journal"]["groups"], got, "viewers see them")
        self.put_groups([], c=self.kim, status=403)
        for bad in ([{"name": "A", "symptoms": []}], [{"name": "", "symptoms": ["x"]}], [{"name": "A", "symptoms": ["x"]}, {"name": "a", "symptoms": ["y"]}],
                    [{"name": "A", "symptoms": [f"s{i}" for i in range(13)]}], "Migraine", [{"name": "A" * 81, "symptoms": ["x"]}]):
            self.put_groups(bad, status=400)
        db = dbm.connect()
        row = db.execute("SELECT value, sealed FROM settings WHERE key='journal.groups'").fetchone()
        db.close()
        self.assertTrue(row["sealed"].startswith(crypto.FIELD) and row["value"] is None and "Nausea" not in row["sealed"], "sealed at rest")
        # logged in one go: a symptom each, with its own severity, place and the group's name; all or nothing
        g = f"/api/profiles/{self.pid}/journal/group"
        body = {"group": "Migraine day", "t": "2026-04-03T07:30", "note": "Fictional, after a long screen day",
                "items": [{"title": "Headache", "severity": 7, "where": ["head"]}, {"title": "Nausea", "severity": 3}, {"title": "Light sensitivity", "severity": 5}]}
        bad = {**body, "items": body["items"][:2] + [{"title": "Light sensitivity", "severity": 12}]}
        self.assertEqual(self.robin.post(g, json=bad, headers=H).status_code, 400)
        self.assertEqual(self.robin.get(self.url()).json()["entries"], [], "nothing saved when one can't be")
        self.assertEqual(self.kim.post(g, json=body, headers=H).status_code, 403)
        self.assertEqual(self.robin.post(g, json=body).status_code, 403, "CSRF")
        r = self.lee.post(g, json=body, headers=H)
        self.assertEqual(r.status_code, 201, r.text)
        self.assertEqual(len(r.json()["ids"]), 3)
        self.assertEqual(r.json()["journal"], self.robin.get(self.url()).json()["entries"], "the reply has the entries it added (#271)")
        got = [(e["kind"], e["title"], e["severity"], e.get("where"), e["group"], e["t"], e["note"]) for e in self.robin.get(self.url()).json()["entries"]]
        self.assertEqual(got, [("symptom", "Headache", 7, ["head"], "Migraine day", "2026-04-03T07:30", body["note"]),
                               ("symptom", "Nausea", 3, None, "Migraine day", "2026-04-03T07:30", body["note"]),
                               ("symptom", "Light sensitivity", 5, None, "Migraine day", "2026-04-03T07:30", body["note"])])
        self.put_groups([])   # the entries keep the name they were logged with
        self.assertEqual({e["group"] for e in self.robin.get(self.url()).json()["entries"]}, {"Migraine day"})
        for b in ({**body, "items": []}, {**body, "group": " "}, {**body, "items": ["Headache"]}):
            self.assertEqual(self.robin.post(g, json=b, headers=H).status_code, 400, b)
        # (#1362) a symptom of the group unrated (its slider not moved) is saved with no severity; a symptom that isn't
        # one is refused saying what it lacks, not a severity, which is optional now
        r = self.lee.post(g, json={**body, "t": "2026-04-04", "items": [{"title": "Nausea", "severity": None}]}, headers=H)
        self.assertEqual(r.status_code, 201, r.text)
        self.assertEqual([e["severity"] for e in self.robin.get(self.url()).json()["entries"] if e["t"] == "2026-04-04"], [None])
        said = self.robin.post(g, json={**body, "items": ["Headache"]}, headers=H).json()["detail"]
        self.assertNotIn("severity", said)

    def photo(self, data, c=None, status=201):
        r = (c or self.robin).put(f"/api/profiles/{self.pid}/journal/photos", content=data, headers={**H, "Content-Type": "application/octet-stream"})
        self.assertEqual(r.status_code, status, r.text)
        return r.json()

    def test_photo_metadata_taken_out(self):
        clean, kind, removed = journal_photos.strip(jpeg_with_metadata())
        self.assertEqual((kind, removed), ("jpeg", ["location", "camera", "time", "other"]))
        for gone in (MAKE, PLACE, b"GPS", b"ns.adobe.com", b"Fictional comment", b"2026:04:03"):
            self.assertNotIn(gone, clean)
        self.assertEqual(clean.count(b"\xff\xd9"), 1, "nothing after the picture's end")
        self.assertTrue(clean.startswith(b"\xff\xd8") and clean.endswith(b"\xff\xd9"))
        self.assertIn(b"ICC_PROFILE", clean, "the colour profile stays")
        self.assertIn(JPEG[JPEG.index(b"\xff\xda"):], clean, "the picture itself, byte for byte")
        at = clean.index(b"Exif\0\0")
        self.assertEqual(journal_photos._exif_found(clean[at + 6:at + 6 + 26]), ({"other"}, 6), "only which way up it is")
        self.assertEqual(journal_photos.strip(JPEG)[2], [], "a picture with nothing to take out")
        self.assertNotIn(b"Exif", journal_photos.strip(JPEG)[0])

        clean, kind, removed = journal_photos.strip(png_with_metadata())
        self.assertEqual((kind, removed), ("png", ["location", "camera", "time", "other"]))
        self.assertEqual(clean, PNG, "exactly the picture as the canvas wrote it")
        clean, kind, removed = journal_photos.strip(webp_with_metadata())
        self.assertEqual((kind, set(removed)), ("webp", {"location", "camera", "time", "other"}))
        self.assertNotIn(MAKE, clean)
        self.assertEqual(clean[20] & 0x0C, 0, "the header no longer says EXIF or XMP")
        self.assertEqual(struct.unpack("<I", clean[4:8])[0], len(clean) - 8)
        self.assertEqual(clean, WEBP)

        for bad, word in ((b"GIF89a" + b"\0" * 20, "GIF"), (b"\0\0\0\x18ftypheic" + b"\0" * 20, "HEIC"), (b"%PDF-1.7 fictional", "JPEG, PNG or WebP"),
                          (JPEG[:200], "JPEG, PNG or WebP"), (PNG[:40], "JPEG, PNG or WebP"), (WEBP[:30], "JPEG, PNG or WebP"),
                          (b"<svg xmlns='http://www.w3.org/2000/svg'/>", "JPEG, PNG or WebP")):
            with self.assertRaises(journal_photos.PhotoError) as x:
                journal_photos.strip(bad)
            self.assertIn(word, str(x.exception), bad[:12])

    def test_a_picture_in_more_blocks_than_a_picture_has_is_refused(self):
        """Blocks are held while a picture is taken apart: a picture made of very many empty blocks is refused; ones as
        real writers make them pass."""
        sof = b"\xff\xc0" + struct.pack(">HBHHB", 11, 8, 9, 9, 1) + b"\x01\x11\x00"
        scan = b"\xff\xda" + struct.pack(">HB", 8, 1) + b"\x01\x00\x00\x3f\x00\x12\x34\xff\xd9"
        crc = lambda t, d: struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d))
        ihdr = crc(b"IHDR", struct.pack(">IIBBBBB", 1, 1, 8, 0, 0, 0, 0))
        real_idat = zlib.compress(b"\x00\x80")
        empty = {"jpeg": b"\xff\xd8" + sof + b"\xff\xdb\x00\x02" * 1_000_000 + scan,
                 "png": b"\x89PNG\r\n\x1a\n" + ihdr + crc(b"IDAT", b"") * 1_000_000 + crc(b"IDAT", real_idat) + crc(b"IEND", b""),
                 "webp": None}
        chunks = b"".join(b"JUNK" + struct.pack("<I", 0) for _ in range(1_000_000))
        vp8l = b"VP8L" + struct.pack("<I", 5) + b"\x2f\x00\x00\x00\x00" + b"\x00"
        body = b"WEBP" + chunks + vp8l
        empty["webp"] = b"RIFF" + struct.pack("<I", len(body)) + body
        for kind, data in empty.items():
            with self.assertRaises(journal_photos.PhotoError, msg=kind):
                journal_photos.strip(data)
        many_real = b"\x89PNG\r\n\x1a\n" + ihdr + b"".join(crc(b"IDAT", b"") for _ in range(20000)) + crc(b"IDAT", real_idat) + crc(b"IEND", b"")
        self.assertEqual(journal_photos.strip(many_real)[1], "png", "a PNG written in thousands of chunks")
        self.assertEqual(journal_photos.strip(JPEG)[1], "jpeg")

    def test_a_scan_of_nothing_but_fill_bytes_is_refused_without_a_long_wait(self):
        import time
        sof = b"\xff\xc0" + struct.pack(">HBHHB", 11, 8, 9, 9, 1) + b"\x01\x11\x00"
        scan = b"\xff\xda" + struct.pack(">HB", 8, 1) + b"\x01\x00\x00\x3f\x00"
        data = b"\xff\xd8" + sof + scan + b"\xff" * (25 * 1024 ** 2)
        began = time.monotonic()
        with self.assertRaises(journal_photos.PhotoError):
            journal_photos.strip(data)
        self.assertLess(time.monotonic() - began, 1.5)

    def test_photo_jfif_jfxx_thumbnails_taken_out(self):
        # (#1559) a thumbnail in the JFIF header, or a JFXX block (which holds one), is the picture before a crop: the
        # JFIF header is written back with a 0 x 0 thumbnail, a JFXX block dropped, and "other" says so
        def seg(m, body):
            return b"\xff" + bytes([m]) + struct.pack(">H", len(body) + 2) + body
        thumb = bytes(range(48)) * 2   # a fictional 4 x 8 thumbnail, 3 bytes a pixel
        head = b"JFIF\0\x01\x02\x00\x00\x48\x00\x48"
        with_thumb = JPEG[:2] + seg(0xE0, head + b"\x04\x08" + thumb) + JPEG[20:]
        clean, kind, removed = journal_photos.strip(with_thumb)
        self.assertEqual((kind, removed), ("jpeg", ["other"]))
        self.assertNotIn(thumb, clean)
        self.assertEqual(clean[:20], JPEG[:2] + seg(0xE0, head + b"\x00\x00"), "the JFIF header, its thumbnail 0 x 0")
        self.assertEqual(clean, journal_photos.strip(JPEG[:2] + seg(0xE0, head + b"\x00\x00") + JPEG[20:])[0])
        jfxx = seg(0xE0, b"JFXX\0\x13" + b"\xff\xd8" + thumb + b"\xff\xd9")   # a JPEG thumbnail in a JFXX block
        clean, kind, removed = journal_photos.strip(JPEG[:20] + jfxx + JPEG[20:])
        self.assertEqual((kind, removed), ("jpeg", ["other"]))
        self.assertNotIn(b"JFXX", clean)
        self.assertNotIn(thumb, clean)
        self.assertEqual(clean, journal_photos.strip(JPEG)[0], "the picture otherwise as sent")
        self.assertEqual(journal_photos.strip(JPEG)[2], [], "a JFIF header with no thumbnail: nothing taken out")

    def test_photo_jfif_short_or_with_more_after(self):
        # (#1559) a JFIF block too short to be its header is dropped; bytes after a 0 x 0 thumbnail are taken out too
        def seg(m, body):
            return b"\xff" + bytes([m]) + struct.pack(">H", len(body) + 2) + body
        head = b"JFIF\0\x01\x02\x00\x00\x48\x00\x48"
        clean, kind, removed = journal_photos.strip(JPEG[:2] + seg(0xE0, head[:10]) + JPEG[20:])
        self.assertEqual((kind, removed), ("jpeg", ["other"]))
        self.assertEqual(clean, journal_photos.strip(JPEG[:2] + JPEG[20:])[0], "no JFIF block left")
        after = b"Fictional bytes after the header"
        clean, kind, removed = journal_photos.strip(JPEG[:2] + seg(0xE0, head + b"\x00\x00" + after) + JPEG[20:])
        self.assertEqual((kind, removed), ("jpeg", ["other"]))
        self.assertNotIn(after, clean)
        self.assertEqual(clean[:20], JPEG[:2] + seg(0xE0, head + b"\x00\x00"))

    def test_photos(self):
        sent = self.photo(jpeg_with_metadata())
        self.assertEqual((sent["type"], sent["removed"][0]), ("jpeg", "where it was taken (GPS location)"))
        url = f"/api/profiles/{self.pid}/journal/photos/{sent['id']}"
        self.assertEqual(self.robin.get(url).status_code, 404, "not shown until an entry lists it")
        # stored sealed, under a random name; nothing about it in the database but its type and size
        db = dbm.connect()
        row = dict(db.execute("SELECT * FROM journal_photos WHERE id=?", (sent["id"],)).fetchone())
        db.close()
        path = os.path.join(config.DATA_DIR, "profiles", str(self.pid), "journal", row["file"])
        with open(path, "rb") as f:
            raw = f.read()
        self.assertTrue(crypto.file_is_encrypted(path))
        self.assertNotIn(JPEG[-60:], raw)
        self.assertRegex(row["file"], r"^[0-9a-f]{32}\.img$")
        self.assertEqual((row["entry_id"], row["type"]), (None, "jpeg"))
        # roles: editors send, viewers only see
        self.photo(PNG, c=self.kim, status=403)
        r = self.robin.put(f"/api/profiles/{self.pid}/journal/photos", content=PNG)
        self.assertEqual(r.status_code, 403, "CSRF")
        self.assertEqual(self.photo(b"GIF89a fictional", status=400)["detail"], "A GIF isn't kept as a photo: attach a JPEG, PNG or WebP picture.")
        with unittest.mock.patch.object(journal_photos, "max_bytes", lambda: 500):
            self.assertIn("too big", self.photo(JPEG, status=413)["detail"])
        alt = "Fictional red patch on the left forearm"
        jid = self.add(kind="symptom", t="2026-04-03", title="Rash", severity=4, where=["l-forearm"],
                       photos=[{"id": sent["id"], "alt": alt}])["id"]
        e = self.robin.get(self.url()).json()["entries"][0]
        self.assertEqual(e["photos"], [{"id": sent["id"], "alt": alt, "type": "jpeg", "bytes": row["bytes"]}])
        r = self.kim.get(url)
        self.assertEqual((r.status_code, r.headers["content-type"]), (200, "image/jpeg"), "a viewer sees it")
        self.assertEqual(r.content, journal_photos.strip(jpeg_with_metadata())[0])
        self.assertIn("default-src 'none'", r.headers["content-security-policy"])
        self.assertEqual(r.headers["x-content-type-options"], "nosniff")
        self.assertTrue(r.headers["content-disposition"].startswith("inline"))
        self.assertEqual(client().get(url).status_code, 401)
        db = dbm.connect()
        stranger = accounts.create(db, "ada", password="a stranger to every record")[0]
        db.close()
        ada = client()
        ada.post("/api/login", json={"username": "ada", "password": "a stranger to every record"}, headers=H)
        self.assertIn(ada.get(url).status_code, (403, 404))
        self.assertTrue(stranger)
        # a photo belongs to one entry
        self.add(status=400, kind="note", t="2026-04-04", note="x", photos=[{"id": sent["id"]}])
        self.add(status=400, kind="note", t="2026-04-04", note="x", photos=[{"id": 99999}])
        self.add(status=400, kind="mood", t="2026-04-04", mood=3, photos=[{"id": self.photo(PNG)["id"]}])
        many = [{"id": self.photo(PNG)["id"]} for _ in range(7)]
        self.add(status=400, kind="note", t="2026-04-04", note="x", photos=many)
        # kept when an import is undone
        db = dbm.connect()
        with dbm.transaction(db):
            iid = records.store(db, self.pid, {"events": [{"id": "a", "t": "2026-05-01T10:00:00", "k": "visit", "title": "Video visit"}]}, "upload")
        with dbm.transaction(db):
            records.drop(db, self.pid, [iid])
        db.close()
        self.assertEqual(self.kim.get(url).status_code, 200)
        # changed without it: the photo goes
        two = self.photo(WEBP)
        r = self.robin.put(self.url(f"/{jid}"), json={"kind": "symptom", "t": "2026-04-03", "title": "Rash", "severity": 4,
                                                      "photos": [{"id": two["id"], "alt": ""}]}, headers=H)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(self.kim.get(url).status_code, 404)
        self.assertFalse(os.path.exists(path), "its file is removed")
        self.assertEqual(self.kim.get(f"/api/profiles/{self.pid}/journal/photos/{two['id']}").headers["content-type"], "image/webp")
        # deleted with its entry
        db = dbm.connect()
        file2 = db.execute("SELECT file FROM journal_photos WHERE id=?", (two["id"],)).fetchone()["file"]
        db.close()
        self.assertEqual(self.robin.delete(self.url(f"/{jid}"), headers=H).status_code, 200)
        self.assertFalse(os.path.exists(os.path.join(config.DATA_DIR, "profiles", str(self.pid), "journal", file2)))
        db = dbm.connect()
        self.assertIsNone(db.execute("SELECT 1 FROM journal_photos WHERE id=?", (two["id"],)).fetchone())
        # a pending photo left a day is swept away the next time one is sent
        db.execute("UPDATE journal_photos SET created=created-? WHERE entry_id IS NULL", (journal_photos.PENDING_SECONDS + 5,))
        left = db.execute("SELECT COUNT(*) FROM journal_photos WHERE entry_id IS NULL").fetchone()[0]
        db.close()
        self.assertGreater(left, 0)
        self.photo(PNG)
        db = dbm.connect()
        self.assertEqual(db.execute("SELECT COUNT(*) FROM journal_photos WHERE entry_id IS NULL").fetchone()[0], 1)
        db.close()

    def file_of(self, photo_id):
        db = dbm.connect()
        try:
            r = db.execute("SELECT file FROM journal_photos WHERE id=?", (photo_id,)).fetchone()
            return os.path.join(journal_photos.folder(self.pid), r["file"]) if r else None
        finally:
            db.close()

    def test_an_entry_with_photos_doesnt_become_a_mood(self):
        """#1201: Edit, Mood, Save sent the entry as a mood with no photos, and the server's attach() deleted its photos,
        their files, and the spot whose only photo it was, with no word ("Saved."). A mood has no photos, so an entry
        that has some isn't made one: refused, saying why, with its photos and spot kept; once its photos are removed
        (each said "deleted once the entry is saved") it can be."""
        sent = self.photo(JPEG)
        jid = self.add(kind="note", t="2026-04-03", note="Fictional look", photos=[{"id": sent["id"], "alt": "", "spot": "Left forearm mole"}])["id"]
        r = self.robin.put(self.url(f"/{jid}"), json={"kind": "mood", "t": "2026-04-03", "mood": 5, "energy": None, "note": "Fictional look"}, headers=H)
        self.assertEqual(r.status_code, 400, r.text)
        self.assertIn("photo", r.json()["detail"])
        e = next(x for x in self.robin.get(self.url()).json()["entries"] if x["id"] == jid)
        self.assertEqual((e["kind"], [p["id"] for p in e["photos"]], e["photos"][0]["spot"]["name"]), ("note", [sent["id"]], "Left forearm mole"))
        self.assertEqual(self.robin.get(self.url(f"/photos/{sent['id']}")).status_code, 200, "its file kept")
        db = dbm.connect()
        try:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM journal_spots WHERE profile_id=?", (self.pid,)).fetchone()[0], 1, "and its spot")
        finally:
            db.close()
        # its photo removed first (the page says it's deleted once saved): then it's a mood
        self.assertEqual(self.robin.put(self.url(f"/{jid}"), json={"kind": "note", "t": "2026-04-03", "note": "Fictional look", "photos": []}, headers=H).status_code, 200)
        r = self.robin.put(self.url(f"/{jid}"), json={"kind": "mood", "t": "2026-04-03", "mood": 5, "energy": None, "note": "Fictional look"}, headers=H)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["journal"][0]["kind"], "mood")

    def test_spots(self):   # #1139: one spot over time
        def entry(t, spot, note=""):
            sent = self.photo(JPEG)
            return sent["id"], self.add(kind="symptom", t=t, title="Mole", severity=0, note=note,
                                          photos=[{"id": sent["id"], "alt": "", **({"spot": spot} if spot is not None else {})}])["id"]
        a, ja = entry("2026-01-05", "Left forearm mole", "Fictional first look")
        b, jb = entry("2026-03-05", "  left   FOREARM mole ")   # an earlier spot, in any letter case
        c, jc = entry("2026-04-05", "Back of the neck")
        d, jd = entry("2026-05-05", None)
        spot = lambda: {p["id"]: p.get("spot") for e in self.robin.get(self.url()).json()["entries"] for p in e.get("photos", [])}
        got = spot()
        self.assertEqual(got[a], got[b])
        self.assertEqual(got[a]["name"], "Left forearm mole", "the first name it was given")
        self.assertEqual((got[c]["name"], got[d]), ("Back of the neck", None))
        mole, neck = got[a]["id"], got[c]["id"]
        self.assertEqual(self.kim.get(f"/api/profiles/{self.pid}/data").json()["journal"][0]["photos"][0]["spot"],
                         {"id": mole, "name": "Left forearm mole"}, "in the records a viewer reads")
        # kept with the photo, its name encrypted; never in the entry's body
        db = dbm.connect()
        self.assertTrue(db.execute("SELECT name FROM journal_spots WHERE id=?", (mole,)).fetchone()[0].startswith(crypto.FIELD))
        self.assertNotIn("spot", journal.get(db, self.pid, ja)["photos"][0])
        db.close()
        self.add(status=400, kind="note", t="2026-04-04", note="x", photos=[{"id": self.photo(JPEG)["id"], "spot": "x" * 81}])
        # renamed: never to another's name
        sp = f"/api/profiles/{self.pid}/journal/spots"
        r = self.lee.put(f"{sp}/{mole}", json={"name": "Mole, left forearm"}, headers=H)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(sorted(e["id"] for e in r.json()["journal"]), [ja, jb], "the reply carries the entries it changed")
        self.assertEqual(spot()[b]["name"], "Mole, left forearm")
        r = self.lee.put(f"{sp}/{mole}", json={"name": "back of the NECK"}, headers=H)
        self.assertEqual(r.status_code, 409)
        self.assertIn("merge", r.json()["detail"])
        self.assertEqual(self.lee.put(f"{sp}/{mole}", json={"name": " "}, headers=H).status_code, 400)
        # roles and CSRF
        self.assertEqual(self.kim.put(f"{sp}/{mole}", json={"name": "x"}, headers=H).status_code, 403)
        self.assertEqual(self.lee.put(f"{sp}/{mole}", json={"name": "x"}).status_code, 403)
        self.assertEqual(self.kim.post(f"{sp}/{neck}/merge", json={"into": mole}, headers=H).status_code, 403)
        self.assertEqual(self.kim.delete(f"{sp}/photos/{a}", headers=H).status_code, 403)
        # merged: every photo of one is the other's, which keeps its name; the one merged goes
        self.assertEqual(self.lee.post(f"{sp}/{neck}/merge", json={"into": neck}, headers=H).status_code, 400)
        r = self.lee.post(f"{sp}/{neck}/merge", json={"into": mole}, headers=H)
        self.assertEqual((r.status_code, [e["id"] for e in r.json()["journal"]]), (200, [jc]))
        got = spot()
        self.assertEqual({got[x]["id"] for x in (a, b, c)}, {mole})
        self.assertEqual(self.lee.post(f"{sp}/{neck}/merge", json={"into": mole}, headers=H).status_code, 404, "gone")
        self.assertEqual(self.lee.put(f"{sp}/{neck}", json={"name": "x"}, headers=H).status_code, 404)
        # untagged: the photo stays with its entry, off the spot
        r = self.lee.delete(f"{sp}/photos/{c}", headers=H)
        self.assertEqual((r.status_code, [e["id"] for e in r.json()["journal"]]), (200, [jc]))
        got = spot()
        self.assertEqual((got[c], got[a]["id"]), (None, mole))
        self.assertEqual(self.lee.delete(f"{sp}/photos/{c}", headers=H).status_code, 404, "not of a spot any more")
        self.assertEqual(self.lee.delete(f"{sp}/photos/{d}", headers=H).status_code, 404)
        # an entry saved again without the spot takes its photo off it; a spot no photo is of goes
        self.assertEqual(self.robin.put(self.url(f"/{jb}"), json={"kind": "symptom", "t": "2026-03-05", "title": "Mole", "severity": 0,
                                                              "photos": [{"id": b, "alt": ""}]}, headers=H).status_code, 200)
        self.assertEqual(self.robin.delete(self.url(f"/{ja}"), headers=H).status_code, 200)
        db = dbm.connect()
        self.assertEqual(db.execute("SELECT COUNT(*) FROM journal_spots WHERE profile_id=?", (self.pid,)).fetchone()[0], 0)
        db.close()
        # the activity log says what was done, never the spot's name
        log = self.robin.get(f"/api/profiles/{self.pid}/activity?action=journal").json()
        log = log["entries"] if isinstance(log, dict) else log
        acts = [e["detail"].get("action") for e in log]
        self.assertTrue({"spot.rename", "spot.merge", "spot.untag"} <= set(acts), acts)
        self.assertNotIn("forearm", json.dumps(log))

    def test_a_delete_from_a_page_read_before_is_refused(self):
        """A delete carries the entry's version as the page read it: one changed since is kept, and said so"""
        jid = self.add(kind="note", t="2026-11-20T09:00", note="Before")["id"]
        entry = lambda: {e["id"]: e for e in self.robin.get(self.url()).json()["entries"]}.get(jid)   # noqa: E731
        was = entry()["rev"]
        r = self.robin.put(self.url(f"/{jid}"), json={"kind": "note", "t": "2026-11-20T09:00", "note": "Before, and what was added", "was": was}, headers=H)
        self.assertEqual(r.status_code, 200, r.text)
        r = self.lee.delete(self.url(f"/{jid}?was={was}"), headers=H)
        self.assertEqual(r.status_code, 409, r.text)
        self.assertIn("isn't deleted", r.json()["detail"])
        self.assertEqual(entry()["note"], "Before, and what was added")
        r = self.lee.delete(self.url(f"/{jid}?was={entry()['rev']}"), headers=H)
        self.assertEqual((r.status_code, entry()), (200, None), r.text)
        self.assertEqual(self.lee.delete(self.url(f"/{jid}?was={was}"), headers=H).status_code, 404, "gone already")

    def test_a_page_read_before_never_deletes_a_photo_added_since(self):   # #1206
        """A change carries the entry's version as the page read it (was); one from a page read before a photo was added,
        a spot named or the words changed elsewhere is refused (409) and deletes nothing, photo, file or spot"""
        a = self.photo(JPEG)["id"]
        jid = self.add(kind="symptom", t="2026-11-20T09:00", title="Rash", severity=3, note="left forearm",
                       photos=[{"id": a, "alt": "day 1"}])["id"]
        entry = lambda: {e["id"]: e for e in self.robin.get(self.url()).json()["entries"]}[jid]
        stale = entry()   # read by both pages here
        self.assertRegex(stale["rev"], r"^[0-9a-f]{20}$")
        self.assertEqual(stale["rev"], {e["id"]: e for e in self.data()["journal"]}[jid]["rev"], "the records list it too")
        form = lambda e, **kw: {"kind": e["kind"], "t": e["t"], "title": e["title"], "severity": e["severity"], "note": e["note"],
                                "photos": [{"id": p["id"], "alt": p["alt"], **({"spot": p["spot"]["name"]} if p.get("spot") else {})}
                                           for p in e.get("photos", [])], "was": e["rev"], **kw}
        b = self.photo(PNG)["id"]
        body = form(stale)
        body["photos"].append({"id": b, "alt": "day 3", "spot": "Left forearm mole"})
        r = self.robin.put(self.url(f"/{jid}"), json=body, headers=H)
        self.assertEqual(r.status_code, 200, r.text)
        fresh = r.json()["journal"][0]
        self.assertNotEqual(fresh["rev"], stale["rev"], "a photo added is another version")
        # the other page, read before, changes the note only
        r = self.lee.put(self.url(f"/{jid}"), json=form(stale, note="left forearm, itchy"), headers=H)
        self.assertEqual(r.status_code, 409, r.text)
        self.assertIn("changed since this page read it", r.json()["detail"])
        self.assertEqual(self.robin.get(f"/api/profiles/{self.pid}/journal/photos/{b}").status_code, 200, "the new photo kept")
        now = entry()
        self.assertEqual(([p["id"] for p in now["photos"]], now["note"], now["photos"][1]["spot"]["name"]),
                         ([a, b], "left forearm", "Left forearm mole"))
        db = dbm.connect()
        self.assertEqual(db.execute("SELECT COUNT(*) FROM journal_spots WHERE profile_id=?", (self.pid,)).fetchone()[0], 1)
        files = os.listdir(os.path.join(config.DATA_DIR, "profiles", str(self.pid), "journal"))
        db.close()
        self.assertEqual(len([f for f in files if f.endswith(".img")]), 2)
        # read again, the same change saves; a spot renamed elsewhere since is another version too
        r = self.lee.put(self.url(f"/{jid}"), json=form(now, note="left forearm, itchy"), headers=H)
        self.assertEqual(r.status_code, 200, r.text)
        read = r.json()["journal"][0]
        sid = read["photos"][1]["spot"]["id"]
        self.assertEqual(self.robin.put(f"/api/profiles/{self.pid}/journal/spots/{sid}", json={"name": "Mole, left forearm"}, headers=H).status_code, 200)
        self.assertEqual(self.lee.put(self.url(f"/{jid}"), json=form(read, note="x"), headers=H).status_code, 409)
        self.assertEqual(entry()["photos"][1]["spot"]["name"], "Mole, left forearm", "not named back by a stale page")
        # a mood's change too
        mid = self.add(kind="mood", t="2026-11-21", mood=5)["id"]
        mood = {e["id"]: e for e in self.robin.get(self.url()).json()["entries"]}[mid]
        self.assertEqual(self.robin.put(self.url(f"/{mid}"), json={"kind": "mood", "t": "2026-11-21", "mood": 6, "was": mood["rev"]}, headers=H).status_code, 200)
        self.assertEqual(self.lee.put(self.url(f"/{mid}"), json={"kind": "mood", "t": "2026-11-21", "mood": 2, "was": mood["rev"]}, headers=H).status_code, 409)

    def test_spots_in_export(self):   # #1139: carried by name, tagged again when the export is loaded
        sent = [self.photo(JPEG)["id"] for _ in range(3)]
        for i, (t, spot) in enumerate((("2026-01-05", "Left forearm mole"), ("2026-03-05", "Left forearm mole"), ("2026-04-05", None))):
            self.add(kind="note", t=t, note=f"Fictional look {i}", photos=[{"id": sent[i], "alt": "", **({"spot": spot} if spot else {})}])
        r = self.lee.get(f"/api/profiles/{self.pid}/export")
        with zipfile.ZipFile(io.BytesIO(r.content)) as z:
            data = json.loads(z.read("data.json"))
        self.assertEqual([(e["photos"][0].get("spot") or {}).get("name") for e in data["journal"]], ["Left forearm mole"] * 2 + [None])
        tmp = os.path.join(TMP, "export-spots.zip")
        with open(tmp, "wb") as f:
            f.write(r.content)
        db = dbm.connect()
        pid2 = db.execute("INSERT INTO profiles(name, created) VALUES('Spots loaded (fictional)', 1)").lastrowid
        export.import_archive(db, pid2, tmp)
        back = [e["photos"][0].get("spot") for e in journal.listing(db, pid2)]
        self.assertEqual(back[0], back[1])
        self.assertEqual((back[0]["name"], back[2]), ("Left forearm mole", None))
        self.assertEqual(list(journal_photos.spots(db, pid2).values()), ["Left forearm mole"])
        db.close()

    def test_photos_left_behind_go_at_start_up(self):   # #591
        """A photo sent for an entry never saved is gone a day later even if no other is sent: the app starts by sweeping
        them, and a file no photo names (left by a stop at the wrong moment) with them. One sent today stays."""
        old, new = self.photo(PNG)["id"], self.photo(PNG)["id"]
        old_file, new_file = self.file_of(old), self.file_of(new)
        stray = os.path.join(journal_photos.folder(self.pid), "0" * 32 + ".img")
        with open(stray, "wb") as f:
            f.write(b"left by a stop")
        db = dbm.connect()
        db.execute("UPDATE journal_photos SET created=created-? WHERE id=?", (journal_photos.PENDING_SECONDS + 5, old))
        db.close()
        type(self).ctx.__exit__(None, None, None)
        type(self).ctx = client().__enter__()
        self.assertIsNone(self.file_of(old))
        self.assertFalse(os.path.exists(old_file))
        self.assertFalse(os.path.exists(stray))
        self.assertTrue(os.path.exists(new_file))
        self.assertEqual(self.file_of(new), new_file)

    def test_a_save_that_fails_keeps_its_photos(self):   # #591
        """A photo's file is removed only once the change that takes it away is saved: a save that fails after the
        photos were matched up leaves the entry's photo whole."""
        first = self.photo(PNG)["id"]
        jid = self.add(kind="note", t="2026-04-04", note="Fictional", photos=[{"id": first}])["id"]
        path, second = self.file_of(first), self.photo(WEBP)["id"]
        change = {"kind": "note", "t": "2026-04-04", "note": "Fictional", "photos": [{"id": second}]}
        from server import activity

        def fails(*a, **k):
            raise OSError("disk trouble, made up for the test")
        quiet = TestClient(main.app, base_url="http://testserver", raise_server_exceptions=False)
        quiet.cookies = self.robin.cookies
        with unittest.mock.patch.object(activity, "log", fails):
            for step in ("change", "delete"):
                r = quiet.put(self.url(f"/{jid}"), json=change, headers=H) if step == "change" else quiet.delete(self.url(f"/{jid}"), headers=H)
                self.assertEqual(r.status_code, 500, step)
                self.assertTrue(os.path.exists(path), step)
                self.assertEqual(self.kim.get(f"/api/profiles/{self.pid}/journal/photos/{first}").status_code, 200, step)
        self.assertEqual(self.robin.put(self.url(f"/{jid}"), json=change, headers=H).status_code, 200)
        self.assertFalse(os.path.exists(path))   # saved: gone

    def test_photos_in_export_and_share_links(self):
        sent = self.photo(jpeg_with_metadata())
        self.add(kind="symptom", t="2026-04-03", title="Rash", severity=4, where=["l-forearm"], photos=[{"id": sent["id"], "alt": "Fictional patch"}])
        self.add(kind="mood", t="2026-04-03", mood=6, energy=3)
        r = self.lee.get(f"/api/profiles/{self.pid}/export")
        self.assertEqual(r.status_code, 200)
        with zipfile.ZipFile(io.BytesIO(r.content)) as z:
            data = json.loads(z.read("data.json"))
            name = f"journal/photos/{sent['id']}.jpg"
            self.assertEqual(z.read(name), journal_photos.strip(jpeg_with_metadata())[0])
            readme = z.read("README.txt").decode()
        photo = next(e for e in data["journal"] if e["kind"] == "symptom")["photos"][0]
        self.assertEqual((photo["file"], photo["alt"]), (name, "Fictional patch"))
        self.assertIn("journal/photos/    the photos attached to journal entries: 1", readme)
        # loading the export again brings the journal back with its photos (#589)
        tmp = os.path.join(TMP, "export.zip")
        with open(tmp, "wb") as f:
            f.write(r.content)
        db = dbm.connect()
        pid2 = db.execute("INSERT INTO profiles(name, created) VALUES('Loaded (fictional)', 1)").lastrowid
        export.import_archive(db, pid2, tmp)
        back = journal.listing(db, pid2)
        self.assertEqual(sorted(e["kind"] for e in back), ["mood", "symptom"])
        photo = next(e for e in back if e["kind"] == "symptom")["photos"][0]
        self.assertEqual(photo["alt"], "Fictional patch")
        self.assertEqual(journal_photos.get(db, pid2, photo["id"])[0], journal_photos.strip(jpeg_with_metadata())[0])
        db.close()
        # share links: offered once there are photos, never shown unless ticked, and only with the journal
        links = f"/api/profiles/{self.pid}/links"
        offered = [s["id"] for s in self.robin.get(links).json()["sections"]]
        self.assertEqual(offered[offered.index("journal"):offered.index("journal") + 2], ["journal", "journal_photos"])
        self.assertEqual(self.robin.post(links, json={"sections": ["journal_photos"], "hours": 2}, headers=H).status_code, 400)
        def view(sections, **extra):
            token = self.robin.post(links, json={"sections": sections, "hours": 2}, headers=H).json()["path"].split("#")[1]
            return token, client().post("/api/share/view", json={"token": token, **extra}, headers=H)
        token, r = view(["journal"])
        j = r.json()["journal"]
        rash = next(e for e in j if e["kind"] == "symptom")
        self.assertEqual(rash["where"], ["Left forearm"])
        self.assertNotIn("photos", rash)
        self.assertNotIn("Fictional patch", r.text)
        self.assertEqual(next(e for e in j if e["kind"] == "mood")["mood"], 6)
        r = client().post("/api/share/view", json={"token": token, "photo": sent["id"]}, headers=H)
        self.assertEqual((r.status_code, r.text), (404, "Not found.\n"), "not ticked: not served")
        token, r = view(["journal", "journal_photos"])
        self.assertEqual(next(e for e in r.json()["journal"] if e["kind"] == "symptom")["photos"], [{"id": sent["id"], "alt": "Fictional patch"}])
        r = client().post("/api/share/view", json={"token": token, "photo": sent["id"]}, headers=H)
        self.assertEqual((r.status_code, r.headers["content-type"]), (200, "image/jpeg"))
        self.assertNotIn(MAKE, r.content)
        self.assertEqual(client().post("/api/share/view", json={"token": token, "photo": sent["id"] + 1000}, headers=H).status_code, 404)
        out = self.robin.post(links, json={"sections": ["journal", "journal_photos"], "hours": 2, "from": "2026-05-01"}, headers=H).json()
        r = client().post("/api/share/view", json={"token": out["path"].split("#")[1], "photo": sent["id"]}, headers=H)
        self.assertEqual(r.status_code, 404, "outside the link's dates")


# the page's globals journal.js's form reaches, stubbed over pagejs's NODES: api answers the journal's list with NOW and keeps what's sent (SENT)
FORM_PAGE = """
  var BODY = null, SAID = null, SENT = [], NOW = null, N = 0, DAY = 864e5, ME = null, EV = [], MEDS = [], CFG = {}, byId = new Map(),
    LEGEND_HAS = {}, sgLeaving = false, $ = () => ({closest: () => null}), PROFILE = {id: 1, name: "Robin"}, plainText = s => String(s), uidNext = () => "u" + ++N, isoDay = () => "2026-05-02", zParse = t => Date.parse(t), fmtD = t => new Date(t).toISOString().slice(0, 10),
    fmtDT = t => new Date(t).toISOString().slice(0, 16), medKeyOf = s => s, jSpotNames = () => [], jBodyPicker = v => ({node: node("div", {}, []), get: () => v}), jbSay = v => v.join(", "), jbLabel = v => v,
    drawerHeld = () => false, drawerHead = () => (BODY = node("div", {}, [])), showDrawer = () => {}, drawerForget = () => {}, drawerChangedNow = () => {}, drawerBusy = () => () => {}, drawerNow = () => 0,
    drawerSaved = () => false, recordless = () => false, announce = () => {}, storePut = () => {}, sayIn = (m, t) => { SAID = t; },
    api = async (p, o) => { if (o) SENT.push(JSON.parse(o.body)); return {ok: true, status: 200, json: async () => ({entries: [NOW]})}; };
  document.querySelector = () => null;"""
FORM = """
  const field = n => BODY.all(c => typeof c.id === "string" && c.id.startsWith("j-" + n + "-u"))[0], form = () => BODY.querySelector("form"),
    button = t => BODY.all(c => c.tag === "button" && c.textContent === t)[0], said = x => typeof x === "string" ? x : x.textContent + x.children.map(said).join(" "),
    settle = async () => { for (let i = 0; i < 50; i++) await null; }, type = (n, v) => { field(n).value = v; field(n).fire("input"); };
  const again = async (was, now, change) => { NOW = now; journalForm(was, {}, () => {}); change();   // (its Save answered 409)
    const read = api; api = async (p, o) => o ? {ok: false, status: 409, json: async () => ({detail: "Changed since."})} : read(p);
    form().fire("submit"); await settle(); await SAID[1].on.click[0](); await settle(); };
  const more = async now => { NOW = now;   // (a third change meanwhile: Save refused again, loaded again)
    api = async (p, o) => o ? {ok: false, status: 409, json: async () => ({detail: "Changed since."})} : {ok: true, status: 200, json: async () => ({entries: [NOW]})};
    form().fire("submit"); await settle(); await SAID[1].on.click[0](); await settle(); };
  const save = async () => { SENT = []; api = async (p, o) => { SENT.push(JSON.parse(o.body)); return {ok: true, status: 200, json: async () => ({})}; }; form().fire("submit"); await settle(); return SENT[0]; };
  const top = () => BODY.all(c => c.attrs.class === "jboth").map(said).join(" "), labelled = t => BODY.all(c => c.attrs["aria-label"] === t)[0],
    kindNow = () => BODY.all(c => c.attrs["aria-checked"] === "true")[0].dataset.kind, pickKind = k => BODY.all(c => c.dataset.kind === k)[0].fire("click"),
    alt = (i, v) => { const x = BODY.all(c => typeof c.id === "string" && c.id.startsWith("j-alt-"))[i]; x.value = v; x.fire("input"); };
"""


@unittest.skipUnless(shutil.which("node") or os.environ.get("CI"), "needs node")   # in CI, a missing node fails   # weakened: skips only outside CI where node is absent; CI fails without it
class Form(unittest.TestCase):
    """www/js/journal.js journalForm and jStale, in node: what a form changed by one person holds once the entry someone
    else changed meanwhile is loaded again, and what a new mood sends"""
    WAS = {"id": 5, "kind": "symptom", "t": "2026-05-01T09:00", "title": "Headache", "severity": 3, "note": "Original note", "med": None,
           "where": ["head"], "photos": [{"id": 1, "alt": "Before", "spot": "Arm"}, {"id": 2, "alt": "", "spot": ""}], "rev": "a"}

    def page(self, body):
        sys.path.insert(0, os.path.join(ROOT, "tests"))
        from pagejs import NODES, page_js
        return page_js("(async () => {" + FORM + body + "})()", ["journal.js"], NODES + FORM_PAGE)

    def test_loaded_again_keeps_what_the_other_person_changed(self):
        now = {**self.WAS, "note": "Took 2 at 9:30", "severity": 7, "where": ["head", "neck"], "t": "2026-05-01T09:30", "rev": "b",
               "photos": [{"id": 1, "alt": "After", "spot": "Arm"}, {"id": 3, "alt": "New", "spot": ""}]}
        got = self.page(f"""await again({json.dumps(self.WAS)}, {json.dumps(now)}, () => type("title", "Headache, left side"));
          api = async (p, o) => {{ SENT.push(JSON.parse(o.body)); return {{ok: true, status: 200, json: async () => ({{}})}}; }};
          form().fire("submit"); await settle(); return [SENT[0], !!button("Use the saved one")];""")
        self.assertEqual(got, [{"kind": "symptom", "t": "2026-05-01T09:30", "title": "Headache, left side", "severity": 7, "note": "Took 2 at 9:30",
                                "med": None, "where": ["head", "neck"], "group": None, "was": "b",
                                "photos": [{"id": 1, "alt": "After", "spot": "Arm"}, {"id": 3, "alt": "New", "spot": ""}]}, False])

    def test_loaded_again_offers_both_where_both_changed_it(self):
        now = {**self.WAS, "note": "Took 2 at 9:30", "rev": "b"}
        got = self.page(f"""await again({json.dumps(self.WAS)}, {json.dumps(now)}, () => type("note", "Worse after lunch"));
          const out = [], look = () => out.push([field("note").value, said(BODY.all(c => c.attrs.class === "jboth")[0])]);
          look(); button("Use the saved one").fire("click"); look(); type("note", "Took 2 at 9:30, slept");
          button("Use what you typed").fire("click"); look(); button("Use the saved one").fire("click"); look(); return out;""")
        self.assertEqual([x[0] for x in got], ["Worse after lunch", "Took 2 at 9:30", "Worse after lunch", "Took 2 at 9:30"])
        for words in ("Worse after lunch", "Took 2 at 9:30, slept"):
            self.assertIn(words, got[3][1], "what was typed over the saved one is kept as well")
        self.assertIn("Took 2 at 9:30", got[0][1])
        self.assertIn("Worse after lunch", got[1][1])

    def test_loaded_again_twice_still_offers_a_choice_not_made(self):
        now = {**self.WAS, "note": "Took 2 at 9:30", "rev": "b"}
        got = self.page(f"""await again({json.dumps(self.WAS)}, {json.dumps(now)}, () => type("note", "Worse after lunch"));
          NOW = {json.dumps({**now, "title": "Migraine", "rev": "c"})}; form().fire("submit"); await settle(); await SAID[1].on.click[0](); await settle();
          return [field("title").value, field("note").value, !!button("Use the saved one")];""")
        self.assertEqual(got, ["Migraine", "Worse after lunch", True])

    def test_a_third_change_keeps_what_was_typed_and_not_chosen(self):
        mine, b = "Worse after lunch", {**self.WAS, "note": "Took 2 at 9:30", "rev": "b"}
        start = f"""await again({json.dumps(self.WAS)}, {json.dumps(b)}, () => type("note", {json.dumps(mine)})); button("Use the saved one").fire("click"); """
        look = f"""const out = [field("note").value, top().includes({json.dumps(mine)})]; labelled("Use what you typed: Note").fire("click"); return [out, field("note").value];"""
        for name, typed, now, want in (("another field", "", {**b, "title": "Migraine", "rev": "c"}, b["note"]),
                                       ("the same field", "", {**b, "note": "Took 2, vomited", "rev": "c"}, "Took 2, vomited"),
                                       ("typed on", 'type("note", "Took 2 at 9:30, slept"); ', {**b, "title": "Migraine", "rev": "c"}, "Took 2 at 9:30, slept")):
            with self.subTest(name):
                self.assertEqual(self.page(start + typed + f"await more({json.dumps(now)}); " + look), [[want, True], mine])
        # typed on, then changed by them again: the one on screen, theirs and the one typed first, all three there
        got = self.page(start + f"""type("note", "Took 2 at 9:30, slept"); await more({json.dumps({**b, "note": "Took 2, vomited", "rev": "c"})}); return [field("note").value, top()];""")
        self.assertEqual(got[0], "Took 2 at 9:30, slept")
        self.assertIn("Took 2, vomited", got[1])
        self.assertIn(mine, got[1])
        # and with one of two chosen
        b2 = {**b, "title": "Migraine"}
        got = self.page(f"""await again({json.dumps(self.WAS)}, {json.dumps(b2)}, () => {{ type("note", {json.dumps(mine)}); type("title", "My title"); }});
          labelled("Use the saved one: Note").fire("click"); await more({json.dumps({**b2, "severity": 9, "rev": "c"})}); return [field("title").value, field("note").value, top()];""")
        self.assertEqual(got[:2], ["My title", "Took 2 at 9:30"])
        self.assertIn(mine, got[2])
        self.assertIn("Migraine", got[2])

    def test_words_typed_for_a_photo_someone_removed_are_shown(self):
        gone = {**self.WAS, "photos": self.WAS["photos"][1:], "rev": "b"}
        got = self.page(f"""await again({json.dumps(self.WAS)}, {json.dumps(gone)}, () => alt(0, "Red, 5 cm, spreading")); const first = top();
          await more({json.dumps({**gone, "title": "Migraine", "rev": "c"})}); return [first, top(), (await save()).photos.map(p => p.id)];""")
        for x in got[:2]:
            self.assertIn("removed", x)
            self.assertIn("Red, 5 cm, spreading", x)
        self.assertEqual(got[2], [2])
        # words set aside for theirs, the photo removed after
        theirs = {**self.WAS, "photos": [{"id": 1, "alt": "After", "spot": "Arm"}, self.WAS["photos"][1]], "rev": "b"}
        got = self.page(f"""await again({json.dumps(self.WAS)}, {json.dumps(theirs)}, () => alt(0, "Red, 5 cm")); button("Use the saved one").fire("click"); await more({json.dumps({**gone, "rev": "c"})}); return top();""")
        self.assertIn("Red, 5 cm", got)
        # none typed: only named among what changed
        self.assertEqual(self.page(f"""await again({json.dumps(self.WAS)}, {json.dumps(gone)}, () => type("note", "x")); return [top(), SAID.includes("a photo removed")];"""), ["", True])

    def test_a_photo_removed_here_and_changed_by_someone_comes_back(self):
        now = {**self.WAS, "photos": [{"id": 1, "alt": "Red, 5 cm, spreading", "spot": "Arm"}, self.WAS["photos"][1]], "rev": "b"}
        got = self.page(f"""await again({json.dumps(self.WAS)}, {json.dumps(now)}, () => labelled("Remove photo 1").fire("click")); const first = top();
          const sent = (await save()).photos; await more({json.dumps({**now, "note": "More", "rev": "c"})}); return [first, sent, top()];""")
        self.assertIn("Red, 5 cm, spreading", got[0])
        self.assertIn("back here", got[0])
        self.assertEqual(sorted(p["id"] for p in got[1]), [1, 2])
        self.assertIn({"id": 1, "alt": "Red, 5 cm, spreading", "spot": "Arm"}, got[1])
        self.assertEqual(got[2], "", "said once")
        # removed here and not changed: removed
        same = {**self.WAS, "note": "More", "rev": "b"}
        self.assertEqual(self.page(f"""await again({json.dumps(self.WAS)}, {json.dumps(same)}, () => labelled("Remove photo 1").fire("click")); return [top(), (await save()).photos.map(p => p.id)];"""), ["", [2]])

    def test_a_photo_added_here_stays_when_someone_made_it_a_mood(self):
        was = {k: v for k, v in self.WAS.items() if k not in ("photos", "where")}
        now = {"id": 5, "kind": "mood", "t": "2026-05-01", "title": "", "severity": None, "note": "Original note", "med": None, "mood": 4, "energy": None, "rev": "b"}
        got = self.page(f"""FileReader = class {{ readAsDataURL() {{ this.result = "data:x"; this.onload(); }} }}; NOW = {json.dumps(now)}; journalForm({json.dumps(was)}, {{}}, () => {{}});
          api = async () => ({{ok: true, status: 200, json: async () => ({{id: 9}})}}); const pick = BODY.all(c => c.attrs.type === "file")[0]; pick.files = [{{name: "a.jpg", type: "image/jpeg", size: 5}}];
          await pick.onchange(); await more(NOW); const first = [kindNow(), top(), field("title").value, +field("sev").value, field("time").value, SAID]; labelled("Use the saved one: Kind").fire("click"); const mood = [kindNow(), top()];
          await more({json.dumps({**now, "note": "More", "rev": "c"})}); labelled("Use what you typed: Kind").fire("click"); const sent = await save();
          return [first, mood, [sent.photos.map(p => p.id), sent.title, sent.severity, sent.note]];""")
        self.assertEqual((got[0][0], got[1][0], got[2]), ("symptom", "mood", [[9], "Headache", 3, "More"]))
        self.assertIn("Mood", got[0][1])
        self.assertEqual(got[0][2:5], ["Headache", 3, "09:00"], "what a mood has no place for isn't emptied")
        self.assertNotIn("Severity", got[0][5])
        self.assertIn("1 photo", got[1][1], "what goes with the kind left is said")

    def test_a_kind_to_choose_says_what_goes_with_it(self):
        got = self.page(f"""await again({json.dumps(self.WAS)}, {json.dumps({**self.WAS, "severity": 8, "rev": "b"})}, () => pickKind("note")); const first = [kindNow(), top()];
          button("Use the saved one").fire("click"); return [first, kindNow(), field("sev").value];""")
        self.assertEqual(got[0][0], "note")
        self.assertIn("Severity 8/10", got[0][1])
        self.assertEqual((got[1], int(got[2])), ("symptom", 8))

    def test_a_part_the_forms_kind_has_no_place_for_is_not_said_to_be_in_it(self):
        now = {**self.WAS, "severity": 8, "note": "More", "rev": "b"}
        got = self.page(f"""await again({json.dumps(self.WAS)}, {json.dumps(now)}, () => pickKind("note")); return [SAID, top()];""")
        self.assertIn("now in the form: Note.", got[0])
        self.assertIn("Severity 8/10", got[1], "said with the kind it goes with")
        # a mood has no photos and no time
        was = {k: v for k, v in self.WAS.items() if k != "photos"}
        now = {**was, "t": "2026-05-01T10:15", "photos": [{"id": 3, "alt": "New", "spot": ""}], "rev": "b"}
        got = self.page(f"""await again({json.dumps(was)}, {json.dumps(now)}, () => {{ pickKind("mood"); field("mood-on").checked = true; type("mood", "4"); }}); return [SAID, top()];""")
        self.assertNotIn("now in the form", got[0])
        self.assertIn("Time 10:15; 1 photo", got[1])

    def test_what_only_the_other_changed_is_named(self):
        got = self.page(f"""await again({json.dumps(self.WAS)}, {json.dumps({**self.WAS, "severity": 8, "photos": [*self.WAS["photos"], {"id": 3, "alt": "New", "spot": ""}], "rev": "b"})}, () => type("note", "Mine")); return [top(), SAID];""")
        self.assertEqual(got[0], "")
        for x in ("Loaded again", "Severity", "a photo added"):
            self.assertIn(x, got[1])
        self.assertNotIn("Note", got[1])

    def test_delete_of_an_entry_changed_since_offers_it_again(self):
        now = {**self.WAS, "note": "Took 2 at 9:30", "rev": "b"}
        got = self.page(f"""const CALLS = [], OPENED = []; let DEL = null; NOW = {json.dumps(now)}; ask = async () => true; state = {{}}; jbOutline = () => node("svg", {{}}, []); PROFILE.role = "owner";
          recDocsPart = () => null; present = (...a) => a.flat(9).filter(Boolean); renderTimeline = () => {{}}; byId.set(-5, {{id: -5}}); openEvent = e => OPENED.push(e.id);
          drawerMenu = items => {{ DEL = items.find(x => x.text === "Delete").run; }};
          api = async (p, o) => {{ CALLS.push([o?.method || "GET", p]); return o ? {{ok: false, status: 409, json: async () => ({{detail: "Changed since."}})}} : {{ok: true, status: 200, json: async () => ({{entries: NOW ? [NOW] : []}})}}; }};
          openJournal({{id: -5, k: "journal", ts: 0, j: {json.dumps({**self.WAS, "at": 0})}}}); await DEL(); await settle(); const first = SAID;
          await first[1].on.click[0](); const opened = [...OPENED]; NOW = null; await first[1].on.click[0]();
          return [CALLS[0], first[0], first[1].textContent, opened, SAID];""")
        self.assertEqual(got, [["DELETE", "profiles/1/journal/5?was=a"], "Changed since. ", "Load it again", [-5], "This entry was deleted already."])

    def test_loaded_again_with_another_kind_loses_nothing_typed(self):
        now = {"id": 5, "kind": "note", "t": "2026-05-01T09:00", "title": "Headache", "severity": None, "note": "Original note", "med": None, "rev": "b"}
        got = self.page(f"""await again({json.dumps({k: v for k, v in self.WAS.items() if k != "photos"})}, {json.dumps(now)}, () => type("sev", "9"));
          const kind = () => BODY.all(c => c.attrs["aria-checked"] === "true")[0].dataset.kind, a = [kind(), +field("sev").value];
          button("Use the saved one").fire("click"); return [a, kind()];""")
        self.assertEqual(got, [["symptom", 9], "note"])

    def test_a_new_mood_sends_only_what_was_rated(self):
        got = self.page("""api = async (p, o) => { SENT.push(JSON.parse(o.body)); return {ok: true, status: 200, json: async () => ({})}; };
          journalForm(null, {kind: "mood"}, () => {}); form().fire("submit"); await settle(); const none = [SENT.length, SAID];
          type("mood", "7"); form().fire("submit"); await settle(); return [none, SENT];""")
        self.assertEqual(got, [[0, "Rate Mood, Energy or both: move its slider."], [{"kind": "mood", "t": "2026-05-02", "mood": 7, "energy": None, "note": ""}]])


if __name__ == "__main__":
    unittest.main(verbosity=2)
