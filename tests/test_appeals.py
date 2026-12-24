#!/usr/bin/env python3
"""Appeals of claims (#1673): step APL, the rules and dates, kept with the records, the routes, documents, export, the
insurance card's Appeal rules, counts. Fictional data only.

  python3 tests/test_appeals.py
"""
import contextlib, io, json, os, re, shutil, sqlite3, sys, tempfile, unittest, zipfile
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TMP = tempfile.mkdtemp(prefix="sanguity-appeals-test-")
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

from server import (accounts, activity, appeals, atrest, calendar, costplan, crypto, db as dbm, diagnostic, doccat, documents, edits, export,   # noqa: E402
                    followups, insurance, main, profiles as prof, records, share_links, stale)

logging.getLogger("sanguity.security").setLevel(logging.ERROR)
H = {"X-Sanguity": "1"}
PW = {"robin": "harbour lantern pebble crow", "kim": "seventeen quiet orange kites", "lee": "maple tunnel brisk saddle",
      "zed": "a stranger to every profile"}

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


def tearDownModule():
    DB.close()
    setUpModule.ctx.__exit__(None, None, None)
    shutil.rmtree(TMP, True)


# ---------------------------------------------------------------- schema step APL

STEP = next(i for i, s in enumerate(dbm.SCHEMA) if "CREATE TABLE claim_appeals" in s)   # (found by its SQL: the lead numbers it)


def built(upto):
    """An in-memory database built step by step through SCHEMA[:upto], as tests/test_visitprep.py does."""
    db = sqlite3.connect(":memory:", isolation_level=None)
    db.execute("PRAGMA foreign_keys=ON")
    for v, sql in enumerate(dbm.SCHEMA[:upto], start=1):
        db.executescript("BEGIN;" + sql + f"PRAGMA user_version={v};COMMIT;")
    return db


class Step(unittest.TestCase):
    def test_step_apl_makes_the_table(self):
        db = built(len(dbm.SCHEMA))
        self.assertEqual([r[1] for r in db.execute("PRAGMA table_info(claim_appeals)")],
                         ["id", "profile_id", "body", "created_by", "created_name", "created", "changed_by", "changed_name", "changed"])
        self.assertEqual(sorted((r[3], r[2], r[6]) for r in db.execute("PRAGMA foreign_key_list(claim_appeals)")),
                         [("changed_by", "users", "SET NULL"), ("created_by", "users", "SET NULL"), ("profile_id", "profiles", "CASCADE")])
        self.assertEqual(db.execute("SELECT tbl_name FROM sqlite_master WHERE name='claim_appeals_profile'").fetchone()[0], "claim_appeals")
        self.assertIn("AUTOINCREMENT", db.execute("SELECT sql FROM sqlite_master WHERE name='claim_appeals'").fetchone()[0],
                      "ids never given again (#588): a document link names an appeal by its id")
        self.assertIn(("claim_appeals", "id", "body"), atrest.FIELDS)

    def test_an_upgrade_from_the_step_before_keeps_every_row(self):
        db = built(STEP)
        x = db.execute
        x("INSERT INTO users(id, username, pw_hash, created) VALUES(3, 'ines', 'h', 1)")
        x("INSERT INTO profiles(id, name, created) VALUES(2, 'Fictional', 1)")
        x("INSERT INTO followups(id, profile_id, body, created_by, created_name, created) VALUES(5, 2, 'f', 3, 'ines', 1)")
        dbm.upgrade(db)
        self.assertEqual(x("PRAGMA user_version").fetchone()[0], len(dbm.SCHEMA))
        self.assertEqual(x("SELECT profile_id, body FROM followups WHERE id=5").fetchone(), (2, "f"))
        x("INSERT INTO claim_appeals(profile_id, body, created_by, created_name, created) VALUES(2, 'b', 3, 'ines', 1)")
        x("DELETE FROM users WHERE id=3")
        self.assertEqual(x("SELECT created_by, created_name FROM claim_appeals").fetchone(), (None, "ines"))
        x("DELETE FROM profiles WHERE id=2")
        self.assertEqual(x("SELECT COUNT(*) FROM claim_appeals").fetchone()[0], 0, "a profile takes its appeals")


# ---------------------------------------------------------------- the rules, the checks and the dates (pure)

def b(**kw):
    return appeals.check({"claim": "fict:CL-1", **kw})


H72 = "72h"
_ACA = {"before": 30, "after": 60, "urgent": H72}
_MA = {"before": 30, "after": 60, "drug": 7, "urgent": H72}
_PD = {"before": 7, "after": 14, "urgent": H72}
_PD_ALJ = {"before": 90, "after": 90, "urgent": 10}
RULES = {   # a copy of appeals.RULES: a change there is a change here, with its source
    "aca": {"internal": ((180, "days"), _ACA, "external"), "internal2": (None, _ACA, "external"),
            "external": ((4, "months"), {"before": 45, "after": 45, "urgent": H72}, None)},
    "medicare": {"redetermination": ((120, "days"), 60, "reconsideration"), "reconsideration": ((180, "days"), 60, "alj"),
                 "alj": ((60, "days"), 90, "council"), "council": ((60, "days"), 90, "court"), "court": ((60, "days"), None, None)},
    "ma": {"plan": ((60, "days"), _MA, "ire"), "ire": (None, _MA, "alj"), "alj": ((60, "days"), None, "council"),
           "council": ((60, "days"), None, "court"), "court": ((60, "days"), None, None)},
    "partd": {"redetermination": ((60, "days"), _PD, "ire"), "ire": ((60, "days"), _PD, "alj"), "alj": ((60, "days"), _PD_ALJ, "council"),
              "council": ((60, "days"), _PD_ALJ, "court"), "court": ((60, "days"), None, None)},
    "other": {"internal": ("own", "own", "external"), "internal2": ("own", "own", "external"), "external": ("own", "own", None)},
}
SOURCES = [   # (level, its source, on its RULES line)
    ("internal", "45 CFR 147.136(b)(2)(i): 29 CFR 2560.503-1(h)(3)(i), (i)(2)(i)-(iii)"),
    ("external", "45 CFR 147.136(c), (d)"),
    ("redetermination", "42 CFR 405.942(a), 405.950(a)"),
    ("reconsideration", "42 CFR 405.962(a), 405.970(a)"),
    ("alj", "42 CFR 405.1002(a), 405.1014(c), 405.1016(a)"),
    ("council", "42 CFR 405.1102(a), 405.1100(c)"),
    ("court", "42 CFR 405.1130, 405.1136(c)"),
    ("plan", "42 CFR 422.582(b), 422.590(a)-(c), (e)"),
    ("ire", "42 CFR 422.590(a)(2), (b)(2), (c)(2), 422.592(a); Medicare.gov, Medicare health plans"),
    ("alj", "42 CFR 422.602(b)"),
    ("council", "42 CFR 422.608 (applies 405.1102)"),
    ("court", "42 CFR 422.612 (applies 405.1130-405.1136); Medicare.gov"),
    ("redetermination", "42 CFR 423.582(b), 423.590(a), (b), (d)"),
    ("ire", "42 CFR 423.600(a), (d)"),
    ("alj", "42 CFR 423.2002(a), (d), 423.2016(a), (b)"),
    ("council", "42 CFR 423.2102(a), 423.2100(c), (d)"),
    ("court", "Medicare.gov, Medicare drug plans"),
]
JUDGING = re.compile(r"should|must|deadline", re.I)


class Rules(unittest.TestCase):
    def test_the_rules_are_pinned_with_their_sources(self):
        self.assertEqual(appeals.RULES, RULES)
        self.assertEqual(appeals.CARE, {"aca": ("before", "after", "urgent"), "medicare": (), "ma": ("before", "after", "drug", "urgent"),
                                        "partd": ("before", "after", "urgent"), "other": ()})
        self.assertEqual(appeals.FIRST, {"aca": "internal", "other": "internal", "medicare": "redetermination", "ma": "plan",
                                         "partd": "redetermination"})
        self.assertEqual(appeals.RECEIPT, {"medicare": 5, "ma": 5, "partd": 5})
        self.assertEqual(set(appeals.RULES), set(appeals.RULE_SAID))
        self.assertEqual(set(appeals.RULES), {"aca", "medicare", "ma", "partd", "other"})
        for rule, levels in appeals.RULES.items():
            for level, (_, _, nxt) in levels.items():
                if nxt is not None:
                    self.assertIn(nxt, levels, (rule, level))
                    self.assertIn(nxt, appeals.NEXT_LEAD, (rule, level))
        with open(os.path.join(ROOT, "server", "appeals.py"), encoding="utf-8") as f:
            src = f.read()
        self.assertEqual(len(SOURCES), 17)
        for level, cite in SOURCES:
            self.assertRegex(src, re.compile(rf'^\s+"{level}": .*#.*{re.escape(cite)}', re.M), (level, cite))
        for w in [*appeals.RULE_SAID.values(), *appeals.NEXT_LEAD.values(), appeals.FILE_BY, appeals.DUE_BY, appeals.PLAN_SENDS]:
            self.assertNotRegex(w, JUDGING, "no word judges")

    def test_what_is_refused(self):
        B = {"claim": "fict:CL-1", "care": "after"}
        decided = {**B, "status": "decided", "filed": "2026-04-02", "decided": "2026-05-01"}
        other = {"claim": "fict:CL-1", "rule": "other"}
        cases = [
            ([], "There's nothing to save."),
            ({**B, "docs": []}, "An appeal keeps no “docs”."),
            ({**B, "of": "bill"}, appeals.BILL_NO_CLAIM), ({**B, "of": "plan"}, appeals.OF_WORDS),   # claim appeals 3 (#1673): a bill's dispute is kept now; it names no claim  # owner OK 2026-12-18
            ({"care": "after"}, appeals.SAY_CLAIM), ({**B, "claim": ""}, appeals.SAY_CLAIM),
            ({**B, "claim": "x" * 4001}, appeals.SAY_CLAIM), ({**B, "claim": 5}, appeals.SAY_CLAIM),
            ({**B, "rule": "hipaa"}, appeals.RULE_WORDS),
            ({**B, "level": "ire"}, "Pick a level the rule you picked has."),
            ({**B, "rule": "medicare", "care": None, "level": "plan"}, "Pick a level the rule you picked has."),
            ({**B, "status": "lost"}, "The status is drafting, sent, decided or withdrawn."),
            ({"claim": "k"}, "Pick what the care is."),
            ({**B, "rule": "medicare"}, "The rule you picked has no choice of care."),
            ({**B, "rule": "partd", "care": "drug"}, "Pick a choice of care the rule you picked has."),
            ({**B, "denied": "3/3/2026"}, "Give the denial notice's date as a date (YYYY-MM-DD)."),
            ({**B, "filed": "2026-02-30"}, "The day it was sent isn't a day on the calendar."),
            ({**B, "decided": "2201-01-01"}, "Give the decision's date as a day from 1900 to 2200."),
            ({**B, "status": "sent"}, "Give the day it was sent."),
            ({**B, "denied": "2026-03-03", "filed": "2026-03-02"}, "The day it was sent is before the denial notice's date."),
            ({**B, "status": "decided", "filed": "2026-04-02"}, "Give the decision's date."),
            ({**B, "filed": "2026-04-02", "decided": "2026-04-01"}, "The decision's date is before the day it was sent."),
            (decided, "Say what was decided."),
            ({**decided, "outcome": "won"}, "The outcome is approved, partly approved or upheld."),
            ({**B, "prev": True}, appeals.NO_PREV), ({**B, "prev": 0}, appeals.NO_PREV), ({**B, "prev": "1"}, appeals.NO_PREV),
            ({**B, "amount": -1}, "The amount in question is from $0 to $10,000,000."),
            ({**B, "amount": "abc"}, "The amount in question isn't an amount."),
            ({**B, "ref": 5}, "The plan's reference is text."),
            ({**B, "ref": "r" * 101}, "The plan's reference is at most 100 characters."),
            ({**B, "note": "n" * 2001}, "The note is at most 2,000 characters."),
            *(({**other, "days": d}, appeals.OWN_DAYS) for d in ({"file": 0}, {"file": 366}, {"file": True}, {"weeks": 2}, "45")),
            # (an export's lists and objects where words go: said, never a TypeError)
            ({**B, "rule": ["aca"]}, appeals.RULE_WORDS), ({**B, "level": ["internal"]}, "Pick a level the rule you picked has."),
            ({**B, "status": ["sent"]}, "The status is drafting, sent, decided or withdrawn."),
            ({**B, "care": ["after"]}, "Pick a choice of care the rule you picked has."),
            ({**decided, "outcome": ["upheld"]}, "The outcome is approved, partly approved or upheld."),
            ({**B, "amount": {"usd": 5}}, "The amount in question isn't an amount."),
        ]
        for fields, said in cases:
            with self.subTest(fields=fields):
                with self.assertRaises(appeals.AppealError) as got:
                    appeals.check(fields)
                self.assertEqual(str(got.exception), said)
                self.assertNotIsInstance(got.exception, appeals.NotHere)

    def test_what_is_kept(self):
        self.assertEqual(b(care="after", denied="2026-03-03"),
                         {"of": "claim", "claim": "fict:CL-1", "rule": "aca", "level": "internal", "status": "drafting", "care": "after",
                          "days": None, "outcome": None, "denied": "2026-03-03", "filed": None, "decided": None, "prev": None, "amount": None,
                          "ref": None, "note": None})
        self.assertIsNone(b(care="after", status="sent", filed="2026-04-02", outcome="upheld")["outcome"], "only a decided one has one")
        self.assertIsNone(b(care="after", days={"file": 45})["days"], "own days only under rule other")
        got = b(rule="other", days={"file": 45})
        self.assertEqual((got["days"], got["care"]), ({"file": 45, "decide": None}, None))
        self.assertEqual(b(care="after", amount="1,240.00")["amount"], 1240.0)
        got = b(care="after", ref="  AP-1  ", note="")
        self.assertEqual((got["ref"], got["note"]), ("AP-1", None))
        got = b(rule="medicare")
        self.assertEqual((got["level"], got["care"]), ("redetermination", None))


def said(rule):
    return appeals.RULE_SAID[rule]


def day(what, d, lead, why):
    return {"what": what, "day": d, "lead": lead, "why": why}


class Dates(unittest.TestCase):
    def test_aca(self):
        aca, due = said("aca"), appeals.due
        self.assertEqual(due(b(care="after", denied="2026-03-03")), day("file", "2026-08-30", "File by", f"180 days from the denial: {aca}"))
        sent = lambda care: due(b(care=care, status="sent", filed="2026-04-02"))   # noqa: E731
        self.assertEqual(sent("before"), day("decide", "2026-05-02", "Decision due by", f"30 days from when you sent it: {aca}"))
        self.assertEqual(sent("after"), day("decide", "2026-06-01", "Decision due by", f"60 days from when you sent it: {aca}"))
        self.assertEqual(sent("urgent"), day("decide", "2026-04-05", "Decision due by", f"72 hours from when you sent it: {aca}"))
        decided = lambda outcome, status="decided": b(care="after", status=status, filed="2026-04-02", decided="2026-06-20", outcome=outcome)   # noqa: E731
        nxt = day("next", "2026-10-20", "Ask for external review by", f"4 months from the decision: {aca}")
        self.assertEqual(due(decided("upheld")), nxt)
        self.assertEqual(due(decided("partly")), nxt)
        self.assertIsNone(due(decided("approved")))
        self.assertIsNone(due(decided(None, "withdrawn")))
        self.assertEqual((appeals.next_level(decided("upheld")), appeals.next_level(decided("approved"))), ("external", None))
        ext = lambda **kw: due(b(care="after", level="external", **kw))   # noqa: E731
        self.assertEqual(ext(denied="2026-01-31"), day("file", "2026-05-31", "File by", f"4 months from the decision: {aca}"))
        self.assertEqual(ext(denied="2026-10-31"), day("file", "2027-02-28", "File by", f"4 months from the decision: {aca}"))
        self.assertEqual(ext(status="sent", filed="2026-11-01"), day("decide", "2026-12-16", "Decision due by", f"45 days from when you sent it: {aca}"))
        self.assertEqual(due(b(care="urgent", level="external", status="sent", filed="2026-11-01")),
                         day("decide", "2026-11-04", "Decision due by", f"72 hours from when you sent it: {aca}"))
        self.assertIsNone(due(b(care="after", level="internal2", denied="2026-03-03")), "plans differ: no file-by of the rule's own")
        self.assertIsNone(ext(status="decided", filed="2026-11-01", decided="2026-12-01", outcome="upheld"))
        self.assertIsNone(due(b(care="after")), "drafting, with no denial notice's date")

    def test_own_days(self):
        own = lambda **kw: b(rule="other", days={"file": 45, "decide": 20}, **kw)   # noqa: E731
        self.assertEqual(appeals.due(own(denied="2026-03-03")), day("file", "2026-04-17", "File by", "45 days from the denial: your own days"))
        self.assertEqual(appeals.due(own(status="sent", filed="2026-04-02")),
                         day("decide", "2026-04-22", "Decision due by", "20 days from when you sent it: your own days"))
        self.assertEqual(appeals.due(own(status="decided", filed="2026-04-02", decided="2026-05-01", outcome="upheld")),
                         day("next", "2026-06-15", "Ask for external review by", "45 days from the decision: your own days"))
        self.assertIsNone(appeals.due(b(rule="other", days={"decide": 20}, denied="2026-03-03")))

    def test_original_medicare(self):
        om = said("medicare")
        m = lambda level, **kw: appeals.due(b(rule="medicare", level=level, **kw))   # noqa: E731
        got = lambda n, of: f"{n} days after you got the {of}, taken as 5 days after its date: {om}"   # noqa: E731
        self.assertEqual(m("redetermination", denied="2026-03-03"), day("file", "2026-07-06", "File by", got(120, "denial")))
        self.assertEqual(m("redetermination", status="sent", filed="2026-03-03"),
                         day("decide", "2026-05-02", "Decision due by", f"60 days from when you sent it: {om}; their count starts when they get it"))
        self.assertEqual(m("reconsideration", denied="2026-03-03"), day("file", "2026-09-04", "File by", got(180, "decision")))
        self.assertEqual(m("reconsideration", denied="2026-08-31"), day("file", "2027-03-04", "File by", got(180, "decision")))
        for level in ("alj", "council", "court"):
            self.assertEqual(m(level, denied="2026-03-03"), day("file", "2026-05-07", "File by", got(60, "decision")), level)
        for level in ("alj", "council"):
            self.assertEqual(m(level, status="sent", filed="2026-03-03"),
                             day("decide", "2026-06-01", "Decision due by", f"90 days from when you sent it: {om}; their count starts when they get it"), level)
        self.assertIsNone(m("court", status="sent", filed="2026-03-03"))
        self.assertEqual(m("redetermination", denied="2028-02-01")["day"], "2028-06-05", "the leap day counted")

    def test_medicare_advantage(self):
        ma, theirs = said("ma"), "; their count starts when they get it"
        m = lambda level, **kw: appeals.due(b(rule="ma", level=level, **kw))   # noqa: E731
        self.assertEqual(m("plan", care="after", denied="2026-03-03"),
                         day("file", "2026-05-07", "File by", f"60 days after you got the denial, taken as 5 days after its date: {ma}"))
        for care, d in (("before", "2026-04-02"), ("after", "2026-05-02"), ("drug", "2026-03-10")):
            n = {"before": 30, "after": 60, "drug": 7}[care]
            self.assertEqual(m("plan", care=care, status="sent", filed="2026-03-03"),
                             day("decide", d, "Decision due by", f"{n} days from when you sent it: {ma}{theirs}"), care)
        self.assertEqual(m("plan", care="urgent", status="sent", filed="2026-03-03"),
                         day("decide", "2026-03-06", "Decision due by", f"72 hours from when you sent it: {ma}{theirs}"))
        self.assertEqual(m("ire", care="after", denied="2026-03-03"), day("file", None, appeals.PLAN_SENDS, ""))
        self.assertEqual(m("ire", care="after", status="sent", filed="2026-03-03"),
                         day("decide", "2026-05-02", "Decision due by", f"60 days from when your plan sent it on: {ma}{theirs}"))
        up = b(rule="ma", level="plan", care="after", status="decided", filed="2026-03-03", decided="2026-04-01", outcome="upheld")
        self.assertEqual(appeals.due(up), day("next", None, appeals.PLAN_SENDS, ""))
        self.assertEqual(appeals.next_level(up), "ire")
        self.assertEqual(m("alj", care="after", denied="2026-03-03")["day"], "2026-05-07")
        self.assertIsNone(m("alj", care="after", status="sent", filed="2026-03-03"))
        for level in ("council", "court"):
            self.assertEqual(m(level, care="after", denied="2026-03-03"),
                             day("file", "2026-05-07", "File by", f"60 days after you got the decision, taken as 5 days after its date: {ma}"), level)
            self.assertIsNone(m(level, care="after", status="sent", filed="2026-03-03"), level)

    def test_part_d(self):
        pd = said("partd")
        m = lambda level, care="after", **kw: appeals.due(b(rule="partd", level=level, care=care, **kw))   # noqa: E731
        for care, d in (("before", "2026-03-10"), ("after", "2026-03-17"), ("urgent", "2026-03-06")):
            self.assertEqual(m("redetermination", care, status="sent", filed="2026-03-03")["day"], d, care)
        self.assertEqual(m("redetermination", denied="2026-03-03")["day"], "2026-05-07")
        theirs = f"from when you sent it: {pd}; their count starts when they get it"
        for care, d, n in (("before", "2026-03-10", "7 days"), ("after", "2026-03-17", "14 days"), ("urgent", "2026-03-06", "72 hours")):
            self.assertEqual(m("ire", care, status="sent", filed="2026-03-03"), day("decide", d, "Decision due by", f"{n} {theirs}"), care)
        self.assertEqual(m("ire", denied="2026-03-03"),
                         day("file", "2026-05-07", "File by", f"60 days after you got the decision, taken as 5 days after its date: {pd}"))
        self.assertEqual(m("alj", "before", status="sent", filed="2026-03-03")["day"], "2026-06-01")
        self.assertEqual(m("alj", "urgent", status="sent", filed="2026-03-03"),
                         day("decide", "2026-03-13", "Decision due by", f"10 days from when you sent it: {pd}; their count starts when they get it"))
        self.assertEqual(m("court", denied="2026-03-03")["day"], "2026-05-07")
        self.assertIsNone(m("court", status="sent", filed="2026-03-03"))

    def test_chaining(self):
        decided = lambda rule, level, outcome="upheld", **kw: b(rule=rule, level=level, status="decided", filed="2026-04-02",   # noqa: E731
                                                                 decided="2026-05-01", outcome=outcome, **kw)
        red = decided("medicare", "redetermination")
        want = day("next", "2026-11-02", "Ask for a reconsideration by",
                   "180 days after you got the decision, taken as 5 days after its date: the Original Medicare rule you picked")
        self.assertEqual(appeals.due(red), want)
        self.assertEqual(appeals.due(b(rule="medicare", level="reconsideration", denied="2026-05-01"))["day"], want["day"],
                         "the next level made from it gives the same day")
        court = decided("medicare", "court")
        self.assertEqual((appeals.due(court), appeals.next_level(court)), (None, None))
        got = appeals.due(decided("ma", "ire", care="after"))
        self.assertEqual((got["lead"], got["day"]), ("Ask for a hearing by", "2026-07-05"))
        got = appeals.due(decided("partd", "council", "partly", care="after"))
        self.assertEqual((got["lead"], got["day"]), ("Ask a federal court to review it by", "2026-07-05"))
        with calendar.any_day():   # (an export's row, typed before dates were held to the calendar's)
            late = appeals.check({"claim": "k", "rule": "medicare", "denied": "9999-12-01"})
        self.assertEqual(appeals.due(late)["day"], "9999-12-31", "past the calendar's end: its last day, never an error")


class BillRules(unittest.TestCase):   # (claim appeals 3) a dispute of a provider's bill: its levels, the person's own days or none
    def test_what_a_dispute_refuses(self):
        D = {"of": "bill", "bill": 3}
        cases = [
            ({"of": "bill", "bill": 0}, appeals.SAY_BILL), ({"of": "bill", "bill": True}, appeals.SAY_BILL),
            ({"of": "bill", "bill": "3"}, appeals.SAY_BILL),
            ({**D, "claim": "k"}, appeals.BILL_NO_CLAIM), ({"claim": "k", "care": "after", "bill": 3}, appeals.CLAIM_NO_BILL),
            ({"of": ["bill"]}, appeals.OF_WORDS),
            ({**D, "rule": "aca"}, appeals.BILL_RULE_WORDS), ({**D, "rule": ["none"]}, appeals.BILL_RULE_WORDS),
            ({**D, "level": "internal"}, "Pick a level the rule you picked has."),
            ({**D, "care": "after"}, "The rule you picked has no choice of care."),
            ({**D, "denied": "3/3/2026"}, "Give the bill's date as a date (YYYY-MM-DD)."),
            ({**D, "denied": "2026-03-03", "filed": "2026-03-02"}, "The day it was sent is before the bill's date."),
            ({**D, "rule": "other", "days": {"file": 0}}, appeals.OWN_DAYS),
        ]
        for fields, said_ in cases:
            with self.subTest(fields=fields):
                with self.assertRaises(appeals.AppealError) as got:
                    appeals.check(fields)
                self.assertEqual(str(got.exception), said_)
                self.assertNotIsInstance(got.exception, appeals.NotHere)

    def test_what_a_dispute_keeps(self):
        self.assertEqual(appeals.check({"of": "bill", "bill": 3}),
                         {"of": "bill", "bill": 3, "rule": "none", "level": "provider", "status": "drafting", "care": None, "days": None,
                          "outcome": None, "denied": None, "filed": None, "decided": None, "prev": None, "amount": None, "ref": None,
                          "note": None})
        self.assertIsNone(appeals.check({"of": "bill"})["bill"], "an export's bill not brought")
        self.assertEqual(appeals.check({"of": "bill", "bill": 3, "rule": "other", "days": {"decide": 45}})["days"], {"file": None, "decide": 45})
        self.assertEqual(set(appeals.BILL_RULES), {"none", "other"})
        self.assertEqual(appeals.BILL_RULES["other"], {"provider": (appeals.OWN, appeals.OWN, "independent"),
                                                       "independent": (appeals.OWN, appeals.OWN, None)})
        self.assertEqual(appeals.RULES, RULES, "the claims' rules untouched")

    def test_a_disputes_dates(self):
        d = lambda **kw: appeals.check({"of": "bill", "bill": 3, "rule": "other", "days": {"file": 30, "decide": 45}, **kw})   # noqa: E731
        due = appeals.due
        self.assertEqual(due(d(denied="2026-03-03")), day("file", "2026-04-02", "File by", "30 days from the bill: your own days"))
        self.assertEqual(due(d(status="sent", filed="2026-04-02")),
                         day("decide", "2026-05-17", "Decision due by", "45 days from when you sent it: your own days"))
        self.assertEqual(due(d(status="decided", filed="2026-04-02", decided="2026-06-20", outcome="upheld")),
                         day("next", "2026-07-20", "Ask for an independent dispute review by", "30 days from the decision: your own days"))
        top = d(level="independent", status="decided", filed="2026-04-02", decided="2026-06-20", outcome="upheld")
        self.assertEqual((due(top), appeals.next_level(top)), (None, None))
        self.assertEqual(due(d(level="independent", denied="2026-06-20"))["why"], "30 days from the decision: your own days")
        n = lambda **kw: appeals.check({"of": "bill", "bill": 3, "rule": "none", **kw})   # noqa: E731
        up = n(status="decided", filed="2026-04-02", decided="2026-06-20", outcome="upheld")
        for x in (n(denied="2026-03-03"), n(status="sent", filed="2026-04-02"), up):
            self.assertIsNone(due(x), x)
        self.assertEqual(appeals.next_level(up), "independent")
        for w in (appeals.NEXT_LEAD["independent"], "30 days from the bill: your own days", "45 days from when you sent it: your own days",
                  "30 days from the decision: your own days"):
            self.assertNotRegex(w, JUDGING, "no word judges")


# ---------------------------------------------------------------- kept, found by key, in the records

LAKESIDE, PLAN = "Lakeside Clinic (fictional)", "Fictional Health Plan"


def claim(n, t, claim_id, status, owe, title="Office visit (fictional)", **more):
    """(event, details, costs row) of a fictional claim, ids n"""
    d = {"type": "claim", "claimId": claim_id, "status": status, "provider": LAKESIDE, "insurer": PLAN, "billed": 260.0, "owe": owe, **more}
    return ({"id": n, "t": t, "k": "claim", "title": title, "sub": f"{PLAN} · {LAKESIDE}"}, d,
            {"id": n, "d": t[:10], "ins": PLAN, "billed": 260.0, "paid": 260.0 - owe, "owe": owe, "status": status, "prov": LAKESIDE,
             "title": title})


def dataset(*claims, more=()):
    """A data.json of the claims given (claim()'s) and the events more [(event, details)]"""
    return {"built": "2026-06-01T00:00:00", "source": "fictional", "labs": [],
            "events": [e for e, _, _ in claims] + [e for e, _ in more],
            "details": {str(e["id"]): d for e, d, _ in claims} | {str(e["id"]): d for e, d in more},
            "costs": [c for _, _, c in claims]}


CLAIMS = (claim(1, "2026-03-01T12:00:00", "CL-1", "PROVIDER_DENIED", 0.0), claim(2, "2026-04-10T12:00:00", "CL-2", "PROCESSED", 52.0),
          claim(3, "2026-05-01T12:00:00", "CL-3", "Replaced", 40.0, replacedBy="CL-4"), claim(4, "2026-05-01T12:00:00", "CL-4", "PROCESSED", 40.0))
CLAIMS[2][0]["hidden"] = 1
VISIT = ({"id": 5, "t": "2026-03-01T09:00:00", "k": "visit", "title": "Office visit (fictional)", "sub": LAKESIDE},
         {"type": "visit", "provider": LAKESIDE})
LETTER = ({"id": 6, "t": "2026-03-20T09:00:00", "k": "document", "title": "Appeal letter (fictional)", "key": "fict:doc:letter"},
          {"type": "file", "url": "fict-letter.pdf"})
DOCS = tuple(({"id": 7 + i, "t": f"2026-03-2{i}T10:00:00", "k": "document", "title": f"Scan {i} (fictional)", "key": f"fict:doc:{name}"},
              {"type": "file", "url": f"fict-{name}.pdf"}) for i, name in enumerate(("plain", "other", "letter2", "plain2")))


def new_profile(name):
    pid = prof.create_profile(DB, name, owner_id=UID["robin"])
    DB.execute("INSERT INTO memberships(user_id, profile_id, role) VALUES(?, ?, 'editor'), (?, ?, 'viewer')", (UID["kim"], pid, UID["lee"], pid))
    return pid


def stored(pid, data):
    with dbm.transaction(DB):
        return records.store(DB, pid, data, "dataset")


def stored_with_files(pid, data, origin="dataset"):
    """data loaded as an import folder of its own (prof.import_dataset), each file its details name written beside it:
    documents the profile keeps, as an import's are; origin "build": as the setup build loads it"""
    folder = tempfile.mkdtemp(dir=TMP)
    for d in data["details"].values():
        if d.get("type") == "file":
            with open(os.path.join(folder, d["url"]), "wb") as f:
                f.write(b"%PDF-1.4 a fictional letter " + d["url"].encode())
    with open(os.path.join(folder, "data.json"), "w", encoding="utf-8") as f:
        json.dump(data, f)
    prof.import_dataset(DB, pid, folder, origin=origin)


def by_claim(pid):
    """{claimId, or the details' type ("visit", "file"): event id} of the profile's records as assembled"""
    data = records.assemble(DB, pid)
    out = {}
    for e in data["events"]:
        d = data["details"].get(str(e["id"])) or {}
        out.setdefault(d.get("claimId") or d.get("type"), e["id"])
    return out


def listed(pid):
    return json.loads(records.served(DB, pid)).get("appeals")


def added(pid, eid, who="kim", **kw):
    with dbm.transaction(DB):
        return appeals.add(DB, pid, WHO[who], appeals.check({"claim": appeals.claim_key(DB, pid, eid), "care": "after", **kw}))


class KeptCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.pid = new_profile("Cy Example (fictional)")
        stored_with_files(cls.pid, dataset(*CLAIMS, more=(VISIT, LETTER, *DOCS)))
        cls.ev = by_claim(cls.pid)

    def setUp(self):
        with dbm.transaction(DB):
            for (aid,) in DB.execute("SELECT id FROM claim_appeals").fetchall():
                for pid in (self.pid, PID2):
                    appeals.remove(DB, pid, aid)


class Kept(KeptCase):
    def test_listed_with_their_dates(self):
        aid = added(self.pid, self.ev["CL-2"], status="sent", filed="2026-04-02", amount=52, ref="AP-1", note="Fictional note 1673")
        got = listed(self.pid)
        self.assertEqual(len(got), 1)
        self.assertIsInstance(got[0].pop("at"), int)
        self.assertRegex(got[0].pop("rev"), r"^[0-9a-f]{20}$")
        self.assertEqual(got, [{"id": aid, "of": "claim", "rule": "aca", "level": "internal", "status": "sent", "care": "after", "days": None,
                                "outcome": None, "denied": None, "filed": "2026-04-02", "decided": None, "prev": None, "amount": 52.0,
                                "ref": "AP-1", "note": "Fictional note 1673", "claim": self.ev["CL-2"],
                                "due": {"what": "decide", "day": "2026-06-01", "lead": "Decision due by",
                                        "why": "60 days from when you sent it: the US plan rule you picked"},
                                "next_level": None, "by": "kim", "changed": None, "changed_by": None}])
        self.assertEqual(records.appeal_list(DB, self.pid), json.loads(records.served(DB, self.pid))["appeals"])

    def test_no_appeals_no_work(self):
        pid = new_profile("Di Example (fictional)")
        stored(pid, dataset(more=(VISIT,)))
        with mock.patch.object(edits, "marked_keys", side_effect=AssertionError("read")):   # weakened: a tripwire, not a stand-in: any call fails the test, so a profile with no appeals is seen to read no record's keys
            data = records.assemble(DB, pid)
        self.assertIsNotNone(data)
        self.assertNotIn("appeals", data)
        said = []
        DB.set_trace_callback(said.append)
        try:
            appeals.annotate(DB, pid, data)
        finally:
            DB.set_trace_callback(None)
        self.assertEqual(len(said), 1, said)
        self.assertRegex(said[0], r"^SELECT .* FROM claim_appeals WHERE profile_id")
        self.assertNotIn("appeals", data)
        self.assertEqual(records.appeal_list(DB, pid), [])

    def test_undo_and_reimport_keep_it(self):
        pid = new_profile("Eli Example (fictional)")
        cl9 = dataset(claim(1, "2026-02-01T12:00:00", "CL-9", "PROVIDER_DENIED", 0.0))
        a = stored(pid, cl9)
        old = by_claim(pid)["CL-9"]
        added(pid, old, denied="2026-02-05")
        before = listed(pid)[0]
        self.assertEqual(before["claim"], old)
        robin = login("robin")
        r = robin.post(f"/api/profiles/{pid}/imports/{a}/undo", headers=H)
        self.assertEqual(r.status_code, 200, r.text)
        gone = listed(pid)[0]
        self.assertIsNone(gone["claim"], "while undone, no claim in the records has its key")
        self.assertEqual(gone["due"], before["due"])
        stored(pid, cl9)
        new = by_claim(pid)["CL-9"]
        self.assertNotEqual(new, old)
        self.assertEqual(listed(pid)[0]["claim"], new, "found again by its key")

    def test_a_rebuild_that_renames_its_claim_moves_it(self):
        """The setup build redone with the claim's title changed at the same minute: its corrections follow it to its
        new content key (edits.follow_rebuild), and so does its appeal."""
        pid = new_profile("Hal Example (fictional)")
        stored_with_files(pid, dataset(claim(1, "2026-02-01T12:00:00", "CL-8", "PROVIDER_DENIED", 0.0)), "build")
        was = by_claim(pid)["CL-8"]
        added(pid, was, denied="2026-02-05")
        self.assertEqual(listed(pid)[0]["claim"], was)
        stored_with_files(pid, dataset(claim(1, "2026-02-01T12:00:00", "CL-8", "PROVIDER_DENIED", 0.0, title="Office visit, renamed (fictional)")),
                          "build")
        now = by_claim(pid)["CL-8"]
        self.assertNotEqual(now, was)
        self.assertEqual(listed(pid)[0]["claim"], now, "found again by its new key")
        (body,) = [b for _, b in appeals._rows(DB, pid)]
        self.assertEqual(body["claim"], edits.content_key("claim", "2026-02-01T12:00:00", "Office visit, renamed (fictional)"))

    def test_a_rekey_of_its_claim_moves_it(self):
        """A record saved before #1022 keyed again at start-up (records.rekey_stamped): its appeal follows it."""
        pid = new_profile("Ida Example (fictional)")
        old, new = "fhir:http://a.example/fhir#req-9|Claim/c-9", "fhir:Claim/c-9"
        c = claim(1, "2026-02-01T12:00:00", "CL-7", "PROVIDER_DENIED", 0.0)
        c[0]["key"] = old
        stored_with_files(pid, dataset(c))
        added(pid, by_claim(pid)["CL-7"], denied="2026-02-05")
        dbm.meta_set(DB, records.STAMPED_KEYS, "1")
        self.assertGreater(records.rekey_stamped(DB), 0)
        self.assertEqual([b["claim"] for _, b in appeals._rows(DB, pid)], [new])
        self.assertEqual(listed(pid)[0]["claim"], by_claim(pid)["CL-7"])

    def test_a_replaced_claim_is_followed_or_said(self):
        added(self.pid, self.ev["CL-3"])
        got = listed(self.pid)[0]
        self.assertEqual((got["claim"], got.get("followed"), got.get("replaced")), (self.ev["CL-4"], True, None))
        pid = new_profile("Flo Example (fictional)")
        stored(pid, dataset(CLAIMS[2]))
        only = by_claim(pid)["CL-3"]
        added(pid, only)
        got = listed(pid)[0]
        self.assertEqual((got["claim"], got.get("followed"), got.get("replaced")), (only, None, True))

    def test_appeals_alone_make_records(self):
        pid = new_profile("Gus Example (fictional)")
        self.assertIsNone(records.assemble(DB, pid))
        with dbm.transaction(DB):
            appeals.add(DB, pid, WHO["kim"], appeals.check({"claim": "fict:gone", "care": "after"}))
        data = records.assemble(DB, pid)
        self.assertIsNotNone(data)
        self.assertEqual(data["events"], [])
        self.assertIsNone(data["appeals"][0]["claim"])

    def test_encrypted_and_in_no_share_link(self):
        added(self.pid, self.ev["CL-2"], status="sent", filed="2026-04-02", amount=52, ref="AP-1", note="Fictional note 1673")
        for (body,) in DB.execute("SELECT body FROM claim_appeals"):
            self.assertNotIn("Fictional note 1673", body)
            self.assertNotIn("AP-1", body)
        DB.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        with open(os.path.join(TMP, "sanguity.db"), "rb") as f:
            raw = f.read()
        self.assertNotIn(b"Fictional note 1673", raw)
        robin = login("robin")
        r = robin.post(f"/api/profiles/{self.pid}/links", json={"sections": list(share_links.SECTION_IDS)}, headers=H)
        self.assertEqual(r.status_code, 200, r.text)
        token = r.json()["path"].split("#", 1)[1]
        r = TestClient(main.app, base_url="http://testserver").post("/api/share/view", json={"token": token}, headers=H)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertNotIn('"appeals"', r.text)
        self.assertNotIn("Fictional note 1673", r.text)
        self.assertNotIn("AP-1", r.text)

    def test_a_choice_is_kept_and_a_change_keeps_it(self):   # (claim appeals 2) each person's own feed choice, in the body
        aid = added(self.pid, self.ev["CL-2"], status="sent", filed="2026-04-02")
        rev = listed(self.pid)[0]["rev"]
        with dbm.transaction(DB):
            self.assertTrue(appeals.set_show(DB, self.pid, WHO["lee"], aid, True))
        got = listed(self.pid)[0]
        self.assertEqual(got["show_for"], [{"id": UID["lee"], "name": "lee"}])
        self.assertNotEqual(got["rev"], rev, "a choice rewrites the body: its version moves")
        self.assertIsNone(got["changed_by"], "a choice is no change of the appeal")
        rev = got["rev"]
        with dbm.transaction(DB):
            self.assertFalse(appeals.set_show(DB, self.pid, WHO["lee"], aid, True), "so already: nothing written")
        self.assertEqual(listed(self.pid)[0]["rev"], rev)
        with dbm.transaction(DB):
            appeals.change(DB, self.pid, WHO["kim"], aid, appeals.check({"claim": appeals.get(DB, self.pid, aid)["claim"], "care": "after",
                                                                         "status": "sent", "filed": "2026-04-02", "note": "n"}))
        self.assertEqual(listed(self.pid)[0]["show_for"], [{"id": UID["lee"], "name": "lee"}], "another's change keeps it")
        self.assertEqual([x.get("show_for") for x in appeals.for_export(DB, self.pid)], [None], "never exported")
        self.assertNotIn("show_for", appeals.from_export({**appeals.for_export(DB, self.pid)[0], "show_for": [{"id": 1, "name": "x"}]}))
        with dbm.transaction(DB):
            self.assertTrue(appeals.set_show(DB, self.pid, WHO["lee"], aid, False))
        self.assertNotIn("show_for", listed(self.pid)[0])
        with dbm.transaction(DB), self.assertRaises(appeals.NotHere):
            appeals.set_show(DB, self.pid, WHO["lee"], 10 ** 6, True)

    def test_who_each_claim_was_from(self):   # (claim appeals 2) the feed's words name it as the page does
        a = added(self.pid, self.ev["CL-2"], status="sent", filed="2026-04-02")
        with dbm.transaction(DB):
            appeals.add(DB, self.pid, WHO["kim"], appeals.check({"claim": "fict:nothing", "care": "after"}))
        self.assertEqual(appeals.claim_providers(records.assemble(DB, self.pid)), {a: LAKESIDE})
        self.assertEqual(records.appeal_providers(DB, self.pid), {a: LAKESIDE})

    def test_a_dispute_finds_its_bill(self):   # (claim appeals 3) by the bill's id; a removed bill's dispute stays listed
        made = []
        try:
            with dbm.transaction(DB):
                b1 = costplan.save_bill(DB, self.pid, WHO["kim"], costplan.check_bill({"service": "2026-03-01", "provider": LAKESIDE, "amount": 85}))
            made.append(b1)
            with dbm.transaction(DB):
                d = appeals.add(DB, self.pid, WHO["kim"], appeals.check({"of": "bill", "bill": b1, "rule": "other", "days": {"decide": 45},
                                                                         "status": "sent", "filed": "2026-04-02", "note": NOTE}))
            x = next(a for a in listed(self.pid) if a["id"] == d)
            self.assertEqual((x["of"], x["bill"], x["claim"], "billGone" in x, x["due"]["day"]), ("bill", b1, None, False, "2026-05-17"))
            self.assertEqual(appeals.claim_providers(records.assemble(DB, self.pid))[d], LAKESIDE)
            raw = DB.execute("SELECT body FROM claim_appeals WHERE id=?", (d,)).fetchone()[0]
            for w in (NOTE, "Lakeside"):
                self.assertNotIn(w.encode(), raw if isinstance(raw, bytes) else raw.encode(), w)
            with dbm.transaction(DB):
                costplan.drop_bill(DB, self.pid, b1)
            x = next(a for a in listed(self.pid) if a["id"] == d)
            self.assertEqual((x["bill"], x.get("billGone"), x["due"]["day"]), (None, True, "2026-05-17"))
            self.assertNotIn(d, appeals.claim_providers(records.assemble(DB, self.pid)))
            with dbm.transaction(DB):
                b2 = costplan.save_bill(DB, self.pid, WHO["kim"], costplan.check_bill({"service": "2026-03-01", "provider": LAKESIDE, "amount": 85}))
            made.append(b2)
            self.assertNotEqual(b2, b1, "a removed bill's id is never another's (AUTOINCREMENT)")
            self.assertTrue(next(a for a in listed(self.pid) if a["id"] == d).get("billGone"))
            kept = appeals.get(DB, self.pid, d)
            appeals.check_prev(DB, self.pid, {**kept, "prev": d}, None)
            with self.assertRaises(appeals.AppealError) as got:
                appeals.check_prev(DB, self.pid, {**kept, "bill": b1 + 1, "prev": d}, None)
            self.assertEqual(str(got.exception), appeals.NO_PREV_BILL)
            with self.assertRaises(appeals.AppealError) as got:
                appeals.check_prev(DB, self.pid, {**appeals.check({"claim": "fict:CL-1", "care": "after"}), "prev": d}, None)
            self.assertEqual(str(got.exception), "The appeal before this one is of another claim.")
            for bid in (b1, True, 0, 2 ** 63):
                with self.assertRaises(appeals.NotHere) as got:
                    appeals.bill_here(DB, self.pid, bid)
                self.assertEqual(str(got.exception), appeals.NO_BILL, bid)
        finally:
            with dbm.transaction(DB):
                for bid in made:
                    costplan.drop_bill(DB, self.pid, bid)


# ---------------------------------------------------------------- the routes

NOTE = "Fictional note 1673"
FIRST = {"care": "after", "denied": "2026-03-03", "amount": "260", "ref": "AP-1", "note": NOTE}


class RouteCase(KeptCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.c = {n: login(n) for n in PW}
        cls.c[None] = TestClient(main.app, base_url="http://testserver")
        if not getattr(RouteCase, "theirs", None):   # PID2's claim, once
            stored(PID2, dataset(claim(1, "2026-03-01T12:00:00", "CL-Z", "PROVIDER_DENIED", 0.0)))
            RouteCase.theirs = by_claim(PID2)["CL-Z"]

    def setUp(self):
        super().setUp()
        DB.execute("DELETE FROM activity WHERE profile_id=? AND action='edit'", (self.pid,))

    def at(self, who, method, path="", pid=None, **kw):
        return self.c[who].request(method, f"/api/profiles/{pid or self.pid}/appeals{path}", headers=H, **kw)

    def made(self, who="kim", claim_id="CL-1", **kw):
        r = self.at(who, "POST", json={"claim": self.ev[claim_id], **FIRST, **kw})
        self.assertEqual(r.status_code, 201, r.text)
        return r.json()["id"]

    def one(self, aid):
        return next(a for a in self.at("lee", "GET").json()["appeals"] if a["id"] == aid)

    def log(self):
        return [e["detail"] for e in activity._rows(DB, "profile_id=? AND action='edit'", (self.pid,), None, 500)][::-1]

    def theirs_appeal(self):
        with dbm.transaction(DB):
            return appeals.add(DB, PID2, WHO["zed"], appeals.check({"claim": appeals.claim_key(DB, PID2, self.theirs), "care": "after"}))


class Routes(RouteCase):
    def test_add_change_remove(self):
        r = self.at("kim", "POST", json={"claim": self.ev["CL-1"], **FIRST})
        self.assertEqual(r.status_code, 201, r.text)
        j = r.json()
        aid = j["id"]
        self.assertEqual([(a["id"], a["claim"]) for a in j["records"]["appeals"]], [(aid, self.ev["CL-1"])])
        self.assertTrue(r.headers.get("X-Records-Rev"))
        r = self.at("lee", "GET")
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json(), {"appeals": json.loads(records.served(DB, self.pid))["appeals"]})
        rev = r.json()["appeals"][0]["rev"]
        r = self.at("kim", "PUT", f"/{aid}", json={**FIRST, "status": "sent", "filed": "2026-04-02", "was": rev})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["id"], aid)
        self.assertEqual(self.one(aid)["due"]["day"], "2026-06-01")
        self.assertEqual(self.one(aid)["changed_by"], "kim")
        r = self.at("kim", "DELETE", f"/{aid}")
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["removed"], {"of": "claim", "rule": "aca", "level": "internal", "status": "sent", "care": "after",
                                               "days": None, "outcome": None, "denied": "2026-03-03", "filed": "2026-04-02",
                                               "decided": None, "prev": None, "amount": 260.0, "ref": "AP-1", "note": NOTE})
        self.assertEqual(r.json()["links"], [])
        self.assertEqual(self.at("lee", "GET").json(), {"appeals": []})

    def test_a_claim_sent_with_no_rule_is_us_plan(self):   # (claim appeals 3: the route's rule may be null, a dispute's decided after its bill's check)
        aid = self.made(rule=None)
        self.assertEqual(appeals.get(DB, self.pid, aid)["rule"], "aca")
        r = self.at("kim", "PUT", f"/{aid}", json={**FIRST, "rule": None, "status": "sent", "filed": "2026-04-02", "was": self.one(aid)["rev"]})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(appeals.get(DB, self.pid, aid)["rule"], "aca")

    def test_logged_as_a_costs_edit_without_words(self):
        aid = self.made()
        self.at("kim", "PUT", f"/{aid}", json={**FIRST, "status": "sent", "filed": "2026-04-02", "was": self.one(aid)["rev"]})
        self.at("kim", "DELETE", f"/{aid}")
        got = self.log()
        self.assertEqual(got, [{"action": "cost", "of": "appeal", "change": c} for c in ("add", "change", "remove")])
        for w in (NOTE, "AP-1", "260", "Lakeside", "2026-03-03"):
            self.assertNotIn(w, json.dumps(got), w)

    def test_a_stale_change_is_refused(self):
        aid = self.made()
        for was in ({"was": "0" * 20}, {}):
            r = self.at("kim", "PUT", f"/{aid}", json={**FIRST, "status": "sent", "filed": "2026-04-02", **was})
            self.assertEqual((r.status_code, r.json()["detail"]), (409, stale.CHANGED), was)
        self.assertEqual(self.one(aid)["status"], "drafting")

    def test_roles(self):
        aid = self.made()
        rev = self.one(aid)["rev"]
        editor = "This needs the editor role on this profile."
        for method, path, body in (("POST", "", {"claim": self.ev["CL-1"], **FIRST}), ("PUT", f"/{aid}", {**FIRST, "was": rev}),
                                   ("DELETE", f"/{aid}", None)):
            r = self.at("lee", method, path, json=body)
            self.assertEqual((r.status_code, r.json()["detail"]), (403, editor), method)
            r = self.at("zed", method, path, json=body)
            self.assertEqual((r.status_code, r.json()["detail"]), (404, "No such profile."), method)
            self.assertEqual(self.at(None, method, path, json=body).status_code, 401, method)
        self.assertEqual(self.at("lee", "GET").status_code, 200)
        r = self.at("zed", "GET")
        self.assertEqual((r.status_code, r.json()["detail"]), (404, "No such profile."))
        self.assertEqual(self.at(None, "GET").status_code, 401)
        self.assertEqual([a["id"] for a in self.at("lee", "GET").json()["appeals"]], [aid], "nothing changed")
        self.assertEqual(self.one(aid)["rev"], rev)

    def test_the_claim_is_this_profiles(self):
        r = self.at("kim", "POST", json=FIRST)
        self.assertEqual((r.status_code, r.json()["detail"]), (400, appeals.SAY_CLAIM))
        for eid in (self.ev["visit"], self.ev["file"], self.theirs, 2 ** 70, 10 ** 9):
            r = self.at("kim", "POST", json={**FIRST, "claim": eid})
            self.assertEqual((r.status_code, r.json()["detail"]), (404, appeals.NO_CLAIM), eid)
        self.assertEqual(self.at("kim", "POST", json={**FIRST, "claim": "1"}).status_code, 422)
        theirs = self.theirs_appeal()
        for aid in (10 ** 9, theirs, 2 ** 70, 0):
            for method, body in (("PUT", {**FIRST, "was": stale.NONE}), ("DELETE", None)):
                r = self.at("kim", method, f"/{aid}", json=body)
                self.assertEqual((r.status_code, r.json()["detail"]), (404, appeals.NO_APPEAL), (method, aid))
        self.assertIsNotNone(appeals.get(DB, PID2, theirs), "another profile's appeal untouched")
        aid = self.made()
        r = self.at("kim", "PUT", f"/{aid}", json={**FIRST, "claim": self.ev["CL-2"], "was": self.one(aid)["rev"]})
        self.assertEqual(r.status_code, 422, "a change never moves it to another claim")
        self.assertEqual(self.one(aid)["claim"], self.ev["CL-1"])

    def test_the_level_before(self):
        a = self.made(status="decided", filed="2026-04-02", decided="2026-06-20", outcome="upheld")
        r = self.at("kim", "POST", json={"claim": self.ev["CL-1"], "care": "after", "level": "external", "denied": "2026-06-20", "prev": a})
        self.assertEqual(r.status_code, 201, r.text)
        bid = r.json()["id"]
        self.assertEqual(self.one(bid)["prev"], a)
        body = {"care": "after", "level": "external", "denied": "2026-06-20"}
        put = lambda prev: self.at("kim", "PUT", f"/{bid}", json={**body, "prev": prev, "was": self.one(bid)["rev"]})   # noqa: E731
        r = put(bid)
        self.assertEqual((r.status_code, r.json()["detail"]), (400, "An appeal can't come before itself."))
        for gone in (999999, 2 ** 70):
            r = put(gone)
            self.assertEqual((r.status_code, r.json()["detail"]), (404, appeals.NO_PREV), gone)
        for bad in (0, -1):
            r = put(bad)
            self.assertEqual((r.status_code, r.json()["detail"]), (400, appeals.NO_PREV), bad)
        c = self.made(claim_id="CL-2")
        r = put(c)
        self.assertEqual((r.status_code, r.json()["detail"]), (400, "The appeal before this one is of another claim."))
        r = put(self.theirs_appeal())
        self.assertEqual((r.status_code, r.json()["detail"]), (404, appeals.NO_PREV))
        r = self.at("kim", "POST", json={"claim": self.ev["CL-2"], "care": "after", "prev": a})
        self.assertEqual((r.status_code, r.json()["detail"]), (400, "The appeal before this one is of another claim."))
        self.assertEqual(self.at("kim", "DELETE", f"/{a}").status_code, 200)
        self.assertIsNone(self.one(bid)["prev"], "the level before removed: listed as none")

    def test_at_most_500(self):
        key = appeals.claim_key(DB, self.pid, self.ev["CL-1"])
        with dbm.transaction(DB):
            for _ in range(appeals.MOST):
                appeals.add(DB, self.pid, WHO["kim"], appeals.check({"claim": key, "care": "after"}))
        r = self.at("kim", "POST", json={"claim": self.ev["CL-1"], **FIRST})
        self.assertEqual((r.status_code, r.json()["detail"]), (400, appeals.MOST_SAID))
        self.assertEqual(appeals.count(DB, self.pid), appeals.MOST)


# ---------------------------------------------------------------- documents: Kind Appeal, an appeal as a linked record

def kind(pid, key):
    r = doccat.row(DB, pid, key)
    return r and r["body"].get("kind")


def doc_id(pid, key):
    """The document id the listing gives the document of the record key"""
    data = records.assemble(DB, pid)
    eid = next(e["id"] for e in data["events"] if e.get("key") == key)
    return next(d["doc"] for d in documents.listing(DB, pid)["docs"] if eid in d["events"])


class Docs(RouteCase):
    def setUp(self):
        super().setUp()
        DB.execute("DELETE FROM doc_catalog WHERE profile_id=?", (self.pid,))
        DB.execute("DELETE FROM doc_links WHERE profile_id=?", (self.pid,))
        DB.execute("DELETE FROM followups WHERE profile_id=?", (self.pid,))

    def test_linking_sets_kind_appeal_once(self):
        aid = self.made()
        ref = doccat.ref_of(DB, self.pid, {"type": "appeal", "id": aid})
        with dbm.transaction(DB):
            doccat.put(DB, self.pid, "fict:doc:other", doccat.clean({"kind": "other"}, ()), UID["kim"])
            doccat.put(DB, self.pid, "fict:doc:letter2", doccat.clean({"kind": "letter"}, ()), UID["kim"])
            for key in ("fict:doc:plain", "fict:doc:other", "fict:doc:letter2"):
                doccat.link(DB, self.pid, key, ref, UID["kim"], made=False)
        self.assertEqual([kind(self.pid, k) for k in ("fict:doc:plain", "fict:doc:other", "fict:doc:letter2")],
                         ["appeal", "appeal", "letter"], "none or Other: Appeal; a Kind a person set stays")
        with dbm.transaction(DB):
            doccat.unlink(DB, self.pid, "fict:doc:plain", doccat.rec_hash(DB, ref), None, UID["kim"])
        self.assertEqual(kind(self.pid, "fict:doc:plain"), "appeal", "unlinked: its Kind stays")
        with dbm.transaction(DB):
            fid = followups.add(DB, self.pid, WHO["kim"], {"text": "Call the plan (fictional)", "done": False})
            doccat.link(DB, self.pid, "fict:doc:plain2", {"type": "followup", "id": fid}, UID["kim"], made=False)
        self.assertIsNone(doccat.row(DB, self.pid, "fict:doc:plain2"), "a link to another record writes no catalogue row")

    def test_ref_of_and_remove(self):
        aid = self.made()
        self.assertEqual(doccat.ref_of(DB, self.pid, {"type": "appeal", "id": aid}), {"type": "appeal", "id": aid})
        with self.assertRaises(doccat.NotFound):
            doccat.ref_of(DB, self.pid, {"type": "appeal", "id": self.theirs_appeal()})
        with dbm.transaction(DB):
            doccat.link(DB, self.pid, "fict:doc:letter", {"type": "appeal", "id": aid}, UID["kim"], made=False)
        self.assertEqual(doccat.links_to(DB, self.pid, {"type": "appeal", "id": aid}), [{"doc": doc_id(self.pid, "fict:doc:letter")}])
        with dbm.transaction(DB):
            appeals.remove(DB, self.pid, aid)
        self.assertEqual(doccat.links_to(DB, self.pid, {"type": "appeal", "id": aid}), [])
        self.assertEqual(kind(self.pid, "fict:doc:letter"), "appeal", "the document and its Kind stay")
        self.assertEqual(doccat.REC_WORDS, "A record is an event, a bill, a plan year, a follow-up, a records request, a medication of "
                                           "your own, a journal entry or an appeal.")
        kinds = list(documents.KINDS)
        self.assertEqual(kinds[kinds.index("insurance") + 1], "appeal")
        self.assertEqual(documents.KINDS["appeal"], "Appeal")

    def test_an_appeals_link_is_listed_and_gone_with_it(self):
        aid = self.made()
        with dbm.transaction(DB):
            doccat.link(DB, self.pid, "fict:doc:letter", {"type": "appeal", "id": aid}, UID["kim"], made=False)
        links = lambda: next(d["links"] for d in documents.listing(DB, self.pid)["docs"] if d["doc"] == doc_id(self.pid, "fict:doc:letter"))   # noqa: E731
        self.assertIn(("appeal", aid, None), [(x["type"], x.get("id"), x.get("gone")) for x in links()])
        DB.execute("DELETE FROM claim_appeals WHERE id=?", (aid,))   # (gone some other way than its Remove: the link left)
        records._bump(DB, self.pid)
        self.assertIn(("appeal", aid, True), [(x["type"], x.get("id"), x.get("gone")) for x in links()])

    def test_remove_and_undo_keep_the_letters(self):
        aid = self.made()
        doc = doc_id(self.pid, "fict:doc:letter")
        with dbm.transaction(DB):
            doccat.link(DB, self.pid, "fict:doc:letter", {"type": "appeal", "id": aid}, UID["kim"], made=False)
        self.assertEqual(kind(self.pid, "fict:doc:letter"), "appeal")
        r = self.at("kim", "DELETE", f"/{aid}")
        self.assertEqual(r.status_code, 200, r.text)
        removed, links = r.json()["removed"], r.json()["links"]
        self.assertEqual(links, [{"doc": doc}])
        self.assertFalse(any(x["type"] == "appeal" for d in documents.listing(DB, self.pid)["docs"] for x in d["links"]))
        r = self.at("kim", "POST", json={**removed, "claim": self.ev["CL-1"], "links": links})
        self.assertEqual(r.status_code, 201, r.text)
        new = r.json()["id"]
        self.assertNotEqual(new, aid)
        got = next(d["links"] for d in documents.listing(DB, self.pid)["docs"] if d["doc"] == doc)
        self.assertIn({"type": "appeal", "id": new}, [{"type": x["type"], "id": x.get("id")} for x in got])
        self.assertEqual(kind(self.pid, "fict:doc:letter"), "appeal", "its Kind throughout")
        self.assertEqual(self.one(new)["note"], NOTE, "the Undo's body is what was removed")


    def test_undo_keeps_the_level_after_it_linked(self):
        """A first level removed and put back: the second level names it as the one before again, though its id is new, and
        its decided date stays out of the calendar feed; another claim's appeal, or one not removed, is never named."""
        decided = {"status": "decided", "filed": "2026-04-02", "decided": "2026-06-20", "outcome": "upheld"}
        a = self.made(**decided)
        b = self.made(level="external", denied="2026-06-20", prev=a)
        was, before = self.one(b), DB.execute("SELECT changed_name, changed FROM claim_appeals WHERE id=?", (b,)).fetchone()
        self.assertEqual(was["prev"], a)
        removed = self.at("kim", "DELETE", f"/{a}").json()["removed"]
        self.assertIsNone(self.one(b)["prev"])
        post = lambda again, claim="CL-1": self.at("kim", "POST", json={**removed, "claim": self.ev[claim], "links": [], "again": again})   # noqa: E731
        self.assertEqual(post(a, "CL-2").status_code, 201)
        self.assertIsNone(self.one(b)["prev"], "of another claim: not the one before")
        r = post(a)
        self.assertEqual(r.status_code, 201, r.text)
        self.assertEqual(self.one(b)["prev"], r.json()["id"])
        self.assertEqual(tuple(DB.execute("SELECT changed_name, changed FROM claim_appeals WHERE id=?", (b,)).fetchone()), tuple(before))
        for odd in (r.json()["id"], 2 ** 70, 0, -1, 999999):   # one still here, or never one: nothing moves
            self.assertEqual(post(odd).status_code, 201, odd)
            self.assertEqual(self.one(b)["prev"], r.json()["id"])
        self.assertEqual(post("1").status_code, 422)
        self.assertEqual(self.at("lee", "POST", json={**removed, "claim": self.ev["CL-1"], "again": a}).status_code, 403)


# ---------------------------------------------------------------- the insurance card's Appeal rules

class Cards(RouteCase):
    def setUp(self):
        super().setUp()
        DB.execute("DELETE FROM insurance_plans WHERE profile_id=?", (self.pid,))

    def test_the_cards_appeal_rules(self):
        self.assertEqual(insurance.check({"name": "Fictional Senior Plan", "appeals": "medicare"})["appeals"], "medicare")
        for none in ("", None):
            self.assertEqual(insurance.check({"name": "Fictional Senior Plan", "appeals": none})["appeals"], "")
        self.assertEqual(insurance.check({"name": "Fictional Senior Plan"})["appeals"], "")
        with self.assertRaises(insurance.InsuranceError) as r:
            insurance.check({"name": "Fictional Senior Plan", "appeals": "hipaa"})
        self.assertEqual(str(r.exception), "That isn't a rule for appeals this knows.")
        with self.assertRaises(insurance.InsuranceError):
            insurance.check({"name": "Fictional Senior Plan", "appeals": "other"})   # your own days are an appeal's, not a card's
        self.assertEqual(list(insurance.APPEAL_RULES), ["aca", "medicare", "ma", "partd"])
        self.assertLessEqual(set(insurance.APPEAL_RULES), set(appeals.RULES))
        before = {"name": "Fictional Older Plan", "member": "", "group": "", "phones": []}   # kept before #1673: no "appeals"
        DB.execute("INSERT INTO insurance_plans(profile_id, body, created_by, created_name, created) VALUES(?, ?, NULL, 'kim', 1)",
                   (self.pid, crypto.enc(json.dumps(before))))
        plan = insurance.listing(DB, self.pid)[0]
        self.assertEqual(plan["appeals"], "")
        self.assertNotIn("appeals", insurance.FIELDS)
        self.assertNotIn("appeals", insurance.shared({**plan, "appeals": "ma"}), "a share link never sends it")

    def test_kept_through_the_routes_and_an_export(self):
        r = self.c["kim"].post(f"/api/profiles/{self.pid}/insurance", json={"name": "Fictional Senior Plan", "appeals": "ma"}, headers=H)
        self.assertEqual(r.status_code, 201, r.text)
        iid = r.json()["id"]
        plan = next(p for p in r.json()["plans"] if p["id"] == iid)
        self.assertEqual(plan["appeals"], "ma")
        r = self.c["kim"].put(f"/api/profiles/{self.pid}/insurance/{iid}",
                              json={"name": "Fictional Senior Plan", "appeals": "partd", "was": plan["rev"]}, headers=H)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(insurance.get(DB, self.pid, iid)["appeals"], "partd")
        r = self.c["kim"].put(f"/api/profiles/{self.pid}/insurance/{iid}",
                              json={"name": "Fictional Senior Plan", "appeals": "hipaa", "was": insurance.get(DB, self.pid, iid)["rev"]}, headers=H)
        self.assertEqual((r.status_code, r.json()["detail"]), (400, "That isn't a rule for appeals this knows."))
        blob = self.c["robin"].get(f"/api/profiles/{self.pid}/export", headers=H).content
        new = new_profile("Lou Example (fictional)")
        export.import_archive(DB, new, io.BytesIO(blob))
        self.assertEqual([(p["name"], p["appeals"]) for p in insurance.listing(DB, new)], [("Fictional Senior Plan", "partd")])

    def test_a_change_that_doesnt_send_them_keeps_them(self):
        """A page from before Appeal rules (an older cached one) changes the card without the field: the card's rules
        stay as they are. Sent empty, they're cleared."""
        r = self.c["kim"].post(f"/api/profiles/{self.pid}/insurance", json={"name": "Fictional Senior Plan", "appeals": "ma"}, headers=H)
        self.assertEqual(r.status_code, 201, r.text)
        iid = r.json()["id"]
        put = lambda body: self.c["kim"].put(f"/api/profiles/{self.pid}/insurance/{iid}", headers=H,   # noqa: E731
                                             json={**body, "was": insurance.get(DB, self.pid, iid)["rev"]})
        r = put({"name": "Fictional Senior Plan", "member": "M-2"})
        self.assertEqual(r.status_code, 200, r.text)
        plan = insurance.get(DB, self.pid, iid)
        self.assertEqual((plan["member"], plan["appeals"]), ("M-2", "ma"), "left out: kept")
        for empty in ("", None):
            r = put({"name": "Fictional Senior Plan", "appeals": "partd"})
            self.assertEqual((r.status_code, insurance.get(DB, self.pid, iid)["appeals"]), (200, "partd"))
            r = put({"name": "Fictional Senior Plan", "member": "M-3", "appeals": empty})
            self.assertEqual(r.status_code, 200, r.text)
            plan = insurance.get(DB, self.pid, iid)
            self.assertEqual((plan["member"], plan["appeals"]), ("M-3", ""), f"sent as {empty!r}: cleared")
        r = self.c["kim"].put(f"/api/profiles/{self.pid}/insurance/{iid + 1000}", headers=H, json={"name": "Fictional Senior Plan"})
        self.assertEqual((r.status_code, r.json()["detail"]), (404, "That plan isn't here any more."))


# ---------------------------------------------------------------- counts

class Counts(RouteCase):
    def test_the_diagnostic_counts_them(self):
        self.made(status="sent", filed="2026-04-02")
        self.made(claim_id="CL-2")
        s = {**dict(DB.execute("SELECT * FROM users WHERE username='robin'").fetchone()), "sid": None, "idp_mfa": 0}
        report = diagnostic.build(DB, s)
        self.assertEqual(sum(1 for x in report["profiles"] if x.get("appeals") == 2), 1, "this profile's two, counted")
        text = json.dumps(report)
        for w in (NOTE, "AP-1", "Lakeside"):
            self.assertNotIn(w, text, w)


def bill_of(pid, provider, service, amount, who="kim"):
    with dbm.transaction(DB):
        return costplan.save_bill(DB, pid, WHO[who], costplan.check_bill({"service": service, "provider": provider, "amount": amount}))


def no_bills(pid):
    with dbm.transaction(DB):
        for x in costplan.bills(DB, pid):
            costplan.drop_bill(DB, pid, x["id"])


class Disputes(RouteCase):   # (claim appeals 3) a dispute of one of the profile's bills
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.their_bill = bill_of(PID2, "Elsewhere (fictional)", "2026-03-01", 10, "zed")

    def setUp(self):
        super().setUp()
        no_bills(self.pid)
        self.b1 = bill_of(self.pid, LAKESIDE, "2026-03-01", 85)
        self.b2 = bill_of(self.pid, "Harbor Imaging (fictional)", "2026-04-10", 200)

    def dispute(self, who="kim", bill=None, **kw):
        r = self.at(who, "POST", json={"of": "bill", "bill": bill or self.b1, **kw})
        self.assertEqual(r.status_code, 201, r.text)
        return r.json()["id"]

    def refused(self, body, who="kim"):
        r = self.at(who, "POST", json=body)
        return r.status_code, r.json().get("detail")

    def test_add_change_remove_and_undo(self):
        r = self.at("kim", "POST", json={"of": "bill", "bill": self.b1, "rule": "other", "days": {"decide": 45}, "status": "sent",
                                         "denied": "2026-03-01", "filed": "2026-04-02", "amount": 85, "ref": "PR-1", "note": NOTE})
        self.assertEqual(r.status_code, 201, r.text)
        self.assertTrue(r.headers.get("X-Records-Rev"))
        d = r.json()["id"]
        self.assertEqual(self.one(d)["bill"], self.b1)
        r = self.at("kim", "PUT", f"/{d}", json={"rule": "none", "status": "drafting", "was": self.one(d)["rev"]})
        self.assertEqual(r.status_code, 200, r.text)
        x = self.one(d)
        self.assertEqual((x["of"], x["bill"], x["rule"], x["due"]), ("bill", self.b1, "none", None))
        r = self.at("kim", "DELETE", f"/{d}")
        self.assertEqual(r.status_code, 200, r.text)
        removed = r.json()["removed"]
        self.assertEqual(removed, {"of": "bill", "bill": self.b1, "rule": "none", "level": "provider", "status": "drafting", "care": None,
                                   "days": None, "outcome": None, "denied": None, "filed": None, "decided": None, "prev": None,
                                   "amount": None, "ref": None, "note": None})
        back = self.at("kim", "POST", json={**removed, "links": []})
        self.assertEqual(back.status_code, 201, back.text)
        self.assertEqual(self.one(back.json()["id"])["bill"], self.b1)
        got = self.log()
        self.assertEqual(got, [{"action": "cost", "of": "dispute", "change": c} for c in ("add", "change", "remove", "add")])
        for w in (NOTE, "PR-1", "85", "Lakeside", str(self.b1)):
            self.assertNotIn(w, json.dumps([{k: v for k, v in e.items() if k != "change"} for e in got]), w)

    def test_the_bill_is_this_profiles(self):
        self.assertEqual(self.refused({"of": "bill"}), (400, appeals.SAY_BILL))
        for bid in (self.their_bill, 10 ** 6):
            self.assertEqual(self.refused({"of": "bill", "bill": bid}), (404, appeals.NO_BILL), bid)
        self.assertEqual(self.refused({"of": "bill", "bill": self.b1, "claim": self.ev["CL-1"]}), (400, appeals.BILL_NO_CLAIM))
        self.assertEqual(self.refused({"claim": self.ev["CL-1"], **FIRST, "bill": self.b1}), (400, appeals.CLAIM_NO_BILL))
        self.assertEqual(self.refused({"of": "bill", "bill": self.b1, "rule": "aca"}), (400, appeals.BILL_RULE_WORDS))
        self.assertEqual(self.refused({"of": "bill", "bill": self.b1}, "lee")[0], 403)
        self.assertEqual(self.refused({"of": "bill", "bill": self.b1}, "zed"), (404, "No such profile."))
        self.assertEqual(self.at(None, "POST", json={"of": "bill", "bill": self.b1}).status_code, 401)
        self.assertEqual(appeals.count(DB, self.pid), 0, "nothing was added")
        d = self.dispute(rule="other", days={"decide": 45}, status="sent", filed="2026-04-02")
        rev = self.one(d)["rev"]
        for body in ({"bill": self.their_bill}, {"claim": self.ev["CL-1"]}):   # a change never moves it to another bill or a claim
            r = self.at("kim", "PUT", f"/{d}", json={"rule": "other", "status": "sent", "filed": "2026-04-02", "was": rev, **body})
            self.assertEqual(r.status_code, 422, body)
        r = self.at("kim", "PUT", f"/{d}", json={"of": "claim", "rule": "other", "status": "sent", "filed": "2026-04-02", "was": rev})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(appeals.subject(appeals.get(DB, self.pid, d)), ("bill", self.b1), "its of and bill as kept")

    def test_the_level_before_is_a_dispute_of_the_same_bill(self):
        d1 = self.dispute(rule="other", days={"file": 30}, status="decided", filed="2026-04-02", decided="2026-06-20", outcome="upheld")
        d2 = self.dispute(rule="other", days={"file": 30}, level="independent", denied="2026-06-20", prev=d1)
        self.assertEqual(self.one(d2)["due"]["day"], "2026-07-20")
        self.assertEqual(self.one(d1)["due"]["day"], "2026-07-20")
        self.assertEqual(self.refused({"of": "bill", "bill": self.b2, "rule": "other", "level": "independent", "prev": d1}),
                         (400, appeals.NO_PREV_BILL))
        self.assertEqual(self.refused({"claim": self.ev["CL-1"], **FIRST, "prev": d1}), (400, "The appeal before this one is of another claim."))

    def test_a_removed_bill_leaves_its_dispute_listed(self):   # (design 8: slice 3's done line)
        d = self.dispute(rule="other", days={"decide": 45}, status="sent", filed="2026-04-02")
        r = self.c["kim"].delete(f"/api/profiles/{self.pid}/costs/bills/{self.b1}", headers=H)
        self.assertEqual(r.status_code, 200, r.text)
        x = self.one(d)
        self.assertEqual((x["bill"], x.get("billGone"), x["due"]["day"]), (None, True, "2026-05-17"))
        r = self.at("kim", "PUT", f"/{d}", json={"rule": "other", "days": {"decide": 45}, "status": "sent", "filed": "2026-04-02",
                                                 "was": x["rev"]})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertTrue(self.one(d).get("billGone"))
        self.assertEqual(appeals.get(DB, self.pid, d)["bill"], self.b1, "the id it named, kept")
        self.assertEqual(self.refused({"of": "bill", "bill": self.b1, "rule": "other", "level": "independent", "prev": d}),
                         (404, appeals.NO_BILL))
        r = self.c["robin"].get(f"/api/profiles/{self.pid}/data", headers=H)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual([b["id"] for b in r.json()["oop"]["bills"]], [self.b2])
        self.assertEqual(appeals.count(DB, self.pid), 1)


# ---------------------------------------------------------------- Export everything and back

class Export(RouteCase):
    def two(self):
        """A, decided upheld, and B, the next level made from it (prev A)"""
        a = self.made(status="decided", filed="2026-04-02", decided="2026-06-20", outcome="upheld")
        r = self.at("kim", "POST", json={"claim": self.ev["CL-1"], "care": "after", "level": "external", "denied": "2026-06-20",
                                          "prev": a, "ref": "AP-2"})
        self.assertEqual(r.status_code, 201, r.text)
        return a, r.json()["id"]

    def exported(self):
        r = self.c["robin"].get(f"/api/profiles/{self.pid}/export", headers=H)
        self.assertEqual(r.status_code, 200, r.text[:300])
        return r.content

    def test_the_export_holds_them_with_the_claim_as_its_key(self):
        self.two()
        kept = appeals.for_export(DB, self.pid)
        self.assertEqual(export.plan(DB, self.pid)["data"]["appeals"], kept)
        self.assertEqual({x["claim"] for x in kept}, {edits.event_key(DB, self.pid, self.ev["CL-1"])})
        with zipfile.ZipFile(io.BytesIO(self.exported())) as z:
            data, readme = json.loads(z.read("data.json")), z.read("README.txt").decode()
        self.assertEqual(data["appeals"], kept)
        self.assertIn('the appeals of claims and disputes of bills ("appeals": 2)', " ".join(readme.split()))   # claim appeals 3 (#1673)  # owner OK 2026-12-18
        self.assertEqual(export.brings(data)["appeals"], 2)

    def test_an_export_of_appeals_alone(self):
        pid = new_profile("Hal Example (fictional)")
        with dbm.transaction(DB):
            appeals.add(DB, pid, WHO["kim"], appeals.check({"claim": "fict:gone", "care": "after", "note": NOTE}))
        got = export.plan(DB, pid)["data"]
        self.assertEqual([x["note"] for x in got["appeals"]], [NOTE], "nothing imported: the appeals still go")

    def test_round_trip_into_a_new_profile(self):
        a, b = self.two()
        DB.execute("DELETE FROM doc_links WHERE profile_id=?", (self.pid,))
        with dbm.transaction(DB):
            doccat.link(DB, self.pid, "fict:doc:letter", {"type": "appeal", "id": b}, UID["kim"], made=False)
        blob = self.exported()
        new = new_profile("Ivy Example (fictional)")
        export.import_archive(DB, new, io.BytesIO(blob))
        ev = by_claim(new)
        before, after = listed(self.pid), listed(new)
        ids = {x["id"]: y["id"] for x, y in zip(before, after)}
        self.assertEqual([y["claim"] for y in after], [ev["CL-1"]] * 2, "each its claim's event in the new profile")
        self.assertNotEqual(ev["CL-1"], self.ev["CL-1"])
        self.assertEqual(after[1]["prev"], ids[a], "the level before: the new one's")
        self.assertNotEqual(ids[a], a)
        drop = lambda x: {k: v for k, v in x.items() if k not in ("id", "at", "rev", "claim", "prev")}   # noqa: E731
        self.assertEqual([drop(x) for x in after], [drop(x) for x in before])
        letter = doc_id(new, "fict:doc:letter")
        got = next(d["links"] for d in documents.listing(DB, new)["docs"] if d["doc"] == letter)
        self.assertEqual([(x["type"], x.get("id")) for x in got if not x.get("from")], [("appeal", ids[b])], "its letter, linked to the new B")
        data = json.loads(zipfile.ZipFile(io.BytesIO(blob)).read("data.json"))
        with dbm.transaction(DB):
            n = export.restore(DB, new, data, lambda f: None, [])
        self.assertEqual((n["appeals"], n["here"] >= 2), (0, True), "loaded again: each one here already")
        self.assertEqual(appeals.count(DB, new), 2)

    def test_a_damaged_or_too_big_part_is_refused(self):
        with self.assertRaises(ValueError) as r:
            export.check_parts({"appeals": [{"claim": "k", "rule": "hipaa"}]})
        self.assertEqual(str(r.exception), "The export's appeal 1 can't be loaded: " + appeals.RULE_WORDS)
        for bad in ("k", {"claim": "k", "care": "after", "docs": []}, {"care": "after"}):
            with self.assertRaises(ValueError):
                export.check_parts({"appeals": [bad]})
        one = {"id": 1, "claim": "k", "care": "after", "by": "kim", "at": 1}
        with self.assertRaises(ValueError) as r:
            export.check_parts({"appeals": [{**one, "id": i + 1} for i in range(appeals.MOST + 1)]})
        self.assertEqual(str(r.exception), "The export has 501 appeals, and a profile keeps at most 500 appeals. Remove some appeals "
                                           "in the profile it came from, then export it again.")
        got = export.check_parts({"appeals": [{"claim": "k", "rule": "medicare", "denied": "9999-12-01"}]})
        self.assertEqual(got["appeals"][0][1]["denied"], "9999-12-01", "a date typed before dates were held: loaded")

    def test_a_hand_made_level_before_is_held_to_the_routes_rule(self):
        pid = new_profile("Kai Example (fictional)")
        x = lambda i, claim, prev=None: {"id": i, "claim": claim, "care": "after", "by": "kim", "at": 200 + i, "prev": prev}   # noqa: E731
        data = {"appeals": [x(1, "k1"), x(2, "k2", prev=1), x(3, "k1", prev=3), x(4, "k1", prev=1), x(5, "k1", prev=77)]}
        with dbm.transaction(DB):
            n = export.restore(DB, pid, data, lambda f: None, [])
        self.assertEqual(n["appeals"], 5)
        got = [a["prev"] for a in appeals.for_export(DB, pid)]
        first = appeals.for_export(DB, pid)[0]["id"]
        self.assertEqual(got, [None, None, None, first, None], "another claim's, itself or one not brought: no level before")

    def test_a_load_past_what_a_profile_keeps_is_refused_whole(self):
        pid = new_profile("Jo Example (fictional)")
        with dbm.transaction(DB):
            for _ in range(appeals.MOST - 1):
                appeals.add(DB, pid, WHO["kim"], appeals.check({"claim": "fict:gone", "care": "after"}))
        two = {"appeals": [{"id": i + 1, "claim": "k", "care": "after", "by": "kim", "at": 100 + i} for i in range(2)]}
        with self.assertRaises(ValueError) as r:
            with dbm.transaction(DB):
                export.restore(DB, pid, two, lambda f: None, [])
        self.assertEqual(str(r.exception), appeals.LOAD_PAST)
        self.assertEqual(appeals.count(DB, pid), appeals.MOST - 1, "nothing of it kept")

    def test_a_dispute_round_trips_with_its_bill_remapped(self):   # (claim appeals 3; design 8: slice 3's done line)
        no_bills(self.pid)
        b1 = bill_of(self.pid, LAKESIDE, "2026-03-01", 85)
        b2 = bill_of(self.pid, "Harbor Imaging (fictional)", "2026-04-10", 200)
        try:
            post = lambda **kw: self.at("kim", "POST", json={"of": "bill", **kw})   # noqa: E731
            r = post(bill=b1, rule="other", days={"file": 30}, status="decided", filed="2026-04-02", decided="2026-06-20", outcome="upheld")
            self.assertEqual(r.status_code, 201, r.text)
            d1 = r.json()["id"]
            r = post(bill=b1, rule="other", days={"file": 30}, level="independent", prev=d1, denied="2026-06-20")
            self.assertEqual(r.status_code, 201, r.text)
            r = post(bill=b2, status="sent", filed="2026-04-12", ref="PR-3")
            self.assertEqual(r.status_code, 201, r.text)
            DB.execute("DELETE FROM doc_links WHERE profile_id=?", (self.pid,))
            with dbm.transaction(DB):
                doccat.link(DB, self.pid, "fict:doc:letter", {"type": "appeal", "id": d1}, UID["kim"], made=False)
            r = self.c["kim"].delete(f"/api/profiles/{self.pid}/costs/bills/{b2}", headers=H)
            self.assertEqual(r.status_code, 200, r.text)
            blob = self.exported()
            before = [x for x in listed(self.pid) if x["of"] == "bill"]
        finally:
            no_bills(self.pid)
        new = new_profile("Uma Example (fictional)")
        export.import_archive(DB, new, io.BytesIO(blob))
        nb = costplan.bills(DB, new)
        self.assertEqual([(x["provider"], x["id"] != b1) for x in nb], [(LAKESIDE, True)], "the bill brought, under its new id")
        after = [x for x in listed(new) if x["of"] == "bill"]
        self.assertEqual(len(after), 3)
        self.assertEqual([x["bill"] for x in after], [nb[0]["id"], nb[0]["id"], None])
        self.assertEqual(after[1]["prev"], after[0]["id"], "the level before: the new one's")
        self.assertEqual((after[2]["bill"], after[2].get("billGone")), (None, True), "a bill the export didn't bring: none")
        drop = lambda x: {k: v for k, v in x.items() if k not in ("id", "at", "rev", "claim", "prev", "bill")}   # noqa: E731
        self.assertEqual([drop(x) for x in after], [drop(x) for x in before])
        letter = doc_id(new, "fict:doc:letter")
        got = next(d["links"] for d in documents.listing(DB, new)["docs"] if d["doc"] == letter)
        self.assertEqual([(x["type"], x.get("id")) for x in got if not x.get("from")], [("appeal", after[0]["id"])], "its letter, linked to the new d1")
        data = json.loads(zipfile.ZipFile(io.BytesIO(blob)).read("data.json"))
        with dbm.transaction(DB):
            n = export.restore(DB, new, data, lambda f: None, [])
        self.assertEqual((n["appeals"], n["here"] >= 4), (0, True), "loaded again: each one here already")
        self.assertEqual(len(costplan.bills(DB, new)), 1)

    def test_a_hand_made_disputes_bill_is_mapped_or_dropped(self):   # (the author of an imported file) never a bill of this install
        pid = new_profile("Vic Example (fictional)")
        theirs = bill_of(PID2, "Elsewhere (fictional)", "2026-03-01", 10, "zed")   # another profile's: an id an export may name
        data = {"costBills": [{"id": 900007, "service": "2026-03-01", "provider": LAKESIDE, "amount": 85, "by": "kim", "at": 300}],
                "appeals": [{"id": 1, "of": "bill", "bill": 900007, "by": "kim", "at": 301}, {"id": 2, "of": "bill", "bill": theirs, "by": "kim", "at": 302},
                            {"id": 3, "of": "bill", "bill": theirs, "level": "independent", "prev": 2, "by": "kim", "at": 303}]}
        with dbm.transaction(DB):
            export.restore(DB, pid, data, lambda f: None, [])
        nb = costplan.bills(DB, pid)
        self.assertEqual(len(nb), 1)
        self.assertEqual([(x["bill"], x["prev"]) for x in appeals.for_export(DB, pid)], [(nb[0]["id"], None), (None, None), (None, None)],
                         "a bill not brought: no bill, and no level before")


# ---------------------------------------------------------------- the calendar feed and each person's Show choice (claim appeals 2)

def events(text):
    """sorted (DTSTART value, SUMMARY value, UID value) of each event of a feed's text"""
    out = []
    for blk in re.findall(r"^BEGIN:VEVENT\r?$(.*?)^END:VEVENT\r?$", text, re.S | re.M):   # (whole lines: a value's escaped words are no event)
        f = dict(re.findall(r"^([A-Z]+)[^:\r\n]*:(.*?)\r?$", blk, re.M))
        out.append((f.get("DTSTART"), f.get("SUMMARY"), f.get("UID")))
    return sorted(out)


def unstamped(text):
    """a feed's text but the lines whose values are hashes and days (UID, DTSTAMP, DTSTART, DTEND): what it says"""
    return re.sub(r"^(UID|DTSTAMP|DTSTART|DTEND)[^\r\n]*\r?\n", "", text, flags=re.M)


class Feed(RouteCase):
    def setUp(self):
        super().setUp()
        calendar.throttle._fails.clear()
        DB.execute("DELETE FROM calendar_feeds WHERE profile_id=?", (self.pid,))

    def feed(self, who, details="full", internet=False, pid=None):
        """who's own feed of the profile (pid, else this class's) as a calendar app fetches it (no session), unfolded;
        made and gone again"""
        pid = pid or self.pid
        r = self.c[who].post(f"/api/profiles/{pid}/calendar", json={"tz": "UTC", "details": details}, headers=H)
        self.assertEqual(r.status_code, 200, r.text)
        try:
            if internet:
                DB.execute("UPDATE calendar_feeds SET internet=1 WHERE profile_id=?", (pid,))
            got = self.c[None].get("/" + r.json()["path"])
            self.assertEqual(got.status_code, 200, got.text)
            return re.sub(r"\r\n[ \t]", "", got.text)
        finally:
            self.c[who].delete(f"/api/profiles/{pid}/calendar", headers=H)

    def choose(self, who, aid, show=True):
        with dbm.transaction(DB):
            appeals.set_show(DB, self.pid, WHO[who], aid, show)

    def test_sanguity_appeal_unless_chosen_and_only_in_the_choosers_full_feed(self):
        aid = self.made(status="sent", filed="2026-04-02")
        t = self.feed("robin")
        self.assertEqual([(d, s) for d, s, _ in events(t)], [("20260601", "Sanguity appeal")])
        self.assertIn(appeals.FEED_DESC, t)
        for w in ("Lakeside", NOTE, "AP-1", "260"):
            self.assertNotIn(w, unstamped(t), w)
        self.choose("lee", aid)
        self.assertEqual([(d, s) for d, s, _ in events(self.feed("lee"))], [("20260601", "Appeal decision due: Lakeside Clinic (fictional)")])
        self.assertEqual([(d, s) for d, s, _ in events(self.feed("lee", "minimal"))], [("20260601", "Sanguity appeal")], "a minimal feed: never")
        for who, details in (("robin", "full"), ("kim", "minimal")):
            t = self.feed(who, details)
            self.assertNotIn("Lakeside", t, (who, "another's choice never shows in their feed"))
            self.assertIn("Sanguity appeal", t, who)
        self.choose("lee", aid, False)
        self.assertNotIn("Lakeside", self.feed("lee"))

    def test_which_appeals_on_which_dates(self):
        G = "Sanguity appeal"
        self.made()   # drafting: File by, 180 days from the denial notice
        self.made(claim_id="CL-2", status="sent", filed="2026-04-02")   # sent: Decision due by, 60 days from the day sent
        a3 = self.made(claim_id="CL-4", status="decided", filed="2026-04-02", decided="2026-06-20", outcome="upheld")   # Ask for external review by
        self.made(status="withdrawn")
        self.made(claim_id="CL-2", status="decided", filed="2026-04-02", decided="2026-06-20", outcome="approved")
        got = events(self.feed("robin"))
        self.assertEqual([(d, s) for d, s, _ in got], [("20260601", G), ("20260830", G), ("20261020", G)])
        u3 = got[2][2]
        self.made(claim_id="CL-4", level="external", denied="2026-06-20", prev=a3)   # Next level…
        got = events(self.feed("robin"))
        self.assertEqual([(d, s) for d, s, _ in got], [("20260601", G), ("20260830", G), ("20261020", G)])
        self.assertNotEqual(got[2][2], u3, "the decided one left out, its next level in: File by its own date")

    def test_a_feed_opened_from_the_internet_says_the_same(self):
        aid = self.made(claim_id="CL-2", status="sent", filed="2026-04-02")
        self.choose("lee", aid)
        strip = lambda t: re.sub(r"^DTSTAMP:.*\r?\n", "", t, flags=re.M)   # noqa: E731
        got = {}
        for who, details in (("lee", "full"), ("robin", "full"), ("kim", "minimal")):
            got[who] = self.feed(who, details, internet=True)
            self.assertEqual(strip(self.feed(who, details)), strip(got[who]), who)
        self.assertIn("Appeal decision due: Lakeside Clinic (fictional)", got["lee"])
        for who in ("robin", "kim"):
            self.assertIn("Sanguity appeal", got[who])
            self.assertNotIn("Lakeside", got[who], who)

    def test_the_choice_is_any_members_own(self):
        aid = self.made(status="sent", filed="2026-04-02")
        rev = self.one(aid)["rev"]
        r = self.at("lee", "PUT", f"/{aid}/show", json={"show": True})   # a viewer's own choice
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["id"], aid)
        self.assertTrue(r.headers.get("X-Records-Rev"))
        got = self.one(aid)
        self.assertEqual(got["show_for"], [{"id": UID["lee"], "name": "lee"}])
        self.assertNotEqual(got["rev"], rev)
        self.assertIsNone(got["changed_by"], "a choice is no change of the appeal")
        self.assertEqual(self.log(), [{"action": "cost", "of": "appeal", "change": c} for c in ("add", "show")])
        rev = got["rev"]
        r = self.at("lee", "PUT", f"/{aid}/show", json={"show": True})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(self.one(aid)["rev"], rev, "so already: nothing written")
        self.assertEqual(self.log(), [{"action": "cost", "of": "appeal", "change": c} for c in ("add", "show")], "nor logged")
        r = self.at("zed", "PUT", f"/{aid}/show", json={"show": True})
        self.assertEqual((r.status_code, r.json()["detail"]), (404, "No such profile."))
        self.assertEqual(self.at(None, "PUT", f"/{aid}/show", json={"show": True}).status_code, 401)
        for x in (0, 10 ** 6, 2 ** 63, self.theirs_appeal()):
            r = self.at("lee", "PUT", f"/{x}/show", json={"show": True})
            self.assertEqual((r.status_code, r.json()["detail"]), (404, appeals.NO_APPEAL), x)
        for bad in ({"show": "yes"}, {}, {"show": True, "note": "x"}, {"show": True, "show_others": "no"}):
            self.assertEqual(self.at("lee", "PUT", f"/{aid}/show", json=bad).status_code, 422, bad)
        r = self.at("kim", "PUT", f"/{aid}", json={**FIRST, "status": "sent", "filed": "2026-04-02", "was": self.one(aid)["rev"]})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(self.one(aid)["show_for"], [{"id": UID["lee"], "name": "lee"}], "an editor's change keeps it")

    def test_undo_carries_only_ones_own(self):
        aid = self.made(status="sent", filed="2026-04-02")
        for who in ("lee", "robin"):
            self.assertEqual(self.at(who, "PUT", f"/{aid}/show", json={"show": True}).status_code, 200)
        self.assertEqual(self.one(aid)["show_for"], [{"id": UID["lee"], "name": "lee"}, {"id": UID["robin"], "name": "robin"}])
        r = self.at("robin", "DELETE", f"/{aid}")
        self.assertEqual(r.status_code, 200, r.text)
        self.assertIs(r.json()["removed"]["show"], True)
        self.assertNotIn("show_for", r.json()["removed"], "never who else chose it")
        back = self.at("robin", "POST", json={**r.json()["removed"], "claim": self.ev["CL-1"], "links": []})
        self.assertEqual(back.status_code, 201, back.text)
        self.assertEqual(self.one(back.json()["id"])["show_for"], [{"id": UID["robin"], "name": "robin"}])
        other = self.made(status="sent", filed="2026-04-02")
        self.at("lee", "PUT", f"/{other}/show", json={"show": True})
        r = self.at("kim", "DELETE", f"/{other}")
        self.assertEqual(r.status_code, 200, r.text)
        self.assertFalse({"show", "show_for"} & set(r.json()["removed"]), r.json()["removed"])

    def test_an_owner_may_end_the_others(self):
        aid = self.made(status="sent", filed="2026-04-02")
        self.at("lee", "PUT", f"/{aid}/show", json={"show": True})
        r = self.at("kim", "PUT", f"/{aid}/show", json={"show": True, "show_others": False})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(self.one(aid)["show_for"], [{"id": UID["lee"], "name": "lee"}, {"id": UID["kim"], "name": "kim"}],
                         "an editor can't end another's")
        r = self.at("robin", "PUT", f"/{aid}/show", json={"show": False, "show_others": False})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertNotIn("show_for", self.one(aid))
        self.assertNotIn("Lakeside", self.feed("lee"))
        r = self.at("robin", "PUT", f"/{aid}/show", json={"show": True, "show_others": False})   # no one else's left to end
        self.assertEqual(r.status_code, 200, r.text)
        e = lambda c, **x: {"action": "cost", "of": "appeal", "change": c, **x}   # noqa: E731
        self.assertEqual(self.log(), [e("add"), e("show"), e("show"), e("show", others=True), e("show")],
                         "logged as ending other people's choice only when an owner's show_others False ended someone's")

    def test_an_imported_providers_words_stay_on_their_line(self):   # (the author of an imported file) its provider can't add an event
        pid = new_profile("Kai Example (fictional)")
        evil = "Evil Clinic (fictional)\r\nEND:VEVENT\r\nBEGIN:VEVENT\r\nSUMMARY:Injected; one, two"
        c = claim(1, "2026-03-01T12:00:00", "CL-E", "PROVIDER_DENIED", 0.0)
        c[1]["provider"] = c[2]["prov"] = evil
        stored(pid, dataset(c))
        aid = added(pid, by_claim(pid)["CL-E"], status="sent", filed="2026-04-02")
        with dbm.transaction(DB):
            self.assertTrue(appeals.set_show(DB, pid, WHO["robin"], aid, True))
        t = self.feed("robin", pid=pid)
        self.assertEqual([len(re.findall(rf"(?m)^{k}\r?$", t)) for k in ("BEGIN:VEVENT", "END:VEVENT")], [1, 1], t)
        self.assertEqual(len(re.findall(r"(?m)^SUMMARY:", t)), 1, t)
        self.assertNotRegex(t, r"(?m)^SUMMARY:Injected", "the provider's line breaks escaped, never lines of their own")
        self.assertIn("SUMMARY:Appeal decision due: Evil Clinic (fictional)\\nEND:VEVENT\\nBEGIN:VEVENT\\nSUMMARY:Injected\\; one\\, two\r\n", t)

    def test_a_bill_dispute_in_the_feed(self):   # (claim appeals 3) "Sanguity appeal" unless chosen; its bill's provider in one's own
        with dbm.transaction(DB):
            bid = costplan.save_bill(DB, self.pid, WHO["kim"], costplan.check_bill({"service": "2026-03-01", "provider": LAKESIDE, "amount": 85}))
        try:
            r = self.at("kim", "POST", json={"of": "bill", "bill": bid, "rule": "other", "days": {"decide": 45}, "status": "sent",
                                             "filed": "2026-04-02", "ref": "PR-1"})
            self.assertEqual(r.status_code, 201, r.text)
            aid = r.json()["id"]
            t = self.feed("robin")
            self.assertEqual([(d, s) for d, s, _ in events(t)], [("20260517", "Sanguity appeal")])
            self.assertIn(appeals.FEED_DESC, t)
            for w in ("Lakeside", "PR-1"):
                self.assertNotIn(w, unstamped(t), w)
            self.choose("lee", aid)
            self.assertEqual([(d, s) for d, s, _ in events(self.feed("lee"))], [("20260517", "Bill dispute decision due: Lakeside Clinic (fictional)")])
            self.assertEqual([(d, s) for d, s, _ in events(self.feed("lee", "minimal"))], [("20260517", "Sanguity appeal")])
            r = self.at("kim", "PUT", f"/{aid}", json={"rule": "none", "status": "sent", "filed": "2026-04-02", "was": self.one(aid)["rev"]})
            self.assertEqual(r.status_code, 200, r.text)
            self.assertEqual(events(self.feed("lee")), [], "no dates: no event")
        finally:
            with dbm.transaction(DB):
                costplan.drop_bill(DB, self.pid, bid)


# ---------------------------------------------------------------- the page's words (www/js/appeals.js, claim appeals 1b)

NEEDS_NODE = unittest.skipUnless(shutil.which("node") or os.environ.get("CI"), "needs node")   # weakened: runs the page's own JS in node; skipped only off CI, where node may be missing (in CI a missing node fails)
# the page's date and money words as the page says them (dates.js fmtD, dayTs; costs.js usd2), in the en-US calendar
PAGE_PRE = ('var fmtD = t => new Date(t).toLocaleDateString("en-US", {month: "short", day: "numeric", year: "numeric", timeZone: "UTC"}),'
            ' dayTs = d => Date.parse(String(d).slice(0, 10) + "T12:00:00Z"), zToday = () => "2026-04-03",'
            ' usd2 = v => (v || 0).toLocaleString("en-US", {style: "currency", currency: "USD"}),'
            ' usd = v => (v || 0).toLocaleString("en-US", {style: "currency", currency: "USD", maximumFractionDigits: 0});')   # (core.js)


def apl_js(expr):
    from tests.pagejs import page_js
    return page_js(expr, ["appeals.js"], PAGE_PRE)


def object_literal(path, name):
    """A const's object literal in a page script, as node reads it."""
    from tests.pagejs import page_js
    with open(os.path.join(ROOT, "www", "js", path), encoding="utf-8") as f:
        m = re.search(rf"^const {name} = (\{{.*?\}});", f.read(), re.M | re.S)
    assert m, (path, name)
    return page_js(f"({m.group(1)})", [])


@NEEDS_NODE
class PageReads(unittest.TestCase):   # (claim appeals 1b) appeals.js' words, the server's rules and dates as the page says them
    def test_the_rules_levels_and_care_are_the_servers(self):
        got = apl_js("[Object.keys(APL_RULES), APL_LEVELS, Object.fromEntries(Object.entries(APL_CARE).map(([r, c]) => [r, Object.keys(c)])), "
                     "Object.keys(APL_NOTE)]")
        self.assertEqual(got[0], list(appeals.RULES))
        for r in appeals.RULES:
            self.assertEqual(list(got[1][r]), list(appeals.RULES[r]), r)
            self.assertEqual(sorted(got[2][r]), sorted(appeals.CARE[r]), r)
        self.assertEqual(got[2]["aca"][0], "after", "Already given first, where the rule has it")
        self.assertEqual(got[2]["ma"][0], "after")
        self.assertEqual(got[3], list(appeals.RULES), "a note for each rule (other's empty)")
        with open(os.path.join(ROOT, "www", "js", "appeals.js"), encoding="utf-8") as f:
            names = re.findall(r"^const (APL_[A-Z_]+) =", f.read(), re.M)
        self.assertTrue({"APL_RULES", "APL_LEVELS", "APL_CARE", "APL_STATUS", "APL_OUTCOME", "APL_NOTE", "APL_AMOUNT_NOTE", "APL_LONGER",
                         "APL_PAST"} <= set(names), names)
        words = apl_js(f"JSON.stringify([{', '.join(names)}])")
        self.assertNotRegex(words, JUDGING, "no word judges")

    def test_kinds_and_card_rules_match_the_server(self):
        self.assertEqual(object_literal("documents.js", "DOC_KINDS"), documents.KINDS)
        self.assertEqual(list(object_literal("documents.js", "DOC_KINDS")), list(documents.KINDS))
        ins = object_literal("insurance.js", "INS_APPEALS")
        self.assertEqual(list(ins), [""] + list(insurance.APPEAL_RULES))
        self.assertEqual(ins, {"": "Not set", **insurance.APPEAL_RULES})
        self.assertEqual({k: v for k, v in apl_js("APL_RULES").items() if k in insurance.APPEAL_RULES}, insurance.APPEAL_RULES,
                         "the card's rules read as the appeal form's")

    def test_the_date_line_is_the_servers(self):
        a = {"due": appeals.due(b(status="sent", filed="2026-04-02", care="after"))}
        plan = {"due": appeals.due(b(rule="ma", level="ire", care="after"))}
        got = apl_js(f"(a => [aplDueLine(a, '2026-04-03'), aplDueLine(a, '2026-06-02'), aplDueLine(a, '2026-06-01'), aplDueLine({json.dumps(plan)}, '2026-06-02'),"
                     f" aplDueLine({{due: null}}), aplDueLine(null), APL_PAST])({json.dumps(a)})")
        self.assertEqual(got[0], {"text": "Decision due by Jun 1, 2026", "why": "(60 days from when you sent it: the US plan rule you picked)", "past": ""})
        self.assertEqual(got[1], {**got[0], "past": got[6]})
        self.assertEqual(got[2], got[0], "the day itself isn't past it")
        self.assertEqual(got[3], {"text": appeals.PLAN_SENDS, "why": "", "past": ""})
        self.assertEqual(got[4:6], [None, None])
        self.assertEqual(got[6], "Past the date the rule you picked gives")

    def test_past_your_own_days_names_no_rule(self):
        a = {"rule": "other", "due": {"what": "decide", "day": "2026-05-17", "lead": "Decision due by", "why": ""}}
        got = apl_js(f"(a => [aplDueLine(a, '2026-05-18').past, aplDueLine({{...a, of: 'bill'}}, '2026-05-18').past, aplDueLine(a, '2026-05-17').past,"
                     f" aplDueLine({{...a, rule: 'aca'}}, '2026-05-18').past])({json.dumps(a)})")
        self.assertEqual(got, ["Past the date your own days give"] * 2 + ["", "Past the date the rule you picked gives"])

    def test_status_and_money_lines(self):
        rows = [b(status="sent", filed="2026-04-02", care="after"),
                b(rule="medicare", level="alj", status="decided", filed="2026-04-02", decided="2026-06-20", outcome="upheld"),
                b(care="after"), b(care="after", status="withdrawn")]
        got = apl_js(f"[{json.dumps(rows)}.map(aplStatusLine), aplMoneyLine({{amount: 260, ref: 'AP-1'}}), aplMoneyLine({{}}), aplMoneyLine({{amount: 0}}),"
                     " aplNoticeLabel('aca', 'internal'), aplNoticeLabel('aca', 'external'), aplNoticeLabel('medicare', 'redetermination'),"
                     " aplNoticeLabel('partd', 'ire')]")
        self.assertEqual(got[0], ["First appeal · Sent Apr 2, 2026", "Hearing (ALJ) · Decided Jun 20, 2026 · Upheld (the denial stands)",
                                  "First appeal · Drafting", "First appeal · Withdrawn"])
        self.assertEqual(got[1:4], ["In question: $260.00 · Plan's reference: AP-1", "", "In question: $0.00"])
        self.assertEqual(got[4:], ["Denial notice", "Decision you're appealing, dated", "Denial notice", "Decision you're appealing, dated"])

    def test_next_level_and_the_cards_rule(self):
        a = {"id": 4, "claim": 9, "rule": "medicare", "level": "redetermination", "next_level": "reconsideration", "care": None, "days": None,
             "decided": "2026-05-01", "amount": 120}
        nxt = apl_js(f"aplNextBody({json.dumps(a)})")
        self.assertEqual(nxt, {"claim": 9, "rule": "medicare", "level": "reconsideration", "care": None, "days": None, "status": "drafting",
                               "denied": "2026-05-01", "prev": 4, "amount": 120})
        self.assertEqual(appeals.check({**nxt, "claim": "fict:CL-9"})["level"], "reconsideration", "a body the server keeps")
        senior = {"name": "Fictional Senior Plan", "kind": "medical", "payers": ["Fictional Senior Health"], "appeals": "medicare"}
        other = {"name": "Fictional Other Plan", "kind": "medical", "payers": ["Someone Else"], "appeals": ""}
        ma = {"name": "Fictional Advantage Plan", "kind": "medical", "payers": [], "appeals": "ma"}
        dental = {"name": "Fictional Dental", "kind": "dental", "payers": [], "appeals": "aca"}
        d = {"insurer": "fictional senior health"}
        cases = [([senior, other], d, {"rule": "medicare", "card": "Fictional Senior Plan"}),
                 ([ma, dental], {"insurer": "Nobody"}, {"rule": "ma", "card": "Fictional Advantage Plan"}),
                 ([ma, other], {"insurer": "Nobody"}, {"rule": "aca", "card": None}),
                 ([{**senior, "appeals": ""}, other], d, {"rule": "aca", "card": None}),
                 ([{**senior, "appeals": "hipaa"}], d, {"rule": "aca", "card": None}),
                 ([], d, {"rule": "aca", "card": None}), (None, None, {"rule": "aca", "card": None})]
        got = apl_js(f"{json.dumps([[p, x] for p, x, _ in cases])}.map(([p, x]) => aplRuleFrom(p, x))")
        self.assertEqual(got, [want for _, _, want in cases])

    # ---- (claim appeals 2) Costs' chip, card and Summary line, the feed's words and the letter draft

    def test_the_feed_words_are_the_servers(self):
        self.assertEqual(object_literal("appeals.js", "APL_FEED_SAID"), appeals.FEED_SAID)
        self.assertEqual(apl_js("APL_FEED_GENERIC"), appeals.GENERIC)
        sent = {"id": 1, "status": "sent", "due": appeals.due(b(status="sent", filed="2026-04-02", care="after"))}
        up = {"id": 3, "status": "decided", "due": appeals.due(b(status="decided", filed="2026-04-02", decided="2026-06-20", outcome="upheld", care="after"))}
        rows = [{"status": "drafting", "due": None}, {"status": "drafting", "due": appeals.due(b(rule="ma", level="ire", care="after"))},
                {"status": "withdrawn", "due": None}, {"status": "decided", "outcome": "approved", "due": None}]
        got = apl_js(f"(([sent, up, rows]) => [aplFeedWords(sent, 'Lakeside Clinic (fictional)'), aplFeedWords(sent, ''), aplNotInFeed(sent, [sent]),"
                     f" rows.map(a => aplNotInFeed(a)), aplNotInFeed(up, [up, {{id: 4, prev: 3}}]), aplNotInFeed(up, [up])])"
                     f"({json.dumps([sent, up, rows])})")
        self.assertEqual(got[:3], ["Appeal decision due: Lakeside Clinic (fictional)", "Appeal decision due", ""])
        self.assertEqual(got[3], ["Not listed: it has no date", "Not listed: it has no date", "Not listed: it's withdrawn", "Not listed: it's decided"])
        self.assertEqual(got[4:], ["Not listed: its next level has its own date", ""])
        # the page's rule is the server's: what feed_events lists, aplNotInFeed says is listed ("")
        for a, listed_ in ((sent, True), (up, True), *((r, False) for r in rows)):
            self.assertEqual(apl_js(f"aplNotInFeed({json.dumps(a)}, [])") == "", listed_, a)

    def test_the_chip(self):
        got = apl_js('[[{status: "drafting"}, {status: "sent"}, {status: "withdrawn"}, {status: "decided", outcome: "approved"},'
                     ' {status: "decided", outcome: "partly"}, {status: "decided", outcome: "upheld"}].map(aplChip),'
                     ' [...aplClaims([{id: 1, claim: 9, status: "decided"}, {id: 2, claim: 9, status: "sent"}, {id: 3, claim: null, status: "sent"},'
                     ' {id: 4, claim: 8, status: "drafting"}])].map(([c, a]) => [c, a.id]),'
                     ' [aplOpen({status: "drafting"}), aplOpen({status: "sent"}), aplOpen({status: "decided"}), aplOpen({status: "withdrawn"})]]')
        self.assertEqual(got[0], ["Appeal: drafting", "Appeal: sent", "Appeal: withdrawn", "Appeal: approved", "Appeal: partly approved", "Appeal: upheld"])
        self.assertEqual(got[1], [[9, 2], [8, 4]], "each claim's latest appeal")
        self.assertEqual(got[2], [True, True, False, False])

    def test_a_drafting_one_says_which_date_is_missing(self):
        """No date to file by, as none was typed: what to add for it, on the drawer's line and the card, to those who can;
        nothing where a date wouldn't give one."""
        def a(rule="aca", level="internal", **f):
            return {"status": "drafting", "rule": rule, "level": level, "due": None, "denied": None, **f}
        dispute = {"of": "bill", "bill": 3, "days": {"file": 30}}
        rows = [a(), a(level="external"), a("other", "provider", **dispute), a("other", "independent", **dispute), a("medicare", "alj"), a("other", days={"file": 60}),
                a(level="internal2"), a("other"), a(denied="2026-03-01"), a(status="sent"), a("ma", "ire", due={"day": None, "lead": "x"})]
        got = apl_js(f"{json.dumps(rows)}.map(aplNeedsDate)")
        notice, decision = "Add the denial notice's date to see the file-by date.", "Add the date of the decision you're appealing to see the file-by date."
        self.assertEqual(got, [notice, decision, "Add the bill's date to see the file-by date.", decision.replace("appealing", "disputing"), decision, notice] + [""] * 5)
        self.assertNotRegex(" ".join(got), JUDGING)
        for x, said in list(zip(rows, got))[:8]:   # said where the server's rules give a date once it's added, and only there
            self.assertEqual(bool(appeals.due({**x, "denied": "2026-03-01"})), bool(said), x)
        part = "((e, c) => { el = (t, at, ...k) => ({t, ...at}); canEdit = () => c; return aplDueParts(e).map(p => p.text); })"
        self.assertEqual(apl_js(f"[{part}({json.dumps(rows[0])}, true), {part}({json.dumps(rows[0])}, false)]"), [[notice], []])

    def test_the_card_and_summary_lines(self):
        sent = {**b(status="sent", filed="2026-04-02", care="after"), "id": 1}
        sent["due"] = appeals.due(sent)
        up = {**b(status="decided", filed="2026-04-02", decided="2026-06-20", outcome="upheld", care="after"), "id": 2}
        up["due"] = appeals.due(up)
        ext = {"rule": "aca", "level": "external", "status": "drafting", "due": appeals.due(b(level="external", denied="2026-06-20", care="after"))}
        gone = {**b(status="withdrawn", care="after"), "due": None}
        cl = '{prov: "Lakeside Clinic (fictional)", ts: dayTs("2026-03-01")}'
        got = apl_js(f"(([sent, up, ext, gone]) => [aplCardLine(sent, {cl}, '2026-04-03'), aplCardLine(sent, {cl}, '2026-06-02'), aplCardLine(up, {cl}, '2026-06-21'),"
                     f" aplCardLine(ext, null, '2026-06-21'), aplCardLine(gone, {{prov: '', ts: dayTs('2026-03-01')}}, '2026-06-21'), APL_PAST])"
                     f"({json.dumps([sent, up, ext, gone])})")
        self.assertEqual(got[0], {"text": "Lakeside Clinic (fictional), Mar 1, 2026 · Sent · decision due by Jun 1, 2026", "past": ""})
        self.assertEqual(got[1], {"text": got[0]["text"], "past": got[5]})
        self.assertEqual(got[2]["text"], "Lakeside Clinic (fictional), Mar 1, 2026 · Decided · Upheld (the denial stands) · ask for external review by Oct 20, 2026")
        self.assertEqual(got[3]["text"], "A claim not in the records now · External review · Drafting · file by Oct 20, 2026")
        self.assertEqual(got[4]["text"], "A claim, Mar 1, 2026 · Withdrawn")
        appeals_ = [{"status": "sent", "claim": 1, "amount": 260}, {"status": "drafting", "claim": 2, "amount": 52}, {"status": "decided", "claim": 1, "amount": 99},
                    {"status": "sent", "claim": 3, "amount": None}, {"status": "sent", "claim": None, "amount": 10}, {"status": "sent", "claim": 4, "amount": 5}]
        costs = [{"id": 1, "d": "2026-03-01"}, {"id": 2, "d": "2026-04-10"}, {"id": 3, "d": "2026-05-01"}, {"id": 4, "d": "2025-12-31"}]
        y26, y25 = {"start": "2026-01-01", "end": "2026-12-31"}, {"start": "2025-01-01", "end": "2025-12-31"}
        got = apl_js(f"(([a, c, y26, y25]) => [aplSumLine(a, c, y26), aplSumLine(a, c, y25), aplSumLine([{{status: 'sent', claim: 3, amount: null}}], c, y26),"
                     f" aplSumLine([], c, y26)])({json.dumps([appeals_, costs, y26, y25])})")
        self.assertEqual(got, ["Open appeals: 3 · $312 in question", "Open appeals: 1 · $5 in question", "Open appeals: 1", ""])

    def test_the_letter(self):
        got = apl_js('[aplLetter({name: "Ana Example (fictional)", member: "FX-123", day: "2026-04-03", insurer: "Fictional Health Plan", claimId: "CL-1",'
                     ' service: "2026-03-01", provider: "Lakeside Clinic (fictional)", denied: "2026-03-03", titles: ["Appeal letter (fictional)", "Scan 0 (fictional)"]}),'
                     ' aplLetter({name: "Ana Example (fictional)", day: "2026-04-03"})]')
        self.assertEqual(got[0], "Ana Example (fictional), member ID FX-123\nApr 3, 2026\nTo: Fictional Health Plan\n"
                                 "Re: Appeal of claim CL-1 for services on Mar 1, 2026 by Lakeside Clinic (fictional)\n\n"
                                 "I am asking for a review of your decision on the claim above, dated Mar 3, 2026.\n[Your reasons]\n"
                                 "Enclosed: Appeal letter (fictional); Scan 0 (fictional)\n")
        self.assertEqual(got[1], "Ana Example (fictional)\nApr 3, 2026\nTo: ________\nRe: Appeal of claim ________ for services on ________ by ________\n\n"
                                 "I am asking for a review of your decision on the claim above, dated ________.\n[Your reasons]\n")
        after = apl_js('Object.entries(APL_LEVELS).map(([r, ls]) => [r, Object.keys(ls).filter(level => /your decision/.test(aplLetter({name: "x", insurer: "Plan", level})))])')
        self.assertEqual(dict(after), {"aca": ["internal", "internal2"], "medicare": ["redetermination"], "ma": ["plan"], "partd": ["redetermination"],
                                       "other": ["internal", "internal2"]}, "past the plan's own review, the letter isn't to who decided")
        out = apl_js('aplLetter({name: "x", insurer: "Plan", level: "external", denied: "2026-03-03"})')
        self.assertIn("\nTo: ________\n", out)
        self.assertIn("\nI am asking for a review of the decision on the claim above, dated Mar 3, 2026.\n", out)
        senior = {"name": "Fictional Senior Plan", "kind": "medical", "payers": ["Fictional Senior Health"], "appeals": "medicare"}
        other = {"name": "Fictional Other Plan", "kind": "medical", "payers": ["Someone Else"], "appeals": ""}
        ma = {"name": "Fictional Advantage Plan", "kind": "medical", "payers": [], "appeals": "ma"}
        dental = {"name": "Fictional Dental", "kind": "dental", "payers": [], "appeals": "aca"}
        cases = [([senior, other], "fictional senior health", "Fictional Senior Plan"), ([ma, dental], "Nobody", "Fictional Advantage Plan"),
                 ([ma, other], "Nobody", None), ([], "x", None), (None, None, None)]
        got = apl_js(f"{json.dumps([[p, i] for p, i, _ in cases])}.map(([p, i]) => aplCardOf(p, i)?.name ?? null)")
        self.assertEqual(got, [want for _, _, want in cases])
        self.assertNotRegex(apl_js("JSON.stringify([aplLetter({name: 'x'}), APL_LETTER_HINT, APL_CARD_HINT, APL_SHOW_SAID, APL_NOT_IN_FEED])"), JUDGING,
                            "no word judges")

    # ---- (claim appeals 3) a dispute of a provider's bill: its words, Next level…, the chip, the card and the Summary

    def test_a_disputes_words_are_the_servers(self):
        self.assertEqual(list(apl_js("APL_BILL_RULES")), list(appeals.BILL_RULES))
        self.assertEqual(list(apl_js("APL_BILL_LEVELS")), list(appeals.BILL_RULES["other"]))
        self.assertEqual(list(appeals.BILL_RULES["other"]), list(appeals.BILL_RULES["none"]))
        self.assertEqual(object_literal("appeals.js", "APL_FEED_SAID_BILL"), appeals.FEED_SAID_BILL)
        u = appeals.check({"of": "bill", "bill": 3, "rule": "other", "days": {"file": 30}, "status": "decided", "filed": "2026-04-02",
                           "decided": "2026-06-20", "outcome": "upheld"})
        s_ = {"id": 1, "of": "bill", "status": "sent",
              "due": appeals.due(appeals.check({"of": "bill", "bill": 3, "rule": "other", "days": {"decide": 45}, "status": "sent", "filed": "2026-04-02"}))}
        got = apl_js(f"(([u, s]) => [aplStatusLine(u), aplNoticeLabel('other', 'provider', 'bill'), aplNoticeLabel('none', 'independent', 'bill'),"
                     f" aplNoticeLabel('aca', 'internal'), aplNoticeLabel('aca', 'external'), aplFeedWords(s, 'Lakeside Clinic (fictional)'),"
                     f" aplDueLine(s, '2026-04-03')])({json.dumps([u, s_])})")
        self.assertEqual(got[0], "With the provider's billing office · Decided Jun 20, 2026 · Upheld (the bill stands)")
        self.assertEqual(got[1:5], ["Bill dated", "Decision you're disputing, dated", "Denial notice", "Decision you're appealing, dated"])
        self.assertEqual(got[5], "Bill dispute decision due: Lakeside Clinic (fictional)")
        self.assertEqual(got[6], {"text": "Decision due by May 17, 2026", "why": "(45 days from when you sent it: your own days)", "past": ""})
        with open(os.path.join(ROOT, "www", "js", "appeals.js"), encoding="utf-8") as f:
            names = re.findall(r"^const (APL_[A-Z_]+) =", f.read(), re.M)
        self.assertTrue({"APL_BILL_RULES", "APL_BILL_LEVELS", "APL_BILL_OUTCOME", "APL_BILL_CHIP", "APL_BILL_NOTE", "APL_FEED_SAID_BILL",
                         "APL_BILL_GONE", "APL_BILL_CARD_HINT"} <= set(names), names)
        self.assertNotRegex(apl_js(f"JSON.stringify([{', '.join(names)}])"), JUDGING, "no word judges")

    def test_an_approved_dispute_says_its_bill_counts_as_typed(self):
        d = {"of": "bill", "bill": 7, "status": "decided", "outcome": "approved"}
        got = apl_js(f"(d => [aplBillStill(d, {{amount: 400}}), aplBillStill({{...d, outcome: 'partly'}}, {{amount: 400}}), aplBillStill(d, null),"
                     f" aplBillStill({{...d, outcome: 'upheld'}}, {{amount: 400}}), aplBillStill({{...d, status: 'sent', outcome: null}}, {{amount: 400}}),"
                     f" aplBillStill({{status: 'decided', outcome: 'approved'}}, null)])({json.dumps(d)})")
        said = "Costs still has its bill as you typed it in, $400.00. If the provider changed it, change its amount under Bills."
        self.assertEqual(got, [said, said, "", "", "", ""])

    def test_a_removed_bills_disputes_are_told_apart(self):
        got = apl_js("[{of: 'bill', amount: 85, ref: 'PR-1'}, {of: 'bill', amount: 0, ref: null}, {of: 'bill'}, {amount: 260, ref: 'AP-1'}].map(aplMoneyLine)")
        self.assertEqual(got, ["In question: $85.00 · Provider's reference: PR-1", "In question: $0.00", "", "In question: $260.00 · Plan's reference: AP-1"])

    def test_a_disputes_next_level_body(self):
        nxt = apl_js('aplNextBody({id: 5, of: "bill", bill: 3, rule: "other", level: "provider", next_level: "independent", care: null,'
                     ' days: {file: 30, decide: null}, decided: "2026-06-20", amount: 85})')
        self.assertEqual(nxt, {"of": "bill", "bill": 3, "rule": "other", "level": "independent", "care": None, "days": {"file": 30, "decide": None},
                               "status": "drafting", "denied": "2026-06-20", "prev": 5, "amount": 85})
        self.assertEqual(appeals.check(nxt)["level"], "independent", "a body the server keeps")

    def test_the_bill_chip_card_and_summary(self):
        s_ = {"id": 1, "of": "bill", "bill": 7, "rule": "other", "level": "provider", "status": "sent",
              "due": appeals.due(appeals.check({"of": "bill", "bill": 3, "rule": "other", "days": {"decide": 45}, "status": "sent", "filed": "2026-04-02"}))}
        got = apl_js('[[{status: "drafting"}, {status: "sent"}, {status: "withdrawn"}, {status: "decided", outcome: "approved"},'
                     ' {status: "decided", outcome: "partly"}, {status: "decided", outcome: "upheld"}].map(aplBillChip),'
                     ' [...aplBills([{id: 1, of: "bill", bill: 7, status: "decided"}, {id: 2, of: "bill", bill: 7, status: "sent"},'
                     ' {id: 3, of: "bill", bill: null}, {id: 4, claim: 9}])].map(([b, a]) => [b, a.id])]')
        self.assertEqual(got[0], ["Dispute: drafting", "Dispute: sent", "Dispute: withdrawn", "Dispute: approved", "Dispute: partly approved",
                                  "Dispute: upheld"])
        self.assertEqual(got[1], [[7, 2]], "each bill's latest dispute")
        got = apl_js(f"(s => [aplCardLine(s, {{prov: 'Lakeside Clinic (fictional)', ts: dayTs('2026-03-01')}}), aplCardLine(s, null).text,"
                     f" aplCardLine({{...s, level: 'independent', status: 'withdrawn', due: null}}, null).text])({json.dumps(s_)})")
        self.assertEqual(got[0], {"text": "Lakeside Clinic (fictional), Mar 1, 2026 · Sent · decision due by May 17, 2026", "past": ""})
        self.assertEqual(got[1:], ["A bill that was removed · Sent · decision due by May 17, 2026",
                                   "A bill that was removed · Independent dispute process · Withdrawn"])
        list_ = [{"status": "sent", "claim": 1, "amount": 260}, {"of": "bill", "bill": 7, "status": "sent", "amount": 85},
                 {"of": "bill", "bill": None, "status": "sent", "amount": 5}]
        costs, y, bills = [{"id": 1, "d": "2026-03-01"}], {"start": "2026-01-01", "end": "2026-12-31"}, [{"id": 7, "service": "2026-04-10"}]
        got = apl_js(f"(([l, c, y, b]) => [aplSumLine(l, c, y, b), aplSumLine([l[0]], c, y, b), aplSumLine(l, c, y)])"
                     f"({json.dumps([list_, costs, y, bills])})")
        self.assertEqual(got, ["Open appeals and disputes: 2 · $345 in question", "Open appeals: 1 · $260 in question", "Open appeals: 1 · $260 in question"])


def login(name):
    c = TestClient(main.app, base_url="http://testserver")
    r = c.post("/api/login", json={"username": name, "password": PW[name]}, headers=H)
    assert r.status_code == 200, r.text
    return c


if __name__ == "__main__":
    unittest.main()
