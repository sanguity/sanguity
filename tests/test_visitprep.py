#!/usr/bin/env python3
"""Visit prep (#1668, visit-prep 2): schema step PREP-1 (tables, trigger, cascades, an upgrade), encryption at rest, who
sees which items (shared, and only one's own private ones, owners included), each prep's appointment status, and
references read live from the records; and the routes (visit-prep 3): who may read and write which item and prep, and
what the activity log keeps; and what the page reads of it (visit-prep 4): whether each item is the reader's, the
appointment's identity, the counts and lines it draws; the drafts moved in (PREP-2) and what the visit summary prints
(visit-prep 5); what may be pulled in since the last visit (visit-prep 6); after the visit (visit-prep 7); and a prep
whose appointment left the records (visit-prep 7b). Fictional data only.

  python3 tests/test_visitprep.py
"""
import contextlib, io, json, os, shutil, sqlite3, sys, tempfile, unittest, zipfile
from unittest import mock
from datetime import date

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TMP = tempfile.mkdtemp(prefix="sanguity-visitprep-test-")
BUILD = os.path.join(TMP, "build")
os.environ.update(SANGUITY_DATA=TMP, SANGUITY_RECORDS=os.path.join(TMP, "records"), SANGUITY_BUILD=BUILD,
                  SANGUITY_WATCH_FILE=os.path.join(TMP, "watch", "daily.json"), SANGUITY_LEGACY_WWW=os.path.join(TMP, "www"),
                  PASSWORD_MIN_LENGTH="12", SANGUITY_KEY_FILE=os.path.join(TMP, "keys", "data_key"),
                  SANGUITY_CORRECTIONS=os.path.join(TMP, "config", "corrections.json"))
for d in ("records", "keys", "build", "config"):
    os.makedirs(os.path.join(TMP, d))
sys.path.insert(0, ROOT)

import logging   # noqa: E402

from fastapi.testclient import TestClient   # noqa: E402

from server import accounts, activity, atrest, clock, crypto, db as dbm, edits, followups, journal, main, profiles as prof, records, stale, visitprep   # noqa: E402
from tests.pagejs import page_js   # noqa: E402

logging.getLogger("sanguity.security").setLevel(logging.ERROR)
NEEDS_NODE = unittest.skipUnless(shutil.which("node") or os.environ.get("CI"), "needs node")   # weakened: runs the page's own JS in node; skipped only off CI, where node may be missing (in CI a missing node fails)
H = {"X-Sanguity": "1"}
PW = {"robin": "harbour lantern pebble crow", "kim": "seventeen quiet orange kites", "lee": "maple tunnel brisk saddle",
      "zed": "a stranger to every profile"}
T = date(2026, 12, 17)
NOON = "2026-12-17T12:00:00+00:00"

U0 = {"t": "2026-12-10T09:00:00", "title": "Dentist (fictional)", "who": "Dr. Fictional Moss", "where": "Harbour Dental"}
U3 = {"t": "2026-12-17T08:00:00", "title": "Early check (fictional)", "who": "", "where": "Riverside Clinic"}
U1 = {"t": "2027-01-14T10:30:00", "title": "Follow-up visit (fictional)", "who": "Dr. Fictional Patel", "where": "Riverside Clinic"}
U2 = {"t": "2027-02-01", "title": "Bloodwork (fictional)", "who": "", "where": "Lakeside Lab", "key": "fhir:Appointment/fict-9"}
GONE = {"ident": "upcoming|2027-01-05|Cancelled visit (fictional)|Lakeside", "t": "2027-01-05",
        "title": "Cancelled visit (fictional)", "who": "", "where": "Lakeside"}   # (visit-prep 7b) in no import's list: missing till its day
FERRITIN = {"name": "Ferritin", "unit": "ng/mL", "panel": "Iron studies", "n": 2, "txt": [],
            "pts": [["2026-11-30T08:00:00", 12, 15, 150, "L"], ["2026-11-30T15:00:00", 14, 15, 150, "L"]]}

DB = PID = PID2 = None
UID, WHO = {}, {}


def setUpModule():
    global DB, PID, PID2
    with contextlib.redirect_stdout(io.StringIO()):   # the first start's setup notice
        setUpModule.ctx = TestClient(main.app, base_url="http://testserver").__enter__()
    DB = dbm.connect()
    for n, pw in PW.items():
        UID[n] = accounts.create(DB, n, password=pw)[0]
        WHO[n] = {"id": UID[n], "username": n}
    PID = prof.create_profile(DB, "Ana Example (fictional)", owner_id=UID["robin"])
    DB.execute("INSERT INTO memberships(user_id, profile_id, role) VALUES(?, ?, 'editor'), (?, ?, 'viewer')",
               (UID["kim"], PID, UID["lee"], PID))
    PID2 = prof.create_profile(DB, "Ben Example (fictional)", owner_id=UID["zed"])
    with dbm.transaction(DB):
        records.store(DB, PID, {"built": "2026-12-01T00:00:00", "source": "fictional", "events": [], "labs": [FERRITIN],
                                "upcoming": [U0, U3, U1, U2]}, "dataset")


def tearDownModule():
    DB.close()
    setUpModule.ctx.__exit__(None, None, None)
    shutil.rmtree(TMP, True)


# ---------------------------------------------------------------- schema step PREP-1

STEP = next(i for i, s in enumerate(dbm.SCHEMA) if "CREATE TABLE visit_preps" in s)


def built(upto):
    """An in-memory database built step by step through SCHEMA[:upto], as tests/test_ids.py does."""
    db = sqlite3.connect(":memory:", isolation_level=None)
    db.execute("PRAGMA foreign_keys=ON")
    for v, sql in enumerate(dbm.SCHEMA[:upto], start=1):
        db.executescript("BEGIN;" + sql + f"PRAGMA user_version={v};COMMIT;")
    return db


class Schema(unittest.TestCase):
    def test_the_tables_their_links_and_the_trigger(self):
        db = built(len(dbm.SCHEMA))
        cols = lambda t: [r[1] for r in db.execute(f"PRAGMA table_info({t})")]   # noqa: E731
        self.assertEqual(cols("visit_preps"), ["id", "profile_id", "body", "created_by", "created_name", "created",
                                               "changed_by", "changed_name", "changed"])
        self.assertEqual(cols("visit_prep_items"), ["id", "prep_id", "profile_id", "private_to", "position", "body", "created_by",
                                                    "created_name", "created", "changed_by", "changed_name", "changed"])
        fks = lambda t: sorted((r[3], r[2], r[6]) for r in db.execute(f"PRAGMA foreign_key_list({t})"))   # noqa: E731
        self.assertEqual(fks("visit_preps"), [("changed_by", "users", "SET NULL"), ("created_by", "users", "SET NULL"),
                                              ("profile_id", "profiles", "CASCADE")])
        self.assertEqual(fks("visit_prep_items"), [("changed_by", "users", "SET NULL"), ("created_by", "users", "SET NULL"),
                                                   ("prep_id", "visit_preps", "CASCADE"), ("private_to", "users", "CASCADE"),
                                                   ("profile_id", "profiles", "CASCADE")])
        names = {r[0]: r[1] for r in db.execute("SELECT name, tbl_name FROM sqlite_master WHERE type IN ('index', 'trigger') AND sql IS NOT NULL")}
        for n, t in (("visit_preps_profile", "visit_preps"), ("visit_prep_items_prep", "visit_prep_items"),
                     ("visit_prep_items_private", "visit_prep_items"), ("visit_prep_items_unshared", "memberships")):
            self.assertEqual(names.get(n), t, n)
        for t in ("visit_preps", "visit_prep_items"):   # ids never given again (#588)
            self.assertIn("AUTOINCREMENT", db.execute("SELECT sql FROM sqlite_master WHERE name=?", (t,)).fetchone()[0], t)

    def test_an_upgrade_from_the_step_before_keeps_every_row(self):
        db = built(STEP)
        x = db.execute
        x("INSERT INTO users(id, username, pw_hash, created) VALUES(3, 'ines', 'h', 1)")
        x("INSERT INTO profiles(id, name, created) VALUES(2, 'Fictional', 1)")
        x("INSERT INTO memberships(user_id, profile_id, role) VALUES(3, 2, 'owner')")
        x("INSERT INTO followups(id, profile_id, body, created_by, created_name, created) VALUES(5, 2, 'f', 3, 'ines', 1)")
        x("INSERT INTO summary_drafts(profile_id, user_id, sealed, changed) VALUES(2, 3, 's', 1)")
        dbm.upgrade(db)
        self.assertEqual(x("PRAGMA user_version").fetchone()[0], len(dbm.SCHEMA))
        self.assertEqual(x("SELECT profile_id, body FROM followups WHERE id=5").fetchone(), (2, "f"))
        # (visit-prep 5: PREP-2 moves the draft into its writer's general prep; owner OK 2026-12-17)
        self.assertEqual(x("SELECT private_to, position, body FROM visit_prep_items").fetchone(), (3, -1, "s"))
        self.assertEqual([x(f"SELECT COUNT(*) FROM {t}").fetchone()[0] for t in ("visit_preps", "visit_prep_items")], [0, 1])
        self.assertEqual(x("PRAGMA foreign_key_check").fetchall(), [])

    def test_the_trigger_takes_only_that_persons_private_items(self):
        db = built(len(dbm.SCHEMA))
        x = db.execute
        for uid, n in ((1, "ana"), (2, "ben"), (3, "cy")):
            x("INSERT INTO users(id, username, pw_hash, created) VALUES(?, ?, 'h', 1)", (uid, n))
        for pid in (1, 2):
            x("INSERT INTO profiles(id, name, created) VALUES(?, ?, 1)", (pid, f"P{pid} (fictional)"))
        x("INSERT INTO memberships(user_id, profile_id, role) VALUES(1, 1, 'owner'), (2, 1, 'viewer'), (3, 1, 'editor'), (2, 2, 'owner')")
        for pid, private_to, by in ((1, 2, 2), (1, 3, 3), (1, None, 2), (2, 2, 2)):
            x("""INSERT INTO visit_prep_items(prep_id, profile_id, private_to, position, body, created_by, created_name, created)
                 VALUES(NULL, ?, ?, 0, 'b', ?, 'n', 1)""", (pid, private_to, by))
        x("DELETE FROM memberships WHERE user_id=2 AND profile_id=1")
        self.assertEqual(sorted(x("SELECT profile_id, private_to, created_by FROM visit_prep_items").fetchall(), key=str),
                         sorted([(1, 3, 3), (1, None, 2), (2, 2, 2)], key=str),
                         "ben's private item of P1 goes; his shared one, his P2 one and cy's stay")

    def test_deletions_cascade(self):
        db = built(len(dbm.SCHEMA))
        x = db.execute
        for uid, n in ((1, "ana"), (2, "ben")):
            x("INSERT INTO users(id, username, pw_hash, created) VALUES(?, ?, 'h', 1)", (uid, n))
        for pid in (1, 2):
            x("INSERT INTO profiles(id, name, created) VALUES(?, ?, 1)", (pid, f"P{pid} (fictional)"))
        x("INSERT INTO memberships(user_id, profile_id, role) VALUES(1, 1, 'owner'), (2, 1, 'editor'), (1, 2, 'owner')")
        p1, p2 = (x("INSERT INTO visit_preps(profile_id, body, created_by, created_name, created) VALUES(1, 'b', 1, 'ana', 1)").lastrowid
                  for _ in range(2))
        q = x("INSERT INTO visit_preps(profile_id, body, created_by, created_name, created) VALUES(2, 'b', 1, 'ana', 1)").lastrowid
        add = lambda prep, pid, private_to, by, name: x(   # noqa: E731
            """INSERT INTO visit_prep_items(prep_id, profile_id, private_to, position, body, created_by, created_name, created)
               VALUES(?, ?, ?, 0, 'b', ?, ?, 1)""", (prep, pid, private_to, by, name)).lastrowid
        mine, shared, general, other, there = (add(p1, 1, 2, 2, "ben"), add(p1, 1, None, 2, "ben"), add(None, 1, None, 1, "ana"),
                                               add(p2, 1, None, 1, "ana"), add(q, 2, None, 1, "ana"))
        x("DELETE FROM users WHERE id=2")
        ids = lambda: {r[0] for r in x("SELECT id FROM visit_prep_items")}   # noqa: E731
        self.assertEqual(ids(), {shared, general, other, there}, "an account takes its private items")
        self.assertEqual(x("SELECT created_by, created_name FROM visit_prep_items WHERE id=?", (shared,)).fetchone(), (None, "ben"),
                         "its shared ones stay, under its name")
        x("DELETE FROM visit_preps WHERE id=?", (p1,))
        self.assertEqual(ids(), {general, other, there}, "a prep takes its items; the general prep's and another prep's stay")
        x("DELETE FROM profiles WHERE id=1")
        self.assertEqual((ids(), [r[0] for r in x("SELECT id FROM visit_preps")]), ({there}, [q]), "a profile takes both")


# ---------------------------------------------------------------- schema step 68 (PREP-2, visit-prep 5): the drafts moved in

STEP2 = next(i for i, s in enumerate(dbm.SCHEMA) if "DROP TABLE summary_drafts" in s)
MOVED = {3: "- Ask about iron?\n2) Fasting next time?\n\n• Ünïcode ✓", 4: "Only otto's", 5: "From an account gone since"}


class DraftsMoved(unittest.TestCase):
    def moved(self):
        db = built(STEP2)
        x = db.execute
        for uid, n in ((3, "ines"), (4, "otto"), (5, "gone")):
            x("INSERT INTO users(id, username, pw_hash, created) VALUES(?, ?, 'h', 1)", (uid, n))
        x("INSERT INTO profiles(id, name, created) VALUES(2, 'Fictional', 1)")
        x("INSERT INTO memberships(user_id, profile_id, role) VALUES(3, 2, 'owner'), (4, 2, 'viewer'), (5, 2, 'editor')")
        for uid, changed in ((3, 11), (4, 12), (5, 13)):
            x("INSERT INTO summary_drafts(profile_id, user_id, sealed, changed) VALUES(2, ?, ?, ?)",
              (uid, crypto.enc(json.dumps(MOVED[uid], ensure_ascii=False)), changed))
        # an account gone with its draft left behind (only where foreign keys were once off): nobody's to read, not moved,
        # and never a row pointing at nothing that would stop the upgrade (db.upgrade's check)
        x("PRAGMA foreign_keys=OFF"); x("DELETE FROM users WHERE id=5"); x("PRAGMA foreign_keys=ON")   # noqa: E702
        # a profile gone with a draft left behind (the same way): not moved either (step 68's JOIN profiles)
        x("INSERT INTO profiles(id, name, created) VALUES(3, 'Gone (fictional)', 1)")
        x("INSERT INTO summary_drafts(profile_id, user_id, sealed, changed) VALUES(3, 3, ?, 14)", (crypto.enc(json.dumps("Gone's?")),))
        x("PRAGMA foreign_keys=OFF"); x("DELETE FROM profiles WHERE id=3"); x("PRAGMA foreign_keys=ON")   # noqa: E702
        dbm.upgrade(db)
        return db

    def test_a_draft_whose_account_or_profile_is_gone_isnt_moved(self):
        db = self.moved()
        self.assertEqual(db.execute("SELECT COUNT(*) FROM visit_prep_items WHERE profile_id=3 OR created_by=5").fetchone()[0], 0)
        self.assertEqual(db.execute("PRAGMA foreign_key_check(visit_prep_items)").fetchall(), [], "no moved row points at nothing")

    def test_the_drafts_move_into_visit_prep(self):
        db = self.moved()
        x = db.execute
        self.assertEqual(x("PRAGMA user_version").fetchone()[0], len(dbm.SCHEMA))
        self.assertIn("DROP TABLE summary_drafts;", dbm.SCHEMA[67])   # PREP-2 is version 68; later steps are other slices' (owner OK 2026-12-18)
        self.assertEqual(x("SELECT prep_id, profile_id, private_to, position, created_by, created_name, created FROM visit_prep_items ORDER BY id").fetchall(),
                         [(None, 2, 3, -1, 3, "ines", 11), (None, 2, 4, -1, 4, "otto", 12)])
        self.assertEqual([json.loads(crypto.dec(b)) for (b,) in x("SELECT body FROM visit_prep_items ORDER BY id")], [MOVED[3], MOVED[4]])
        self.assertEqual(x("PRAGMA foreign_key_check(visit_prep_items)").fetchall(), [])
        self.assertEqual(x("""SELECT name FROM sqlite_master WHERE name IN ('summary_drafts', 'summary_drafts_user', 'summary_drafts_unshared')""").fetchall(), [])
        got = visitprep.preps(db, 2, 3, T)["general"]["items"]
        self.assertEqual([(i["text"], i["private"], i["by"], i["at"]) for i in got],
                         [("Ask about iron?", True, "ines", 11), ("Fasting next time?", True, "ines", 11), ("Ünïcode ✓", True, "ines", 11)])
        self.assertEqual([i["text"] for i in visitprep.preps(db, 2, 4, T)["general"]["items"]], ["Only otto's"])

    def test_a_moved_draft_is_rewritten_on_its_first_change(self):
        db = self.moved()
        ids = visitprep.unfold(db, 2, {"id": 3, "username": "ines"})
        self.assertEqual(len(ids), 3)
        self.assertTrue(all(isinstance(visitprep._open(b), dict) for (b,) in db.execute("SELECT body FROM visit_prep_items WHERE private_to=3")))
        got = visitprep.preps(db, 2, 3, T)["general"]["items"]
        self.assertEqual([(i["id"] > 0, i["text"], "draft" in i) for i in got],
                         [(True, "Ask about iron?", False), (True, "Fasting next time?", False), (True, "Ünïcode ✓", False)])
        self.assertEqual(sorted(ids.values()), [i["id"] for i in got])
        self.assertIsInstance(visitprep._open(db.execute("SELECT body FROM visit_prep_items WHERE private_to=4").fetchone()[0]), str, "otto's untouched")

    def test_access_ended_takes_the_moved_draft(self):
        db = self.moved()
        db.execute("DELETE FROM memberships WHERE user_id=3 AND profile_id=2")
        self.assertEqual([r[0] for r in db.execute("SELECT private_to FROM visit_prep_items ORDER BY id")], [4])


# ---------------------------------------------------------------- encrypted at rest

class AtRest(unittest.TestCase):
    def test_both_bodies_are_in_the_list(self):
        self.assertIn(("visit_preps", "id", "body"), atrest.FIELDS)
        self.assertIn(("visit_prep_items", "id", "body"), atrest.FIELDS)


# ---------------------------------------------------------------- preps(): who sees which items, status

def snap(u, **over):
    """An appointment's snapshot, as a prep keeps it."""
    return {"ident": visitprep.ident(u), **{k: u.get(k, "") for k in ("t", "title", "who", "where")}, **over}


def prep(appt, by="robin", pid=None, **more):
    return DB.execute("INSERT INTO visit_preps(profile_id, body, created_by, created_name, created) VALUES(?, ?, ?, ?, 1)",
                      (pid or PID, visitprep._seal({"appt": appt, "visit": None, "done": False, **more}), UID[by], by)).lastrowid


def item(prep_id, text, by="robin", private=False, position=0, pid=None, **body):
    return DB.execute("""INSERT INTO visit_prep_items(prep_id, profile_id, private_to, position, body, created_by, created_name, created)
                         VALUES(?, ?, ?, ?, ?, ?, ?, 1)""",
                      (prep_id, pid or PID, UID[by] if private else None, position,
                       visitprep._seal({"kind": "question", "text": text, "state": "open", **body}), UID[by], by)).lastrowid


class Visibility(unittest.TestCase):
    def setUp(self):
        DB.execute("DELETE FROM visit_preps"); DB.execute("DELETE FROM visit_prep_items")   # noqa: E702
        item(None, "Shared, by Kim (fictional)", by="kim", position=0)
        item(None, "Robin's own (fictional)", by="robin", private=True, position=1)
        item(None, "Lee's own (fictional)", by="lee", private=True, position=2)
        item(None, "Kim's own (fictional)", by="kim", private=True, position=3)

    def seen(self, who):
        return [(i["text"], i["private"], i["by"]) for i in visitprep.preps(DB, PID, UID[who], T)["general"]["items"]]

    def test_each_person_sees_shared_and_their_own(self):
        shared = ("Shared, by Kim (fictional)", False, "kim")
        self.assertEqual(self.seen("kim"), [shared, ("Kim's own (fictional)", True, "kim")], "an editor")
        self.assertEqual(self.seen("lee"), [shared, ("Lee's own (fictional)", True, "lee")], "a viewer")
        self.assertEqual([visitprep.count_items(DB, PID, UID[n]) for n in ("robin", "kim", "lee")], [2, 2, 2])

    def test_an_owner_never_sees_anothers_private(self):
        self.assertEqual(self.seen("robin"), [("Shared, by Kim (fictional)", False, "kim"), ("Robin's own (fictional)", True, "robin")])
        p = prep(snap(U1), by="lee")
        item(p, "Only Lee's, in a prep (fictional)", by="lee", private=True)
        got = visitprep.preps(DB, PID, UID["robin"], T)["preps"]
        self.assertEqual([(x["appt"]["title"], x["by"], x["items"]) for x in got], [("Follow-up visit (fictional)", "lee", [])],
                         "the prep is everyone's (Ruling 2); Lee's item in it is not")

    def test_access_ended_takes_them(self):
        DB.execute("DELETE FROM memberships WHERE user_id=? AND profile_id=?", (UID["lee"], PID))
        DB.execute("INSERT INTO memberships(user_id, profile_id, role) VALUES(?, ?, 'viewer')", (UID["lee"], PID))
        self.assertEqual(self.seen("lee"), [("Shared, by Kim (fictional)", False, "kim")], "shared again: nothing of before comes back")
        self.assertEqual(self.seen("robin")[1:], [("Robin's own (fictional)", True, "robin")])

    def test_items_by_position_then_id(self):
        DB.execute("DELETE FROM visit_prep_items")
        p = prep(snap(U1))
        for text, pos in (("c", 2), ("a", 0), ("b", 1), ("a2", 0)):
            item(p, text, position=pos)
        self.assertEqual([i["text"] for i in visitprep.preps(DB, PID, UID["robin"], T)["preps"][0]["items"]], ["a", "a2", "b", "c"])


class Preps(unittest.TestCase):
    def setUp(self):
        DB.execute("DELETE FROM visit_preps"); DB.execute("DELETE FROM visit_prep_items")   # noqa: E702

    def test_status_and_order(self):
        made = {"G": prep(snap(U0)), "F": prep(snap(U3)), "A": prep(snap(U1)),
                "B": prep(snap(U2, t="2027-01-20")),   # keyed, moved since: the same appointment, shown on its new day
                "C": prep({"ident": "upcoming|2026-12-03T09:00:00|Office visit (fictional)|Riverside Clinic", "t": "2026-12-03T09:00:00",
                           "title": "Office visit (fictional)", "who": "", "where": "Riverside Clinic"}),
                "D": prep({"ident": "upcoming|2027-01-05|Cancelled visit (fictional)|Lakeside", "t": "2027-01-05",
                           "title": "Cancelled visit (fictional)", "who": "", "where": "Lakeside"}),
                "E": prep({"ident": "upcoming|2026-12-17T16:00:00|Today's visit (fictional)|None", "t": "2026-12-17T16:00:00",
                           "title": "Today's visit (fictional)", "who": "", "where": None})}
        got = visitprep.preps(DB, PID, UID["robin"], T)["preps"]
        name = {v: k for k, v in made.items()}
        self.assertEqual([(name[p["id"]], p["status"], p["appt"]["t"]) for p in got],
                         [("C", "past", "2026-12-03T09:00:00"), ("G", "past", "2026-12-10T09:00:00"),
                          ("F", "upcoming", "2026-12-17T08:00:00"), ("E", "missing", "2026-12-17T16:00:00"),
                          ("D", "missing", "2027-01-05"), ("A", "upcoming", "2027-01-14T10:30:00"), ("B", "upcoming", "2027-02-01")])
        self.assertEqual(got[-1]["appt"], {"ident": "upcoming|fhir:Appointment/fict-9", "t": "2027-02-01", "title": "Bloodwork (fictional)",
                                           "who": "", "where": "Lakeside Lab"})
        self.assertEqual((got[0]["visit"], got[0]["done"], got[0]["done_at"]), (None, False, None))

    def test_the_general_prep_has_no_row(self):
        item(None, "Any time (fictional)")
        got = visitprep.preps(DB, PID, UID["robin"], T)
        self.assertEqual((got["preps"], [i["text"] for i in got["general"]["items"]]), ([], ["Any time (fictional)"]))
        i = got["general"]["items"][0]
        self.assertEqual({k: i[k] for k in ("kind", "ref", "state", "answer", "followup", "carried_from", "private", "position", "by")},
                         {"kind": "question", "ref": None, "state": "open", "answer": "", "followup": None, "carried_from": None,
                          "private": False, "position": 0, "by": "robin"})
        self.assertRegex(i["rev"], r"^[0-9a-f]{20}$")

    def test_bodies_are_sealed(self):
        p = prep(snap(U1, title="Cancelled visit (fictional)"))
        item(p, "Is the rash from the methotrexate? (fictional)", private=True)
        for t in ("visit_preps", "visit_prep_items"):
            for row in DB.execute(f"SELECT * FROM {t}"):
                self.assertTrue(row["body"].startswith(crypto.FIELD), t)
                plain = " ".join(str(v) for v in tuple(row))
                for words in ("Cancelled visit", "methotrexate", "Riverside", "upcoming|"):
                    self.assertNotIn(words, plain.replace(row["body"], ""), (t, words))

    def test_seal_everything_covers_them(self):   # key rotation and the start-up migration go through atrest.FIELDS
        DB.execute("""INSERT INTO visit_prep_items(prep_id, profile_id, private_to, position, body, created_by, created_name, created)
                      VALUES(NULL, ?, NULL, 0, ?, ?, 'robin', 1)""", (PID, json.dumps({"kind": "note", "text": "Plain before (fictional)"}), UID["robin"]))
        atrest.seal_everything(DB)
        self.assertTrue(DB.execute("SELECT body FROM visit_prep_items").fetchone()[0].startswith(crypto.FIELD))
        self.assertEqual([i["text"] for i in visitprep.preps(DB, PID, UID["robin"], T)["general"]["items"]], ["Plain before (fictional)"])


# ---------------------------------------------------------------- references read live from the records

class References(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with dbm.transaction(DB):
            cls.jid = journal.add(DB, PID, WHO["robin"], journal.check(DB, PID, {"kind": "symptom", "t": "2026-11-28",
                                                                               "title": "Rash, left forearm (fictional)", "severity": 4}))
            cls.other = journal.add(DB, PID2, WHO["zed"], journal.check(DB, PID2, {"kind": "note", "t": "2026-11-28",
                                                                                   "note": "Another profile's (fictional)"}))

    def setUp(self):
        DB.execute("DELETE FROM visit_preps"); DB.execute("DELETE FROM visit_prep_items")   # noqa: E702
        self.p = prep(snap(U1))

    def shown(self):
        return [(i["kind"], i["text"], i.get("target"), i.get("gone"))
                for i in visitprep.preps(DB, PID, UID["robin"], T)["preps"][0]["items"]]

    def test_journal_reference(self):
        item(self.p, "Ask whether this is the methotrexate (fictional)", kind="journal", ref={"id": self.jid}, position=0)
        item(self.p, "", kind="journal", ref={"id": self.other}, position=1)   # another profile's: never read here
        self.assertEqual(self.shown(), [
            ("journal", "Ask whether this is the methotrexate (fictional)",
             {"kind": "symptom", "t": "2026-11-28", "title": "Rash, left forearm (fictional)", "severity": 4}, None),
            ("journal", "", None, "No longer in the journal")])

    def test_result_reference_as_the_summary_reads_it(self):
        item(self.p, "", kind="result", ref={"name": "Ferritin", "unit": "ng/mL", "d": "2026-11-30"}, position=0)
        item(self.p, "", kind="result", ref={"name": "Ferritin", "unit": "ng/mL", "d": "2026-11-29"}, position=1)
        item(self.p, "", kind="result", ref={"name": "Ferritin", "unit": "ug/L", "d": "2026-11-30"}, position=2)
        self.assertEqual(self.shown(), [
            ("result", "", {"name": "Ferritin", "unit": "ng/mL", "d": "2026-11-30", "value": "14", "range": "15–150", "flag": "Low"}, None),
            ("result", "", None, "No longer in the records"), ("result", "", None, "No longer in the records")])

    def test_followup_reference(self):   # its own follow-up, deleted here: no other test depends on it
        with dbm.transaction(DB):
            fid = followups.add(DB, PID, WHO["robin"], followups.check({"text": "Repeat ferritin (fictional)", "due": "2027-02-01"}, T))
        item(self.p, "", kind="followup", ref={"id": fid})
        self.assertEqual(self.shown(), [("followup", "", {"text": "Repeat ferritin (fictional)", "due": "2027-02-01", "done": False}, None)])
        DB.execute("DELETE FROM followups WHERE id=?", (fid,))
        self.assertEqual(self.shown(), [("followup", "", None, "No longer in the records")])

    def test_typed_items_have_no_target(self):
        item(self.p, "Knee since September (fictional)", kind="note")
        self.assertEqual(self.shown(), [("note", "Knee since September (fictional)", None, None)])
        self.assertNotIn("target", visitprep.preps(DB, PID, UID["robin"], T)["preps"][0]["items"][0])



# ---------------------------------------------------------------- the routes (visit-prep 3)

def login(name):
    """A signed-in client of the account, its days in UTC (summary.today is then the clock's day)."""
    c = TestClient(main.app, base_url="http://testserver")
    r = c.post("/api/login", json={"username": name, "password": PW[name]}, headers=H)
    assert r.status_code == 200, r.text
    assert c.put("/api/settings/user/dates.timeZone", json={"value": "UTC"}, headers=H).status_code == 200
    return c


class RouteCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        clock.start(NOON)
        cls.c = {n: login(n) for n in PW}
        cls.c[None] = TestClient(main.app, base_url="http://testserver")

    @classmethod
    def tearDownClass(cls):
        clock.start(None)

    def setUp(self):
        DB.execute("DELETE FROM visit_preps"); DB.execute("DELETE FROM visit_prep_items")   # noqa: E702
        DB.execute("DELETE FROM activity WHERE profile_id=? AND action='prep'", (PID,))

    def call(self, who, method, path, **kw):
        return self.c[who].request(method, f"/api/profiles/{PID}/prep{path}", headers=H, **kw)

    def log(self):
        """Every prep entry as stored, oldest first, whoever it is for (the log's reader filter has its own test)."""
        return [e["detail"] for e in activity._rows(DB, "profile_id=? AND action='prep'", (PID,), None, 500)][::-1]

    def add(self, who, where, text, **kw):
        return self.call(who, "POST", f"/{where}/items", json={"kind": "question", "text": text, **kw})


class PrepRoutes(RouteCase):
    def test_reading_is_everyones_on_the_profile(self):
        for who, want in (("robin", 200), ("kim", 200), ("lee", 200), ("zed", 404), (None, 401)):
            r = self.call(who, "GET", "")
            self.assertEqual(r.status_code, want, who)
            if want == 200:
                self.assertEqual(r.headers["cache-control"], "no-store")
        got = self.call("lee", "GET", "").json()
        self.assertEqual((got["role"], got["only_me"], got["general"], got["preps"]), ("viewer", True, {"items": []}, []))
        self.assertEqual([self.call(n, "GET", "").json()["only_me"] for n in ("robin", "kim")], [False, False])

    def test_a_prep_is_made_once_per_upcoming_appointment(self):
        r = self.call("lee", "POST", "", json={"appt_ident": visitprep.ident(U1)})   # a viewer may (overview §3)
        self.assertEqual((r.status_code, r.json()["made"]), (201, True), r.text)
        a = r.json()["id"]
        self.assertEqual([(p["id"], p["status"], p["appt"]["title"], p["by"]) for p in r.json()["preps"]],
                         [(a, "upcoming", "Follow-up visit (fictional)", "lee")])
        r = self.call("kim", "POST", "", json={"appt_ident": visitprep.ident(U1)})
        self.assertEqual((r.status_code, r.json()["id"], r.json()["made"]), (200, a, False))
        self.assertEqual(self.call("robin", "POST", "", json={"appt_ident": visitprep.ident(U3)}).status_code, 201, "today's, still to come")
        for ident in (visitprep.ident(U0), "upcoming|no such appointment|x|y", ""):   # past; never there
            r = self.call("robin", "POST", "", json={"appt_ident": ident})
            self.assertEqual((r.status_code, r.json()["detail"]), (404, visitprep.NO_APPT), ident)
        self.assertEqual(self.call("zed", "POST", "", json={"appt_ident": visitprep.ident(U1)}).status_code, 404)
        self.assertEqual(self.call(None, "POST", "", json={"appt_ident": visitprep.ident(U1)}).status_code, 401)
        self.assertEqual(self.log(), [{"change": "add", "kind": "prep"}] * 2, "made twice, asked for three times")

    def test_a_write_keeps_the_appointment_as_the_list_has_it_now(self):   # slice 2's Ruling 3: writes refresh the snapshot
        p = prep(snap(U2, t="2027-01-20"))   # keyed, moved to Feb 1 since
        self.assertEqual(self.call("robin", "POST", "", json={"appt_ident": visitprep.ident(U2)}).json()["id"], p)
        body = visitprep._open(DB.execute("SELECT body FROM visit_preps WHERE id=?", (p,)).fetchone()[0])
        self.assertEqual(body["appt"]["t"], "2027-02-01")

    def test_moving_and_removing_a_prep_are_an_editors(self):
        a = self.call("robin", "POST", "", json={"appt_ident": visitprep.ident(U1)}).json()["id"]
        b = self.call("robin", "POST", "", json={"appt_ident": visitprep.ident(U3)}).json()["id"]
        move = lambda who, p, u: self.call(who, "PUT", f"/{p}", json={"appt_ident": visitprep.ident(u)})   # noqa: E731
        self.assertEqual(move("lee", a, U2).status_code, 403)
        self.assertEqual((move("kim", a, U3).status_code, move("kim", a, U3).json()["detail"]), (409, visitprep.SAME_APPT))
        self.assertEqual(move("kim", a, U0).json()["detail"], visitprep.NO_APPT)
        r = move("kim", a, U2)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual({p["id"]: p["appt"]["title"] for p in r.json()["preps"]}[a], "Bloodwork (fictional)")
        for raw in ("general", "abc", "0", str(b + 1000)):
            self.assertEqual((move("kim", raw, U2).status_code, self.call("kim", "DELETE", f"/{raw}").status_code), (404, 404), raw)
        self.assertEqual(self.call("lee", "DELETE", f"/{b}").status_code, 403)
        self.assertEqual(self.call("kim", "DELETE", f"/{b}").status_code, 200, "it holds nothing")
        self.assertEqual(self.call("kim", "DELETE", f"/{b}").json()["detail"], visitprep.NO_PREP)
        self.assertEqual(self.log()[-2:], [{"change": "change", "kind": "prep"}, {"change": "remove", "kind": "prep"}])

    def test_a_move_to_its_own_appointment_changes_nothing(self):   # Ruling 10: nothing changed, nothing logged
        a = self.call("robin", "POST", "", json={"appt_ident": visitprep.ident(U1)}).json()["id"]
        r = self.call("kim", "PUT", f"/{a}", json={"appt_ident": visitprep.ident(U1)})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual([(x["changed"], x["changed_by"]) for x in r.json()["preps"]], [(None, None)])
        self.assertEqual(self.log(), [{"change": "add", "kind": "prep"}])

    def test_an_editor_removes_a_prep_holding_anothers_private_item(self):   # Ruling 6: it moves to the general prep
        a = self.call("kim", "POST", "", json={"appt_ident": visitprep.ident(U1)}).json()["id"]
        self.assertEqual(self.add("lee", a, "Lee's, in Kim's prep (fictional)").status_code, 201)
        self.assertEqual(self.add("kim", a, "Kim's, for everyone (fictional)", private=False).status_code, 201)
        r = self.call("kim", "DELETE", f"/{a}")
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual((r.json()["preps"], r.json()["general"]["items"]), ([], []))
        self.assertEqual([i["text"] for i in self.call("lee", "GET", "").json()["general"]["items"]], ["Lee's, in Kim's prep (fictional)"])

    def test_an_editor_removes_a_prep_only_with_their_own_shared_items(self):
        a = self.call("robin", "POST", "", json={"appt_ident": visitprep.ident(U1)}).json()["id"]
        self.assertEqual(self.add("robin", a, "Robin's, for everyone (fictional)", private=False).status_code, 201)
        r = self.call("kim", "DELETE", f"/{a}")
        self.assertEqual((r.status_code, r.json()["detail"]), (403, visitprep.OWNER_ONLY))
        self.assertEqual(self.call("robin", "DELETE", f"/{a}").status_code, 200)
        a = self.call("kim", "POST", "", json={"appt_ident": visitprep.ident(U1)}).json()["id"]
        self.add("kim", a, "Kim's, for everyone (fictional)", private=False)
        self.assertEqual(self.call("kim", "DELETE", f"/{a}").status_code, 200, "their own shared items only")

    def test_others_private_items_outlive_a_prep_removed(self):   # Ruling 6
        a = self.call("robin", "POST", "", json={"appt_ident": visitprep.ident(U1)}).json()["id"]
        for who, text, private in (("lee", "Lee's, in the prep (fictional)", True), ("kim", "Kim's own (fictional)", True),
                                   ("robin", "Robin's own (fictional)", True), ("robin", "For everyone (fictional)", False)):
            self.assertEqual(self.add(who, a, text, private=private).status_code, 201, who)
        self.assertEqual(self.call("robin", "DELETE", f"/{a}").status_code, 200)
        general = lambda who: [i["text"] for i in self.call(who, "GET", "").json()["general"]["items"]]   # noqa: E731
        self.assertEqual((general("lee"), general("kim"), general("robin")), (["Lee's, in the prep (fictional)"], ["Kim's own (fictional)"], []))
        self.assertEqual(self.call("lee", "GET", "").json()["preps"], [])

    def test_at_most_two_hundred_preps(self):
        for n in range(visitprep.PREPS_MAX):
            prep({"ident": f"upcoming|2026-01-01|Old {n} (fictional)|x", "t": "2026-01-01", "title": f"Old {n}", "who": "", "where": "x"})
        r = self.call("robin", "POST", "", json={"appt_ident": visitprep.ident(U1)})
        self.assertEqual((r.status_code, r.json()["detail"]), (400, visitprep.PREPS_SAID))



class ItemRoutes(RouteCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        with dbm.transaction(DB):
            cls.jid = journal.add(DB, PID, WHO["robin"], journal.check(DB, PID, {"kind": "symptom", "t": "2026-11-28",
                                                                               "title": "Rash, left forearm (fictional)", "severity": 4}))
            cls.other = journal.add(DB, PID2, WHO["zed"], journal.check(DB, PID2, {"kind": "note", "t": "2026-11-28",
                                                                                   "note": "Another profile's (fictional)"}))

    def texts(self, who, where="general"):
        got = self.call(who, "GET", "").json()
        items = got["general"]["items"] if where == "general" else next(p for p in got["preps"] if p["id"] == where)["items"]
        return [(i["text"], i["private"]) for i in items]

    def test_a_viewer_adds_only_their_own(self):
        r = self.add("lee", "general", "Lee asks (fictional)")
        self.assertEqual(r.status_code, 201, r.text)
        self.assertEqual([(i["id"] == r.json()["id"], i["text"], i["private"]) for i in r.json()["general"]["items"]],
                         [(True, "Lee asks (fictional)", True)])
        r = self.add("lee", "general", "For everyone? (fictional)", private=False)
        self.assertEqual((r.status_code, r.json()["detail"]), (403, "This needs the editor role on this profile."))
        self.assertEqual((self.add("zed", "general", "x").status_code, self.add(None, "general", "x").status_code), (404, 401))
        self.assertEqual(self.log(), [{"change": "add", "kind": "question", "private": True}])

    def test_owners_and_editors_share_by_default_and_their_choice_is_kept(self):   # decision 11
        r = self.add("kim", "general", "Knee since September (fictional)", kind="note")
        self.assertEqual((r.json()["general"]["items"][0]["private"], r.json()["only_me"]), (False, False))
        self.assertTrue(self.add("kim", "general", "Only mine (fictional)", private=True).json()["only_me"])
        self.add("kim", "general", "Kept as I chose last (fictional)")
        self.assertEqual([p for _, p in self.texts("kim")], [False, True, True])
        self.assertEqual([self.call(n, "GET", "").json()["only_me"] for n in ("robin", "lee")], [False, True], "each person's own")

    def test_words_and_their_limits(self):
        for kind, text, said in (("question", "   ", "Write the question first."), ("note", "", "Write the note first."),
                                 ("question", "x" * 1001, "The question is too long (at most 1,000 characters)."),
                                 ("note", "x" * 1001, "The note is too long (at most 1,000 characters)."),
                                 ("symptom", "x", visitprep.KIND_SAID)):
            r = self.add("robin", "general", text, kind=kind)
            self.assertEqual((r.status_code, r.json()["detail"]), (400, said), (kind, len(text)))
        r = self.add("robin", "general", "y" * 1000, answer="z" * 2001)
        self.assertEqual(r.json()["detail"], "The answer is too long (at most 2,000 characters).")
        self.assertEqual(self.add("robin", "general", "y", state="maybe").json()["detail"], visitprep.STATE_SAID)
        r = self.add("robin", "general", "  First line\nsecond line (fictional)  ")
        self.assertEqual((r.status_code, r.json()["general"]["items"][0]["text"]), (201, "First line\nsecond line (fictional)"))

    def test_references_are_checked_against_the_profile(self):   # §6: a ref to another profile's record is 404
        ok = [("journal", {"id": self.jid}), ("result", {"name": "Ferritin", "unit": "ng/mL", "d": "2026-11-30"})]
        for kind, ref in ok:
            r = self.add("lee", "general", "", kind=kind, ref=ref)
            self.assertEqual(r.status_code, 201, (kind, r.text))
        items = self.call("lee", "GET", "").json()["general"]["items"]
        self.assertEqual([(i["kind"], i["ref"], (i["target"] or {}).get("flag", (i["target"] or {}).get("title"))) for i in items],
                         [("journal", {"id": self.jid}, "Rash, left forearm (fictional)"),
                          ("result", {"name": "Ferritin", "unit": "ng/mL", "d": "2026-11-30"}, "Low")])
        for kind, ref, want in (("journal", {"id": self.other}, (404, visitprep.NO_RECORD)),
                                ("result", {"name": "Ferritin", "unit": "ng/mL", "d": "2026-11-29"}, (404, visitprep.NO_RECORD)),
                                ("followup", {"id": 10 ** 9}, (404, visitprep.NO_RECORD)),
                                ("journal", {"id": "1"}, (400, visitprep.REF_SAID)), ("result", {"name": "Ferritin"}, (400, visitprep.REF_SAID))):
            r = self.add("lee", "general", "", kind=kind, ref=ref)
            self.assertEqual((r.status_code, r.json()["detail"]), want, (kind, ref))
        r = self.add("robin", "general", "A question (fictional)", ref={"id": self.jid})
        self.assertIsNone(r.json()["general"]["items"][-1]["ref"], "a typed item points at nothing")

    def test_a_reference_id_no_record_could_have_is_refused(self):   # untrusted input: never a 500 from SQLite's integer bound
        for ref in ({"id": 2 ** 63}, {"id": -1}, {"id": 0}, {"id": True}):
            for kind in ("journal", "followup"):
                r = self.add("lee", "general", "", kind=kind, ref=ref)
                self.assertEqual((r.status_code, r.json()["detail"]), (400, visitprep.REF_SAID), (kind, ref))

    def test_a_prep_or_item_not_of_this_path(self):   # slice 2's note: the prep is this profile's
        theirs = prep(snap(U1), by="zed", pid=PID2)
        for raw in (str(theirs), "abc", "0", "-1"):
            r = self.add("robin", raw, "Lost? (fictional)")
            self.assertEqual((r.status_code, r.json()["detail"]), (404, visitprep.NO_PREP), raw)
        self.assertEqual(DB.execute("SELECT COUNT(*) FROM visit_prep_items WHERE prep_id=?", (theirs,)).fetchone()[0], 0)

    def test_at_most_sixty_as_the_writer_sees_them(self):   # Ruling 4: others' private items don't count
        for n in range(visitprep.ITEMS_MAX):
            item(None, f"Lee's {n} (fictional)", by="lee", private=True, position=n)
        self.assertEqual(self.add("robin", "general", "Mine (fictional)").status_code, 201)
        for n in range(visitprep.ITEMS_MAX - 1):
            item(None, f"Shared {n} (fictional)", by="kim", position=100 + n)
        r = self.add("robin", "general", "One too many (fictional)")
        self.assertEqual((r.status_code, r.json()["detail"]), (400, visitprep.ITEMS_SAID))

    def test_an_item_goes_last_or_where_it_was(self):
        for t in ("a", "b", "c"):
            self.add("robin", "general", t)
        self.add("robin", "general", "back at 1", position=1)
        self.assertEqual([t for t, _ in self.texts("robin")], ["a", "back at 1", "b", "c"])



class ItemChanges(RouteCase):
    def setUp(self):
        super().setUp()
        self.s = item(None, "Shared, by Robin (fictional)", by="robin", position=0)
        self.l = item(None, "Lee's own (fictional)", by="lee", private=True, position=1)
        self.k = item(None, "Kim's own (fictional)", by="kim", private=True, position=2)

    def put(self, who, iid, **kw):
        return self.call(who, "PUT", f"/general/items/{iid}", json=kw)

    def rev(self, who, iid):
        return next(i["rev"] for i in self.call(who, "GET", "").json()["general"]["items"] if i["id"] == iid)

    def test_who_changes_which_item(self):   # §7's role matrix
        self.assertEqual(self.put("lee", self.s, text="Lee's words (fictional)", was=self.rev("lee", self.s)).status_code, 403)
        self.assertEqual(self.put("lee", self.s, state="asked").status_code, 403, "a viewer can't tick a shared one")
        self.assertEqual(self.put("lee", self.l, text="Lee, again (fictional)", was=self.rev("lee", self.l)).status_code, 200)
        r = self.put("lee", self.l, state="asked", answer="Not likely; photo it if it spreads (fictional)",
                     was=self.rev("lee", self.l))   # an answer needs its rev (Ruling 11)
        self.assertEqual(r.status_code, 200, r.text)
        mine = next(i for i in r.json()["general"]["items"] if i["id"] == self.l)
        self.assertEqual((mine["state"], mine["answer"]), ("asked", "Not likely; photo it if it spreads (fictional)"))
        self.assertEqual(self.put("kim", self.s, text="Kim's change (fictional)", was=self.rev("kim", self.s)).status_code, 200)
        r = self.put("kim", self.s, private=True)
        self.assertEqual((r.status_code, r.json()["detail"]), (403, visitprep.WRITER_ONLY))
        self.assertEqual(self.put("robin", self.s, private=True).status_code, 200, "its writer")
        self.assertNotIn(self.s, [i["id"] for i in self.call("kim", "GET", "").json()["general"]["items"]])
        self.assertEqual(self.put("lee", self.l, private=False).status_code, 403, "a viewer shares nothing")
        self.assertEqual(self.put("kim", self.k, private=False).status_code, 200)
        self.assertIn(self.k, [i["id"] for i in self.call("robin", "GET", "").json()["general"]["items"]])
        nothing = self.put("robin", 10 ** 9, text="x", was="x").json()
        for who, method in (("robin", "PUT"), ("robin", "DELETE"), ("kim", "PUT"), ("kim", "DELETE")):   # an owner neither
            r = self.call(who, method, f"/general/items/{self.l}", json={"text": "x", "was": "x"} if method == "PUT" else None)
            self.assertEqual((r.status_code, r.json()), (404, nothing), (who, method))
        self.assertEqual(nothing, {"detail": visitprep.NO_ITEM})
        self.assertEqual(self.call("zed", "PUT", f"/general/items/{self.l}", json={"state": "asked"}).status_code, 404)
        self.assertEqual(self.call(None, "DELETE", f"/general/items/{self.l}").status_code, 401)
        self.assertEqual(self.call("lee", "DELETE", f"/general/items/{self.l}").status_code, 200)
        self.assertEqual([(d["change"], d["kind"], d["private"]) for d in self.log()],
                         [("change", "question", True), ("asked", "question", True), ("change", "question", False),
                          ("change", "question", True), ("change", "question", False), ("remove", "question", True)])

    def test_an_item_id_no_row_could_have_is_not_there(self):   # untrusted path: a 404, never SQLite's integer bound
        for iid in (2 ** 63, 10 ** 30, 0):
            for method in ("PUT", "DELETE"):
                r = self.call("robin", method, f"/general/items/{iid}", json={"state": "asked"} if method == "PUT" else None)
                self.assertEqual((r.status_code, r.json()), (404, {"detail": visitprep.NO_ITEM}), (iid, method))

    def test_an_item_under_another_prep_is_not_there(self):
        a, b = prep(snap(U1)), prep(snap(U2))
        x = item(a, "In A (fictional)")
        for where in (str(b), "general"):
            self.assertEqual(self.call("robin", "PUT", f"/{where}/items/{x}", json={"state": "asked"}).status_code, 404, where)
        self.assertEqual(self.call("robin", "PUT", f"/{a}/items/{x}", json={"state": "asked"}).status_code, 200)

    def test_a_save_from_an_older_page_is_refused(self):   # #1563: words need was; a tick or a move doesn't
        old = self.rev("kim", self.s)
        self.assertEqual(self.put("robin", self.s, text="Robin's change (fictional)", was=old).status_code, 200)
        for kw in ({"text": "Kim's (fictional)", "was": old}, {"text": "Kim's (fictional)"}, {"answer": "x", "was": old}):
            r = self.put("kim", self.s, **kw)
            self.assertEqual((r.status_code, r.json()["detail"]), (409, stale.CHANGED), kw)
        self.assertEqual(self.put("kim", self.s, state="not_asked").status_code, 200)
        self.assertEqual(self.put("kim", self.s, position=1).status_code, 200)
        self.assertEqual(self.put("kim", self.s, answer="y" * 2001, was=self.rev("kim", self.s)).json()["detail"],
                         "The answer is too long (at most 2,000 characters).")

    def test_order_by_place_keeps_others_where_they_were(self):   # Ruling 5
        DB.execute("DELETE FROM visit_prep_items")
        a = item(None, "A", position=0); x = item(None, "X, Lee's (fictional)", by="lee", private=True, position=1)   # noqa: E702
        b = item(None, "B", position=2); c = item(None, "C", position=3)   # noqa: E702
        self.assertEqual(self.put("robin", c, position=0).status_code, 200)
        ids = lambda who: [i["id"] for i in self.call(who, "GET", "").json()["general"]["items"]]   # noqa: E731
        self.assertEqual((ids("robin"), ids("lee")), ([c, a, b], [c, a, x, b]))
        self.assertEqual(self.put("lee", x, position=0).status_code, 200, "a viewer's own")
        self.assertEqual((ids("robin"), ids("lee")), ([c, a, b], [x, c, a, b]), "Robin's list unchanged")
        self.assertEqual(self.put("lee", a, position=0).status_code, 403, "a shared one: an editor's")

    def test_a_place_it_already_has_in_ones_list_is_not_logged(self):
        for private in (False, True):
            with self.subTest(private=private):
                self.setUp()
                DB.execute("DELETE FROM visit_prep_items")
                a = item(None, "Robin's (fictional)", private=private, position=0)
                item(None, "Lee's own (fictional)", by="lee", private=True, position=1)
                item(None, "Robin's next (fictional)", position=2)
                r = self.put("robin", a, position=0)
                self.assertEqual(r.status_code, 200, r.text)
                self.assertEqual(self.log(), [])
                self.assertEqual(self.put("robin", a, position=1).status_code, 200)
                self.assertEqual([d["change"] for d in self.log()], ["change"])

    def test_remove_and_undo(self):
        r = self.call("lee", "DELETE", f"/general/items/{self.l}")
        self.assertEqual(r.json()["removed"], {"kind": "question", "text": "Lee's own (fictional)", "ref": None, "state": "open",
                                               "answer": "", "private": True, "position": 1})
        back = self.call("lee", "POST", "/general/items", json=r.json()["removed"])
        self.assertEqual(back.status_code, 201, back.text)
        self.assertEqual([i["text"] for i in back.json()["general"]["items"]], ["Shared, by Robin (fictional)", "Lee's own (fictional)"])
        self.assertEqual(self.call("lee", "DELETE", f"/general/items/{self.s}").status_code, 403)



DRAFT = "- First question?\n2) Second, with  spaces\n\n• Ünïcode question ✓\n"


def draft(text, by="lee", pid=None, created=1):
    """A questions draft as schema step 68 (PREP-2) moves it in: its writer's general item, private, first (position
    -1), its body the draft's sealed JSON string."""
    return DB.execute("""INSERT INTO visit_prep_items(prep_id, profile_id, private_to, position, body, created_by, created_name, created)
                         VALUES(NULL, ?, ?, -1, ?, ?, ?, ?)""",
                      (pid or PID, UID[by], crypto.enc(json.dumps(text, ensure_ascii=False)), UID[by], by, created)).lastrowid

class DefaultWhereUnreadable(RouteCase):
    """A new item's "Only me" default where a stored number of an item can't be read."""

    def damage(self, iid, column, value="x"):
        DB.execute("PRAGMA foreign_keys=OFF")
        DB.execute(f"UPDATE visit_prep_items SET {column}=? WHERE id=?", (value, iid))
        DB.execute("PRAGMA foreign_keys=ON")

    def only_me(self, who):
        r = self.call(who, "GET", "")
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()["only_me"]

    def added(self, who, **kw):
        r = self.add(who, "general", "New one (fictional)", **kw)
        self.assertEqual(r.status_code, 201, r.text)
        return next(i["private"] for i in r.json()["general"]["items"] if i["id"] == r.json()["id"])

    def test_it_is_only_me(self):
        for column, private in (("private_to", True), ("created_by", True), ("prep_id", False), ("profile_id", False)):
            for who in ("robin", "kim"):
                with self.subTest(column=column, who=who):
                    self.setUp()
                    item(None, "Older, for everyone (fictional)", by=who)
                    newest = item(None, "Newest (fictional)", by=who, private=private)
                    if column in ("prep_id", "profile_id"):
                        self.assertFalse(self.only_me(who), "as the newest one is")
                    self.damage(newest, column)
                    self.assertTrue(self.only_me(who))
                    self.assertTrue(self.added(who))

    def test_the_choice_made_is_kept(self):
        self.damage(item(None, "Newest (fictional)", by="kim", private=True), "private_to")
        self.assertFalse(self.added("kim", private=False))

    def test_another_persons_only_me_item_changes_no_default(self):
        for column in ("created_by", "prep_id", "profile_id"):
            with self.subTest(column=column):
                self.setUp()
                item(None, "Kim's, for everyone (fictional)", by="kim")
                self.damage(item(None, "Lee's own (fictional)", by="lee", private=True), column)
                self.assertFalse(self.only_me("kim"))
                self.assertFalse(self.added("kim"))

    def test_another_profiles_item_changes_no_default(self):
        for column in ("private_to", "created_by", "prep_id", "profile_id"):
            with self.subTest(column=column):
                self.setUp()
                item(None, "Kim's, for everyone (fictional)", by="kim")
                self.damage(item(None, "Of the other profile (fictional)", by="zed", pid=PID2), column)
                self.assertFalse(self.only_me("kim"))

    def test_an_unreadable_mark_counts_where_the_row_could_be_ones_own(self):
        item(None, "Kim's, for everyone (fictional)", by="kim")
        other = item(None, "Lee's own (fictional)", by="lee", private=True)
        self.damage(other, "private_to")
        self.assertFalse(self.only_me("kim"), "another's by its writer")
        self.damage(other, "created_by")
        self.assertTrue(self.only_me("kim"), "whose it is can't be told")

    def test_a_blob_or_a_fraction_cant_be_read_either(self):
        for column in ("private_to", "created_by"):
            for value in (b"\x00x", 1.5):
                with self.subTest(column=column, value=value):
                    self.setUp()
                    self.damage(item(None, "Newest (fictional)", by="kim", private=True), column, value)
                    self.assertTrue(self.only_me("kim"))
                    self.assertTrue(self.added("kim"))

    def test_a_newer_shared_item_of_ones_own_doesnt_undo_it(self):
        self.damage(item(None, "Older (fictional)", by="kim", private=True), "private_to")
        item(None, "Newer, for everyone (fictional)", by="kim")
        self.assertTrue(self.only_me("kim"))

    def test_ones_own_mark_that_names_nobody(self):
        self.damage(item(None, "Newest (fictional)", by="kim", private=True), "private_to", 10 ** 9)
        self.assertTrue(self.only_me("kim"))
        self.assertTrue(self.added("kim"))


class DraftLines(RouteCase):   # visit-prep 5 (#1668): a moved questions draft read as its lines, its writer's alone
    def setUp(self):
        super().setUp()
        self.rid = draft(DRAFT)
        self.other = item(None, "Lee's other (fictional)", by="lee", private=True, position=0)

    def general(self, who):
        return self.call(who, "GET", "").json()["general"]["items"]

    def line(self, n):
        return -(self.rid * visitprep.DRAFT_STEP + n + 1)

    def test_a_moved_draft_reads_as_its_lines(self):
        got = self.general("lee")
        self.assertEqual([i["text"] for i in got], ["First question?", "Second, with spaces", "Ünïcode question ✓", "Lee's other (fictional)"])
        lines = got[:3]
        self.assertEqual({(i["kind"], i["private"], i["mine"], i.get("draft"), i["state"]) for i in lines}, {("question", True, True, True, "open")})
        self.assertEqual([i["id"] for i in lines], [self.line(0), self.line(1), self.line(2)])
        self.assertEqual([i["position"] for i in got], [0, 1, 2, 3])
        self.assertNotIn("draft", got[3])

    def test_only_its_writer_reads_it(self):
        for who in ("robin", "kim"):
            self.assertEqual([i["text"] for i in self.general(who)], [], who)
        self.assertEqual(visitprep.count_items(DB, PID, UID["lee"]), 2, "the draft's row counted once")

    def test_question_list_takes_no_cap_when_asked(self):
        text = "\n".join(f"q{i}" for i in range(40))
        self.assertEqual((len(visitprep.summary.question_list(text, most=None)), len(visitprep.summary.question_list(text))), (40, 30))

    def body(self, rid=None):
        return visitprep._open(DB.execute("SELECT body FROM visit_prep_items WHERE id=?", (rid or self.rid,)).fetchone()[0])

    def test_an_edit_unfolds_it(self):
        rev = next(i["rev"] for i in self.general("lee") if i["id"] == self.line(1))
        r = self.call("lee", "PUT", f"/general/items/{self.line(1)}", json={"text": "Second, changed", "was": rev})
        self.assertEqual(r.status_code, 200, r.text)
        got = r.json()["general"]["items"]
        self.assertEqual([i["text"] for i in got], ["First question?", "Second, changed", "Ünïcode question ✓", "Lee's other (fictional)"])
        self.assertTrue(all(i["id"] > 0 and "draft" not in i for i in got), got)
        self.assertEqual(r.json()["id"], got[1]["id"], "the line's own id now")
        self.assertEqual(got[0]["id"], self.rid, "line 0 in the draft's own row")
        self.assertEqual(self.body()["text"], "First question?")
        self.assertEqual(tuple(DB.execute("SELECT created_by, created_name, created, private_to FROM visit_prep_items WHERE id=?", (self.rid,)).fetchone()),
                         (UID["lee"], "lee", 1, UID["lee"]))
        self.assertEqual(DB.execute("SELECT COUNT(*) FROM visit_prep_items WHERE private_to=? AND prep_id IS NULL", (UID["lee"],)).fetchone()[0], 4)
        self.assertEqual({(i["by"], i["at"], i["private"]) for i in got[:3:2]}, {("lee", 1, True)}, "its writer and time kept")
        self.assertEqual(self.log(), [{"change": "change", "kind": "question", "private": True}])

    def test_unfold_keeps_every_line_and_the_order(self):   # Ruling 5: nothing of a draft is lost, past 60 or 1,000 characters
        DB.execute("DELETE FROM visit_prep_items")
        lines = [f"Line {n} (fictional)?" for n in range(70)]
        lines[5] = "L" * 1500
        self.rid = draft("\n".join(lines))
        shared = item(None, "Robin's, for everyone (fictional)", by="robin", position=0)
        r = self.call("lee", "POST", "/general/items", json={"kind": "note", "text": "A note"})
        self.assertEqual((r.status_code, r.json()["detail"]), (400, visitprep.ITEMS_SAID), "the bound applies to the next add")
        self.assertIsInstance(self.body(), str, "a refused add leaves the draft as it was")
        rev = next(i["rev"] for i in self.general("lee") if i["id"] == self.line(69))
        r = self.call("lee", "PUT", f"/general/items/{self.line(69)}", json={"text": "Line 69, changed (fictional)?", "was": rev})
        self.assertEqual(r.status_code, 200, r.text)
        got = [i["text"] for i in self.general("lee")]
        self.assertEqual(got, lines[:69] + ["Line 69, changed (fictional)?", "Robin's, for everyone (fictional)"])
        self.assertEqual(len(got[5]), 1500)
        self.assertEqual([i["id"] for i in self.general("robin")], [shared], "Robin's list unchanged")

    def test_a_remove_unfolds_it(self):
        r = self.call("lee", "DELETE", f"/general/items/{self.line(1)}")
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual((r.json()["removed"]["text"], r.json()["removed"]["position"], r.json()["removed"]["private"]),
                         ("Second, with spaces", 1, True))
        self.assertEqual([i["text"] for i in r.json()["general"]["items"]], ["First question?", "Ünïcode question ✓", "Lee's other (fictional)"])
        back = self.call("lee", "POST", "/general/items", json=r.json()["removed"])
        self.assertEqual(back.status_code, 201, back.text)
        self.assertEqual([i["text"] for i in back.json()["general"]["items"]],
                         ["First question?", "Second, with spaces", "Ünïcode question ✓", "Lee's other (fictional)"])

    def test_a_stale_edit_writes_nothing(self):
        r = self.call("lee", "PUT", f"/general/items/{self.line(0)}", json={"text": "Changed (fictional)", "was": "0" * 20})
        self.assertEqual((r.status_code, r.json()["detail"]), (409, stale.CHANGED))
        r = self.call("lee", "PUT", f"/general/items/{self.line(0)}", json={"answer": "x"})
        self.assertEqual((r.status_code, r.json()["detail"]), (409, stale.CHANGED), "words need was")
        self.assertEqual(self.body(), DRAFT)
        self.assertEqual(DB.execute("SELECT COUNT(*) FROM visit_prep_items").fetchone()[0], 2)

    def test_another_persons_draft_is_not_there(self):   # a plain 404: no 409 telling anyone a draft exists
        rev = next(i["rev"] for i in self.general("lee") if i["id"] == self.line(0))
        before = DB.execute("SELECT * FROM visit_prep_items ORDER BY id").fetchall()
        for who in ("robin", "kim"):
            for method, body in (("PUT", {"text": "x", "was": rev}), ("PUT", {"text": "x", "was": "0" * 20}), ("PUT", {"state": "asked"}),
                                 ("PUT", {"position": 0}), ("DELETE", None)):
                r = self.call(who, method, f"/general/items/{self.line(0)}", json=body)
                self.assertEqual((r.status_code, r.json()), (404, {"detail": visitprep.NO_ITEM}), (who, method, body))
        self.assertEqual([tuple(x) for x in DB.execute("SELECT * FROM visit_prep_items ORDER BY id")], [tuple(x) for x in before])
        r = self.call("lee", "PUT", f"/general/items/{self.line(3)}", json={"state": "asked"})
        self.assertEqual((r.status_code, r.json()["detail"]), (404, visitprep.NO_ITEM), "a line the draft hasn't")
        self.assertIsInstance(self.body(), str, "and nothing unfolded")

    def test_a_line_edited_after_its_draft_was_unfolded_elsewhere_is_stale(self):   # (review: a second tab of the writer's)
        """The writer's words for a draft line sent after another of their pages wrote the draft out as items: 409
        CHANGED (the page keeps what was typed and offers Load it again), never a 404 that drops the words; anyone
        else still finds nothing there; nothing written."""
        rev = next(i["rev"] for i in self.general("lee") if i["id"] == self.line(1))
        r = self.call("lee", "PUT", f"/general/items/{self.line(0)}", json={"state": "asked"})   # (the other tab's change)
        self.assertEqual(r.status_code, 200, r.text)
        before = [tuple(x) for x in DB.execute("SELECT * FROM visit_prep_items ORDER BY id")]
        r = self.call("lee", "PUT", f"/general/items/{self.line(1)}", json={"text": "Typed in the first tab (fictional)", "was": rev})
        self.assertEqual((r.status_code, r.json()["detail"]), (409, stale.CHANGED))
        r = self.call("robin", "PUT", f"/general/items/{self.line(1)}", json={"text": "x", "was": rev})
        self.assertEqual((r.status_code, r.json()), (404, {"detail": visitprep.NO_ITEM}), "another's: still not there")
        for far in (-(2 ** 63) * visitprep.DRAFT_STEP - 5, -(10 ** 40)):   # (no row id SQLite could hold: not there)
            r = self.call("lee", "PUT", f"/general/items/{far}", json={"text": "x", "was": rev})
            self.assertEqual((r.status_code, r.json()), (404, {"detail": visitprep.NO_ITEM}), far)
        self.assertEqual([tuple(x) for x in DB.execute("SELECT * FROM visit_prep_items ORDER BY id")], before)

    def test_a_virtual_id_in_an_appointments_prep_is_404(self):
        a = self.call("lee", "POST", "", json={"appt_ident": visitprep.ident(U1)}).json()["id"]
        for method, body in (("PUT", {"state": "asked"}), ("DELETE", None)):
            r = self.call("lee", method, f"/{a}/items/{self.line(0)}", json=body)
            self.assertEqual((r.status_code, r.json()), (404, {"detail": visitprep.NO_ITEM}), method)
        self.assertIsInstance(self.body(), str)



class ForTheSummary(RouteCase):   # visit-prep 5 (#1668): what the visit summary prints of the visit prep
    def setUp(self):
        super().setUp()
        self.p = prep(snap(U1))
        item(self.p, "Shared Q", position=0, state="asked", answer="Yes")
        item(self.p, "Lee's Q", by="lee", private=True, position=1)
        item(self.p, "A note", position=2, kind="note")
        item(self.p, "", position=3, kind="result", ref={"name": "Ferritin", "unit": "ng/mL", "d": "2026-11-30"})

    def test_print_rows_follow_the_persons_view(self):
        got = visitprep.print_rows(DB, PID, UID["robin"], visitprep.ident(U1), T)
        self.assertEqual((got["questions"], got["notes"]), ([{"text": "Shared Q", "answer": "Yes"}], [{"text": "A note"}]))
        self.assertEqual([(m["kind"], m["text"], m["target"]["flag"], m["gone"]) for m in got["mention"]], [("result", "", "Low", None)])
        self.assertNotIn("Lee's Q", json.dumps(got))
        self.assertEqual(visitprep.print_rows(DB, PID, UID["lee"], visitprep.ident(U1), T)["questions"],
                         [{"text": "Shared Q", "answer": "Yes"}, {"text": "Lee's Q"}])
        item(None, "Any time (fictional)", kind="note")
        self.assertEqual(visitprep.print_rows(DB, PID, UID["robin"], None, T), {"questions": [], "notes": [{"text": "Any time (fictional)"}], "mention": []})
        self.assertEqual(visitprep.print_rows(DB, PID, UID["robin"], visitprep.ident(U2), T), {"questions": [], "notes": [], "mention": []},
                         "an appointment with no prep")

    def test_an_answer_prints_only_once_asked(self):
        item(self.p, "Open, with words (fictional)", position=4, answer="Not yet asked (fictional)")
        got = visitprep.print_rows(DB, PID, UID["robin"], visitprep.ident(U1), T)["questions"]
        self.assertEqual(got[-1], {"text": "Open, with words (fictional)"})

    def test_a_moved_draft_prints_as_its_questions(self):
        draft(DRAFT)
        self.assertEqual(visitprep.print_rows(DB, PID, UID["lee"], None, T)["questions"],
                         [{"text": "First question?"}, {"text": "Second, with spaces"}, {"text": "Ünïcode question ✓"}])
        self.assertEqual(visitprep.print_rows(DB, PID, UID["robin"], None, T)["questions"], [], "its writer's alone")



class Candidates(RouteCase):   # visit-prep 6 (#1668): what may be pulled in since the last visit
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.pid = prof.create_profile(DB, "Cy Example (fictional)", owner_id=UID["robin"])
        DB.execute("INSERT INTO memberships(user_id, profile_id, role) VALUES(?, ?, 'editor'), (?, ?, 'viewer')",
                   (UID["kim"], cls.pid, UID["lee"], cls.pid))

        def lab(name, unit, pts):
            return {"name": name, "unit": unit, "panel": "Fictional", "n": len(pts), "txt": [], "pts": pts}
        with dbm.transaction(DB):
            records.store(DB, cls.pid, {
                "built": "2026-12-01T00:00:00", "source": "fictional", "upcoming": [U1, U2],
                "events": [{"id": 1, "t": "2026-09-01T10:00:00", "k": "visit", "title": "Office visit (fictional)", "sub": ""},
                           {"id": 2, "t": "2026-10-02T09:00:00", "k": "visit", "title": "Follow-up visit (fictional)", "sub": ""},
                           {"id": 3, "t": "2026-12-17T08:00:00", "k": "visit", "title": "Today's visit (fictional)", "sub": ""}],
                "labs": [lab("Ferritin", "ng/mL", [["2026-09-20T08:00:00", 40, 15, 150, ""], ["2026-11-30T08:00:00", 12, 15, 150, "L"],
                                                   ["2026-11-30T15:00:00", 14, 15, 150, "L"]]),
                         lab("Vitamin D", "ng/mL", [["2026-11-15T08:00:00", 32, 30, 100, ""]]),
                         lab("ALT", "U/L", [["2026-12-01T08:00:00", 60, 7, 56, "H"]]),
                         lab("Hemoglobin", "g/dL", [["2026-09-15T08:00:00", 13.1, 12, 16, ""]])]}, "dataset")
        ents = {"before": {"kind": "symptom", "t": "2026-09-30", "title": "Before the last visit (fictional)", "severity": 2},
                "visit_day": {"kind": "note", "t": "2026-10-02", "note": "On the visit's day (fictional)"},
                "headache": {"kind": "symptom", "t": "2026-10-05", "title": "Headache (fictional)", "severity": 3},
                "rash": {"kind": "symptom", "t": "2026-11-28", "title": "Rash, left forearm (fictional)", "severity": 4},
                "note": {"kind": "note", "t": "2026-12-01", "note": "Slept badly (fictional)"}}
        fus = {"due": {"text": "Repeat ferritin (fictional)", "due": "2027-02-01"}, "open": {"text": "Call the clinic (fictional)"},
               "done": {"text": "Done already (fictional)", "done": True}}
        with dbm.transaction(DB):
            cls.j = type("J", (), {k: journal.add(DB, cls.pid, WHO["robin"], journal.check(DB, cls.pid, e)) for k, e in ents.items()})
            cls.f = type("F", (), {k: followups.add(DB, cls.pid, WHO["robin"], followups.check(b, T)) for k, b in fus.items()})

    def cands(self, who, where="general", pid=None):
        return self.c[who].get(f"/api/profiles/{pid or self.pid}/prep/{where}/candidates", headers=H)

    def got(self, who="robin", prep_id=None):
        return visitprep.candidates(DB, self.pid, UID[who], prep_id, T)

    def preview_since(self, pid):
        r = self.c["robin"].post(f"/api/profiles/{pid}/summary/preview", json={"sections": ["out_of_range"]}, headers=H)
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def test_since_is_the_last_visit_before_the_day_else_ninety_days(self):
        ev = [{"id": 1, "t": "2026-09-01T10:00:00", "k": "visit", "title": "Office visit (fictional)", "sub": ""},
              {"id": 2, "t": "2026-10-02T09:00:00", "k": "visit", "title": "Follow-up visit (fictional)", "sub": ""},
              {"id": 3, "t": "2026-12-17T08:00:00", "k": "visit", "title": "Today's visit (fictional)", "sub": ""},
              {"id": 4, "t": "2026-11-01", "k": "visit", "title": "Hidden (fictional)", "hidden": True}]
        self.assertEqual(visitprep.since({"events": ev}, "2026-12-17"), {"date": "2026-10-02", "visit": True})
        self.assertEqual(visitprep.since({"events": ev}, "2026-10-02"), {"date": "2026-09-01", "visit": True}, "a visit on the day isn't before it")
        self.assertEqual(visitprep.since({"events": []}, "2026-12-17"), {"date": "2026-09-18", "visit": False, "days": 90})

    def test_since_is_the_visit_summarys(self):
        for pid, want in ((self.pid, "2026-10-02"), (PID, "2026-09-18")):
            self.assertEqual(self.preview_since(pid)["since"]["date"], want)
            self.assertEqual(visitprep.candidates(DB, pid, UID["robin"], None, T)["since"]["date"], want)

    def test_journal_entries_since_newest_first(self):
        got, j = self.got(), self.j
        self.assertEqual([(x["id"], x["kind"], x["t"][:10], x["title"], x["severity"], x["in"]) for x in got["journal"]],
                         [(j.note, "note", "2026-12-01", "", None, False),
                          (j.rash, "symptom", "2026-11-28", "Rash, left forearm (fictional)", 4, False),
                          (j.headache, "symptom", "2026-10-05", "Headache (fictional)", 3, False)])
        self.assertEqual(got["journal_more"], 0)

    def test_at_most_fifty_journal_entries(self):
        extra = []
        try:
            with dbm.transaction(DB):
                for n in range(50):
                    extra.append(journal.add(DB, self.pid, WHO["robin"], journal.check(
                        DB, self.pid, {"kind": "symptom", "t": "2026-11-01", "title": f"Extra {n} (fictional)", "severity": 1})))
            got = self.got()
            self.assertEqual((len(got["journal"]), got["journal_more"]), (50, 3))
            self.assertEqual([x["id"] for x in got["journal"][:2]], [self.j.note, self.j.rash])
            self.assertNotIn(self.j.headache, [x["id"] for x in got["journal"]])
        finally:
            with dbm.transaction(DB):
                for jid in extra:
                    DB.execute("DELETE FROM journal WHERE id=? AND profile_id=?", (jid, self.pid))
                records._bump(DB, self.pid)

    def test_results_since_one_per_lab_and_unit_flagged_first(self):
        got = self.got()["results"]
        self.assertEqual(got, [
            {"name": "ALT", "unit": "U/L", "d": "2026-12-01", "value": "60", "range": "7–56", "flag": "High", "in": False},
            {"name": "Ferritin", "unit": "ng/mL", "d": "2026-11-30", "value": "14", "range": "15–150", "flag": "Low", "in": False},
            {"name": "Vitamin D", "unit": "ng/mL", "d": "2026-11-15", "value": "32", "range": "30–100", "flag": None, "in": False}])
        self.assertEqual([(r["name"], r["d"], r["flag"], r["value"]) for r in got if r["flag"]],
                         [(r["name"], r["date"], r["flag"], r["value"]) for r in self.preview_since(self.pid)["out_of_range"]],
                         "the flagged rows are the visit summary's out of range ones")

    def test_open_followups_due_first(self):
        self.assertEqual([(x["id"], x["text"], x["due"], x["in"]) for x in self.got()["followups"]],
                         [(self.f.due, "Repeat ferritin (fictional)", "2027-02-01", False), (self.f.open, "Call the clinic (fictional)", None, False)])

    def test_a_past_preps_since_is_its_own_day(self):
        p = prep(snap({"t": "2026-09-10T09:00:00", "title": "Gone by (fictional)", "where": "Riverside Clinic"}), pid=self.pid)   # (no longer upcoming)
        got = visitprep.candidates(DB, self.pid, UID["robin"], p, T)
        self.assertEqual(got["since"], {"date": "2026-09-01", "visit": True})
        self.assertIn("Before the last visit (fictional)", [x["title"] for x in got["journal"]])

    def test_a_rescheduled_appointments_since_is_its_day_now(self):   # review M2: the records' day now, not the one the prep kept
        p = prep(snap(U2, t="2026-09-10T09:00:00"), pid=self.pid)   # (kept on Sep 10; the records list it, by its key, on Feb 1)
        self.assertEqual(visitprep.candidates(DB, self.pid, UID["robin"], p, T)["since"], {"date": "2026-10-02", "visit": True})

    def lab_profile(self, labs):
        """A profile of robin's of its own, with these labs and no visits (since: 2026-09-18)."""
        pid = prof.create_profile(DB, "Lab Example (fictional)", owner_id=UID["robin"])
        with dbm.transaction(DB):
            records.store(DB, pid, {"built": "2026-12-01T00:00:00", "source": "fictional", "events": [], "upcoming": [],
                                    "labs": [{"name": n, "unit": u, "panel": "Fictional", "n": len(pts), "txt": [], "pts": pts} for n, u, pts in labs]}, "dataset")
        return pid

    def test_a_result_whose_draws_date_is_fixed_stays_in_the_prep(self):
        """Its item kept the day it was added with, and said "No longer in the records" once Fix date moved the draw."""
        pid = prof.create_profile(DB, "Moved draw (fictional)", owner_id=UID["robin"])
        t = "2026-11-20T08:00:00"
        with dbm.transaction(DB):
            records.store(DB, pid, {"built": "2026-12-01T00:00:00", "source": "fictional", "upcoming": [],
                                    "events": [{"id": 1, "t": t, "k": "lab", "title": "1 lab result", "sub": ""}, {"id": 2, "t": t, "k": "labitem", "title": "Panel", "sub": ""}],
                                    "details": {"1": {"type": "labday", "ids": [2]},
                                                "2": {"type": "result", "rows": [["Sodium", "140", "mmol/L", "", ""], ["Strep", "Not detected", "", "", ""]]}},
                                    "labs": [{"name": "Sodium", "unit": "mmol/L", "n": 1, "txt": [], "pts": [[t, 140, 135, 145, "", "140"]]},
                                             {"name": "Strep", "unit": "", "n": 0, "pts": [], "txt": [[t, "Not detected"]]}]}, "dataset")
        refs = [{"name": "Sodium", "unit": "mmol/L", "d": "2026-11-20"}, {"name": "Strep", "unit": "", "d": "2026-11-20", "words": True}]
        for n, ref in enumerate(refs):
            item(None, "", pid=pid, position=n, kind="result", ref=ref)
        got = lambda: [((i["target"] or {}).get("value"), (i["target"] or {}).get("on")) for i in visitprep.preps(DB, pid, UID["robin"], T)["general"]["items"]]   # noqa: E731
        self.assertEqual(got(), [("140", None), ("Not detected", None)])
        draw = next(e["id"] for e in json.loads(records.served(DB, pid))["events"] if e["k"] == "lab")
        with dbm.transaction(DB):
            eid, _ = edits.add(DB, pid, UID["robin"], "date", draw, t="2026-10-20T08:00")
        self.assertEqual(got(), [("140", "2026-10-20"), ("Not detected", "2026-10-20")])
        self.assertEqual([r["in"] for r in visitprep.candidates(DB, pid, UID["robin"], None, T)["results"]], [True, True], "in the prep already")
        # added while its date is fixed, and that changed or undone since: there still, on another day
        DB.execute("DELETE FROM visit_prep_items WHERE profile_id=?", (pid,))
        for ref in refs:
            body = visitprep.check_item(DB, pid, UID["robin"], {"kind": "result", "text": "", "ref": {**ref, "d": "2026-10-20", "was": "2020-01-01"}})
            visitprep.add_item(DB, pid, WHO["robin"], None, body, False)
        said = lambda: [i.get("gone") for i in visitprep.preps(DB, pid, UID["robin"], T)["general"]["items"]]   # noqa: E731
        self.assertEqual(said(), [None, None])
        with dbm.transaction(DB):
            eid, _ = edits.add(DB, pid, UID["robin"], "date", draw, t="2026-10-22T08:00")
        self.assertEqual(said(), ["Its date was changed; add it again"] * 2)
        with dbm.transaction(DB):
            edits.remove(DB, pid, eid)
        self.assertEqual(said(), ["Its date was changed; add it again"] * 2)
        kept = visitprep.preps(DB, pid, UID["robin"], T)["general"]["items"][0]["ref"]
        self.assertEqual(visitprep._ref_shape("result", kept), {**refs[0], "d": "2026-10-20", "was": "2026-11-20"}, "an export's too")
        DB.execute("DELETE FROM imports WHERE profile_id=?", (pid,))
        with dbm.transaction(DB):
            records._bump(DB, pid)
        self.assertEqual(said(), ["No longer in the records"] * 2)

    def test_a_lab_flagged_then_in_range_lists_its_flagged_result(self):   # review M3: as the summary's out of range row
        pid = self.lab_profile([("CRP", "mg/L", [["2026-11-01T08:00:00", 12, 0, 5, "H"], ["2026-12-01T08:00:00", 3, 0, 5, ""]]),
                                ("Sodium", "mmol/L", [["2026-11-20T08:00:00", 140, 135, 145, ""]])])
        got = visitprep.candidates(DB, pid, UID["robin"], None, T)["results"]
        self.assertEqual([(r["name"], r["d"], r["value"], r["flag"]) for r in got], [("CRP", "2026-11-01", "12", "High"), ("Sodium", "2026-11-20", "140", None)])
        r = self.c["robin"].post(f"/api/profiles/{pid}/summary/preview", json={"sections": ["out_of_range"]}, headers=H).json()
        self.assertEqual([(r["name"], r["d"], r["flag"]) for r in got if r["flag"]], [(x["name"], x["date"], x["flag"]) for x in r["out_of_range"]])

    def test_a_result_dated_ahead_isnt_the_newest_since_the_visit(self):   # #2033: a year typed wrong stood for its lab
        pid = self.lab_profile([("CRP", "mg/L", [["2026-11-01T08:00:00", 12, 0, 5, "H"], ["2099-05-01T08:00:00", 30, 0, 5, "H"]]),
                                ("Potassium", "mmol/L", [["2099-05-01T08:00:00", 6, 3, 5, "H"]]),
                                ("Sodium", "mmol/L", [["2026-11-20T08:00:00", 140, 135, 145, ""], ["2099-05-01T08:00:00", 160, 135, 145, "H"]])])
        got = visitprep.candidates(DB, pid, UID["robin"], None, T)["results"]
        self.assertEqual([(r["name"], r["d"], r["value"], r["flag"], r.get("ahead")) for r in got],
                         [("CRP", "2026-11-01", "12", "High", None), ("Potassium", "2099-05-01", "6", "High", True), ("Sodium", "2099-05-01", "160", "High", True)],
                         "a flagged one is never lost behind one in range: marked, after those up to today")
        got = visitprep.candidates(DB, pid, UID["robin"], None, date(2099, 5, 1))["results"]
        self.assertEqual([(r["value"], r.get("ahead")) for r in sorted(got, key=lambda r: r["value"])], [("160", None), ("30", None), ("6", None)], "from that day on they count")
        plain = [["2026-11-20T08:00:00", 140, 135, 145, ""], ["2099-05-01T08:00:00", 141, 135, 145, ""]]
        for pts, want in ((plain, ("140", None)), (plain[1:], ("141", True))):
            r, = visitprep.candidates(DB, self.lab_profile([("Sodium", "mmol/L", pts)]), UID["robin"], None, T)["results"]
            self.assertEqual((r["value"], r.get("ahead")), want)

    def test_words_dated_ahead_since_the_visit(self):   # #2033: chosen as the numbers are
        old, new = "2026-11-20T08:00:00", "2099-05-01T08:00:00"

        def got(*said):
            pid = prof.create_profile(DB, "Words ahead (fictional)", owner_id=UID["robin"])
            with dbm.transaction(DB):
                records.store(DB, pid, {"events": [{"id": n, "t": t, "k": "labitem", "title": "Strep", "sub": ""} for n, (t, _, _) in enumerate(said, 1)],
                                        "details": {str(n): {"type": "result", "name": "Strep", "rows": [["Strep", v, "", "", f]]} for n, (_, v, f) in enumerate(said, 1)},
                                        "labs": [{"name": "Strep", "unit": "", "panel": "", "pts": [], "txt": [[t, v] for t, v, _ in said]}]}, "upload", fmt="csv")
            r, = visitprep.candidates(DB, pid, UID["robin"], None, T)["results"]
            return r["value"], r["words"], r.get("ahead")
        self.assertEqual(got((old, "Pending", ""), (new, "Detected", "A")), ("Detected", True, True))
        self.assertEqual(got((old, "Detected", "A"), (new, "Growth", "A")), ("Detected", True, None))
        self.assertEqual(got((old, "Pending", ""), (new, "Seen", "")), ("Pending", True, None))
        self.assertEqual(got((new, "Seen", "")), ("Seen", True, True))

    def test_a_result_dated_ahead_keeps_its_mark_in_the_prep(self):   # #2033: and where it's printed
        pid, old, new = self.lab_profile([]), "2026-11-20T08:00:00", "2099-05-01T08:00:00"
        with dbm.transaction(DB):
            records.store(DB, pid, {"events": [], "labs": [
                {"name": "Sodium", "unit": "mmol/L", "panel": "", "n": 2, "txt": [], "pts": [[old, 140, 135, 145, ""], [new, 160, 135, 145, "H"]]},
                {"name": "Strep", "unit": "", "panel": "", "n": 0, "pts": [], "txt": [[old, "Not detected"], [new, "Detected"]]}]}, "upload", fmt="csv")
        for n, (name, unit, d) in enumerate([("Sodium", "mmol/L", old), ("Sodium", "mmol/L", new), ("Strep", "", old), ("Strep", "", new)]):
            item(None, "", pid=pid, position=n, kind="result", ref={"name": name, "unit": unit, "d": d[:10], **({} if unit else {"words": True})})
        marks = lambda today: [i["target"].get("ahead") for i in visitprep.preps(DB, pid, UID["robin"], today)["general"]["items"]]   # noqa: E731
        self.assertEqual(marks(T), [None, True, None, True])
        self.assertEqual(marks(date(2099, 5, 1)), [None] * 4, "from that day on, none")
        lines = [visitprep.ref_line(m, lambda d: d) for m in visitprep.print_rows(DB, pid, UID["robin"], None, T)["mention"]]
        self.assertEqual([", dated ahead of today" in x for x in lines], [False, True, False, True], lines)

    def test_at_most_fifty_results_the_flagged_first(self):   # review M4: a prep holds 60 at most; the list as long as the journal's
        labs = [(f"Lab {n:02} (fictional)", "U", [["2026-11-10T08:00:00", 5, 1, 9, ""]]) for n in range(51)]
        labs += [(f"Zinc {n} (fictional)", "U", [["2026-11-01T08:00:00", 20, 1, 9, "H"]]) for n in range(2)]
        got = visitprep.candidates(DB, self.lab_profile(labs), UID["robin"], None, T)
        self.assertEqual((len(got["results"]), got["results_more"]), (50, 3))
        self.assertEqual([r["name"] for r in got["results"][:2]], ["Zinc 0 (fictional)", "Zinc 1 (fictional)"], "the flagged kept, first")
        self.assertEqual(self.got()["results_more"], 0)

    def test_a_kept_day_no_calendar_has_is_todays_since(self):   # untrusted input: an import's appointment on "2026-11-99", never a 500
        p = prep(snap(U1, t="2026-11-99T09:00:00"))   # (PID: no visits, so the 90 days are counted back from a day)
        self.assertEqual(visitprep.candidates(DB, PID, UID["robin"], p, T)["since"], {"date": "2026-09-18", "visit": False, "days": 90})
        r = self.c["robin"].get(f"/api/profiles/{PID}/prep/{p}/candidates", headers=H)
        self.assertEqual((r.status_code, r.json().get("since")), (200, {"date": "2026-09-18", "visit": False, "days": 90}), r.text[:200])

    def test_what_is_in_the_prep_already_is_marked(self):
        p = prep(snap(U1), pid=self.pid)
        item(p, "", kind="journal", ref={"id": self.j.rash}, pid=self.pid)
        item(p, "", kind="result", ref={"name": "Ferritin", "unit": "ng/mL", "d": "2026-11-30"}, position=1, pid=self.pid)
        item(p, "", by="lee", private=True, kind="followup", ref={"id": self.f.due}, position=2, pid=self.pid)

        def marked(got):
            return ({x["id"] for x in got["journal"] if x["in"]}, {x["name"] for x in got["results"] if x["in"]},
                    {x["id"] for x in got["followups"] if x["in"]})
        self.assertEqual(marked(self.got("robin", p)), ({self.j.rash}, {"Ferritin"}, set()))
        self.assertEqual(marked(self.got("lee", p)), ({self.j.rash}, {"Ferritin"}, {self.f.due}))
        self.assertEqual(marked(self.got("robin", None)), (set(), set(), set()), "the general prep holds none of them")
        row = next(x for x in self.got("robin", p)["results"] if x["name"] == "Ferritin")
        target = next(i for q in visitprep.preps(DB, self.pid, UID["robin"], T)["preps"] if q["id"] == p
                      for i in q["items"] if i["kind"] == "result")["target"]
        self.assertEqual({k: v for k, v in row.items() if k != "in"}, target, "a result row is the reference's target once added")

    def test_candidates_are_a_members_read(self):
        for who, want in (("robin", 200), ("kim", 200), ("lee", 200), ("zed", 404), (None, 401)):
            r = self.cands(who)
            self.assertEqual(r.status_code, want, f"{who}: {r.text[:200]}")
            if want == 200:
                self.assertEqual(r.headers.get("cache-control"), "no-store")
        other = self.c["robin"].post(f"/api/profiles/{PID}/prep", json={"appt_ident": visitprep.ident(U1)}, headers=H).json()["id"]
        r = self.cands("robin", other)
        self.assertEqual((r.status_code, r.json()["detail"]), (404, visitprep.NO_PREP), "another profile's prep isn't here")
        r = self.cands("robin", "abc")
        self.assertEqual((r.status_code, r.json()["detail"]), (404, visitprep.NO_PREP))
        self.assertEqual(self.cands("robin", "0").status_code, 404)

    def test_only_what_the_reader_sees_is_marked_in(self):
        p = self.c["robin"].post(f"/api/profiles/{self.pid}/prep", json={"appt_ident": visitprep.ident(U1)}, headers=H).json()["id"]
        add = lambda who, body: self.c[who].post(f"/api/profiles/{self.pid}/prep/{p}/items", json=body, headers=H)   # noqa: E731
        self.assertEqual(add("robin", {"kind": "journal", "ref": {"id": self.j.rash}, "private": False}).status_code, 201)
        self.assertEqual(add("lee", {"kind": "followup", "ref": {"id": self.f.due}}).status_code, 201)
        got = {who: self.cands(who, p).json() for who in ("robin", "kim", "lee")}

        def unmarked(c):
            return {k: [{x: y for x, y in r.items() if x != "in"} for r in v] if isinstance(v, list) else v for k, v in c.items()}
        self.assertEqual(unmarked(got["robin"]), unmarked(got["lee"]), "the same rows for each, apart from what's in")
        for who, mine in (("robin", False), ("kim", False), ("lee", True)):
            self.assertEqual(next(x["in"] for x in got[who]["followups"] if x["id"] == self.f.due), mine, who)
            self.assertTrue(next(x["in"] for x in got[who]["journal"] if x["id"] == self.j.rash), who)

    def test_reading_them_writes_nothing(self):
        p = self.c["robin"].post(f"/api/profiles/{self.pid}/prep", json={"appt_ident": visitprep.ident(U1)}, headers=H).json()["id"]
        tables = ("activity", "visit_preps", "visit_prep_items", "journal", "followups")

        def counts():
            return [DB.execute(f"SELECT COUNT(*) FROM {t} WHERE profile_id=?", (self.pid,)).fetchone()[0] for t in tables]
        was = counts()
        for who in ("robin", "kim", "lee"):
            for where in ("general", p):
                self.assertEqual(self.cands(who, where).status_code, 200, who)
        self.assertEqual(counts(), was)
        self.assertEqual(DB.execute("SELECT COUNT(*) FROM visit_preps WHERE profile_id=?", (self.pid,)).fetchone()[0], 1, "no prep made")

    def test_reading_them_never_puts_the_records_together(self):   # (the Overview's first load: as test_reading_the_prep_never_puts_the_records_together)
        records.served(DB, self.pid)   # (the records kept, as the page's GET …/data leaves them)

        def never(*_a, **_k):
            raise AssertionError("the records put together")
        with mock.patch.object(records, "assemble", never), mock.patch.object(records, "_assemble", never):
            r = self.cands("lee")
            self.assertEqual(r.status_code, 200, r.text)
            self.assertEqual(len(r.json()["results"]), 3)


class RouteVisibility(RouteCase):
    def test_anothers_private_item_is_in_no_reply_and_no_log(self):   # §6, §7: the important set, through every route
        a = self.call("lee", "POST", "", json={"appt_ident": visitprep.ident(U1)}).json()["id"]
        for where in (a, "general"):
            self.assertEqual(self.add("lee", where, "Zq7Canary, Lee's question (fictional)").status_code, 201)
        replies = []
        for who in ("robin", "kim"):
            replies.append(self.call(who, "GET", "").json())
            replies.append(self.call(who, "POST", "", json={"appt_ident": visitprep.ident(U1)}).json())
            r = self.add(who, a, f"{who}'s (fictional)", private=True)
            replies.append(r.json())
            mine = r.json()["id"]
            replies.append(self.call(who, "PUT", f"/{a}/items/{mine}", json={"state": "asked"}).json())
            replies.append(self.call(who, "DELETE", f"/{a}/items/{mine}").json())
        r = self.call("kim", "PUT", f"/{a}", json={"appt_ident": visitprep.ident(U2)})   # moved, then removed: their replies too
        self.assertEqual(r.status_code, 200, r.text)
        replies.append(r.json())
        r = self.call("robin", "DELETE", f"/{a}")
        self.assertEqual(r.status_code, 200, r.text)
        replies.append(r.json())
        self.assertNotIn("Zq7Canary", json.dumps(replies))
        self.assertEqual([len(p["items"]) for p in replies[0]["preps"]], [0])
        self.assertIn("Zq7Canary", json.dumps(self.call("lee", "GET", "").json()), "its writer sees it")
        logged = json.dumps(activity._rows(DB, "profile_id=? AND action='prep'", (PID,), None, 500))
        for words in ("Zq7Canary", "Follow-up visit", "Riverside", "upcoming|"):
            self.assertNotIn(words, logged)
        self.assertIn({"change": "add", "kind": "question", "private": True}, self.log())

    def test_anothers_private_item_is_not_in_the_owners_log_nor_export(self):   # the plan's Goal: "and in the activity log"
        for who in ("lee", "kim", "robin"):
            self.assertEqual(self.add(who, "general", f"{who}'s own (fictional)", private=True).status_code, 201, who)
        self.assertEqual(self.add("robin", "general", "For everyone (fictional)", private=False).status_code, 201)
        self.assertEqual(len(self.log()), 4, "all four are kept")
        seen = lambda entries: sorted((e["actor"], bool(e["detail"].get("private"))) for e in entries if e["action"] == "prep")   # noqa: E731
        robin = [("robin", False), ("robin", True)]
        for q in ("", "?action=prep", "?group=records", f"?actor={UID['lee']}", f"?actor={UID['kim']}"):
            r = self.c["robin"].get(f"/api/profiles/{PID}/activity{q}", headers=H)
            self.assertEqual(r.status_code, 200, r.text)
            self.assertEqual(seen(r.json()), robin if "actor" not in q else [], q)
        z = zipfile.ZipFile(io.BytesIO(self.c["robin"].get(f"/api/profiles/{PID}/export", headers=H).content))
        self.assertEqual(seen(json.loads(z.read("activity.json"))), robin, "an owner's export neither")
        self.assertEqual(self.c["lee"].get(f"/api/profiles/{PID}/activity", headers=H).status_code, 403, "the log is owners' alone")

    def test_a_viewers_private_write_leaves_the_prep_as_others_see_it(self):   # nothing changes for anyone else, its rev neither
        p = prep(snap(U2, t="2027-01-20"))   # kept from before the appointment moved: a shared write would refresh it
        rev = lambda: next(x["rev"] for x in self.call("robin", "GET", "").json()["preps"] if x["id"] == p)   # noqa: E731
        before = rev()
        self.assertEqual(self.add("lee", p, "Lee's own (fictional)").status_code, 201)
        self.assertEqual(self.call("lee", "POST", "", json={"appt_ident": visitprep.ident(U2)}).status_code, 200)
        self.assertEqual(rev(), before)
        self.assertEqual(self.add("kim", p, "For everyone (fictional)", private=False).status_code, 201)
        self.assertNotEqual(rev(), before, "a shared one keeps the appointment as the list has it now (Ruling 9)")

    def test_places_leave_no_gap_where_anothers_private_item_is(self):   # Ruling 4: a position is a place in one's own list
        a, x, b = (self.add("robin", "general", "A (fictional)", private=False).json()["id"],
                   self.add("lee", "general", "Lee's own (fictional)").json()["id"],
                   self.add("robin", "general", "B (fictional)", private=False).json()["id"])
        seen = lambda who: [(i["id"], i["position"]) for i in self.call(who, "GET", "").json()["general"]["items"]]   # noqa: E731
        self.assertEqual((seen("robin"), seen("lee")), ([(a, 0), (b, 1)], [(a, 0), (x, 1), (b, 2)]))
        self.assertEqual(self.call("robin", "PUT", f"/general/items/{b}", json={"position": seen("robin")[0][1]}).status_code, 200)
        self.assertEqual((seen("robin"), [i for i, _ in seen("lee")]), ([(b, 0), (a, 1)], [b, a, x]), "PUT's position is GET's")


class ForThePage(RouteCase):   # visit-prep 4 (#1668): what the drawer needs from the reply
    def test_each_item_says_whether_the_reader_wrote_it(self):   # only "Make it only mine" uses it; nothing about anyone else
        self.add("kim", "general", "Kim's, shared (fictional)", private=False)
        self.add("robin", "general", "Robin's, shared (fictional)", private=False)
        self.add("lee", "general", "Lee's own (fictional)")
        mine = lambda who: [(i["text"], i["mine"]) for i in self.call(who, "GET", "").json()["general"]["items"]]   # noqa: E731
        self.assertEqual(mine("kim"), [("Kim's, shared (fictional)", True), ("Robin's, shared (fictional)", False)])
        self.assertEqual(mine("lee"), [("Kim's, shared (fictional)", False), ("Robin's, shared (fictional)", False), ("Lee's own (fictional)", True)])

    def test_the_appointments_are_the_records_own(self):   # read from the imports' lists, as the records put them together
        data = records.assemble(DB, PID) or {}
        want = {}
        for u in data.get("upcoming") or []:
            if (d := visitprep.summary._day(u.get("t"))) and d >= T.isoformat():
                want.setdefault(visitprep.ident(u), u)
        got = visitprep._live(DB, PID, T)
        self.assertEqual(list(got), list(want))
        self.assertEqual([(u["t"], u["title"], u.get("who"), u.get("where")) for u in got.values()],
                         [(u["t"], u["title"], u.get("who"), u.get("where")) for u in want.values()])
        self.assertIn(visitprep.ident(U1), got)

    def test_the_appointments_are_the_records_own_across_imports(self):   # review of 1ea69f75: order, repeats, a move, zones, one typed in
        from server import calendar
        pid = prof.create_profile(DB, "Cal Example (fictional)", owner_id=UID["robin"])
        ver = {records.VER: {"server": "fict-server", "at": "2026-12-01T00:00:00Z", "of": "fict"}}
        x = {"t": "2027-03-01T10:00:00", "title": "Repeated visit (fictional)", "who": "Dr. Fictional Moss", "where": "Harbour Clinic"}
        k = {"t": "2027-03-02", "title": "Keyed visit (fictional)", "who": "", "where": "Lakeside Lab", "key": "fhir:Appointment/fict-move"}
        first = [x, k, {"t": "2027-03-03T09:00:00Z", "title": "In UTC (fictional)", "who": "", "where": "A"},
                 {"t": "2027-03-04T09:00:00+02:00", "title": "With an offset (fictional)", "who": "", "where": "B"},
                 {"t": "2026-12-01", "title": "Before today (fictional)", "who": "", "where": "C"}]
        second = [{**x, **ver}, {**k, "t": "2027-03-09", **ver}, {"t": "2027-03-05", "title": "Only in the second (fictional)", "who": "", "where": "D", **ver}]
        with dbm.transaction(DB):
            records.store(DB, pid, {"events": [], "labs": [], "upcoming": first}, "dataset")
            records.store(DB, pid, {"events": [], "labs": [], "upcoming": second}, "fhir")
        typed = self.c["robin"].post(f"/api/profiles/{pid}/manual", headers=H, json={"save": True, "items": [
            {"kind": "upcoming", "date": "2027-03-06", "time": "08:15", "title": "Typed in (fictional)", "where": "E"}]})
        self.assertEqual(typed.status_code, 200, typed.text)
        data = records.assemble(DB, pid) or {}
        rows = [{n: v for n, v in u.items() if n != records.VER} for _, u in calendar.upcoming_rows(DB, pid)]
        self.assertEqual(rows, data["upcoming"], "the imports' own lists, joined as the records join them")
        self.assertEqual(len(rows), 9)
        want = {}
        for u in data["upcoming"]:
            if (d := visitprep.summary._day(u.get("t"))) and d >= T.isoformat():
                want.setdefault(visitprep.ident(u), u)
        got = visitprep._live(DB, pid, T)
        self.assertEqual([(i, u["t"]) for i, u in got.items()], [(i, u["t"]) for i, u in want.items()])
        self.assertEqual(list(got)[:5], [visitprep.ident(x), "upcoming|fhir:Appointment/fict-move", "upcoming|2027-03-03T09:00:00Z|In UTC (fictional)|A",
                                                "upcoming|2027-03-04T09:00:00+02:00|With an offset (fictional)|B",
                                                "upcoming|2027-03-05|Only in the second (fictional)|D"])
        self.assertEqual(got["upcoming|fhir:Appointment/fict-move"]["t"], "2027-03-02", "the first import's, as the records list it first")
        self.assertTrue(list(got)[-1].startswith("upcoming|manual:"), list(got))
        self.assertEqual(len(got), 6)

    def test_reading_the_prep_never_puts_the_records_together(self):   # (#1928's CI: ten years' took half a second on every read, the Overview's first load slowed)
        a = self.call("robin", "POST", "", json={"appt_ident": visitprep.ident(U1)}).json()["id"]
        self.add("robin", a, "Shared question (fictional)", private=False)
        self.assertEqual(self.add("robin", a, "", kind="result", ref={"name": "Ferritin", "unit": "ng/mL", "d": "2026-11-30"}, private=False).status_code, 201)
        records.served(DB, PID)   # (the records kept, as the page's GET …/data leaves them)

        def never(*_a, **_k):
            raise AssertionError("the records put together")
        with mock.patch.object(records, "assemble", never), mock.patch.object(records, "_assemble", never):
            r = self.call("lee", "GET", "")
            self.assertEqual(r.status_code, 200, r.text)
            self.assertEqual([p["status"] for p in r.json()["preps"]], ["upcoming"])
            self.assertEqual([(i["kind"], (i.get("target") or {}).get("flag")) for i in r.json()["preps"][0]["items"]],
                             [("question", None), ("result", "Low")], "a result's reference read from the kept records")
            self.assertEqual(self.add("robin", a, "Another (fictional)", private=False).status_code, 201)


class AddingResults(RouteCase):   # visit-prep 6 review (I2): Add ticked's results checked against the kept records, never put together in the write
    def test_adding_a_result_never_puts_the_records_together(self):
        records.served(DB, PID)   # (the records kept, as the page's GET …/data leaves them)

        def never(*_a, **_k):
            raise AssertionError("the records put together")
        with mock.patch.object(records, "assemble", never), mock.patch.object(records, "_assemble", never):
            for d in ("2026-11-30", "2026-11-30"):
                r = self.add("robin", "general", "", kind="result", ref={"name": "Ferritin", "unit": "ng/mL", "d": d}, private=False)
                self.assertEqual(r.status_code, 201, r.text)
            r = self.add("robin", "general", "", kind="result", ref={"name": "Ferritin", "unit": "ng/mL", "d": "2026-10-01"}, private=False)
            self.assertEqual((r.status_code, r.json()["detail"]), (404, visitprep.NO_RECORD), "a result not in the records is still refused")


def _visit(i, t, title, who, where):
    return {"id": i, "t": t, "k": "visit", "title": title, "sub": ""}, {"type": "visit", "who": who, "where": where}


AFTER = [_visit(1, "2026-12-10T09:30:00", "Office visit (fictional)", "Dr. Fictional Moss", "Harbour Dental"),
         _visit(2, "2026-12-11T14:00:00", "Checkup (fictional)", " dr. fictional moss ", "Elsewhere"),
         _visit(3, "2026-12-09T08:00:00", "Walk-in (fictional)", "Dr. Other", "Other place"),
         _visit(4, "2026-12-13", "Three days off (fictional)", "Dr. Fictional Moss", "Harbour Dental"),
         _visit(7, "2026-12-09T16:00:00", "Cleaning (fictional)", "", "harbour dental")]
AFTER_DATA = {"events": [e for e, _ in AFTER], "details": {str(e["id"]): d for e, d in AFTER}}


class AfterTheVisit(RouteCase):   # visit-prep 7 (#1668): after the visit: the visit it was, done, carried, followed up
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.pid = prof.create_profile(DB, "Di Example (fictional)", owner_id=UID["robin"])
        DB.execute("INSERT INTO memberships(user_id, profile_id, role) VALUES(?, ?, 'editor'), (?, ?, 'viewer')",
                   (UID["kim"], cls.pid, UID["lee"], cls.pid))
        with dbm.transaction(DB):
            records.store(DB, cls.pid, {"built": "2026-12-01T00:00:00", "source": "fictional", "labs": [],
                                        "upcoming": [U0, U1, U2], **json.loads(json.dumps(AFTER_DATA))}, "dataset")
        cls.ev = {e["title"]: e["id"] for e in records.assemble(DB, cls.pid)["events"]}

    def setUp(self):
        super().setUp()
        DB.execute("DELETE FROM activity WHERE profile_id=? AND action IN ('prep', 'followup')", (self.pid,))
        DB.execute("DELETE FROM followups WHERE profile_id=?", (self.pid,))

    def at(self, who, method, path, **kw):
        return self.c[who].request(method, f"/api/profiles/{self.pid}/prep{path}", headers=H, **kw)

    def log(self):
        return [e["detail"] for e in activity._rows(DB, "profile_id=? AND action='prep'", (self.pid,), None, 500)][::-1]

    def test_match_visit_offers_the_day_then_a_day_either_side_with_the_same_provider_or_place(self):
        data = {**AFTER_DATA, "events": AFTER_DATA["events"] + [
            {"id": 5, "t": "2026-12-10T11:00:00", "k": "visit", "title": "Hidden (fictional)", "hidden": True},
            {"id": 6, "t": "2026-12-10", "k": "lab", "title": "Labs"}]}
        self.assertEqual(visitprep.match_visit(data, snap(U0), T), [
            {"id": 1, "t": "2026-12-10", "title": "Office visit (fictional)", "who": "Dr. Fictional Moss", "where": "Harbour Dental"},
            {"id": 7, "t": "2026-12-09", "title": "Cleaning (fictional)", "who": "", "where": "harbour dental"},
            {"id": 2, "t": "2026-12-11", "title": "Checkup (fictional)", "who": "dr. fictional moss", "where": "Elsewhere"}])
        self.assertEqual([o["id"] for o in visitprep.match_visit(data, snap(U0, who="", where=""), T)], [1],
                         "an empty provider or place never matches: the day alone")

    def test_nothing_is_offered_before_the_day_has_passed(self):
        self.assertEqual(visitprep.match_visit(AFTER_DATA, snap(U3), T), [], "today's")
        self.assertEqual(visitprep.match_visit(AFTER_DATA, snap(U0, t="2026-11-99"), T), [], "a day no calendar has")
        self.assertEqual(visitprep.match_visit(AFTER_DATA, {}, T), [])

    def test_offers_are_the_records_and_only_for_a_past_prep(self):
        ev = self.ev
        self.assertEqual([o["id"] for o in visitprep.offers(DB, self.pid, prep(snap(U0), pid=self.pid), T)],
                         [ev["Office visit (fictional)"], ev["Cleaning (fictional)"], ev["Checkup (fictional)"]])
        self.assertEqual(visitprep.offers(DB, self.pid, prep(snap(U1), pid=self.pid), T), [], "still to come")
        with self.assertRaises(visitprep.NotHere):
            visitprep.offers(DB, self.pid, 10 ** 9, T)

    def test_the_offers_are_a_members_read(self):
        p, ev = prep(snap(U0), pid=self.pid), self.ev
        want = [ev["Office visit (fictional)"], ev["Cleaning (fictional)"], ev["Checkup (fictional)"]]
        for who, code in (("robin", 200), ("kim", 200), ("lee", 200), ("zed", 404), (None, 401)):
            r = self.at(who, "GET", f"/{p}/match")
            self.assertEqual(r.status_code, code, who)
            if code == 200:
                self.assertEqual([o["id"] for o in r.json()["offers"]], want, who)
                self.assertEqual(r.headers["cache-control"], "no-store")
        r = self.at("robin", "GET", "/general/match")
        self.assertEqual((r.status_code, r.json()["detail"]), (404, visitprep.NO_PREP))
        self.assertEqual(self.at("robin", "GET", "/abc/match").status_code, 404)
        self.assertEqual(self.at("robin", "GET", f"/{prep(snap(U1), pid=self.pid)}/match").json(), {"offers": []}, "still to come")

    def test_a_light_read_never_reads_the_records(self):   # (review I2) Up next's and a visit drawer's first read: counts only
        p = prep(snap(U0), pid=self.pid)
        item(p, "", pid=self.pid, kind="result", ref={"name": "Ferritin", "unit": "ng/mL", "d": "2026-11-30"})
        item(p, "A question (fictional)", pid=self.pid, position=1)
        records.forget()   # (not kept: a full read would put them together)

        def never(*_a, **_k):
            raise AssertionError("the records read")
        with mock.patch.object(records, "assemble", never), mock.patch.object(records, "_assemble", never), \
                mock.patch.object(records, "served", never):
            r = self.at("lee", "GET", "?results=0")
            self.assertEqual(r.status_code, 200, r.text)
            got = r.json()
            self.assertIs(got["light"], True)
            self.assertEqual([(i["kind"], "target" in i, "gone" in i) for i in got["preps"][0]["items"]],
                             [("result", False, False), ("question", False, False)])
        self.assertNotIn("light", self.at("lee", "GET", "").json(), "a whole read says nothing of it")

    def test_reading_the_offers_never_puts_the_records_together(self):   # (Ruling 3: on demand, from the kept records)
        p = prep(snap(U0), pid=self.pid)
        records.served(DB, self.pid)   # (the records kept, as the page's GET …/data leaves them)

        def never(*_a, **_k):
            raise AssertionError("the records put together")
        with mock.patch.object(records, "assemble", never), mock.patch.object(records, "_assemble", never):
            r = self.at("robin", "GET", f"/{p}/match")
            self.assertEqual((r.status_code, len(r.json()["offers"])), (200, 3), r.text)
            r = self.at("kim", "PUT", f"/{p}", json={"visit": {"id": r.json()["offers"][0]["id"]}})
            self.assertEqual(r.status_code, 200, r.text)

    def test_a_visit_is_matched_only_as_offered_and_by_an_editor(self):
        p, first = prep(snap(U0), pid=self.pid), self.ev["Office visit (fictional)"]
        put = lambda who, body, at=p: self.at(who, "PUT", f"/{at}", json=body)   # noqa: E731
        self.assertEqual(put("lee", {"visit": {"id": first}}).status_code, 403)
        r = put("kim", {"visit": {"id": first}})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual({x["id"]: x["visit"] for x in r.json()["preps"]}[p], {"id": first, "t": "2026-12-10", "title": "Office visit (fictional)"})
        for body in ({"visit": {"id": self.ev["Three days off (fictional)"]}}, {"visit": {"id": "x"}}, {"visit": {}}):
            r = put("kim", body)
            self.assertEqual((r.status_code, r.json()["detail"]), (404, visitprep.NO_VISIT), body)
        r = put("kim", {"visit": {"id": first}}, prep(snap(U1), pid=self.pid))
        self.assertEqual((r.status_code, r.json()["detail"]), (404, visitprep.NO_VISIT), "an upcoming one: nothing offered")
        self.assertEqual(put("kim", {"visit": {"id": first}}).status_code, 200, "the same again: nothing changed")
        r = put("kim", {"visit": None})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertIsNone({x["id"]: x["visit"] for x in r.json()["preps"]}[p])
        self.assertEqual(self.log(), [{"change": "visit", "kind": "prep"}] * 2)

    def test_done_and_not_done(self):
        p = prep(snap(U0), pid=self.pid)
        put = lambda who, body, at=p: self.at(who, "PUT", f"/{at}", json=body)   # noqa: E731
        mine = lambda r: {x["id"]: x for x in r.json()["preps"]}[p]   # noqa: E731
        self.assertEqual(put("lee", {"done": True}).status_code, 403)
        r = put("kim", {"done": True})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertIs(mine(r)["done"], True)
        self.assertIsInstance(mine(r)["done_at"], int)
        self.assertEqual(put("kim", {"done": True}).status_code, 200)
        r = put("kim", {"done": False})
        self.assertEqual((mine(r)["done"], mine(r)["done_at"]), (False, None))
        r = put("kim", {})
        self.assertEqual((r.status_code, mine(r)["done"]), (200, False), "nothing asked: nothing changed")
        self.assertEqual(self.log(), [{"change": "done", "kind": "prep"}, {"change": "undone", "kind": "prep"}])
        u = prep(snap(U1), pid=self.pid)
        r = put("kim", {"appt_ident": visitprep.ident(U2)}, u)
        self.assertEqual((r.status_code, {x["id"]: x for x in r.json()["preps"]}[u]["appt"]["title"]),
                         (200, "Bloodwork (fictional)"), "still moves an upcoming prep")

    def carry(self, who, src, ids, to):
        return self.at(who, "POST", f"/{src}/carry", json={"items": ids, "to": str(to)})

    def after_items(self):
        """(p0, p1, {name: id}): a past appointment's prep with robin's shared not-asked and asked questions, lee's own
        not-asked one and kim's own open one, and an upcoming appointment's prep, empty."""
        p0, p1 = prep(snap(U0), pid=self.pid), prep(snap(U1), pid=self.pid)
        return p0, p1, {"s1": item(p0, "Ask about the knee (fictional)", pid=self.pid, state="not_asked"),
                        "s2": item(p0, "Ask about the rash (fictional)", pid=self.pid, position=1, state="asked"),
                        "l1": item(p0, "Lee's own (fictional)", by="lee", private=True, pid=self.pid, position=2, state="not_asked"),
                        "k1": item(p0, "Kim's own (fictional)", by="kim", private=True, pid=self.pid, position=3)}

    def items_of(self, who, prep_id):
        v = self.at(who, "GET", "").json()
        return v["general"]["items"] if prep_id is None else {p["id"]: p for p in v["preps"]}[prep_id]["items"]

    def test_carry_copies_what_wasnt_asked(self):
        p0, p1, i = self.after_items()
        r = self.carry("kim", p0, [i["s1"]], p1)
        self.assertEqual((r.status_code, r.json().get("carried")), (200, 1), r.text)
        got = {p["id"]: p for p in r.json()["preps"]}
        self.assertEqual([(x["text"], x["state"], x["answer"], x["carried_from"], x["private"], x["by"]) for x in got[p1]["items"]],
                         [("Ask about the knee (fictional)", "open", "", i["s1"], False, "kim")])
        self.assertEqual({x["id"]: x["state"] for x in got[p0]["items"]}[i["s1"]], "not_asked", "the original as it was")
        r = self.carry("kim", p0, [i["s1"]], p1)
        self.assertEqual((r.status_code, r.json()["carried"]), (200, 0), "carried there already")
        self.assertEqual(len(self.items_of("kim", p1)), 1)
        r = self.carry("kim", p0, [i["s1"]], "general")
        self.assertEqual((r.status_code, r.json()["carried"]), (200, 1), r.text)
        self.assertEqual([(x["text"], x["carried_from"]) for x in r.json()["general"]["items"]], [("Ask about the knee (fictional)", i["s1"])])
        self.assertEqual(self.log(), [{"change": "carry", "kind": "question", "private": False}] * 2)

    def test_who_carries_which_item(self):
        p0, p1, i = self.after_items()
        self.assertEqual(self.carry("lee", p0, [i["s1"]], p1).status_code, 403, "a shared item: an owner's or editor's")
        r = self.carry("lee", p0, [i["l1"]], p1)
        self.assertEqual((r.status_code, r.json()["carried"]), (200, 1), r.text)
        self.assertEqual([(x["private"], x["by"], x["carried_from"]) for x in self.items_of("lee", p1)], [(True, "lee", i["l1"])])
        self.assertEqual([self.items_of(n, p1) for n in ("robin", "kim")], [[], []], "lee's own: nobody else's to see")
        r = self.carry("robin", p0, [i["l1"]], p1)
        self.assertEqual((r.status_code, r.json()["detail"]), (404, visitprep.NO_ITEM), "another's own isn't there, an owner neither")
        r = self.carry("kim", p0, [i["s1"]], p0)
        self.assertEqual((r.status_code, r.json()["detail"]), (400, visitprep.CARRY_SAME))
        for to in ("abc", prep(snap(U1), pid=PID), "0"):
            r = self.carry("kim", p0, [i["s1"]], to)
            self.assertEqual((r.status_code, r.json()["detail"]), (404, visitprep.NO_PREP), to)
        self.assertEqual(self.carry("zed", p0, [i["s1"]], p1).status_code, 404)
        self.assertEqual(self.carry(None, p0, [i["s1"]], p1).status_code, 401)
        self.assertEqual(self.carry("kim", p0, [], p1).status_code, 422)

    def test_a_carry_is_all_or_nothing(self):
        p0, p1, i = self.after_items()
        r = self.carry("kim", p0, [i["s1"], i["s2"]], p1)
        self.assertEqual((r.status_code, r.json()["detail"]), (400, visitprep.CARRY_STATE))
        self.assertEqual(self.items_of("kim", p1), [])
        for n in range(visitprep.ITEMS_MAX):
            item(p1, f"Filler {n} (fictional)", pid=self.pid, position=n)
        r = self.carry("kim", p0, [i["s1"]], p1)
        self.assertEqual((r.status_code, r.json()["detail"]), (400, visitprep.ITEMS_SAID))
        self.assertFalse(any(x["carried_from"] for x in self.items_of("kim", p1)), "nothing added")
        self.assertEqual(self.log(), [])

    def fu(self, who, src, iid, **body):
        return self.at(who, "POST", f"/{src}/items/{iid}/followup", json={"text": "Repeat ferritin (fictional)", "due": "2027-02-01", **body})

    def item_of(self, who, prep_id, iid):
        return next(x for x in self.items_of(who, prep_id) if x["id"] == iid)

    def test_a_follow_up_made_from_an_item_links_both_ways(self):   # §7 "Follow-up made from an item links both ways"
        p0, _, i = self.after_items()
        visit = self.ev["Office visit (fictional)"]
        self.assertEqual(self.at("kim", "PUT", f"/{p0}", json={"visit": {"id": visit}}).status_code, 200)
        r = self.fu("kim", p0, i["s2"])
        self.assertEqual(r.status_code, 201, r.text)
        self.assertIsInstance(r.json()["records"], dict)
        self.assertTrue(r.headers["X-Records-Rev"])
        fid = r.json()["followup"]
        self.assertEqual((r.json()["id"], self.item_of("kim", p0, i["s2"])["followup"]), (i["s2"], fid))
        f = followups.get(DB, self.pid, fid)
        self.assertEqual((f["text"], f["due"], f["about"], f["done"]),
                         ("Repeat ferritin (fictional)", "2027-02-01", {"id": visit, "title": "Office visit (fictional)", "t": "2026-12-10"}, False))
        r = self.fu("kim", p0, i["s2"])
        self.assertEqual((r.status_code, r.json()["detail"]), (409, visitprep.HAS_FOLLOWUP))
        self.assertEqual(self.c["kim"].delete(f"/api/profiles/{self.pid}/followups/{fid}", headers=H).status_code, 200)
        self.assertEqual(self.fu("kim", p0, i["s2"]).status_code, 201, "its follow-up gone: another may be made")
        p2 = prep(snap(U0), pid=self.pid)
        q = item(p2, "Unmatched (fictional)", pid=self.pid, state="asked")
        r = self.fu("kim", p2, q)
        self.assertEqual(followups.get(DB, self.pid, r.json()["followup"])["about"], {"title": "Dentist (fictional)", "t": "2026-12-10"})
        g = item(None, "General (fictional)", pid=self.pid, state="asked")
        r = self.fu("kim", "general", g)
        self.assertEqual(r.status_code, 201, r.text)
        self.assertNotIn("about", followups.get(DB, self.pid, r.json()["followup"]))
        r = self.fu("kim", p0, item(p0, "Asked, no follow-up yet (fictional)", pid=self.pid, position=6, state="asked"), text="")
        self.assertEqual((r.status_code, r.json()["detail"]), (400, "Say what the follow-up is."))
        self.assertIn({"change": "followup", "kind": "question", "private": False}, self.log())
        fus = [e["detail"] for e in activity._rows(DB, "profile_id=? AND action='followup'", (self.pid,), None, 500)]
        self.assertIn({"change": "add"}, fus)

    def test_who_makes_a_follow_up_from_which_item(self):
        p0, _, i = self.after_items()
        self.assertEqual(self.fu("lee", p0, i["l1"]).status_code, 403, "a follow-up is an editor's")
        r = self.fu("kim", p0, i["l1"])
        self.assertEqual((r.status_code, r.json()["detail"]), (404, visitprep.NO_ITEM), "another's own isn't there")
        r = self.fu("kim", p0, i["k1"])
        self.assertEqual((r.status_code, r.json()["detail"]), (400, visitprep.FU_ASKED), "an open question (review M4)")
        note = item(p0, "A note (fictional)", pid=self.pid, position=4, kind="note", state="asked")
        r = self.fu("kim", p0, note)
        self.assertEqual((r.status_code, r.json()["detail"]), (400, visitprep.FU_ASKED), "a note, whatever its state")
        r = self.fu("kim", p0, i["s1"])
        self.assertEqual((r.status_code, r.json()["detail"]), (400, visitprep.FU_ASKED), "not asked")
        self.assertEqual(self.at("kim", "PUT", f"/{p0}/items/{i['k1']}", json={"state": "asked"}).status_code, 200)
        self.assertEqual(self.fu("kim", p0, i["k1"]).status_code, 201, "kim's own, asked")
        self.assertEqual(self.log()[-1], {"change": "followup", "kind": "question", "private": True})
        self.assertEqual(followups.listing(DB, self.pid).__len__(), 1, "nothing made by the refusals")
        self.assertEqual(self.fu("zed", p0, i["s2"]).status_code, 404)
        self.assertEqual(self.fu(None, p0, i["s2"]).status_code, 401)

    def test_an_undo_keeps_its_follow_up_and_where_it_was_carried_from(self):   # (Ruling 7)
        p0, p1, i = self.after_items()
        fid = self.fu("kim", p0, i["s2"]).json()["followup"]
        r = self.at("kim", "DELETE", f"/{p0}/items/{i['s2']}")
        removed = r.json()["removed"]
        self.assertEqual(removed["followup"], fid)
        r = self.at("kim", "POST", f"/{p0}/items", json=removed)
        self.assertEqual(r.status_code, 201, r.text)
        self.assertEqual(self.item_of("kim", p0, r.json()["id"])["followup"], fid)
        self.carry("kim", p0, [i["s1"]], p1)
        copy = self.items_of("kim", p1)[0]["id"]
        removed = self.at("kim", "DELETE", f"/{p1}/items/{copy}").json()["removed"]
        self.assertEqual(removed["carried_from"], i["s1"])
        r = self.at("kim", "POST", f"/{p1}/items", json=removed)
        self.assertEqual(self.item_of("kim", p1, r.json()["id"])["carried_from"], i["s1"])
        theirs = followups.add(DB, PID2, WHO["zed"], {"text": "Another profile's (fictional)", "done": False})
        r = self.at("kim", "POST", f"/{p1}/items", json={"kind": "question", "text": "x", "private": False, "followup": theirs})
        self.assertEqual(r.status_code, 201, r.text)
        self.assertIsNone(self.item_of("kim", p1, r.json()["id"])["followup"], "another profile's follow-up: dropped")
        self.assertEqual(self.at("kim", "POST", f"/{p1}/items", json={"kind": "question", "text": "x", "followup": 0}).status_code, 422)

    def test_an_undos_carried_from_is_an_item_the_poster_sees(self):   # (review M3, N1: never one gone, nor one hidden)
        p0, p1, i = self.after_items()
        theirs = item(None, "Another profile's (fictional)", by="zed", pid=PID2)
        gone = item(p0, "Removed since (fictional)", pid=self.pid, position=5)
        DB.execute("DELETE FROM visit_prep_items WHERE id=?", (gone,))
        got = {}
        for name, cf in (("own", i["k1"]), ("shared", i["s1"]), ("lee's private", i["l1"]), ("another profile's", theirs), ("gone", gone)):
            r = self.at("kim", "POST", f"/{p1}/items", json={"kind": "question", "text": name, "private": False, "carried_from": cf})
            self.assertEqual(r.status_code, 201, r.text)
            got[name] = self.item_of("kim", p1, r.json()["id"])["carried_from"]
        self.assertEqual(got, {"own": i["k1"], "shared": i["s1"], "lee's private": None, "another profile's": None, "gone": None})
        self.assertEqual(self.carry("lee", p0, [i["l1"]], p1).json()["carried"], 1, "lee's carry is never taken as done already")
        self.assertEqual(self.carry("kim", p0, [i["s1"]], p1).json()["carried"], 0, "kim's own Undo with s1 kept: carried there already")

    def test_an_undos_reply_is_the_same_for_an_id_gone_and_one_hidden(self):   # (review N1: no existence oracle)
        p0, p1, i = self.after_items()
        gone = item(p0, "Removed since (fictional)", pid=self.pid, position=5)
        DB.execute("DELETE FROM visit_prep_items WHERE id=?", (gone,))

        def posted(cf):
            r = self.at("kim", "POST", f"/{p1}/items", json={"kind": "question", "text": "Same words (fictional)", "private": False, "carried_from": cf})
            new = next(x for x in {p["id"]: p for p in r.json()["preps"]}[p1]["items"] if x["id"] == r.json()["id"])
            out = (r.status_code, sorted(r.json()), {k: v for k, v in new.items() if k not in ("id", "position", "at", "changed", "rev")})
            self.at("kim", "DELETE", f"/{p1}/items/{r.json()['id']}")
            return out
        self.assertEqual(posted(gone), posted(i["l1"]), "a removed id and lee's Only me item read alike")
        self.assertIsNone(posted(gone)[2]["carried_from"])

    def test_anothers_private_item_is_in_no_after_reply_nor_log(self):   # §6: an owner's role neither
        p0, p1, i = self.after_items()
        r = self.at("lee", "POST", f"/{p0}/items", json={"kind": "question", "text": "Zq7Canary (fictional)", "state": "not_asked"})
        self.assertEqual(r.status_code, 201, r.text)
        canary = r.json()["id"]
        self.assertEqual(self.carry("lee", p0, [canary], p1).json()["carried"], 1)
        replies = []
        for who in ("robin", "kim"):
            replies.append(self.at(who, "GET", "").json())
            replies.append(self.at(who, "GET", f"/{p0}/match").json())
            replies.append(self.at(who, "PUT", f"/{p0}", json={"done": who == "robin"}).json())
            replies.append(self.at(who, "PUT", f"/{p0}", json={"visit": {"id": self.ev["Office visit (fictional)"]}}).json())
        replies.append(self.carry("kim", p0, [i["s1"]], p1).json())
        r = self.fu("kim", p0, i["s2"])
        self.assertEqual(r.status_code, 201, r.text)
        replies.append({k: v for k, v in r.json().items() if k != "records"})
        for x in (canary, i["l1"]):
            self.assertEqual(self.carry("robin", p0, [x], p1).status_code, 404)
            self.assertEqual(self.fu("robin", p0, x).status_code, 404)
        self.assertNotIn("Zq7Canary", json.dumps(replies))
        self.assertIn("Zq7Canary", json.dumps(self.at("lee", "GET", "").json()), "its writer sees it")
        logged = json.dumps(activity._rows(DB, "profile_id=? AND action IN ('prep', 'followup')", (self.pid,), None, 500))
        for words in ("Zq7Canary", "Ask about", "Repeat ferritin", "Office visit", "Dentist", "upcoming|"):
            self.assertNotIn(words, logged)


class MissingPreps(RouteCase):   # visit-prep 7b (#1668): a prep whose appointment left the records (cancelled, moved, its import undone)
    def texts(self, who, p):
        return [i["text"] for i in next(x for x in self.call(who, "GET", "").json()["preps"] if x["id"] == p)["items"]]

    def test_a_missing_prep_moves_with_what_it_holds(self):
        m = prep(GONE)
        item(m, "Shared, in a missing prep (fictional)")
        item(m, "Lee's own (fictional)", by="lee", private=True, position=1)
        got = next(x for x in self.call("robin", "GET", "").json()["preps"] if x["id"] == m)
        self.assertEqual((got["status"], [i["text"] for i in got["items"]]), ("missing", ["Shared, in a missing prep (fictional)"]))
        self.assertEqual(self.call("lee", "PUT", f"/{m}", json={"appt_ident": visitprep.ident(U1)}).status_code, 403, "a viewer's: no")
        self.assertEqual(self.call("robin", "POST", "", json={"appt_ident": visitprep.ident(U2)}).status_code, 201)
        r = self.call("kim", "PUT", f"/{m}", json={"appt_ident": visitprep.ident(U2)})
        self.assertEqual((r.status_code, r.json()["detail"]), (409, visitprep.SAME_APPT), "an appointment with a prep of its own")
        r = self.call("kim", "PUT", f"/{m}", json={"appt_ident": visitprep.ident(U1)})
        self.assertEqual(r.status_code, 200, r.text)
        got = next(x for x in r.json()["preps"] if x["id"] == m)
        self.assertEqual((got["status"], got["appt"]["title"], [i["text"] for i in got["items"]]),
                         ("upcoming", "Follow-up visit (fictional)", ["Shared, in a missing prep (fictional)"]))
        self.assertEqual(self.texts("lee", m), ["Shared, in a missing prep (fictional)", "Lee's own (fictional)"], "another's Only me item moved too")
        self.assertEqual(self.log(), [{"change": "add", "kind": "prep"}, {"change": "change", "kind": "prep"}])

    def test_a_missing_prep_is_removed_as_any_is(self):
        m = prep(GONE)
        item(m, "Robin's, for everyone (fictional)")
        item(m, "Lee's own (fictional)", by="lee", private=True, position=1)
        r = self.call("kim", "DELETE", f"/{m}")
        self.assertEqual((r.status_code, r.json()["detail"]), (403, visitprep.OWNER_ONLY), "another's shared item in it: an owner's")
        r = self.call("robin", "DELETE", f"/{m}")
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["preps"], [])
        self.assertEqual([i["text"] for i in self.call("lee", "GET", "").json()["general"]["items"]], ["Lee's own (fictional)"],
                         "another's Only me item kept, in their general prep")
        self.assertEqual(self.log()[-1], {"change": "remove", "kind": "prep"})

    def test_missing_until_its_day_then_past(self):   # (Owner question 2: then slice 7's after rules)
        prep(GONE)
        self.assertEqual([[p["status"] for p in visitprep.preps(DB, PID, UID["robin"], d)["preps"]]
                          for d in (T, date(2027, 1, 5), date(2027, 1, 6))], [["missing"], ["missing"], ["past"]])

    def test_moving_or_removing_a_missing_prep_never_puts_the_records_together(self):
        m = prep(GONE)
        item(m, "", kind="result", ref={"name": "Ferritin", "unit": "ng/mL", "d": "2026-11-30"})
        m2 = prep({**GONE, "ident": "upcoming|gone-2", "t": "2027-01-06"})
        item(m2, "A shared question (fictional)")
        records.served(DB, PID)   # (the records kept, as the page's GET …/data leaves them)

        def never(*_a, **_k):
            raise AssertionError("the records put together")
        with mock.patch.object(records, "assemble", never), mock.patch.object(records, "_assemble", never):
            r = self.call("robin", "GET", "")
            self.assertEqual(r.status_code, 200, r.text)
            got = next(x for x in r.json()["preps"] if x["id"] == m)
            self.assertEqual(got["items"][0]["target"]["flag"], "Low", "a result's reference read from the kept records")
            r = self.call("kim", "PUT", f"/{m}", json={"appt_ident": visitprep.ident(U1)})
            self.assertEqual(r.status_code, 200, r.text)
            self.assertEqual(self.call("robin", "DELETE", f"/{m2}").status_code, 200)


@NEEDS_NODE
class PageReads(RouteCase):   # visit-prep 4 (#1668): www/js/prep.js's pure half, in node
    def test_the_pages_ident_is_the_servers(self):   # the calendar's UIDs' rule: a key, else Python's f-string, None and all
        ups = self.c["robin"].get(f"/api/profiles/{PID}/data", headers=H).json()["upcoming"]
        odd = [{"t": "2027-03-01", "title": "No place (fictional)"}, {"t": "2027-03-02", "title": "Empty key (fictional)", "where": "X", "key": ""}]
        got = page_js(f"{json.dumps(ups + odd)}.map(prepIdent)", ["prep.js"])
        server = [visitprep.ident(u) for u in (records.assemble(DB, PID) or {})["upcoming"]] + [visitprep.ident(u) for u in odd]
        self.assertEqual(got, server)
        self.assertIn("upcoming|fhir:Appointment/fict-9", got)
        self.assertEqual(got[-2:], ["upcoming|2027-03-01|No place (fictional)|None", "upcoming|2027-03-02|Empty key (fictional)|X"])

    def test_up_next_counts_the_questions_left_to_ask_as_each_person_sees_them(self):
        a = self.call("robin", "POST", "", json={"appt_ident": visitprep.ident(U1)}).json()["id"]
        self.add("robin", a, "Shared question (fictional)", private=False)
        self.add("robin", a, "Robin's own question (fictional)", private=True)
        self.add("robin", a, "A note (fictional)", kind="note", private=False)
        self.add("lee", a, "Lee's own question (fictional)")
        asked = self.add("kim", a, "Asked already (fictional)", private=False).json()["id"]
        self.assertEqual(self.call("kim", "PUT", f"/{a}/items/{asked}", json={"state": "asked"}).status_code, 200)
        one, other = json.dumps(visitprep.ident(U1)), json.dumps(visitprep.ident(U2))
        got = {who: page_js(f"(v => [prepToAsk(prepOf(v, {one})), prepCounts(prepOf(v, {one}).items), prepToAsk(prepOf(v, {other}))])"
                            f"({json.dumps(self.call(who, 'GET', '').json())})", ["prep.js"]) for who in ("robin", "lee")}
        self.assertEqual(got, {"robin": [2, "3 questions · 1 note", 0], "lee": [2, "3 questions · 1 note", 0]})
        self.assertEqual(page_js('[prepCounts([{kind: "question"}]), prepCounts([{kind: "journal"}, {kind: "result"}, {kind: "note"}]), prepCounts([])]', ["prep.js"]),
                         ["1 question", "1 note · 2 to mention", ""])

    def test_a_reference_reads_as_the_records_have_it(self):   # the targets as _resolve gives them (Refs' tests above)
        items = [{"kind": "journal", "target": {"kind": "symptom", "t": "2026-11-28", "title": "Rash, left forearm (fictional)", "severity": 4}},
                 {"kind": "journal", "target": None, "gone": "No longer in the journal"},
                 {"kind": "result", "target": {"name": "Ferritin", "unit": "ng/mL", "d": "2026-11-30", "value": "14", "range": "15–150", "flag": "Low"}},
                 {"kind": "result", "target": {"name": "Ferritin", "unit": "", "d": "2026-11-30", "value": "14", "range": "", "flag": None}},
                 {"kind": "followup", "target": {"text": "Repeat ferritin (fictional)", "due": "2027-02-01", "done": True}},
                 {"kind": "followup", "target": None, "gone": "No longer in the records"}]
        got = page_js(f"{json.dumps(items)}.map(prepRefLine)", ["prep.js"], pre="var dayTs = d => d, fmtD = d => d;")
        self.assertEqual(got, ["Journal · 2026-11-28 · Rash, left forearm (fictional) (severity 4)", "Journal · No longer in the journal",
                               "Result · 2026-11-30 · Ferritin 14 ng/mL · Low · range 15–150", "Result · 2026-11-30 · Ferritin 14",
                               "Follow-up · Repeat ferritin (fictional) · by 2027-02-01 · done", "Follow-up · No longer in the records"])

    def test_ref_line_reads_as_the_page_does(self):   # visit-prep 5: the PDF's line (visitprep.ref_line) is the page's prepRefLine
        items = [{"kind": "journal", "target": {"kind": "symptom", "t": "2026-11-28", "title": "Rash, left forearm (fictional)", "severity": 4}},
                 {"kind": "journal", "target": {"kind": "note", "t": "2026-11-28", "title": "", "severity": None}},
                 {"kind": "journal", "target": None, "gone": "No longer in the journal"},
                 {"kind": "result", "target": {"name": "Ferritin", "unit": "ng/mL", "d": "2026-11-30", "value": "14", "range": "15–150", "flag": "Low"}},
                 {"kind": "result", "target": {"name": "Ferritin", "unit": "", "d": "2026-11-30", "value": "14", "range": "", "flag": None}},
                 {"kind": "followup", "target": {"text": "Repeat ferritin (fictional)", "due": "2027-02-01", "done": True}},
                 {"kind": "result", "target": {"name": "Sodium", "unit": "mmol/L", "d": "2099-05-01", "value": "160", "range": "", "flag": "High", "ahead": True}},
                 {"kind": "followup", "target": {"text": "No day (fictional)", "due": None, "done": False}},
                 {"kind": "followup", "target": None, "gone": "No longer in the records"},
                 {"kind": "result", "target": None}]
        got = page_js(f"{json.dumps(items)}.map(prepRefLine)", ["prep.js"],
                      pre="var dayTs = d => Date.parse(d), fmtD = t => new Date(t).toISOString().slice(0, 10);")
        self.assertEqual(got, [visitprep.ref_line(i, day=lambda d: d) for i in items])
        self.assertEqual(got[-1], "Result · No longer in the records")
        self.assertIn("Result · 2099-05-01, dated ahead of today · Sodium 160 mmol/L · High", got)

    def test_which_prep_a_host_draws(self):   # visit-prep 5: the appointment's (by its identity), or the general one with none chosen
        view = {"general": {"items": [{"id": 1}]}, "preps": [{"id": 7, "appt": {"ident": "upcoming|k"}, "items": [{"id": 2}]}]}
        got = page_js(f"(v => [prepWhich(v, null), prepWhich(v, {{ident: 'upcoming|k'}}), prepWhich(v, {{key: 'k', t: 'x'}}),"
                      f" prepWhich(v, {{ident: 'upcoming|other'}}), prepWhich({{}}, null)])({json.dumps(view)})", ["prep.js"])
        self.assertEqual(got, [{"id": "general", "items": [{"id": 1}]}, view["preps"][0], view["preps"][0], None, {"id": "general", "items": []}])

    def test_the_only_yours_line(self):
        got = page_js('[prepOnlyYours([{private: true}, {private: false}]), prepOnlyYours([{private: true}, {private: true}]), prepOnlyYours([{private: false}])]',
                      ["prep.js"])
        self.assertEqual(got, ["1 of these is only yours; it prints on your summary, not anyone else's.",
                               "2 of these are only yours; they print on your summary, not anyone else's.", None])

    def test_each_items_menu_is_named_by_its_kind_and_place(self):
        xs = [{"kind": "question"}, {"kind": "note"}, {"kind": "question"}, {"kind": "result"}, {"kind": "journal"}]
        self.assertEqual(page_js(f"(xs => xs.map(i => prepMoreLabel(xs, i)))({json.dumps(xs)})", ["prep.js"]),
                         ["Question 1: more", "Note 1: more", "Question 2: more", "Lab result 1: more", "Journal entry 1: more"])

    def test_the_pull_lists_words(self):   # visit-prep 6: Add from since the last visit
        got = page_js('[prepSinceLine({date: "2026-10-02", visit: true}), prepSinceLine({date: "2026-09-18", visit: false, days: 90}),'
                      ' ["journal", "results", "followups"].map(k => [prepPullHead(k, {date: "2026-10-02"}), prepPullNone(k, {date: "2026-10-02"})]),'
                      ' prepPullMore(50, 3), prepPullMore(50, 1), prepPullSaid(1), prepPullSaid(2)]',
                      ["prep.js"], pre="var dayTs = d => d, fmtD = d => d;")
        self.assertEqual(got, ["Since the last visit in the records, on 2026-10-02.",
                               "No earlier visit in the records: the last 90 days, since 2026-09-18.",
                               [["Journal since 2026-10-02", "Nothing in the journal since 2026-10-02."],
                                ["Results since 2026-10-02", "No results since 2026-10-02."], ["Open follow-ups", "No open follow-ups."]],
                               "The 50 newest are listed; 3 earlier ones aren't.", "The 50 newest are listed; 1 earlier one isn't.",
                               "1 added.", "2 added."])

    def test_a_row_dated_ahead_says_so(self):   # #2033
        c = {"name": "Sodium", "unit": "mmol/L", "d": "2099-05-01", "value": "160", "range": "135–145", "flag": "High", "ahead": True}
        self.assertEqual(page_js(f"prepPullLine('results', {json.dumps(c)})", ["prep.js"], pre="var dayTs = d => d, fmtD = d => d;"),
                         "2099-05-01, dated ahead of today · Sodium 160 mmol/L · High · range 135–145")

    def test_a_rows_line_and_reference(self):   # visit-prep 6: a row of the list, and what POST …/items takes for it
        rows = [["journal", {"id": 5, "kind": "symptom", "t": "2026-11-28", "title": "Rash, left forearm (fictional)", "severity": 4}],
                ["journal", {"id": 6, "kind": "note", "t": "2026-12-01", "title": "", "severity": None}],
                ["journal", {"id": 7, "kind": "mood", "t": "2026-12-02", "title": "", "severity": None}],
                ["results", {"name": "Ferritin", "unit": "ng/mL", "d": "2026-11-30", "value": "14", "range": "15–150", "flag": "Low"}],
                ["results", {"name": "Vitamin D", "unit": "ng/mL", "d": "2026-11-15", "value": "32", "range": "", "flag": None}],
                ["followups", {"id": 3, "text": "Repeat ferritin (fictional)", "due": "2027-02-01"}],
                ["followups", {"id": 4, "text": "Call the clinic (fictional)", "due": None}]]
        got = page_js(f"{json.dumps(rows)}.map(([g, c]) => [prepPullLine(g, c), prepPullRef(g, c)])", ["prep.js"],
                      pre="var dayTs = d => d, fmtD = d => d;")
        self.assertEqual([g[0] for g in got], ["2026-11-28 · Rash, left forearm (fictional) (severity 4)", "2026-12-01 · Note", "2026-12-02 · Mood",
                                               "2026-11-30 · Ferritin 14 ng/mL · Low · range 15–150", "2026-11-15 · Vitamin D 32 ng/mL",
                                               "Repeat ferritin (fictional) · by 2027-02-01", "Call the clinic (fictional)"])
        self.assertEqual([g[1] for g in got], [{"kind": "journal", "ref": {"id": 5}}, {"kind": "journal", "ref": {"id": 6}},
                                               {"kind": "journal", "ref": {"id": 7}},
                                               {"kind": "result", "ref": {"name": "Ferritin", "unit": "ng/mL", "d": "2026-11-30"}},
                                               {"kind": "result", "ref": {"name": "Vitamin D", "unit": "ng/mL", "d": "2026-11-15"}},
                                               {"kind": "followup", "ref": {"id": 3}}, {"kind": "followup", "ref": {"id": 4}}])

    # the page's stubs the reads and changes below reach: api answering only when told (ANSWER[n](view): the nth request,
    # from 0), the words said (SAID)
    LIVE = ("var PROFILE = {id: 1}, upFrom = () => [], zToday = () => '', SAID = [], CALLS = [], ANSWER = [];"
            " document.querySelectorAll = () => [];"
            " var sayIn = (m, t, bad) => SAID.push(t), api = (p, o) => new Promise(r => { CALLS.push([p, o?.method || 'GET']);"
            " ANSWER.push(view => r({ok: true, status: 200, json: async () => view})); });"
            " var tick = async () => { for (let n = 0; n < 20; n++) await null; };")   # (no timers in node's page: a few turns of its queue)

    def test_an_older_read_landing_last_keeps_the_newer_reply(self):   # review of visit-prep 4: Up next's read still on its way as a change is saved
        got = page_js("""(async () => {
            const read = prepRead(), sent = prepSend("PUT", "/1/items/2", {position: 0}, {});
            await tick(); ANSWER[1]({v: "after the change"}); await sent; await tick();
            ANSWER[0]({v: "before it"}); await read;
            return [PREP.view.v, CALLS.length]; })()""", ["prep.js"], pre=self.LIVE)
        self.assertEqual(got, ["after the change", 2])

    def test_a_second_change_waits_for_the_first_and_is_sent(self):   # never dropped: a toast's Undo pressed while a Move is on its way
        got = page_js("""(async () => {
            const one = prepSend("PUT", "/1/items/2", {position: 0}, {}), two = prepSend("POST", "/1/items", () => ({kind: "note", text: "Back (fictional)"}), {});
            await tick(); const asked = CALLS.length;
            ANSWER[0]({v: 1}); await one; await tick(); await tick();
            const then = CALLS.length; ANSWER[1]({v: 2}); await two;
            return [asked, then, CALLS.map(c => c[1]), SAID, PREP.view.v]; })()""", ["prep.js"], pre=self.LIVE)
        self.assertEqual(got, [1, 2, ["PUT", "POST"], ["Saving…", "Still saving…", "Saving…"], 2])

    def test_focus_after_a_remove_is_the_nearest_item_with_a_menu(self):   # the next one's, else the one before's: a viewer's shared items have none
        def near(role, private, k):
            return page_js(f"""(async () => {{
                const items = {json.dumps([{"id": n + 1, "kind": "question", "text": "", "private": p} for n, p in enumerate(private)])};
                PREP = {{pid: 1, view: {{role: {json.dumps(role)}}}}};
                let focus = null; prepChange = async (s, u, m, method, path, body, o) => {{ focus = o.focus; return null; }};
                await prepRemove(null, null, {{id: 9}}, items, items[{k}], null);
                return focus; }})()""", ["prep.js"], pre=self.LIVE)
        self.assertEqual(near("viewer", [True, True, False], 1), '[data-item="1"] [data-act=prep-more]')
        self.assertEqual(near("viewer", [True, True, False, True], 1), '[data-item="4"] [data-act=prep-more]')
        self.assertEqual(near("viewer", [False, True, False], 1), "[data-prep-add=question]")
        self.assertEqual(near("editor", [False, True, False], 1), '[data-item="3"] [data-act=prep-more]')

    AFTER_PRE = "var dayTs = d => d, fmtD = t => typeof t === 'number' ? new Date(t).toISOString().slice(0, 10) : t;"
    ITEMS1 = [{"id": 1, "kind": "question", "state": "open", "private": False}, {"id": 2, "kind": "question", "state": "open", "private": True},
              {"id": 3, "kind": "question", "state": "asked", "private": False}, {"id": 4, "kind": "note", "state": "open", "private": False}]

    def after_view(self):
        q = lambda state="open", private=False: {"kind": "question", "state": state, "private": private}   # noqa: E731
        appt = lambda t, title="Appt (fictional)", who="", where="": {"t": t, "title": title, "who": who, "where": where}   # noqa: E731
        return {"preps": [
            {"id": 1, "status": "past", "done": False, "appt": appt("2026-12-10T09:00:00", "Dentist (fictional)", "Dr. Fictional Moss", "Harbour Dental"), "items": self.ITEMS1},
            {"id": 2, "status": "past", "done": True, "appt": appt("2026-12-12"), "items": [q()]},
            {"id": 3, "status": "past", "done": False, "appt": appt("2026-12-02"), "items": [q()]},
            {"id": 4, "status": "past", "done": False, "appt": appt("2026-12-03", "Fourteen days (fictional)"), "items": [q()]},
            {"id": 5, "status": "upcoming", "done": False, "appt": appt("2026-12-20"), "items": [q()]},
            {"id": 6, "status": "missing", "done": False, "appt": appt("2026-12-12"), "items": [q()]},
            {"id": 7, "status": "past", "done": False, "appt": appt("2026-12-16"), "items": [q("asked")]}]}

    def test_up_next_after_rows(self):   # visit-prep 7 (#1668): past, not done, 1 to 14 days ago, questions this person may tick
        got = page_js(f"""["owner", "viewer"].map(role => prepAfterDue({{...{json.dumps(self.after_view())}, role}}, "2026-12-17")
                            .map(x => [x.p.id, x.n, prepAfterLine(x.p, x.n)]))""", ["prep.js"], pre=self.AFTER_PRE)
        self.assertEqual(got, [[[1, 2, "After 2026-12-10, Dr. Fictional Moss: 2 questions to tick off"],
                                [4, 1, "After 2026-12-03, Fourteen days (fictional): 1 question to tick off"]],
                               [[1, 1, "After 2026-12-10, Dr. Fictional Moss: 1 question to tick off"]]])

    def test_the_after_views_words(self):
        v = self.after_view()
        carry = {"id": 1, "items": [{"id": 11, "kind": "question", "state": "not_asked", "private": False},
                                    {"id": 12, "kind": "question", "state": "not_asked", "private": True},
                                    {"id": 13, "kind": "question", "state": "not_asked", "private": False}]}
        cv = {"general": {"items": []}, "preps": [carry, {"id": 2, "items": [{"id": 14, "carried_from": 13}]}]}
        got = page_js(f"""(() => {{ const v = {json.dumps(v)}, cv = {json.dumps(cv)}, p1 = v.preps[0], p4 = v.preps[3];
            return [prepAfterHead(p1), prepAfterHead(p4), prepTally(p1.items),
                    prepTally([{{kind: "question", state: "not_asked"}}, {{kind: "question", state: "asked"}}]),
                    prepTally([{{kind: "note"}}, {{kind: "note"}}]), prepTally([]), prepVisitLine({{items: []}}),
                    prepCarryable({{...cv, role: "owner"}}, cv.preps[0]).map(i => i.id), prepCarryable({{...cv, role: "viewer"}}, cv.preps[0]).map(i => i.id),
                    prepCarryLine(1, {{t: "2027-01-14T10:30:00", who: "Dr. Fictional Patel"}}), prepCarryLine(1, {{t: "2027-02-01", title: ""}}),
                    prepCarried(2, {{t: "2027-01-14"}}),
                    prepMatchLine({{title: "Office visit (fictional)", t: "2026-12-10", who: "Dr. Fictional Moss", where: ""}}),
                    prepDoneLine({{done_at: 1765000000}}),
                    [prepApptDay({{t: "2026-11-99"}}), prepApptDay({{t: "2026-12-10T09:00"}}), prepApptDay({{}})]]; }})()""",
                      ["prep.js"], pre=self.AFTER_PRE)
        self.assertEqual(got, ["After your visit on 2026-12-10 (Dr. Fictional Moss)", "After your visit on 2026-12-03", "1 asked, 2 to tick off",
                               "1 asked, 1 not asked", "2 notes", "", "Visit prep", [11, 12], [12],
                               "Carry 1 not asked to the next appointment (2027-01-14, Dr. Fictional Patel)",
                               "Carry 1 not asked to the next appointment (2027-02-01)", "Carried 2 to 2027-01-14.",
                               "Office visit (fictional), 2026-12-10 · Dr. Fictional Moss", "Marked done on 2025-12-06.",
                               [None, "2026-12-10", None]])

    def test_the_visit_drawer_finds_its_prep(self):   # matched by its id, or (the records built again: new ids) its title, on its day
        view = {"preps": [{"id": 1, "visit": {"id": 9, "t": "2026-12-10", "title": "x"}},
                          {"id": 2, "visit": {"id": 99, "t": "2026-12-10", "title": "Office visit"}},
                          {"id": 3, "visit": {"id": 9, "t": "2026-12-11", "title": "Office visit"}}, {"id": 4, "visit": None}]}
        got = page_js(f"prepVisitOf({json.dumps(view)}, {{id: 9, title: 'Office visit', day: '2026-12-10'}}).map(p => p.id)", ["prep.js"], pre=self.AFTER_PRE)
        self.assertEqual(got, [1, 2])

    VISIT_PRE = ("var el = (tag, attrs) => ({tag, attrs, kids: [], isConnected: true, replaceChildren(...k) { this.kids = k; }}),"
                 " drawerNow = () => 1, goBtn = text => text, isoDay = t => t, prepAfterOpen = () => {};")

    def test_a_visits_drawer_reads_no_records(self):   # (review I2) from the prep kept, else read light: never the records
        kept = {"preps": [{"id": 1, "visit": {"id": 9, "t": "2026-12-10", "title": "Office visit"}, "items": [{"kind": "question", "state": "asked"}]}]}
        got = page_js(f"""(async () => {{ PREP = {{pid: 1, view: {json.dumps(kept)}}};
            const a = prepVisitPart({{id: 9, title: "Office visit", ts: "2026-12-10"}}), calls = CALLS.length;
            PREP = null; const b = prepVisitPart({{id: 9, title: "Office visit", ts: "2026-12-10"}});
            await tick(); ANSWER[0]({{...{json.dumps(kept)}, light: true}}); await tick();
            const kept = PREP?.view.light; PREP = null; prepLoad(); await tick();
            return [a.kids, calls, b.kids, kept, CALLS.map(c => c[0])]; }})()""", ["prep.js"], pre=self.LIVE + self.VISIT_PRE)
        self.assertEqual(got, [["Visit prep: 1 asked"], 0, ["Visit prep: 1 asked"], True, ["profiles/1/prep?results=0", "profiles/1/prep?results=0"]],
                         "kept: no read; none kept: one light read; Up next's read light too")

    def test_a_light_read_never_takes_a_whole_ones_place(self):   # (review N2) a light read landing last, a drawer open
        got = page_js("""(() => { PREP = {pid: 1, view: {v: "whole", preps: []}}; prepHeld = 5;
            const a = prepKeep(9, {v: "light", light: true, preps: []}, 1).v, b = PREP.view.v;
            const c = prepKeep(10, {v: "whole again", preps: []}, 1).v;
            PREP = {pid: 1, view: {v: "light", light: true}}; const d = prepKeep(11, {v: "newer light", light: true}, 1).v;
            return [a, b, c, d]; })()""", ["prep.js"], pre=self.LIVE)
        self.assertEqual(got, ["whole", "whole", "whole again", "newer light"])

    def test_up_next_missing_rows(self):   # visit-prep 7b (#1668): missing, its day today or later, something this person sees in it
        q = {"kind": "question", "state": "open", "private": False}
        appt = lambda t, title="Appt (fictional)", who="", where="": {"t": t, "title": title, "who": who, "where": where}   # noqa: E731
        view = {"preps": [
            {"id": 7, "status": "missing", "appt": appt("2026-12-16"), "items": [q]},                 # its day passed on the page: none
            {"id": 6, "status": "missing", "appt": appt("2026-12-17T16:00:00", "Today (fictional)"), "items": [q]},
            {"id": 2, "status": "missing", "appt": appt("2026-12-20", "Moved (fictional)", "", "Lakeside Lab"), "items": [{**q, "private": True}]},
            {"id": 4, "status": "upcoming", "appt": appt("2026-12-21"), "items": [q]},
            {"id": 3, "status": "missing", "appt": appt("2026-12-22"), "items": []},                   # nothing this person sees: none
            {"id": 1, "status": "missing", "appt": appt("2027-01-05", "Cancelled (fictional)", "Dr. Fictional Lee", "Riverside Clinic"), "items": [q, {"kind": "note"}]},
            {"id": 5, "status": "past", "appt": appt("2026-12-16"), "items": [q]}]}
        got = page_js(f"""["owner", "viewer"].map(role => prepMissingDue({{...{json.dumps(view)}, role}}, "2026-12-17")
                            .map(p => [p.id, prepMissingLine(p)]))""", ["prep.js"], pre=self.AFTER_PRE)
        want = [[6, "Visit prep for 2026-12-17, Today (fictional): the appointment isn't in the records any more"],
                [2, "Visit prep for 2026-12-20, Lakeside Lab: the appointment isn't in the records any more"],
                [1, "Visit prep for 2027-01-05, Dr. Fictional Lee: the appointment isn't in the records any more"]]
        self.assertEqual(got, [want, want])

    def test_where_a_missing_prep_may_move(self):   # visit-prep 7b: an appointment to come with no prep of its own (SAME_APPT)
        view = {"preps": [{"id": 9, "appt": {"ident": visitprep.ident(U1)}}]}
        got = page_js(f"""(() => {{ const view = {json.dumps(view)}, up = {json.dumps([U3, U1, U2])};
            return [prepMoveTo(view, up).map(u => u.title), prepMoveOption(up[1]),
                    prepMoveOption({{t: "2027-02-01", title: "", who: "", where: "Lakeside Lab"}}),
                    prepMoved(up[1]), prepMoved({{t: "2027-02-01", title: "", who: "", where: ""}}), prepMoveTo({{preps: []}}, [])]; }})()""",
                      ["prep.js"], pre=self.AFTER_PRE)
        self.assertEqual(got, [["Early check (fictional)", "Bloodwork (fictional)"], "2027-01-14 · Follow-up visit (fictional) · Dr. Fictional Patel",
                               "2027-02-01 · Appointment · Lakeside Lab", "Moved to 2027-01-14, Dr. Fictional Patel.", "Moved to 2027-02-01.", []])


# ---------------------------------------------------------------- export and restore (visit-prep 8)

def _put(pid, prep_id, text, by="robin", private=False, created=100, kind="question", **body):
    """An item written as a person writes one, at the moment `created` (an export finds an item by it, Ruling 2)."""
    return DB.execute("""INSERT INTO visit_prep_items(prep_id, profile_id, private_to, position, body, created_by, created_name, created)
                         VALUES(?, ?, ?, ?, ?, ?, ?, ?)""",
                      (prep_id, pid, UID[by] if private else None, visitprep._next_position(DB, pid, prep_id),
                       visitprep._seal({"kind": kind, "text": text, "ref": None, "state": "open", "answer": "", **body}),
                       UID[by], by, created)).lastrowid


class ExportRestore(unittest.TestCase):   # visit-prep 8 (#1668): every prep and its shared items; the reader's own apart
    n = 0

    def profile(self, upcoming=(U1,)):
        ExportRestore.n += 1
        pid = prof.create_profile(DB, f"Export {ExportRestore.n} (fictional)", owner_id=UID["robin"])
        DB.execute("INSERT INTO memberships(user_id, profile_id, role) VALUES(?, ?, 'editor'), (?, ?, 'viewer')",
                   (UID["kim"], pid, UID["lee"], pid))
        with dbm.transaction(DB):
            records.store(DB, pid, {"built": "2026-12-01T00:00:00", "source": "fictional", "events": [], "labs": [FERRITIN],
                                    "upcoming": list(upcoming)}, "dataset")
        return pid

    def made(self):
        """Profile A: robin's shared question in U1's prep and Only me note, a shared general note; kim's Only me question."""
        pid = self.profile()
        p = DB.execute("INSERT INTO visit_preps(profile_id, body, created_by, created_name, created) VALUES(?, ?, ?, 'robin', 50)",
                       (pid, visitprep._seal({"appt": snap(U1), "visit": None, "done": False}), UID["robin"])).lastrowid
        q = _put(pid, p, "Shared question (fictional)?", created=101)
        own = _put(pid, p, "Robin's own note (fictional)", private=True, created=102, kind="note")
        gen = _put(pid, None, "General note (fictional)", created=103, kind="note")
        _put(pid, p, "Kim's secret question 1668 (fictional)?", by="kim", private=True, created=104)
        return pid, p, {"q": q, "own": own, "gen": gen}

    def test_for_export_gives_shared_and_the_readers_own_only(self):
        pid, p, ids = self.made()
        shared, own = visitprep.for_export(DB, pid, UID["robin"])
        it = lambda i, kind, text: {"id": i, "kind": kind, "text": text, "ref": None, "state": "open", "answer": "",   # noqa: E731
                                    "followup": None, "carried_from": None, "by": "robin", "at": i - ids["q"] + 101,
                                    "changed": None, "changed_by": None}
        self.assertEqual(shared, [{"appt": None, "items": [it(ids["gen"], "note", "General note (fictional)")]},
                                  {"appt": snap(U1), "visit": None, "done": False, "done_at": None, "by": "robin", "at": 50,
                                   "changed": None, "changed_by": None,
                                   "items": [it(ids["q"], "question", "Shared question (fictional)?")]}])
        self.assertEqual(own, [{"appt_ident": visitprep.ident(U1), "items": [it(ids["own"], "note", "Robin's own note (fictional)")]}])
        self.assertNotIn("Kim's secret", json.dumps((shared, own)))
        self.assertEqual(visitprep.for_export(DB, pid, None)[1], [], "no account: no one's own")
        self.assertNotIn("Robin's own", json.dumps(visitprep.for_export(DB, pid, UID["kim"])), "never another's")

    def test_an_item_exports_its_fields_and_no_row_ids_but_its_own(self):
        pid, _, _ = self.made()
        shared, own = visitprep.for_export(DB, pid, UID["robin"])
        for i in [i for b in shared + own for i in b["items"]]:
            self.assertEqual(set(i), {"id", "kind", "text", "ref", "state", "answer", "followup", "carried_from", "by", "at",
                                      "changed", "changed_by"})

    def test_a_matched_visit_exports_without_its_id(self):
        pid, p, _ = self.made()
        DB.execute("UPDATE visit_preps SET body=? WHERE id=?", (visitprep._seal({"appt": snap(U1), "done": True, "done_at": 70,
                   "visit": {"id": 7, "t": "2026-12-10", "title": "Office visit (fictional)"}}), p))
        got = visitprep.for_export(DB, pid, UID["robin"])[0][1]
        self.assertEqual((got["visit"], got["done"], got["done_at"]), ({"t": "2026-12-10", "title": "Office visit (fictional)"}, True, 70))

    def test_the_readers_moved_draft_exports_as_own_questions(self):
        pid = self.profile()
        DB.execute("""INSERT INTO visit_prep_items(prep_id, profile_id, private_to, position, body, created_by, created_name, created)
                      VALUES(NULL, ?, ?, -1, ?, ?, 'robin', 90)""", (pid, UID["robin"], visitprep._seal("One?\nTwo?"), UID["robin"]))
        shared, own = visitprep.for_export(DB, pid, UID["robin"])
        self.assertEqual(shared, [])
        self.assertEqual([(g["appt_ident"], [(i["kind"], i["text"], i["at"]) for i in g["items"]]) for g in own],
                         [(None, [("question", "One?", 90), ("question", "Two?", 90)])])
        self.assertEqual(visitprep.for_export(DB, pid, UID["kim"]), ([], []))

    def test_from_export_refuses_in_plain_words(self):
        ok = {"appt": snap(U1), "visit": None, "done": False,
              "items": [{"id": 1, "kind": "question", "text": "Fine (fictional)?", "state": "open"}]}
        self.assertEqual(visitprep.from_export(ok)["items"][0]["text"], "Fine (fictional)?")
        item0 = ok["items"][0]
        for bad, said in (({**ok, "items": [{**item0, "kind": "photo"}]}, visitprep.KIND_SAID),
                          ({**ok, "items": [{**item0, "state": "maybe"}]}, visitprep.STATE_SAID),
                          ({**ok, "items": [{**item0, "kind": "result", "ref": {"name": "Ferritin", "unit": "ng/mL"}}]}, visitprep.REF_SAID),
                          ({**ok, "appt": {"t": "2027-01-14"}}, visitprep.EXPORT_APPT),
                          ({**ok, "visit": {"t": "x", "title": "Office visit"}}, visitprep.EXPORT_VISIT)):
            with self.assertRaises(visitprep.PrepError, msg=said) as e:
                visitprep.from_export(bad)
            self.assertEqual(str(e.exception), said)
        with self.assertRaises(visitprep.PrepError):
            visitprep.own_from_export({"appt_ident": 5, "items": []})
        for bad in ({"appt_ident": None}, {"not": "a group"}, {"appt_ident": None, "items": "x"}):   # (every group has its items)
            with self.assertRaises(visitprep.PrepError, msg=bad):
                visitprep.own_from_export(bad)
        self.assertEqual(visitprep.own_from_export({"appt_ident": None, "items": [item0]})["items"][0]["kind"], "question")
        # (fix round 1, I1) past ITEMS_MAX is what the app itself can hold: never refused
        self.assertEqual(len(visitprep.from_export({**ok, "items": [item0] * 61})["items"]), 61)
        self.assertEqual(len(visitprep.own_from_export({"appt_ident": None, "items": [item0] * 70})["items"]), 70)

    def test_a_reference_dropped_before_exports_and_loads_again(self):   # (Ruling 3: a ref None is kept, never refused)
        got = visitprep.from_export({"appt": None, "items": [{"id": 3, "kind": "journal", "text": "", "ref": None, "state": "open"}]})
        self.assertIsNone(got["items"][0]["ref"])

    def round_trip(self):
        pid, p, ids = self.made()
        b = self.profile()
        shared, own = visitprep.for_export(DB, pid, UID["robin"])
        with dbm.transaction(DB):
            n = visitprep.restore(DB, b, [visitprep.from_export(x) for x in shared], [visitprep.own_from_export(x) for x in own],
                                  WHO["robin"], {})
        return pid, b, n, (shared, own)

    def seen(self, pid, who):
        v = visitprep.preps(DB, pid, UID[who], T)
        return ([(i["text"], i["kind"], i["state"], i["answer"], i["private"]) for i in v["general"]["items"]],
                [(x["appt"]["ident"], x["status"], x["done"], [(i["text"], i["kind"], i["state"], i["answer"], i["private"]) for i in x["items"]])
                 for x in v["preps"]])

    def test_restore_round_trips_into_a_new_profile(self):
        a, b, n, _ = self.round_trip()
        self.assertEqual(n, {"prep": 2, "prepOwn": 1, "here": 0})
        want = self.seen(a, "robin")
        self.assertEqual(self.seen(b, "robin"), want)
        self.assertEqual(self.seen(b, "robin")[1][0][3], [("Shared question (fictional)?", "question", "open", "", False),
                                                          ("Robin's own note (fictional)", "note", "open", "", True)])
        self.assertEqual(self.seen(b, "kim")[1][0][3], [("Shared question (fictional)?", "question", "open", "", False)])
        self.assertEqual(DB.execute("SELECT COUNT(*) FROM visit_prep_items WHERE profile_id=?", (b,)).fetchone()[0], 3,
                         "nothing of kim's")
        row = DB.execute("SELECT created_by, created_name, created FROM visit_preps WHERE profile_id=?", (b,)).fetchone()
        self.assertEqual(tuple(row), (None, "robin", 50))
        rows = DB.execute("SELECT private_to, created_by, created_name FROM visit_prep_items WHERE profile_id=? ORDER BY id", (b,)).fetchall()
        self.assertEqual(sorted(map(tuple, rows), key=str), sorted([(None, None, "robin"), (UID["robin"], UID["robin"], "robin"),
                                                                    (None, None, "robin")], key=str))

    def test_a_second_restore_adds_nothing(self):
        a, b, _, (shared, own) = self.round_trip()
        before = DB.execute("SELECT id, body, position FROM visit_prep_items WHERE profile_id=? ORDER BY id", (b,)).fetchall()
        with dbm.transaction(DB):
            n = visitprep.restore(DB, b, [visitprep.from_export(x) for x in shared], [visitprep.own_from_export(x) for x in own],
                                  WHO["robin"], {})
        self.assertEqual(n, {"prep": 0, "prepOwn": 0, "here": 3})
        self.assertEqual(DB.execute("SELECT id, body, position FROM visit_prep_items WHERE profile_id=? ORDER BY id", (b,)).fetchall(), before)
        self.assertEqual(DB.execute("SELECT COUNT(*) FROM visit_preps WHERE profile_id=?", (b,)).fetchone()[0], 1)

    def test_a_matching_prep_is_kept_as_the_profile_has_it(self):
        a, _, _ = self.made()
        b = self.profile()
        p = DB.execute("INSERT INTO visit_preps(profile_id, body, created_by, created_name, created) VALUES(?, ?, ?, 'kim', 60)",
                       (b, visitprep._seal({"appt": snap(U1), "visit": None, "done": True, "done_at": 61}), UID["kim"])).lastrowid
        shared, _ = visitprep.for_export(DB, a, UID["robin"])
        with dbm.transaction(DB):
            visitprep.restore(DB, b, [visitprep.from_export(x) for x in shared], [], None, {})
        got = visitprep.preps(DB, b, UID["robin"], T)["preps"]
        self.assertEqual([(x["id"], x["done"], x["by"], [i["text"] for i in x["items"]]) for x in got],
                         [(p, True, "kim", ["Shared question (fictional)?"])])

    def test_references_remap_or_drop(self):
        a = self.profile()
        mk = lambda kind, ref=None, created=0, **more: {"id": created, "kind": kind, "text": "", "ref": ref, "state": "open",   # noqa: E731
                                                        "by": "robin", "at": created, **more}
        x = {"appt": None, "items": [mk("journal", {"id": 4}, 201), mk("journal", {"id": 9}, 202),
                                     {**mk("question", None, 203, followup=2), "text": "Mapped (fictional)?", "state": "asked"},
                                     {**mk("question", None, 204, followup=3), "text": "Unmapped (fictional)?", "state": "asked"},
                                     {**mk("question", None, 205), "text": "Not asked (fictional)?", "state": "not_asked"},
                                     {**mk("question", None, 206, carried_from=205), "text": "Carried (fictional)?"},
                                     {**mk("question", None, 207, carried_from=999), "text": "From afar (fictional)?"},
                                     mk("result", {"name": "Ferritin", "unit": "ng/mL", "d": "2026-11-30"}, 208)]}
        with dbm.transaction(DB):
            jid = journal.add(DB, a, WHO["robin"], journal.check(DB, a, {"kind": "note", "t": "2026-12-01T09:00",
                                                                        "title": "Note (fictional)", "note": "Itchy."}))
            fid = followups.add(DB, a, WHO["robin"], {"text": "Repeat test (fictional)", "done": False})
        with dbm.transaction(DB):
            visitprep.restore(DB, a, [visitprep.from_export(x)], [], None, {("journal", 4): jid, ("followup", 2): fid})
        items = visitprep.preps(DB, a, UID["robin"], T)["general"]["items"]
        by = {i["at"]: i for i in items}
        self.assertEqual(by[201]["ref"], {"id": jid})
        self.assertEqual((by[202]["ref"], by[202]["gone"]), (None, visitprep.GONE_JOURNAL))
        self.assertEqual((by[203]["followup"], by[204]["followup"]), (fid, None))
        self.assertEqual((by[206]["carried_from"], by[207]["carried_from"]), (by[205]["id"], None))
        self.assertEqual(by[208]["ref"], {"name": "Ferritin", "unit": "ng/mL", "d": "2026-11-30"})
        self.assertTrue(by[208]["target"], "resolves against the loaded records")
        raw = [visitprep._open(r[0]) for r in DB.execute("SELECT body FROM visit_prep_items WHERE profile_id=?", (a,))]
        self.assertFalse([b for b in raw if b.get("followup") is None and "followup" in b], "absent, not null")

    def test_own_items_of_an_unknown_appointment_go_to_the_general_prep(self):
        b = self.profile()
        own = [{"appt_ident": "upcoming|2030-01-01|Nowhere (fictional)|x",
                "items": [{"id": 1, "kind": "note", "text": "Kept all the same (fictional)", "state": "open", "by": "robin", "at": 300}]}]
        with dbm.transaction(DB):
            n = visitprep.restore(DB, b, [], [visitprep.own_from_export(x) for x in own], WHO["robin"], {})
        self.assertEqual(n["prepOwn"], 1)
        self.assertEqual([(i["text"], i["private"]) for i in visitprep.preps(DB, b, UID["robin"], T)["general"]["items"]],
                         [("Kept all the same (fictional)", True)])
        self.assertEqual(visitprep.preps(DB, b, UID["kim"], T)["general"]["items"], [])

    def test_own_items_need_an_account(self):   # (the command line has none: no Only me item is ever written without one)
        b = self.profile()
        own = [{"appt_ident": None, "items": [{"id": 1, "kind": "note", "text": "Mine (fictional)", "by": "robin", "at": 300}]}]
        with dbm.transaction(DB):
            n = visitprep.restore(DB, b, [], [visitprep.own_from_export(x) for x in own], None, {})
        self.assertEqual(n["prepOwn"], 0)
        self.assertEqual(DB.execute("SELECT COUNT(*) FROM visit_prep_items WHERE profile_id=?", (b,)).fetchone()[0], 0)

    def test_past_the_profiles_limits_nothing_is_refused_nor_lost(self):   # (fix round 1, I1)
        b = self.profile()
        DB.executemany("INSERT INTO visit_preps(profile_id, body, created_by, created_name, created) VALUES(?, ?, NULL, 'x', 1)",
                       [(b, visitprep._seal({"appt": {"ident": f"upcoming|k{i}"}, "visit": None, "done": False}),) for i in range(200)])
        new = {"appt": snap(U1), "visit": None, "done": False,
               "items": [{"id": 1, "kind": "question", "text": "Kept all the same (fictional)?", "by": "robin", "at": 600}]}
        with dbm.transaction(DB):
            n = visitprep.restore(DB, b, [visitprep.from_export(new)], [], None, {})
        self.assertEqual(n["prep"], 1)
        self.assertEqual(DB.execute("SELECT COUNT(*) FROM visit_preps WHERE profile_id=?", (b,)).fetchone()[0], 200, "no 201st")
        self.assertEqual([i["text"] for i in visitprep.preps(DB, b, UID["robin"], T)["general"]["items"]], ["Kept all the same (fictional)?"],
                         "its items in the general prep")
        c = self.profile()
        for k in range(58):
            _put(c, None, f"Q{k} (fictional)?", created=400 + k)
        more = {"appt": None, "items": [{"id": k, "kind": "question", "text": f"New {k}?", "by": "robin", "at": 500 + k} for k in range(3)]}
        with dbm.transaction(DB):
            visitprep.restore(DB, c, [visitprep.from_export(more)], [], None, {})
        self.assertEqual(DB.execute("SELECT COUNT(*) FROM visit_prep_items WHERE profile_id=?", (c,)).fetchone()[0], 61)

    def test_a_general_prep_past_its_limit_the_app_made_exports_and_loads_back(self):   # (fix round 1, I1: the review's probe)
        a = self.profile()
        p = DB.execute("INSERT INTO visit_preps(profile_id, body, created_by, created_name, created) VALUES(?, ?, ?, 'robin', 50)",
                       (a, visitprep._seal({"appt": snap(U1), "visit": None, "done": False}), UID["robin"])).lastrowid
        for k in range(40):
            _put(a, None, f"Kim general {k} (fictional)?", by="kim", private=True, created=700 + k)
        for k in range(30):
            _put(a, p, f"Kim in the prep {k} (fictional)?", by="kim", private=True, created=800 + k)
        with dbm.transaction(DB):
            visitprep.remove_prep(DB, a, UID["robin"], "owner", p)   # kim's 30 move to her general prep: 70 there
        own = visitprep.for_export(DB, a, UID["kim"])[1]
        self.assertEqual([len(g["items"]) for g in own], [70])
        with dbm.transaction(DB):   # kim shares every one (change_item: no limit)
            for r, bd in visitprep._items(DB, a, UID["kim"]):
                visitprep.change_item(DB, a, WHO["kim"], None, r["id"], r, bd, {"private": False})
        shared = visitprep.for_export(DB, a, UID["robin"])[0]
        self.assertEqual([len(x["items"]) for x in shared], [70])
        b = self.profile()
        with dbm.transaction(DB):
            n = visitprep.restore(DB, b, [visitprep.from_export(x) for x in shared], [], None, {})
        self.assertEqual(n, {"prep": 70, "prepOwn": 0, "here": 0})
        with dbm.transaction(DB):
            self.assertEqual(visitprep.restore(DB, b, [visitprep.from_export(x) for x in shared], [], None, {})["here"], 70)

    def test_items_made_in_one_second_are_found_by_their_words(self):   # (review M3: a carry's copies, one second)
        b = self.profile()
        first = _put(b, None, "Carried A (fictional)?", created=900)
        _put(b, None, "Carried B (fictional)?", created=900)
        x = {"appt": None, "items": [{"id": 12, "kind": "question", "text": "Carried B (fictional)?", "by": "robin", "at": 900},
                                     {"id": 11, "kind": "question", "text": "Carried A (fictional)?", "by": "robin", "at": 900},
                                     {"id": 13, "kind": "question", "text": "From A (fictional)?", "by": "robin", "at": 901, "carried_from": 11}]}
        with dbm.transaction(DB):
            n = visitprep.restore(DB, b, [visitprep.from_export(x)], [], None, {})
        self.assertEqual((n["here"], n["prep"]), (2, 1))
        got = {i["text"]: i for i in visitprep.preps(DB, b, UID["robin"], T)["general"]["items"]}
        self.assertEqual(got["From A (fictional)?"]["carried_from"], first)
    def test_past_what_a_profile_keeps_the_rest_is_left_out_shared_first(self):   # (re-review N1)
        from unittest import mock
        b = self.profile()
        _put(b, None, "Here already (fictional)?", created=950)
        shared = {"appt": None, "items": [{"id": k, "kind": "question", "text": f"Shared {k}?", "by": "robin", "at": 960 + k} for k in range(3)]}
        own = {"appt_ident": None, "items": [{"id": 9, "kind": "note", "text": "Mine (fictional)", "by": "robin", "at": 990}]}
        with mock.patch.object(visitprep, "ALL_ITEMS_MOST", 3), dbm.transaction(DB):   # weakened: the cap lowered to 3 so a test can reach it; the code under test is unchanged
            n = visitprep.restore(DB, b, [visitprep.from_export(shared)], [visitprep.own_from_export(own)], WHO["robin"], {})
        self.assertEqual(n, {"prep": 2, "prepOwn": 0, "here": 0, "prepLeft": 1, "prepOwn_room": 1})
        self.assertEqual(DB.execute("SELECT COUNT(*) FROM visit_prep_items WHERE profile_id=?", (b,)).fetchone()[0], 3)
        with mock.patch.object(visitprep, "ALL_ITEMS_MOST", 3), dbm.transaction(DB):   # what's here never needs room   # weakened: the cap lowered to 3 so a test can reach it; the code under test is unchanged
            self.assertEqual(visitprep.restore(DB, b, [visitprep.from_export(shared)], [], None, {})["here"], 2)
        self.assertEqual(visitprep.ALL_ITEMS_MOST, 2 * 201 * 60)

    def test_others_only_me_items_never_change_the_room(self):   # (re-review 2, A: their count never shows, Ruling 4)
        shared = {"appt": None, "items": [{"id": k, "kind": "question", "text": f"Room {k}?", "by": "robin", "at": 1100 + k} for k in range(3)]}
        own = {"appt_ident": None, "items": [{"id": 20 + k, "kind": "note", "text": f"Own {k}", "by": "robin", "at": 1200 + k} for k in range(2)]}
        got = []
        for others in (0, 5):
            b = self.profile()
            _put(b, None, "Shared here (fictional)?", created=1000)
            _put(b, None, "Robin's own here (fictional)", private=True, created=1001)
            for k in range(others):
                _put(b, None, f"Kim's own {k} (fictional)", by="kim", private=True, created=1010 + k)
            with mock.patch.object(visitprep, "ALL_ITEMS_MOST", 3), dbm.transaction(DB):   # weakened: the cap lowered to 3 so a test can reach it; the code under test is unchanged
                got.append(visitprep.restore(DB, b, [visitprep.from_export(shared)], [visitprep.own_from_export(own)], WHO["robin"], {}))
        self.assertEqual(got[0], {"prep": 2, "prepOwn": 0, "here": 0, "prepLeft": 1, "prepOwn_room": 2})
        self.assertEqual(got[1], got[0], "kim's five Only me items change nothing")

    def test_two_hundred_appointment_preps_and_the_general_one_load_back(self):   # (review M4)
        from server import export
        entries = [{"appt": {"ident": f"upcoming|k{i}", "t": "2027-01-01"}, "items": []} for i in range(visitprep.PREPS_MAX)]
        entries.append({"appt": None, "items": [{"id": 1, "kind": "question", "text": "In general (fictional)?", "by": "robin", "at": 970}]})
        got = export.check_parts({"prep": entries})   # never counted as a 201st prep
        b = self.profile()
        with dbm.transaction(DB):
            n = visitprep.restore(DB, b, [x for _, x in got["prep"]], [], None, {})
        self.assertEqual(n["prep"], 1)
        self.assertEqual(DB.execute("SELECT COUNT(*) FROM visit_preps WHERE profile_id=?", (b,)).fetchone()[0], visitprep.PREPS_MAX)
        self.assertEqual([i["text"] for i in visitprep.preps(DB, b, UID["robin"], T)["general"]["items"]], ["In general (fictional)?"])


class SayTrue(RouteCase):
    """What a visit prep offers and finds: results in words, a test's other unit, and days in the person's own zone."""
    def profile(self, **data):
        pid = prof.create_profile(DB, "Di Example (fictional)", owner_id=UID["robin"])
        DB.execute("INSERT INTO memberships(user_id, profile_id, role) VALUES(?, ?, 'editor')", (UID["kim"], pid))
        with dbm.transaction(DB):
            records.store(DB, pid, {"events": [], "labs": [], "details": {}, "upcoming": [], **data}, "upload", fmt="fhir")
        return pid

    def zone(self, who, z):
        assert self.c[who].put("/api/settings/user/dates.timeZone", json={"value": z}, headers=H).status_code == 200
        self.addCleanup(self.c[who].put, "/api/settings/user/dates.timeZone", json={"value": "UTC"}, headers=H)

    def test_results_in_words_are_offered_and_found_again(self):
        t = "2026-12-12T08:00:00"
        row = lambda n, v, f: {"type": "result", "name": n, "rows": [[n, v, "", "Not detected", f]]}   # noqa: E731
        pid = self.profile(events=[{"id": k, "t": t, "k": "labitem", "title": n, "sub": "", "hidden": 1} for k, n in ((1, "C. difficile toxin"), (2, "Culture"))],
                           details={"1": row("C. difficile toxin", "Detected", "A"), "2": row("Culture", "No growth", "")},
                           labs=[{"name": "C. difficile toxin", "unit": "", "pts": [], "txt": [[t, "Detected"]]},
                                 {"name": "Culture", "unit": "", "pts": [[t, 3, 1, 9, ""]], "txt": [[t, "No growth"]]}])
        got = self.c["robin"].get(f"/api/profiles/{pid}/prep/general/candidates", headers=H).json()["results"]
        self.assertEqual([(r["name"], r["value"], r["flag"], r.get("words")) for r in got],
                         [("C. difficile toxin", "Detected", "Flagged", True), ("Culture", "3", None, None), ("Culture", "No growth", None, True)])
        for r in got:
            ref = {k: r[k] for k in ("name", "unit", "d", "words") if k in r}
            a = self.c["robin"].post(f"/api/profiles/{pid}/prep/general/items", json={"kind": "result", "ref": ref, "private": False}, headers=H)
            self.assertIn(a.status_code, (200, 201), a.text)
        items = visitprep.preps(DB, pid, UID["robin"], T)["general"]["items"]
        self.assertEqual([(i["target"]["value"], i["target"]["flag"]) for i in items], [("Detected", "Flagged"), ("3", None), ("No growth", None)])
        self.assertTrue(all(r["in"] for r in visitprep.candidates(DB, pid, UID["robin"], None, T)["results"]))

    def test_a_morning_visit_in_sydney_is_prepared_on_its_day(self):
        self.addCleanup(clock.start, NOON)
        clock.start("2026-12-22T21:00:00+00:00")   # 08:00 on Dec 23 in Sydney
        self.zone("robin", "Australia/Sydney")
        u = {"t": "2026-12-22T23:00:00Z", "title": "Cardiology visit (fictional)", "who": "", "where": ""}
        pid = self.profile(upcoming=[u], labs=[{"name": "Potassium", "unit": "mmol/L", "txt": [], "pts": [["2026-12-20T22:00:00Z", 5.9, 3.5, 5.1, "H"]]}])
        r = self.c["robin"].post(f"/api/profiles/{pid}/prep", json={"appt_ident": visitprep.ident(u)}, headers=H)
        self.assertIn(r.status_code, (200, 201), r.text)
        (p,) = r.json()["preps"]
        self.assertEqual(p["status"], "upcoming")
        got = self.c["robin"].get(f"/api/profiles/{pid}/prep/{p['id']}/candidates", headers=H).json()["results"][0]
        self.assertEqual(got["on"], "2026-12-21")
        ref = {k: got[k] for k in ("name", "unit", "d")}
        self.c["robin"].post(f"/api/profiles/{pid}/prep/{p['id']}/items", json={"kind": "result", "ref": ref, "private": False}, headers=H)
        see = lambda who: visitprep.preps(DB, pid, UID[who], date(2026, 12, 23))["preps"][0]["items"][0]   # noqa: E731
        self.assertIn("Dec 21", visitprep.ref_line(see("robin"), lambda d: {"2026-12-21": "Dec 21", "2026-12-20": "Dec 20"}[d]))
        self.assertIn("Dec 20", visitprep.ref_line(see("kim"), lambda d: {"2026-12-21": "Dec 21", "2026-12-20": "Dec 20"}[d]), "another member's own day, never gone")

    def test_an_appointment_is_past_by_the_persons_day(self):
        self.zone("robin", "America/Los_Angeles")
        u = {"t": "2026-12-24T00:30:00Z", "title": "Cardiology visit (fictional)", "who": "", "where": "Clinic (fictional)"}   # 16:30 on Dec 23
        pid = self.profile(events=[{"id": 1, "t": "2026-12-24T00:40:00Z", "k": "visit", "title": "Seen (fictional)", "sub": ""}], upcoming=[u])
        p = prep(snap(u), pid=pid)
        state = lambda d: visitprep.preps(DB, pid, UID["robin"], d)["preps"][0]["status"]   # noqa: E731
        self.assertEqual((state(date(2026, 12, 23)), state(date(2026, 12, 24))), ("upcoming", "past"))
        self.assertEqual([o["t"] for o in visitprep.offers(DB, pid, p, date(2026, 12, 24), UID["robin"])], ["2026-12-23"])


if __name__ == "__main__":
    unittest.main()
