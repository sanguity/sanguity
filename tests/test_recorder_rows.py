"""The reference recorder's rows, raw and assembled layers (tools/recorder/layers/): every table of a profile is in the
snapshot, a sealed value is never passed over or written sealed, and the snapshot is enough: a profile rebuilt from it
in a new database puts the same records together.

  python3 -m pytest tests/test_recorder_rows.py
"""
import atexit, base64, concurrent.futures, importlib.util, json, os, shutil, subprocess, sys, tempfile, time, types, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
RECORDER = os.path.join(ROOT, "tools", "recorder")
FIXTURES = os.path.join(ROOT, "tests", "fixtures")


def server_env(work):
    """What the server is told of its folders, before it's first imported."""
    at = lambda *parts: os.path.join(work, *parts)   # noqa: E731
    os.environ.update(SANGUITY_DATA=work, SANGUITY_RECORDS=at("records"), SANGUITY_BUILD=at("no-build"),
                      SANGUITY_BACKUPS=at("backups"), SANGUITY_WATCH_FILE=at("watch", "daily.json"),
                      SANGUITY_WATCH_STORE=at("watch"), SANGUITY_WATCH_KEYS=at("watch-keys", "receiver-secrets.json"),
                      SANGUITY_LEGACY_WWW=at("www"), SANGUITY_KEY_FILE=at("keys", "data_key"))
    for name in ("records", "keys"):
        os.makedirs(at(name), exist_ok=True)


def rebuild(case, work):
    """(run in a process of its own) A new database and data folder holding only what case's rows.json says, and the
    records put together from it, printed: {"raw", "assembled"} in the canonical form, and "random", the values given
    out here (the versions, "rev", of what was rebuilt)."""
    with open(os.path.join(case, "case.json"), encoding="ascii") as f:
        about = json.load(f)
    os.environ["TZ"] = about["zone"]
    time.tzset()
    server_env(work)
    sys.path[:0] = [ROOT, RECORDER, os.path.join(ROOT, "tools")]
    import canon, record, still
    from server import atrest, config, crypto, cycle_tracking, db as dbm, records
    with open(config.KEY_FILE, "wb") as f:
        f.write(base64.b64encode(record.KEY) + b"\n")
    with open(os.path.join(case, "rows.json"), encoding="ascii") as f:
        rows = json.loads(f.read().replace("<data>", work),   # (a key of the data's own that begins with ~ has one more)
                          object_hook=lambda d: {k[1:] if k.startswith("~") else k: v for k, v in d.items()})
    import datetime
    instant = datetime.datetime.fromisoformat(about["instant"].replace("Z", "+00:00")).timestamp()
    given = still.hold(instant, 2)
    dbm.init()
    crypto.keyring.load()
    db = dbm.connect()
    dbm.meta_set(db, "pepper", crypto.enc(base64.b64encode(record.PEPPER).decode()))
    atrest.load_pepper(db)
    sys.path.insert(0, os.path.join(RECORDER, "layers"))
    import rows as layer
    sealed = {(t, c) for t, _, c in atrest.FIELDS}
    db.execute("PRAGMA foreign_keys=OFF")
    files, owed = rows.pop("files"), rows.pop("cycle_owed")
    for table, found in rows.items():
        db.execute(f"DELETE FROM {table}")
        for row in found:
            row = dict(row)
            for column, value in row.items():
                if value is None:
                    continue
                if (table, column) in layer.JSON:
                    value = None if value == layer.NULL else value
                    value = json.dumps(value, separators=(",", ":"), ensure_ascii=False)
                row[column] = crypto.enc(value) if (table, column) in sealed else value
            if table == "users":
                row["pw_hash"] = "not recorded"
            db.execute(f"INSERT INTO {table}({', '.join(row)}) VALUES({', '.join('?' * len(row))})", list(row.values()))
    for entry in files:
        path, content = entry["path"], entry["content"]
        os.makedirs(os.path.dirname(path), exist_ok=True)
        if isinstance(content, dict) and list(content) == ["base64"]:
            data = base64.b64decode(content["base64"])
        else:
            data = json.dumps(content, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
        crypto.write_file(path, data)
    pid = rows["profiles"][0]["id"]
    if owed:
        cycle_tracking._set_owed(db, {pid: None})
    out = {"raw": records.assemble(db, pid, raw=True), "assembled": records.assemble(db, pid)}
    out = {name: canon.dumps(value).replace(work, "<data>") for name, value in out.items()}
    print(json.dumps({**out, "random": given.values}))


if __name__ == "__main__" and sys.argv[1:2] == ["--rebuild"]:
    rebuild(*sys.argv[2:])
    sys.exit()

if "server.config" not in sys.modules:   # alone; run with other test files, the app is already set up there
    TMP = tempfile.mkdtemp(prefix="sanguity-rec-rows-test-")
    atexit.register(shutil.rmtree, TMP, True)
    server_env(TMP)
sys.path[:0] = [ROOT, RECORDER, os.path.join(ROOT, "tools")]

import compare, made, make_samples, record   # noqa: E402
from server import accounts, atrest, config, crypto, cycle_tracking, db as dbm, profiles as prof   # noqa: E402


def layer(name):
    spec = importlib.util.spec_from_file_location(f"test_recorder_layer_{name}",
                                                  os.path.join(RECORDER, "layers", name + ".py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


# one case of each importer
FAMILIES = sorted({imp: f"upload/{imp}/{case}" for imp, case, _ in reversed(make_samples.CASES)}.values())
PERSON = "made/person"
# the tables made/person has to put a row in
OF_A_PERSON = ("med_entries", "med_doses", "med_reminders", "med_supply", "cost_plans", "cost_bills", "insurance_plans",
               "family_entries", "followups", "records_requests", "claim_appeals", "visit_preps", "visit_prep_items",
               "journal", "journal_photos", "journal_spots", "edits", "same_results", "cost_marks", "labmaps",
               "labmap_changes", "unit_choices", "look_marks", "csv_maps", "doc_tags", "doc_catalog", "doc_links", "doc_rules", "settings",
               "documents")


def text(folder, name):
    with open(os.path.join(folder, name + ".json"), encoding="ascii") as f:
        return f.read()


def revs(value):
    """Every version ("rev") a recorded value lists."""
    if isinstance(value, dict):
        yield from ([value["rev"]] if isinstance(value.get("rev"), str) and value["rev"] else [])
        value = list(value.values())
    for item in value if isinstance(value, list) else []:
        yield from revs(item)


def differences(case, folder, again):
    """compare.py's, between what was recorded and what was rebuilt: the versions (random in both) paired one for
    one, everything else equal."""
    about = json.loads(text(folder, "case"))
    sides = []
    # only the versions are random here: the rebuild copies every other value, which must then be the same text
    listed = {rev for name in ("raw", "assembled") for rev in revs(json.loads(text(folder, name)))}
    for random, read in (([v for v in about["random"] if v in listed], lambda name: text(folder, name)),
                         (again["random"], again.get)):
        out = tempfile.mkdtemp(prefix="sanguity-rec-pair-")
        atexit.register(shutil.rmtree, out, True)
        os.makedirs(os.path.join(out, *case.split("/")))
        for name in ("raw", "assembled", "case"):
            content = read(name) if name != "case" else json.dumps({**about, "random": random}, indent=1) + "\n"
            with open(os.path.join(out, *case.split("/"), name + ".json"), "w", encoding="ascii") as f:
                f.write(content)
        made.write(out, ROOT, {case: ["assembled", "raw"]}, done=True)
        sides.append(out)
    return [str(d) for d in compare.differences(*sides)]


class Comparison(unittest.TestCase):
    """differences() itself, on a made-up recording: what a writer got wrong isn't taken for another random value."""

    IDS = ("4f9d1c2a7b3e8a60", "b81e6d0c3a9f5274")          # given out as the records were made, then stored
    OLD = ("0a1b2c3d4e5f60718293", "998877665544332211ff")   # the versions recorded
    NEW = ("1122334455667788990a", "a0b1c2d3e4f506172839")   # ...and as rebuilt

    def differs(self, ids, versions):
        def records(ids, versions):
            return json.dumps([{"id": i, "url": f"documents/{i}/a.pdf", "rev": rev} for i, rev in zip(ids, versions)],
                              indent=1) + "\n"
        folder = tempfile.mkdtemp(prefix="sanguity-rec-helper-")
        self.addCleanup(shutil.rmtree, folder, True)
        for name, content in (("case", json.dumps({"random": [*self.IDS, *self.OLD]})),
                              ("raw", records(self.IDS, self.OLD)), ("assembled", records(self.IDS, self.OLD))):
            with open(os.path.join(folder, name + ".json"), "w", encoding="ascii") as f:
                f.write(content)
        rebuilt = records(ids, versions)
        return differences("made/helper", folder, {"raw": rebuilt, "assembled": rebuilt, "random": list(self.NEW)})

    def test_nothing_planted(self):
        self.assertEqual(self.differs(self.IDS, self.NEW), [])

    def test_two_copied_ids_swapped(self):
        self.assertTrue(self.differs(self.IDS[::-1], self.NEW))

    def test_every_recorded_version_kept(self):
        self.assertTrue(self.differs(self.IDS, self.OLD))


class Snapshot(unittest.TestCase):
    """rows.record on a made-up profile, in this process."""

    def setUp(self):
        dbm.init()
        self.db = dbm.connect()
        self.addCleanup(self.db.close)
        crypto.keyring.path = config.KEY_FILE
        if not os.path.exists(config.KEY_FILE):
            crypto.make_key_file(config.KEY_FILE)
        atrest.load_pepper(self.db)
        uid = accounts.create(self.db, f"rows-{self.id()[-40:]}", password="harbour lantern pebble crow")[0]
        pid = prof.create_profile(self.db, "Fictional", uid)
        self.addCleanup(lambda: self.db.execute("DELETE FROM users WHERE id=?", (uid,)))
        self.addCleanup(lambda: self.db.execute("DELETE FROM profiles WHERE id=?", (pid,)))
        self.run_ = types.SimpleNamespace(db=self.db, pid=pid, uid=uid, given=types.SimpleNamespace(values=[]))
        self.rows = layer("rows")

    def add_import(self, meta='{"source":"made up"}', iid=None):
        return self.db.execute("INSERT INTO imports(id, profile_id, at, origin, format, meta) VALUES(?, ?, 1, 'upload', "
                               "'sanguity-data', ?)", (iid, self.run_.pid, crypto.enc(meta))).lastrowid

    def raises(self, *words):
        with self.assertRaises(Exception) as caught:
            self.rows.record(self.run_)
        for word in words:
            self.assertIn(word, str(caught.exception))

    def tables(self):
        return [r[0] for r in self.db.execute("SELECT name FROM sqlite_master WHERE type='table'")]

    def test_every_table_of_a_profile_is_there(self):
        got = self.rows.record(self.run_)
        of_profile = [t for t in self.tables()
                      if any(c["name"] == "profile_id" for c in self.db.execute(f"PRAGMA table_info({t})"))]
        self.assertGreater(len(of_profile), 40)
        self.assertEqual([t for t in of_profile + ["profiles"] if t not in got], [])
        self.assertEqual([t for t in self.tables() if t not in got and t not in self.rows.LEFT_OUT], [])
        self.assertEqual(list(got), [*sorted(set(got) - {"cycle_owed", "files"}), "cycle_owed", "files"])
        self.assertEqual([r["name"] for r in got["profiles"]], ["Fictional"])
        self.assertNotIn("pw_hash", got["users"][0])

    def test_opened_parsed_and_by_primary_key(self):
        high = 900_000
        self.add_import(iid=high + 1)
        self.add_import('{"b":2,"a":[1.0]}', iid=high)
        got = self.rows.record(self.run_)["imports"]
        self.assertEqual([r["id"] for r in got], [high, high + 1])
        self.assertEqual(got[0]["meta"], {"b": 2, "a": [1.0]})
        self.assertEqual(list(got[0]["meta"]), ["b", "a"])

    def test_a_sealed_column_the_server_doesnt_list(self):
        self.db.execute("UPDATE profiles SET watch_file=? WHERE id=?", (crypto.enc("x"), self.run_.pid))
        self.raises("profiles.watch_file")

    def test_a_sealed_value_inside_a_value(self):
        self.add_import(json.dumps({"source": crypto.enc("x")}))
        self.raises("imports.meta")

    def test_a_sealed_value_that_cant_be_opened(self):
        self.db.execute("UPDATE imports SET meta=? WHERE id=?", (crypto.FIELD + "AAAA" * 12, self.add_import()))
        self.raises("imports.meta")

    def test_a_value_that_should_be_json_and_isnt(self):
        self.add_import("not json")
        self.raises("imports.meta")

    def test_a_table_added_later(self):
        for sql, words in (("CREATE TABLE later_thing(id INTEGER PRIMARY KEY, body TEXT)", ["later_thing"]),):
            self.db.execute(sql)
            self.addCleanup(self.db.execute, "DROP TABLE later_thing")
            self.raises(*words)

    def test_a_profile_table_added_later_with_a_sealed_column(self):
        self.db.execute("CREATE TABLE later_notes(id INTEGER PRIMARY KEY, profile_id INTEGER, body TEXT)")
        self.addCleanup(self.db.execute, "DROP TABLE later_notes")
        self.db.execute("INSERT INTO later_notes(profile_id, body) VALUES(?, ?)", (self.run_.pid, crypto.enc("x")))
        self.raises("later_notes.body")

    def account(self, name):
        uid = accounts.create(self.db, name, password="harbour lantern pebble crow")[0]
        self.addCleanup(self.db.execute, "DELETE FROM users WHERE id=?", (uid,))
        return uid

    def test_whoever_made_a_change_is_a_user_there(self):
        gone, other = self.account("rows-gone"), self.account("rows-other")
        self.db.execute("INSERT INTO journal(profile_id, body, created_by, created_name, created) VALUES(?, ?, ?, 'g', 1)",
                        (self.run_.pid, crypto.enc("{}"), gone))
        got = self.rows.record(self.run_)
        self.assertEqual([r["username"] for r in got["users"]][1:], ["rows-gone"])
        self.assertNotIn(other, [r["id"] for r in got["users"]])
        self.assertEqual(list(got["users"][0]), ["id", "username", "is_admin", "disabled", "created"])

    def test_every_column_that_names_an_account_says_so(self):
        for table in self.tables():
            named = {r["from"] for r in self.db.execute(f"PRAGMA foreign_key_list({table})") if r["table"] == "users"}
            columns = {c["name"] for c in self.db.execute(f"PRAGMA table_info({table})")}
            self.assertEqual({c for c in columns if c.endswith("_by") or c == "by_id"} - named, set(), table)

    def test_an_account_column_added_later(self):
        self.db.execute("ALTER TABLE users ADD COLUMN later_column TEXT")
        self.addCleanup(self.db.execute, "ALTER TABLE users DROP COLUMN later_column")
        self.raises("users.later_column")

    def test_bytes(self):
        self.db.execute("UPDATE profiles SET build_mtime=x'00ff' WHERE id=?", (self.run_.pid,))
        self.raises("profiles.build_mtime")

    def test_a_stored_null_is_not_no_value(self):
        self.db.execute("INSERT INTO settings(key, profile_id, value, changed) VALUES('made.null', ?, 'null', 1)",
                        (self.run_.pid,))
        row = next(r for r in self.rows.record(self.run_)["settings"] if r["key"] == "made.null")
        self.assertEqual((row["value"], row["sealed"]), (self.rows.NULL, None))
        self.assertIsNotNone(self.rows.NULL)

    def test_a_deletion_of_cycle_records_owed(self):
        self.assertIs(self.rows.record(self.run_)["cycle_owed"], False)
        cycle_tracking._set_owed(self.db, {self.run_.pid: None})
        self.addCleanup(cycle_tracking._set_owed, self.db, {})
        self.assertIs(self.rows.record(self.run_)["cycle_owed"], True)
        dbm.meta_set(self.db, cycle_tracking.OWED, crypto.FIELD + "AAAA" * 12)
        self.addCleanup(dbm.meta_set, self.db, cycle_tracking.OWED, None)
        self.raises("meta.cycle_owed")

    def files(self, *names):
        """Made-up sealed files in the profile's folder."""
        top = prof.profile_dir(self.run_.pid)
        os.makedirs(os.path.join(top, "made"), exist_ok=True)
        self.addCleanup(shutil.rmtree, top, True)
        paths = [os.path.join(top, "made", name) for name in names]
        for path in paths:
            crypto.write_file(path, b"made up")
        return paths

    def test_a_plain_file_is_refused_but_an_original_document_elsewhere(self):
        sealed, = self.files("sealed")
        plain = os.path.join(os.path.dirname(sealed), "plain.txt")
        with open(plain, "wb") as f:
            f.write(b"made up, not sealed")
        self.raises(f"files: {plain}", "plain")
        self.document("made-inside", plain)
        self.raises(f"documents: {plain}", "plain")
        os.remove(plain)
        folder = tempfile.mkdtemp(prefix="sanguity-rec-rows-original-")
        self.addCleanup(shutil.rmtree, folder, True)
        original = os.path.join(folder, "original.pdf")
        with open(original, "wb") as f:
            f.write(b"made up, as the person's folder holds it")
        self.document("made-outside", original)
        content = {f["path"]: f["content"] for f in self.rows.record(self.run_)["files"]}[original]
        self.assertEqual(base64.b64decode(content["base64"]), b"made up, as the person's folder holds it")

    def document(self, doc, path):
        self.db.execute("INSERT INTO documents(id, profile_id, path, ext) VALUES(?, ?, ?, 'pdf')",
                        (doc, self.run_.pid, crypto.enc(path)))
        self.addCleanup(self.db.execute, "DELETE FROM documents WHERE id=?", (doc,))

    def test_no_order_comes_from_a_random_name(self):
        ids = ["zzzzzzzz-first", "aaaaaaaa-second"]
        names = ["ffffffff11111111", "0000000022222222", "9999999933333333.b", "1111111144444444.a"]
        self.run_.given.values += [*ids, *(n.split(".")[0] for n in names)]
        paths = self.files(*names)
        self.document(ids[0], paths[0])
        self.document(ids[1], paths[1])
        got = self.rows.record(self.run_)
        self.assertEqual([r["id"] for r in got["documents"]], ids)   # as they were added
        # the documents' files as the documents are, then the ones nothing names by what of them isn't random
        self.assertEqual([f["path"] for f in got["files"]], [paths[0], paths[1], paths[3], paths[2]])

    def test_an_order_that_cant_be_told(self):
        names = ["ffffffff11111111", "0000000022222222"]
        self.run_.given.values += names
        self.files(*names)
        self.raises("files", "order", *names)

    def test_every_table_in_the_order_of_a_text_is_looked_at(self):
        got = self.rows.record(self.run_)
        of_text = {t for t in got if t in self.tables()
                   and any(c["pk"] and c["type"] != "INTEGER" for c in self.db.execute(f"PRAGMA table_info({t})"))}
        self.assertEqual(of_text, {"connect_pending", "document_text", "documents", "notify_optins", "upload_files"})
        self.db.execute("CREATE TABLE later_named(id TEXT PRIMARY KEY, profile_id INTEGER)")
        self.addCleanup(self.db.execute, "DROP TABLE later_named")
        self.raises("later_named")

    def test_a_file_that_cant_be_opened(self):
        folder = os.path.join(prof.profile_dir(self.run_.pid), "watch")
        os.makedirs(folder, exist_ok=True)
        self.addCleanup(shutil.rmtree, prof.profile_dir(self.run_.pid), True)
        with open(os.path.join(folder, "daily.json"), "wb") as f:
            f.write(crypto.MAGIC + bytes(40))
        self.raises("daily.json")


class Recorded(unittest.TestCase):
    """One case of each importer recorded, and each rebuilt from its rows alone."""

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp(prefix="sanguity-rec-rows-out-")
        cls.addClassCleanup(shutil.rmtree, cls.tmp, True)

        def one(case):
            out = os.path.join(cls.tmp, case.replace("/", "_"))
            run = subprocess.run([sys.executable, "-B", os.path.join(RECORDER, "record.py"), "--code", ROOT,
                                  "--fixtures", FIXTURES, "--out", out, "--case", case, "--whole", "--any-versions"],
                                 capture_output=True, text=True, timeout=600)
            return case, run, os.path.join(out, *case.split("/"))
        with concurrent.futures.ThreadPoolExecutor(4) as pool:
            cls.cases = list(pool.map(one, [*FAMILIES, PERSON]))

    def test_each_was_recorded(self):
        for case, run, folder in self.cases:
            with self.subTest(case):
                self.assertEqual(run.returncode, 0, run.stderr)
                for name in ("rows", "raw", "assembled"):
                    self.assertNotEqual(text(folder, name), "null\n", name)

    def test_documents_are_in_the_data_folder(self):
        paths = [r["path"] for _, _, folder in self.cases for r in json.loads(text(folder, "rows"))["documents"]]
        self.assertTrue(paths)
        self.assertEqual([p for p in paths if not p.startswith("<data>/")], [])

    def test_other_random_values_give_the_same(self):
        case = next(c for c in FAMILIES if c.startswith("upload/epic-mychart/"))
        folder = next(f for name, _, f in self.cases if name == case)
        other = os.path.join(self.tmp, "other-seed")
        shutil.copytree(RECORDER, os.path.join(other, "recorder"), ignore=shutil.ignore_patterns("__pycache__"))
        shutil.copy(os.path.join(ROOT, "tools", "make_samples.py"), other)
        script = os.path.join(other, "recorder", "record.py")
        with open(script, encoding="utf-8") as f:
            source = f.read()
        self.assertIn("\nSEED = 1\n", source)
        with open(script, "w", encoding="utf-8") as f:
            f.write(source.replace("\nSEED = 1\n", "\nSEED = 2\n"))
        out = os.path.join(other, "out")
        run = subprocess.run([sys.executable, "-B", script, "--code", ROOT, "--fixtures", FIXTURES, "--out", out,
                              "--case", case, "--whole", "--any-versions"], capture_output=True, text=True, timeout=600)
        self.assertEqual(run.returncode, 0, run.stderr)
        first = os.path.dirname(folder)
        for _ in case.split("/")[1:]:
            first = os.path.dirname(first)
        self.assertNotEqual(text(folder, "case"), text(os.path.join(out, *case.split("/")), "case"))
        found = compare.differences(first, out, case=case)
        self.assertEqual([str(d) for d in found if d.layer in ("rows", "raw", "assembled")], [])

    def test_the_watch_data_is_there(self):
        folder = next(f for case, _, f in self.cases if case.startswith("upload/apple-health/"))
        files = {f["path"]: f["content"] for f in json.loads(text(folder, "rows"))["files"]}
        watch = [content for path, content in files.items() if path.endswith("/watch/daily.json")]
        self.assertTrue(watch and watch[0]["metrics"])

    def person(self, name):
        folder = next(f for case, _, f in self.cases if case == PERSON)
        return json.loads(text(folder, name))

    def test_a_persons_own_data_is_there(self):
        rows = self.person("rows")
        self.assertEqual([t for t in OF_A_PERSON if not rows[t]], [])
        self.assertTrue(rows["cycle_owed"])
        members = {r["user_id"] for r in rows["memberships"]}
        gone = {r["id"] for r in rows["users"]} - members
        self.assertEqual(len(gone), 1)
        for table in ("edits", "same_results", "cost_marks"):
            self.assertEqual({r["created_by"] for r in rows[table]}, gone, table)
        paths = [f["path"] for f in rows["files"]]
        watch = rows["profiles"][0]["watch_file"]
        self.assertTrue(watch.startswith("<data>/watch/"), watch)   # the receiver's, not in the profile's folder
        beside = watch.rsplit("/", 1)[0]
        for path in (watch, beside + "/cycle.json", beside + "/ecg/0123456789abcdef.json.gz",
                     "<data>/records/made/letter.html", "<data>/records/made/picture.png"):
            self.assertIn(path, paths)
        self.assertEqual([f for f in rows["files"] if f["path"].endswith(".gz") and list(f["content"]) != ["base64"]], [])
        self.assertTrue([r for r in rows["settings"] if r["sealed"] is not None])
        self.assertTrue([r for r in rows["settings"] if r["value"] == {"~~null": "json"}])   # as written

    def test_every_version_is_among_the_random_values(self):
        found = [*revs(self.person("raw")), *revs(self.person("assembled"))]
        journal = {e["rev"] for name in ("raw", "assembled") for e in self.person(name)["journal"]}   # of its content
        self.assertGreater(len(set(found) - journal), 8)
        self.assertEqual(set(found) - journal - set(self.person("case")["random"]), set())

    def test_the_rows_are_enough(self):
        for case, _, folder in self.cases:
            with self.subTest(case):
                work = os.path.realpath(tempfile.mkdtemp(prefix="sanguity-rec-rebuild-"))
                self.addCleanup(shutil.rmtree, work, True)
                run = subprocess.run([sys.executable, "-B", os.path.abspath(__file__), "--rebuild", folder, work],
                                     capture_output=True, text=True, timeout=600)
                self.assertEqual(run.returncode, 0, run.stderr)
                again = json.loads(run.stdout.splitlines()[-1])
                self.assertEqual(differences(case, folder, again), [])


if __name__ == "__main__":
    unittest.main()
