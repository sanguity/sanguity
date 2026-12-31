#!/usr/bin/env python3
"""The packed old installs (tests/fixtures/old-installs/, made once by tools/recorder/old_installs.py): each holds only
relative, ordinary files with no owner or time in their headers, and is the very file that was made; its schema is its
release's; today's code opens a copy, brings it to today's schema, opens every sealed file, assembles as many of
everything as the release's own code did and keeps what a schema step moves; its backup restores to the same records.
And the tool takes only a release's tag.

  python3 tests/test_recorder_old.py
"""
import hashlib, io, json, os, re, shutil, sqlite3, subprocess, sys, tarfile, tempfile, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FIXTURES = os.path.join(ROOT, "tests", "fixtures", "old-installs")
TOOL = os.path.join(ROOT, "tools", "recorder", "old_installs.py")
SCHEMAS = {"0.2.0": 59, "0.2.1": 59, "0.3.0": 60, "0.3.7": 63, "0.4.0": 78, "0.4.2": 78}
MOST_BYTES = 2_600_000   # all of them together: what a public repository was agreed to hold
# each archive as it was made: they aren't repeatable, so a changed byte anywhere is damage (or a new one, made on
# purpose, with its sum written here)
SHA256 = {
    "0.2.0": "c38915cc2f075c51dd9ac0a9c35e29238c1c5940afee167a5312c451adfbba41",
    "0.2.1": "282b4b37f88df4ba46e083ccc0a5dfa9444c0d4db8677c577183e8bf18622580",
    "0.3.0": "e9b207cf71e45f045f419b2f5622c1ab330a58175e36d3990a70fe6601f7e7d0",
    "0.3.7": "2feda45f87fbdf88e1f69047b699a0cfd27c02485b02ef13d3996138621a8ad6",
    "0.4.0": "616f1741400e29271e19fb0a594fd6763337dc5a400bdb1b872109a9c4648075",
    "0.4.2": "7db8186fdf4c9c4a65d24100875e06b8974c569ad376d1aa2e099010eb140350",
}
SEALED_BACKUPS = "0.4.0"   # from this release on a backup carries a seal, and a restore takes no other
# what each release's install holds: cutting or remaking one must lose none of these
TABLES_02 = """
    activity backup_runs devices documents edits events imports jobs labmap_changes labmaps memberships meta
    profiles recovery_codes results series sessions settings share_links summary_drafts upload_files uploads
    users
"""
TABLES_03 = """
    med_doses med_reminders
"""
TABLES_04 = """
    claim_appeals cost_bills cost_plans doc_catalog doc_links doc_rules doc_tags family_entries followups
    insurance_plans journal journal_photos med_entries med_supply news_seen records_requests visit_prep_items
    visit_preps
"""
SEALED_02 = """
    activity.detail documents.path edits.other_key edits.target_key edits.value events.body events.cost
    events.detail imports.meta jobs.message jobs.summary jobs.warnings labmap_changes.value labmaps.source
    labmaps.target meta.v results.body series.body settings.sealed share_links.label share_links.scope
    summary_drafts.sealed upload_files.path uploads.manifest users.totp_secret
"""
SEALED_03 = """
    med_doses.body med_reminders.body
"""
SEALED_04 = """
    claim_appeals.body cost_bills.body cost_plans.body doc_catalog.body doc_catalog.key doc_links.body
    doc_rules.body doc_tags.name family_entries.body followups.body insurance_plans.body journal.body
    med_entries.body med_supply.body records_requests.body visit_prep_items.body visit_preps.body
"""
FILES_02 = """
    data/profiles/*/imported/*/data.json data/profiles/*/imported/*/files/demo-report.pdf
    data/profiles/*/imported/*/payments.csv data/profiles/*/imported/*/settings.json
    data/profiles/*/previews/* data/profiles/*/uploads/*/* data/profiles/*/watch/daily.json
    data/profiles/*/watch/imports/*.json data/sanguity.db
"""
FILES_03 = ""
FILES_04 = """
    data/profiles/*/imported/*/demo-profile.json data/profiles/*/imported/*/files/demo-appeal-letter.pdf
    data/profiles/*/imported/*/files/demo-dental.pdf data/profiles/*/imported/*/files/demo-discharge.pdf
    data/profiles/*/imported/*/files/demo-eob-stay.pdf
    data/profiles/*/imported/*/files/demo-pharmacy-receipt.pdf
    data/profiles/*/imported/*/files/demo-prior-auth.pdf data/profiles/*/imported/*/files/demo-requisition.pdf
    data/profiles/*/imported/*/files/demo-treatment-summary.pdf
    data/profiles/*/imported/*/insurance/*-back.png data/profiles/*/imported/*/insurance/*-front.png
    data/profiles/*/imported/*/journal/photos/*.png data/profiles/*/insurance/*.img
    data/profiles/*/journal/*.img
"""
# what 0.4.0 no longer has: the visit prep took the drafts over
GONE_04 = """
    summary_drafts summary_drafts.sealed
"""


def written(version):
    """(tables with rows, sealed columns, kinds of file) the release's install holds."""
    later = [v for v in ("0.3", "0.4") if version >= v]
    more = {"0.3": (TABLES_03, SEALED_03, FILES_03), "0.4": (TABLES_04, SEALED_04, FILES_04)}
    gone = set(GONE_04.split()) if "0.4" in later else set()
    return tuple({x for part in [first] + [more[v][i] for v in later] for x in part.split()} - gone
                 for i, first in enumerate((TABLES_02, SEALED_02, FILES_02)))


def environment(work):
    """Today's server's folders under work, and nothing of the caller's own settings."""
    other = os.path.join(work, "other")
    return {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "TZ": "UTC", "LC_ALL": "C.UTF-8", "HOME": other,
            "TMPDIR": os.path.join(other, "tmp"),
            "SANGUITY_DATA": os.path.join(work, "data"), "SANGUITY_KEY_FILE": os.path.join(work, "key"),
            "SANGUITY_BACKUPS": os.path.join(other, "backups"), "SANGUITY_RECORDS": os.path.join(other, "records"),
            "SANGUITY_LEGACY_WWW": os.path.join(other, "www"),
            "SANGUITY_WATCH_FILE": os.path.join(other, "watch", "public", "daily.json")}


def opened(work, backup=None, unsealed=False):
    """In a process of its own (the server reads its folders as it's imported): the install under work opened as the
    app's start opens it, or with backup that restored into its empty data folder first (unsealed: taking one with no
    seal); what it assembles to, and what its tables hold."""
    os.makedirs(environment(work)["TMPDIR"], exist_ok=True)
    args = [backup] + (["unsealed"] if unsealed else []) if backup else []
    r = subprocess.run([sys.executable, "-B", os.path.abspath(__file__), "--open"] + args,
                       env={**environment(work), "PYTHONPATH": os.pathsep.join(sys.path)}, cwd=work,
                       capture_output=True, text=True, timeout=300)
    if r.returncode:
        raise AssertionError(r.stderr)
    return json.loads(r.stdout.splitlines()[-1])


# the tables a later schema step moves or rebuilds rows of
MOVED = ("edits", "activity", "backup_runs", "summary_drafts", "visit_prep_items", "users")
ITEM = ("prep_id", "profile_id", "private_to", "position", "body", "created_by", "created_name", "created")


def moved_rows(path, crypto):
    """The rows of MOVED the database at path has, in id order, each column by name, sealed values opened."""
    con = sqlite3.connect(path)
    con.row_factory = sqlite3.Row
    try:
        have = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        return {t: [{k: crypto.dec(v) if isinstance(v, str) and v.startswith(crypto.FIELD) else v
                     for k, v in dict(r).items()} for r in con.execute(f'SELECT * FROM "{t}" ORDER BY id')]
                for t in MOVED if t in have}
    finally:
        con.close()


def open_here(backup=None, unsealed=None):
    sys.path.insert(0, ROOT)
    from server import atrest, backup as backups, crypto, db as dbm, demo, records

    if backup:
        os.makedirs(os.environ["SANGUITY_DATA"])
        backups.restore(backup, unsealed=unsealed == "unsealed")
    else:   # every file beside the database is sealed, and the key opens it
        for root, _, names in os.walk(os.environ["SANGUITY_DATA"]):
            for n in names:
                if not n.startswith("sanguity.db"):
                    path = os.path.join(root, n)
                    assert crypto.file_is_encrypted(path), path
                    crypto.read_file(path)
    database = os.path.join(os.environ["SANGUITY_DATA"], "sanguity.db")
    crypto.keyring.load()
    before = None if backup else moved_rows(database, crypto)   # as the release left them
    dbm.init()
    db = dbm.connect()
    atrest.check_key(db)
    atrest.load_pepper(db)
    atrest.seal_everything(db)
    assembled = records.assemble(db, demo.profile_id(db))
    paths = [crypto.dec(r[0]) for r in db.execute("SELECT path FROM documents")]
    paths += [r[0] for r in db.execute("SELECT watch_file FROM profiles WHERE watch_file IS NOT NULL")]
    tables = [r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table' "
                                       "AND name NOT LIKE 'sqlite_%'")]
    print(json.dumps({"rows": {t: db.execute(f'SELECT COUNT(*) FROM "{t}"').fetchone()[0] for t in tables},
                      "schema": db.execute("PRAGMA user_version").fetchone()[0], "today": len(dbm.SCHEMA),
                      "assembled": assembled,
                      "paths": paths, "before": before, "after": moved_rows(database, crypto)}, sort_keys=True))


class Archives(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="sanguity-old-test-")
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def unpack(self, version):
        work = os.path.join(self.tmp, version)
        with tarfile.open(os.path.join(FIXTURES, version + ".tar.gz"), "r:gz") as tar:
            tar.extractall(work, filter="data")
        return work

    def backup_of(self, work):
        (name,) = os.listdir(os.path.join(work, "backup"))
        return os.path.join(work, "backup", name)

    def test_each_is_the_file_that_was_made(self):
        for version, sha in SHA256.items():
            with self.subTest(version), open(os.path.join(FIXTURES, version + ".tar.gz"), "rb") as f:
                self.assertEqual(hashlib.sha256(f.read()).hexdigest(), sha)

    def test_there_is_one_of_each_release(self):
        self.assertEqual(sorted(n for n in os.listdir(FIXTURES) if n.endswith(".tar.gz")),
                         [v + ".tar.gz" for v in sorted(SCHEMAS)])

    def test_only_relative_ordinary_files_with_nothing_in_their_headers(self):
        def headers(data):
            self.assertEqual(data[3:8], b"\0\0\0\0\0")   # gzip: no file name, no time
            with tarfile.open(fileobj=io.BytesIO(data), mode="r:gz") as tar:
                out = {}
                for m in tar.getmembers():
                    self.assertTrue(m.isreg(), m.name)
                    self.assertFalse(m.name.startswith("/") or ".." in m.name.split("/"), m.name)
                    self.assertEqual((m.uid, m.gid, m.uname, m.gname, m.mtime, m.pax_headers), (0, 0, "", "", 0, {}), m.name)
                    out[m.name] = tar.extractfile(m).read()
                return out
        for version in SCHEMAS:
            with self.subTest(version), open(os.path.join(FIXTURES, version + ".tar.gz"), "rb") as f:
                files = headers(f.read())
                self.assertEqual({n.split("/")[0] for n in files}, {"about.json", "backup", "data", "key"})
                self.assertIn("data/sanguity.db", files)
                (backup,) = [n for n in files if n.startswith("backup/")]
                headers(files[backup])

    def test_together_they_are_small(self):
        self.assertLessEqual(sum(os.path.getsize(os.path.join(FIXTURES, v + ".tar.gz")) for v in SCHEMAS), MOST_BYTES)

    def test_each_holds_every_kind_of_row_sealed_value_and_file_its_release_writes(self):
        for version in SCHEMAS:
            with self.subTest(version):
                work = self.unpack(version)
                tables, sealed, files = written(version)
                found = {re.sub(r"[0-9a-f]{32}|\d+", "*", os.path.relpath(os.path.join(root, n), work))
                         for root, _, names in os.walk(os.path.join(work, "data")) for n in names}
                self.assertEqual(found, files)
                con = sqlite3.connect(os.path.join(work, "data", "sanguity.db"))
                try:
                    have = [r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table' "
                                                      "AND name NOT LIKE 'sqlite_%'")]
                    self.assertEqual({t for t in have if con.execute(f'SELECT 1 FROM "{t}"').fetchone()}, tables)
                    self.assertEqual({f"{t}.{c[1]}" for t in have for c in con.execute(f'PRAGMA table_info("{t}")')
                                      if con.execute(f'SELECT 1 FROM "{t}" WHERE substr("{c[1]}", 1, 6) = ?',
                                                     ("enc:1:",)).fetchone()}, sealed)
                finally:
                    con.close()

    def test_schema_is_the_releases(self):
        for version, schema in SCHEMAS.items():
            with self.subTest(version):
                work = self.unpack(version)
                with open(os.path.join(work, "about.json"), encoding="ascii") as f:
                    about = json.load(f)
                self.assertEqual((about["tag"], about["schema"]), ("v" + version, schema))
                con = sqlite3.connect(os.path.join(work, "data", "sanguity.db"))
                try:
                    self.assertEqual(con.execute("PRAGMA user_version").fetchone()[0], schema)
                    self.assertEqual(con.execute("PRAGMA freelist_count").fetchone()[0], 0)
                    for table, n in about["tables"].items():
                        self.assertEqual(con.execute(f'SELECT COUNT(*) FROM "{table}"').fetchone()[0], n, table)
                finally:
                    con.close()

    def check_moved(self, before, after):
        """Edits and backup runs as they were, and each draft of questions one private item of its writer's (schema
        step 68), beside any items there already."""
        def only(rows, columns):
            return [{k: r[k] for k in columns} for r in rows]
        for table in ("edits", "backup_runs"):
            self.assertTrue(before[table], table)
            self.assertEqual(only(after[table], before[table][0]), before[table], table)
        names = {u["id"]: u["username"] for u in before["users"]}
        drafts = [{"prep_id": None, "profile_id": d["profile_id"], "private_to": d["user_id"], "position": -1,
                   "body": d["sealed"], "created_by": d["user_id"], "created_name": names[d["user_id"]],
                   "created": d["changed"]} for d in before.get("summary_drafts", [])]
        self.assertEqual(only(after["visit_prep_items"], ITEM),
                         only(before.get("visit_prep_items", []), ITEM) + drafts)

    def test_todays_code_opens_it_and_restores_its_backup_to_the_same_records(self):
        for version in SCHEMAS:
            with self.subTest(version):
                work = self.unpack(version)
                with open(os.path.join(work, "about.json"), encoding="ascii") as f:
                    about = json.load(f)
                restored = os.path.join(self.tmp, version + "-restored")
                os.makedirs(restored)
                shutil.copy(os.path.join(work, "key"), restored)
                here = opened(work)
                self.assertEqual(here["schema"], here["today"])
                self.assertTrue(here["paths"])
                for path in here["paths"]:   # as a Docker install keeps them, not the making machine's folder
                    self.assertTrue(path.startswith("/data/profiles/"), path)
                got = {k: len(v) for k, v in here["assembled"].items() if isinstance(v, (list, dict))}
                self.assertEqual({k: got.get(k) for k in about["assembled"]}, about["assembled"])
                self.assertTrue(about["assembled"]["events"])
                # what a later schema step moved or rebuilt is all still there
                before, after = about["tables"], here["rows"]
                for table in ("edits", "activity", "backup_runs", "uploads", "upload_files", "jobs", "labmaps",
                              "labmap_changes", "share_links", "sessions", "recovery_codes", "documents", "events",
                              "results", "series"):
                    self.assertGreaterEqual(after[table], max(before[table], 1), table)
                left = here["before"]
                self.assertEqual(bool(left.get("summary_drafts")), version < "0.4.0")
                self.check_moved(left, here["after"])
                # schema step 62 renames the "cycle" action, and nothing else of a row
                self.assertEqual("cycle" in [r["action"] for r in left["activity"]], SCHEMAS[version] < 62)
                self.assertEqual(here["after"]["activity"],
                                 [{**r, "action": "settings" if r["action"] == "cycle" else r["action"]}
                                  for r in left["activity"]])
                self.assertIn("Made-up renamed visit", [e["title"] for e in here["assembled"]["events"]])
                again = opened(restored, self.backup_of(work), unsealed=version < SEALED_BACKUPS)
                self.assertEqual(again["assembled"], here["assembled"])
                self.check_moved(left, again["after"])


class Tool(unittest.TestCase):
    def test_only_a_releases_tag_is_taken(self):
        for tag in ("main", "--output=x", "v0.4.0-rc.1", "v0.4.0\n", "v0.4.0:server"):
            with self.subTest(tag), tempfile.TemporaryDirectory() as tmp:
                out = os.path.join(tmp, "out.tar.gz")
                r = subprocess.run([sys.executable, "-I", "-B", TOOL, "--tag=" + tag, "--out", out],
                                   capture_output=True, text=True, timeout=60)
                self.assertEqual(r.returncode, 1, r.stderr)
                self.assertIn("release's tag", r.stderr)
                self.assertFalse(os.path.exists(out))


if __name__ == "__main__":
    if sys.argv[1:2] == ["--open"]:
        open_here(*sys.argv[2:])
    else:
        unittest.main()
