#!/usr/bin/env python3
"""Document rules and suggestions (documents 4, #1402): schema step DOC-3's doc_rules and documents.rules_run; the
matcher, a rule's checks, what a rule may set (ruled), the background runs on the OCR thread, suggestions from a
document's text, Apply and its Undo, export and restore. Fictional data only.

  python3 tests/test_doc_rules.py
"""
import contextlib, io, json, os, sys, tempfile, timeit, unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TMP = tempfile.mkdtemp(prefix="sanguity-doc-rules-test-")
os.environ.pop("SANGUITY_SAVED_SETTINGS", None)
os.environ.update(SANGUITY_DATA=TMP, SANGUITY_RECORDS=os.path.join(TMP, "records"), SANGUITY_BUILD=os.path.join(TMP, "no-build"),
                  SANGUITY_WATCH_FILE=os.path.join(TMP, "watch", "daily.json"), SANGUITY_LEGACY_WWW=os.path.join(TMP, "www"),
                  SANGUITY_BACKUPS=os.path.join(TMP, "backups"), PASSWORD_MIN_LENGTH="12",
                  SANGUITY_KEY_FILE=os.path.join(TMP, "keys", "data_key"),
                  SANGUITY_TESSERACT=os.path.join(TMP, "bin", "no-tesseract"), SANGUITY_TESSDATA=os.path.join(TMP, "tessdata"))
for d in ("records", "keys", "bin", "tessdata", "backups"):
    os.makedirs(os.path.join(TMP, d))
sys.path.insert(0, ROOT)

from fastapi.testclient import TestClient   # noqa: E402

from server import config, db as dbm, doccat, docrules, main, ocr, profiles as prof  # noqa: E402

db = None


def setUpModule():
    global db
    # weakened: the text-recognition worker isn't started; the rules' runs are called here as its turn calls them
    with contextlib.redirect_stdout(io.StringIO()), mock.patch.object(ocr, "start"):
        setUpModule.ctx = TestClient(main.app).__enter__()
    db = dbm.connect()


def tearDownModule():
    db.close()
    setUpModule.ctx.__exit__(None, None, None)


STEP = next(i for i, s in enumerate(dbm.SCHEMA, 1) if "CREATE TABLE doc_rules" in s)


def cols(con, table):
    return {r[1] for r in con.execute(f"PRAGMA table_info({table})")}


class Schema(unittest.TestCase):
    """Step DOC-3: doc_rules, a profile's (gone with it), and documents.rules_run, every older document done but those
    added on Documents, which wait for their suggestions."""

    def test_the_table_and_the_column(self):
        self.assertEqual(cols(db, "doc_rules"), {"id", "profile_id", "position", "body", "created_by", "created", "changed_by", "changed"})
        self.assertIn("rules_run", cols(db, "documents"))
        self.assertIn("doc_rules_profile", {r[1] for r in db.execute("PRAGMA index_list(doc_rules)")})
        self.assertIn("documents_rules_due", {r[1] for r in db.execute("PRAGMA index_list(documents)")})
        self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], len(dbm.SCHEMA))
        self.assertEqual(STEP, len(dbm.SCHEMA), "the last step")

    def test_a_profiles_deletion_takes_its_rules(self):
        pid = prof.create_profile(db, "Sam (fictional)")
        db.execute("INSERT INTO doc_rules(profile_id, position, body, created) VALUES(?, 1, 'b', 0)", (pid,))
        self.assertIn("doc_rules", prof.profile_tables(db))
        prof.delete_profile(db, pid)
        self.assertEqual(db.execute("SELECT COUNT(*) FROM doc_rules WHERE profile_id=?", (pid,)).fetchone()[0], 0)

    def test_older_documents_are_done_but_those_added_by_hand(self):
        folder = os.path.join(TMP, "before-doc-3")
        os.makedirs(folder)
        with mock.patch.multiple(config, DATA_DIR=folder, DB_PATH=os.path.join(folder, "sanguity.db")):
            with mock.patch.object(dbm, "SCHEMA", dbm.SCHEMA[:STEP - 1]):   # weakened: builds a database from before DOC-3
                dbm.init()
            old = dbm.connect()
            try:
                old.execute("INSERT INTO profiles(name, created) VALUES('Kim (fictional)', 0)")
                pid = old.execute("SELECT id FROM profiles").fetchone()[0]
                old.execute("INSERT INTO imports(id, profile_id, at, origin, format) VALUES(1, ?, 0, 'manual', 'documents'), "
                            "(2, ?, 0, 'upload', 'pdf')", (pid, pid))
                old.executemany("INSERT INTO documents(id, profile_id, path, ext, import_id) VALUES(?, ?, 'p', 'pdf', ?)",
                                [("a", pid, 1), ("b", pid, 2), ("c", pid, None)])
            finally:
                old.close()
            dbm.init()
            new = dbm.connect()
            try:
                self.assertEqual(new.execute("PRAGMA user_version").fetchone()[0], len(dbm.SCHEMA))
                self.assertEqual(dict(new.execute("SELECT id, rules_run FROM documents").fetchall()), {"a": 0, "b": 2, "c": 2})
            finally:
                new.close()



def r(match, words, field="either"):
    return docrules.compiled({"match": match, "field": field, "words": words, "tags": [1], "on": True})


p = docrules.prepared


class Matching(unittest.TestCase):
    """Whole words, capitals and spacing ignored, no patterns: a set lookup a word, a phrase searched among the
    document's words; the name and the text each made into words once."""

    def test_whole_words_any_case_and_spacing(self):
        self.assertTrue(docrules.matches(r("any", "Shield"), p("", "BLUE\n  shield plan")))
        self.assertFalse(docrules.matches(r("any", "shield"), p("", "shields")))
        self.assertTrue(docrules.matches(r("phrase", "blue shield"), p("", "Blue-Shield, Inc.")))
        self.assertFalse(docrules.matches(r("phrase", "blue shield"), p("", "blue big shield")))
        self.assertFalse(docrules.matches(r("phrase", "lue shiel"), p("", "blue shield")), "whole words only")

    def test_all_needs_every_word_in_either_place(self):
        self.assertTrue(docrules.matches(r("all", "dental claim"), p("Dental letter", "your claim")))
        self.assertFalse(docrules.matches(r("all", "dental claim", field="text"), p("Dental letter", "your claim")))
        self.assertFalse(docrules.matches(r("all", "dental claim"), p("Dental letter", "your bill")))

    def test_the_name_alone(self):
        self.assertTrue(docrules.matches(r("any", "eob", field="name"), p("EOB March", "")))
        self.assertFalse(docrules.matches(r("any", "eob", field="name"), p("letter", "eob")))

    def test_no_text_yet_finds_only_the_name(self):
        self.assertTrue(docrules.matches(r("phrase", "blue shield"), p("Blue Shield", None)))
        self.assertFalse(docrules.matches(r("phrase", "blue shield", field="text"), p("Blue Shield", None)))

    def test_ten_megabytes_against_a_hundred_rules(self):
        words = [f"w{n}x" for n in range(997)]
        out, size, i = [], 0, 0
        while size < 10_000_000:
            out.append(words[i % 997])
            size += len(out[-1]) + 1
            i += 1
        text = " ".join(out)[:10_000_000]
        rules = [docrules.compiled({"match": "any", "field": "either", "words": " ".join(f"q{n}z" for n in range(k * 20, k * 20 + 20)), "on": True})
                 for k in range(34)]
        rules += [docrules.compiled({"match": "all", "field": "either", "words": " ".join(f"q{n}z" for n in range(k * 20, k * 20 + 20)), "on": True})
                  for k in range(34, 67)]
        rules += [docrules.compiled({"match": "phrase", "field": "either", "words": (" ".join(f"q{n}z" for n in range(k, k + 60)))[:200], "on": True})
                  for k in range(33)]
        self.assertEqual(len(rules), 100)
        self.assertEqual(len(text), 10_000_000)

        def once():
            pp = docrules.prepared("name", text)
            return [docrules.matches(x, pp) for x in rules]
        self.assertEqual(once(), [False] * 100, "none of them match")
        t = min(timeit.timeit(once, number=1) for _ in range(2))
        self.assertLess(t, 2.0)   # (design §7: 10 MB × 100 rules within 2 s on CI; the best of two runs, Owner question 14)


def chk(**c):
    return docrules.check(c, {1, 2})


class Checking(unittest.TestCase):
    """A rule's checks, each refusal in the words a person reads."""

    def test_a_good_rule(self):
        self.assertEqual(chk(match="phrase", words="  Example   Health Plan ", tags=[2, 2], kind="insurance", **{"from": " Example Health Plan "}),
                         {"match": "phrase", "field": "either", "words": "Example Health Plan", "tags": [2], "kind": "insurance",
                          "from": "Example Health Plan", "on": True})
        self.assertEqual(chk(words="eob\u202e\x00 claim", field="name", on=False, tags=[1]),
                         {"match": "any", "field": "name", "words": "eob claim", "tags": [1], "on": False})

    def test_refusals_in_words(self):
        for change, known, said in (
                ({"match": "regex", "words": "a", "tags": [1]}, {1}, "A rule looks for any of its words, all of them, or a phrase."),
                ({"field": "body", "words": "a", "tags": [1]}, {1}, "A rule looks in the text, the file name, or both."),
                ({"words": "", "tags": [1]}, {1}, "Type at least one word for the rule to look for."),
                ({"words": "--", "tags": [1]}, {1}, "Type at least one word for the rule to look for."),
                ({"words": None, "tags": [1]}, {1}, "Type at least one word for the rule to look for."),
                ({"tags": [1]}, {1}, "Type at least one word for the rule to look for."),
                ({"words": "x" * 201, "tags": [1]}, {1}, "A rule's words are at most 200 characters."),
                ({"match": "any", "words": " ".join(f"w{n}" for n in range(21)), "tags": [1]}, {1}, "A rule looks for at most 20 words."),
                ({"words": "a"}, {1}, "A rule adds a tag, or sets a Kind or From."),
                ({"words": "a", "tags": [1] * 1 + list(range(3, 24))}, set(range(1, 30)), "A rule adds at most 20 tags."),
                ({"words": "a", "tags": [9]}, {1, 2}, "That tag isn't one of this profile's."),
                ({"words": "a", "tags": [True]}, {1}, "That tag isn't one of this profile's."),
                ({"words": "a", "tags": "1"}, {1}, "That tag isn't one of this profile's."),
                ({"words": "a", "kind": "key"}, {1}, "A rule can't make a document a key document: that's set one document at a time, with its legal kind."),
                ({"words": "a", "kind": "bogus"}, {1}, "A document's Kind is one of the list."),
                ({"words": "a", "from": "x" * 201}, {1}, "From is at most 200 characters."),
                ({"words": "a", "tags": [1], "on": "yes"}, {1}, "On is yes or no."),
                ({"words": "a", "tags": [1], "match": 3}, {1}, "A rule looks for any of its words, all of them, or a phrase."),
                ("rule", {1}, "There's nothing to change.")):
            with self.assertRaises(doccat.CatalogError, msg=change) as got:
                docrules.check(change, known)
            self.assertEqual(str(got.exception), said, change)
            self.assertIsInstance(got.exception, docrules.RuleError)

    def test_a_change_keeps_what_it_doesnt_say(self):
        was = chk(match="all", words="dental claim", tags=[1], kind="bill")
        self.assertEqual(docrules.check({"on": False}, {1}, was), {**was, "on": False})
        self.assertEqual(docrules.check({"kind": None, "from": "Example Dental"}, {1}, was),
                         {"match": "all", "field": "either", "words": "dental claim", "tags": [1], "from": "Example Dental", "on": True})
        with self.assertRaises(docrules.RuleError) as got:   # left with nothing to do
            docrules.check({"tags": [], "kind": ""}, {1}, was)
        self.assertEqual(str(got.exception), "A rule adds a tag, or sets a Kind or From.")
        gone = {**was, "tags": [7]}   # (Ruling 3) a tag deleted since stays in the rule: a change of something else keeps it
        self.assertEqual(docrules.check({"on": False}, {1}, gone)["tags"], [7])

    def test_a_phrase_may_be_long_but_not_any_or_all(self):
        words = " ".join(f"w{n}" for n in range(25))
        self.assertEqual(chk(match="phrase", words=words, tags=[1])["words"], words)
        with self.assertRaises(docrules.RuleError) as got:
            chk(match="all", words=words, tags=[1])
        self.assertEqual(str(got.exception), "A rule looks for at most 20 words.")
        self.assertEqual(chk(match="any", words=" ".join(["claim"] * 30), tags=[1])["match"], "any", "20 distinct words")

    def test_the_label(self):
        words = "Example Health Plan explanation of benefits, hospital stay, March 2026"   # 70 characters
        self.assertEqual(len(words), 70)
        self.assertEqual(docrules.label({"words": words}), words[:59].rstrip() + "…")
        self.assertLessEqual(len(docrules.label({"words": words})), 60)
        self.assertEqual(docrules.label({"words": "x" * 60}), "x" * 60)
        self.assertEqual(docrules.label({"words": "Example Health Plan"}), "Example Health Plan")


if __name__ == "__main__":
    unittest.main(verbosity=2)
