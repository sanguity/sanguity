#!/usr/bin/env python3
"""The reference recorder's folder layer (tools/recorder/layers/folder.py, cases/folder.py): whole data folders as the
server writes them. Every table of the database is recorded, every sealed column has a text its writer made, a new table
stops the recording, a second recording with the same
random values and another hash seed says the same, and the copies kept for the Rust store
(crates/store/tests/data/recorded/) stay small and open with the keys beside them. Made-up data only.

  python3 tests/test_recorder_folder.py
"""
import base64, hashlib, io, json, os, re, shutil, sqlite3, subprocess, sys, tarfile, tempfile, unittest

from test_recorder_record import FIXTURES, RECORDER, ROOT, recorded, value

sys.path.insert(0, ROOT)
sys.path.insert(0, RECORDER)
sys.path.insert(0, os.path.join(RECORDER, "layers"))
import commits, compare, folder   # noqa: E402
from server import atrest, crypto   # noqa: E402

RECORDED = os.path.join(ROOT, "crates", "store", "tests", "data", "recorded")
OLD = ("0.2.0", "0.2.1", "0.3.0", "0.3.7", "0.4.0")
CASES = ("new", *("old-" + v for v in OLD), "full", "restores", "stops")
WHY = {"kept": None, "none": "none", "unreadable": "unreadable", "other": "other", "rollback": "none",
       "deleted": None, "revoked": None}
AT = 1794744000   # the cases' instant, 2026-11-15T12:00Z
# tables whose rows come from the server's own writers
WRITTEN_BY_SERVER = {"backup_runs", "notify_optins", "notify_sent", "offsite_copies", "offsite_runs", "passkeys",
                     "signin_failures", "update_runs"}
# columns whose writer takes no letter outside ASCII, or makes the value itself
ASCII_ONLY = {"users.totp_secret", "users.totp_pending", "connect_pending.verifier", "notify_topics.topic",
              "outside_contacts.host", "cost_plans.body", "sync_removed.row", "connections.report"}


def record(out, *cases, code=ROOT, seed="0", recorder=RECORDER):
    pattern = "folder/" + (cases[0] if len(cases) == 1 else "*")
    return recorded(out, "--case", pattern, "--layer", "folder", "--jobs", "1", code=code, seed=seed,
                    recorder=recorder)


class Folders(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp(prefix="sanguity-folder-test-")
        cls.addClassCleanup(shutil.rmtree, cls.tmp, True)
        cls.out = os.path.join(cls.tmp, "one")
        run = record(cls.out)
        assert run.returncode == 0, run.stdout + run.stderr[-8000:]

    def got(self, case):
        return value(self.out, "folder/" + case, "folder")

    def test_every_table_is_recorded(self):
        got = self.got("full")
        names = [name for kind, name, *_ in got["sql"] if kind == "table"]
        self.assertEqual(len(set(names) - {"sqlite_sequence"}), 68)
        self.assertEqual(sorted(got["tables"]), sorted(names))
        import rows   # noqa: E402
        for name, table in got["tables"].items():
            self.assertGreater(len(table["rows"]), 0, name)
            self.assertEqual(table["layer"], "folder" if name in rows.LEFT_OUT else "rows", name)

    def test_every_sealed_column_has_a_text(self):
        texts = self.got("full")["texts"]
        columns = sorted(f"{t}.{c}" for t, _, c in atrest.FIELDS)
        self.assertEqual(len(columns), 70)
        self.assertEqual(sorted(texts), columns)
        ring = crypto.Keyring(self.key())
        was, crypto.keyring = crypto.keyring, ring
        self.addCleanup(setattr, crypto, "keyring", was)
        for column, said in texts.items():
            self.assertTrue(said["values"], column)
            self.assertTrue(said["styles"], column)
            for one in said["values"]:
                self.assertEqual(crypto.dec(one["stored"]), one["text"], column)
            if column not in ASCII_ONLY:
                self.assertTrue(any(not v["text"].isascii() or "\\u00" in v["text"] for v in said["values"]), column)

    def key(self):
        path = os.path.join(self.tmp, "key")
        if not os.path.exists(path):
            with open(path, "wb") as f:
                f.write(base64.b64encode(bytes(range(32))) + b"\n")
        return path

    def test_a_new_install(self):
        got = self.got("new")
        self.assertEqual(got["version"], 78)
        self.assertEqual(json.loads(got["meta"]["ready_for_0.5.0"]["value"])["owed"], [])
        self.assertTrue(got["meta"]["pepper"]["sealed"])
        files = {name: mode for name, mode, _ in got["files"]}
        self.assertEqual(files["sanguity.db"], "600")
        self.assertIn("app.lock", files)
        self.assertEqual(got["ready"], "Ready for 0.5.0: yes")

    def test_each_old_install_is_settled(self):
        for version in OLD:
            with self.subTest(version):
                got = self.got("old-" + version)
                self.assertEqual((got["version"], got["ready"]), (78, "Ready for 0.5.0: yes"))
                path = os.path.join(self.out + ".inputs", "folder", f"old-{version}", "folder.tar.gz")
                with tarfile.open(path) as tar:
                    names = tar.getnames()
                self.assertIn("data/sanguity.db", names)
                self.assertIn("key", names)

    def test_recorded_twice_is_the_same(self):
        two = os.path.join(self.tmp, "two")
        run = record(two, seed="1")   # another hash seed, the same random values
        self.assertEqual(run.returncode, 0, run.stdout + run.stderr[-8000:])
        self.assertEqual([str(d) for d in compare.differences(self.out, two)], [])
        self.assertEqual(folder.differing(self.collected(self.out, "a"), self.collected(two, "b")), [])

    def collected(self, out, name):
        dest = os.path.join(self.tmp, "collected-" + name)
        if not os.path.isdir(dest):
            folder.collect(out, dest, ROOT)
        return dest

    def test_the_committed_copies_are_this_recording(self):
        self.assertEqual(folder.differing(RECORDED, self.collected(self.out, "a")), [])

    def test_a_changed_activity_line_is_seen(self):
        changed = os.path.join(self.tmp, "changed-line")
        shutil.copytree(RECORDED, changed)
        path = os.path.join(changed, "activity.json")
        with open(path, encoding="utf-8") as f:
            lines = json.load(f)
        self.assertEqual(len(lines["rows"]), 11)
        for row in lines["rows"]:   # a sealed text is there where, and only where, there is something it opens to
            self.assertEqual(row["detail"] is None, row["opened"] is None)
        self.assertEqual(folder.differing(changed, RECORDED), [])
        for change in ({"opened": "{}"}, {"detail": None}):
            with self.subTest(change), open(path, "w", encoding="utf-8") as f:
                json.dump({**lines, "rows": [*lines["rows"][:-1], {**lines["rows"][-1], **change}]}, f)
            self.assertEqual(folder.differing(changed, RECORDED), ["activity.json"])

    def test_a_changed_copy_is_seen(self):
        changed = os.path.join(self.tmp, "changed")
        shutil.copytree(RECORDED, changed)
        path = os.path.join(changed, "new.json")
        with open(path, encoding="ascii") as f:
            text = f.read()
        self.assertIn('"version": 78', text)
        with open(path, "w", encoding="ascii", newline="\n") as f:
            f.write(text.replace('"version": 78', '"version": 77'))
        self.assertEqual(folder.differing(changed, RECORDED), ["new.json"])

    def test_a_changed_member_of_an_archive_is_seen(self):
        changed = os.path.join(self.tmp, "changed-archive")
        shutil.copytree(RECORDED, changed)
        path = os.path.join(changed, "new", "folder.tar.gz")
        with tarfile.open(path) as tar:
            members = [(m, tar.extractfile(m).read() if m.isreg() else None) for m in tar.getmembers()]
        self.assertIn("key", [m.name for m, _ in members])
        with tarfile.open(path, "w:gz") as tar:
            for member, body in members:
                if member.name == "key":
                    body = base64.b64encode(bytes(32)) + b"\n"
                    member.size = len(body)
                tar.addfile(member, None if body is None else io.BytesIO(body))
        self.assertEqual(folder.differing(changed, RECORDED), ["new/folder.tar.gz"])

    def test_the_update_is_of_the_reference_version(self):
        tables = self.got("full")["tables"]
        self.assertEqual([row["from_version"] for row in tables["update_runs"]["rows"]], ["0.4.2"])
        said = {row["action"]: row["detail"]["from"] for row in tables["activity"]["rows"]
                if row["action"].startswith("update.")}
        self.assertEqual(said, {"update.request": "0.4.2", "update.fail": "0.4.2"})

    def test_the_passkey_holds_a_public_key_as_a_browser_gives_it(self):
        from webauthn.helpers import decode_credential_public_key
        from cryptography.hazmat.primitives.asymmetric import ec
        key = bytes.fromhex("a5010203262001215820515c3d6eb9e396b904d3feca7f54fdcd0cc1e997bf375dca515ad0a6c3b4035f22"
                            "58204536be3a50f318fbf9a5475902a221502bef0d57e08c53b2cc0a56f17d9f9354")
        read = decode_credential_public_key(key)
        self.assertEqual((read.kty, read.alg, read.crv), (2, -7, 1))   # an ES256 key on P-256
        ec.EllipticCurvePublicNumbers(int.from_bytes(read.x, "big"), int.from_bytes(read.y, "big"),
                                      ec.SECP256R1()).public_key()   # a point of the curve
        rows = self.got("full")["tables"]["passkeys"]["rows"]
        self.assertEqual([row["public_key"] for row in rows], [{"bytes": [len(key), hashlib.sha256(key).hexdigest()]}])

    def test_the_clocks_are_the_cases(self):
        path = os.path.join(self.out + ".inputs", "folder", "old-0.3.7", "folder.tar.gz")
        with tarfile.open(path) as tar:
            body = tar.extractfile("data/sanguity.db").read()
        db = sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        db.deserialize(body[:18] + b"\x01\x01" + body[20:])   # (a WAL database's header, as one file)
        self.assertEqual({at for (at,) in db.execute("SELECT at FROM news_seen")}, {AT})
        path = os.path.join(self.out + ".inputs", "folder", "stops", "9.tar.gz")
        with tarfile.open(path) as tar:
            aside = {n.split("/")[1] for n in tar.getnames() if n.startswith("data/before-restore-")}
        self.assertEqual(aside, {"before-restore-20261115-120000"})

    def test_generated_keys_are_said_to_be_for_tests(self):
        for case in ("new", "stops"):
            self.assertIn("made for tests", self.got(case)["key"], case)

    def test_rows_written_by_the_server_and_rows_that_are_filler(self):
        got = self.got("full")
        self.assertEqual(sorted(WRITTEN_BY_SERVER & set(got["filler"])), [])
        self.assertLessEqual(set(got["filler"]), set(got["tables"]))
        with open(os.path.join(RECORDED, "README.md"), encoding="utf-8") as f:
            said = f.read()
        for table in got["filler"]:
            self.assertIn(f"`{table}`", said)

    def test_a_new_table_stops_the_recording(self):
        code = os.path.join(self.tmp, "code")
        shutil.copytree(os.path.join(ROOT, "server"), os.path.join(code, "server"),
                        ignore=shutil.ignore_patterns("__pycache__"))
        for name in ("requirements.txt", "lab-aliases.json", "lab-test-pages.json", "condition-presets.json",
                     "explanations.json"):
            shutil.copy(os.path.join(ROOT, name), code)
        with open(os.path.join(code, "server", "db.py"), "a", encoding="utf-8") as f:
            f.write('\nSCHEMA.append("CREATE TABLE made_up_new(id INTEGER PRIMARY KEY);")\n')
        out = os.path.join(self.tmp, "new-table")
        run = record(out, "new", code=code)
        self.assertEqual(run.returncode, 1, run.stdout + run.stderr[-4000:])
        self.assertIn("made_up_new", json.dumps(value(out, "folder/new", "folder")))


    def test_each_folder_has_its_backup(self):
        for case in ("new", *("old-" + v for v in OLD), "full"):
            with self.subTest(case):
                got = self.got(case)["backup"]
                path = os.path.join(self.out + ".inputs", "folder", case, "backup", got["name"])
                with tarfile.open(path) as tar:
                    members = [[m.name, format(m.mode, "o")] for m in tar.getmembers()]
                self.assertEqual(got["members"], members)
                self.assertEqual(members[-1][0], "manifest.json")
                self.assertIn(["sanguity.db", "600"], members)
                self.assertEqual(got["seal"], True)
                self.assertGreater(got["counts"]["meta"], 0)
        names = [name for name, _ in self.got("full")["backup"]["members"]]
        self.assertTrue(any(name.startswith("watch/") for name in names))
        self.assertTrue(any(name.startswith("server/") for name in names))

    def test_every_kind_of_today_is_restored_over(self):
        got = self.got("restores")
        self.assertEqual(sorted(got["restores"]), sorted(WHY))
        for name, restore in got["restores"].items():
            with self.subTest(name):
                self.assertIsNone(restore["refused"])
                self.assertEqual(restore["access"]["why"], WHY[name])
                self.assertIn("sessions", restore["result"])
                self.assertEqual(restore["journal"][-1], "removed")
                self.assertTrue(restore["journal"][0]["aside"].startswith("before-restore-"))
        kept = got["restores"]["kept"]
        self.assertTrue(kept["access"]["kept"])
        for table in ("memberships", "share_links", "profiles", "activity"):
            self.assertIn(table, kept["today"], table)
        self.assertIn("carried", got["restores"]["rollback"]["access"])
        self.assertTrue(got["restores"]["deleted"]["access"]["back"])
        revoked = got["restores"]["revoked"]
        for table in ("devices", "calendar_feeds"):
            self.assertIn(table, revoked["today"], table)
            self.assertIn(table, revoked["result"], table)

    def test_a_stop_with_phone_data_being_handed_over(self):
        stop = self.got("stops")["phone"]
        self.assertTrue(stop["journal"]["watch"].startswith("watch-restored-"))
        self.assertEqual(stop["put_back"], "today")
        path = os.path.join(self.out + ".inputs", "folder", "stops", "phone.tar.gz")
        with tarfile.open(path) as tar:
            self.assertTrue(any(n.startswith("data/watch-restored-") for n in tar.getnames()))

    def test_every_stop_is_put_back(self):
        got = self.got("stops")
        self.assertGreater(len(got["stops"]), 5)
        self.assertEqual(sum(stop["after"] == "move" for stop in got["stops"]), 4)   # the database and three folders
        for n, stop in enumerate(got["stops"]):
            with self.subTest(n):
                self.assertIn("aside", stop["journal"])
                self.assertEqual(stop["put_back"], "tidied" if stop["journal"].get("done") else "today")
                path = os.path.join(self.out + ".inputs", "folder", "stops", f"{n}.tar.gz")
                with tarfile.open(path) as tar:
                    self.assertIn("data/restore-under-way.json", tar.getnames())


class Transactions(unittest.TestCase):
    def test_every_transaction_is_listed(self):
        opened = re.compile(r"\bwith\b.*\b(?:dbm?\.)?(?:transaction|step)\(")
        places = set()
        for folder, _, names in os.walk(os.path.join(ROOT, "server")):
            for name in names:
                if name.endswith(".py"):
                    path = os.path.join(folder, name)
                    with open(path, encoding="utf-8") as f:
                        places |= {f"{os.path.relpath(path, ROOT).replace(os.sep, '/')}:{n}"
                                   for n, line in enumerate(f, 1) if opened.search(line)}
        self.assertEqual(len(places), 262)
        header, *rows = [line.split("\t") for line in commits.written(ROOT).splitlines()]
        self.assertEqual(header, list(commits.COLUMNS))
        listed = {row[0] for row in rows if row[2] in ("transaction", "step")}
        self.assertEqual(sorted(listed), sorted(places))
        self.assertEqual(sorted(row[1] for row in rows if row[2] == "BEGIN"),
                         ["Rescue.__init__", "_carry_activity", "_ready", "_snapshot"])
        undo = next(row for row in rows if row[1] == "undo" and "history.py" in row[0])
        self.assertLessEqual({"imports", "import_undos", "activity", "events"}, set(undo[3].split()))


class Columns(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        header, *rows = [line.split("\t") for line in commits.written(ROOT).splitlines()]
        cls.rows = {row[0]: dict(zip(header, row)) for row in rows}

    def row(self, place):
        return self.rows["server/" + place]

    def test_a_call_through_a_value_is_marked(self):
        self.assertIn("call:act", " ".join(self.row("main.py:1934").values()).split())
        self.assertIn("call:note", " ".join(self.row("backup_jobs.py:373").values()).split())

    def test_a_delete_reaches_the_tables_its_keys_take_along(self):
        self.assertLessEqual({"profiles", "memberships", "journal", "events"},
                             set(self.row("profiles.py:395")["tables"].split()))
        self.assertLessEqual({"users", "sessions", "passkeys", "recovery_codes"},
                             set(self.row("accounts.py:288")["tables"].split()))

    def test_functions_that_call_each_other_reach_the_same_tables(self):
        self.assertIn("settings", self.row("doccat.py:1588")["tables"].split())

    def test_files_inside_and_files_after_are_apart(self):
        self.assertEqual(commits.COLUMNS, ("place", "function", "opens", "tables", "files", "files_after", "after"))

    def test_the_keys_are_the_schemas(self):
        """What the reader takes from db.py's statements is what SQLite says of the recorded schema."""
        with open(os.path.join(RECORDED, "new.json"), encoding="ascii") as f:
            sql = json.load(f)["sql"]
        db = sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        for kind, name, _, statement in sql:
            if kind == "table" and name != "sqlite_sequence":
                db.execute(statement)
        real = set()
        for (child,) in db.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall():
            for r in db.execute(f'PRAGMA foreign_key_list("{child}")'):
                if r[6] in ("CASCADE", "SET NULL", "SET DEFAULT"):
                    real.add((r[2], child, r[6]))
        with open(os.path.join(ROOT, "server", "db.py"), encoding="utf-8") as f:
            self.assertEqual(commits.taken_along(f.read()), real)


class Measuring(unittest.TestCase):
    def test_each_step_has_its_time_and_memory(self):
        """With the demo in place of the ten years of records, once."""
        run = subprocess.run([sys.executable, "-B", os.path.join(RECORDER, "measure.py"), "--code", ROOT,
                              "--runs", "1", "--demo"], capture_output=True, text=True, timeout=600)
        self.assertEqual(run.returncode, 0, run.stderr[-4000:])
        got = json.loads(run.stdout)
        self.assertEqual(list(got["steps"]), ["open", "read", "back up", "check", "restore", "at rest"])
        for name, step in got["steps"].items():
            self.assertGreater(step["mb"], 10, name)
            self.assertEqual(step["seconds"] is None, name == "at rest", name)
            self.assertEqual(step["baseline_mb"] is None, name == "at rest", name)
            if name != "at rest":
                self.assertLessEqual(step["baseline_mb"], step["mb"], name)
        self.assertGreater(got["events"], 10)


class Archives(unittest.TestCase):
    """What two recordings of an archive have to agree in."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="sanguity-archive-test-")
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def database(self, value):
        """(database, -wal) of a database whose one row is still in the -wal."""
        path = os.path.join(self.tmp, f"{value}.db")
        db = sqlite3.connect(path, isolation_level=None)
        try:
            db.execute("PRAGMA journal_mode=WAL")
            db.execute("PRAGMA wal_autocheckpoint=0")
            db.execute("CREATE TABLE t(v TEXT)")
            db.execute("PRAGMA wal_checkpoint(TRUNCATE)")
            db.execute("INSERT INTO t VALUES(?)", (value,))
            with open(path, "rb") as f, open(path + "-wal", "rb") as w:
                return f.read(), w.read()
        finally:
            db.close()

    def rows(self, *members):
        path = os.path.join(self.tmp, "a.tar.gz")
        with tarfile.open(path, "w:gz") as tar:
            for name, body in members:
                info = tarfile.TarInfo(name)
                info.size = len(body)
                tar.addfile(info, io.BytesIO(body))
        return {name: tables for name, _, tables in folder._archive(path)[1]}

    def test_the_rows_of_a_wal_are_read(self):
        database, wal = self.database("in the wal")
        got = self.rows(("data/a.db", database), ("data/a.db-wal", wal))
        self.assertEqual(got["data/a.db"][0][2], ["('in the wal',)"])

    def test_a_wal_is_its_databases_wherever_it_is(self):
        one, two = self.database("one"), self.database("two")
        got = self.rows(("data/a.db-wal", one[1]), ("data/b.db", two[0]), ("data/a.db", one[0]), ("key", b"made-up"),
                        ("data/b.db-wal", two[1]))
        self.assertEqual({name: tables[0][2] for name, tables in got.items()},
                         {"data/a.db": ["('one',)"], "data/b.db": ["('two',)"]})


class Committed(unittest.TestCase):
    """The copies in the repository."""

    def files(self):
        return [os.path.join(folder, name) for folder, _, names in os.walk(RECORDED) for name in names]

    def test_small(self):
        sizes = {path: os.path.getsize(path) for path in self.files()}
        self.assertTrue(sizes)
        self.assertEqual([p for p, n in sizes.items() if n >= 1024 ** 2], [])
        self.assertLess(sum(sizes.values()), 5 * 1024 ** 2)

    def test_the_texts_open_with_the_key_beside_them(self):
        ring = crypto.Keyring(os.path.join(RECORDED, "key"))
        was, crypto.keyring = crypto.keyring, ring
        self.addCleanup(setattr, crypto, "keyring", was)
        with open(os.path.join(RECORDED, "full.json"), encoding="ascii") as f:
            texts = json.load(f)["texts"]
        for column, said in texts.items():
            for one in said["values"]:
                self.assertEqual(crypto.dec(one["stored"]), one["text"], column)

    def test_the_commit_points_are_the_sources(self):
        with open(os.path.join(RECORDED, "commits.tsv"), encoding="utf-8") as f:
            self.assertEqual(f.read(), commits.written(ROOT))

    def test_nothing_ignored(self):
        """Every file there is one git would take."""
        run = subprocess.run(["git", "-C", ROOT, "check-ignore", "--no-index", *self.files()],
                             capture_output=True, text=True)
        self.assertEqual(run.stdout, "")


if __name__ == "__main__":
    unittest.main()
