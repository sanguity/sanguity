#!/usr/bin/env python3
"""Document rules and suggestions (documents 4, #1402): schema step DOC-3's doc_rules and documents.rules_run; the
matcher, a rule's checks, what a rule may set (ruled), the background runs on the OCR thread, suggestions from a
document's text, Apply and its Undo, export and restore. Fictional data only.

  python3 tests/test_doc_rules.py
"""
import contextlib, datetime, io, json, logging, os, sys, tempfile, timeit, unittest, zipfile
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

from server import accounts, clock, config, crypto, db as dbm, diagnostic, doc_add, doccat, docrules, docsuggest, documents, export, main, ocr, pdfdoc  # noqa: E402
from server import profiles as prof, records, uploads  # noqa: E402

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
        self.assertEqual(STEP, 74, "DOC-3 is version 74")   # later steps are other slices': a position pin, as test_visitprep:208 (owner OK 2026-12-18)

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
        for text in ("R\u00e9sum\u00e9 clinique", "Re\u0301sume\u0301 clinique", "RESUME CLINIQUE"):   # accents, however they're stored, or none
            for words in ("r\u00e9sum\u00e9 clinique", "re\u0301sume\u0301 clinique", "resume clinique"):
                for how in ("all", "phrase"):
                    self.assertTrue(docrules.matches(r(how, words), p("", text)), (how, words, text))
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



PW = "harbour lantern pebble crow"   # fictional
H = {"X-Sanguity": "1"}
ROLES = {"robin": None, "eddie": "editor", "vera": "viewer", "stan": None}   # robin owns each profile; stan's isn't shared
UID, CLIENT = {}, {}
INSURER = "Example Health Plan"   # fictional
RULE = {"match": "phrase", "words": INSURER, "kind": "insurance", "from": INSURER}   # its tags: the profile's Insurance


def signed_in():
    """The four accounts, each signed in once for the module."""
    if not UID:
        for n in ROLES:
            UID[n] = accounts.create(db, n, password=PW)[0]
        for n in ROLES:
            c = TestClient(main.app)
            r = c.post("/api/login", json={"username": n, "password": PW}, headers=H)
            assert r.status_code == 200, r.text
            CLIENT[n] = c
    return CLIENT


class RouteCase(unittest.TestCase):
    """A profile of robin's of its own, shared with eddie (editor) and vera (viewer), with the tags Insurance and
    Dental."""
    name = "Robin (fictional)"

    @classmethod
    def setUpClass(cls):
        cls.c = signed_in()
        cls.pid = prof.create_profile(db, cls.name, owner_id=UID["robin"])
        for n, role in ROLES.items():
            if role:
                db.execute("INSERT INTO memberships(user_id, profile_id, role) VALUES(?, ?, ?)", (UID[n], cls.pid, role))
        with dbm.transaction(db):
            cls.ins = doccat.make_tag(db, cls.pid, "Insurance (fictional)", 2)["id"]
            cls.den = doccat.make_tag(db, cls.pid, "Dental (fictional)", 0)["id"]
        cls.base = f"/api/profiles/{cls.pid}/doc-rules"

    def call(self, who, method, url, body=None):
        c = self.c[who] if who else TestClient(main.app)
        return c.request(method, url, json=body, headers=H) if body is not None else c.request(method, url, headers=H)

    def logged(self, pid=None):
        return [(r["action"], json.loads(crypto.dec(r["detail"])) if r["detail"] else None)
                for r in db.execute("SELECT action, detail FROM activity WHERE profile_id=? ORDER BY id", (pid or self.pid,))]

    def clear_rules(self):
        with dbm.transaction(db):
            db.execute("DELETE FROM doc_rules WHERE profile_id=?", (self.pid,))
            records._bump(db, self.pid)

    def make_rule(self, **more):
        r = self.call("eddie", "POST", self.base, {**RULE, "tags": [self.ins], **more})
        self.assertEqual(r.status_code, 201, r.text)
        return r.json()["rules"][-1]["id"]


class Routes(RouteCase):
    """GET (viewers), POST, PUT (a change, or a move) and DELETE (editors) of …/doc-rules: each write logged as a count,
    the records' revision moved (the drawer names a rule by its label), refusals in words."""
    name = "Robin, rules (fictional)"

    def setUp(self):
        self.clear_rules()

    def test_make_list_change_move_delete(self):
        r = self.call("eddie", "POST", self.base, {"match": "phrase", "words": INSURER, "tags": [self.ins], "kind": "insurance"})
        self.assertEqual(r.status_code, 201, r.text)
        a = r.json()["rules"][0]["id"]
        self.assertEqual(r.json(), {"rules": [{"id": a, "label": INSURER, "match": "phrase", "field": "either", "words": INSURER,
                                               "tags": [self.ins], "kind": "insurance", "on": True}]})
        r = self.call("eddie", "POST", self.base, {"match": "any", "words": "dentist dental", "tags": [self.den]})
        self.assertEqual(r.status_code, 201, r.text)
        b = r.json()["rules"][1]["id"]
        r = self.call("eddie", "PUT", f"{self.base}/{b}", {"move": "up"})
        self.assertEqual((r.status_code, [x["id"] for x in r.json()["rules"]]), (200, [b, a]), r.text)
        r = self.call("eddie", "PUT", f"{self.base}/{b}", {"move": "up"})   # first already: nothing changes
        self.assertEqual((r.status_code, [x["id"] for x in r.json()["rules"]]), (200, [b, a]), r.text)
        r = self.call("eddie", "PUT", f"{self.base}/{b}", {"move": "down"})
        self.assertEqual([x["id"] for x in r.json()["rules"]], [a, b])
        r = self.call("eddie", "PUT", f"{self.base}/{b}", {"move": "up"})
        r = self.call("eddie", "PUT", f"{self.base}/{a}", {"on": False, "from": INSURER})
        self.assertEqual(r.status_code, 200, r.text)
        got = {x["id"]: x for x in r.json()["rules"]}
        self.assertEqual((got[a]["on"], got[a]["from"], got[a]["kind"]), (False, INSURER, "insurance"))
        mine = r.json()["rules"]
        r = self.call("vera", "GET", self.base)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["rules"], mine)
        self.assertEqual(r.json()["tags"], [{"id": self.den, "name": "Dental (fictional)", "colour": 0},
                                            {"id": self.ins, "name": "Insurance (fictional)", "colour": 2}])
        kinds = r.json()["kinds"]
        self.assertEqual(kinds[0], {"id": "letter", "name": "Letter"})
        self.assertNotIn("key", [k["id"] for k in kinds])
        self.assertEqual(len(kinds), 11)   # documents.KINDS but key; claim appeals 1a (#1673) adds Appeal
        r = self.call("eddie", "DELETE", f"{self.base}/{b}")
        self.assertEqual((r.status_code, [x["id"] for x in r.json()["rules"]]), (200, [a]), r.text)
        r = self.call("eddie", "PUT", f"{self.base}/{a}", {})
        self.assertEqual((r.status_code, r.json()["detail"]), (400, "There's nothing to change."))
        r = self.call("eddie", "PUT", f"{self.base}/{a}", {"tags": [], "kind": None, "from": ""})
        self.assertEqual((r.status_code, r.json()["detail"]), (400, "A rule adds a tag, or sets a Kind or From."))

    def test_roles(self):
        a = self.make_rule()
        for who, want in (("vera", 403), ("stan", 404), (None, 401)):
            self.assertEqual(self.call(who, "POST", self.base, {**RULE, "tags": [self.ins]}).status_code, want, who)
            self.assertEqual(self.call(who, "PUT", f"{self.base}/{a}", {"on": False}).status_code, want, who)
            self.assertEqual(self.call(who, "DELETE", f"{self.base}/{a}").status_code, want, who)
        self.assertEqual(self.call("stan", "GET", self.base).status_code, 404)
        self.assertEqual(self.call(None, "GET", self.base).status_code, 401)
        other = prof.create_profile(db, "Stan's (fictional)", owner_id=UID["stan"])
        with dbm.transaction(db):
            theirs = docrules.make(db, other, {"words": "fictional", "kind": "letter"}, UID["stan"])
        for method, body in (("PUT", {"on": False}), ("DELETE", None)):
            r = self.call("eddie", method, f"{self.base}/{theirs}", body)
            self.assertEqual((r.status_code, r.json()["detail"]), (404, "That rule isn't one of this profile's."), method)
        r = self.call("eddie", "PUT", f"{self.base}/{2 ** 70}", {"on": False})
        self.assertEqual((r.status_code, r.json().get("detail")), (404, "That rule isn't one of this profile's."))
        self.assertEqual(self.call("eddie", "PUT", f"{self.base}/abc", {"on": False}).status_code, 422)
        self.assertEqual(self.call("eddie", "PUT", f"{self.base}/{a}", {"move": "sideways"}).status_code, 422)
        self.assertEqual(self.call("eddie", "POST", self.base, {**RULE, "tags": [True]}).status_code, 422)
        self.assertEqual(self.call("eddie", "POST", self.base, {**RULE, "tags": [self.ins], "on": "yes"}).status_code, 422)
        self.assertEqual(docrules.listing(db, other)[0]["on"], True, "another profile's rule left as it was")
        r = self.call("eddie", "POST", self.base, {**RULE, "tags": [self.ins], "kind": "key"})
        self.assertEqual((r.status_code, r.json()["detail"]),
                         (400, "A rule can't make a document a key document: that's set one document at a time, with its legal kind."))
        r = self.call("eddie", "POST", self.base, {**RULE, "tags": [999_999]})
        self.assertEqual((r.status_code, r.json()["detail"]), (400, "That tag isn't one of this profile's."))

    def test_the_caps(self):
        r = self.call("eddie", "POST", self.base, {**RULE, "words": "x" * 201})
        self.assertEqual((r.status_code, r.json()["detail"]), (400, "A rule's words are at most 200 characters."))
        self.assertEqual(self.call("eddie", "POST", self.base, {**RULE, "words": "x" * 401}).status_code, 422,
                         "twice the cap is the request's own limit")
        with dbm.transaction(db):
            for i in range(docrules.MOST):
                docrules.make(db, self.pid, {"words": f"fictional{i}", "kind": "letter"}, UID["robin"])
        r = self.call("eddie", "POST", self.base, {**RULE, "tags": [self.ins]})
        self.assertEqual((r.status_code, r.json()["detail"]), (400, "A profile has at most 100 document rules."))
        self.assertEqual(len(docrules.listing(db, self.pid)), docrules.MOST)

    def test_logged_as_counts(self):
        before = len(self.logged())
        a = self.make_rule()
        self.call("eddie", "PUT", f"{self.base}/{a}", {"on": False})
        self.call("eddie", "PUT", f"{self.base}/{a}", {"move": "up"})
        self.call("eddie", "DELETE", f"{self.base}/{a}")
        got = self.logged()[before:]
        self.assertEqual(got, [("documents", {"change": "rule", "count": 1})] * 4)
        self.assertNotIn("Example", json.dumps(got))
        self.call("eddie", "PUT", f"{self.base}/{a}", {"on": True})   # (gone: refused, nothing logged)
        self.assertEqual(len(self.logged()), before + 4)

    def test_reading_the_rules_never_puts_the_records_together(self):
        self.make_rule()
        with mock.patch.object(records, "_assemble", side_effect=AssertionError("the records were put together")):  # weakened: any assemble fails the read
            r = self.call("vera", "GET", self.base)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(len(r.json()["rules"]), 1)

    def test_a_rule_write_moves_the_records_revision(self):
        rev = lambda: db.execute("SELECT records_rev FROM profiles WHERE id=?", (self.pid,)).fetchone()[0]   # noqa: E731
        before = rev()
        a = self.make_rule()
        self.assertGreater(rev(), before)
        for method, body in (("PUT", {"on": False}), ("DELETE", None)):
            before = rev()
            self.assertEqual(self.call("eddie", method, f"{self.base}/{a}", body).status_code, 200)
            self.assertGreater(rev(), before, method)

    def test_sealed_at_rest(self):
        self.make_rule()
        body = db.execute("SELECT body FROM doc_rules WHERE profile_id=?", (self.pid,)).fetchone()[0]
        self.assertTrue(body.startswith(crypto.FIELD))
        self.assertNotIn("Example", body)



def ins_rule(rid=10, position=1, **more):
    return docrules.compiled({"match": "phrase", "words": INSURER, "field": "either", "tags": [1], "kind": "insurance",
                              "from": INSURER, "on": True, **more}, rid, position)


class Running(unittest.TestCase):
    """What a rule may set (docrules.run, Spec 3-4): nothing a person set, never filed, never a Key document's Kind; the
    first rule in order wins; each choice recorded in ruled."""
    pp = docrules.prepared("Letter", "From Example Health Plan.")
    ruled = {"kind": [10, "insurance"], "from": [10, INSURER], "tags": {"1": 10}}

    def test_a_new_insurance_letter_is_tagged(self):
        self.assertEqual(docrules.run([ins_rule()], {"kind": "other", "filed": False}, self.pp, {1}),
                         ({"kind": "insurance", "from": INSURER, "tags": [1], "filed": False, "ruled": self.ruled},
                          {"kind": True, "from": True, "tags": [1]}))

    def test_a_persons_change_survives_the_rule_running_again(self):
        mine = {"kind": "insurance", "from": INSURER, "tags": [1], "filed": True, "ruled": self.ruled}
        nothing = {"kind": False, "from": False, "tags": []}
        for change in ({"kind": "letter"}, {"tags": []}, {"from": None}, {"kind": "letter", "tags": [], "from": None}):
            body = {k: v for k, v in {**mine, **change}.items() if v is not None}
            if body.get("tags") == []:
                del body["tags"]
            self.assertEqual(docrules.run([ins_rule()], body, self.pp, {1}), (body, nothing), change)
        same = {**mine}   # nothing changed: nothing to do either
        self.assertEqual(docrules.run([ins_rule()], same, self.pp, {1}), (same, nothing))

    def test_a_filed_documents_own_fields_are_its_persons(self):
        out, did = docrules.run([ins_rule()], {"kind": "report", "filed": True}, self.pp, {1})
        self.assertEqual((out["kind"], did["kind"], out["from"], out["tags"]), ("report", False, INSURER, [1]))
        out, did = docrules.run([ins_rule()], {"filed": True}, self.pp, {1})
        self.assertEqual((out["kind"], did["kind"]), ("insurance", True))
        out, did = docrules.run([ins_rule()], {}, self.pp, {1})   # a portal's document, no row yet
        self.assertEqual(out, {"kind": "insurance", "from": INSURER, "tags": [1], "ruled": self.ruled})
        self.assertNotIn("filed", out)
        out, _ = docrules.run([ins_rule()], {"kind": "other", "filed": False, "from": "Someone (fictional)", "tags": [2]}, self.pp, {1, 2})
        self.assertEqual((out["kind"], out["from"], out["tags"]), ("insurance", INSURER, [2, 1]), "nothing in the Inbox is a person's")

    def test_a_letter_of_an_appeal_keeps_its_kind_in_the_inbox(self):
        out, did = docrules.run([ins_rule()], {"kind": "appeal", "filed": False}, self.pp, {1})
        self.assertEqual((out["kind"], did["kind"], "kind" in out["ruled"], out["from"], out["tags"]), ("appeal", False, False, INSURER, [1]))
        out, did = docrules.run([ins_rule()], {"kind": "appeal", "filed": True}, self.pp, {1})
        self.assertEqual((out["kind"], did["kind"]), ("appeal", False))

    def test_an_appeal_a_rule_set_can_be_corrected_by_that_rule(self):
        out, did = docrules.run([ins_rule()], {"kind": "appeal", "filed": False, "ruled": {"kind": [10, "appeal"]}}, self.pp, {1})
        self.assertEqual((out["kind"], did["kind"]), ("insurance", True))

    def test_the_first_rule_wins(self):
        bill = ins_rule(11, 0, kind="bill", tags=[], **{"from": ""})
        out, _ = docrules.run([ins_rule(10, 1), bill], {"filed": True}, self.pp, {1})
        self.assertEqual((out["kind"], out["ruled"]["kind"]), ("bill", [11, "bill"]))
        self.assertEqual(out["ruled"]["from"], [10, INSURER], "a field the first doesn't set, the next may")
        off = ins_rule(11, 0, kind="bill", tags=[], words="nothing here", **{"from": ""})   # 11 no longer matches
        again, did = docrules.run([ins_rule(10, 1), off], out, self.pp, {1})
        self.assertEqual((again["kind"], did["kind"]), ("bill", False), "held by an earlier rule, matching or not")
        off_too = ins_rule(11, 0, kind="bill", tags=[], on=False, **{"from": ""})
        self.assertEqual(docrules.run([ins_rule(10, 1), off_too], out, self.pp, {1})[0]["kind"], "bill", "an off rule holds its place")
        for holder in (99, 12):   # a deleted rule's, or a later one's
            body = {"kind": "letter", "filed": True, "ruled": {"kind": [holder, "letter"]}}
            later = ins_rule(12, 5, kind="letter", words="nothing here")
            out, did = docrules.run([ins_rule(10, 1), later], body, self.pp, {1})
            self.assertEqual((out["kind"], out["ruled"]["kind"], did["kind"]), ("insurance", [10, "insurance"], True), holder)

    def test_rules_never_file_and_never_touch_a_key_document(self):
        body = {"kind": "key", "keyKind": "poa", "filed": False}
        out, did = docrules.run([ins_rule()], body, self.pp, {1})
        self.assertEqual((out["kind"], out["keyKind"], out["filed"], did["kind"]), ("key", "poa", False, False))
        self.assertEqual((out["from"], out["tags"]), (INSURER, [1]))
        for was in ({"filed": True}, {}, {"filed": False}):
            out, _ = docrules.run([ins_rule()], was, self.pp, {1})
            self.assertEqual(out.get("filed", "none"), was.get("filed", "none"))

    def test_an_off_rule_doesnt_run_but_apply_runs_it(self):
        off = ins_rule(on=False)
        self.assertEqual(docrules.run([off], {"filed": True}, self.pp, {1})[0], {"filed": True})
        out, did = docrules.run([off, ins_rule(11, 2, kind="bill")], {"filed": True}, self.pp, {1}, only=10)
        self.assertEqual((out["kind"], did["tags"]), ("insurance", [1]))

    def test_tags_the_profile_no_longer_has_are_skipped_and_at_most_50(self):
        out, did = docrules.run([ins_rule(tags=[1, 2])], {"filed": True}, self.pp, {2})
        self.assertEqual((out["tags"], did["tags"]), ([2], [2]))
        full = {"filed": True, "tags": list(range(100, 150))}
        out, did = docrules.run([ins_rule(tags=[1])], full, self.pp, {1})
        self.assertEqual((len(out["tags"]), did["tags"]), (50, []))

    def test_the_rule_must_match(self):
        self.assertEqual(docrules.run([ins_rule()], {"filed": False}, docrules.prepared("Letter", "Dental"), {1}),
                         ({"filed": False}, {"kind": False, "from": False, "tags": []}))

    def test_served_ruled(self):
        body = {"kind": "insurance", "from": "Someone else (fictional)", "tags": [1, 3],
                "ruled": {"kind": [10, "insurance", "0123456789abcdef", "other", None], "from": [10, INSURER],
                          "tags": {"1": [10, "0123456789abcdef"], "2": 10, "3": 99}, "made": "0123456789abcdef"}}
        self.assertEqual(docrules.served_ruled(body, {10}, {1, 2, 3}), {"kind": 10, "tags": {"1": 10}})
        self.assertIsNone(docrules.served_ruled(body, {11}, {1, 2, 3}))
        self.assertIsNone(docrules.served_ruled({"kind": "letter"}, {10}, {1}))
        self.assertIsNone(docrules.served_ruled({"ruled": "damaged"}, {10}, {1}))
        for tags in ([["1", 10]], "1", 5, None):   # a ruled whose tags aren't an object: nothing of them, never an error
            self.assertEqual(docrules.served_ruled({"kind": "letter", "tags": [1], "ruled": {"kind": [10, "letter"], "tags": tags}},
                                                   {10}, {1}), {"kind": 10}, tags)
        self.assertEqual(docrules.served_ruled({"tags": [1, 2], "ruled": {"tags": {"1": 10, 2: 10}}}, {10}, {1, 2}), {"tags": {"1": 10}})
        self.assertEqual(docrules.served_ruled({"tags": "1", "ruled": {"tags": {"1": 10}}}, {10}, {1}), None)



DAY = "2026-10-14"


def dataset(folder, events, files):
    """A folder as an import reads it: data.json with the events, each holding its file (details of type "file")."""
    os.makedirs(folder, exist_ok=True)
    for name, data in files.items():
        with open(os.path.join(folder, name), "wb") as f:
            f.write(data)
    with open(os.path.join(folder, "data.json"), "w", encoding="utf-8") as f:
        json.dump({"events": events, "details": {str(e["id"]): {"type": "file", "url": n} for e, n in zip(events, files)},
                   "labs": [], "costs": []}, f)
    return folder


class Served(RouteCase):
    """The records carry each document's doc.ruled (live rules, values still theirs), the rules' docRules, and an Inbox
    document's doc.suggest; a Details change takes "suggest": false and nothing else of either."""
    name = "Robin, served (fictional)"
    KEY = "fhir:DocumentReference/served-1"

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        prof.import_dataset(db, cls.pid, dataset(os.path.join(TMP, "served-set"),
                            [{"id": 1, "t": DAY + "T09:00:00", "k": "document", "title": "Plan letter", "key": cls.KEY}],
                            {"plan.pdf": b"%PDF-1.4 a fictional plan letter"}))

    def setUp(self):
        self.clear_rules()
        with dbm.transaction(db):
            db.execute("DELETE FROM doc_catalog WHERE profile_id=?", (self.pid,))
            records._bump(db, self.pid)

    def served(self):
        data = json.loads(records.served(db, self.pid))
        return data, next(e for e in data["events"] if e.get("title") == "Plan letter")

    def put(self, body):
        with dbm.transaction(db):
            doccat.put(db, self.pid, self.KEY, body, None)

    def test_the_records_carry_ruled_and_the_rules(self):
        a = self.make_rule()
        self.put({"kind": "insurance", "from": INSURER, "tags": [self.ins], "filed": True,
                  "ruled": {"kind": [a, "insurance"], "from": [a, INSURER], "tags": {str(self.ins): a}}})
        data, e = self.served()
        self.assertEqual(e["doc"]["ruled"], {"kind": a, "from": a, "tags": {str(self.ins): a}})
        self.assertEqual(data["docRules"], [{"id": a, "label": INSURER, "on": True}])
        self.assertEqual(e["doc"]["kind"], "insurance")
        self.assertNotIn("suggest", e["doc"])
        r = self.call("eddie", "PUT", f"/api/profiles/{self.pid}/documents/{self.doc_id()}/details", {"kind": "letter"})
        self.assertEqual(r.status_code, 200, r.text)
        _, e = self.served()
        self.assertEqual(e["doc"]["ruled"], {"from": a, "tags": {str(self.ins): a}}, "a person's Kind isn't the rule's")
        self.assertEqual(doccat.row(db, self.pid, self.KEY)["body"]["ruled"]["kind"], [a, "insurance"], "kept, to tell it's the person's")
        self.assertEqual(self.call("eddie", "DELETE", f"{self.base}/{a}").status_code, 200)
        data, e = self.served()
        self.assertNotIn("ruled", e["doc"])
        self.assertNotIn("docRules", data)

    def doc_id(self):
        return next(d for d, x in records.document_list(db, self.pid)[1].items() if x["title"] == "Plan letter")

    def test_a_suggestion_is_served_only_in_the_inbox(self):
        sg = {"title": "Crown appointment", "date": "2026-10-26", "from": "Dr. Avery Lin"}
        self.put({"kind": "other", "filed": False, "suggest": sg})
        self.assertEqual(self.served()[1]["doc"]["suggest"], sg)
        self.put({"kind": "other", "filed": True, "suggest": sg})
        self.assertNotIn("suggest", self.served()[1]["doc"])
        self.put({"kind": "other", "filed": False, "suggest": False})
        self.assertNotIn("suggest", self.served()[1]["doc"])
        self.put({"kind": "other", "suggest": sg})   # (a portal's document: no Inbox)
        self.assertNotIn("suggest", self.served()[1]["doc"])

    def test_clean_takes_suggest_false_only(self):
        was = {"filed": False, "suggest": {"title": "x"}, "ruled": {"kind": [1, "letter"]}, "kind": "letter"}
        self.assertIs(doccat.clean({"suggest": False}, set(), was)["suggest"], False)
        for bad in ({"title": "y"}, True, "no", None):
            with self.assertRaises(doccat.CatalogError) as got:
                doccat.clean({"suggest": bad}, set(), was)
            self.assertEqual(str(got.exception), "There's nothing to change.")
        self.assertEqual(doccat.clean({"note": "n"}, set(), was), {**was, "note": "n"}, "ruled and suggest kept by any other change")
        self.assertEqual(doccat.clean({"ruled": {}, "kind": "bill"}, set(), was)["ruled"], was["ruled"], "ruled is never a change's")


    def doc_row(self):
        return doccat.row(db, self.pid, self.KEY)["body"]

    def details(self, **body):
        return self.call("eddie", "PUT", f"/api/profiles/{self.pid}/documents/{self.doc}/details", body)

    @property
    def doc(self):
        e = self.served()[1]
        return documents.DOC_URL.search(json.loads(records.details(db, self.pid, [e["id"]])[0])["details"][str(e["id"])]["url"]).group(1)

    def test_saving_details_keeps_a_tag_added_since_the_page_loaded(self):
        a = self.make_rule()
        self.put({"kind": "insurance", "tags": [self.ins], "filed": True, "ruled": {"kind": [a, "insurance"], "tags": {str(self.ins): a}}})
        r = self.details(add_tags=[self.den])   # the page loaded before the rule's Insurance was there, and ticks Dental
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(self.doc_row()["tags"], [self.ins, self.den])
        self.assertEqual(self.doc_row()["ruled"]["tags"], {str(self.ins): a}, "the rule's tag is still the rule's")
        self.assertEqual(self.details(remove_tags=[self.den]).status_code, 200)
        self.assertEqual(self.doc_row()["tags"], [self.ins])
        self.assertEqual(self.details(remove_tags=[self.den], add_tags=[self.den, self.den]).status_code, 200)   # as the row is now
        self.assertEqual(self.doc_row()["tags"], [self.ins], "unticked wins")
        for bad in ({"add_tags": [999999]}, {"add_tags": [True]}):
            self.assertEqual(self.details(**bad).status_code, 400 if bad != {"add_tags": [True]} else 422, bad)
        self.assertEqual(self.details(remove_tags=[999999], note="typed").status_code, 200, "a tag deleted since, or another profile's, is nothing to untick")
        self.assertEqual(self.doc_row()["note"], "typed")
        self.assertEqual(self.doc_row()["tags"], [self.ins])
        self.assertEqual(self.details(tags=[self.den]).status_code, 200, "the whole list, from an older page")
        self.assertEqual(self.doc_row()["tags"], [self.den])

    def test_details_changed_away_and_back_is_the_persons(self):
        a = self.make_rule()
        self.put({"kind": "insurance", "from": INSURER, "tags": [self.ins], "filed": True,
                  "ruled": {"kind": [a, "insurance"], "from": [a, INSURER], "tags": {str(self.ins): a}}})
        self.assertEqual(self.details(kind="bill", **{"from": "Me"}, remove_tags=[self.ins]).status_code, 200)
        self.assertEqual(self.details(kind="insurance", **{"from": INSURER}, add_tags=[self.ins]).status_code, 200)
        self.assertNotIn("ruled", self.doc_row(), "chosen again by the person: no longer the rule's")
        self.put({"kind": "insurance", "from": INSURER, "tags": [self.ins], "filed": True,
                  "ruled": {"kind": [a, "insurance"], "from": [a, INSURER], "tags": {str(self.ins): a}}})
        self.assertEqual(self.details(kind="letter", **{"from": "Me"}).status_code, 200)
        self.assertEqual(self.doc_row()["ruled"]["kind"], [a, "insurance"], "a different value keeps the entry")

    def test_a_choice_that_equals_a_rules_is_the_persons(self):
        a = self.make_rule()
        ruled = {"kind": [a, "insurance"], "from": [a, INSURER], "tags": {str(self.ins): a, str(self.den): a}}
        body = {"kind": "insurance", "from": INSURER, "tags": [self.ins, self.den], "filed": True, "ruled": ruled}
        self.put(body)
        r = self.call("eddie", "POST", f"/api/profiles/{self.pid}/documents/bulk", {"docs": [self.doc], "kind": "insurance", "add_tags": [self.ins]})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(self.doc_row()["ruled"], {"from": [a, INSURER], "tags": {str(self.den): a}})


T = datetime.date(2026, 12, 18)
NAMES = ["Dr. Lin", "Dr. Avery Lin", "Harbour Dental", "Lab"]


class Suggesting(unittest.TestCase):
    """docsuggest (Spec 5): a date, who it's from and a title from a document's own text, for filing it only: the
    document's own words, a date in it, or a name the records already hold."""

    def test_the_first_full_date_never_after_today(self):
        date = docsuggest.date
        self.assertEqual(date("Seen 10/26/2026 and 2026-11-02", T), "2026-10-26")
        for text in ("Oct 26, 2026", "October 26 2026", "26 October 2026", "2026-10-26", "Oct. 26, 2026",
                     "October 26th, 2026", "26 Oct 2026"):
            self.assertEqual(date(text, T), "2026-10-26", text)
        self.assertEqual(date("Sept 9, 2026", T), "2026-09-09")
        self.assertEqual(date("Next visit 01/02/2027. Written 2026-10-26", T), "2026-10-26", "one after today passed by")
        self.assertEqual(date("2026-12-18", T), "2026-12-18", "today itself")
        self.assertIsNone(date("13/45/2026", T))
        self.assertIsNone(date("02/30/2026 and 1899-01-01", T))
        self.assertEqual(date("Date of birth: 04/05/1960  Letter of 11/30/2026", T), "2026-11-30")
        self.assertEqual(date("DOB 04/05/1960. This letter was written 11/30/2026", T), "2026-11-30")
        self.assertIsNone(date("DOB 04/05/1960, seen 11/30/2026", T), "within 24 characters of \"dob\": passed by too")
        self.assertEqual(date("Born:\n4 May 1960\nPrinted 2026-11-30", T), "2026-11-30")
        self.assertIsNone(date("x" * 2000 + " 2026-10-26", T), "only the first 2,000 characters")
        self.assertIsNone(date("", T))
        self.assertIsNone(date(None, T))

    def test_the_longest_name_of_the_records_as_whole_words(self):
        self.assertEqual(docsuggest.provider("Dear patient, Dr. Avery Lin writes", NAMES), "Dr. Avery Lin")
        self.assertEqual(docsuggest.provider("Dear patient, DR LIN writes", NAMES), "Dr. Lin")
        self.assertIsNone(docsuggest.provider("Dr. Lindqvist", NAMES))
        self.assertIsNone(docsuggest.provider("Results from the Lab", NAMES), "3 letters are never enough")
        self.assertIsNone(docsuggest.provider("", NAMES))
        self.assertEqual(docsuggest.provider("Harbour Dental and Dr. Lin", ["Dr. Lin", "Harbour Dental", "x" * 201]), "Harbour Dental")

    def test_the_title_is_the_first_line_that_reads_as_one(self):
        self.assertEqual(docsuggest.title("12/01/2026\n555-867-5309\n42 Harbour Road\nPO Box 12\nCrown appointment\nMore"),
                         "Crown appointment")
        self.assertIsNone(docsuggest.title("OK\nA"))
        self.assertEqual(docsuggest.title("Long " + "x" * 76 + "\nShort title here"), "Short title here", "81 characters passed by")
        self.assertEqual(docsuggest.title("Anytown, CA 90210\nVisit summary"), "Visit summary")
        for line in ("Tel. 555 0100 ext", "Fax: (555) 867-5309", "Phone line", "P.O. Box 7 Anytown", "Oct 26, 2026 visit",
                     "1-2-3-4 ab cd", "12B Harbour Lane"):
            self.assertIsNone(docsuggest.title(line), line)
        for line in ("Telehealth visit summary", "Telemedicine follow-up", "Telephone consult notes", "Faxed copy of results",
                     "Phones and tablets policy"):   # tel, phone or fax as a word of their own, never the start of one
            self.assertEqual(docsuggest.title(line), line)
        for line in ("Tel: ask the front desk", "TEL front desk", "Phone - front desk", "Fax cover sheet"):
            self.assertIsNone(docsuggest.title(line), line)
        self.assertEqual(docsuggest.title("  Crown\t  appointment  "), "Crown appointment", "whitespace folded")
        self.assertEqual(docsuggest.title("DR. AVERY LIN\nCrown appointment", NAMES), "Crown appointment", "a letterhead's name is who it's from")
        self.assertEqual(docsuggest.title("DR. AVERY LIN\nCrown appointment"), "DR. AVERY LIN")

    def test_the_persons_own_name_is_never_the_title(self):
        me = "Dana Rivera"
        for line in ("Dana Rivera", "DANA Q. RIVERA", "Rivera, Dana", "Rivera, Dana Q", "Patient: Dana Rivera",
                     "Patient name: RIVERA, DANA", "Member name: Dana Rivera", "Re: Dana Rivera", "Dear Dana,",
                     "Dear Ms. Rivera:"):
            self.assertEqual(docsuggest.title(line + "\nCrown appointment", person=me), "Crown appointment", line)
        for line in ("Dana Rivera visit summary", "Rivera Dental Care", "Dear patient", "Re: crown appointment"):
            self.assertEqual(docsuggest.title(line, person=me), line)
        self.assertEqual(docsuggest.title("Dana Rivera"), "Dana Rivera", "no name known")
        self.assertEqual(docsuggest.suggest("Patient: Dana Rivera\nCrown appointment", [], T, {}, me), {"title": "Crown appointment"})

    def test_the_name_as_letters_and_forms_write_it_is_never_the_title(self):
        def t(text, me="Dana Rivera"):
            return docsuggest.title(text + "\nCrown appointment", person=me)
        for line in ("Dana Marie Rivera", "RIVERA, DANA MARIE", "Patient: Dana Marie Rivera", "Dana Anne Marie Rivera",
                     "To: Dana Rivera", "Attn: Dana Rivera", "Re: Patient Dana Rivera", "Patient's name: Dana Rivera",
                     "Patient\u2019s name: Dana Rivera", "Name of patient: Dana Rivera", "Subscriber: Dana Rivera",
                     "Subscriber (name): Dana Rivera", "Insured: Dana Rivera", "Regarding: Dana Rivera",
                     "Dear Mr. and Mrs. Rivera,", "Patient: Dana Rivera Age: 44", "Patient: Dana Rivera Sex: F",
                     "Member name:", "Patient's name:", "Name of patient:", "Member name:\n\nDana Rivera"):
            self.assertEqual(t(line), "Crown appointment", line)
        for me, line in (("Jos\u00e9 N\u00fa\u00f1ez", "Jose Nunez"), ("Jose Nunez", "Patient: Jos\u00e9 N\u00fa\u00f1ez"),
                         ("Jos\u00e9 N\u00fa\u00f1ez", "Jose\u0301 Nu\u0301n\u0303ez"),
                         ("Dana", "Patient: Rivera, Dana"), ("Dana", "Member name:\nRivera, Dana"),
                         ("Dana Rivera (me)", "Dana Marie Rivera")):
            self.assertEqual(t(line, me), "Crown appointment", (me, line))
        for line in ("Dana Rivera visit summary", "Rivera Dental Care", "Rivera Dana Dental Care", "Patient instructions",
                     "Member ID card", "To do before surgery", "Dear patient", "Re: crown appointment",
                     "Dana Rivera Age Related Changes", "Insured amounts explained"):
            self.assertEqual(docsuggest.title(line, person="Dana Rivera"), line)
        self.assertEqual(docsuggest.title("Welcome, Dana", person="Dana"), "Welcome, Dana", "no label: not known to be a surname")

    def test_a_salutations_comma_fields_and_longer_names(self):
        def t(line, me="Dana Rivera"):
            return docsuggest.title(line + "\nCrown appointment", person=me)
        for me, line in (("Dana Rivera", "Dear Dana Marie Rivera,"), ("Dana Rivera", "Dana Marie Rivera,"),
                         ("Dana Rivera", "Patient: Dana Rivera Sex: F"), ("Dana Rivera", "Member Age: 44"),
                         ("Dana", "Patient: Dana Rivera"), ("Dana", "Dear Dana Rivera,"), ("Dana", "Member name:\nDana Q Rivera"),
                         ("Dana Rivera Jr", "Dana Marie Rivera"), ("Dr. Dana Rivera", "Dana Marie Rivera"),
                         ("Dana Garcia Lopez", "GARCIA LOPEZ, DANA MARIE"), ("Dana Rivera-Lopez", "Rivera-Lopez, Dana Marie"),
                         ("Dana Rivera", "Guarantor: Dana Rivera"), ("Dana Rivera", "Account holder: Dana Rivera"),
                         ("Dana Rivera", "Guarantor name:")):
            self.assertEqual(t(line, me), "Crown appointment", (me, line))
        for me, line in (("Dana Rivera", "Patient age 5-11 vaccine consent form"), ("Dana Rivera", "Member ID 1234 replacement card"),
                         ("Dana Rivera", "Patient ID: how to find it"), ("Dana Rivera", "Patient sex: how we use it"),
                         ("Dana Rivera", "Rivera Dental Care"), ("Dana Rivera", "Rivera & Rivera, MD"), ("Hope", "Hope Medical Center"),
                         ("Ann Pap", "Pap test result"), ("Ann Barr", "Epstein Barr virus"), ("Dana", "Dear patient, welcome"),
                         ("Dana Rivera", "Account holder responsibilities")):
            self.assertEqual(docsuggest.title(line, person=me), line)

    def test_an_insurers_letter_is_titled_by_its_subject_not_its_addressee(self):
        letter = "\n".join(("Harbor Lantern Health Plan", "PO Box 4410", "Springfield, IL 62704", "", "Dana Marie Rivera",
                            "18 Juniper Court", "Springfield, IL 62704", "", "Dear Dana Marie Rivera,",
                            "Your coverage summary for next year"))
        self.assertEqual(docsuggest.title(letter, ["Harbor Lantern Health Plan"], "Dana Rivera"), "Your coverage summary for next year")

    def test_what_the_document_has_already_is_left_out(self):
        text = "Crown appointment\nSeen 10/26/2026 by Dr. Lin"
        self.assertEqual(docsuggest.suggest(text, NAMES, T, {"title": "crown appointment", "date": "2026-10-26", "from": ""}),
                         {"from": "Dr. Lin"})
        self.assertEqual(docsuggest.suggest(text, NAMES, T, {}), {"title": "Crown appointment", "date": "2026-10-26", "from": "Dr. Lin"})
        self.assertEqual(docsuggest.suggest(text, NAMES, T, {"from": "DR. LIN"}), {"title": "Crown appointment", "date": "2026-10-26"})
        self.assertEqual(docsuggest.suggest("", NAMES, T, {}), {})

    def test_only_filing_never_what_it_says(self):
        line = "Your results: HbA1c 9.1 high. Please call Dr. Lin."
        got = docsuggest.suggest(line, NAMES, T, {})
        self.assertLessEqual(set(got), {"title", "date", "from"})
        self.assertEqual(got, {"title": line, "from": "Dr. Lin"}, "the document's own line as written and a name the records hold: no words of the app's own")

    def test_names_of_the_records(self):
        data = {"events": [{"k": "visit", "who": "Dr. Avery Lin", "sub": "Harbour Dental · Lakeside Clinic", "doc": {"from": "Example Health Plan"}},
                           {"k": "lab", "who": "", "sub": "Not a place · Nor this"},
                           {"k": "imaging", "sub": "Riverside Imaging"}, {"k": "visit", "who": "dr. avery lin"}, "damaged",
                           {"k": "letter", "doc": {"from": "x" * 201}}]}
        self.assertEqual(sorted(docsuggest.names_of(data)),
                         ["Dr. Avery Lin", "Example Health Plan", "Harbour Dental", "Lakeside Clinic", "Riverside Imaging"])
        many = {"events": [{"k": "visit", "who": f"Dr. Fictional {n}"} for n in range(300)]}
        self.assertEqual(len(docsuggest.names_of(many)), 200)

    def test_an_exports_suggestion_is_checked(self):
        ok = {"date": "2026-10-26", "title": "Crown appointment", "from": "  Dr.   Lin "}
        self.assertEqual(docsuggest.from_export(ok), {**ok, "from": "Dr. Lin"})
        self.assertIs(docsuggest.from_export(False), False)
        for bad in (True, "x", {"date": "2026-02-30"}, {"title": "x" * 81}, {"from": "x" * 201}, {"note": "x"}, {"date": 3},
                    {"title": " \u202e "}, ["x"]):
            with self.assertRaises(ValueError, msg=bad) as got:
                docsuggest.from_export(bad)
            self.assertEqual(str(got.exception), "its suggestion isn't one Sanguity makes", bad)



def letter(words):
    """A one-page fictional letter, its bytes its own."""
    d = pdfdoc.Document(title="A fictional letter")
    d.page().text(50, 740, words, size=12)
    return d.output()


TODAY = mock.patch.object(clock, "today", return_value=T)   # weakened: the suggestions' "no later than today" is a fixed day


class RunCase(RouteCase):
    """Documents added on Documents (doc_add.add), and the step run as the OCR thread's turn runs it. Every other
    profile's documents are marked done first: the step looks across every profile."""

    def setUp(self):
        self.clear_rules()
        db.execute("UPDATE documents SET rules_run=2 WHERE profile_id<>?", (self.pid,))

    def add(self, name, words):
        up = uploads.create(db, self.pid, UID["robin"])
        uploads.add_file(db, self.pid, up, name, io.BytesIO(letter(words)))
        uploads.finish(db, self.pid, up)
        return doc_add.add(db, self.pid, {"id": UID["robin"], "username": "robin"}, up, [name])["added"][0]

    def found(self, doc, text):
        """The document's text read and found, as ocr.read_one keeps it."""
        db.execute("""INSERT INTO document_text(doc_id, state, source, tries, at, body) VALUES(?, 'found', 'layer', 1, 0, ?)
                      ON CONFLICT(doc_id) DO UPDATE SET state='found', body=excluded.body""", (doc, crypto.enc(text)))

    def served(self, eid):
        return next(e for e in json.loads(records.served(db, self.pid))["events"] if e.get("id") == eid)

    def run_state(self, doc):
        return db.execute("SELECT rules_run FROM documents WHERE id=?", (doc,)).fetchone()[0]

    def step(self, available=False):
        with mock.patch.object(ocr, "available", return_value=available):   # weakened: whether this server has Tesseract
            return docrules.step(db)


class Runs(RunCase):
    """The rules run on the OCR thread (docrules.step, from ocr._turn): on each document as it's added, again once its
    text is read; a person's change kept; a failing batch marked done, never run again; the turn's waits as pinned."""
    name = "Robin, runs (fictional)"

    def test_a_rule_tags_a_new_insurance_letter(self):
        a = self.make_rule()
        plan = self.add("Example Health Plan letter (fictional).pdf", "A fictional letter from the plan")
        notes = self.add("Notes (fictional).pdf", "Fictional notes")
        self.assertEqual((self.run_state(plan["doc"]), self.run_state(notes["doc"])), (0, 0))
        self.assertFalse(self.step())
        doc = self.served(plan["event"])["doc"]
        self.assertEqual(doc, {"kind": "insurance", "from": INSURER, "tags": [self.ins], "filed": False,
                               "ruled": {"kind": a, "from": a, "tags": {str(self.ins): a}}})
        self.assertEqual(self.served(notes["event"])["doc"], {"kind": "other", "filed": False, "tags": []})
        self.assertEqual((self.run_state(plan["doc"]), self.run_state(notes["doc"])), (2, 2))
        self.assertFalse(self.step(), "nothing more due")

    def test_again_once_its_text_is_read(self):
        a = self.make_rule()
        notes = self.add("Notes again (fictional).pdf", "Fictional notes, read later")
        self.assertFalse(self.step(available=True))
        self.assertEqual(self.run_state(notes["doc"]), 1, "run on its name, its text still to be read")
        self.assertEqual(self.served(notes["event"])["doc"]["kind"], "other")
        self.assertFalse(self.step(available=True))
        self.assertEqual(self.run_state(notes["doc"]), 1, "not due until its text is settled")
        self.found(notes["doc"], "Dear member,\nExample  Health\nPlan writes about your claim.")
        self.assertFalse(self.step(available=True))
        doc = self.served(notes["event"])["doc"]
        self.assertEqual((doc["kind"], doc["tags"], doc["ruled"]["kind"]), ("insurance", [self.ins], a))
        self.assertEqual(self.run_state(notes["doc"]), 2)

    def test_a_persons_change_survives_the_rule_running_again(self):
        self.make_rule()
        plan = self.add("Example Health Plan statement (fictional).pdf", "A fictional statement")
        self.step()
        url = f"/api/profiles/{self.pid}/documents/{plan['doc']}/details"
        r = self.call("eddie", "PUT", url, {"kind": "letter", "tags": []})
        self.assertEqual(r.status_code, 200, r.text)
        db.execute("UPDATE documents SET rules_run=0 WHERE id=?", (plan["doc"],))
        self.step()
        doc = self.served(plan["event"])["doc"]
        self.assertEqual((doc["kind"], doc["tags"], doc["filed"], doc["from"]), ("letter", [], True, INSURER))
        self.assertEqual(doc["ruled"], {"from": doc["ruled"]["from"]}, "only From is still the rule's")

    def test_a_portals_document_too(self):
        a = self.make_rule()
        prof.import_dataset(db, self.pid, dataset(os.path.join(TMP, "runs-portal"),
                            [{"id": 1, "t": DAY + "T09:00:00", "k": "document", "title": "Example Health Plan EOB", "key": "fhir:DocumentReference/runs-eob"}],
                            {"eob.pdf": b"%PDF-1.4 a fictional explanation of benefits"}))
        self.step()
        body = doccat.row(db, self.pid, "fhir:DocumentReference/runs-eob")["body"]
        self.assertEqual(body, {"kind": "insurance", "from": INSURER, "tags": [self.ins],
                                "ruled": {"kind": [a, "insurance"], "from": [a, INSURER], "tags": {str(self.ins): a}}})
        self.assertNotIn("filed", body)

    def test_a_profile_without_rules_is_marked_at_once(self):
        other = prof.create_profile(db, "Without rules (fictional)", owner_id=UID["robin"])
        prof.import_dataset(db, other, dataset(os.path.join(TMP, "runs-norules"),
                            [{"id": 1, "t": DAY + "T09:00:00", "k": "document", "title": "Example Health Plan EOB", "key": "fhir:DocumentReference/norules"}],
                            {"eob.pdf": b"%PDF-1.4 another fictional explanation of benefits"}))
        doc = db.execute("SELECT id FROM documents WHERE profile_id=?", (other,)).fetchone()[0]
        self.assertEqual(self.run_state(doc), 0)
        with mock.patch.object(records, "document_list", side_effect=AssertionError("the records were put together")) as listing:  # weakened: none read
            self.assertFalse(self.step())
        listing.assert_not_called()
        self.assertEqual(self.run_state(doc), 2)

    def fakes(self, n):
        """n documents of this profile no record links to (so each is marked done once it's run), their hashes there."""
        at = db.execute("SELECT COUNT(*) FROM documents").fetchone()[0]
        with dbm.transaction(db):
            db.executemany("INSERT INTO documents(id, profile_id, path, ext, sha) VALUES(?, ?, ?, 'pdf', 'fictional')",
                           [(f"fake-{at + i}", self.pid, crypto.enc("/nowhere")) for i in range(n)])

    def test_the_waits(self):
        self.make_rule()
        self.fakes(25)
        db.execute("UPDATE documents SET sha='fictional' WHERE sha IS NULL")   # nothing for the hashes' step
        self.assertEqual([self.step(), self.step()], [True, False], "20 a step: more after the first")
        self.fakes(25)
        with mock.patch.object(ocr, "available", return_value=False):   # weakened: no Tesseract
            self.assertEqual([ocr._turn(db), ocr._turn(db)], [1.0, ocr.TICK])
        quiet = mock.patch.object(ocr.log, "exception")
        boom = mock.patch.object(docrules, "step", side_effect=RuntimeError("fictional failure"))  # weakened: the rules' step fails
        with (
            boom, quiet,
            mock.patch.object(ocr, "available", return_value=True),   # weakened: Tesseract is there
            mock.patch.object(ocr, "step", return_value=True),   # weakened: a reading is done, the rules still run
        ):
            self.assertEqual(ocr._turn(db), 0)
        with (
            boom, quiet as logged,
            mock.patch.object(ocr, "available", return_value=True),   # weakened: Tesseract is there
            mock.patch.object(ocr, "step", return_value=False),   # weakened: no reading is left, the rules still run
        ):
            self.assertEqual(ocr._turn(db), ocr.TICK)
        logged.assert_called_with("document rules")

    def test_each_documents_text_is_read_alone(self):   # the step holds one document's text at a time, never its batch's
        self.make_rule()
        added = [self.add(f"Letter {n} (fictional).pdf", f"Fictional letter {n}") for n in range(6)]
        for n, a in enumerate(added):
            self.found(a["doc"], f"Alone {n}: Example Health Plan writes, fictional")
        opened, seen = [], []
        dec, prepared = crypto.dec, docrules.prepared

        def counted(v):   # weakened: decrypts as it does, counting the documents' texts opened
            out = dec(v)
            if isinstance(out, str) and out.startswith("Alone "):
                opened.append(out)
            return out

        def prep(name, text):   # weakened: prepared as it is, noting how many texts were open by each document's turn
            if text is not None:
                seen.append(len(opened))
            return prepared(name, text)

        with mock.patch.object(crypto, "dec", side_effect=counted), mock.patch.object(docrules, "prepared", side_effect=prep):   # weakened: the prepared reading is swapped for a spy that returns it as is
            self.assertFalse(self.step())
        self.assertEqual(seen, list(range(1, 7)))
        self.assertEqual([self.served(a["event"])["doc"]["kind"] for a in added], ["insurance"] * 6)

    def test_a_failing_batch_is_marked_done(self):
        self.make_rule()
        plan = self.add("Example Health Plan notice (fictional).pdf", "A fictional notice")
        with (
            mock.patch.object(docrules, "run", side_effect=RuntimeError("fictional failure")),   # weakened: a rule's run fails
            mock.patch.object(docrules.log, "exception") as logged,   # weakened: the log is only watched
        ):
            self.assertFalse(self.step())
            self.assertFalse(self.step())
        logged.assert_called_once_with("document rules")
        self.assertEqual(self.run_state(plan["doc"]), 2)
        self.assertEqual(self.served(plan["event"])["doc"]["kind"], "other", "nothing of the failed batch written")

    def test_a_turn_while_text_is_read_writes_nothing(self):   # no write lock, turn after turn, while documents wait for text
        self.make_rule()
        notes = self.add("Notes waiting (fictional).pdf", "Fictional notes, waiting for their text")
        self.addCleanup(db.execute, "UPDATE documents SET rules_run=2 WHERE id=?", (notes["doc"],))   # (never due to later tests)
        while self.step(available=True):
            pass
        self.assertEqual(self.run_state(notes["doc"]), 1, "waiting for its text")
        said = []
        db.set_trace_callback(said.append)
        try:
            self.assertFalse(self.step(available=True))
        finally:
            db.set_trace_callback(None)
        self.assertEqual([q for q in said if not q.lstrip().upper().startswith("SELECT")], [], "only reads")
        self.assertEqual(self.run_state(notes["doc"]), 1)

    def test_one_broken_document_leaves_its_batch_mates_run(self):   # each then run alone: only the broken one marked done unrun
        self.make_rule()
        added = [self.add(f"Example Health Plan {n} (fictional).pdf", f"A fictional letter {n}") for n in ("one", "broken", "three")]
        prepared = docrules.prepared

        def prep(name, text):   # weakened: one document's run fails, the others' as they are
            if "broken" in name:
                raise RuntimeError("fictional failure")
            return prepared(name, text)

        with mock.patch.object(docrules, "prepared", side_effect=prep), mock.patch.object(docrules.log, "exception") as logged:   # weakened: the prepared reading is swapped for a spy that returns it as is
            self.assertFalse(self.step())
        self.assertEqual([c.args for c in logged.call_args_list], [("document rules",)] * 2, "the batch's, then the broken one's")
        self.assertEqual([self.run_state(a["doc"]) for a in added], [2, 2, 2])
        self.assertEqual([self.served(a["event"])["doc"]["kind"] for a in added], ["insurance", "other", "insurance"])


class Reading(RunCase):
    """The Documents list says which documents are still to be read (the page asks again while any is)."""
    name = "Robin, reading (fictional)"

    def test_the_list_says_which_are_still_to_be_read(self):
        got = self.add("reading.pdf", "A fictional letter still to be read")

        def reading():
            return {d["doc"]: d["reading"] for d in documents.listing(db, self.pid)["docs"]}[got["doc"]]
        self.assertIs(reading(), True)
        docrules.step(db)
        self.assertIs(reading(), False)


class Suggestions(RunCase):
    """A document added on Documents, in the Inbox, whose text was found gets a date, From and title suggested, kept in
    its row and served only there; nothing is used until Use these (a Details save, which files it); Not these puts them
    away, neither filing nor logging."""
    name = "Robin, suggestions (fictional)"
    TEXT = "Dr. Avery Lin\nCrown appointment\nSeen 10/26/2026"

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        with dbm.transaction(db):
            records.store(db, cls.pid, {"events": [{"id": 1, "t": "2026-09-01T09:00:00", "k": "visit", "title": "Dentist visit",
                                                    "who": "Dr. Avery Lin", "sub": "Harbour Dental (fictional)"}]}, "dataset")

    def added(self, name="Scan (fictional).pdf", text=TEXT, words=None):
        got = self.add(name, words or f"A fictional scan, {name}")
        self.found(got["doc"], text)
        with TODAY:
            self.step()
        return got

    def test_a_document_added_by_hand_gets_its_suggestions(self):
        got = self.added()
        doc = self.served(got["event"])["doc"]
        self.assertEqual(doc["suggest"], {"date": "2026-10-26", "from": "Dr. Avery Lin", "title": "Crown appointment"})
        self.assertEqual(self.run_state(got["doc"]), 2)

    def test_the_profiles_name_is_never_the_suggested_title(self):
        got = self.add("own-name.pdf", "A fictional letter with a name on top")
        self.found(got["doc"], "Member name: Suggestions, Robin\nCrown appointment")
        docrules.step(db)
        self.assertEqual(self.served(got["event"])["doc"]["suggest"]["title"], "Crown appointment")

    def test_no_suggestion_is_used_without_use_these(self):
        got = self.added("Unused (fictional).pdf")
        e = self.served(got["event"])
        self.assertEqual((e["title"], e["doc"]["kind"], e["doc"]["filed"]), ("Unused (fictional)", "other", False))
        self.assertNotIn("from", e["doc"])
        self.assertNotEqual(e["t"][:10], "2026-10-26")
        self.assertEqual(db.execute("SELECT COUNT(*) FROM edits WHERE profile_id=?", (self.pid,)).fetchone()[0], 0)
        self.assertEqual(doccat.row(db, self.pid, "documents:" + db.execute("SELECT sha FROM documents WHERE id=?", (got["doc"],)).fetchone()[0])["body"],
                         {"kind": "other", "filed": False, "suggest": {"date": "2026-10-26", "from": "Dr. Avery Lin", "title": "Crown appointment"}})

    def test_use_these(self):
        got = self.added("Used (fictional).pdf")
        before = len(self.logged())
        r = self.call("eddie", "PUT", f"/api/profiles/{self.pid}/documents/{got['doc']}/details",
                      {"title": "Crown appointment", "date": "2026-10-26", "from": "Dr. Avery Lin", "suggest": False})
        self.assertEqual(r.status_code, 200, r.text)
        e = self.served(got["event"])
        self.assertEqual((e["title"], e["t"][:10], e["doc"]["from"], e["doc"]["filed"]), ("Crown appointment", "2026-10-26", "Dr. Avery Lin", True))
        self.assertNotIn("suggest", e["doc"])
        acts = sorted(x["action"] for x in json.loads(records.served(db, self.pid))["edits"])
        self.assertIn("rename", acts)
        self.assertIn("date", acts)
        self.assertIn(("documents", {"change": "details", "count": 1}), self.logged()[before:])
        key = "documents:" + db.execute("SELECT sha FROM documents WHERE id=?", (got["doc"],)).fetchone()[0]
        self.assertIs(doccat.row(db, self.pid, key)["body"]["suggest"], False)

    def test_not_these_neither_files_nor_logs(self):
        got = self.added("Not used (fictional).pdf")
        before = len(self.logged())
        r = self.call("eddie", "PUT", f"/api/profiles/{self.pid}/documents/{got['doc']}/details", {"suggest": False})
        self.assertEqual(r.status_code, 200, r.text)
        e = self.served(got["event"])
        self.assertEqual((e["doc"]["filed"], e["title"]), (False, "Not used (fictional)"))
        self.assertNotIn("suggest", e["doc"])
        self.assertEqual(self.logged()[before:], [])
        r = self.call("eddie", "PUT", f"/api/profiles/{self.pid}/documents/{got['doc']}/details", {"suggest": True})
        self.assertEqual(r.status_code, 422, "only false")

    def test_a_portals_document_gets_none(self):
        other = prof.create_profile(db, "Portal's (fictional)", owner_id=UID["robin"])   # (a dataset replaces a profile's records)
        prof.import_dataset(db, other, dataset(os.path.join(TMP, "suggest-portal"),
                            [{"id": 1, "t": DAY + "T09:00:00", "k": "visit", "title": "Dentist visit", "who": "Dr. Avery Lin"},
                             {"id": 2, "t": DAY + "T09:00:00", "k": "document", "title": "Portal letter", "key": "fhir:DocumentReference/sg-portal"}],
                            {"visit.pdf": b"%PDF-1.4 a fictional visit note", "portal.pdf": b"%PDF-1.4 a fictional portal letter"}))
        with dbm.transaction(db):
            doccat.put(db, other, "fhir:DocumentReference/sg-portal", {"kind": "letter", "filed": False}, None)
            docrules.make(db, other, {"words": "nothing here", "kind": "bill"}, None)   # (so its documents are run)
        for (doc,) in db.execute("SELECT id FROM documents WHERE profile_id=?", (other,)).fetchall():
            self.found(doc, self.TEXT)
        with TODAY:
            self.step()
        self.assertEqual({r[0] for r in db.execute("SELECT rules_run FROM documents WHERE profile_id=?", (other,))}, {2})
        self.assertNotIn("suggest", doccat.row(db, other, "fhir:DocumentReference/sg-portal")["body"])

    def test_a_filed_one_gets_none(self):
        got = self.add("Filed (fictional).pdf", "A fictional filed scan")
        r = self.call("eddie", "PUT", f"/api/profiles/{self.pid}/documents/{got['doc']}/details", {"filed": True})
        self.assertEqual(r.status_code, 200, r.text)
        self.found(got["doc"], self.TEXT)
        with TODAY:
            self.step()
        self.assertNotIn("suggest", self.served(got["event"])["doc"])
        key = "documents:" + db.execute("SELECT sha FROM documents WHERE id=?", (got["doc"],)).fetchone()[0]
        self.assertNotIn("suggest", doccat.row(db, self.pid, key)["body"])

    def test_a_date_after_today_is_never_suggested(self):
        got = self.added("Future (fictional).pdf", "Next visit\n01/02/2999")
        self.assertEqual(self.served(got["event"])["doc"].get("suggest"), {"title": "Next visit"})

    def test_viewer_cannot_use_them(self):
        got = self.added("Viewer (fictional).pdf")
        r = self.call("vera", "PUT", f"/api/profiles/{self.pid}/documents/{got['doc']}/details", {"suggest": False})
        self.assertEqual(r.status_code, 403)
        self.assertIn("suggest", self.served(got["event"])["doc"])

    def test_a_rules_from_is_never_suggested_again(self):
        self.make_rule(**{"from": "Dr. Avery Lin", "match": "any", "words": "crown"}, kind=None)
        got = self.added("Ruled (fictional).pdf")
        doc = self.served(got["event"])["doc"]
        self.assertEqual((doc["from"], doc["suggest"]), ("Dr. Avery Lin", {"date": "2026-10-26", "title": "Crown appointment"}))


class Logs(RunCase):
    """(Global Constraints) counts only: nothing of a document's text, a rule's words, a tag's name or a From is ever
    logged, by a run or by its error (main.QuietTracebacks drops an exception's message)."""
    name = "Robin, logs (fictional)"

    def test_no_document_text_in_the_log(self):
        out = io.StringIO()
        h = logging.StreamHandler(out)
        h.addFilter(main.QuietTracebacks())   # as main's own handler has
        root = logging.getLogger("sanguity")
        root.addHandler(h)
        self.addCleanup(root.removeHandler, h)
        with dbm.transaction(db):
            tag = doccat.make_tag(db, self.pid, "Insuranceword (fictional)", 4)["id"]
        self.make_rule(tags=[tag], **{"from": "Fromword"})
        got = self.add("Plain scan (fictional).pdf", "A fictional plain scan")
        self.found(got["doc"], "Fictionalmarkerword Example Health Plan")
        with TODAY:
            self.step()
        self.assertEqual(self.served(got["event"])["doc"]["from"], "Fromword")
        again = self.add("Plain scan again (fictional).pdf", "Another fictional plain scan")
        self.found(again["doc"], "Fictionalmarkerword Example Health Plan")
        with TODAY, mock.patch.object(docsuggest, "suggest", side_effect=ValueError("Fictionalmarkerword Fromword Insuranceword")):  # weakened: a suggestion's error
            self.step()
        text = out.getvalue()
        self.assertIn("document rules", text, "the error is logged, where it happened")
        for word in ("Fictionalmarkerword", "Example", "Insuranceword", "Fromword"):
            self.assertNotIn(word, text)



class Applying(RouteCase):
    """Apply to existing documents (POST …/{rid}/apply): said first ({dry: true}, nothing written), then applied, logged
    once, with an Undo of three small fields, signed (#1880), that puts back only what's still as the rule left it."""
    name = "Robin, applying (fictional)"
    N, HAVE, MINE = 30, 12, 2   # documents; with the insurer in their text; of those, with a Kind a person set

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        events = [{"id": i, "t": DAY + "T09:00:00", "k": "document", "title": f"Paper {i}", "key": f"fhir:DocumentReference/apply-{i}"}
                  for i in range(1, cls.N + 1)]
        prof.import_dataset(db, cls.pid, dataset(os.path.join(TMP, "apply-set"), events,
                            {f"paper{i}.pdf": f"%PDF-1.4 fictional paper {i}".encode() for i in range(1, cls.N + 1)}))
        listed = records.document_list(db, cls.pid)[1]
        cls.doc = {x["title"]: d for d, x in listed.items()}
        for i in range(1, cls.HAVE + 1):
            db.execute("INSERT INTO document_text(doc_id, state, source, tries, at, body) VALUES(?, 'found', 'layer', 1, 0, ?)",
                       (cls.doc[f"Paper {i}"], crypto.enc(f"Paper {i} from Example Health Plan, fictional")))

    def setUp(self):
        self.clear_rules()
        with dbm.transaction(db):
            db.execute("DELETE FROM doc_catalog WHERE profile_id=?", (self.pid,))
            for i in range(1, self.MINE + 1):
                doccat.put(db, self.pid, f"fhir:DocumentReference/apply-{i}", {"kind": "letter", "filed": True}, UID["robin"])
            records._bump(db, self.pid)
        self.a = self.make_rule(tags=[self.ins])

    def bodies(self):
        return {r["key_hash"]: crypto.dec(r["body"]) for r in db.execute("SELECT key_hash, body FROM doc_catalog WHERE profile_id=?", (self.pid,))}

    def apply(self, dry, who="eddie", rid=None):
        return self.call(who, "POST", f"{self.base}/{rid or self.a}/apply", {"dry": dry})

    def undo(self, u, who="eddie", rid=None):
        return self.call(who, "POST", f"{self.base}/{rid or self.a}/undo", {"undo": u})

    def docs(self):
        data = json.loads(records.served(db, self.pid))
        return {e["title"]: e["doc"] for e in data["events"]}

    def test_access_ended_or_lowered_as_a_write_starts_writes_nothing(self):   # (#1398) checked again under the write lock
        roots, doc = f"/api/profiles/{self.pid}", self.doc["Paper 5"]
        up = uploads.create(db, self.pid, UID["robin"])
        uploads.add_file(db, self.pid, up, "late.pdf", io.BytesIO(letter("A fictional late letter")))
        uploads.finish(db, self.pid, up)
        up2 = uploads.create(db, self.pid, UID["robin"])
        uploads.add_file(db, self.pid, up2, "mine.pdf", io.BytesIO(letter("A fictional letter to delete")))
        uploads.finish(db, self.pid, up2)
        mine = doc_add.add(db, self.pid, {"id": UID["robin"], "username": "robin"}, up2, ["mine.pdf"])["added"][0]["doc"]
        self.addCleanup(lambda: doc_add.delete(db, self.pid, mine, {"id": UID["robin"], "username": "robin"}))
        ev = {e["title"]: e["id"] for e in json.loads(records.served(db, self.pid))["events"]}
        linked = self.call("robin", "POST", f"{roots}/documents/{doc}/links", {"rec": {"type": "event", "id": ev["Paper 9"]}}).json()["links"][-1]["h"]
        self.assertEqual(self.call("robin", "PUT", roots + "/keydocs", {"event": ev["Paper 8"], "kind": "poa"}).status_code, 200)
        applied = self.apply(False, who="robin").json()
        calls = [("POST", f"{self.base}/{self.a}/apply", {"dry": False}), ("POST", f"{self.base}/{self.a}/undo", {"undo": applied["undo"]}),
                 ("POST", self.base, {**RULE, "tags": [self.ins]}), ("PUT", f"{self.base}/{self.a}", {"on": False}),
                 ("DELETE", f"{self.base}/{self.a}", None), ("POST", roots + "/doc-tags", {"name": "Late (fictional)", "colour": 1}),
                 ("PUT", f"{roots}/doc-tags/{self.den}", {"name": "Renamed (fictional)"}), ("DELETE", f"{roots}/doc-tags/{self.den}", None),
                 ("PUT", f"{roots}/documents/{doc}/details", {"note": "late"}), ("POST", roots + "/documents/bulk", {"docs": [doc], "from": "late"}),
                 ("POST", roots + "/documents/add", {"upload": up, "files": ["late.pdf"]}),
                 ("POST", f"{roots}/documents/{doc}/read-results", None), ("DELETE", f"{roots}/documents/{mine}", None),
                 ("POST", f"{roots}/documents/{doc}/links", {"rec": {"type": "event", "id": ev["Paper 6"]}}),
                 ("DELETE", f"{roots}/documents/{doc}/links/{linked}", None),
                 ("PUT", roots + "/keydocs", {"event": ev["Paper 7"], "kind": "poa"}), ("DELETE", f"{roots}/keydocs/{ev['Paper 8']}", None),
                 ("PUT", roots + "/emergency", {"card": {}}), ("PUT", roots + "/person", {"sex": "female"})]
        tables = ("doc_rules", "doc_catalog", "doc_tags", "doc_links", "documents", "jobs", "uploads", "activity", "settings")
        count = lambda: [db.execute(f"SELECT COUNT(*) FROM {t}" + (" WHERE state<>'discarded'" if t == "uploads" else "")).fetchone()[0]
                                        for t in tables] + \
            [sorted(crypto.dec(r[0]) for r in db.execute("SELECT body FROM doc_catalog"))]
        real = dbm.transaction
        for role, want in (("viewer", 403), (None, 404)):
            for method, url, body in calls:
                hit = []

                @contextlib.contextmanager
                def late(conn):   # weakened: the person's role changes in the moment before the write lock is taken
                    if not hit:
                        hit.append(1)
                        db.execute("DELETE FROM memberships WHERE user_id=? AND profile_id=?", (UID["eddie"], self.pid))
                        if role:
                            db.execute("INSERT INTO memberships(user_id, profile_id, role) VALUES(?, ?, ?)", (UID["eddie"], self.pid, role))
                    with real(conn) as c:
                        yield c
                before = count()
                try:
                    with mock.patch.object(dbm, "transaction", late):
                        r = self.call("eddie", method, url, body)
                finally:
                    db.execute("DELETE FROM memberships WHERE user_id=? AND profile_id=?", (UID["eddie"], self.pid))
                    db.execute("INSERT INTO memberships(user_id, profile_id, role) VALUES(?, ?, 'editor')", (UID["eddie"], self.pid))
                self.assertEqual((r.status_code, count()), (want, before), (role, method, url, r.text[:120]))

    def test_dry_names_the_first_ten_documents_when_asked(self):
        r = self.call("eddie", "POST", f"{self.base}/{self.a}/apply", {"dry": True, "titles": True})
        self.assertEqual(r.status_code, 200, r.text)
        got = r.json()
        self.assertEqual(got["would"], {"docs": 12, "tags": 12, "kind": 10, "from": 12})
        self.assertEqual(len(got["titles"]), 10, "a bounded list")
        self.assertLessEqual(set(got["titles"]), {f"Paper {i}" for i in range(1, 13)})
        self.assertNotIn("titles", self.apply(True).json(), "only when asked for")
        self.assertEqual(self.call("vera", "POST", f"{self.base}/{self.a}/apply", {"dry": True, "titles": True}).status_code, 403)

    def test_dry_counts_and_writes_nothing(self):
        before, logged = self.bodies(), len(self.logged())
        r = self.apply(True)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json(), {"would": {"docs": 12, "tags": 12, "kind": 10, "from": 12}})
        self.assertEqual(self.bodies(), before)
        self.assertEqual(len(self.logged()), logged)

    def test_each_documents_text_is_read_alone(self):   # an Apply holds one document's text at a time, never a profile's every one
        opened, seen = [], []
        dec, prepared = crypto.dec, docrules.prepared

        def counted(v):   # weakened: decrypts as it does, counting the documents' texts opened
            out = dec(v)
            if isinstance(out, str) and out.startswith("Paper "):
                opened.append(out)
            return out

        def prep(name, text):   # weakened: prepared as it is, noting how many texts were open by each document's turn
            if text is not None:
                seen.append(len(opened))
            return prepared(name, text)

        with mock.patch.object(crypto, "dec", side_effect=counted), mock.patch.object(docrules, "prepared", side_effect=prep):   # weakened: the prepared reading is swapped for a spy that returns it as is
            r = self.apply(True)
        self.assertEqual(r.json()["would"]["docs"], 12, r.text)
        self.assertEqual(seen, list(range(1, 13)))

    def test_the_reading_is_done_before_the_write_lock(self):   # other writers wait only for the writes, never the texts
        inside, seen = [], []
        real, prepared = dbm.transaction, docrules.prepared

        @contextlib.contextmanager
        def watched(conn):   # weakened: the transaction as it is, noting while it's held
            with real(conn):
                inside.append(1)
                try:
                    yield
                finally:
                    inside.pop()

        def prep(name, text):   # weakened: prepared as it is, noting whether a transaction is held
            seen.append(bool(inside))
            return prepared(name, text)

        with mock.patch.object(dbm, "transaction", watched), mock.patch.object(docrules, "prepared", side_effect=prep):   # weakened: the transaction is only watched, the prepared reading is a spy that returns it as is
            r = self.apply(False)
        self.assertEqual(r.json()["changed"], 12, r.text)
        self.assertEqual(len(seen), self.N)
        self.assertNotIn(True, seen, "a document's text read while the write lock was held")

    def test_a_rule_changed_before_the_writes_runs_as_it_is_then(self):
        found = docrules.matching(db, self.pid, self.a)
        with dbm.transaction(db):   # its words changed between the reading and the writes: what it matches is worked out again
            docrules.change(db, self.pid, self.a, {"words": "no such fictional words"}, UID["eddie"])
        with dbm.transaction(db):
            got = docrules.apply(db, self.pid, self.a, UID["eddie"], False, found)
        self.assertEqual(got["changed"], 0)

    def test_apply_changes_and_logs_once(self):
        logged = len(self.logged())
        with mock.patch.object(records, "_bump", wraps=records._bump) as bumped:   # weakened: counted, as it is
            r = self.apply(False)
        self.assertEqual(r.status_code, 200, r.text)
        got = r.json()
        self.assertEqual(got["changed"], 12)
        self.assertEqual(set(got["undo"]), {"rule", "apply", "sig"})
        self.assertEqual(got["undo"]["rule"], self.a)
        self.assertRegex(got["undo"]["apply"], r"^[0-9a-f]{16}$")
        self.assertRegex(got["undo"]["sig"], r"^[0-9a-f]{64}$")
        self.assertEqual(bumped.call_count, 1)
        docs = self.docs()
        self.assertEqual(sorted(t for t, d in docs.items() if d["tags"] == [self.ins]), sorted(f"Paper {i}" for i in range(1, 13)))
        self.assertEqual([docs[f"Paper {i}"]["kind"] for i in (1, 2)], ["letter", "letter"], "a person's Kind kept")
        self.assertEqual({docs[f"Paper {i}"]["kind"] for i in range(3, 13)}, {"insurance"})
        self.assertEqual({docs[f"Paper {i}"]["from"] for i in range(1, 13)}, {INSURER})
        self.assertEqual({docs[f"Paper {i}"]["kind"] for i in range(13, 31)}, {"other"}, "the rest as they were")
        self.assertEqual(docs["Paper 3"]["ruled"], {"kind": self.a, "from": self.a, "tags": {str(self.ins): self.a}})
        self.assertNotIn("filed", docs["Paper 3"], "never filed")
        self.assertEqual(self.logged()[logged:], [("documents", {"change": "rule", "count": 12, "apply": True})])
        r = self.apply(False)   # again: nothing more to change, nothing logged
        self.assertEqual(r.json()["changed"], 0)
        self.assertEqual(len(self.logged()), logged + 1)

    def test_undo_restores(self):
        before = self.bodies()
        u = self.apply(False).json()["undo"]
        logged = len(self.logged())
        r = self.undo(u)
        self.assertEqual((r.status_code, r.json()), (200, {"restored": 12, "kept": 0}), r.text)
        self.assertEqual({h: json.loads(b) for h, b in self.bodies().items()}, {h: json.loads(b) for h, b in before.items()},
                         "every body as before; the rows the Apply made gone")
        self.assertEqual(self.logged()[logged:], [("documents", {"change": "rule", "count": 12, "undo": True})])
        r = self.undo(u)   # again: nothing of it left
        self.assertEqual(r.json(), {"restored": 0, "kept": 0})
        self.assertEqual(len(self.logged()), logged + 1)

    def test_undo_keeps_what_changed_since(self):
        u = self.apply(False).json()["undo"]
        url = f"/api/profiles/{self.pid}/documents/{{}}/details"
        self.assertEqual(self.call("eddie", "PUT", url.format(self.doc["Paper 1"]), {"tags": []}).status_code, 200)
        self.assertEqual(self.call("eddie", "PUT", url.format(self.doc["Paper 5"]), {"kind": "report"}).status_code, 200)
        kept = {t: self.docs()[t] for t in ("Paper 1", "Paper 5")}
        r = self.undo(u)
        self.assertEqual(r.json(), {"restored": 10, "kept": 2})
        docs = self.docs()
        self.assertEqual({t: docs[t] for t in kept}, kept, "the two changed since left whole, as they are")
        self.assertEqual((docs["Paper 1"]["tags"], docs["Paper 1"]["from"]), ([], INSURER), "left as the person left it")
        self.assertEqual((docs["Paper 5"]["kind"], docs["Paper 5"]["tags"], docs["Paper 5"]["from"]), ("report", [self.ins], INSURER))
        self.assertEqual((docs["Paper 2"]["kind"], docs["Paper 2"]["tags"]), ("letter", []))
        self.assertNotIn("from", docs["Paper 2"])
        self.assertEqual((docs["Paper 3"]["kind"], docs["Paper 3"]["tags"]), ("other", []))

    def test_a_document_added_and_filed_with_no_kind_chosen_gets_the_rules(self):
        who = {"id": UID["robin"], "username": "robin"}
        added = {}
        for n in ("details", "bulk", "waiting", "chosen"):
            up = uploads.create(db, self.pid, UID["robin"])
            uploads.add_file(db, self.pid, up, n + ".pdf", io.BytesIO(letter(f"A fictional plan letter, {n}")))
            uploads.finish(db, self.pid, up)
            added[n] = doc_add.add(db, self.pid, who, up, [n + ".pdf"])["added"][0]["doc"]
            self.addCleanup(doc_add.delete, db, self.pid, added[n], who)
        url = f"/api/profiles/{self.pid}/documents"
        self.assertEqual(self.call("eddie", "PUT", f"{url}/{added['details']}/details", {"filed": True}).status_code, 200)
        self.assertEqual(self.call("eddie", "POST", f"{url}/bulk", {"docs": [added["bulk"]], "filed": True}).status_code, 200)
        self.assertEqual(self.call("eddie", "POST", f"{url}/bulk", {"docs": [added["chosen"]], "kind": "other"}).status_code, 200)
        self.assertEqual([self.docs()[n]["kind"] for n in added], ["other"] * 4, "shown as Other all the same")
        rule = self.make_rule(words="details bulk waiting chosen", match="any", tags=[], kind="bill", **{"from": ""})
        self.assertEqual(self.apply(False, rid=rule).json()["changed"], 3)
        self.assertEqual({n: self.docs()[n]["kind"] for n in added},
                         {"details": "bill", "bulk": "bill", "waiting": "bill", "chosen": "other"}, "one a person chose stays")

    def test_undo_once_the_rules_tag_was_deleted(self):
        before = {t: (d["kind"], d.get("from"), d["tags"]) for t, d in self.docs().items()}
        with dbm.transaction(db):
            tag = doccat.make_tag(db, self.pid, "Soon gone (fictional)", 3)["id"]
        rule = self.make_rule(tags=[tag])
        u = self.apply(False, rid=rule).json()["undo"]
        self.assertEqual(self.call("eddie", "DELETE", f"/api/profiles/{self.pid}/doc-tags/{tag}").status_code, 200)
        self.assertEqual(self.undo(u, rid=rule).json(), {"restored": 12, "kept": 0})
        self.assertEqual({t: (d["kind"], d.get("from"), d["tags"]) for t, d in self.docs().items()}, before)

    def test_a_forged_undo(self):
        u = self.apply(False).json()["undo"]
        b = self.make_rule(words="Another phrase entirely")
        other = prof.create_profile(db, "Another's (fictional)", owner_id=UID["robin"])
        flip = lambda c: "0" if c != "0" else "1"   # noqa: E731
        forged = [{**u, "sig": u["sig"][:-1] + flip(u["sig"][-1])}, {**u, "sig": flip(u["sig"][0]) + u["sig"][1:]},
                  {**u, "rule": b}, {**u, "apply": "0" * 16}, {**u, "sig": docrules._sign(db, other, self.a, u["apply"])},
                  {"rule": self.a, "apply": u["apply"]}, {**u, "apply": u["apply"].upper()}, {**u, "sig": ""}, {}]
        before = self.bodies()
        for x in forged:
            r = self.undo(x)
            self.assertEqual((r.status_code, r.json().get("detail")),
                             (400, "That Undo isn't the one this rule's Apply gave, so nothing was changed."), x)
        r = self.undo(u, rid=b)   # the undo of another rule's Apply
        self.assertEqual((r.status_code, r.json().get("detail")), (400, "That Undo isn't the one this rule's Apply gave, so nothing was changed."))
        self.assertEqual(self.undo({**u, "sig": "x" * 65}).status_code, 422)
        self.assertEqual(self.bodies(), before, "nothing written")
        self.assertEqual(self.undo(u).json(), {"restored": 12, "kept": 0}, "the genuine one still works")

    def test_roles_and_an_off_rule(self):
        for who, want in (("vera", 403), ("stan", 404), (None, 401)):
            self.assertEqual(self.apply(True, who).status_code, want, who)
            self.assertEqual(self.undo({"rule": self.a, "apply": "0" * 16, "sig": "0" * 64}, who).status_code, want, who)
        other = prof.create_profile(db, "Stan's, apply (fictional)", owner_id=UID["stan"])
        with dbm.transaction(db):
            theirs = docrules.make(db, other, {"words": "fictional", "kind": "letter"}, UID["stan"])
        for r in (self.apply(True, rid=theirs), self.undo({"rule": theirs, "apply": "0" * 16, "sig": "0" * 64}, rid=theirs)):
            self.assertEqual((r.status_code, r.json()["detail"]), (404, "That rule isn't one of this profile's."))
        self.assertEqual(self.call("eddie", "PUT", f"{self.base}/{self.a}", {"on": False}).status_code, 200)
        self.assertEqual(self.apply(True).json(), {"would": {"docs": 12, "tags": 12, "kind": 10, "from": 12}}, "an off rule applies")
        self.assertEqual(self.apply(False).json()["changed"], 12)
        self.assertEqual(self.call("eddie", "POST", f"{self.base}/{self.a}/apply", {"dry": "yes"}).status_code, 422)

    def test_the_undo_is_small(self):
        u = self.apply(False).json()["undo"]
        self.assertLess(len(json.dumps(u)), 200)

    def test_an_earlier_rule_keeps_its_place(self):
        first = self.make_rule(words="Paper", match="any", kind="bill", tags=[], **{"from": ""})
        self.call("eddie", "PUT", f"{self.base}/{first}", {"move": "up"})
        self.call("eddie", "POST", f"{self.base}/{first}/apply", {"dry": False})
        r = self.apply(True)
        self.assertEqual(r.json(), {"would": {"docs": 12, "tags": 12, "kind": 0, "from": 12}}, "the Kind is the first rule's")



def export_zip(data):
    """An export's zip made by hand (a damaged one): data.json, settings.json, a README."""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("data.json", json.dumps(data))
        z.writestr("settings.json", "{}")
        z.writestr("README.txt", "Sanguity export: fictional")
    buf.seek(0)
    return buf


class Exported(RouteCase):
    """Export everything carries the rules ("docRules", each tag by name) and what they set (each catalogue row's
    "ruled", each rule by its place in docRules, each tag by name) and the Inbox's suggestions ("suggest"); loading it
    puts them back, a rule here already "here"; a damaged or too large part refused whole, in words."""
    name = "Robin, exported (fictional)"
    KEYS = ("fhir:DocumentReference/ex-plan", "fhir:DocumentReference/ex-scan")
    SUGGEST = {"date": "2026-10-26", "title": "Crown appointment", "from": "Dr. Avery Lin"}

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        prof.import_dataset(db, cls.pid, dataset(os.path.join(TMP, "exported-set"),
                            [{"id": 1, "t": DAY + "T09:00:00", "k": "document", "title": "Plan letter", "key": cls.KEYS[0]},
                             {"id": 2, "t": DAY + "T10:00:00", "k": "document", "title": "Scan", "key": cls.KEYS[1]}],
                            {"plan.pdf": b"%PDF-1.4 a fictional plan letter", "scan.pdf": b"%PDF-1.4 a fictional scan"}))
        with dbm.transaction(db):
            cls.a = docrules.make(db, cls.pid, {**RULE, "tags": [cls.ins]}, UID["robin"])
            doccat.put(db, cls.pid, cls.KEYS[0], {"kind": "insurance", "from": INSURER, "tags": [cls.ins], "filed": True,
                                                  "ruled": {"kind": [cls.a, "insurance", "0123456789abcdef", "other", None],
                                                            "from": [cls.a, INSURER], "tags": {str(cls.ins): [cls.a, "0123456789abcdef"]},
                                                            "made": "0123456789abcdef"}}, None)
            doccat.put(db, cls.pid, cls.KEYS[1], {"kind": "other", "filed": False, "suggest": cls.SUGGEST}, None)

    def exported(self):
        r = self.call("robin", "GET", f"/api/profiles/{self.pid}/export")
        self.assertEqual(r.status_code, 200, r.text[:300])
        return r.content

    def data(self):
        with zipfile.ZipFile(io.BytesIO(self.exported())) as z:
            return json.loads(z.read("data.json")), z.read("README.txt").decode()

    def served(self, pid):
        data = json.loads(records.served(db, pid))
        return data, {e["title"]: e["doc"] for e in data["events"]}

    def test_the_round_trip(self):
        data, _ = self.data()
        self.assertEqual(data["docRules"], [{"match": "phrase", "field": "either", "words": INSURER, "tags": ["Insurance (fictional)"],
                                             "kind": "insurance", "from": INSURER, "on": True}])
        rows = {x["key"]: x for x in data["docCatalog"]}
        self.assertEqual(rows[self.KEYS[0]]["ruled"], {"kind": [1, "insurance"], "from": [1, INSURER], "tags": [["Insurance (fictional)", 1]]})
        self.assertEqual(rows[self.KEYS[1]]["suggest"], self.SUGGEST)
        new = prof.create_profile(db, "Robin again (fictional)", owner_id=UID["robin"])
        export.import_archive(db, new, io.BytesIO(self.exported()))
        rules = docrules.listing(db, new)
        self.assertEqual(len(rules), 1)
        got, docs = self.served(new)
        rid, tid = rules[0]["id"], next(t["id"] for t in got["docTags"] if t["name"] == "Insurance (fictional)")
        self.assertNotEqual(rid, self.a)
        self.assertEqual(rules[0]["tags"], [tid])
        self.assertEqual(docs["Plan letter"]["ruled"], {"kind": rid, "from": rid, "tags": {str(tid): rid}})
        self.assertEqual(docs["Scan"]["suggest"], self.SUGGEST)
        self.assertEqual(got["docRules"], [{"id": rid, "label": INSURER, "on": True}])
        self.assertEqual(doccat.row(db, new, self.KEYS[0])["body"]["ruled"],
                         {"kind": [rid, "insurance"], "from": [rid, INSURER], "tags": {str(tid): rid}}, "no stamp, before or made")
        with dbm.transaction(db):   # loaded again over itself: the rule and the rows here already
            n = export.restore(db, new, data, lambda f: None, [])
        self.assertEqual((n["docRules"], n["docCatalog"]), (0, 0))
        self.assertGreaterEqual(n["here"], 3)
        self.assertEqual(len(docrules.listing(db, new)), 1)

    def test_the_rules_are_read_once(self):   # the rows' places and docRules from one reading, never two that may differ
        for pid in (self.pid, prof.create_profile(db, "Robin, rules only (fictional)", owner_id=UID["robin"])):
            if pid != self.pid:   # (a profile with nothing imported: what people wrote still goes)
                with dbm.transaction(db):
                    tid = doccat.make_tag(db, pid, "Insurance (fictional)", 2)["id"]
                    docrules.make(db, pid, {**RULE, "tags": [tid]}, UID["robin"])
                    doccat.put(db, pid, "fhir:DocumentReference/rules-only", {"kind": "insurance", "filed": True,
                                                                                "ruled": {"kind": [1, "insurance"]}}, None)
            with mock.patch.object(docrules, "for_export", wraps=docrules.for_export) as read:   # weakened: counted, as it is
                data = export.plan(db, pid)["data"]
            self.assertEqual(read.call_count, 1, pid)
            self.assertEqual(len(data["docRules"]), 1, pid)

    def test_a_rule_gone_is_place_0(self):
        other = prof.create_profile(db, "Robin, gone (fictional)", owner_id=UID["robin"])
        with dbm.transaction(db):
            ins = doccat.make_tag(db, other, "Insurance (fictional)", 2)["id"]
            gone = docrules.make(db, other, {**RULE, "tags": [ins]}, None)
            dental = doccat.make_tag(db, other, "Dental (fictional)", 0)["id"]
            only_tag = docrules.make(db, other, {"words": "dental", "tags": [dental]}, None)
            doccat.put(db, other, "k-gone", {"kind": "insurance", "tags": [ins], "ruled": {"kind": [gone, "insurance"], "tags": {str(ins): gone}}}, None)
            docrules.delete(db, other, gone)
            doccat.delete_tag(db, other, dental)   # (its rule left with nothing to do: not exported)
        rules, places = docrules.for_export(db, other)
        self.assertEqual((rules, places), ([], {}))
        cat, _ = doccat.for_export(db, other)
        self.assertEqual(cat[0]["ruled"], {"kind": [0, "insurance"], "tags": [["Insurance (fictional)", 0]]})
        self.assertEqual(docrules.listing(db, other)[0]["id"], only_tag)

    def test_damaged_or_too_many_refused_whole(self):
        many = {"docRules": [{"match": "any", "words": f"fictional{i}", "kind": "letter"} for i in range(docrules.MOST + 1)]}
        with self.assertRaises(ValueError) as got:
            export.check_parts(many)
        self.assertEqual(str(got.exception), "The export has 101 document rules, and a profile keeps at most 100 document rules. "
                                             "Remove some in the profile it came from, then export it again.")
        for part, why in (
                ({"docRules": [{"match": "regex", "words": "x", "kind": "letter"}]},
                 "The export's document rule 1 can't be loaded: A rule looks for any of its words, all of them, or a phrase."),
                ({"docRules": ["x"]}, "The export's document rule 1 can't be loaded: it isn't an object."),
                ({"docRules": [{"words": "x"}]}, "The export's document rule 1 can't be loaded: A rule adds a tag, or sets a Kind or From."),
                ({"docRules": [{"words": "x", "tags": ["y" * 61]}]}, "The export's document rule 1 can't be loaded: A tag's name is 1 to 60 characters."),
                ({"docRules": [{"words": "x", "tags": [f"t{i}" for i in range(21)]}]}, "The export's document rule 1 can't be loaded: A rule adds at most 20 tags."),
                ({"docRules": [{"words": "x", "kind": "key"}]},
                 "The export's document rule 1 can't be loaded: A rule can't make a document a key document: that's set one document at a time, with its legal kind."),
                ({"docRules": "x"}, "The export's docRules isn't a list, so it can't be loaded."),
                ({"docCatalog": [{"key": "k", "ruled": {"kind": [1, "bogus"]}}]},
                 "The export's document catalogue entry 1 can't be loaded: its rules' record isn't one Sanguity makes."),
                ({"docCatalog": [{"key": "k", "ruled": {"kind": [1, "key"]}}]},
                 "The export's document catalogue entry 1 can't be loaded: its rules' record isn't one Sanguity makes."),
                ({"docCatalog": [{"key": "k", "ruled": {"tags": [["x", 101]]}}]},
                 "The export's document catalogue entry 1 can't be loaded: its rules' record isn't one Sanguity makes."),
                ({"docCatalog": [{"key": "k", "ruled": "x"}]},
                 "The export's document catalogue entry 1 can't be loaded: its rules' record isn't one Sanguity makes."),
                *(({"docCatalog": [{"key": "k", "ruled": ruled}]},
                   "The export's document catalogue entry 1 can't be loaded: its rules' record isn't one Sanguity makes.")
                  for ruled in ({"kind": [1, ["x"]]}, {"kind": [1, {"a": 1}]}, {"kind": [1, None]}, {"from": [1, ["x"]]},
                                {"from": [1, 5]}, {"kind": [True, "letter"]}, {"kind": [1.5, "letter"]},
                                {"tags": [[["x"], 1]]}, {"tags": [["x", True]]}, {"tags": "x"}, {"tags": [{"x": 1}]})),   # hand-edited
                ({"docRules": [{"words": "x", "kind": ["letter"]}]}, "The export's document rule 1 can't be loaded: A document's Kind is one of the list."),
                ({"docRules": [{"words": ["x"], "kind": "letter"}]},
                 "The export's document rule 1 can't be loaded: Type at least one word for the rule to look for."),
                ({"docCatalog": [{"key": "k", "suggest": {"title": ["x"]}}]},
                 "The export's document catalogue entry 1 can't be loaded: its suggestion isn't one Sanguity makes."),
                ({"docCatalog": [{"key": "k", "suggest": {"note": "x"}}]},
                 "The export's document catalogue entry 1 can't be loaded: its suggestion isn't one Sanguity makes.")):
            with self.assertRaises(ValueError, msg=part) as got:
                export.check_parts(part)
            self.assertEqual(str(got.exception), why, part)
        tags = {"docRules": [{"words": "x", "tags": [f"Tag {j}" for j in range(i * 20, i * 20 + 20)]} for i in range(10)],
                "docTags": [{"name": "One more", "colour": 3}]}   # 200 named by rules alone, and one in the list
        with self.assertRaises(ValueError) as got:
            export.check_parts(tags)
        self.assertEqual(str(got.exception), "The export has 201 document tags, and a profile keeps at most 200 document tags. "
                                             "Remove some in the profile it came from, then export it again.")
        new = prof.create_profile(db, "Robin, damaged (fictional)", owner_id=UID["robin"])
        data = {"events": [{"id": 1, "t": DAY + "T09:00:00", "k": "document", "title": "Scan", "key": "k"}], "details": {},
                "labs": [], "costs": [], "docRules": [{"match": "regex", "words": "x", "kind": "letter"}]}
        with self.assertRaises(ValueError):
            export.import_archive(db, new, export_zip(data))
        self.assertIsNone(records.served(db, new))
        self.assertEqual(docrules.listing(db, new), [])
        # past the cap with the profile's own: refused, nothing kept
        with dbm.transaction(db):
            for i in range(docrules.MOST):
                docrules.make(db, new, {"words": f"mine{i}", "kind": "letter"}, None)
        with self.assertRaises(ValueError) as got:
            with dbm.transaction(db):
                export.restore(db, new, {"docRules": [{"words": "theirs", "kind": "bill"}]}, lambda f: None, [])
        self.assertEqual(str(got.exception), "A profile has at most 100 document rules.")
        with dbm.transaction(db):   # one here already isn't counted again
            n = export.restore(db, new, {"docRules": [{"words": "MINE0", "kind": "letter"}]}, lambda f: None, [])
        self.assertEqual((n["docRules"], n["here"]), (0, 1))

    def test_counted(self):
        data, readme = self.data()
        self.assertEqual(export.brings(data)["docRules"], 1)
        self.assertIn('"docRules": 1', readme)
        self.assertIn('catalogue, tags and rules ("docCatalog": 2, "docTags": 2, "docRules": 1)', " ".join(readme.split()))

    def test_the_diagnostic_counts_rules(self):
        self.assertEqual(diagnostic._profile(db, self.pid, "owner", UID["robin"])["document_rules"], 1)
        self.assertIn("document_rules", diagnostic.FIELDS["profile"])


@unittest.skipUnless(__import__("shutil").which("node") or os.environ.get("CI"), "needs node")   # weakened: runs the page's own JS in node; skipped only off CI, where node may be missing (in CI a missing node fails)
class PageSuggestion(unittest.TestCase):
    """(documents 4b) what the Inbox row says of a document's suggestions (documents.js docSuggested): only while it's in
    the Inbox, each part a string, the date a real day; else nothing is said for it."""

    def test_only_what_reads_as_a_suggestion_is_said(self):
        from tests.pagejs import page_js
        got = page_js("""[{filed: false, suggest: {date: "2026-10-26", from: "Dr. Lin (fictional)", title: "Crown appointment"}},
            {filed: false, suggest: {date: "2026-02-31", title: "Crown appointment"}}, {filed: false, suggest: {date: "2026-13-01"}},
            {filed: false, suggest: {date: 20261026, from: 3, title: " "}}, {filed: true, suggest: {title: "Crown appointment"}},
            {filed: false, suggest: false}, {filed: false, suggest: "Crown appointment"}, {filed: false}].map(docSuggested)""", ["dates.js", "documents.js"])
        self.assertEqual(got, [{"date": "2026-10-26", "from": "Dr. Lin (fictional)", "title": "Crown appointment"}, {"title": "Crown appointment"},
                               None, None, None, None, None, None])


if __name__ == "__main__":
    unittest.main(verbosity=2)
