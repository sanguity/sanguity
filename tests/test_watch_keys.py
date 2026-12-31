#!/usr/bin/env python3
"""A profile's phone upload secret whose row can't be read (server/watch_keys.py, #1068): the receiver's file keeps the
one it has for that profile, it ends with its maker's access, and it's said in the log and counted. Fictional data only.

  python3 tests/test_watch_keys.py
"""
import base64, contextlib, io, json, logging, os, shutil, signal, sys, tempfile, unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TMP = tempfile.mkdtemp(prefix="sanguity-watch-keys-test-")
os.environ.update(SANGUITY_DATA=os.path.join(TMP, "data"), SANGUITY_RECORDS=os.path.join(TMP, "records"),
                  SANGUITY_BUILD=os.path.join(TMP, "no-build"), SANGUITY_BACKUPS=os.path.join(TMP, "backups"),
                  SANGUITY_WATCH_FILE=os.path.join(TMP, "watch", "public", "daily.json"),
                  SANGUITY_WATCH_KEYS=os.path.join(TMP, "watch", "keys", "receiver-secrets.json"),
                  SANGUITY_LEGACY_WWW=os.path.join(TMP, "www"), SANGUITY_KEY_FILE=os.path.join(TMP, "keys", "data_key"))
for d in ("data", "records", "backups", "keys"):
    os.makedirs(os.path.join(TMP, d))
sys.path.insert(0, ROOT)

from fastapi.testclient import TestClient   # noqa: E402

from server import accounts, atrest, config, crypto, db as dbm, main, profiles as prof, ready, repairs, watch_keys   # noqa: E402

logging.getLogger("sanguity.security").setLevel(logging.ERROR)
H = {"X-Sanguity": "1"}
PW = "a password of the fictional install"
LEFT = {"phone upload secrets": 1}
GOES_ON, NO_COPY, ENDS = "can go on uploading", "has no copy of it either", "nobody is known to have made it"


def start():
    """A whole start of the app as a new process: what it printed."""
    out = io.StringIO()
    repairs.forget()
    with contextlib.redirect_stdout(out), TestClient(main.app, base_url="http://testserver"):
        pass
    return out.getvalue()


def damages(secret, slot):
    """Each way a row can't be read: {how: what is stored}."""
    whole = {"secret": secret, "slot": slot, "created": 1, "by": 1}
    sealed = lambda v: crypto.enc(v if isinstance(v, str) else json.dumps(v))   # noqa: E731
    return {"cut": crypto.FIELD + "abc",
            "fails its check": crypto.FIELD + base64.b64encode(crypto.current_key_id() + bytes(60)).decode(),
            "a key that's gone": crypto.FIELD + base64.b64encode(b"gone" + bytes(60)).decode(),
            "not JSON": sealed("not json"), "nested too deep": sealed("[" * 200000), "a list": sealed([1]),
            "no secret": sealed({**whole, "secret": ""}), "a secret that's no text": sealed({**whole, "secret": 5}),
            "no slot": sealed({k: v for k, v in whole.items() if k != "slot"}), "a slot that's no slot": sealed({**whole, "slot": "../x"}),
            "a maker that's no account": sealed({**whole, "by": [1]})}


class DamagedSecret(unittest.TestCase):
    def setUp(self):
        for d in (config.DATA_DIR, os.path.join(TMP, "watch")):
            shutil.rmtree(d, ignore_errors=True)
        os.makedirs(config.DATA_DIR)
        os.makedirs(os.path.dirname(config.WATCH_KEYS))
        start()
        self.db = dbm.connect()
        self.addCleanup(self.db.close)
        for n in ("ada", "robin", "lee"):
            accounts.create(self.db, n, password=PW, is_admin=n == "ada")
        self.uid = dict(self.db.execute("SELECT username, id FROM users").fetchall())
        # the first reads the receiver's own summary (slot ""), as on an install from before each had a slot
        self.a, self.b = (prof.create_profile(self.db, n, owner_id=self.uid["robin"]) for n in ("Quillfeather", "Zanthorium"))
        self.db.execute("UPDATE profiles SET watch_file=? WHERE id=?", (config.WATCH_FILE, self.a))
        for p in (self.a, self.b):
            self.db.execute("INSERT INTO memberships(user_id, profile_id, role) VALUES(?, ?, 'editor')", (self.uid["lee"], p))
        self.secret = {p: self.rotate(p) for p in (self.a, self.b)}

    def rotate(self, pid, by="lee"):
        with dbm.transaction(self.db):
            secret = watch_keys.rotate(self.db, pid, self.uid[by])
        self.publish()
        return secret

    def publish(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertTrue(watch_keys.publish(self.db))
        return out.getvalue()

    def file(self):
        return json.loads(crypto.read_file(config.WATCH_KEYS))

    def held(self):
        """{profile: (slot, secret)} as the receiver is told."""
        got = self.file()["profiles"]
        self.assertEqual(len({p["profile"] for p in got}), len(got))
        return {p["profile"]: (p["slot"], p["secret"]) for p in got}

    def sealed(self, pid):
        r = self.db.execute("SELECT sealed FROM settings WHERE key=? AND profile_id=?", (watch_keys.KEY, pid)).fetchone()
        return r and r[0]

    def damage(self, pid, to=None):   # (else as a changed byte leaves it: the current key's, and it fails its check)
        to = to or damages("", "")["fails its check"]
        self.db.execute("UPDATE settings SET sealed=? WHERE key=? AND profile_id=?", (to, watch_keys.KEY, pid))
        return to

    def left(self):
        return json.loads(dbm.meta_get(self.db, ready.ROW))["left"]

    def says(self, said, sentence):
        """Of the three things a damaged secret's line can say, this one."""
        self.assertEqual([s for s in (GOES_ON, NO_COPY, ENDS) if s in said], [sentence], said)

    def quiet(self, said):
        for word in ("Quillfeather", "Zanthorium", *self.secret.values()):
            self.assertNotIn(word, said)

    def test_each_damage_keeps_the_entry_at_a_start_and_a_publish(self):
        was = self.held()
        self.assertEqual(was, {self.a: ("", self.secret[self.a]), self.b: (str(self.b), self.secret[self.b])})
        for pid in (self.a, self.b):
            good = self.sealed(pid)
            for how, bad in damages(self.secret[pid], was[pid][0]).items():
                with self.subTest(how, first=pid == self.a):
                    slots = self.file()["slots"]
                    self.damage(pid, bad)
                    for _ in range(2):   # said at every start, once in each
                        said = start()
                        self.assertEqual(said.count(f"phone upload secret of profile {pid} can't be read"), 1, said)
                        self.quiet(said)
                        self.says(said, GOES_ON)
                        self.assertEqual((self.held(), self.file()["slots"]), (was, slots))
                        self.assertEqual(self.sealed(pid), bad, "left as it is")
                        self.assertEqual(self.left()["phone upload secrets"], 1)
                    self.assertNotIn("can't be read", self.publish())
                    self.assertEqual(watch_keys._slot_for(self.db, pid), was[pid][0])
            self.damage(pid, good)
        self.assertNotIn("phone upload secret", start())
        self.assertEqual((self.held(), self.left()), (was, {}))

    def test_another_profiles_change_keeps_it(self):
        self.damage(self.a)
        new = self.rotate(self.b)
        self.assertEqual(self.held(), {self.a: ("", self.secret[self.a]), self.b: (str(self.b), new)})

    def test_about_and_version_say_it(self):
        self.damage(self.b)
        start()
        self.assertEqual(self.left(), LEFT)
        self.assertEqual(ready.words(ready.on_disk(), counts=True), "Ready for 0.5.0: yes. Left as they were: phone upload secrets (1)")

    def test_a_profile_without_a_row_is_never_carried(self):
        self.db.execute("DELETE FROM settings WHERE key=? AND profile_id=?", (watch_keys.KEY, self.b))
        start()
        self.assertEqual((set(self.held()), self.left()), ({self.a}, {}))

    def test_a_deleted_profile_isnt_carried_and_its_slot_is_asked_for(self):
        for pid, slot in ((self.b, str(self.b)), (self.a, "")):
            self.damage(pid)
            prof.delete_profile(self.db, pid)
            self.publish()
            self.assertNotIn(pid, self.held())
            self.assertIn(slot, self.file()["deleted"])

    def test_a_slot_another_damaged_row_uploads_to_isnt_asked_for(self):
        """(forget) The first profile's phone uploads to slot "", its row damaged; another whose watch file it was goes."""
        self.db.execute("UPDATE profiles SET watch_file=NULL WHERE id=?", (self.a,))
        self.db.execute("DELETE FROM settings WHERE key=? AND profile_id=?", (watch_keys.KEY, self.b))
        self.db.execute("UPDATE profiles SET watch_file=? WHERE id=?", (config.WATCH_FILE, self.b))
        self.damage(self.a)
        with dbm.transaction(self.db):
            self.assertIsNone(watch_keys.forget(self.db, self.b))

    def test_the_receivers_own_slot_stays_when_its_summary_is_no_longer_the_watch_file(self):
        for does in ("rotate", "forget"):
            with self.subTest(does):
                self.setUp()
                self.db.execute("UPDATE profiles SET watch_file=NULL WHERE id=?", (self.a,))
                self.damage(self.a)
                self.publish()
                self.assertEqual((watch_keys._slot_for(self.db, self.a), self.held()[self.a]), ("", ("", self.secret[self.a])))
                self.assertIn("", self.file()["slots"])
                self.assertNotIn(str(self.a), self.file()["slots"])
                if does == "rotate":
                    new = self.rotate(self.a)
                    self.assertEqual(self.held()[self.a], ("", new))
                else:
                    with dbm.transaction(self.db):
                        self.assertEqual(watch_keys.forget(self.db, self.a), "")

    def test_its_phone_is_counted_as_one_to_give_a_new_address(self):
        self.assertEqual(watch_keys.with_secret(self.db), 2)
        for pid in (self.a, self.b):
            self.damage(pid)
            self.assertEqual(watch_keys.with_secret(self.db), 2)
        os.remove(config.WATCH_KEYS)   # none to carry: they can't upload
        self.assertEqual(watch_keys.with_secret(self.db), 0)

    # ---------------------------------------------------------------- which secret the file has

    def test_a_replaced_secret_the_file_still_has_isnt_carried(self):
        """Robin replaced lee's secret in the same second, and the file couldn't be written after."""
        with mock.patch.object(dbm, "now", return_value=1800000000):   # weakened: one second for both, else the time decides
            self.rotate(self.b)
            with dbm.transaction(self.db):
                watch_keys.rotate(self.db, self.b, self.uid["robin"])
        self.damage(self.b)
        self.db.execute("DELETE FROM memberships WHERE user_id=? AND profile_id=?", (self.uid["lee"], self.b))
        self.assertEqual(self.end_lost(), [], "robin's, who has access")
        self.says(start(), NO_COPY)
        self.assertEqual((set(self.held()), self.left()), ({self.a}, LEFT))

    def test_a_restored_row_beside_a_later_file(self):
        self.damage(self.b)
        self.db.execute("UPDATE settings SET changed=changed-100 WHERE key=? AND profile_id=?", (watch_keys.KEY, self.b))
        self.says(start(), NO_COPY)
        self.assertEqual(set(self.held()), {self.a})

    def test_an_entry_an_older_version_wrote_is_carried(self):
        doc = self.file()
        for e in doc["profiles"]:
            del e["changed"]
        crypto.write_file(config.WATCH_KEYS, json.dumps(doc).encode())
        self.damage(self.b)
        self.says(start(), GOES_ON)
        self.assertEqual(self.held()[self.b], (str(self.b), self.secret[self.b]))
        self.assertTrue(all("changed" in e for e in self.file()["profiles"]), "known from here on")

    def test_sealing_the_row_again_keeps_when_and_by_whom(self):
        row = lambda: tuple(self.db.execute("SELECT changed, changed_by FROM settings WHERE key=? AND profile_id=?",   # noqa: E731
                                            (watch_keys.KEY, self.b)).fetchone())
        was, sealed, held = row(), self.sealed(self.b), self.held()
        crypto.add_key(config.KEY_FILE)
        crypto.keyring.reset()
        start()
        self.assertNotEqual(self.sealed(self.b), sealed)
        self.assertEqual((row(), self.held()), (was, held))

    def test_a_new_secret_mends_it(self):
        for pid, slot in ((self.a, ""), (self.b, str(self.b))):
            self.damage(pid)
            start()
            new = self.rotate(pid)
            self.assertEqual(self.held()[pid], (slot, new))
            self.assertNotIn(self.secret[pid], json.dumps(self.file()))
            self.assertNotIn("phone upload secret", start())
            self.assertEqual((self.held()[pid], self.left()), ((slot, new), {}))

    def test_a_new_secret_made_on_sources_mends_it(self):
        self.damage(self.b)
        repairs.forget()
        with contextlib.redirect_stdout(io.StringIO()), TestClient(main.app) as c:
            self.assertEqual(c.post("/api/login", json={"username": "robin", "password": PW}, headers=H).status_code, 200)
            r = c.post(f"/api/profiles/{self.b}/watch/receiver/rotate", headers=H)
            self.assertEqual((r.status_code, r.json()["has_secret"]), (200, True), r.text)
        self.assertEqual(self.held()[self.b], (str(self.b), r.json()["secret"]))

    def test_a_slot_only_the_damaged_row_knew_is_named_until_it_is_mended_or_gone(self):
        """The first profile's phone uploads to slot "", which neither its watch file nor the receiver's file says."""
        self.db.execute("UPDATE profiles SET watch_file=NULL WHERE id=?", (self.a,))
        good = self.sealed(self.a)
        self.damage(self.a)
        os.remove(config.WATCH_KEYS)
        for _ in range(2):   # (the second publish finds the first's file, without an entry)
            self.publish()
            self.assertEqual(self.file()["slots"], ["", str(self.a), str(self.b)])
        self.damage(self.a, good)
        self.publish()
        self.assertEqual(self.file()["slots"], ["", str(self.b)], "mended: its own")
        self.db.execute("DELETE FROM settings WHERE key=? AND profile_id=?", (watch_keys.KEY, self.a))
        self.publish()
        self.assertEqual(self.file()["slots"], [str(self.a), str(self.b)], "gone")

    def test_a_damaged_row_holds_up_no_deletion_asked_for(self):
        prof.delete_profile(self.db, self.a)   # its slot, "": nobody else had it
        self.db.execute("UPDATE profiles SET watch_file=NULL WHERE id=?", (self.b,))
        self.damage(self.b)
        os.remove(config.WATCH_KEYS)
        self.publish()
        self.assertEqual((set(self.file()["deleted"]), self.file()["slots"]), ({""}, [str(self.b)]))

    def test_a_damaged_row_whose_watch_file_says_its_slot_names_no_other(self):
        self.damage(self.b)
        self.db.execute("DELETE FROM settings WHERE key=? AND profile_id=?", (watch_keys.KEY, self.a))
        self.db.execute("UPDATE profiles SET watch_file=NULL WHERE id=?", (self.a,))
        os.remove(config.WATCH_KEYS)
        self.publish()
        self.assertEqual(self.file()["slots"], [str(self.a), str(self.b)])

    # ---------------------------------------------------------------- the maker's access

    def end_lost(self):
        with contextlib.redirect_stdout(io.StringIO()), dbm.transaction(self.db):
            return watch_keys.end_lost(self.db)

    def test_it_ends_with_its_makers_access(self):
        for how, sql in (("removed", "DELETE FROM memberships WHERE user_id=? AND profile_id=?"),
                         ("a viewer", "UPDATE memberships SET role='viewer' WHERE user_id=? AND profile_id=?"),
                         ("disabled", "UPDATE users SET disabled=1 WHERE id=? AND ?"),
                         ("account gone", "DELETE FROM users WHERE id=? AND ?")):
            with self.subTest(how):
                self.setUp()
                self.damage(self.b)
                self.assertEqual(watch_keys.maker(self.db, self.b), self.uid["lee"])
                self.assertEqual(self.end_lost(), [], "its maker still has access")
                self.assertEqual(self.held()[self.b][1], self.secret[self.b])
                self.rotate(self.a, "robin")   # (not lee's)
                self.db.execute(sql, (self.uid["lee"], self.b))
                self.assertEqual(self.end_lost(), [self.b])
                self.assertEqual((set(self.held()), self.sealed(self.b)), ({self.a}, None))
                start()
                self.assertEqual((set(self.held()), self.left()), ({self.a}, {}))

    def test_it_ends_where_nobody_is_known_to_have_made_it(self):
        self.db.execute("UPDATE settings SET changed_by=NULL WHERE key=?", (watch_keys.KEY,))
        self.damage(self.b)
        said = start()
        self.assertEqual(said.count(f"phone upload secret of profile {self.b} can't be read"), 1, said)
        self.says(said, ENDS)
        self.assertNotIn("left as it is", said)
        self.assertEqual((set(self.held()), self.sealed(self.b)), ({self.a}, None))   # (a's row can be read, and says who)

    def test_a_readable_row_that_names_nobody_stays(self):
        """From before a secret said who made it (#929)."""
        v = crypto.enc(json.dumps({"secret": self.secret[self.b], "slot": str(self.b), "created": 1}))
        self.db.execute("UPDATE settings SET changed_by=NULL WHERE key=?", (watch_keys.KEY,))
        self.damage(self.b, v)
        start()
        self.assertEqual((set(self.held()), self.sealed(self.b)), ({self.a, self.b}, v))

    # ---------------------------------------------------------------- the receiver's file

    def test_a_file_with_nothing_to_carry(self):
        doc = self.file()
        mine = {"profile": self.b, "slot": str(self.b), "secret": self.secret[self.b]}
        other = next(p for p in doc["profiles"] if p["profile"] == self.a)
        write = lambda v: crypto.write_file(config.WATCH_KEYS, v if isinstance(v, bytes) else json.dumps(v).encode())   # noqa: E731

        def plain():
            with open(config.WATCH_KEYS, "w") as f:
                json.dump(doc, f)

        def cut():
            with open(config.WATCH_KEYS, "r+b") as f:
                f.truncate(40)
        cases = {"missing": lambda: os.remove(config.WATCH_KEYS), "damaged": cut, "not sealed": plain, "not JSON": lambda: write(b"no"),
                 "nested too deep": lambda: write(b"[" * 200000), "a list": lambda: write([]), "no list": lambda: write({**doc, "profiles": 3}),
                 "no entry": lambda: write({**doc, "profiles": [3, other]})}
        for how, e in {"another's number": {**mine, "profile": 99}, "a number that's text": {**mine, "profile": str(self.b)},
                       "no secret": {**mine, "secret": ""}, "a secret that's no text": {**mine, "secret": 5},
                       "no slot": {k: v for k, v in mine.items() if k != "slot"}, "a slot that's no slot": {**mine, "slot": "../x"},
                       "another's slot": {**mine, "slot": "99"}, "another's secret": {**mine, "secret": other["secret"]}}.items():
            cases[how] = lambda e=e: write({**doc, "profiles": [other, e]})
        cases["twice"] = lambda: write({**doc, "profiles": [other, mine, {**mine, "secret": "another"}]})
        bad = self.damage(self.b)
        for how, make in cases.items():
            with self.subTest(how):
                make()
                said = start()
                self.assertEqual(said.count(f"phone upload secret of profile {self.b} can't be read"), 1, said)
                self.quiet(said)
                self.says(said, NO_COPY)
                self.assertEqual(self.held(), {self.a: ("", self.secret[self.a])})
                self.assertIn(str(self.b), self.file()["slots"], "what its phone sent stays")
                self.assertEqual((self.left(), self.sealed(self.b)), (LEFT, bad))

    def test_only_a_regular_file_of_a_size_it_can_have_is_read(self):
        doc = self.file()
        real = config.WATCH_KEYS + ".real"
        crypto.write_file(real, json.dumps(doc).encode())
        self.damage(self.b)

        def big():
            crypto.write_file(config.WATCH_KEYS, json.dumps({**doc, "pad": "x" * watch_keys.KEYS_MAX}).encode())
        cases = {"a link": lambda: os.symlink(real, config.WATCH_KEYS), "too big": big}
        if hasattr(os, "mkfifo"):
            cases["a FIFO"] = lambda: os.mkfifo(config.WATCH_KEYS)
        for how, make in cases.items():
            with self.subTest(how):
                os.remove(config.WATCH_KEYS)
                make()
                if hasattr(signal, "alarm"):
                    signal.signal(signal.SIGALRM, lambda *_: self.fail("reading it held the start up"))
                    signal.alarm(60)
                try:
                    said = start()
                finally:
                    if hasattr(signal, "alarm"):
                        signal.alarm(0)
                self.says(said, NO_COPY)
                self.assertEqual(set(self.held()), {self.a})
                self.assertFalse(os.path.islink(config.WATCH_KEYS))

    def test_no_folder_for_the_file(self):
        self.damage(self.b)
        shutil.rmtree(os.path.dirname(config.WATCH_KEYS))
        self.assertIn(f"phone upload secret of profile {self.b} can't be read", start())
        self.assertEqual(self.left(), LEFT)

    def test_nothing_changes_on_a_phone(self):
        self.damage(self.b)
        with mock.patch.object(config, "PHONE", True):   # weakened: the mode alone; no phone has a receiver's file
            self.assertEqual(self.publish(), "")
            self.assertEqual((self.end_lost(), watch_keys.maker(self.db, self.b)), ([], None))
        self.assertEqual(set(self.held()), {self.a})

    def test_a_readable_row_of_an_odd_shape_is_as_before_on_a_phone(self):
        self.damage(self.b, crypto.enc(json.dumps({"secret": 5, "slot": "77", "by": [1]})))
        with mock.patch.object(config, "PHONE", True):   # weakened: the mode alone; no phone has a receiver's file
            self.publish()
            self.assertEqual((watch_keys._slot_for(self.db, self.b), watch_keys.maker(self.db, self.b)), ("77", [1]))
            self.assertEqual(self.file()["profiles"], [{"profile": self.a, "slot": "", "secret": self.secret[self.a]},
                                                       {"profile": self.b, "slot": "77", "secret": 5}])
            self.damage(self.b, crypto.enc("[" * 200000))
            self.assertRaises(RecursionError, watch_keys.publish, self.db)


def tearDownModule():
    shutil.rmtree(TMP, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
