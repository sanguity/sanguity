#!/usr/bin/env python3
"""What an import on a phone says of the files that weren't read, and which of them an export leaves out: both by what the importer
said as it read (common.Reading, importers._left_by, jobs._left_of), never worked out a second time.

- Every importer's fixtures, alone and with a second file, a photo and a letter beside them, loose and in a zip, and two of one kind: the records are the same
  without each file that's said not to have been read, and every file whose removal changes them is in the export, whole.
- The mixes that went wrong: files a look at their beginning doesn't know, two exports, a link into another zip, many letters.
- An export holds the files of its own person's imports that stand or wait, also on a phone whose records were damaged once; how many
  can't be placed is said.
- An export leaves out no data, nothing of an import made before this was noted, and nothing that may be linked.

Fictional data only.

  python3 tests/test_phone_left.py
"""
import contextlib, io, itertools, json, os, sqlite3, tempfile, unittest, zipfile

import test_phone_keep as keeping   # (first: it points the app at a folder of its own, in phone mode)
from test_phone_keep import CCD, CSV, JPEG, LABS, LETTER, Keeping, inside, layered, new_profile, review, sent, until, zipped

from test_phone_words import ended   # noqa: E402

from server import config, crypto, db as dbm, export, handed, importers, jobs, phone, phone_damage, uploads   # noqa: E402
from server.importers import common   # noqa: E402

setUpModule, tearDownModule = keeping.setUpModule, keeping.tearDownModule
FIXTURES = os.path.join(keeping.mode.ROOT, "tests", "fixtures", "importers")
A_B = b"A,B\n1,2\n"
BUNDLE = ("resourceType", "Bundle")


def tree(at):
    """[(path, bytes)] of a folder of the fixtures."""
    out = []
    for d, _, names in os.walk(os.path.join(FIXTURES, at)):
        for n in names:
            with open(os.path.join(d, n), "rb") as f:
                out.append((os.path.relpath(os.path.join(d, n), os.path.join(FIXTURES, at)), f.read()))
    return sorted(out)


def seen(n, name):
    return {"resourceType": "Observation", "id": f"o{n}", "status": "final", "category": [{"coding": [{"code": "laboratory"}]}], "code": {"text": name},
            "effectiveDateTime": "2026-01-05T09:00:00Z", "valueQuantity": {"value": 5 + n, "unit": "mg/dL"}}


def linking(url):
    return {"resourceType": "DocumentReference", "id": "d1", "status": "current", "date": "2026-01-05T09:00:00Z", "type": {"text": "Letter"},
            "content": [{"attachment": {"contentType": "application/pdf", "url": url, "title": "Letter"}}]}


def bundle(*resources, last=False):
    parts = [BUNDLE, ("type", "collection"), ("entry", [{"resource": r} for r in resources])]
    return json.dumps(dict(parts[1:] + parts[:1] if last else parts)).encode()


def lines(*those):
    return b"\n".join(x if isinstance(x, bytes) else json.dumps(x).encode() for x in those)


def letters(n, start=""):
    return [(f"{start}letter {i:02}.pdf", layered(f"Dear Rosalind, {start}letter number {i} went well.")) for i in range(1, n + 1)]


def uploaded(pid):
    """{name as picked: bytes} of the added files in its export."""
    with contextlib.closing(dbm.connect()) as db, zipfile.ZipFile(io.BytesIO(b"".join(export.stream(export.plan(db, pid), "phone")))) as z:
        return {n.split("/", 2)[2]: z.read(n) for n in z.namelist() if n.startswith("uploads/")}


def summary(jid):
    with contextlib.closing(dbm.connect()) as db:
        return json.loads(crypto.dec(db.execute("SELECT summary FROM jobs WHERE id=?", (jid,)).fetchone()[0]))


class Left(Keeping):
    def added(self, files):
        """(its profile, its import, the notes of what wasn't read) of files, as they wait at their review."""
        pid = new_profile()
        jid = sent(pid, files)
        r = review(pid, jid)
        self.assertEqual(r["state"], "review", r)
        return pid, jid, [n["said"] for n in r["notes"] if n.get("unread")]


class Mixes(Left):
    def told(self, files, want, out=None):
        """The notes of what wasn't read are want; an export has all of the files but those not in out, now and once they're saved."""
        pid, jid, notes = self.added(files)
        self.assertEqual(notes, want)
        if out is None:
            out = [n for name, raw in files for n in (zipfile.ZipFile(io.BytesIO(raw)).namelist() if name.endswith(".zip") else [name])]
        self.assertEqual(sorted(map(os.path.basename, uploaded(pid))), sorted(map(os.path.basename, out)))
        r = review(pid, jid)
        if r["can_add"]:
            waiting = uploaded(pid)
            self.assertEqual(inside("POST", f"/api/profiles/{pid}/jobs/{jid}/add", {"mark": r["mark"]}).status_code, 200)
            until(lambda: review(pid, jid)["state"] == "saved")
            self.assertEqual(uploaded(pid), waiting)
        return pid, jid

    def test_records_a_first_look_doesnt_know(self):
        labs = ("labs.json", bundle(seen(1, "Ferritin")))
        long = {"text": {"div": "a" * 70_000}, **seen(2, "Glucose")}
        for name, raw in (("all.json", bundle(*(seen(i, f"Test {i}") for i in range(2, 300)), last=True)), ("x.ndjson", lines(b"", seen(2, "Glucose"))),
                          ("x.ndjson", lines(b"odd", seen(2, "Glucose"))), ("x.ndjson", lines(long, seen(3, "Iron")))):
            with self.subTest(raw[:20]):
                self.told([labs, (name, raw)], [])

    def test_two_apple_health_zips(self):
        """The second's Health Records are read, its own data isn't."""
        _, jid = self.told([("ecg.zip", zipped(tree("apple-health/ecg"))), ("hr.zip", zipped(tree("apple-health/health-records")))],
                           ["Not read in this import: “hr/export.xml”, from a zip. Add it by itself to have it read."])
        self.assertEqual([os.path.basename(x) for x in summary(jid)["unread_files"]], ["export.xml"])

    def test_an_exports_routes(self):
        """What an export always has around it isn't something left unread."""
        its = [*tree("apple-health/ecg"), ("apple_health_export/workout-routes/route_1.gpx", b"<gpx/>"), ("apple_health_export/export_cda.xml", CCD)]
        self.told([("export.zip", zipped(its))], [])

    def test_a_summary_by_another_name(self):
        self.told([("v.zip", zipped([("a.xml", CCD), ("CCD_2.html", tree("ccda/harbor-view-ccd")[0][1])]))], [])

    def test_a_link_into_a_zip(self):
        """A letter one file links and another zip holds is read; the report beside it isn't."""
        files = [("a.json", bundle(linking("docs/l.pdf"), seen(1, "Iron"))), ("docs.zip", zipped([("l.pdf", LETTER), ("quest.pdf", LABS["quest"])]))]
        self.told(files, ["Not read in this import: “quest.pdf”, from a zip. Add it by itself to have it read."], {"a.json", "l.pdf"})

    def test_a_link_that_may_be_either(self):
        """Two files have the name a record links: which it is can't be told, so both are in an export."""
        for url in ("l.pdf", "https://portal.example/Binary/l.pdf"):
            with self.subTest(url):
                files = [("a.json", bundle(linking(url), seen(1, "Iron"))), *((f"{z}.zip", zipped([("l.pdf", LETTER + z.encode())])) for z in "xy")]
                pid, _, notes = self.added(files)
                self.assertEqual(notes, ["Not read in this import: “x.zip” and “y.zip”. Add each again by itself to keep what's in it as documents."])
                self.assertEqual(sorted(uploaded(pid)), ["a.json", "x/l.pdf", "y/l.pdf"])

    def test_many_letters(self):
        """Each was looked at, and is told so: loose, in a zip, and in a zip beside them."""
        five = "“letter 01.pdf”, “letter 02.pdf”, “letter 03.pdf”, “letter 04.pdf”, “letter 05.pdf” and"
        quest, keep_ = ("quest.pdf", LABS["quest"]), "Add each again by itself to keep it as a document."
        self.told([quest, *letters(7)], [f"Not read in this import: {five} 2 more. {keep_}"], {"quest.pdf"})
        self.told([("v.zip", zipped([quest, *letters(7)]))], [f"Not read in this import: {five} 2 more, from a zip. {keep_.replace('again ', '')}"], {"quest.pdf"})
        self.told([quest, *letters(12), ("x.zip", zipped(letters(8, "other ")))],
                  [f"Not read in this import: {five} 7 more. {keep_}", "Not read in this import: “x.zip”. Add it again by itself to keep what's in it as documents."], {"quest.pdf"})

    def test_letters_not_looked_into(self):
        """Beside a spreadsheet only the first few are: of the others only that is said, and they stay in the export."""
        got = self.told([("labs.csv", CSV), ("v.zip", zipped(letters(8))), *letters(7, "a ")], [
            "Not read in this import: “a letter 01.pdf”, “a letter 02.pdf”, “a letter 03.pdf”, “a letter 04.pdf” and “a letter 05.pdf”. Add each again by itself to keep it as a document.",
            "Not read in this import: “a letter 06.pdf”, “a letter 07.pdf” and “v.zip”. Sanguity didn't look into them: add them again by themselves."],
                        {"labs.csv", "a letter 06.pdf", "a letter 07.pdf", *(n for n, _ in letters(8))})
        self.assertEqual(len(summary(got[1])["unread_files"]), 15)

    def test_reports_not_looked_into(self):
        """Lab reports past the first few, and those of a zip whose first told what it is, may each be the only copy there is."""
        reports = [(f"q{i}.pdf", LABS["quest"].replace(b"\xcf\xd3", b"\xcf" + bytes([0xd0 + i]), 1)) for i in range(7)]   # (each its own bytes)
        pid, _, notes = self.added([("v.zip", zipped([("ccd.xml", CCD), *reports, *letters(1)]))])
        self.assertEqual(notes, ["Not read in this import: “q4.pdf”, “q5.pdf” and “q6.pdf”. Sanguity didn't look into them: add them again by themselves.",
                                 "Not read in this import: “q0.pdf”, “q1.pdf”, “q2.pdf” and “q3.pdf”, from a zip. Add each by itself to have it read.",
                                 "Not read in this import: “letter 01.pdf”, from a zip. Add it by itself to keep it as a document."])
        self.assertEqual(sorted(uploaded(pid)), ["ccd.xml", "q4.pdf", "q5.pdf", "q6.pdf"])
        pid, _, _ = self.added([("labs.csv", CSV), ("v.zip", zipped(reports[:3]))])
        self.assertEqual(sorted(map(os.path.basename, uploaded(pid))), ["labs.csv", "q0.pdf", "q1.pdf", "q2.pdf"])

    def test_more_than_one_of_a_kind_in_a_portals_export(self):
        """A second file of a kind an export is read for one of, and a spreadsheet in its folders: named, and not among the import's files."""
        chart, care = tree("epic-mychart/willowbrook-export"), tree("carespace/full")
        raw = dict(chart)
        for its, more, want in (
                (chart, [("test-results/z_test_results_raw.json", raw["test-results/willowbrook_test_results_raw.json"]), ("messages/z_messages.json", raw["messages/willowbrook_messages.json"]), ("test-results/more.csv", CSV)],
                 ["“z_messages.json”. Sanguity reads one file of this kind from an export.", "“z_test_results_raw.json”. Sanguity reads one file of this kind from an export.", "“more.csv”, from a zip. Add it by itself to have it read."]),
                (care, [("carespace_ccd.xml", CCD), ("api/more.csv", CSV)], ["“more.csv” and “carespace_ccd.xml”, from a zip. Add each by itself to have it read."])):
            with self.subTest(want[0]):
                before = self.added([("export.zip", zipped(its))])[2]
                pid, jid, notes = self.added([("export.zip", zipped([*its, *more]))])
                self.assertEqual(sorted(n for n in notes if n not in before), sorted(f"Not read in this import: {w}" for w in want))
                self.assertLessEqual({n for n, _ in more}, set(uploaded(pid)))
                r = review(pid, jid)
                self.assertEqual(inside("POST", f"/api/profiles/{pid}/jobs/{jid}/add", {"mark": r["mark"]}).status_code, 200)
                until(lambda: review(pid, jid)["state"] == "saved")
                shown = inside("GET", f"/api/profiles/{pid}/imports").json()
                files = next(x["files"] for x in (shown["imports"] if isinstance(shown, dict) else shown) if x.get("job") == jid)
                self.assertIn(its[0][0], files)
                self.assertTrue({n for n, _ in more}.isdisjoint(files), files)

    def test_documents_without_a_date(self):
        """Those named in a MyChart export's own note are told, as the others, that they can be kept."""
        undated = [(f"documents/u{i}.pdf", layered(f"Dear Rosalind, undated letter {i}.")) for i in range(1, 5)]
        pid, _, notes = self.added([("export.zip", zipped([*tree("epic-mychart/willowbrook-export"), *undated, ("documents/v.docx", b"PK"), ("documents/a.pdf", b"%PDF-1.4")]))])
        self.assertIn("Not read in this import: “u1.pdf”, “u2.pdf”, “u3.pdf” and “u4.pdf”, from a zip. Add each by itself to keep it as a document.", notes)
        self.assertFalse([n for n in notes if n.startswith("Not read") and "a.pdf" in n], "damaged, so nothing can be done with it: its export's note is enough")
        self.assertFalse(any("/u" in p for p in uploaded(pid)))

    def test_its_own_reason_once(self):
        """A spreadsheet that lacks its columns, and a file that's cut short, have one note each."""
        for files in ([("labs.csv", CSV), ("other.csv", A_B)], [("v.zip", zipped([("labs.csv", CSV), ("other.csv", A_B)]))]):
            pid, _, notes = self.added(files)
            self.assertEqual((len(notes), "other.csv has no column for" in notes[0], sorted(uploaded(pid))), (1, True, ["labs.csv", "other.csv"]), notes)
        self.told([("labs.json", bundle(seen(1, "Ferritin"))), ("cut.json", bundle(seen(2, "Glucose"))[:-20])], ["cut.json couldn't be read and was skipped."])
        self.told([("labs.json", bundle(seen(1, "Ferritin"))), ("cut.ndjson", b"{\n{")], ["cut.ndjson: skipped 2 lines that couldn't be read."])

    def test_another_importers_file(self):
        """A file that lacks what this importer asks for, but that another one reads, is told to be added by itself, and has no other note."""
        claims = tree("claims-csv/eob")[0][1]
        self.told([("labs.csv", CSV), ("claims.csv", claims)], ["Not read in this import: labs.csv. Sanguity reads one kind of file at a time: add it again by itself."])

    def test_numbers_in_names(self):
        """Two names that are one once their long numbers are masked."""
        pid, _, _ = self.added([("Bank 123456789012.csv", CSV), ("Bank 999956789012.csv", A_B), ("Scan 999956789012.jpg", JPEG)])
        self.assertEqual(sorted(uploaded(pid)), ["Bank 123456789012.csv", "Bank 999956789012.csv"])


class Exported(Left):
    def test_only_what_is_surely_no_data(self):
        """A picture, a PDF or a paper is left out, whatever it's called; a table, a file nobody knows and one never looked into aren't."""
        gone = [("photo.jpg", JPEG), ("photo", JPEG + b"x"), ("letter.pdf", LETTER), ("a.docx", b"PK"), ("page.html", b"<p>x</p>"), ("notes.md.txt", b"hello")]
        here = [("labs.json", bundle(seen(1, "Iron"))), ("odd.bin", b"\0"), ("table.xlsx", b"PK"), ("labs.csv", CSV), ("labs.txt", CSV), ("in.zip", zipped([("a.csv", CSV)])), ("ccd.xml", CCD)]
        pid, _, _ = self.added([("v.zip", zipped(gone + here))])
        self.assertEqual(sorted(uploaded(pid)), sorted(n for n, _ in here))

    def test_an_import_made_before(self):
        """What an earlier version noted of files that weren't read leaves nothing out."""
        pid, jid, _ = self.added([("labs.csv", CSV), ("photo.jpg", JPEG)])
        self.assertEqual(sorted(uploaded(pid)), ["labs.csv"])
        with contextlib.closing(dbm.connect()) as db, db:
            old = {k: v for k, v in summary(jid).items() if k != "left_out"}
            db.execute("UPDATE jobs SET summary=? WHERE id=?", (crypto.enc(json.dumps(old)), jid))
        self.assertIn("photo.jpg", old["unread_files"])
        self.assertEqual(sorted(uploaded(pid)), ["labs.csv", "photo.jpg"])

    def test_an_importer_that_says_nothing(self):
        """Where nothing is known of what was read, nothing is said or left out."""
        files = {n: n for n in ("a.x", "photo.jpg")}
        data = {"events": [], "details": {}, "labs": [], "costs": []}
        self.assertEqual(importers._left_by(files, importers.get("csv"), common.Reading(), data, ["A note."], {}),
                         ({"unread": [], "left": {}, "told": [], "unsure": [], "reasons": []}, ["A note."]))


class Whose(Left):
    """An export holds the files of its own person's imports that stand or wait, and no others: also on a phone whose records were once
    noted as damaged, where no file is deleted."""
    def damage(self, *sql, tables=("jobs",)):
        """The phone noted as one that lost something, sql done as storage damage does it."""
        with contextlib.closing(sqlite3.connect(config.DB_PATH)) as db:   # (its foreign keys off)
            for q, *args in sql:
                db.execute(q, args)
            db.commit()
        with contextlib.closing(dbm.connect()) as db:
            self.assertTrue(phone_damage.note(db, phone_damage.Left({self.pid: set(tables)}, False, False, set())))
        self.assertFalse(phone.may_clear())
        self.addCleanup(self.sound)

    def sound(self):
        phone_damage.begins()
        with contextlib.closing(dbm.connect()) as db, db:
            dbm.meta_set(db, phone_damage.LOST_META, None)

    def exported(self):
        """({the added files in the export}, what's said of what isn't)."""
        r = inside("POST", f"/api/profiles/{self.pid}/phone/export")
        self.assertEqual(r.status_code, 200, r.body)
        with zipfile.ZipFile(os.path.join(tempfile.gettempdir(), r.json()["path"])) as z:
            readme = z.read("README.txt").decode()
            self.assertFalse([n for n in z.namelist() if b"somewhere-secret" in z.read(n)])
            names = sorted(n.split("/", 2)[2] for n in z.namelist() if n.startswith("uploads/"))
        inside("POST", f"/api/profiles/{self.pid}/phone/export/done")
        self.assertIn(r.json()["said"] or "", readme)
        return names, r.json()["said"]

    def setUp(self):
        super().setUp()
        self.pid = new_profile()

    def stays(self, name, raw):
        """A file added and saved: its import."""
        return keeping.add_all(self.pid, [(name, raw)])["import"]

    def test_dismissed_undone_and_kept(self):
        """What the person dismissed or undid isn't in it, nor what couldn't be read, nor a kept photo as it came; nor is that said."""
        for hurt in (False, True):
            with self.subTest(hurt=hurt):
                self.pid = new_profile()
                if hurt:
                    self.damage()
                self.stays("mine.csv", CSV)
                waits = sent(self.pid, [("waits.csv", A_B.replace(b"A,B\n1,2", b"Date,Test,Result,Unit\n2025-05-01,Zinc,80,ug/dL"))])
                self.assertEqual(review(self.pid, waits)["state"], "review")
                jid = sent(self.pid, [("olive.csv", CSV.replace(b"Ferritin", b"Iron"))])
                self.assertEqual(inside("POST", f"/api/profiles/{self.pid}/jobs/{jid}/discard").status_code, 200)
                jid = sent(self.pid, [("olive.jpg", keeping.MARKED)])
                self.assertEqual(inside("POST", f"/api/profiles/{self.pid}/jobs/{jid}/discard").status_code, 200)
                self.assertEqual(review(self.pid, sent(self.pid, [("notes.txt", b"nothing of note")]))["state"], "failed")
                iid = self.stays("olives too.csv", CSV.replace(b"Ferritin", b"Copper"))
                self.assertEqual(keeping.undo(self.pid, iid).status_code, 200)
                self.assertEqual(keeping.keep(self.pid, sent(self.pid, [("photo.jpg", keeping.MARKED)])).status_code, 201)
                names, said = self.exported()
                self.assertEqual((sorted(n for n in names if n.endswith(("csv", "txt"))), said), (["mine.csv", "waits.csv"], None))
                with ended():
                    pass
                self.assertEqual(self.exported(), (names, said))

    def test_one_that_waits_for_its_columns(self):
        """A spreadsheet whose columns aren't known waits as the others do: it's in the export, on a sound phone and on one that lost something."""
        self.stays("mine.csv", CSV)
        jid = sent(self.pid, [("odd.csv", b"When,What,How much,Of\n2025-04-01,Ferritin,41,ng/mL\n")])
        self.assertTrue(summary(jid)["columns"])
        for _ in range(2):
            self.assertEqual(self.exported(), (["mine.csv", "odd.csv"], None))
            with ended():
                pass
        self.damage()
        self.assertEqual(self.exported(), (["mine.csv", "odd.csv"], None))
        self.assertEqual(inside("POST", f"/api/profiles/{self.pid}/jobs/{jid}/discard").status_code, 200)
        self.assertEqual(self.exported(), (["mine.csv"], None))

    def test_what_cant_be_placed(self):
        """A file whose row says nothing of whose it is any more, or something that can't be: it's left out, that's said, and it stays."""
        lost = "{} of the added files {} left out, as it isn't sure whose {}: part of what this phone keeps is damaged. {} still on this phone."
        one, two = lost.format("1", "is", "it is", "It's"), lost.format("2", "are", "they are", "They're")
        other = new_profile()
        self.stays("mine.csv", CSV)
        for name, sql, said in (
                ("no job", ["DELETE FROM jobs WHERE upload_id=?"], one),
                ("another's job", [f"UPDATE jobs SET profile_id={other} WHERE upload_id=?"], one),
                ("another's import", [f"UPDATE imports SET profile_id={other} WHERE id=(SELECT import_id FROM jobs WHERE upload_id=?)"], one),
                ("no import", ["DELETE FROM events WHERE import_id=(SELECT import_id FROM jobs WHERE upload_id=?)", "DELETE FROM results WHERE import_id=(SELECT import_id FROM jobs WHERE upload_id=?)",
                               "DELETE FROM series WHERE import_id=(SELECT import_id FROM jobs WHERE upload_id=?)", "DELETE FROM imports WHERE id=(SELECT import_id FROM jobs WHERE upload_id=?)"], one),
                ("undone, and its job as before", [f"INSERT INTO import_undos(profile_id, import_id, at, by_name, entry) SELECT profile_id, import_id, 0, 'x', '{crypto.enc('{}')}' FROM jobs WHERE upload_id=?"], one),
                ("a review with nothing to review", ["UPDATE jobs SET state='preview', import_id=NULL WHERE upload_id=?"], one),
                ("its import's row alone", ["DELETE FROM imports WHERE id=(SELECT import_id FROM jobs WHERE upload_id=?)"], None)):
            with self.subTest(name):
                self.pid = new_profile()
                self.stays("mine.csv", CSV)
                iid = self.stays("other.csv", CSV.replace(b"Ferritin", b"Iron"))
                with contextlib.closing(dbm.connect()) as db:
                    (up,), = db.execute("SELECT upload_id FROM jobs WHERE import_id=?", (iid,)).fetchall()
                self.damage(*((q, up) for q in sql))
                names, told = self.exported()
                self.assertEqual((names, (told or "").endswith(said or ""), "left out" in (told or "")), (["mine.csv"] + ["other.csv"] * (not said), True, bool(said)), told)
                self.assertTrue(os.listdir(uploads.folder(self.pid, up)))
        self.pid = new_profile()
        for n in ("a.csv", "b.csv"):
            self.stays(n, CSV.replace(b"Ferritin", n[0].encode() * 5))
        self.damage(("DELETE FROM jobs WHERE profile_id=?", self.pid))
        self.assertEqual(self.exported(), ([], two))

    def test_a_loss_beside_a_file_that_wasnt_read(self):
        """The way out is open: an import that left a file unread, whose upload lost its row, or the list of its files."""
        for sql in ("DELETE FROM uploads WHERE profile_id=?", "UPDATE uploads SET manifest='made up' WHERE profile_id=?"):
            with self.subTest(sql):
                self.pid = new_profile()
                keeping.add_all(self.pid, [("labs.csv", CSV), ("letter.jpg", JPEG)])
                self.assertEqual(self.exported(), (["labs.csv"], None))
                self.damage((sql, self.pid), tables=("uploads",))
                names, said = self.exported()
                self.assertEqual(names, [])
                self.assertIn("added files", said)


SECOND = {"csv": ("second.csv", CSV), "ccda": ("second.xml", CCD), "pdf-labs": ("second.pdf", LABS["quest"]), "fhir": ("second.json", bundle(seen(1, "Second"), last=True))}


HOLD_A_NOTE = ("carespace/full", "epic-mychart/willowbrook-export")   # exports with a text of their own that no record has


class EveryImporter(Left):
    """Each fixture of each importer, by the promise itself."""

    def records(self, files):
        """What's read of files ([(rel, bytes)] and the zip each was in), recordings and all; None where they can't be read."""
        waves = []
        with tempfile.TemporaryFile() as f:
            spans, at = {}, 0
            for rel, raw in files:
                f.write(raw)
                spans[rel] = handed.Handed(f.fileno(), at, len(raw), os.path.basename(rel))
                at += len(raw)
            f.flush()
            try:
                out = importers.read(waves.append, None, spans, False)
            except ValueError:
                return None
        if out:
            (out["data"].get("watch") or {}).pop("updated", None)   # (when it was read)
        return out and json.dumps([out.get("importer"), out.get("data"), out.get("choices"), sorted(map(repr, waves))], sort_keys=True, default=str)

    def held(self, files):
        """Of files, added: the promise kept. -> whether any was said not to be read."""
        pid, jid, _ = self.added(files)
        with contextlib.closing(dbm.connect()) as db:
            up = db.execute("SELECT upload_id FROM jobs WHERE id=?", (jid,)).fetchone()[0]
            its = [(e["p"], e["f"]) for e in uploads.ready_entries(db, pid, up)]
            raw = {p: crypto.read_file(os.path.join(uploads.folder(pid, up), f)) for p, f in its}
            out, waits = {f for _, f in jobs.not_read(db, pid)}, up in jobs.held_back(db, pid)
        unread, base = summary(jid).get("unread_files") or [], self.records(list(raw.items()))
        self.assertIsNotNone(base)
        without = lambda gone: self.records([(p, b) for p, b in raw.items() if p not in gone])   # noqa: E731
        self.assertEqual(without(unread), base, unread)
        exported = None if waits else uploaded(pid)   # (a payments file waits for its choice, and is deleted once it's saved)
        for p, f in its:
            if len(its) == 1 or without([p]) != base:
                self.assertNotIn(p, unread)
                self.assertNotIn(f, out, p)
                if exported is not None:
                    self.assertEqual(exported.get(p), raw[p], p)
        return bool(unread)

    def test_each(self):
        found = set()
        for name in sorted(os.listdir(FIXTURES)):
            for case in sorted(c for c in os.listdir(os.path.join(FIXTURES, name)) if c != "__pycache__"):   # (left by the tests that import a sample's generator)
                if not os.path.isdir(os.path.join(FIXTURES, name, case)):
                    continue
                its = tree(f"{name}/{case}")
                loose = its if not any("/" in p for p, _ in its) else [("its.zip", zipped(its))]
                beside = [("photo.jpg", JPEG), ("letter.pdf", LETTER)]
                for second in (None, *SECOND):
                    more = [SECOND[second], *beside] if second else []
                    for way, files in (("loose", [*loose, *more]), ("zipped", [("all.zip", zipped([*its, *more]))])):
                        with self.subTest(importer=name, case=case, second=second, way=way):
                            self.assertEqual(self.held(files), bool(second) or f"{name}/{case}" in HOLD_A_NOTE)
                found.add(name)
        self.assertEqual(found, {m.NAME for m in importers.importers()} - {"scan-labs"})

    def test_two_of_one_kind(self):
        """Two uploads of one importer at once, each in a zip of its own."""
        for name in sorted(os.listdir(FIXTURES)):
            cases = [c for c in sorted(os.listdir(os.path.join(FIXTURES, name))) if c != "__pycache__" and os.path.isdir(os.path.join(FIXTURES, name, c))]
            for one, two in itertools.combinations(cases, 2):
                with self.subTest(importer=name, one=one, two=two):
                    self.held([("one.zip", zipped(tree(f"{name}/{one}"))), ("two.zip", zipped([*tree(f"{name}/{two}"), ("photo.jpg", JPEG)]))])


if __name__ == "__main__":
    unittest.main()
