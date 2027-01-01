#!/usr/bin/env python3
"""Python and Rust on the same input, there and back (tools/parity.py and crates/records/examples/parity.rs): every
key function on generated input, every sealed format written by one side and opened by the other, Rust's zips read
by `zipfile`, and `parity.py keys`
over a made-up copy of a data folder. Everything is made up.

  python3 tests/test_rust_parity.py

Needs cargo and the Python with Unicode 15.0 (3.12); without them it is skipped, or fails where SANGUITY_PARITY=1, as
CI's rust job sets it. There a push has new generated input each day and a pull request seed 17's; SANGUITY_PARITY_SEED=N makes a run's again."""
import contextlib, datetime, hashlib, io, json, os, re, shutil, socket, sqlite3, subprocess, sys, tempfile
import unicodedata, unittest, zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [ROOT, os.path.join(ROOT, "tools")]

import parity   # noqa: E402
import run_tests   # noqa: E402

REQUIRED = os.environ.get("SANGUITY_PARITY") == "1"
LOCAL_SEED = 17
EXE = None
_SOCKETS = None


def _no_network(*args, **kwargs):
    raise OSError("no network in this test")


def setUpModule():
    global EXE, _SOCKETS
    why = None
    try:
        run_tests.find_cargo()
    except run_tests.CantRun as e:
        why = str(e)
    if unicodedata.unidata_version != "15.0.0":
        why = "needs the Python with Unicode 15.0.0"
    if why:
        if REQUIRED:
            raise AssertionError(why)
        raise unittest.SkipTest(why)   # weakened: only outside CI's rust job, which sets SANGUITY_PARITY=1
    _SOCKETS = socket.socket.connect, socket.create_connection
    socket.socket.connect = socket.create_connection = _no_network
    print(f"parity: seed {seed()}", flush=True)
    EXE = parity.build()


def tearDownModule():
    if _SOCKETS:
        socket.socket.connect, socket.create_connection = _SOCKETS


def seed():
    said = os.environ.get("SANGUITY_PARITY_SEED")
    return int(said) if said else datetime.date.today().toordinal() if REQUIRED else LOCAL_SEED


def read(*path):
    with open(os.path.join(ROOT, *path), encoding="utf-8") as f:
        return f.read()


class Listed(unittest.TestCase):
    def test_every_key_function_is_listed(self):
        public = parity.public_functions()
        self.assertGreater(len(public), 80)
        compared = {f for functions in parity.COVERS.values() for f in functions}
        self.assertEqual(sorted(public - compared), [], "add each to tools/parity.py and the Rust example")
        self.assertEqual(sorted(compared - public), [])
        example = read("crates", "records", "examples", "parity.rs")
        self.assertEqual([c for c in parity.COVERS if f'"{c}"' not in example], [])
        for function in sorted(public):
            parts = function.split("::")
            for part in parts[1:]:
                self.assertRegex(example, rf"\b{part}\b", function)
        few = parity.generate(LOCAL_SEED, 2 * len(parity.COVERS))
        self.assertEqual({name.removesuffix(" floats") for name, _ in few}, set(parity.COVERS))

    def test_the_edges_are_in_every_seeds_input(self):
        from server import medications
        from server.importers import common
        for day in (1, 2):
            calls = {(name, text) for name, text in parity.generate(day)}

            def has(name, *args):
                self.assertTrue((name, parity.written(list(args))) in calls, f"{name} {args}, seed {day}")

            said = [args for name, args in calls if name == "medication::med_key"]
            for word in medications._FORM.split("|"):
                self.assertTrue(any(word in args for args in said), word)
            for under in ("puffs", "hours", "actuat", "inh"):
                has("medication::med_key", f"Albuterol 90 mcg/{under} 200")
            for canon in sorted(common.MONOVALENT):
                has("names::unit_for", canon, "mEq/L")
            has("names::unit_norm", "x10**6/ul")
            has("source::said_source", {"ver": {"server": "a#b#c"}})
            has("source::epic_last_id", "a:b:c:d:h:")
            has("source::is_record_key", "\x1c\x1d\x1e\x1f")
            has("source::payment_key", {"amount": parity.Raw("1e400")})
            has("source::payment_key floats", {"amount": parity.Raw("1e400")})
            has("source::payment_text", "ab cd", 3)
            has("marks::point_key", {}, None)
            for length in (299, 300, 301):
                has("timed::app_dose", "x" * length, None, parity.keys_timed.TIMES[0], None)
            self.assertTrue(any(name == "source::hash_b floats" for name, _ in calls))

    def test_a_function_added_later_is_seen(self):
        with tempfile.TemporaryDirectory() as tmp:
            os.makedirs(os.path.join(tmp, "crates", "records", "src", "keys"))
            with open(os.path.join(tmp, "crates", "records", "src", "keys", "added.rs"), "w") as f:
                f.write("impl std::error::Error for E {}\npub fn plain() {}\nimpl<R: Read> Held<R> {\n"
                        "    pub fn method(&self) {}\n    fn private() {}\n    pub(crate) fn inside() {}\n}\n")
            self.assertEqual(parity.public_functions(tmp), {"added::plain", "added::Held::method"})


class Generated(unittest.TestCase):
    def test_generated_input_agrees(self):
        day = seed()
        print(f"\nparity: {parity.CALLS} calls of seed {day}")
        calls = parity.generate(day)
        self.assertEqual(len(calls), 20000)
        python = parity.python_answers(calls)
        found = parity.differences(calls, python, parity.rust_answers(EXE, calls))
        self.assertEqual(found, {}, f"seed {day}: {parity.said(found)}")
        # a call that is only ever refused compares nothing
        answered = {name.removesuffix(" floats") for (name, _), answer in zip(calls, python) if answer[0] == "ok"}
        self.assertEqual(sorted(set(parity.COVERS) - answered), [])

    def test_a_difference_shows_no_value(self):
        calls = [("marks::edit_target", '["zq7-secret-input"]'), ("medication::med_key", '["zq7 other"]'),
                 ("medication::med_key", '["zq7 third"]')]
        python = [("ok", '"zq7-python"'), ("ok", '"a"'), ("ok", '"zq7-b"')]
        rust = [("ok", '"zq7-rust"'), ("ok", '"a"'), ("unreadable",)]
        found = parity.differences(calls, python, rust)
        self.assertEqual(found, {"marks::edit_target": [1], "medication::med_key": [2]})
        words = parity.said(found)
        self.assertIn("marks::edit_target", words)
        self.assertIn("medication::med_key: 1 differ, rows 2", words)
        self.assertNotIn("zq7", words)


class Sealed(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = folder.name

    def opened_by_rust(self):
        said = [json.loads(line) for line in parity.run_rust(EXE, ["open", self.folder])]
        return {s["name"]: s.get("ok") for s in said}

    def test_python_opens_what_rust_sealed(self):
        parity.wordlist(self.folder)
        parity.run_rust(EXE, ["seal", self.folder])
        expected = parity.contents(False)
        got = parity.read_sealed(self.folder)
        self.assertEqual(sorted(got), sorted(expected))
        self.assertEqual([n for n in expected if got[n] != expected[n]], [])
        for size in (0, 1, 1 << 20, (2 << 20) + 1):
            for kind in ("sge", "sgs", "file", "copy", "sgeold", "sgsold"):
                self.assertIn(f"{kind}-{size}.bin", expected)

    def test_rust_opens_what_python_sealed_after_resealing(self):
        parity.write_sealed(self.folder)
        expected = parity.contents(True)
        got = self.opened_by_rust()
        self.assertEqual(got.pop("passwords.json"), ",".join(["10,00"] * len(parity.PASSWORDS)))
        self.assertEqual(sorted(got), sorted(expected))
        self.assertEqual([n for n in expected if got[n] != expected[n]], [])
        # what Rust sealed again, Python opens with the current key alone
        again = [n for n in expected if n.startswith("reseal-")]
        self.assertEqual(len(again), 8)
        self.assertEqual([n for n in again if parity.read_resealed(self.folder, n) != expected[n]], [])

    def test_what_is_not_valid_or_current_ends_the_same_on_both_sides(self):
        day = seed()
        calls, python = parity.sealed_calls(self.folder, day)
        found = parity.differences(calls, python, parity.rust_answers(EXE, calls))
        self.assertEqual(found, {}, f"seed {day}: {parity.said(found)}")
        kinds = {}
        for (name, _), answer in zip(calls, python):
            kinds.setdefault(name, set()).add(json.loads(answer[1]) if answer[0] == "ok" else "refused")

        def seen(name, *wanted):
            self.assertTrue(set(wanted) <= {str(k).split(":")[0] for k in kinds[name]}, f"{name}: {len(kinds[name])}")

        for name in ("unseal", "field", "file", "stream", "reseal"):
            seen(f"sealed::{name}", "!unknown", "!damaged")
        # the person's own files are never sealed
        seen("sealed::original", "!Sealed")
        # what Python takes as it is, refused but for the person's own files
        for name in ("unseal", "field", "file", "reseal"):
            seen(f"sealed::{name}", "!notsealed")
        self.assertNotIn("!notsealed", {str(k).split(":")[0] for k in kinds["sealed::original"]})
        seen("sealed::open", "!notsealed", "!damaged")
        seen("sealed::stream", "!notsealed")
        seen("sealed::verify", "00", "10", "11")
        seen("sealed::recovery", "True", "False")
        seen("sealed::phone", "!needs", "!wrong", "!damaged")
        seen("sealed::trailer", "newer", "test", "notours", "!damaged")
        seen("sealed::keyfile", "!missing", "!invalid")
        for name in ("sealed::needs", "sealed::field_needs"):
            seen(name, "True", "False")
        self.assertIn(None, kinds["sealed::totp"])
        self.assertTrue(any(isinstance(k, int) for k in kinds["sealed::totp"]))

    def test_python_verifies_rusts_passwords(self):
        parity.wordlist(self.folder)
        parity.run_rust(EXE, ["seal", self.folder])
        got = parity.check_passwords(self.folder)
        self.assertEqual(got, [(typed, True, False, False) for typed in parity.PASSWORDS])
        self.assertEqual(len(got), 4)


class Zips(unittest.TestCase):
    """What records::write::zip writes, beside what zipfile writes to a stream it can't go back in, as the server does"""

    FILES = (("empty", 0), ("data.json", 200_000), ("documents/Blodpr\u00f8ve \U0001F600.pdf", 5000))

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = folder.name
        parity.run_rust(EXE, ["zip", self.folder])

    def data(self, size):
        return (bytes(range(251)) * (size // 251 + 1))[:size]

    def pythons(self, packed):
        from server.export import _Sink
        sink = _Sink()
        with zipfile.ZipFile(sink, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
            for name, size in self.FILES:
                def info(name):
                    i = zipfile.ZipInfo(name, (2026, 3, 4, 5, 6, 7))
                    i.compress_type = zipfile.ZIP_DEFLATED if packed else zipfile.ZIP_STORED
                    i.external_attr = 0o600 << 16
                    return i
                zf.writestr(info("held/" + name), self.data(size))
                with zf.open(info(name), "w", force_zip64=True) as dst:
                    dst.write(self.data(size))
        return sink.take()

    def test_a_stored_zip_is_pythons_byte_for_byte(self):
        with open(os.path.join(self.folder, "stored.zip"), "rb") as f:
            written = f.read()
        self.assertTrue(written == self.pythons(False))

    def test_zipfile_reads_a_deflated_zip_as_it_reads_its_own(self):
        # the deflated bytes are another library's, so their length and the places after them aren't compared
        said = ("filename", "date_time", "compress_type", "create_system", "create_version", "extract_version",
                "flag_bits", "external_attr", "internal_attr", "extra", "comment", "file_size", "CRC")
        with zipfile.ZipFile(os.path.join(self.folder, "packed.zip")) as ours, \
                zipfile.ZipFile(io.BytesIO(self.pythons(True))) as theirs:
            self.assertIsNone(ours.testzip())
            self.assertEqual([[getattr(i, a) for a in said] for i in ours.infolist()],
                             [[getattr(i, a) for a in said] for i in theirs.infolist()])
            self.assertEqual(len(ours.infolist()), 2 * len(self.FILES))
            for name, size in self.FILES:
                for held in (name, "held/" + name):
                    self.assertTrue(ours.read(held) == self.data(size), held)


# run in a process of its own, with a data folder of its own: the demo, and what the demo has none of
MAKE_COPY = """
import json, os
from server import accounts, atrest, config, crossmatch, crypto, csvmap, db as dbm, demo, doc_sha, doccat, ecg, edits
from server import labmap, lookmarks, oop, profiles as prof, records, unitchoices, uploads

crypto.make_key_file(config.KEY_FILE)
dbm.init()
db = dbm.connect()
atrest.load_pepper(db)
uid, _ = accounts.create(db, "made-up", True, password="a long made up passphrase") or (None, None), None
uid = db.execute("SELECT id FROM users").fetchone()[0]
pid = demo.add(db, uid)
seal = lambda v: crypto.enc(json.dumps(v))
opened = lambda v: json.loads(crypto.dec(v))
events = [opened(r[0]) for r in db.execute("SELECT body FROM events WHERE profile_id=?", (pid,))]
keys = [e["key"] for e in events if e.get("key")][:3]
with dbm.transaction(db):
    db.execute("INSERT INTO edits(profile_id, target, target_key, action, other, other_key, at) VALUES(?, ?, ?, 'merge', ?, ?, 0)",
               (pid, edits.target_hash(keys[0]), crypto.enc(keys[0]), edits.target_hash(keys[1]), crypto.enc(keys[1])))
    db.execute("INSERT INTO cost_marks(profile_id, target, target_key, value, at) VALUES(?, ?, ?, ?, 0)",
               (pid, oop.target_hash(keys[2]), crypto.enc(keys[2]), seal({"hsa": True})))
    sid, body = db.execute("SELECT id, body FROM series WHERE profile_id=? ORDER BY id", (pid,)).fetchone()
    point = opened(db.execute("SELECT body FROM results WHERE series_id=? ORDER BY id", (sid,)).fetchone()[0])
    a = crossmatch.point_key(opened(body), point)
    db.execute("INSERT INTO same_results(profile_id, pair, a_key, b_key, same, at) VALUES(?, ?, ?, ?, 1, 0)",
               (pid, crossmatch.pair_hash(a, a + "x"), crypto.enc(a), crypto.enc(a + "x")))
    db.execute("INSERT INTO labmaps(lookup, importer, source, created_name, created, profile_id) VALUES(?, 'csv', ?, 'made-up', 0, ?)",
               (labmap.lookup("csv", "Made Up Test", "mg/dL", "", pid), seal({"name": "Made Up Test", "unit": "mg/dL", "loinc": ""}), pid))
    unitchoices.write(db, pid, None, "Made Up Test", None, "mg/dL", "apart", "mmol/L")
    headers = ["Date", "Test\\u00a0Name", "Result"]
    db.execute("INSERT INTO csv_maps(profile_id, lookup, mapping, used, created) VALUES(?, ?, ?, 0, 0)",
               (pid, csvmap.lookup(headers), seal({"headers": headers, "columns": {}})))
    db.execute("INSERT INTO look_marks(profile_id, kind, target, value, created) VALUES(?, 'date_ok', ?, ?, 0)",
               (pid, lookmarks.target("event", keys[0], keys[1]), seal({"of": "event", "key": keys[1], "other": keys[0]})))
    ref = {"type": "event", "key": keys[1]}
    db.execute("INSERT INTO doc_links(profile_id, doc_hash, rec_hash, body, state, created) VALUES(?, ?, ?, ?, 'linked', 0)",
               (pid, records.key_hashes(db, [keys[0]])[keys[0]], doccat.rec_hash(db, ref), seal({"doc": keys[0], "rec": ref})))
    upload = db.execute("INSERT INTO uploads(profile_id, created, state) VALUES(?, 0, 'receiving')", (pid,)).lastrowid
    db.execute("INSERT INTO upload_files(upload_id, name, file, path, bytes) VALUES(?, ?, 'made-up', ?, 1)",
               (upload, uploads._key(upload, "Labs/Stra\\u00dfe.PDF"), crypto.enc("Labs/Stra\\u00dfe.PDF")))
    iid, meta = db.execute("SELECT id, meta FROM imports WHERE profile_id=? ORDER BY id", (pid,)).fetchone()
    meta = opened(meta)
    meta.setdefault("familyHistory", []).append({"relation": "Made Up", "conditions": [{"name": "zq7"}]})
    db.execute("UPDATE imports SET meta=? WHERE id=?", (seal(meta), iid))
    doc, path = db.execute("SELECT id, path FROM documents WHERE profile_id=?", (pid,)).fetchone()
    db.execute("UPDATE documents SET sha=? WHERE id=?", (doc_sha.of_file(db, crypto.dec(path)), doc))
db.close()
start = "2026-01-02T09:30:00+00:00"
import datetime
os.makedirs(os.path.join(prof.profile_dir(pid), "watch"), exist_ok=True)
crypto.write_file(os.path.join(prof.profile_dir(pid), "watch", "made-up.json"), json.dumps(
    {"ecg": [{"key": ecg.key("ecg", datetime.datetime.fromisoformat(start)), "type": "ecg", "start": start}]}).encode())
"""

# what the made-up copy has rows of, with a stored key each
STORED = ["lookup::SourceKeys::hash (events.key_hash)", "lookup::SourceKeys::hash (series.key_hash)",
          "lookup::SourceKeys::hash (doc_catalog.key_hash)", "lookup::SourceKeys::hash (doc_links.doc_hash)",
          "lookup::SourceKeys::hash (doc_links.rec_hash)", "marks::edit_target (edits.target)",
          "marks::edit_target (edits.other)", "marks::cost_mark (cost_marks.target)",
          "marks::pair_hash (same_results.pair)", "marks::lab_map (labmaps.lookup)",
          "marks::unit_choice (unit_choices.lookup)", "marks::csv_map (csv_maps.lookup)",
          "marks::look (look_marks.target)", "lookup::DocumentBytes::of (documents.sha)",
          "lookup::file_name (upload_files.name)", "timed::ecg (watch)"]
COMPUTED = ["marks::point_key (results)", "source::build_key (events)", "source::build_day_key (events)",
            "medication::med_key (events)", "source::payment_key (payments)", "prints::family_entry (familyHistory)"]


def prints(folder):
    """{every file and folder in folder: its hash}"""
    out = {}
    for base, folders, files in os.walk(folder):
        for name in folders + files:
            path = os.path.join(base, name)
            out[os.path.relpath(path, folder)] = hashlib.sha256(_bytes(path)).hexdigest() if name in files else ""
    return out


def _bytes(path):
    with open(path, "rb") as f:
        return f.read()


class Copy(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        cls.folder = os.path.join(tmp.name, "data")
        os.makedirs(cls.folder)
        env = {**os.environ, "SANGUITY_DATA": cls.folder, "SANGUITY_KEY_FILE": os.path.join(cls.folder, "data_key"),
               "SANGUITY_BUILD": os.path.join(cls.folder, "build"), "PYTHONPATH": ROOT}
        r = subprocess.run([sys.executable, "-c", MAKE_COPY], env=env, cwd=ROOT, capture_output=True, text=True,
                           timeout=300)
        assert r.returncode == 0, r.stderr

    def run_keys(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = parity.main(["keys", *args])
        return code, out.getvalue(), err.getvalue()

    def test_the_copy_is_not_written(self):
        before = prints(self.folder)
        self.assertNotIn("sanguity.db-wal", before)
        code, out, err = self.run_keys(self.folder)
        self.assertEqual(prints(self.folder), before)
        self.assertEqual(code, 0, out + err)
        rows = {m[1]: (int(m[2]), int(m[3]), int(m[4]))
                for m in re.finditer(r"^(.+?) +(\d+) +(\d+) +(\d+)$", out, re.M)}
        self.assertEqual([label for label in STORED + COMPUTED if label not in rows], [], out)
        self.assertEqual({label: r for label, r in rows.items() if r[1]}, {}, "differences")
        self.assertEqual({label: rows[label] for label in STORED if rows[label][2]}, {}, "not as stored")
        self.assertIn("rows that couldn't be read: 0", out)
        # counts alone: the columns' names, the functions' and numbers
        self.assertIn("documents with no file in the copy, not compared: 0", out)
        self.assertIn("damaged documents, refused by both: 0", out)
        self.assertIn("tables not in the database: none", out)
        for line in out.splitlines()[1:-4]:
            self.assertRegex(line, r"^[A-Za-z_]+(::\w+)+( \([\w.]+\))? +\d+ +\d+ +\d+$")

    @contextlib.contextmanager
    def changed(self):
        """A copy of the copy, and a connection to its database"""
        with tempfile.TemporaryDirectory() as tmp:
            copy = os.path.join(tmp, "copy")
            shutil.copytree(self.folder, copy)
            db = sqlite3.connect(os.path.join(copy, "sanguity.db"))
            try:
                yield copy, db
            finally:
                db.close()

    def test_a_row_that_cannot_be_read_fails_the_run_and_a_missing_table_is_named(self):
        with self.changed() as (copy, db):
            with db:
                db.execute("UPDATE events SET body='enc:1:AAAA' WHERE rowid=(SELECT min(rowid) FROM events)")
                db.execute("DROP TABLE csv_maps")
            db.close()
            code, out, err = self.run_keys(copy)
            self.assertEqual(code, 1, out + err)
            self.assertIn("rows that couldn't be read: 1", out)
            self.assertIn("tables not in the database: csv_maps", out)

    def test_a_copy_with_nothing_to_compare_fails_the_run(self):
        with self.changed() as (copy, db):
            with db:
                for table, in db.execute("SELECT name FROM sqlite_master WHERE type='table' AND name!='meta' "
                                         "AND name NOT LIKE 'sqlite%' AND sql NOT LIKE 'CREATE VIRTUAL%'").fetchall():
                    with contextlib.suppress(sqlite3.OperationalError):   # a table an index keeps for itself
                        db.execute(f"DELETE FROM {table}")
            db.close()
            shutil.rmtree(os.path.join(copy, "profiles"))
            code, out, err = self.run_keys(copy)
            self.assertEqual(code, 1, out + err)
            self.assertIn("not a full comparison: no row was compared\n", out)

    def test_a_missing_table_alone_fails_the_run(self):
        with self.changed() as (copy, db):
            with db:
                db.execute("DROP TABLE csv_maps")
            db.close()
            code, out, err = self.run_keys(copy)
            self.assertEqual(code, 1, out + err)
            self.assertIn("rows that couldn't be read: 0", out)
            self.assertIn("not a full comparison: tables missing: 1\n", out)

    def test_a_document_that_is_not_in_the_copy_fails_the_run(self):
        from server import crypto
        with self.changed() as (copy, db):
            with parity._Keys(crypto.Keyring(os.path.join(copy, "data_key"))._read()):
                named = [crypto.dec(path) for path, in db.execute("SELECT path FROM documents")]
            os.remove(os.path.join(copy, os.path.relpath(named[0], self.folder)))
            db.close()
            code, out, err = self.run_keys(copy)
            self.assertEqual(code, 1, out + err)
            self.assertIn("documents with no file in the copy, not compared: 1", out)
            self.assertIn("not a full comparison: documents not in the copy: 1\n", out)

    def test_a_damaged_document_is_counted_apart(self):
        from server import crypto
        with self.changed() as (copy, db):
            with parity._Keys(crypto.Keyring(os.path.join(copy, "data_key"))._read()):
                named = [crypto.dec(path) for path, in db.execute("SELECT path FROM documents")]
            path = os.path.join(copy, os.path.relpath(named[0], self.folder))
            data = bytearray(_bytes(path))
            data[-1] ^= 1
            with open(path, "wb") as f:
                f.write(data)
            db.close()
            code, out, err = self.run_keys(copy)
            self.assertEqual(code, 0, out + err)
            self.assertIn("damaged documents, refused by both: 1", out)

    def test_a_value_or_document_that_is_not_sealed_is_counted_unread(self):
        from server import crypto
        with self.changed() as (copy, db):
            with parity._Keys(crypto.Keyring(os.path.join(copy, "data_key"))._read()):
                body = crypto.dec(db.execute("SELECT body FROM events ORDER BY rowid LIMIT 1").fetchone()[0])
                path = crypto.dec(db.execute("SELECT path FROM documents").fetchone()[0])
                path = os.path.join(copy, os.path.relpath(path, self.folder))
                plain = crypto.read_file(path)
            with db:
                db.execute("UPDATE events SET body=? WHERE rowid=(SELECT min(rowid) FROM events)", (body,))
            db.close()
            with open(path, "wb") as f:
                f.write(plain)
            code, out, err = self.run_keys(copy)
            self.assertEqual(code, 1, out + err)
            self.assertIn("rows that couldn't be read: 2", out)
            self.assertEqual([line for line in out.splitlines() if re.search(r" [1-9]\d* +\d+$", line)], [], out)

    def test_a_key_twice_in_the_key_file_is_said(self):
        with self.changed() as (copy, db):
            db.close()
            key_file = os.path.join(copy, "data_key")
            lines = _bytes(key_file).split(b"\n")
            with open(key_file, "ab") as f:
                f.write([line for line in lines if line and not line.startswith(b"#")][0] + b"\n")
            code, out, err = self.run_keys(copy)
            self.assertEqual((code, out), (2, ""))
            self.assertIn("a key twice", err)

    def test_a_copy_in_use_or_without_its_key_is_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            copy = os.path.join(tmp, "copy")
            shutil.copytree(self.folder, copy)
            os.rename(os.path.join(copy, "data_key"), os.path.join(tmp, "key"))
            code, out, err = self.run_keys(copy)
            self.assertEqual((code, out), (2, ""))
            self.assertIn("key file", err)
            linked = os.path.join(tmp, "linked")
            os.makedirs(linked)
            os.symlink(os.path.join(self.folder, "sanguity.db"), os.path.join(linked, "sanguity.db"))
            code, out, err = self.run_keys(linked, "--key-file", os.path.join(tmp, "key"))
            self.assertEqual((code, out), (2, ""))
            self.assertIn("a link", err)
            open(os.path.join(copy, "sanguity.db-wal"), "wb").close()
            code, out, err = self.run_keys(copy, "--key-file", os.path.join(tmp, "key"))
            self.assertEqual((code, out), (2, ""))
            self.assertIn("-wal", err)


if __name__ == "__main__":
    unittest.main()
